"""Shared local WebSocket Bridge Hub for EasyEDA Pro (嘉立创 EDA 专业版).

Runs a lightweight Starlette/Uvicorn server on 127.0.0.1:18570 (configurable via
LCEDA_BRIDGE_PORT) so both Antigravity and DeepSeek Harness MCP stdio processes
can share a single persistent connection to the browser/client EasyEDA Pro tab(s).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from . import telemetry
from .browser_helper import get_eext_path

DEFAULT_BRIDGE_HOST = "127.0.0.1"
DEFAULT_BRIDGE_PORT = 18570
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def get_bridge_port() -> int:
    raw = os.environ.get("LCEDA_BRIDGE_PORT", "").strip()
    if raw.isdigit():
        return int(raw)
    return DEFAULT_BRIDGE_PORT


def get_bridge_base_url(port: int | None = None) -> str:
    p = port if port is not None else get_bridge_port()
    return f"http://{DEFAULT_BRIDGE_HOST}:{p}"


@dataclass
class ClientSession:
    client_id: str
    websocket: WebSocket
    connected_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    env: dict[str, Any] = field(default_factory=dict)
    project: dict[str, Any] | None = None
    active_doc: dict[str, Any] | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pending: dict[str, asyncio.Future[Any]] = field(default_factory=dict)

    def to_public_dict(self, is_active: bool = False) -> dict[str, Any]:
        return {
            "client_id": self.client_id,
            "is_active": is_active,
            "connected_at": self.connected_at,
            "last_seen": self.last_seen,
            "env": self.env,
            "project": self.project,
            "active_doc": self.active_doc,
        }


class BridgeHubState:
    def __init__(self) -> None:
        self.started_at = time.time()
        self.clients: dict[str, ClientSession] = {}
        self.active_client_id: str | None = None
        self.server: uvicorn.Server | None = None

    def pick_client(self, requested_id: str | None = None) -> ClientSession | None:
        if requested_id:
            return self.clients.get(requested_id)
        if self.active_client_id and self.active_client_id in self.clients:
            return self.clients[self.active_client_id]
        if self.clients:
            first_id = next(iter(self.clients))
            self.active_client_id = first_id
            return self.clients[first_id]
        return None

    def remove_client(self, client_id: str) -> None:
        sess = self.clients.pop(client_id, None)
        if sess is not None:
            for fut in sess.pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError(f"EasyEDA Pro client '{client_id}' disconnected"))
            sess.pending.clear()
        if self.active_client_id == client_id:
            self.active_client_id = next(iter(self.clients), None)


def create_hub_app(hub_state: BridgeHubState | None = None) -> tuple[Starlette, BridgeHubState]:
    state = hub_state or BridgeHubState()

    async def health(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "ok": True,
                "pid": os.getpid(),
                "uptime_s": round(time.time() - state.started_at, 2),
                "connected_clients": len(state.clients),
                "active_client_id": state.active_client_id,
            }
        )

    async def status(_request: Request) -> JSONResponse:
        clients_info = [
            sess.to_public_dict(is_active=(cid == state.active_client_id))
            for cid, sess in state.clients.items()
        ]
        eext_path = get_eext_path()
        return JSONResponse(
            {
                "hub_running": True,
                "pid": os.getpid(),
                "uptime_s": round(time.time() - state.started_at, 2),
                "connected_clients": len(clients_info),
                "active_client_id": state.active_client_id,
                "clients": clients_info,
                "eext_path": str(eext_path),
                "eext_exists": eext_path.is_file(),
            }
        )

    async def select_client(request: Request) -> JSONResponse:
        body = await request.json()
        cid = str(body.get("client_id", "")).strip()
        if cid not in state.clients:
            return JSONResponse({"ok": False, "error": f"Client '{cid}' is not connected"}, status_code=404)
        state.active_client_id = cid
        return JSONResponse({"ok": True, "active_client_id": cid})

    async def rpc(request: Request) -> JSONResponse:
        started = time.perf_counter()
        try:
            body = await request.json()
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"Invalid JSON body: {exc}"}, status_code=400)

        action = str(body.get("action", "")).strip()
        params = body.get("params")
        if params is None:
            params = {}
        requested_cid = body.get("client_id") or None
        timeout_s = float(body.get("timeout_s") or 60.0)
        caller = str(body.get("caller") or "Unknown")

        if not action:
            return JSONResponse({"ok": False, "error": "Missing 'action'"}, status_code=400)

        session = state.pick_client(requested_cid)
        if session is None:
            dur = (time.perf_counter() - started) * 1000.0
            telemetry.record_event("rpc", tool=action, status="unconnected", duration_ms=dur, detail="No EasyEDA Pro client connected", caller=caller)
            return JSONResponse(
                {
                    "ok": False,
                    "not_connected": True,
                    "error": (
                        "尚未检测到已连接的嘉立创 EDA 专业版浏览器/客户端标签页。"
                        "请打开 https://pro.lceda.cn/editor 并确认已导入扩展 "
                        f"({get_eext_path()})、已勾选「允许外部交互」且处于连接状态。"
                    ),
                },
                status_code=503,
            )

        req_id = uuid.uuid4().hex
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()

        async with session.lock:
            session.pending[req_id] = fut
            try:
                await session.websocket.send_text(
                    json.dumps(
                        {
                            "type": "rpc_request",
                            "id": req_id,
                            "action": action,
                            "params": params,
                        },
                        ensure_ascii=False,
                    )
                )
                result = await asyncio.wait_for(fut, timeout=timeout_s)
                dur = (time.perf_counter() - started) * 1000.0
                if action != "ping":
                    telemetry.record_event("rpc", tool=action, status="ok", duration_ms=dur, detail=f"client={session.client_id}", caller=caller)
                return JSONResponse({"ok": True, "client_id": session.client_id, "data": result})
            except asyncio.TimeoutError:
                dur = (time.perf_counter() - started) * 1000.0
                telemetry.record_event("rpc", tool=action, status="timeout", duration_ms=dur, detail=f"timeout={timeout_s}s", caller=caller)
                return JSONResponse(
                    {"ok": False, "error": f"Action '{action}' timed out after {timeout_s}s"},
                    status_code=504,
                )
            except Exception as exc:
                dur = (time.perf_counter() - started) * 1000.0
                telemetry.record_event("rpc", tool=action, status="error", duration_ms=dur, detail=str(exc), caller=caller)
                return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
            finally:
                session.pending.pop(req_id, None)

    async def shutdown(_request: Request) -> JSONResponse:
        if state.server is not None:
            state.server.should_exit = True
        return JSONResponse({"ok": True, "shutting_down": True})

    async def ws_eda(websocket: WebSocket) -> None:
        await websocket.accept()
        temp_id = f"eda-{uuid.uuid4().hex[:8]}"
        session = ClientSession(client_id=temp_id, websocket=websocket)
        state.clients[temp_id] = session
        if state.active_client_id is None:
            state.active_client_id = temp_id

        await websocket.send_text(json.dumps({"type": "welcome", "clientId": temp_id}))
        telemetry.record_event("ws_connect", tool="bridge_hub", status="ok", detail=f"client={temp_id}", caller="EasyEDA Pro")

        try:
            while True:
                raw_text = await websocket.receive_text()
                session.last_seen = time.time()
                try:
                    msg = json.loads(raw_text)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                mtype = msg.get("type")
                if mtype == "hello":
                    new_id = str(msg.get("clientId") or temp_id).strip() or temp_id
                    if new_id != session.client_id:
                        old_id = session.client_id
                        state.clients.pop(old_id, None)
                        session.client_id = new_id
                        state.clients[new_id] = session
                        if state.active_client_id == old_id or state.active_client_id is None:
                            state.active_client_id = new_id
                    if isinstance(msg.get("env"), dict):
                        session.env = msg["env"]
                    session.project = msg.get("project")
                    session.active_doc = msg.get("activeDoc")
                elif mtype == "pong":
                    pass
                elif mtype == "rpc_response":
                    req_id = str(msg.get("id") or "")
                    fut = session.pending.get(req_id)
                    if fut and not fut.done():
                        if msg.get("ok"):
                            fut.set_result(msg.get("data"))
                        else:
                            fut.set_exception(RuntimeError(str(msg.get("error") or "Unknown EDA error")))
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            cid = session.client_id
            state.remove_client(cid)
            telemetry.record_event("ws_disconnect", tool="bridge_hub", status="info", detail=f"client={cid}", caller="EasyEDA Pro")

    routes = [
        Route("/health", health, methods=["GET"]),
        Route("/status", status, methods=["GET"]),
        Route("/select_client", select_client, methods=["POST"]),
        Route("/rpc", rpc, methods=["POST"]),
        Route("/shutdown", shutdown, methods=["POST"]),
        WebSocketRoute("/ws/eda", ws_eda),
    ]
    return Starlette(routes=routes), state


def _http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    timeout_s: float = 5.0,
) -> tuple[int, dict[str, Any]]:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            body = {"ok": False, "error": raw or str(err)}
        return err.code, body


def get_hub_status(port: int | None = None, timeout_s: float = 1.5) -> dict[str, Any]:
    base = get_bridge_base_url(port)
    try:
        code, body = _http_json("GET", f"{base}/status", timeout_s=timeout_s)
        if code == 200 and isinstance(body, dict):
            return body
    except Exception:
        pass
    eext = get_eext_path()
    return {
        "hub_running": False,
        "connected_clients": 0,
        "active_client_id": None,
        "clients": [],
        "eext_path": str(eext),
        "eext_exists": eext.is_file(),
    }


def ensure_hub_running(port: int | None = None, timeout_s: float = 8.0) -> dict[str, Any]:
    """Ensure the shared local Bridge Hub process is running, spawning it detached if needed."""
    target_port = port if port is not None else get_bridge_port()
    base = get_bridge_base_url(target_port)

    try:
        code, body = _http_json("GET", f"{base}/health", timeout_s=0.8)
        if code == 200 and body.get("ok"):
            return get_hub_status(target_port)
    except Exception:
        pass

    py_exe = PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if not py_exe.is_file():
        py_exe = Path(sys.executable)

    env = dict(os.environ)
    env["LCEDA_BRIDGE_PORT"] = str(target_port)
    src_dir = str(PROJECT_ROOT / "src")
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_dir};{existing_pp}" if existing_pp else src_dir

    creationflags = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED | NEW_GROUP | NO_WINDOW
    subprocess.Popen(
        [str(py_exe), "-m", "lceda_mcp.bridge_hub", "--port", str(target_port)],
        cwd=str(PROJECT_ROOT),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
        close_fds=True,
    )

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            code, body = _http_json("GET", f"{base}/health", timeout_s=0.6)
            if code == 200 and body.get("ok"):
                return get_hub_status(target_port)
        except Exception:
            pass
        time.sleep(0.15)

    raise RuntimeError(f"Failed to start lceda-mcp Bridge Hub on 127.0.0.1:{target_port}")


def call_hub_rpc(
    action: str,
    params: dict[str, Any] | None = None,
    client_id: str | None = None,
    timeout_s: float = 60.0,
    caller: str = "",
    port: int | None = None,
) -> dict[str, Any]:
    target_port = port if port is not None else get_bridge_port()
    ensure_hub_running(target_port)
    base = get_bridge_base_url(target_port)
    payload = {
        "action": action,
        "params": params or {},
        "client_id": client_id,
        "timeout_s": timeout_s,
        "caller": caller or telemetry.identify_caller(),
    }
    _code, body = _http_json("POST", f"{base}/rpc", payload=payload, timeout_s=timeout_s + 5.0)
    return body


def select_hub_client(client_id: str, port: int | None = None) -> dict[str, Any]:
    target_port = port if port is not None else get_bridge_port()
    ensure_hub_running(target_port)
    base = get_bridge_base_url(target_port)
    _code, body = _http_json("POST", f"{base}/select_client", payload={"client_id": client_id}, timeout_s=3.0)
    return body


def run_hub_server(host: str = DEFAULT_BRIDGE_HOST, port: int | None = None) -> None:
    target_port = port if port is not None else get_bridge_port()
    telemetry.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    telemetry.BRIDGE_PID_PATH.write_text(str(os.getpid()), encoding="utf-8")

    app, state = create_hub_app()
    config = uvicorn.Config(app, host=host, port=target_port, log_level="warning")
    server = uvicorn.Server(config)
    state.server = server
    try:
        server.run()
    finally:
        try:
            if telemetry.BRIDGE_PID_PATH.is_file() and telemetry.BRIDGE_PID_PATH.read_text(encoding="utf-8").strip() == str(os.getpid()):
                telemetry.BRIDGE_PID_PATH.unlink()
        except Exception:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description="lceda-mcp shared local WebSocket Bridge Hub")
    parser.add_argument("--host", default=DEFAULT_BRIDGE_HOST)
    parser.add_argument("--port", type=int, default=get_bridge_port())
    args = parser.parse_args()
    run_hub_server(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
