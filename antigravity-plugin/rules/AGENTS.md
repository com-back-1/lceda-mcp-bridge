# 嘉立创 EDA 专业版插件操作规范

- 调用任何元器件、原理图或 PCB 设计工具前，先调用 `lceda_status` 检查本地桥接中心与嘉立创 EDA 浏览器/客户端连接状态；若 `connected_clients == 0`，可先调用 `lceda_open_browser` 打开 `https://pro.lceda.cn/editor`，并明确告知用户导入 `<PATH_TO_LCEDA_MCP>\eext\lceda-ai-bridge.eext` 且在扩展管理器中勾选**允许外部交互**。
- **单位严格区分**：所有 PCB 与封装尺寸、坐标、线宽、孔径均使用 **毫米 (mm)**（插件内部自动换算为 `mil`）；所有原理图坐标与符号尺寸均使用嘉立创 EDA 原生 **10mil 栅格单位**（`10 = 100mil = 2.54mm`）。
- 优先通过 `lceda_search_devices`（支持立创编号 `lcsc_ids` 如 `C2040`）复用标准库器件；仅在需要定制器件时使用 `lceda_design_component`。
- 原理图完成后运行 `lceda_sch_run_drc` 检查 ERC；PCB 布局布线或执行 `lceda_pcb_one_step_complete` 后，必须结合 DRC 结果与 `lceda_capture_view` 截图核对电路板外观与飞线状态。
