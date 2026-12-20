# lceda-mcp-bridge

[English](./README.md) | **简体中文**

面向 **嘉立创 EDA 专业版（EasyEDA Pro）** 的双端 **MCP（Model Context Protocol）** 服务端与浏览器 WebSocket 桥接插件。支持 **Antigravity** 与 **DeepSeek Harness（DSH）桌面端/网页端** 同时连接并遥控同一嘉立创 EDA 网页版或客户端标签页，实现从 **自定义元器件设计（符号 + 封装 + 器件）→ 原理图绘制与 ERC → PCB 一体化布局布线铺铜与 DRC → 视图截图核对 → `.epro` / PDF / Gerber / BOM / CPL 导出** 的全流程自动化。

---

## 架构概览

```text
Antigravity (MCP stdio) ──────┐
                              ├──> 共享本地桥接中心 (127.0.0.1:18570)
DeepSeek Harness (MCP stdio) ─┘                 ▲
                                                │ WebSocket (/ws/eda)
                                                ▼
                      嘉立创 EDA 专业版扩展 (lceda-ai-bridge v1.1.0 .eext)
                      浏览器网页版 (https://pro.lceda.cn/editor) 或桌面客户端
```

通过共享本地桥接中心（`bridge_hub.py`）解耦双端连接，避免 Antigravity 与 DeepSeek Harness 同时挂载时争抢 WebSocket 端口。

---

## 核心特性

- **34 个 MCP 工具**，严格遵循 DeepSeek Harness `dsh-tools` JSON Schema 子集（不使用 `anyOf`、`oneOf`、`allOf`、`$defs`、`$ref`）。
- **自动重连的 `.eext` 扩展（v1.1.0）**：按嘉立创 EDA 加载器要求编译为经典 IIFE（`edaEsbuildExportName`），加载后自动启动连接、重连前清理旧连接 ID、防卡死复位计时器，并在顶部菜单注入 **AI 遥控桥接**。
- **单位严格区分**：PCB 与封装参数统一使用 **毫米 (mm)**（内部自动换算为 `mil`）；原理图与符号使用原生 **10mil 栅格单位**（`10 = 2.54mm`）。
- **整洁原理图连线**：`lceda_sch_build_circuit` 新增 `net_connections`（按位号与引脚拉短线挂到电源/地/网络端口，减少交叉线），并对斜线自动做 L 形正交化。
- **电路板 / PCB 一步完成**：`lceda_pcb_one_step_complete` 自动保存原理图、同步导入变更、绘制圆角板框、自动布局（含网格兜底）、自动布线、铺设 `GND` 铜皮、运行 DRC、保存并截图返回。
- **完整工程与生产资料导出**：支持 `epro`、`epro2`、原理图 `sch_svg`/`sch_png`/`sch_pdf`、PCB `pdf`/`png`、`gerber`、`bom`、`cpl`、`step`、`netlist` 以及嘉立创下单链接。
- **悬浮桌面监控面板**：双击 `start-monitor.vbs` 无黑框启动 `monitor_ui.py`，实时显示桥接中心、已连接浏览器标签页、双端进程 PID、一键打开网页版、复制扩展路径与调用日志。

---

## 快速上手（Windows）

### 1. 克隆并一键安装

```powershell
git clone https://github.com/com-back-1/lceda-mcp-bridge.git
cd lceda-mcp-bridge
powershell -ExecutionPolicy Bypass -File .\install.ps1 -InstallDshSkill
```

`install.ps1` 会自动创建 `.venv`、安装依赖（`mcp`、`starlette`、`uvicorn`、`websockets`、`pillow`、`pyyaml`）、重建 `eext/lceda-ai-bridge.eext`（如本机装有 Node.js）、安装 Antigravity 插件到 `%USERPROFILE%\.gemini\config\plugins\lceda\`、可选安装 DeepSeek Harness 技能，并输出可直接粘贴的 `cordis.patch.yml` 配置片段。

### 2. 导入嘉立创 EDA 扩展（约 30 秒）

1. 打开 `https://pro.lceda.cn/editor`（或桌面客户端）并登录账号。
2. 顶部菜单进入 **高级 / 设置 → 扩展管理器 → 导入**，选择 `eext\lceda-ai-bridge.eext`。
3. 启用 **AI 遥控桥接 (Antigravity & DeepSeek)**，并务必勾选 **允许外部交互**。

日常可随时双击 `start-monitor.vbs` 查看连接状态与调用日志。

---

## DeepSeek Harness 配置

将 `install.ps1` 打印的 YAML 片段（或参考 [`dsh-plugin-lceda/cordis.patch.yml`](./dsh-plugin-lceda/cordis.patch.yml)）添加到 `~/.dsh/profiles/desktop/cordis.patch.yml` 或 `~/.dsh/profiles/web/cordis.patch.yml`。工具在 DSH 中以 `mcp__lceda__*` 命名暴露。

---

## 34 个 MCP 工具一览

| 分类 | 工具列表 |
| --- | --- |
| **连接与浏览器（4）** | `lceda_status`、`lceda_open_browser`、`lceda_list_clients`、`lceda_select_client` |
| **工程与文档（6）** | `lceda_list_projects`、`lceda_create_project`、`lceda_open_project`、`lceda_get_project_tree`、`lceda_open_document`、`lceda_save_document` |
| **库与元器件设计（6）** | `lceda_list_libraries`、`lceda_search_devices`、`lceda_create_symbol`、`lceda_create_footprint`、`lceda_create_device`、`lceda_design_component` |
| **原理图设计（7）** | `lceda_sch_place_component`、`lceda_sch_place_netflag`、`lceda_sch_draw_wire`、`lceda_sch_connect_pins`、`lceda_sch_list_components`、`lceda_sch_build_circuit`、`lceda_sch_run_drc` |
| **PCB 与一步完成（8）** | `lceda_pcb_import_changes`、`lceda_pcb_set_board_outline`、`lceda_pcb_list_components`、`lceda_pcb_move_component`、`lceda_pcb_add_track_or_via`、`lceda_pcb_add_copper_pour`、`lceda_pcb_auto_layout_and_route`、`lceda_pcb_one_step_complete` |
| **截图、导出与底层透传（3）** | `lceda_capture_view`、`lceda_export_manufacture`、`lceda_raw_api` |

---

## 实测兼容说明（嘉立创 EDA 专业版网页版 V4.1.128）

- `eda.pcb_Document.importChanges()` 会弹出 **「确认导入信息」** 窗口，点击一次 **应用修改** 即可完成器件与网络导入。
- V4.1.128 网页版中 `eda.sch_ManufactureData.getPdfFile` 不可用；推荐导出原生矢量 `sch_svg` 后转制 A4 矢量 PDF。
- 导出接口可能自动附加扩展名（如 `.epro.epro`），调用端重命名规范化即可。

---

## 重新构建与运行测试

```powershell
# 重新构建 .eext 扩展包（含 node --check 语法校验）
.\.venv\Scripts\python.exe .\eext\build_eext.py

# 运行 Schema、Node.js 沙盒与双端并发 E2E 测试
.\.venv\Scripts\python.exe -m unittest discover -s .\tests -v
```

---

## 开源协议

[MIT](./LICENSE) © 2026 com-back-1
