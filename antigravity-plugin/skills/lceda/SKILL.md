---
name: lceda
description: 连接浏览器与嘉立创 EDA 专业版（EasyEDA Pro），完成元器件设计（符号/封装/器件）、原理图绘制与 ERC、一键 PCB 布局布线铺铜、视图截图核对及 Gerber/BOM/CPL 生产文件导出。
---

# 嘉立创 EDA 专业版（EasyEDA Pro）一体化硬件设计工作流

本技能配合 `lceda-mcp` 工具集，支持在 **浏览器网页版 (`https://pro.lceda.cn/editor`)** 或桌面版中实现从元器件到成品 PCB 的全流程自动化。

## 1. 连接检查与浏览器准备
1. 调用 `lceda_status` 检查桥接中心（`127.0.0.1:18570`）与已连接的编辑器标签页。
2. 如果尚未连接：
   - 调用 `lceda_open_browser` 自动打开浏览器中的嘉立创 EDA 专业版；
   - 引导用户在编辑器顶部 **设置/高级 -> 扩展管理器** 导入 `<PATH_TO_LCEDA_MCP>\eext\lceda-ai-bridge.eext` 并勾选 **允许外部交互**；
   - 如果打开了多个标签页，用 `lceda_list_clients` 与 `lceda_select_client` 指定目标标签页。

## 2. 工程与元器件设计（Symbol + Footprint + Device）
- 新建或检查工程：`lceda_create_project` / `lceda_get_project_tree`。
- **优先检索现有库/立创商城器件**：调用 `lceda_search_devices`（传 `lcsc_ids: ["C2040"]` 或关键字 `query`）。
- **自定义元器件一步生成**：调用 `lceda_design_component`，传入：
  - `pins`（原理图引脚列表，`10mil` 单位，支持 `side: "left"|"right"` 自动排布）
  - `pads`（PCB 焊盘列表，**毫米 mm** 单位，支持贴片 `hole_diameter_mm: 0` 与通孔 `hole_diameter_mm > 0`）
  - 可选 `courtyard_width_mm` / `courtyard_height_mm` 自动生成顶层丝印框；工具会自动完成符号、封装与器件绑定。
- 也可分步调用 `lceda_create_symbol`、`lceda_create_footprint`、`lceda_create_device`（支持传入官方向导 `wizard_json`）。

## 3. 原理图绘制与 ERC 检查
- **批量建图**：优先使用 `lceda_sch_build_circuit` 一次性放置元件（`components`）、电源/地标识（`netflags`）、引脚拉短线挂网（`net_connections`，整洁无长交叉线）、引脚连线或网络端口（`connections`，自动将斜线正交化为 L 形导线）、保存并执行 ERC。
- **单步微调**：`lceda_sch_place_component`、`lceda_sch_place_netflag`、`lceda_sch_connect_pins`、`lceda_sch_draw_wire`、`lceda_sch_list_components`。
- **检查与网表**：调用 `lceda_sch_run_drc` 确认原理图 ERC 错误为 0 后再转入 PCB。

## 4. 电路板 / PCB 一步完成
- 直接调用 `lceda_pcb_one_step_complete`（推荐），单次完成：
  1. 保存原理图并自动创建/打开 PCB，执行 `importChanges` 同步网表与封装；
  2. 设置铜层数（如 2 层/4 层）与圆角矩形板框（`width_mm`, `height_mm`, `corner_radius_mm`）；
  3. 自动布局（含网格自动排布兜底，防止官方自动布局异常中断）；
  4. 自动布线；
  5. 可选底/顶层大面积铺铜（如 `copper_pour_net: "GND"`, `copper_pour_layer: "bottom"`）并重铺铜区；
  6. 执行 DRC 校验 + 统计剩余飞线 + 保存并自动截图返回。
- 若需手动精细调整，可使用 `lceda_pcb_list_components`、`lceda_pcb_move_component`、`lceda_pcb_add_track_or_via`、`lceda_pcb_add_copper_pour`、`lceda_pcb_auto_layout_and_route`。

## 5. 视觉核对与生产打样导出
- 随时调用 `lceda_capture_view` 截取当前原理图或 PCB 画面，检查元件碰撞、飞线残留与丝印可读性。
- 设计确认无误后，调用 `lceda_export_manufacture`（支持 `epro`/`epro2` 工程文件、`sch_pdf`/`sch_svg`/`sch_png`/`sch_bom` 原理图导出、`gerber`/`bom`/`cpl`/`step`/`pdf`/`png`/`netlist` PCB 生产文件），并可选开启 `include_order_urls: true` 获取嘉立创打样/SMT 下单入口。
