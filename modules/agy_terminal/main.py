"""
AGY Remote Terminal (OpenHubModule)
Interactive Antigravity (`agy`) & PC Shell terminal for OpenHub.
Runs locally on Linux desktop or relays over Wi-Fi to your PC's sync_server on Pixel 7a.
"""
import json
import os
import threading
import urllib.request

from kivy.clock import Clock
from kivy.graphics import Color, Rectangle, Line
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.utils import platform


class OpenHubModule(BoxLayout):
    """Antigravity (`agy`) & Shell terminal widget for OpenHub."""

    def __init__(self, **kwargs):
        super().__init__(orientation="vertical", padding=dp(10), spacing=dp(8), **kwargs)
        self.host = None
        self.mode = "agy"  # "agy" | "shell"
        self.conversation_id = None
        self.busy = False
        self._local_agy = None

        with self.canvas.before:
            Color(0.05, 0.06, 0.09, 1.0)
            self._bg = Rectangle(pos=self.pos, size=self.size)
        self.bind(pos=self._sync_bg, size=self._sync_bg)

        # 1. Top Header Bar
        hdr = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(38), spacing=dp(6))
        self.lbl_title = Label(
            text="AGY TERMINAL",
            font_size=sp(15),
            bold=True,
            color=(0.15, 0.92, 0.96, 1.0),
            halign="left",
            valign="middle",
            size_hint_x=0.42,
        )
        self.lbl_title.bind(size=self.lbl_title.setter("text_size"))
        hdr.add_widget(self.lbl_title)

        self.lbl_target = Label(
            text="...",
            font_size=sp(11),
            color=(0.65, 0.78, 0.88, 1.0),
            halign="right",
            valign="middle",
            size_hint_x=0.28,
            shorten=True,
        )
        self.lbl_target.bind(size=self.lbl_target.setter("text_size"))
        hdr.add_widget(self.lbl_target)

        self.btn_mode = Button(
            text="AGY",
            size_hint_x=None,
            width=dp(62),
            background_normal="",
            background_color=(0.45, 0.28, 0.88, 1.0),
            color=(1, 1, 1, 1),
            bold=True,
            font_size=sp(11),
        )
        self.btn_mode.bind(on_release=self.toggle_mode)
        hdr.add_widget(self.btn_mode)

        btn_new = Button(
            text="NEW",
            size_hint_x=None,
            width=dp(50),
            background_normal="",
            background_color=(0.16, 0.18, 0.26, 1.0),
            color=(0.82, 0.88, 0.96, 1.0),
            bold=True,
            font_size=sp(11),
        )
        btn_new.bind(on_release=self.reset_session)
        hdr.add_widget(btn_new)
        self.add_widget(hdr)

        # 2. Quick Command Chips
        quick_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(32), spacing=dp(6))
        quick_items = [
            ("Status", "status", "__status__"),
            ("Git", "shell", "git status -sb"),
            ("Modules", "shell", "ls -1 modules/"),
            ("Catalog", "shell", "python3 build_catalog.py"),
        ]
        for label, q_mode, q_cmd in quick_items:
            b = Button(
                text=label,
                background_normal="",
                background_color=(0.11, 0.14, 0.21, 1.0),
                color=(0.72, 0.88, 0.98, 1.0),
                bold=True,
                font_size=sp(11),
            )
            b.bind(on_release=lambda *_a, m=q_mode, c=q_cmd: self._run_quick(m, c))
            quick_row.add_widget(b)
        self.add_widget(quick_row)

        # 3. Scrollable Terminal Output
        term_box = BoxLayout(orientation="vertical", size_hint=(1, 1), padding=dp(8))
        with term_box.canvas.before:
            Color(0.03, 0.04, 0.06, 1.0)
            self._term_bg = Rectangle(pos=term_box.pos, size=term_box.size)
            Color(0.12, 0.38, 0.48, 0.6)
            self._term_bdr = Line(rectangle=(term_box.x, term_box.y, term_box.width, term_box.height), width=1.0)
        term_box.bind(pos=self._sync_term_bg, size=self._sync_term_bg)

        self.scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False)
        self.lbl_log = Label(
            text="Ready. Type an Antigravity prompt or toggle SHELL mode.",
            font_size=sp(12),
            color=(0.82, 0.94, 0.90, 1.0),
            halign="left",
            valign="top",
            size_hint_y=None,
            markup=False,
        )
        self.lbl_log.bind(
            width=lambda inst, val: setattr(inst, "text_size", (max(dp(100), val - dp(8)), None)),
            texture_size=lambda inst, val: setattr(inst, "height", max(dp(120), val[1] + dp(16))),
        )
        self.scroll.add_widget(self.lbl_log)
        term_box.add_widget(self.scroll)
        self.add_widget(term_box)

        # 4. Input Row
        in_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(46), spacing=dp(6))
        self.txt_input = TextInput(
            hint_text="Ask agy: e.g. 'create a solar panel tilt module'...",
            multiline=False,
            font_size=sp(13),
            background_color=(0.10, 0.12, 0.18, 1.0),
            foreground_color=(0.94, 0.97, 1.0, 1.0),
            hint_text_color=(0.50, 0.56, 0.66, 1.0),
            cursor_color=(0.15, 0.92, 0.96, 1.0),
            padding=[dp(10), dp(10), dp(10), dp(10)],
        )
        self.txt_input.bind(on_text_validate=self.on_send)
        in_row.add_widget(self.txt_input)

        self.btn_send = Button(
            text="RUN",
            size_hint_x=None,
            width=dp(72),
            background_normal="",
            background_color=(0.08, 0.62, 0.48, 1.0),
            color=(1, 1, 1, 1),
            bold=True,
            font_size=sp(13),
        )
        self.btn_send.bind(on_release=self.on_send)
        in_row.add_widget(self.btn_send)
        self.add_widget(in_row)

        self._detect_target()

    def _sync_bg(self, *_args):
        self._bg.pos = self.pos
        self._bg.size = self.size

    def _sync_term_bg(self, inst, *_args):
        self._term_bg.pos = inst.pos
        self._term_bg.size = inst.size
        self._term_bdr.rectangle = (inst.x, inst.y, inst.width, inst.height)

    def _detect_target(self):
        self._local_agy = None
        if platform != "android":
            try:
                from core.sync_server import find_agy_binary
                self._local_agy = find_agy_binary()
            except Exception:
                self._local_agy = None
        if self._local_agy:
            self.lbl_target.text = "LOCAL agy"
        else:
            host = self._get_server_host()
            self.lbl_target.text = f"PC {host}" if host else "NO PC"

    def _get_server_host(self):
        if self.host and hasattr(self.host, "get_server_host"):
            try:
                return self.host.get_server_host()
            except Exception:
                pass
        try:
            from core.config import DEFAULT_SERVER_HOST
            return DEFAULT_SERVER_HOST
        except Exception:
            return "127.0.0.1:8080"

    def _append_log(self, line):
        existing = self.lbl_log.text or ""
        if existing.startswith("Ready. Type an Antigravity prompt"):
            self.lbl_log.text = line
        else:
            self.lbl_log.text = existing + "\n\n" + line
        Clock.schedule_once(lambda _dt: setattr(self.scroll, "scroll_y", 0.0), 0.05)

    def toggle_mode(self, *_args):
        if self.mode == "agy":
            self.mode = "shell"
            self.btn_mode.text = "SHELL"
            self.btn_mode.background_color = (0.12, 0.44, 0.56, 1.0)
            self.txt_input.hint_text = "Run PC shell cmd: e.g. 'ls -la', 'git status'..."
        else:
            self.mode = "agy"
            self.btn_mode.text = "AGY"
            self.btn_mode.background_color = (0.45, 0.28, 0.88, 1.0)
            self.txt_input.hint_text = "Ask agy: e.g. 'create a solar panel tilt module'..."

    def reset_session(self, *_args):
        self.conversation_id = None
        self.lbl_log.text = "New AGY session started."

    def _run_quick(self, q_mode, q_cmd):
        if q_mode == "status":
            self._check_status()
            return
        self._dispatch(q_mode, q_cmd)

    def _check_status(self):
        if self._local_agy:
            self._append_log(f"[STATUS] Local agy binary: {self._local_agy}")
            return
        host = self._get_server_host()
        self._append_log(f"[STATUS] Checking http://{host}/api/agy/status ...")

        def _worker():
            try:
                with urllib.request.urlopen(f"http://{host}/api/agy/status", timeout=4) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                msg = f"[STATUS] PC agy available={data.get('available')} | cwd={data.get('cwd')}"
            except Exception as exc:
                msg = f"[STATUS] Could not reach PC server ({host}): {exc}"
            Clock.schedule_once(lambda _dt: self._append_log(msg), 0)

        threading.Thread(target=_worker, daemon=True).start()

    def on_send(self, *_args):
        text = self.txt_input.text.strip()
        if not text or self.busy:
            return
        self.txt_input.text = ""
        self._dispatch(self.mode, text)

    def _dispatch(self, mode, text):
        if self.busy:
            return
        self.busy = True
        self.btn_send.text = "..."
        prefix = "agy>" if mode == "agy" else "$"
        self._append_log(f"{prefix} {text}")

        def _worker():
            res = self._execute_backend(mode, text)
            Clock.schedule_once(lambda _dt: self._on_result(mode, res), 0)

        threading.Thread(target=_worker, daemon=True).start()

    def _execute_backend(self, mode, text):
        # Local execution on Linux desktop when agy / shell is directly available
        if platform != "android":
            try:
                from core.sync_server import run_agy_prompt, run_pc_shell
                if mode == "shell":
                    return run_pc_shell(text)
                if self._local_agy:
                    return run_agy_prompt(text, conversation_id=self.conversation_id)
            except Exception as exc:
                return {"ok": False, "output": f"Local error: {exc}", "returncode": 1}

        # Remote execution via OpenHub PC sync_server (Pixel 7a Wi-Fi relay)
        host = self._get_server_host()
        endpoint = "/api/agy/shell" if mode == "shell" else "/api/agy/run"
        payload = (
            {"command": text}
            if mode == "shell"
            else {"prompt": text, "conversation_id": self.conversation_id, "mode": "auto"}
        )
        try:
            req = urllib.request.Request(
                f"http://{host}{endpoint}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=190) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            return {
                "ok": False,
                "output": f"PC relay error ({host}): {exc}\nMake sure `bash server.sh` is running on your PC.",
                "returncode": 1,
            }

    def _on_result(self, mode, res):
        self.busy = False
        self.btn_send.text = "RUN"
        if mode == "agy" and res.get("conversation_id"):
            self.conversation_id = res["conversation_id"]
        out = res.get("output") or "(no output)"
        if not res.get("ok"):
            out = f"[ERR {res.get('returncode', 1)}] {out}"
        self._append_log(out)

    # --- OpenHub Lifecycle ---
    def on_load(self, host_api):
        self.host = host_api
        self._detect_target()

    def on_resume(self):
        self._detect_target()

    def on_pause(self):
        pass
