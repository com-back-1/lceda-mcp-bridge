# lceda-mcp-bridge

**English** | [简体中文](./README.zh-CN.md)

Dual-client **Model Context Protocol (MCP)** server and WebSocket browser bridge for **EasyEDA Pro (嘉立创 EDA 专业版)**. It enables both **Antigravity** and **DeepSeek Harness (DSH)** desktop/web clients to control the same EasyEDA Pro browser tab or desktop editor concurrently—from **custom component design (symbol + footprint + device)** to **schematic capture & ERC**, **one-step PCB layout/routing/copper pour & DRC**, **visual view capture**, and **`.epro` / PDF / Gerber / BOM / CPL export**.

---

## Architecture

```text
Antigravity (MCP stdio) ──────┐
                              ├──> Shared Local Bridge Hub (127.0.0.1:18570)
DeepSeek Harness (MCP stdio) ─┘                 ▲
                                                │ WebSocket (/ws/eda)
                                                ▼
                      EasyEDA Pro (.eext: lceda-ai-bridge v1.1.0)
                      Browser (https://pro.lceda.cn/editor) or Desktop
```

Using a shared local bridge hub eliminates WebSocket port conflicts when Antigravity and DeepSeek Harness run side by side.

---

## Key Features

- **34 MCP tools** strictly compliant with the DeepSeek Harness `dsh-tools` JSON Schema subset (no `anyOf`, `oneOf`, `allOf`, `$defs`, or `$ref`).
- **Auto-connecting EasyEDA Pro `.eext` extension (`v1.1.0`)**: compiles as a classic IIFE (`edaEsbuildExportName`), cleans stale socket IDs before reconnecting, auto-activates after editor load, and injects a top **AI 遥控桥接** menu.
- **Strict unit clarity**: PCB & footprint tools accept **millimeters (mm)** (converted to `mil` internally); schematic & symbol tools use native EasyEDA **10-mil grid** units (`10 = 2.54 mm`).
- **Clean schematic wiring**: `lceda_sch_build_circuit` supports `net_connections` (short orthogonal stubs to Power/Ground/NetPort) and automatic L-shape orthogonalization for diagonal wires.
- **One-step PCB completion**: `lceda_pcb_one_step_complete` saves the schematic, imports changes, draws the rounded board outline, runs auto-layout (with deterministic grid fallback), auto-routes, adds GND copper pour, runs DRC, saves, and returns a PNG screenshot.
- **Native project & manufacturing exports**: exports `.epro`, `.epro2`, schematic SVG/PNG/PDF, PCB PDF/PNG, Gerber ZIP, BOM CSV, CPL CSV, STEP, and netlists—plus optional JLCPCB order URLs.
- **Floating desktop status monitor**: `start-monitor.vbs` launches `monitor_ui.py` without a console window, showing Bridge Hub status, connected browser tabs, mounted AI client PIDs, one-click browser launch, and live call logs.

---

## Quick Start (Windows)

### 1. Clone & install

```powershell
git clone https://github.com/com-back-1/lceda-mcp-bridge.git
cd lceda-mcp-bridge
powershell -ExecutionPolicy Bypass -File .\install.ps1 -InstallDshSkill
```

`install.ps1` creates `.venv`, installs Python dependencies (`mcp`, `starlette`, `uvicorn`, `websockets`, `pillow`, `pyyaml`), rebuilds `eext/lceda-ai-bridge.eext` (if Node.js is installed), installs the Antigravity plugin into `%USERPROFILE%\.gemini\config\plugins\lceda\`, optionally installs the DeepSeek Harness skill, and prints the ready-to-paste `cordis.patch.yml` snippet.

### 2. Import the extension into EasyEDA Pro (30 seconds)

1. Open `https://pro.lceda.cn/editor` (or EasyEDA Pro desktop client) and sign in.
2. Go to **Advanced / Settings → Extensions Manager → Import** and select `eext\lceda-ai-bridge.eext`.
3. Enable **AI 遥控桥接 (Antigravity & DeepSeek)** and turn ON **Allow interaction with external (`允许外部交互`)**.

Once connected, launch `start-monitor.vbs` at any time to monitor connections and activity logs.

---

## DeepSeek Harness Configuration

Add the snippet printed by `install.ps1` (or adapt [`dsh-plugin-lceda/cordis.patch.yml`](./dsh-plugin-lceda/cordis.patch.yml)) to `~/.dsh/profiles/desktop/cordis.patch.yml` or `~/.dsh/profiles/web/cordis.patch.yml`. Tools are exposed under `mcp__lceda__*`.

---

## Tool Overview (34 Tools)

| Category | Tools |
| --- | --- |
| **Connection & Browser (4)** | `lceda_status`, `lceda_open_browser`, `lceda_list_clients`, `lceda_select_client` |
| **Project & Documents (6)** | `lceda_list_projects`, `lceda_create_project`, `lceda_open_project`, `lceda_get_project_tree`, `lceda_open_document`, `lceda_save_document` |
| **Library & Component Design (6)** | `lceda_list_libraries`, `lceda_search_devices`, `lceda_create_symbol`, `lceda_create_footprint`, `lceda_create_device`, `lceda_design_component` |
| **Schematic Design (7)** | `lceda_sch_place_component`, `lceda_sch_place_netflag`, `lceda_sch_draw_wire`, `lceda_sch_connect_pins`, `lceda_sch_list_components`, `lceda_sch_build_circuit`, `lceda_sch_run_drc` |
| **PCB & One-Step Flow (8)** | `lceda_pcb_import_changes`, `lceda_pcb_set_board_outline`, `lceda_pcb_list_components`, `lceda_pcb_move_component`, `lceda_pcb_add_track_or_via`, `lceda_pcb_add_copper_pour`, `lceda_pcb_auto_layout_and_route`, `lceda_pcb_one_step_complete` |
| **Capture, Export & Raw API (3)** | `lceda_capture_view`, `lceda_export_manufacture`, `lceda_raw_api` |

---

## Compatibility Notes (Tested on EasyEDA Pro Web V4.1.128)

- `eda.pcb_Document.importChanges()` opens the **Confirm Import Information (`确认导入信息`)** modal; click **Apply Changes (`应用修改`)** once in the editor.
- `eda.sch_ManufactureData.getPdfFile` is absent in V4.1.128; export `sch_svg` (native vector SVG) and print/convert to A4 vector PDF for lossless schematic PDFs.
- EasyEDA Pro may append the file extension automatically during export (e.g., `.epro.epro`); downstream callers should normalize double extensions when saving.

---

## Development & Tests

```powershell
# Rebuild the EasyEDA Pro .eext extension (runs `node --check`)
.\.venv\Scripts\python.exe .\eext\build_eext.py

# Run schema, Node.js sandbox, and concurrent dual-client E2E tests
.\.venv\Scripts\python.exe -m unittest discover -s .\tests -v
```

---

## Repository Structure

- `eext/` — EasyEDA Pro extension source, manifest, build script, and packaged `lceda-ai-bridge.eext`
- `src/lceda_mcp/` — Shared WebSocket bridge hub, browser launcher, Win32 caller telemetry, and MCP stdio server
- `antigravity-plugin/` — Portable Antigravity plugin template (`plugin.json`, `rules/`, `skills/`)
- `dsh-plugin-lceda/` — Portable DeepSeek Harness bundle patch (`cordis.patch.yml`)
- `monitor_ui.py` & `start-monitor.vbs` — Floating desktop status monitor & windowless launcher
- `install.ps1` — One-click Windows installer
- `tests/test_lceda_mcp.py` — Schema, Node.js sandbox, and dual-client E2E test suite

---

## License

[MIT](./LICENSE) © 2026 com-back-1
