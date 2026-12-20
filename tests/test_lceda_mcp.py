"""Comprehensive unit, Node.js sandbox, and dual-client concurrent E2E tests for lceda-mcp."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from typing import Any

import uvicorn
import websockets
import yaml
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from lceda_mcp import bridge_hub  # noqa: E402
from lceda_mcp.server import TOOL_SPECS  # noqa: E402

FORBIDDEN_SCHEMA_KEYS = {"anyOf", "oneOf", "allOf", "$defs", "$ref", "patternProperties", "not"}

# Valid 1x1 transparent PNG
SAMPLE_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def _walk_schema_keys(node: Any, path: str = "root") -> list[str]:
    issues: list[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k in FORBIDDEN_SCHEMA_KEYS:
                issues.append(f"{path}.{k}")
            if k == "type" and v == "array" and "items" not in node:
                issues.append(f"{path}: array missing 'items'")
            issues.extend(_walk_schema_keys(v, f"{path}.{k}"))
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            issues.extend(_walk_schema_keys(item, f"{path}[{idx}]"))
    return issues


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class TestSchemasAndConfigs(unittest.TestCase):
    def test_tool_count_and_strict_dsh_schema_subset(self) -> None:
        self.assertEqual(len(TOOL_SPECS), 34)
        names = [spec[0] for spec in TOOL_SPECS]
        self.assertEqual(len(names), len(set(names)), "Duplicate tool names found")

        for name, desc, schema in TOOL_SPECS:
            self.assertTrue(name.startswith("lceda_"), f"Unexpected prefix: {name}")
            self.assertTrue(desc.strip(), f"Empty description for {name}")
            self.assertEqual(schema.get("type"), "object", f"{name} root must be object")
            issues = _walk_schema_keys(schema, name)
            self.assertEqual(issues, [], f"Forbidden schema construct in {name}: {issues}")

    def test_eext_package_and_manifest(self) -> None:
        eext_path = PROJECT_ROOT / "eext" / "lceda-ai-bridge.eext"
        self.assertTrue(eext_path.is_file(), "Missing built .eext file")
        with zipfile.ZipFile(eext_path, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("extension.json", names)
            self.assertIn("dist/index.js", names)
            manifest = json.loads(zf.read("extension.json").decode("utf-8"))
            self.assertEqual(manifest["name"], "lceda-ai-bridge")
            self.assertEqual(len(manifest["uuid"]), 32)
            self.assertIn("headerMenus", manifest)

    def test_antigravity_and_dsh_configs_valid(self) -> None:
        # Always validate repository's portable plugin templates
        repo_ag_plugin = json.loads(
            (PROJECT_ROOT / "antigravity-plugin" / "plugin.json").read_text(encoding="utf-8")
        )
        self.assertEqual(repo_ag_plugin["name"], "lceda")
        self.assertEqual(len(repo_ag_plugin["suggestedPrompts"]), 3)

        repo_ag_mcp = json.loads(
            (PROJECT_ROOT / "antigravity-plugin" / "mcp_config.example.json").read_text(encoding="utf-8")
        )
        self.assertIn("lceda-mcp", repo_ag_mcp["mcpServers"])

        patch_paths = [PROJECT_ROOT / "dsh-plugin-lceda" / "cordis.patch.yml"]

        # Also validate live host configs when installed locally
        home = Path.home()
        local_ag_plugin = home / ".gemini" / "config" / "plugins" / "lceda" / "plugin.json"
        if local_ag_plugin.is_file():
            ag_plugin = json.loads(local_ag_plugin.read_text(encoding="utf-8"))
            self.assertEqual(ag_plugin["name"], "lceda")
            self.assertEqual(len(ag_plugin["suggestedPrompts"]), 3)
        local_ag_mcp = home / ".gemini" / "config" / "plugins" / "lceda" / "mcp_config.json"
        if local_ag_mcp.is_file():
            ag_mcp = json.loads(local_ag_mcp.read_text(encoding="utf-8"))
            self.assertIn("lceda-mcp", ag_mcp["mcpServers"])

        for rel in (
            Path(".dsh/profiles/desktop/cordis.patch.yml"),
            Path(".dsh/profiles/web/cordis.patch.yml"),
        ):
            candidate = home / rel
            if candidate.is_file():
                patch_paths.append(candidate)

        for patch_path in patch_paths:
            parsed = yaml.safe_load(patch_path.read_text(encoding="utf-8"))
            self.assertIsInstance(parsed, list)
            inserts = [item["insert"] for item in parsed if isinstance(item, dict) and "insert" in item]
            flat_ids = [entry["id"] for group in inserts for entry in group]
            self.assertIn("mcp-lceda", flat_ids, f"mcp-lceda missing from {patch_path}")


class TestExtensionNodeSandbox(unittest.TestCase):
    def test_extension_logic_in_nodejs(self) -> None:
        node_script = r"""
const assert = require('assert');
const ext = require(process.argv[1]);

const calls = [];
const wsSent = [];
let wsMsgFn = null;
let wsConnFn = null;

function makePrim(id, extra) {
  const obj = {
    getState_PrimitiveId() { return id; },
    ...extra,
  };
  return obj;
}

class MockFile {
  constructor(name, type, buf) {
    this.name = name;
    this.type = type;
    this._buf = buf;
    this.size = buf.byteLength;
  }
  async arrayBuffer() { return this._buf; }
}

global.eda = {
  sys_WebSocket: {
    register(id, uri, onMsg, onConn) {
      calls.push(['ws.register', id, uri]);
      wsMsgFn = onMsg;
      wsConnFn = onConn;
    },
    send(id, data) { wsSent.push(JSON.parse(data)); },
    close(id) { calls.push(['ws.close', id]); },
  },
  sys_Environment: {
    isWeb: () => true,
    isClient: () => false,
    isJLCEDAProEdition: () => true,
    isEasyEDAProEdition: () => true,
    getEditorCurrentVersion: () => '2.2.40',
  },
  sys_Message: { showToastMessage: () => {} },
  sys_Storage: { getExtensionAllUserConfigs: () => ({}) },
  dmt_Project: {
    getCurrentProjectInfo: async () => ({ uuid: 'proj-1', friendlyName: 'DemoBoard' }),
  },
  dmt_Board: {
    getCurrentBoardInfo: async () => ({ name: 'Board1' }),
  },
  dmt_Pcb: {
    getAllPcbsInfo: async () => [{ uuid: 'pcb-1' }],
  },
  dmt_Schematic: {
    getAllSchematicPagesInfo: async () => [{ uuid: 'sch-page-1' }],
  },
  dmt_SelectControl: {
    getCurrentDocumentInfo: async () => ({ documentType: 3, uuid: 'pcb-1', tabId: 'tab-1' }),
  },
  dmt_EditorControl: {
    openDocument: async (u) => 'tab-' + u,
    waitForDocumentReady: async () => true,
    getCurrentRenderedAreaImage: async () => new MockFile('view.png', 'image/png', Uint8Array.from([137, 80, 78, 71]).buffer),
  },
  lib_LibrariesList: {
    getPersonalLibraryUuid: async () => 'lib-personal',
    getSystemLibraryUuid: async () => 'lib-system',
    getProjectLibraryUuid: async () => 'lib-project',
    getFavoriteLibraryUuid: async () => 'lib-fav',
    getAllLibrariesList: async () => [],
  },
  lib_Symbol: {
    create: async () => 'sym-1',
    openInEditor: async () => 'tab-sym-1',
    get: async () => ({ uuid: 'sym-1', name: 'TEST_SYM' }),
  },
  lib_Footprint: {
    create: async () => 'fp-1',
    openInEditor: async () => 'tab-fp-1',
    get: async () => ({ uuid: 'fp-1', name: 'TEST_FP' }),
  },
  lib_Device: {
    create: async (_lib, name, _cls, assoc) => {
      calls.push(['lib_Device.create', name, assoc]);
      return 'dev-1';
    },
    get: async () => ({ uuid: 'dev-1', name: 'TEST_DEV' }),
    getByLcscIds: async (ids) => ids.map(id => ({ uuid: 'dev-' + id, lcscId: id })),
  },
  sch_Document: {
    save: async () => true,
  },
  sch_PrimitiveRectangle: {
    create: async () => makePrim('rect-1', {}),
  },
  sch_PrimitivePin: {
    create: async (_x, _y, num, name) => makePrim('pin-' + num, { getState_PinNumber: () => num, getState_PinName: () => name }),
  },
  sch_PrimitiveComponent: {
    create: async (_dev, x, y) => makePrim('sch-comp-1', { getState_X: () => x, getState_Y: () => y, getState_Designator: () => 'U1' }),
    modify: async (id) => makePrim(id, { getState_Designator: () => 'U1', getState_X: () => 100, getState_Y: () => 200 }),
    getAll: async () => [makePrim('sch-comp-1', { getState_Designator: () => 'U1' }), makePrim('sch-comp-2', { getState_Designator: () => 'R1' })],
    getAllPinsByPrimitiveId: async (id) => id === 'sch-comp-1'
      ? [makePrim('p1', { getState_PinNumber: () => '1', getState_PinName: () => 'OUT', getState_X: () => 100, getState_Y: () => 200 })]
      : [makePrim('p2', { getState_PinNumber: () => '1', getState_PinName: () => 'IN', getState_X: () => 300, getState_Y: () => 250 })],
    createNetFlag: async (ident, net) => makePrim('nf-1', { getState_Net: () => net }),
    createNetPort: async (dir, net) => makePrim('np-1', { getState_Net: () => net }),
  },
  sch_PrimitiveWire: {
    create: async (pts, net) => {
      calls.push(['sch_Wire.create', pts, net]);
      return makePrim('wire-1', { getState_Net: () => net || '' });
    },
  },
  sch_Drc: {
    check: async () => [],
  },
  pcb_Document: {
    importChanges: async () => true,
    autoLayout: async () => ({ ok: true }),
    autoRouting: async () => ({ ok: true, routed: 4 }),
    getRatlines: async () => ({ total: 0, items: [] }),
    save: async () => true,
    zoomToBoardOutline: async () => true,
  },
  pcb_Layer: {
    setTheNumberOfCopperLayers: async (n) => { calls.push(['copperLayers', n]); return true; },
  },
  pcb_MathPolygon: {
    createPolygon: (arr) => { calls.push(['createPolygon', arr]); return { src: arr }; },
  },
  pcb_PrimitivePolyline: {
    getAll: async () => [],
    delete: async () => true,
    create: async (_net, layer, _poly) => { calls.push(['outline', layer]); return makePrim('poly-1', {}); },
  },
  pcb_PrimitivePad: {
    create: async (layer, num, xMil, yMil) => {
      calls.push(['pad', layer, num, xMil, yMil]);
      return makePrim('pad-' + num, {});
    },
  },
  pcb_PrimitiveComponent: {
    getAll: async () => [makePrim('pcb-c1', { getState_Designator: () => 'U1', getState_X: () => 1000, getState_Y: () => 1000 })],
  },
  pcb_PrimitivePour: {
    create: async (net, layer) => { calls.push(['pour', net, layer]); return makePrim('pour-1', {}); },
    rebuildAllCopperRegions: async () => [makePrim('poured-1', {})],
  },
  pcb_Drc: {
    check: async () => [],
  },
  pcb_ManufactureData: {
    getGerberFile: async () => new MockFile('gerber.zip', 'application/zip', Uint8Array.from([80, 75, 3, 4]).buffer),
    getBomFile: async () => new MockFile('bom.csv', 'text/csv', Buffer.from('Designator,Value\nU1,ESP32\n')),
  },
  sch_ManufactureData: {
    getPdfFile: async (name) => new MockFile(name || 'sch.pdf', 'application/pdf', Buffer.from('%PDF-1.4\n')),
  },
  sys_FileManager: {
    getProjectFile: async (name) => new MockFile(name || 'proj.epro', 'application/octet-stream', Uint8Array.from([80, 75, 3, 4]).buffer),
  },
};

(async () => {
  ext.activate();
  assert.strictEqual(calls[0][0], 'ws.close');
  assert.strictEqual(calls[1][0], 'ws.register');
  await wsConnFn();
  assert.strictEqual(wsSent[0].type, 'hello');

  // 1. Design component (check mm -> mil conversion for 2.54mm = 100mil)
  const devRes = await ext._actions.design_component({
    name: 'MY_IC',
    pins: [{ number: '1', name: 'VCC', side: 'left', type: 'Power' }, { number: '2', name: 'GND', side: 'right', type: 'Ground' }],
    pads: [{ number: '1', x_mm: 2.54, y_mm: 0, width_mm: 1.0, height_mm: 1.5 }],
  });
  assert.strictEqual(devRes.device.deviceUuid, 'dev-1');
  const padCall = calls.find(c => c[0] === 'pad');
  assert(Math.abs(padCall[3] - 100) < 0.01, '2.54mm must convert to 100mil');

  // 2. Build circuit (check orthogonalization of diagonal wire + net_connections)
  const schRes = await ext._actions.sch_build_circuit({
    components: [{ lcsc_id: 'C2040', designator: 'U1', x: 100, y: 200 }],
    netflags: [{ kind: 'net_flag', identification: 'Power', net: 'VCC', x: 100, y: 150 }],
    net_connections: [{ designator: 'U1', pin: '1', net: 'VCC_IN', kind: 'power', stub_dy: -20 }],
    connections: [{ from_designator: 'U1', from_pin: '1', to_designator: 'R1', to_pin: '1', net: 'SIG' }],
  });
  assert.strictEqual(schRes.placedCount, 1);
  assert.strictEqual(schRes.netConnectionCount, 1);
  const wireCall = calls.find(c => c[0] === 'sch_Wire.create' && c[2] === 'SIG');
  assert.deepStrictEqual(wireCall[1], [100, 200, 300, 200, 300, 250]);

  // 3. One-step PCB completion
  const pcbRes = await ext._actions.pcb_one_step_complete({
    width_mm: 50,
    height_mm: 40,
    copper_layers: 2,
    copper_pour_net: 'GND',
  });
  assert.strictEqual(pcbRes.drcPassed, true);
  assert.strictEqual(pcbRes.remainingRatlines, 0);
  assert.strictEqual(pcbRes.image.__binary__, true);
  const outlineCall = calls.find(c => c[0] === 'outline');
  assert.strictEqual(outlineCall[1], 11);

  // 4. Export manufacture + epro + sch_pdf
  const expRes = await ext._actions.export_manufacture({ formats: ['epro', 'sch_pdf', 'gerber', 'bom'], file_prefix: 'lm317' });
  assert.strictEqual(expRes.fileCount, 4);
  assert.strictEqual(expRes.files[0].__binary__, true);
  assert.strictEqual(expRes.files[0].format, 'epro');
  assert.strictEqual(expRes.files[1].format, 'sch_pdf');
  ext.disconnectBridge();
  console.log('NODE_SANDBOX_OK');
})().catch(err => {
  console.error(err);
  process.exit(1);
});
"""
        dist_js = PROJECT_ROOT / "eext" / "dist" / "index.js"
        res = subprocess.run(
            ["node", "-e", node_script, str(dist_js)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"Node sandbox failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
        self.assertIn("NODE_SANDBOX_OK", res.stdout)


class TestDualClientConcurrencyE2E(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_antigravity_and_deepseek_clients(self) -> None:
        port = _free_port()
        app, hub_state = bridge_hub.create_hub_app()
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
        server = uvicorn.Server(config)
        hub_state.server = server

        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()

        # Wait until hub /health responds
        deadline = time.time() + 8.0
        while time.time() < deadline:
            st = bridge_hub.get_hub_status(port=port, timeout_s=0.5)
            if st.get("hub_running"):
                break
            await asyncio.sleep(0.1)
        else:
            self.fail("Bridge hub did not start in time")

        stop_mock = asyncio.Event()

        async def mock_eda_browser() -> None:
            uri = f"ws://127.0.0.1:{port}/ws/eda"
            async with websockets.connect(uri) as ws:
                welcome = json.loads(await ws.recv())
                assert welcome["type"] == "welcome"
                await ws.send(
                    json.dumps(
                        {
                            "type": "hello",
                            "clientId": "browser-edge-tab1",
                            "env": {"isWeb": True, "version": "2.2.40"},
                            "project": {"uuid": "p1", "name": "TestBoard"},
                            "activeDoc": {"documentType": 3, "uuid": "pcb-1"},
                        }
                    )
                )

                while not stop_mock.is_set():
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=0.2)
                    except asyncio.TimeoutError:
                        continue
                    msg = json.loads(raw)
                    if msg.get("type") == "ping":
                        await ws.send(json.dumps({"type": "pong"}))
                        continue
                    if msg.get("type") != "rpc_request":
                        continue
                    action = msg.get("action")
                    req_id = msg.get("id")
                    if action == "get_status":
                        data = {"clientId": "browser-edge-tab1", "project": {"name": "TestBoard"}}
                    elif action == "design_component":
                        data = {"device": {"deviceUuid": "dev-99"}, "params": msg.get("params")}
                    elif action == "sch_build_circuit":
                        data = {"placedCount": 2, "ercErrors": []}
                    elif action == "pcb_one_step_complete":
                        data = {
                            "drcPassed": True,
                            "drcErrorCount": 0,
                            "remainingRatlines": 0,
                            "image": {
                                "__binary__": True,
                                "fileName": "pcb_view.png",
                                "mimeType": "image/png",
                                "size": len(SAMPLE_PNG_BYTES),
                                "base64": base64.b64encode(SAMPLE_PNG_BYTES).decode("ascii"),
                            },
                        }
                    elif action == "export_manufacture":
                        data = {
                            "fileCount": 2,
                            "files": [
                                {
                                    "__binary__": True,
                                    "format": "gerber",
                                    "fileName": "board_gerber.zip",
                                    "mimeType": "application/zip",
                                    "size": 4,
                                    "base64": base64.b64encode(b"PK\x03\x04").decode("ascii"),
                                },
                                {
                                    "__binary__": True,
                                    "format": "bom",
                                    "fileName": "board_bom.csv",
                                    "mimeType": "text/csv",
                                    "size": 16,
                                    "base64": base64.b64encode(b"Designator,Value").decode("ascii"),
                                },
                            ],
                            "orderUrls": {},
                        }
                    else:
                        data = {"action": action, "ok": True}

                    await ws.send(json.dumps({"type": "rpc_response", "id": req_id, "ok": True, "data": data}))

        mock_task = asyncio.create_task(mock_eda_browser())
        await asyncio.sleep(0.35)

        py_exe = str(PROJECT_ROOT / ".venv" / "Scripts" / "python.exe")
        server_py = str(PROJECT_ROOT / "server.py")

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)

            async def run_client(caller_label: str, tag: str) -> None:
                env = dict(os.environ)
                env["LCEDA_BRIDGE_PORT"] = str(port)
                env["LCEDA_MCP_CALLER"] = caller_label
                params = StdioServerParameters(command=py_exe, args=[server_py], env=env)
                async with stdio_client(params) as (r, w):
                    async with ClientSession(r, w) as session:
                        await session.initialize()
                        tools_resp = await session.list_tools()
                        self.assertEqual(len(tools_resp.tools), 34)

                        st_res = await session.call_tool("lceda_status", {})
                        self.assertFalse(st_res.is_error)
                        st_json = json.loads(st_res.content[0].text)
                        self.assertEqual(st_json["hub_status"]["connected_clients"], 1)

                        dev_res = await session.call_tool(
                            "lceda_design_component",
                            {
                                "name": f"IC_{tag}",
                                "pins": [{"number": "1", "name": "VCC"}],
                                "pads": [{"number": "1", "x_mm": 0, "y_mm": 0, "width_mm": 1, "height_mm": 1}],
                            },
                        )
                        self.assertFalse(dev_res.is_error)

                        sch_res = await session.call_tool(
                            "lceda_sch_build_circuit",
                            {"components": [{"lcsc_id": "C2040", "designator": "U1", "x": 100, "y": 100}]},
                        )
                        self.assertFalse(sch_res.is_error)

                        png_out = tmp / f"pcb_{tag}.png"
                        pcb_res = await session.call_tool(
                            "lceda_pcb_one_step_complete",
                            {"width_mm": 50, "height_mm": 40, "output_path": str(png_out)},
                        )
                        self.assertFalse(pcb_res.is_error)
                        self.assertEqual(len(pcb_res.content), 2)
                        self.assertEqual(pcb_res.content[1].type, "image")
                        self.assertTrue(png_out.is_file())
                        self.assertEqual(png_out.read_bytes(), SAMPLE_PNG_BYTES)

                        exp_dir = tmp / f"exports_{tag}"
                        exp_res = await session.call_tool(
                            "lceda_export_manufacture",
                            {"formats": ["gerber", "bom"], "output_dir": str(exp_dir)},
                        )
                        self.assertFalse(exp_res.is_error)
                        self.assertTrue((exp_dir / "board_gerber.zip").is_file())
                        self.assertTrue((exp_dir / "board_bom.csv").is_file())

            # Run Antigravity and DeepSeek Harness clients simultaneously!
            await asyncio.gather(
                run_client("Antigravity", "ag"),
                run_client("DeepSeek Harness", "dsh"),
            )

        stop_mock.set()
        await mock_task
        server.should_exit = True
        thread.join(timeout=3.0)


if __name__ == "__main__":
    unittest.main()
