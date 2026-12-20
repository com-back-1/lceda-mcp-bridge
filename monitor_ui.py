"""Floating desktop status monitor for lceda-mcp (Antigravity & DeepSeek Harness)."""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from lceda_mcp import bridge_hub, browser_helper, telemetry  # noqa: E402

BG_ROOT = "#0f172a"
BG_CARD = "#1e293b"
BG_LOG = "#0b1220"
FG_TEXT = "#f8fafc"
FG_MUTED = "#94a3b8"
ACCENT_BLUE = "#38bdf8"
ACCENT_GREEN = "#22c55e"
ACCENT_YELLOW = "#facc15"
ACCENT_RED = "#f87171"
MUTED_GRAY = "#64748b"
BORDER_COLOR = "#334155"


def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def _short_time(ts: str) -> str:
    if "T" in ts:
        return ts.split("T", 1)[1][:8]
    return ts[-8:] if len(ts) >= 8 else ts


async def _run_mcp_self_test() -> dict[str, Any]:
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    py_exe = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
    env = dict(os.environ)
    env["LCEDA_MCP_CALLER"] = "状态监测器自测"
    params = StdioServerParameters(
        command=str(py_exe),
        args=[str(PROJECT_ROOT / "server.py")],
        env=env,
    )
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            res = await session.call_tool("lceda_status", {})
            text = res.content[0].text if res.content else "{}"
            return {"is_error": bool(res.is_error), "payload": text}


class LcedaMonitorApp:
    """Compact always-on-top status monitor for lceda-mcp."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("嘉立创 EDA AI 桥接监控 (Antigravity & DeepSeek)")
        self.root.configure(bg=BG_ROOT)
        self.root.minsize(450, 480)

        screen_w = self.root.winfo_screenwidth()
        win_w, win_h = 480, 510
        pos_x = max(20, screen_w - win_w - 32)
        pos_y = 48
        self.root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")

        self._topmost_var = tk.BooleanVar(value=True)
        self.root.attributes("-topmost", True)
        self._last_log_sig: tuple[int, str] | None = None
        self._test_in_flight = False

        self._build_ui()
        self._ensure_bridge_async()
        self._refresh_all()
        self._schedule_loops()

    def _build_ui(self) -> None:
        outer = tk.Frame(self.root, bg=BG_ROOT, padx=12, pady=10)
        outer.pack(fill=tk.BOTH, expand=True)

        # Header Card
        banner = tk.Frame(
            outer,
            bg=BG_CARD,
            highlightbackground=BORDER_COLOR,
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        banner.pack(fill=tk.X)

        top_row = tk.Frame(banner, bg=BG_CARD)
        top_row.pack(fill=tk.X)

        tk.Label(
            top_row,
            text="嘉立创 EDA 桥接中心",
            bg=BG_CARD,
            fg=FG_TEXT,
            font=("Microsoft YaHei UI", 11, "bold"),
        ).pack(side=tk.LEFT)

        tk.Checkbutton(
            top_row,
            text="窗口置顶",
            variable=self._topmost_var,
            command=lambda: self.root.attributes("-topmost", self._topmost_var.get()),
            bg=BG_CARD,
            fg=FG_MUTED,
            selectcolor=BG_ROOT,
            activebackground=BG_CARD,
            activeforeground=FG_TEXT,
            font=("Microsoft YaHei UI", 9),
        ).pack(side=tk.RIGHT)

        self._hub_label = tk.Label(
            banner,
            text="Bridge Hub: 检测中...",
            bg=BG_CARD,
            fg=ACCENT_YELLOW,
            font=("Microsoft YaHei UI", 9, "bold"),
            anchor="w",
        )
        self._hub_label.pack(fill=tk.X, pady=(6, 2))

        self._eda_label = tk.Label(
            banner,
            text="EasyEDA Pro 标签页: 等待连接...",
            bg=BG_CARD,
            fg=FG_MUTED,
            font=("Microsoft YaHei UI", 9),
            anchor="w",
        )
        self._eda_label.pack(fill=tk.X, pady=(0, 2))

        self._clients_label = tk.Label(
            banner,
            text="AI 客户端挂载: 检测中...",
            bg=BG_CARD,
            fg=FG_MUTED,
            font=("Microsoft YaHei UI", 9),
            anchor="w",
        )
        self._clients_label.pack(fill=tk.X)

        # Action Buttons
        btn_row1 = tk.Frame(outer, bg=BG_ROOT, pady=8)
        btn_row1.pack(fill=tk.X)

        btn_style = {
            "bg": "#2563eb",
            "fg": FG_TEXT,
            "activebackground": "#1d4ed8",
            "activeforeground": FG_TEXT,
            "relief": tk.FLAT,
            "font": ("Microsoft YaHei UI", 9, "bold"),
            "padx": 10,
            "pady": 5,
            "cursor": "hand2",
        }
        sec_style = {
            "bg": BG_CARD,
            "fg": FG_TEXT,
            "activebackground": BORDER_COLOR,
            "activeforeground": FG_TEXT,
            "relief": tk.FLAT,
            "font": ("Microsoft YaHei UI", 9),
            "padx": 8,
            "pady": 5,
            "cursor": "hand2",
        }

        tk.Button(btn_row1, text="打开浏览器嘉立创 EDA", command=self._on_open_browser, **btn_style).pack(side=tk.LEFT, padx=(0, 6))
        tk.Button(btn_row1, text="复制扩展路径", command=self._on_copy_eext_path, **sec_style).pack(side=tk.LEFT, padx=(0, 6))
        tk.Button(btn_row1, text="打开目录", command=self._on_open_eext_dir, **sec_style).pack(side=tk.LEFT, padx=(0, 6))
        tk.Button(btn_row1, text="自测", command=self._on_self_test, **sec_style).pack(side=tk.LEFT, padx=(0, 6))
        tk.Button(btn_row1, text="刷新", command=self._refresh_all, **sec_style).pack(side=tk.RIGHT)

        self._guide_label = tk.Label(
            outer,
            text="首次使用 3 步：① 打开浏览器嘉立创 EDA  ② 扩展管理器导入 .eext  ③ 启用并勾选「允许外部交互」",
            bg=BG_ROOT,
            fg=ACCENT_YELLOW,
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            wraplength=455,
            justify=tk.LEFT,
        )
        self._guide_label.pack(fill=tk.X, pady=(0, 2))

        self._feedback_label = tk.Label(
            outer,
            text=f"扩展包: {browser_helper.get_eext_path()}",
            bg=BG_ROOT,
            fg=ACCENT_BLUE,
            font=("Consolas", 8),
            anchor="w",
            wraplength=455,
            justify=tk.LEFT,
        )
        self._feedback_label.pack(fill=tk.X, pady=(0, 6))

        # Log Header
        log_hdr = tk.Frame(outer, bg=BG_ROOT)
        log_hdr.pack(fill=tk.X)
        tk.Label(
            log_hdr,
            text="实时遥控日志 (Antigravity / DeepSeek Harness)",
            bg=BG_ROOT,
            fg=FG_TEXT,
            font=("Microsoft YaHei UI", 9, "bold"),
        ).pack(side=tk.LEFT)
        tk.Button(
            log_hdr,
            text="清空日志",
            command=self._on_clear_log,
            bg=BG_ROOT,
            fg=FG_MUTED,
            activebackground=BG_CARD,
            activeforeground=FG_TEXT,
            relief=tk.FLAT,
            font=("Microsoft YaHei UI", 8),
            cursor="hand2",
        ).pack(side=tk.RIGHT)

        self._log_box = tk.Text(
            outer,
            bg=BG_LOG,
            fg=FG_TEXT,
            insertbackground=FG_TEXT,
            relief=tk.FLAT,
            highlightbackground=BORDER_COLOR,
            highlightthickness=1,
            font=("Consolas", 9),
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self._log_box.pack(fill=tk.BOTH, expand=True, pady=(4, 0))

    def _ensure_bridge_async(self) -> None:
        def worker() -> None:
            try:
                bridge_hub.ensure_hub_running()
            except Exception:
                pass
            self.root.after(0, self._refresh_all)

        threading.Thread(target=worker, daemon=True).start()

    def _on_open_browser(self) -> None:
        try:
            bridge_hub.ensure_hub_running()
            info = browser_helper.open_lceda_in_browser()
            self._feedback_label.config(text=f"已在 {info['browser']} 打开嘉立创 EDA 网页版，请确保扩展已启用并允许外部交互", fg=ACCENT_GREEN)
        except Exception as exc:
            self._feedback_label.config(text=f"打开浏览器失败: {exc}", fg=ACCENT_RED)

    def _on_copy_eext_path(self) -> None:
        eext = str(browser_helper.get_eext_path())
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(eext)
            self.root.update()
            self._feedback_label.config(text=f"已复制扩展路径到剪贴板，可在导入对话框直接粘贴: {eext}", fg=ACCENT_GREEN)
        except Exception as exc:
            self._feedback_label.config(text=f"复制失败: {exc}", fg=ACCENT_RED)

    def _on_open_eext_dir(self) -> None:
        eext = browser_helper.get_eext_path()
        try:
            if eext.is_file():
                subprocess.Popen(["explorer", "/select,", str(eext)])
            else:
                subprocess.Popen(["explorer", str(eext.parent)])
        except Exception as exc:
            self._feedback_label.config(text=f"打开目录失败: {exc}", fg=ACCENT_RED)

    def _on_clear_log(self) -> None:
        telemetry.clear_events()
        self._last_log_sig = None
        self._refresh_events()

    def _on_self_test(self) -> None:
        if self._test_in_flight:
            return
        self._test_in_flight = True
        self._feedback_label.config(text="正在通过 stdio 发起 MCP 握手与 lceda_status 自测...", fg=ACCENT_YELLOW)

        def worker() -> None:
            try:
                res = asyncio.run(_run_mcp_self_test())
                parsed = json.loads(res["payload"])
                cnt = parsed.get("hub_status", {}).get("connected_clients", 0)
                msg = f"MCP 自测成功 | Bridge 在线 | 已连接 EDA 标签页: {cnt}"
                color = ACCENT_GREEN if not res["is_error"] else ACCENT_RED
            except Exception as exc:
                msg = f"MCP 自测失败: {exc}"
                color = ACCENT_RED
            finally:
                self._test_in_flight = False
            self.root.after(0, lambda: self._feedback_label.config(text=msg, fg=color))
            self.root.after(100, self._refresh_all)

        threading.Thread(target=worker, daemon=True).start()

    def _refresh_all(self) -> None:
        hub = bridge_hub.get_hub_status()
        port = bridge_hub.get_bridge_port()
        if hub.get("hub_running"):
            self._hub_label.config(
                text=f"Bridge Hub: 运行中 (127.0.0.1:{port}, PID {hub.get('pid', '?')})",
                fg=ACCENT_GREEN,
            )
        else:
            self._hub_label.config(text=f"Bridge Hub: 未运行 (127.0.0.1:{port})", fg=ACCENT_RED)

        clients = hub.get("clients") or []
        if clients:
            active_id = hub.get("active_client_id")
            active = next((c for c in clients if c.get("client_id") == active_id), clients[0])
            proj_name = (active.get("project") or {}).get("name") or "未打开工程"
            ver = (active.get("env") or {}).get("version") or ""
            self._eda_label.config(
                text=f"EasyEDA Pro: 已连接 ({len(clients)} 个标签) | 工程: {proj_name} {ver}".strip(),
                fg=ACCENT_GREEN,
            )
        else:
            self._eda_label.config(
                text="EasyEDA Pro: 尚未连接 (请在网页版导入 .eext 并勾选允许外部交互)",
                fg=ACCENT_YELLOW,
            )

        servers = telemetry.scan_active_mcp_servers()
        ag_pids = [str(s["pid"]) for s in servers if s.get("caller") == "Antigravity"]
        ds_pids = [str(s["pid"]) for s in servers if s.get("caller") == "DeepSeek Harness"]
        ag_str = f"Antigravity({','.join(ag_pids)})" if ag_pids else "Antigravity(待机)"
        ds_str = f"DeepSeek({','.join(ds_pids)})" if ds_pids else "DeepSeek(待机)"
        self._clients_label.config(
            text=f"AI 客户端进程: {ag_str}  |  {ds_str}",
            fg=ACCENT_BLUE if (ag_pids or ds_pids) else FG_MUTED,
        )

        self._refresh_events()

    def _refresh_events(self) -> None:
        events = telemetry.load_recent_events(limit=60)
        sig = (len(events), events[-1]["ts"] if events else "")
        if sig == self._last_log_sig:
            return
        self._last_log_sig = sig

        lines: list[str] = []
        for ev in events:
            ts = _short_time(str(ev.get("ts", "")))
            caller = ev.get("caller", "?")
            tool = ev.get("tool", ev.get("event", ""))
            status = ev.get("status", "ok")
            dur = ev.get("duration_ms", 0)
            detail = ev.get("detail", "")
            lines.append(f"[{ts}] [{caller}] {tool} -> {status} ({dur}ms) {detail}".rstrip())

        self._log_box.config(state=tk.NORMAL)
        self._log_box.delete("1.0", tk.END)
        self._log_box.insert(tk.END, "\n".join(lines) if lines else "暂无调用记录。请从 Antigravity 或 DeepSeek 桌面端发起指令。")
        self._log_box.see(tk.END)
        self._log_box.config(state=tk.DISABLED)

    def _schedule_loops(self) -> None:
        self._refresh_all()
        self.root.after(1000, self._schedule_loops)


def main() -> None:
    _enable_dpi_awareness()
    root = tk.Tk()
    LcedaMonitorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
