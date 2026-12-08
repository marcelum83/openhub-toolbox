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
from kivy.uix.widget import Widget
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
            ("Sync PC", "sync", "__sync__"),
            ("Git", "shell", "git status -sb"),
            ("Modules", "shell", "ls -1 modules/"),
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
        self._log_holder = BoxLayout(orientation="vertical", size_hint_y=None)
        self.lbl_log = Label(
            text="Ready. Type an Antigravity prompt, tap MIC to speak, or toggle SHELL.",
            font_size=sp(12),
            font_name="Mono",
            color=(0.82, 0.94, 0.90, 1.0),
            halign="left",
            valign="top",
            size_hint_y=None,
            markup=False,
        )
        self._log_spacer = Widget(size_hint_y=1)
        self._log_holder.add_widget(self.lbl_log)
        self._log_holder.add_widget(self._log_spacer)

        def _sync_log_layout(*_a):
            tw = max(dp(100), self.scroll.width - dp(8))
            self.lbl_log.text_size = (tw, None)
            self.lbl_log.texture_update()
            th = self.lbl_log.texture_size[1] + dp(16)
            self.lbl_log.height = th
            self._log_holder.height = max(self.scroll.height, th)

        self.scroll.bind(size=_sync_log_layout)
        self.lbl_log.bind(text=_sync_log_layout)
        self.scroll.add_widget(self._log_holder)
        term_box.add_widget(self.scroll)
        self.add_widget(term_box)

        # 4. Input Row (Prompt + Voice MIC + RUN)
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

        self.btn_mic = Button(
            text="MIC",
            size_hint_x=None,
            width=dp(54),
            background_normal="",
            background_color=(0.18, 0.16, 0.30, 1.0),
            color=(0.82, 0.72, 1.0, 1.0),
            bold=True,
            font_size=sp(11),
        )
        self.btn_mic.bind(on_release=self.on_voice_input)
        in_row.add_widget(self.btn_mic)

        self.btn_send = Button(
            text="RUN",
            size_hint_x=None,
            width=dp(64),
            background_normal="",
            background_color=(0.08, 0.62, 0.48, 1.0),
            color=(1, 1, 1, 1),
            bold=True,
            font_size=sp(13),
        )
        self.btn_send.bind(on_release=self.on_send)
        in_row.add_widget(self.btn_send)
        self.add_widget(in_row)

        self._voice = None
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

    def _append_stream_chunk(self, chunk):
        if not chunk:
            return
        self.lbl_log.text = (self.lbl_log.text or "") + chunk
        Clock.schedule_once(lambda _dt: setattr(self.scroll, "scroll_y", 0.0), 0.02)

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
        if q_mode == "sync":
            self.sync_modules_from_pc(silent=False)
            return
        self._dispatch(q_mode, q_cmd)

    def _refresh_host_modules(self):
        try:
            from kivy.app import App
            app = App.get_running_app()
            if app and hasattr(app, "refresh_modules"):
                app.refresh_modules()
        except Exception:
            pass

    def _pull_modules_from_pc_sync(self, host, storage_root, fetch_json=None):
        """
        Pull any new or updated modules from PC `sync_server.py` into `<storage_root>/modules/`.
        Returns list of installed/updated module IDs.
        """
        def _default_fetch(url):
            with urllib.request.urlopen(url, timeout=8) as resp:
                return json.loads(resp.read().decode("utf-8"))

        getter = fetch_json or _default_fetch
        catalog = getter(f"http://{host}/api/modules/catalog")
        if not isinstance(catalog, list):
            return []

        modules_root = os.path.join(storage_root, "modules")
        os.makedirs(modules_root, exist_ok=True)
        pulled = []

        for item in catalog:
            if not isinstance(item, dict):
                continue
            dir_name = str(item.get("dir_name") or item.get("id") or "").strip()
            if not dir_name or dir_name == "scratch" or "/" in dir_name or ".." in dir_name:
                continue
            entry_name = str(item.get("entrypoint") or "main.py")
            local_dir = os.path.join(modules_root, dir_name)
            local_entry = os.path.join(local_dir, entry_name)
            remote_mtime = float(item.get("mtime") or 0.0)
            needs_pull = not os.path.isfile(local_entry)
            if not needs_pull and remote_mtime > 0.0:
                try:
                    if remote_mtime > os.path.getmtime(local_entry) + 1.0:
                        needs_pull = True
                except Exception:
                    needs_pull = True
            if not needs_pull:
                continue

            dl = getter(f"http://{host}/api/modules/download/{dir_name}")
            if not isinstance(dl, dict) or "code" not in dl or "manifest" not in dl:
                continue
            os.makedirs(local_dir, exist_ok=True)
            dl_entry = str(dl.get("entrypoint") or entry_name)
            entry_path = os.path.join(local_dir, dl_entry)
            with open(entry_path, "w", encoding="utf-8") as f:
                f.write(dl["code"])
            if dl_entry.endswith(".py"):
                try:
                    with open(entry_path + ".txt", "w", encoding="utf-8") as f:
                        f.write(dl["code"])
                except Exception:
                    pass
            with open(os.path.join(local_dir, "manifest.json"), "w", encoding="utf-8") as f:
                json.dump(dl["manifest"], f, indent=2)
            pulled.append(dir_name)

        return pulled

    def sync_modules_from_pc(self, silent=False):
        """Refresh local modules on desktop, or pull new/updated modules from PC on Pixel 7a."""
        if self._local_agy and platform != "android":
            Clock.schedule_once(lambda _dt: self._refresh_host_modules(), 0)
            if not silent:
                self._append_log("[SYNC] Refreshed local modules in ALL APPS.")
            return

        host = self._get_server_host()
        storage_root = getattr(self.host, "storage_root", None) or os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        )
        if not silent:
            self._append_log(f"[SYNC] Checking http://{host}/api/modules/catalog ...")

        def _worker():
            try:
                pulled = self._pull_modules_from_pc_sync(host, storage_root)
                if pulled:
                    Clock.schedule_once(lambda _dt: self._refresh_host_modules(), 0)
                    msg = f"[SYNC] Installed/updated {len(pulled)} module(s): {', '.join(pulled)}"
                    Clock.schedule_once(lambda _dt: self._append_log(msg), 0)
                elif not silent:
                    Clock.schedule_once(lambda _dt: self._append_log("[SYNC] Phone is already up to date with PC."), 0)
            except Exception as exc:
                if not silent:
                    Clock.schedule_once(lambda _dt: self._append_log(f"[SYNC] Error ({host}): {exc}"), 0)

        threading.Thread(target=_worker, daemon=True).start()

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

    def on_voice_input(self, *_args):
        """Trigger Android SpeechRecognizer (or desktop mock) to dictate a prompt into AGY Terminal."""
        if self.busy:
            return
        try:
            from core.voice import VoiceBridge

            def _on_text(spoken):
                self.btn_mic.text = "MIC"
                if spoken and spoken.strip():
                    self.txt_input.text = spoken.strip()
                    self._append_log(f"[VOICE] Heard: {spoken.strip()}")

            def _on_err(err):
                self.btn_mic.text = "MIC"
                self._append_log(f"[VOICE] {err}")

            self.btn_mic.text = "● REC"
            self._voice = VoiceBridge(on_result_callback=_on_text, on_error_callback=_on_err)
            self._voice.start_listening()
        except Exception as exc:
            self.btn_mic.text = "MIC"
            self._append_log(f"[VOICE] Unavailable: {exc}")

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

        if mode == "agy":
            # Prepare fresh line for live streaming deltas
            self._append_stream_chunk("\n")
            threading.Thread(target=self._stream_agy_worker, args=(text,), daemon=True).start()
            return

        def _worker():
            res = self._execute_backend(mode, text)
            Clock.schedule_once(lambda _dt: self._on_result(mode, res), 0)

        threading.Thread(target=_worker, daemon=True).start()

    def _stream_agy_worker(self, text):
        streamed_any_text = False
        final_res = None

        def _handle_event(ev):
            nonlocal streamed_any_text, final_res
            ev_type = ev.get("type")
            if ev.get("conversation_id"):
                self.conversation_id = ev["conversation_id"]
            if ev_type == "delta" and ev.get("text"):
                streamed_any_text = True
                chunk = ev["text"]
                Clock.schedule_once(lambda _dt, c=chunk: self._append_stream_chunk(c), 0)
            elif ev_type == "tool" and ev.get("text"):
                note = f"\n{ev['text']} "
                Clock.schedule_once(lambda _dt, c=note: self._append_stream_chunk(c), 0)
            elif ev_type == "result":
                final_res = ev

        # 1. Local streaming on Linux desktop
        if platform != "android" and self._local_agy:
            try:
                from core.sync_server import stream_agy_prompt
                for ev in stream_agy_prompt(text, conversation_id=self.conversation_id):
                    _handle_event(ev)
            except Exception as exc:
                final_res = {"ok": False, "output": f"Local stream error: {exc}", "returncode": 1}
        else:
            # 2. Remote NDJSON streaming over Wi-Fi from PC sync_server (Pixel 7a)
            host = self._get_server_host()
            payload = {"prompt": text, "conversation_id": self.conversation_id, "mode": "auto"}
            try:
                req = urllib.request.Request(
                    f"http://{host}/api/agy/stream",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=190) as resp:
                    for raw_line in resp:
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if not line:
                            continue
                        try:
                            ev = json.loads(line)
                            if isinstance(ev, dict):
                                _handle_event(ev)
                        except Exception:
                            pass
            except Exception as exc:
                final_res = {
                    "ok": False,
                    "output": f"PC relay error ({host}): {exc}\nMake sure `bash server.sh` is running on your PC.",
                    "returncode": 1,
                }

        res = final_res or {"ok": True, "output": "", "conversation_id": self.conversation_id, "returncode": 0}
        Clock.schedule_once(
            lambda _dt: self._on_stream_finished(res, streamed_any_text),
            0,
        )

    def _on_stream_finished(self, res, streamed_any_text):
        self.busy = False
        self.btn_send.text = "RUN"
        if res.get("conversation_id"):
            self.conversation_id = res["conversation_id"]
        if not res.get("ok"):
            err = res.get("output") or "(error)"
            self._append_log(f"[ERR {res.get('returncode', 1)}] {err}")
            return
        if not streamed_any_text and res.get("output"):
            self._append_stream_chunk(res["output"])
        self.sync_modules_from_pc(silent=True)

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
        if mode == "agy" and res.get("ok"):
            self.sync_modules_from_pc(silent=True)

    # --- OpenHub Lifecycle ---
    def on_load(self, host_api):
        self.host = host_api
        self._detect_target()

    def on_resume(self):
        self._detect_target()

    def on_pause(self):
        pass
