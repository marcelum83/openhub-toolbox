"""
OpenHub Forge Studio Screen
Scaled with dp/sp for high-DPI Android touch editing.
"""
import ast
import json
import os
from kivy.metrics import dp, sp
from kivy.uix.screenmanager import Screen
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.uix.codeinput import CodeInput
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.graphics import Color, Rectangle
from kivy.clock import Clock
from ui.themes import ColorSystem

try:
    from pygments.lexers import PythonLexer
    from pygments.styles import get_style_by_name
except Exception:
    PythonLexer = None
    get_style_by_name = None

STARTER_CODE = """# OpenHub Dynamic Module
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.slider import Slider
from kivy.metrics import dp

class OpenHubModule(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(orientation='vertical', padding=dp(16), spacing=dp(14), **kwargs)
        
        self.add_widget(Label(
            text="✨ My Custom Tool",
            font_size="24sp",
            bold=True,
            size_hint_y=None,
            height=dp(45),
            color=(0.02, 0.71, 0.83, 1)
        ))
        
        self.val_label = Label(text="Input Value: 10.0", font_size="18sp", size_hint_y=None, height=dp(35))
        self.add_widget(self.val_label)
        
        slider = Slider(min=1, max=100, value=10, size_hint_y=None, height=dp(50))
        slider.bind(value=self.on_slider)
        self.add_widget(slider)
        
        btn = Button(
            text="Calculate / Actuate",
            size_hint_y=None,
            height=dp(54),
            background_normal="",
            background_color=(0.54, 0.36, 0.96, 1),
            bold=True,
            font_size="16sp"
        )
        btn.bind(on_release=self.on_press_btn)
        self.add_widget(btn)

    def on_load(self, host_api):
        self.host = host_api

    def on_slider(self, inst, val):
        self.val_label.text = f"Input Value: {val:.1f}"

    def on_press_btn(self, inst):
        if hasattr(self, 'host') and self.host and self.host.hardware:
            self.host.hardware.vibrate(40)
        self.val_label.text = "⚡ Executed with Haptic Pulse!"
"""

class ForgeStudioScreen(Screen):
    def __init__(self, app_manager, **kwargs):
        super().__init__(**kwargs)
        self.app_manager = app_manager
        self.active_descriptor = None
        self.forge = app_manager.forge
        self.forge.bind(on_forge_success=self.on_forge_success)
        self.forge.bind(on_forge_error=self.on_forge_error)

        root = BoxLayout(orientation='vertical', spacing=0)
        with root.canvas.before:
            Color(*ColorSystem.BG_DARK)
            self.bg_rect = Rectangle(size=root.size, pos=root.pos)
        root.bind(size=self._update_bg, pos=self._update_bg)

        # 1. Top Navigation Bar
        nav = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(60), padding=[dp(12), dp(8), dp(12), dp(8)], spacing=dp(10))
        with nav.canvas.before:
            Color(*ColorSystem.SURFACE)
            self.nav_rect = Rectangle(size=nav.size, pos=nav.pos)
        nav.bind(size=self._update_nav_rect, pos=self._update_nav_rect)

        btn_back = Button(
            text="◀ DECK",
            size_hint_x=None,
            width=dp(95),
            background_normal="",
            background_color=ColorSystem.SURFACE_HOVER,
            color=ColorSystem.PRIMARY,
            bold=True,
            font_size="15sp"
        )
        btn_back.bind(on_release=self.switch_to_deck)
        nav.add_widget(btn_back)

        self.lbl_editor_title = Label(
            text="⚡ FORGE STUDIO",
            font_size="16sp",
            bold=True,
            color=ColorSystem.SECONDARY,
            halign='left',
            valign='middle',
            shorten=True,
            shorten_from='right',
            max_lines=1,
        )
        self.lbl_editor_title.bind(size=self.lbl_editor_title.setter('text_size'))
        nav.add_widget(self.lbl_editor_title)
        root.add_widget(nav)

        # 2. Action Toolbar: [▶ RUN] [SAVE] [+ NEW] [.PY] [⎘ PASTE]
        toolbar = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(48), padding=[dp(10), dp(5), dp(10), dp(5)], spacing=dp(6))
        
        btn_run = Button(
            text="▶ RUN",
            background_normal="",
            background_color=ColorSystem.SUCCESS,
            color=(1, 1, 1, 1),
            bold=True,
            font_size="13sp"
        )
        btn_run.bind(on_release=self.run_code_live)
        toolbar.add_widget(btn_run)

        btn_save = Button(
            text="SAVE",
            background_normal="",
            background_color=ColorSystem.PRIMARY,
            color=ColorSystem.BG_DARK,
            bold=True,
            font_size="13sp"
        )
        btn_save.bind(on_release=self.save_current_file)
        toolbar.add_widget(btn_save)

        btn_new = Button(
            text="+ NEW",
            size_hint_x=0.65,
            background_normal="",
            background_color=ColorSystem.SURFACE_HOVER,
            color=ColorSystem.TEXT_PRIMARY,
            bold=True,
            font_size="12sp"
        )
        btn_new.bind(on_release=self.new_scratch_file)
        toolbar.add_widget(btn_new)

        btn_import = Button(
            text=".PY",
            size_hint_x=0.55,
            background_normal="",
            background_color=(0.12, 0.24, 0.34, 1.0),
            color=(0.30, 0.92, 1.0, 1.0),
            bold=True,
            font_size="12sp"
        )
        btn_import.bind(on_release=self.prompt_import_python)
        toolbar.add_widget(btn_import)

        btn_paste = Button(
            text="⊕ PASTE",
            size_hint_x=0.78,
            background_normal="",
            background_color=(0.18, 0.16, 0.32, 1.0),
            color=(0.82, 0.72, 1.0, 1.0),
            bold=True,
            font_size="12sp"
        )
        btn_paste.bind(on_release=self.paste_from_clipboard)
        toolbar.add_widget(btn_paste)
        root.add_widget(toolbar)

        # 3. Monospace Syntax-Highlighted Code Editor
        editor_kwargs = {
            "text": STARTER_CODE,
            "font_size": "13sp",
            "font_name": "Mono",
            "background_color": (0.06, 0.07, 0.10, 1.0),
            "foreground_color": ColorSystem.TEXT_PRIMARY,
            "cursor_color": ColorSystem.PRIMARY,
            "padding": [dp(12), dp(12), dp(12), dp(12)],
        }
        if PythonLexer is not None:
            editor_kwargs["lexer"] = PythonLexer()
            if get_style_by_name is not None:
                try:
                    editor_kwargs["style"] = get_style_by_name("monokai")
                except Exception:
                    pass
            self.code_editor = CodeInput(**editor_kwargs)
        else:
            self.code_editor = TextInput(**editor_kwargs)
        root.add_widget(self.code_editor)

        # 4. Status / Console Bar
        self.lbl_status = Label(
            text="Ready. Edit code or enter instruction below.",
            font_size="12sp",
            color=ColorSystem.TEXT_MUTED,
            size_hint_y=None,
            height=dp(28),
            halign='left',
            valign='middle',
            padding=[dp(12), 0],
            shorten=True,
        )
        self.lbl_status.bind(size=self.lbl_status.setter('text_size'))
        root.add_widget(self.lbl_status)

        # 5. Agent Prompt Bar
        prompt_box = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(54), padding=[dp(10), dp(6), dp(10), dp(6)], spacing=dp(8))
        self.prompt_input = TextInput(
            hint_text="Ask AI to mutate: e.g. 'Add gallons & drawing'...",
            multiline=False,
            font_size="14sp",
            background_color=ColorSystem.SURFACE,
            foreground_color=ColorSystem.TEXT_PRIMARY,
            hint_text_color=ColorSystem.TEXT_HINT,
            cursor_color=ColorSystem.SECONDARY,
            padding=[dp(10), dp(10), dp(10), dp(10)]
        )
        self.prompt_input.bind(on_text_validate=self.ask_forge_to_mutate)
        prompt_box.add_widget(self.prompt_input)

        self.btn_ask = Button(
            text="⚡ MUTATE",
            size_hint_x=None,
            width=dp(110),
            background_normal="",
            background_color=ColorSystem.SECONDARY,
            color=ColorSystem.TEXT_PRIMARY,
            bold=True,
            font_size="14sp"
        )
        self.btn_ask.bind(on_release=self.ask_forge_to_mutate)
        prompt_box.add_widget(self.btn_ask)
        root.add_widget(prompt_box)

        self.add_widget(root)

    def _update_bg(self, instance, value):
        self.bg_rect.pos = instance.pos
        self.bg_rect.size = instance.size

    def _update_nav_rect(self, instance, value):
        self.nav_rect.pos = instance.pos
        self.nav_rect.size = instance.size

    def switch_to_deck(self, instance):
        if self.manager:
            self.manager.current = 'launcher'

    def load_descriptor_for_editing(self, descriptor, code):
        self.active_descriptor = descriptor
        self.code_editor.text = code
        self.lbl_editor_title.text = f"✎ {descriptor.name}"
        self.lbl_status.text = f"Editing: {descriptor.id}"

    def new_scratch_file(self, instance):
        self.active_descriptor = None
        self.code_editor.text = STARTER_CODE
        self.lbl_editor_title.text = "⚡ FORGE STUDIO (NEW)"
        self.lbl_status.text = "New scratch draft initialized."

    def paste_from_clipboard(self, *_args):
        """Paste Python code from clipboard (stripping markdown fences) into a fresh Python buffer."""
        try:
            from kivy.core.clipboard import Clipboard
            from core.module_manager import strip_markdown_code_fences
            raw = Clipboard.paste() or ""
            code = strip_markdown_code_fences(raw)
            if not code:
                self.lbl_status.text = "Clipboard is empty."
                return
            self.active_descriptor = None
            self.code_editor.text = code
            self.lbl_editor_title.text = "📋 PASTED PYTHON"
            self.lbl_status.text = "Pasted from clipboard — tap ▶ RUN LIVE or 💾 SAVE"
        except Exception as exc:
            self.lbl_status.text = f"❌ Paste error: {exc}"

    @staticmethod
    def _detect_code_format(code):
        """Return 'json' if code is a JSON object/array, else 'python'."""
        stripped = (code or "").strip()
        if stripped.startswith(("{", "[")):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, (dict, list)):
                    return "json"
            except Exception:
                pass
        return "python"

    def _save_editor_code(self, code, default_prompt="custom_tool"):
        """
        Persist editor content safely without overwriting a `.json` PCB module
        with Python code (or vice versa).
        """
        fmt = self._detect_code_format(code)
        active = self.active_descriptor
        active_is_json = bool(active and str(getattr(active, "entrypoint", "")).lower().endswith(".json"))

        if active and ((fmt == "json") == active_is_json):
            self.app_manager.module_mgr.save_code(active, code)
            return active, f"✅ Saved '{active.name}'"

        if fmt == "python":
            from core.module_manager import infer_python_module_meta
            inferred_name, _, _ = infer_python_module_meta(code, fallback_name=default_prompt)
            self.active_descriptor = self.app_manager.module_mgr.create_scratch(
                code, prompt=inferred_name or default_prompt, extension=".py"
            )
            self.lbl_editor_title.text = f"✏️ {self.active_descriptor.name}"
            if active_is_json:
                return self.active_descriptor, f"✅ Saved Python as '{self.active_descriptor.name}' (.py)"
            return self.active_descriptor, f"✅ Created '{self.active_descriptor.name}' in Scratch"

        # JSON content with no active JSON descriptor
        self.active_descriptor = self.app_manager.module_mgr.create_scratch(
            code, prompt=default_prompt, extension=".json"
        )
        self.lbl_editor_title.text = f"✏️ {self.active_descriptor.name}"
        return self.active_descriptor, f"✅ Created '{self.active_descriptor.name}' (.json)"

    def save_current_file(self, instance):
        code = self.code_editor.text
        _, msg = self._save_editor_code(code, default_prompt="custom_tool")
        self.lbl_status.text = msg
        Clock.schedule_once(lambda dt: self.app_manager.refresh_modules(), 0)

    def prompt_import_python(self, *_args):
        """Open a quick importer for standalone `.py` OpenHubModule files."""
        content = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(12))
        content.add_widget(Label(
            text="Import Python OpenHubModule (.py):",
            font_size="14sp",
            bold=True,
            size_hint_y=None,
            height=dp(26),
            halign="left",
            valign="middle",
        ))

        path_in = TextInput(
            hint_text="/path/to/my_module.py",
            multiline=False,
            font_size="13sp",
            size_hint_y=None,
            height=dp(40),
        )
        content.add_widget(path_in)

        popup = Popup(title="Import Python Module (.py)", content=content, size_hint=(0.92, 0.72))

        def _load_into_editor(file_path):
            try:
                with open(os.path.expanduser(file_path.strip()), "r", encoding="utf-8") as f:
                    src = f.read()
                ast.parse(src)
                self.active_descriptor = None
                self.code_editor.text = src
                self.lbl_editor_title.text = f"🐍 {os.path.basename(file_path)}"
                self.lbl_status.text = f"Loaded {os.path.basename(file_path)} — tap RUN LIVE or SAVE"
                popup.dismiss()
            except Exception as exc:
                self.lbl_status.text = f"❌ Import error: {exc}"

        def _install_and_run(file_path):
            try:
                desc = self.app_manager.module_mgr.import_python_file(file_path.strip())
                self.active_descriptor = desc
                self.code_editor.text = self.app_manager.module_mgr.read_code(desc)
                self.lbl_editor_title.text = f"🐍 {desc.name}"
                self.lbl_status.text = f"✅ Installed '{desc.name}'"
                popup.dismiss()
                Clock.schedule_once(lambda dt: self.app_manager.refresh_modules(), 0)
                Clock.schedule_once(lambda dt, d=desc: self.app_manager.launch_module(d), 0.05)
            except Exception as exc:
                self.lbl_status.text = f"❌ Import error: {exc}"

        btn_row = BoxLayout(orientation="horizontal", spacing=dp(8), size_hint_y=None, height=dp(42))
        btn_load = Button(
            text="LOAD IN EDITOR",
            background_normal="",
            background_color=ColorSystem.SURFACE_HOVER,
            bold=True,
            font_size="12sp",
        )
        btn_load.bind(on_release=lambda *_: _load_into_editor(path_in.text) if path_in.text.strip() else None)
        btn_install = Button(
            text="INSTALL & RUN",
            background_normal="",
            background_color=ColorSystem.SUCCESS,
            bold=True,
            font_size="12sp",
        )
        btn_install.bind(on_release=lambda *_: _install_and_run(path_in.text) if path_in.text.strip() else None)
        btn_row.add_widget(btn_load)
        btn_row.add_widget(btn_install)
        content.add_widget(btn_row)

        input_files = []
        if hasattr(self.app_manager.module_mgr, "list_input_python_files"):
            input_files = self.app_manager.module_mgr.list_input_python_files()

        if input_files:
            content.add_widget(Label(
                text="Found in input/ folder:",
                font_size="12sp",
                color=ColorSystem.TEXT_MUTED,
                size_hint_y=None,
                height=dp(22),
            ))
            sv = ScrollView(size_hint=(1, 1))
            lst = BoxLayout(orientation="vertical", spacing=dp(6), size_hint_y=None)
            lst.bind(minimum_height=lst.setter("height"))
            for fp in input_files:
                row = BoxLayout(orientation="horizontal", spacing=dp(6), size_hint_y=None, height=dp(38))
                b_pick = Button(
                    text=os.path.basename(fp),
                    background_normal="",
                    background_color=(0.14, 0.16, 0.24, 1.0),
                    font_size="12sp",
                )
                b_pick.bind(on_release=lambda *_a, p=fp: _install_and_run(p))
                b_ed = Button(
                    text="EDIT",
                    size_hint_x=None,
                    width=dp(64),
                    background_normal="",
                    background_color=ColorSystem.SURFACE_HOVER,
                    font_size="11sp",
                    bold=True,
                )
                b_ed.bind(on_release=lambda *_a, p=fp: _load_into_editor(p))
                row.add_widget(b_pick)
                row.add_widget(b_ed)
                lst.add_widget(row)
            sv.add_widget(lst)
            content.add_widget(sv)

        popup.open()

    def ask_forge_to_mutate(self, instance):
        instruction = self.prompt_input.text.strip()
        if not instruction:
            self.lbl_status.text = "Please enter an instruction for Forge."
            return
        
        self.lbl_status.text = f"🤖 Mutating: '{instruction}'..."
        self.btn_ask.text = "⏳ ..."
        self.forge.mutate(self.code_editor.text, instruction)

    def on_forge_success(self, instance, action, code, explanation):
        self.btn_ask.text = "⚡ MUTATE"
        self.code_editor.text = code
        self.lbl_status.text = f"✨ {explanation}"
        self.prompt_input.text = ""
        if self.active_descriptor:
            self.app_manager.module_mgr.save_code(self.active_descriptor, code)
            Clock.schedule_once(lambda dt: self.app_manager.refresh_modules(), 0)

    def on_forge_error(self, instance, action, error_msg):
        self.btn_ask.text = "⚡ MUTATE"
        self.lbl_status.text = f"❌ Error: {error_msg}"

    def run_code_live(self, instance):
        code = self.code_editor.text
        fmt = self._detect_code_format(code)
        if fmt == "json":
            try:
                json.loads(code)
            except Exception as e:
                self.lbl_status.text = f"JSON Error: {e}"
                return
        else:
            try:
                ast.parse(code)
            except SyntaxError as e:
                self.lbl_status.text = f"Syntax Error: {e}"
                return

        desc, msg = self._save_editor_code(code, default_prompt="live_preview")
        self.lbl_status.text = msg

        Clock.schedule_once(lambda dt: self.app_manager.refresh_modules(), 0)
        Clock.schedule_once(lambda dt, d=desc: self.app_manager.launch_module(d), 0.05)
