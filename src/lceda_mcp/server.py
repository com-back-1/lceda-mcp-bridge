"""Unified MCP stdio server for EasyEDA Pro (嘉立创 EDA 专业版).

Compatible with both Antigravity and DeepSeek Harness (DSH):
- Strictly adheres to DSH dsh-tools JSON Schema subset (no anyOf/oneOf/allOf/$defs/$ref)
- Routes all commands through the shared local Bridge Hub (127.0.0.1:18570)
- Writes all logs to stderr only so stdout remains pure JSON-RPC
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import mcp.types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from . import bridge_hub, browser_helper, telemetry

logging.basicConfig(
    level=logging.INFO,
    format="[lceda-mcp] %(levelname)s: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("lceda_mcp")

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CAPTURES_DIR = PROJECT_ROOT / "runtime" / "captures"
EXPORTS_DIR = PROJECT_ROOT / "runtime" / "exports"


def _schema(
    properties: dict[str, dict[str, Any]] | None = None,
    required: list[str] | None = None,
) -> dict[str, Any]:
    s: dict[str, Any] = {
        "type": "object",
        "properties": properties or {},
        "additionalProperties": False,
    }
    if required:
        s["required"] = required
    return s


def _str_prop(
    description: str,
    default: str | None = None,
    enum: list[str] | None = None,
) -> dict[str, Any]:
    p: dict[str, Any] = {"type": "string", "description": description}
    if default is not None:
        p["default"] = default
    if enum is not None:
        p["enum"] = enum
    return p


def _num_prop(description: str, default: float | None = None) -> dict[str, Any]:
    p: dict[str, Any] = {"type": "number", "description": description}
    if default is not None:
        p["default"] = default
    return p


def _int_prop(description: str, default: int | None = None) -> dict[str, Any]:
    p: dict[str, Any] = {"type": "integer", "description": description}
    if default is not None:
        p["default"] = default
    return p


def _bool_prop(description: str, default: bool | None = None) -> dict[str, Any]:
    p: dict[str, Any] = {"type": "boolean", "description": description}
    if default is not None:
        p["default"] = default
    return p


def _arr_prop(description: str, items: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "array",
        "description": description,
        "items": items,
    }


def _pin_item_schema() -> dict[str, Any]:
    return _schema(
        {
            "number": _str_prop("引脚编号，如 1、2。"),
            "name": _str_prop("引脚名称，如 VCC、GND、TXD。"),
            "side": _str_prop("自动排布时的侧边位置（当省略 x/y 时生效）。", "left", ["left", "right"]),
            "type": _str_prop(
                "电气类型。",
                "Passive",
                ["IN", "OUT", "BI", "Passive", "Open Collector", "Open Emitter", "Power", "Ground", "HIZ", "Terminator", "Undefined"],
            ),
            "shape": _str_prop("引脚形状。", "None", ["None", "Inverted", "Clock", "Inverted Clock"]),
            "x": _num_prop("可选：自定义引脚 X 坐标（原理图 10mil 单位）。"),
            "y": _num_prop("可选：自定义引脚 Y 坐标（原理图 10mil 单位）。"),
            "rotation": _num_prop("可选：引脚旋转角度（0/90/180/270）。"),
            "length": _num_prop("可选：引脚长度（默认 20）。", 20),
        },
        required=["number", "name"],
    )


def _pad_item_schema() -> dict[str, Any]:
    return _schema(
        {
            "number": _str_prop("焊盘编号，如 1、2。"),
            "x_mm": _num_prop("焊盘中心 X 坐标 (mm)。", 0.0),
            "y_mm": _num_prop("焊盘中心 Y 坐标 (mm)。", 0.0),
            "width_mm": _num_prop("焊盘宽度 (mm)。", 1.0),
            "height_mm": _num_prop("焊盘高度 (mm)。", 1.0),
            "shape": _str_prop("焊盘形状。", "RECT", ["RECT", "ELLIPSE", "OVAL", "NGON"]),
            "layer": _str_prop("所在层：贴片默认 top，通孔默认 multi。", "top", ["top", "bottom", "multi"]),
            "rotation": _num_prop("焊盘旋转角度 (°)。", 0.0),
            "corner_radius_mm": _num_prop("矩形圆角半径 (mm)。", 0.0),
            "hole_diameter_mm": _num_prop("通孔钻孔直径 (mm)，0 表示贴片焊盘。", 0.0),
            "hole_shape": _str_prop("钻孔形状。", "ROUND", ["ROUND", "SQUARE", "SLOT"]),
            "slot_length_mm": _num_prop("槽孔长度 (mm)，仅 hole_shape=SLOT 时有效。", 0.0),
        },
        required=["number", "x_mm", "y_mm", "width_mm", "height_mm"],
    )


def _sch_component_item_schema() -> dict[str, Any]:
    return _schema(
        {
            "lcsc_id": _str_prop("立创商城元件编号（如 C2040），优先使用。", ""),
            "device_uuid": _str_prop("已知器件 UUID。", ""),
            "library_uuid": _str_prop("可选器件所属库 UUID（或 personal/system/project）。", ""),
            "query": _str_prop("搜索关键字（未提供 lcsc_id/device_uuid 时使用）。", ""),
            "designator": _str_prop("位号，如 U1、R1、C1。", ""),
            "name": _str_prop("元件显示名称/值，如 10k、100nF。", ""),
            "x": _num_prop("原理图 X 坐标（10mil 单位，10 格=100mil=2.54mm）。", 0),
            "y": _num_prop("原理图 Y 坐标（10mil 单位）。", 0),
            "rotation": _num_prop("旋转角度（0/90/180/270）。", 0),
            "mirror": _bool_prop("是否水平镜像。", False),
        }
    )


def _sch_netflag_item_schema() -> dict[str, Any]:
    return _schema(
        {
            "kind": _str_prop("标识类型。", "net_flag", ["net_flag", "net_port"]),
            "identification": _str_prop("网络标识子类型（kind=net_flag 时）。", "Power", ["Power", "Ground", "AnalogGround", "ProtectGround"]),
            "direction": _str_prop("端口方向（kind=net_port 时）。", "BI", ["IN", "OUT", "BI"]),
            "net": _str_prop("网络名称，如 VCC_3V3、GND。"),
            "x": _num_prop("X 坐标（10mil 单位）。", 0),
            "y": _num_prop("Y 坐标（10mil 单位）。", 0),
            "rotation": _num_prop("旋转角度（0/90/180/270）。", 0),
            "mirror": _bool_prop("是否镜像。", False),
        },
        required=["net", "x", "y"],
    )


def _sch_connection_item_schema() -> dict[str, Any]:
    return _schema(
        {
            "from_designator": _str_prop("起点元件位号，如 U1。"),
            "from_pin": _str_prop("起点引脚编号或引脚名称，如 1 或 TXD。"),
            "to_designator": _str_prop("终点元件位号，如 R1。"),
            "to_pin": _str_prop("终点引脚编号或引脚名称，如 2 或 IN。"),
            "net": _str_prop("可选网络名称，如 SDA。", ""),
            "mode": _str_prop("连接方式：wire 直接走正交导线，net_port 放置同名网络端口。", "wire", ["wire", "net_port"]),
        },
        required=["from_designator", "from_pin", "to_designator", "to_pin"],
    )


def _sch_wire_item_schema() -> dict[str, Any]:
    return _schema(
        {
            "points": _arr_prop("折线坐标数组 [x1, y1, x2, y2, ...]（10mil 单位）。", {"type": "number"}),
            "net": _str_prop("可选网络名称。", ""),
            "orthogonal": _bool_prop("是否自动正交化斜线段为 L 形折线。", True),
        },
        required=["points"],
    )


def _sch_net_connection_item_schema() -> dict[str, Any]:
    return _schema(
        {
            "designator": _str_prop("元件位号，如 U1、R1。"),
            "pin": _str_prop("引脚编号或引脚名称，如 1 或 VIN。"),
            "net": _str_prop("目标网络名，如 VIN、VOUT、GND、ADJ。"),
            "kind": _str_prop("网络符号类型。", "net_port", ["power", "ground", "analog_ground", "net_port"]),
            "direction": _str_prop("端口方向（kind=net_port 时）。", "BI", ["IN", "OUT", "BI"]),
            "stub_dx": _num_prop("引出短线 X 偏移（10mil 单位，0 表示直接贴引脚）。", 0),
            "stub_dy": _num_prop("引出短线 Y 偏移（10mil 单位，0 表示直接贴引脚）。", 0),
            "rotation": _num_prop("符号旋转角度（0/90/180/270）。", 0),
            "mirror": _bool_prop("是否镜像。", False),
        },
        required=["designator", "pin", "net"],
    )


TOOL_SPECS: list[tuple[str, str, dict[str, Any]]] = [
    # 1-4: Connection & Browser
    (
        "lceda_status",
        "检查本地桥接中心状态、已连接的嘉立创 EDA 浏览器/客户端标签页、安装好的 .eext 扩展路径以及 Antigravity/DeepSeek 挂载进程。",
        _schema(),
    ),
    (
        "lceda_open_browser",
        "启动本地桥接中心并在浏览器（Edge/Chrome/默认浏览器）中打开嘉立创 EDA 专业版编辑器（https://pro.lceda.cn/editor），可选等待扩展自动连接。",
        _schema(
            {
                "url": _str_prop("目标编辑器 URL，默认 https://pro.lceda.cn/editor。", browser_helper.DEFAULT_EDITOR_URL),
                "browser": _str_prop("优先使用的浏览器。", "auto", ["auto", "edge", "chrome", "default"]),
                "wait_for_connection_s": _int_prop("打开后最多等待扩展连接的秒数（0 表示不等待）。", 0),
            }
        ),
    ),
    (
        "lceda_list_clients",
        "列出当前已连接到本地桥接中心的所有嘉立创 EDA 专业版浏览器/客户端实例。",
        _schema(),
    ),
    (
        "lceda_select_client",
        "切换当前默认遥控的嘉立创 EDA 实例 client_id（当打开了多个浏览器标签页时使用）。",
        _schema({"client_id": _str_prop("目标客户端 client_id。")}, required=["client_id"]),
    ),
    # 5-10: Project & Document
    (
        "lceda_list_projects",
        "列出当前嘉立创 EDA 账号或工作区中的工程列表。",
        _schema(
            {
                "limit": _int_prop("最多返回工程数量。", 20),
                "team_uuid": _str_prop("可选团队 UUID。", ""),
                "folder_uuid": _str_prop("可选文件夹 UUID。", ""),
            }
        ),
    ),
    (
        "lceda_create_project",
        "在嘉立创 EDA 专业版中新建工程并自动打开，为后续元器件、原理图和 PCB 设计准备环境。",
        _schema(
            {
                "friendly_name": _str_prop("工程显示名称（例如：ESP32-Sensor-Board）。"),
                "slug": _str_prop("可选工程链接短名（仅英文数字下划线）。", ""),
                "description": _str_prop("可选工程描述。", ""),
                "open_after": _bool_prop("创建后是否立即打开工程。", True),
            },
            required=["friendly_name"],
        ),
    ),
    (
        "lceda_open_project",
        "根据 project_uuid 打开指定嘉立创 EDA 工程。",
        _schema({"project_uuid": _str_prop("工程 UUID。")}, required=["project_uuid"]),
    ),
    (
        "lceda_get_project_tree",
        "获取当前打开工程的完整文档树（板子、原理图、原理图页、PCB 列表及当前激活文档）。",
        _schema(),
    ),
    (
        "lceda_open_document",
        "打开或切换到指定文档（支持传 doc_type=sch/pcb/pcb_2d/pcb_3d 或指定 document_uuid）。",
        _schema(
            {
                "doc_type": _str_prop("快捷文档类型。", "", ["", "sch", "pcb", "pcb_2d", "pcb_3d"]),
                "document_uuid": _str_prop("可选：指定文档 UUID。", ""),
            }
        ),
    ),
    (
        "lceda_save_document",
        "保存当前激活文档、原理图、PCB 或全部文档。",
        _schema(
            {
                "target": _str_prop("保存目标。", "active", ["active", "sch", "pcb", "all"]),
            }
        ),
    ),
    # 11-16: Library & Component Design
    (
        "lceda_list_libraries",
        "列出嘉立创 EDA 中的系统库、个人库、工程库、收藏库 UUID 及所有可用库。",
        _schema(),
    ),
    (
        "lceda_search_devices",
        "搜索立创商城/系统库/个人库中的标准器件（支持立创编号 lcsc_ids 如 ['C2040'] 或关键字 query）。",
        _schema(
            {
                "query": _str_prop("搜索关键字（如 STM32F103C8T6、0603 10k、CH340C）。", ""),
                "lcsc_ids": _arr_prop("可选立创商城物料编号列表，如 ['C2040', 'C14663']。", {"type": "string"}),
                "library_uuid": _str_prop("可选限定库 UUID 或 personal/project/system/favorite。", ""),
                "limit": _int_prop("每页返回数量。", 15),
                "page": _int_prop("页码。", 1),
            }
        ),
    ),
    (
        "lceda_create_symbol",
        "在个人库或工程库中创建自定义原理图符号（支持传入 pins 列表自动画框布脚，或传入 wizard_json 调用官方符号向导）。",
        _schema(
            {
                "name": _str_prop("符号名称。"),
                "library": _str_prop("目标库：personal/project 或库 UUID。", "personal"),
                "description": _str_prop("符号描述。", ""),
                "body_width": _num_prop("矩形本体宽度（原理图 10mil 单位，默认 100）。", 100),
                "body_height": _num_prop("可选矩形本体高度（留空则按引脚数自动计算）。", 0),
                "pin_length": _num_prop("默认引脚长度（10mil 单位）。", 20),
                "pins": _arr_prop("引脚列表。", _pin_item_schema()),
                "wizard_json": _str_prop("可选：官方生成向导参数 JSON 字符串（如 DIP/QFP/SIP）。", ""),
            },
            required=["name"],
        ),
    ),
    (
        "lceda_create_footprint",
        "在个人库或工程库中创建自定义 PCB 封装（所有坐标/尺寸单位为毫米 mm，支持 pads 列表+丝印框或 wizard_json 官方封装向导）。",
        _schema(
            {
                "name": _str_prop("封装名称（例如 QFN-16_3x3mm）。"),
                "library": _str_prop("目标库：personal/project 或库 UUID。", "personal"),
                "description": _str_prop("封装描述。", ""),
                "pads": _arr_prop("焊盘定义列表（单位 mm）。", _pad_item_schema()),
                "courtyard_width_mm": _num_prop("可选顶层丝印外框宽度 (mm)。", 0.0),
                "courtyard_height_mm": _num_prop("可选顶层丝印外框高度 (mm)。", 0.0),
                "silk_line_width_mm": _num_prop("丝印线宽 (mm)。", 0.15),
                "wizard_json": _str_prop("可选：官方封装向导参数 JSON 字符串。", ""),
            },
            required=["name"],
        ),
    ),
    (
        "lceda_create_device",
        "将已有的原理图符号（symbol_uuid）与 PCB 封装（footprint_uuid）绑定为一个可放置的标准器件（Device）。",
        _schema(
            {
                "name": _str_prop("器件名称。"),
                "library": _str_prop("目标库：personal/project 或库 UUID。", "personal"),
                "symbol_uuid": _str_prop("关联符号 UUID。"),
                "footprint_uuid": _str_prop("关联封装 UUID。"),
                "symbol_library_uuid": _str_prop("符号所属库 UUID（留空同 library）。", ""),
                "footprint_library_uuid": _str_prop("封装所属库 UUID（留空同 library）。", ""),
                "designator_prefix": _str_prop("默认位号前缀，如 U?、R?、J?。", "U?"),
                "value": _str_prop("器件参数值，如 10k、3.3V。", ""),
                "manufacturer": _str_prop("制造商名称。", ""),
                "manufacturer_part": _str_prop("制造商型号。", ""),
                "supplier_part": _str_prop("立创商城编号。", ""),
                "description": _str_prop("器件说明。", ""),
            },
            required=["name", "symbol_uuid", "footprint_uuid"],
        ),
    ),
    (
        "lceda_design_component",
        "一步完成元器件设计：自动创建原理图符号 + PCB 封装（mm 单位）+ 绑定生成完整器件（Device）。",
        _schema(
            {
                "name": _str_prop("器件总名称（如 MY_SENSOR_IC）。"),
                "library": _str_prop("目标库：personal/project 或库 UUID。", "personal"),
                "description": _str_prop("器件描述。", ""),
                "designator_prefix": _str_prop("位号前缀，如 U?。", "U?"),
                "value": _str_prop("参数值。", ""),
                "pins": _arr_prop("原理图符号引脚列表。", _pin_item_schema()),
                "pads": _arr_prop("PCB 封装焊盘列表（mm 单位）。", _pad_item_schema()),
                "body_width": _num_prop("符号矩形宽度（10mil 单位）。", 100),
                "body_height": _num_prop("可选符号矩形高度（0 表示自动）。", 0),
                "courtyard_width_mm": _num_prop("PCB 丝印外框宽 (mm)。", 0.0),
                "courtyard_height_mm": _num_prop("PCB 丝印外框高 (mm)。", 0.0),
                "manufacturer": _str_prop("制造商。", ""),
                "manufacturer_part": _str_prop("型号。", ""),
            },
            required=["name", "pins", "pads"],
        ),
    ),
    # 17-23: Schematic Design
    (
        "lceda_sch_place_component",
        "在当前原理图页放置器件（通过立创编号 lcsc_id、device_uuid 或搜索词 query 解析），并可设置位号与名称。",
        _schema(
            {
                "lcsc_id": _str_prop("立创商城编号（如 C2040）。", ""),
                "device_uuid": _str_prop("已知器件 UUID。", ""),
                "library_uuid": _str_prop("可选库 UUID 或 personal/system/project。", ""),
                "query": _str_prop("搜索关键字。", ""),
                "designator": _str_prop("位号（如 U1、R1）。", ""),
                "name": _str_prop("显示名称/参数值（如 10k）。", ""),
                "x": _num_prop("X 坐标（10mil 单位）。", 0),
                "y": _num_prop("Y 坐标（10mil 单位）。", 0),
                "rotation": _num_prop("旋转角度（0/90/180/270）。", 0),
                "mirror": _bool_prop("是否水平镜像。", False),
                "add_into_bom": _bool_prop("是否加入 BOM。", True),
                "add_into_pcb": _bool_prop("是否转到 PCB。", True),
            }
        ),
    ),
    (
        "lceda_sch_place_netflag",
        "在原理图指定坐标放置电源/地网络标识（Power/Ground）或网络端口（NetPort）。",
        _schema(
            {
                "kind": _str_prop("类型。", "net_flag", ["net_flag", "net_port"]),
                "identification": _str_prop("网络标识类型（kind=net_flag）。", "Power", ["Power", "Ground", "AnalogGround", "ProtectGround"]),
                "direction": _str_prop("端口方向（kind=net_port）。", "BI", ["IN", "OUT", "BI"]),
                "net": _str_prop("网络名称，如 VCC_3V3、GND。"),
                "x": _num_prop("X 坐标（10mil 单位）。", 0),
                "y": _num_prop("Y 坐标（10mil 单位）。", 0),
                "rotation": _num_prop("旋转角度（0/90/180/270）。", 0),
                "mirror": _bool_prop("是否镜像。", False),
            },
            required=["net", "x", "y"],
        ),
    ),
    (
        "lceda_sch_draw_wire",
        "在原理图中绘制导线（自动将斜线转换为合法正交 L 形折线）。",
        _schema(
            {
                "points": _arr_prop("坐标序列 [x1, y1, x2, y2, ...]（10mil 单位）。", {"type": "number"}),
                "net": _str_prop("可选网络名。", ""),
                "orthogonal": _bool_prop("是否自动正交化。", True),
            },
            required=["points"],
        ),
    ),
    (
        "lceda_sch_connect_pins",
        "按位号与引脚号/引脚名自动查找两个引脚坐标并用正交导线或同名网络端口连接。",
        _schema(
            {
                "from_designator": _str_prop("起点元件位号（如 U1）。"),
                "from_pin": _str_prop("起点引脚编号或名称。"),
                "to_designator": _str_prop("终点元件位号（如 R1）。"),
                "to_pin": _str_prop("终点引脚编号或名称。"),
                "net": _str_prop("可选网络名。", ""),
                "mode": _str_prop("连接方式。", "wire", ["wire", "net_port"]),
            },
            required=["from_designator", "from_pin", "to_designator", "to_pin"],
        ),
    ),
    (
        "lceda_sch_list_components",
        "读取当前原理图中的所有器件及其位号、坐标和所有引脚坐标列表。",
        _schema(),
    ),
    (
        "lceda_sch_build_circuit",
        "批量构建完整原理图电路：一次性放置多个元器件、电源/地标识、引脚引出短线挂网（net_connections，避免长交叉线）、按引脚连线或网络端口，并可选自动布局、保存与执行 ERC 检查。",
        _schema(
            {
                "components": _arr_prop("待放置元器件数组。", _sch_component_item_schema()),
                "netflags": _arr_prop("待放置网络标识/端口数组。", _sch_netflag_item_schema()),
                "net_connections": _arr_prop("按位号和引脚自动拉短线挂到指定网络/电源/地（推荐，整洁无交叉）。", _sch_net_connection_item_schema()),
                "connections": _arr_prop("按位号和引脚自动连线数组。", _sch_connection_item_schema()),
                "wires": _arr_prop("可选直接指定坐标的导线数组。", _sch_wire_item_schema()),
                "auto_layout": _bool_prop("是否在最后调用原理图自动布局。", False),
                "save": _bool_prop("完成后是否保存原理图。", True),
                "run_erc": _bool_prop("完成后是否运行原理图 ERC 检查。", True),
            }
        ),
    ),
    (
        "lceda_sch_run_drc",
        "运行原理图 ERC/DRC 检查并导出当前原理图网表。",
        _schema(
            {
                "strict": _bool_prop("是否开启严格模式检查。", False),
                "include_netlist": _bool_prop("是否同时返回原理图网表。", True),
            }
        ),
    ),
    # 24-31: PCB Design & One-Step Completion
    (
        "lceda_pcb_import_changes",
        "保存原理图并自动创建/打开对应 PCB 文档，将原理图变更同步导入到 PCB（Update PCB）。",
        _schema(),
    ),
    (
        "lceda_pcb_set_board_outline",
        "设置 PCB 板框（单位 mm，支持圆角矩形）并可选设置铜层数量（如 2 层/4 层）。",
        _schema(
            {
                "width_mm": _num_prop("板框宽度 (mm)。"),
                "height_mm": _num_prop("板框高度 (mm)。"),
                "origin_x_mm": _num_prop("板框左下/起始 X (mm)。", 0.0),
                "origin_y_mm": _num_prop("板框起始 Y (mm)。", 0.0),
                "corner_radius_mm": _num_prop("板框圆角半径 (mm)。", 1.5),
                "line_width_mm": _num_prop("板框线宽 (mm)。", 0.2),
                "copper_layers": _int_prop("铜层数量（例如 2 或 4），0 表示不更改。", 2),
                "clear_existing": _bool_prop("是否清除原有板框线。", True),
            },
            required=["width_mm", "height_mm"],
        ),
    ),
    (
        "lceda_pcb_list_components",
        "列出当前 PCB 中的所有封装元件及其位号、层、毫米坐标 (x_mm, y_mm) 和旋转角度。",
        _schema(),
    ),
    (
        "lceda_pcb_move_component",
        "移动/旋转/换层指定的 PCB 元件（坐标单位 mm）。",
        _schema(
            {
                "designator": _str_prop("元件位号（如 U1），与 primitive_id 二选一。", ""),
                "primitive_id": _str_prop("图元 ID。", ""),
                "x_mm": _num_prop("目标 X 坐标 (mm)。"),
                "y_mm": _num_prop("目标 Y 坐标 (mm)。"),
                "rotation": _num_prop("目标旋转角度 (°)。", 0.0),
                "layer": _str_prop("所在层（top 或 bottom），留空不修改。", "", ["", "top", "bottom"]),
                "lock": _bool_prop("是否锁定位置。", False),
            },
            required=["x_mm", "y_mm"],
        ),
    ),
    (
        "lceda_pcb_add_track_or_via",
        "在 PCB 上手动添加走线（track）或过孔（via），所有坐标和线宽/孔径均使用毫米 (mm)。",
        _schema(
            {
                "kind": _str_prop("图元类型。", "track", ["track", "via"]),
                "net": _str_prop("网络名称（如 GND、VCC）。", ""),
                "layer": _str_prop("走线层（kind=track 时生效）。", "top", ["top", "bottom", "inner1", "inner2", "top_silkscreen", "bottom_silkscreen"]),
                "start_x_mm": _num_prop("走线起点 X (mm)。", 0.0),
                "start_y_mm": _num_prop("走线起点 Y (mm)。", 0.0),
                "end_x_mm": _num_prop("走线终点 X (mm)。", 0.0),
                "end_y_mm": _num_prop("走线终点 Y (mm)。", 0.0),
                "width_mm": _num_prop("走线线宽 (mm)。", 0.25),
                "x_mm": _num_prop("过孔 X (mm)。", 0.0),
                "y_mm": _num_prop("过孔 Y (mm)。", 0.0),
                "hole_diameter_mm": _num_prop("过孔内径 (mm)。", 0.3),
                "diameter_mm": _num_prop("过孔外径 (mm)。", 0.6),
                "lock": _bool_prop("是否锁定。", False),
            },
            required=["kind"],
        ),
    ),
    (
        "lceda_pcb_add_copper_pour",
        "在指定铜层矩形区域铺铜并重铺所有铜皮（单位 mm）。",
        _schema(
            {
                "net": _str_prop("铺铜网络，通常为 GND。", "GND"),
                "layer": _str_prop("铜层。", "bottom", ["top", "bottom", "inner1", "inner2"]),
                "origin_x_mm": _num_prop("起始 X (mm)。", 0.0),
                "origin_y_mm": _num_prop("起始 Y (mm)。", 0.0),
                "width_mm": _num_prop("宽度 (mm)。"),
                "height_mm": _num_prop("高度 (mm)。"),
                "fill_method": _str_prop("填充方式。", "solid", ["solid", "45grid", "90grid"]),
                "preserve_silos": _bool_prop("是否保留孤岛铜皮。", False),
                "rebuild": _bool_prop("创建后是否立即重铺铜区。", True),
            },
            required=["width_mm", "height_mm"],
        ),
    ),
    (
        "lceda_pcb_auto_layout_and_route",
        "对当前 PCB 执行自动布局、自动布线，并返回剩余飞线数与 DRC 校验结果。",
        _schema(
            {
                "run_auto_layout": _bool_prop("是否执行自动布局。", True),
                "run_auto_route": _bool_prop("是否执行自动布线。", True),
                "strict_drc": _bool_prop("是否严格 DRC 检查。", False),
            }
        ),
    ),
    (
        "lceda_pcb_one_step_complete",
        "电路板/PCB 一步完成：自动保存原理图 -> 同步导入变更到 PCB -> 设置层数与板框(mm) -> 自动布局(含网格兜底) -> 自动布线 -> 可选 GND 铺铜 -> DRC 检查 -> 保存并自动截图返回！",
        _schema(
            {
                "width_mm": _num_prop("PCB 板宽 (mm)。", 50.0),
                "height_mm": _num_prop("PCB 板高 (mm)。", 40.0),
                "origin_x_mm": _num_prop("板框起始 X (mm)。", 0.0),
                "origin_y_mm": _num_prop("板框起始 Y (mm)。", 0.0),
                "corner_radius_mm": _num_prop("板框圆角半径 (mm)。", 1.5),
                "copper_layers": _int_prop("铜层数（如 2 或 4）。", 2),
                "import_changes": _bool_prop("是否先从原理图导入变更。", True),
                "run_auto_layout": _bool_prop("是否执行自动布局。", True),
                "run_auto_route": _bool_prop("是否执行自动布线。", True),
                "copper_pour_net": _str_prop("可选铺铜网络（如 GND），留空不铺铜。", "GND"),
                "copper_pour_layer": _str_prop("铺铜所在层。", "bottom", ["bottom", "top"]),
                "strict_drc": _bool_prop("是否严格 DRC 检查。", False),
                "capture_view": _bool_prop("完成后是否自动截图以便直接查看。", True),
                "output_path": _str_prop("可选截图保存完整路径（.png），留空保存到 runtime/captures/。", ""),
            }
        ),
    ),
    # 32-34: View Capture, Manufacturing Export & Raw Escape Hatch
    (
        "lceda_capture_view",
        "截取当前嘉立创 EDA 画布视图为 PNG 图片，保存到本地并直接作为图像返回供模型核对设计。",
        _schema(
            {
                "doc_type": _str_prop("可选截图前切换到指定视图。", "", ["", "sch", "pcb"]),
                "zoom_fit": _bool_prop("截图前是否缩放到全部图元。", True),
                "output_path": _str_prop("可选保存路径（.png），留空保存到 runtime/captures/。", ""),
            }
        ),
    ),
    (
        "lceda_export_manufacture",
        "一键导出工程文件与打样/生产资料（epro/epro2 工程包、sch_pdf/sch_svg/sch_png 原理图、Gerber、BOM、CPL、3D STEP、PCB PDF/PNG、网表），保存到本地目录并可选获取嘉立创下单链接。",
        _schema(
            {
                "formats": _arr_prop(
                    "导出格式列表。",
                    {
                        "type": "string",
                        "enum": [
                            "epro",
                            "epro2",
                            "sch_pdf",
                            "sch_svg",
                            "sch_png",
                            "sch_bom",
                            "gerber",
                            "bom",
                            "cpl",
                            "step",
                            "pdf",
                            "png",
                            "netlist",
                        ],
                    },
                ),
                "output_dir": _str_prop("可选输出目录，留空则保存到 runtime/exports/<时间戳>/。", ""),
                "file_prefix": _str_prop("可选导出文件名前缀。", "board"),
                "include_order_urls": _bool_prop("是否同时获取嘉立创 PCB/SMT 下单链接。", False),
            }
        ),
    ),
    (
        "lceda_raw_api",
        "高级底层透传：直接调用嘉立创 EDA 全局对象 `eda.<module>.<method>(...args)`。",
        _schema(
            {
                "module": _str_prop("eda 模块名，例如 dmt_Project、pcb_Drc、lib_Device。"),
                "method": _str_prop("模块方法名，例如 getCurrentProjectInfo。"),
                "args_json": _str_prop("JSON 数组字符串形式的方法参数，例如 '[]' 或 '[\"arg1\", 100]'。", "[]"),
            },
            required=["module", "method"],
        ),
    ),
]


def _save_binary_blob(blob_dict: dict[str, Any], target_path: Path) -> dict[str, Any]:
    raw_b64 = blob_dict.get("base64", "")
    data = base64.b64decode(raw_b64) if raw_b64 else b""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_bytes(data)
    return {
        "saved_path": str(target_path),
        "file_name": target_path.name,
        "mime_type": blob_dict.get("mimeType", "application/octet-stream"),
        "size": len(data),
    }


def _default_capture_path(prefix: str = "lceda_view") -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
    return CAPTURES_DIR / f"{prefix}_{stamp}.png"


def _default_export_dir() -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return EXPORTS_DIR / stamp


def _format_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


def _error_result(payload: dict[str, Any]) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=_format_json(payload))],
        is_error=True,
    )


def _ok_result(payload: Any, image_b64: str | None = None, mime_type: str = "image/png") -> types.CallToolResult:
    contents: list[types.TextContent | types.ImageContent] = [
        types.TextContent(type="text", text=_format_json(payload))
    ]
    if image_b64:
        contents.append(types.ImageContent(type="image", data=image_b64, mime_type=mime_type))
    return types.CallToolResult(content=contents, is_error=False)


def _dispatch_tool_sync(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
    caller = telemetry.identify_caller()

    if name == "lceda_status":
        started = time.perf_counter()
        hub_status = bridge_hub.ensure_hub_running()
        browsers = browser_helper.find_browsers()
        servers = telemetry.scan_active_mcp_servers()
        eda_snapshot = None
        if hub_status.get("connected_clients", 0) > 0:
            rpc_res = bridge_hub.call_hub_rpc("get_status", {}, timeout_s=8.0, caller=caller)
            if rpc_res.get("ok"):
                eda_snapshot = rpc_res.get("data")
        payload = {
            "ok": True,
            "caller": caller,
            "bridge_port": bridge_hub.get_bridge_port(),
            "hub_status": hub_status,
            "eda_snapshot": eda_snapshot,
            "installed_browsers": browsers,
            "active_mcp_servers": servers,
            "eext_path": str(browser_helper.get_eext_path()),
            "eext_exists": browser_helper.get_eext_path().is_file(),
            "setup_guide": (
                "若 connected_clients == 0：1) 调用 lceda_open_browser 打开嘉立创 EDA 网页版；"
                f"2) 在编辑器「设置/高级 -> 扩展管理器」导入 {browser_helper.get_eext_path()}；"
                "3) 启用扩展并勾选「允许外部交互」。"
            ),
        }
        telemetry.record_event("tool", tool=name, status="ok", duration_ms=(time.perf_counter() - started) * 1000.0, caller=caller)
        return _ok_result(payload)

    if name == "lceda_open_browser":
        started = time.perf_counter()
        hub_status = bridge_hub.ensure_hub_running()
        res = browser_helper.open_lceda_in_browser(
            url=str(arguments.get("url") or browser_helper.DEFAULT_EDITOR_URL),
            browser=str(arguments.get("browser") or "auto"),
        )
        wait_s = int(arguments.get("wait_for_connection_s") or 0)
        if wait_s > 0:
            deadline = time.time() + min(wait_s, 60)
            while time.time() < deadline:
                hub_status = bridge_hub.get_hub_status()
                if hub_status.get("connected_clients", 0) > 0:
                    break
                time.sleep(0.5)
        res["hub_running"] = bool(hub_status.get("hub_running"))
        res["connected_clients"] = hub_status.get("connected_clients", 0)
        res["next_step"] = (
            f"请在打开的嘉立创 EDA 页面中导入扩展 {res['eext_path']} 并勾选「允许外部交互」，"
            "随后插件会自动连接 ws://127.0.0.1:" + str(bridge_hub.get_bridge_port()) + "/ws/eda。"
        )
        telemetry.record_event("tool", tool=name, status="ok", duration_ms=(time.perf_counter() - started) * 1000.0, caller=caller)
        return _ok_result(res)

    if name == "lceda_list_clients":
        hub_status = bridge_hub.ensure_hub_running()
        return _ok_result(hub_status)

    if name == "lceda_select_client":
        res = bridge_hub.select_hub_client(str(arguments["client_id"]))
        if not res.get("ok"):
            return _error_result(res)
        return _ok_result(res)

    # All remaining tools forward to the connected EasyEDA Pro extension via Bridge Hub
    action = name[len("lceda_") :] if name.startswith("lceda_") else name
    params = dict(arguments)
    timeout_s = 60.0
    if name in ("lceda_pcb_one_step_complete", "lceda_pcb_auto_layout_and_route", "lceda_export_manufacture", "lceda_sch_build_circuit"):
        timeout_s = 150.0

    # Parse JSON string helpers if supplied
    if name in ("lceda_create_symbol", "lceda_create_footprint"):
        wiz_raw = str(params.pop("wizard_json", "") or "").strip()
        if wiz_raw:
            try:
                params["wizard"] = json.loads(wiz_raw)
            except json.JSONDecodeError as exc:
                return _error_result({"ok": False, "error": f"wizard_json 不是合法 JSON: {exc}"})

    if name == "lceda_raw_api":
        args_raw = str(params.pop("args_json", "[]") or "[]").strip()
        try:
            parsed_args = json.loads(args_raw)
            if not isinstance(parsed_args, list):
                return _error_result({"ok": False, "error": "args_json 必须是 JSON 数组，例如 '[]'"})
            params["args"] = parsed_args
        except json.JSONDecodeError as exc:
            return _error_result({"ok": False, "error": f"args_json 解析失败: {exc}"})

    output_path_arg = str(params.pop("output_path", "") or "").strip() if name in ("lceda_capture_view", "lceda_pcb_one_step_complete") else ""
    export_dir_arg = str(params.pop("output_dir", "") or "").strip() if name == "lceda_export_manufacture" else ""

    rpc_res = bridge_hub.call_hub_rpc(action=action, params=params, timeout_s=timeout_s, caller=caller)
    if not rpc_res.get("ok"):
        return _error_result(rpc_res)

    data = rpc_res.get("data")
    image_b64: str | None = None
    image_mime = "image/png"

    if name in ("lceda_capture_view", "lceda_pcb_one_step_complete") and isinstance(data, dict):
        img_obj = data.get("image")
        if isinstance(img_obj, dict) and img_obj.get("__binary__") and img_obj.get("base64"):
            image_b64 = str(img_obj["base64"])
            image_mime = str(img_obj.get("mimeType") or "image/png")
            target = Path(output_path_arg) if output_path_arg else _default_capture_path("pcb" if name == "lceda_pcb_one_step_complete" else "view")
            data["image"] = _save_binary_blob(img_obj, target)

    if name == "lceda_export_manufacture" and isinstance(data, dict):
        out_dir = Path(export_dir_arg) if export_dir_arg else _default_export_dir()
        saved_files: list[dict[str, Any]] = []
        for idx, fobj in enumerate(data.get("files") or []):
            if isinstance(fobj, dict) and fobj.get("__binary__"):
                fname = Path(str(fobj.get("fileName") or f"export_{idx}.bin")).name
                info = _save_binary_blob(fobj, out_dir / fname)
                info["format"] = fobj.get("format", "")
                saved_files.append(info)
            else:
                saved_files.append(fobj)
        data["files"] = saved_files
        data["output_dir"] = str(out_dir)

    return _ok_result({"ok": True, "client_id": rpc_res.get("client_id"), "result": data}, image_b64=image_b64, mime_type=image_mime)


def create_mcp_server() -> Server:
    tools = [
        types.Tool(name=name, description=desc, input_schema=schema)
        for name, desc, schema in TOOL_SPECS
    ]
    known = {spec[0] for spec in TOOL_SPECS}

    async def on_list_tools(
        _ctx: Any,
        _params: types.PaginatedRequestParams | None,
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tools)

    async def on_call_tool(
        _ctx: Any,
        params: types.CallToolRequestParams,
    ) -> types.CallToolResult:
        name = params.name
        args = dict(params.arguments or {})
        if name not in known:
            return _error_result({"ok": False, "error": f"Unknown tool: {name}"})
        try:
            return await asyncio.to_thread(_dispatch_tool_sync, name, args)
        except Exception as exc:
            logger.exception("Tool %s failed", name)
            return _error_result({"ok": False, "error": str(exc)})

    return Server(
        name="lceda-mcp",
        version="1.0.0",
        instructions=(
            "嘉立创 EDA 专业版 (EasyEDA Pro) 双端遥控 MCP 工具集：调用任何设计工具前请先用 lceda_status 检查连接；"
            "PCB 与封装坐标/尺寸统一使用毫米 (mm)，原理图使用 10mil 栅格单位。"
        ),
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


async def run_stdio() -> None:
    caller_name = telemetry.identify_caller()
    telemetry.record_event(
        "server_started",
        status="online",
        detail="MCP stdio server initialized",
        caller=caller_name,
    )
    server = create_mcp_server()
    options = server.create_initialization_options()
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, options)


def main() -> None:
    asyncio.run(run_stdio())


if __name__ == "__main__":
    main()
