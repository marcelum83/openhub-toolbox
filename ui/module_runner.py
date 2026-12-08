"""
OpenHub Active Module Runner Screen
Scaled with dp/sp for high-density Pixel 7a screen.
"""
from kivy.metrics import dp, sp
from kivy.uix.screenmanager import Screen
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.textinput import TextInput
from kivy.graphics import Color, Rectangle
from kivy.clock import Clock
from ui.themes import ColorSystem

class ModuleRunnerScreen(Screen):
    def __init__(self, app_manager, **kwargs):
        super().__init__(**kwargs)
        self.app_manager = app_manager
        self.active_module_widget = None
        self.active_descriptor = None
        
        if app_manager is not None and hasattr(app_manager, "forge"):
            self.forge = app_manager.forge
        else:
            from core.forge_agent import ForgeEngine
            self.forge = ForgeEngine()
        self.forge.bind(on_forge_success=self.on_live_forge_success)
        self.forge.bind(on_forge_error=self.on_live_forge_error)
        
        self.layout = BoxLayout(orientation='vertical')
        
        # 1. Header Bar (Big touch targets)
        self.header = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(60), padding=[dp(12), dp(8), dp(12), dp(8)], spacing=dp(10))
        with self.header.canvas.before:
            Color(*ColorSystem.SURFACE)
            self.header_bg = Rectangle(size=self.header.size, pos=self.header.pos)
        self.header.bind(size=self._update_header_rect, pos=self._update_header_rect)
        
        # Back Button
        self.btn_back = Button(
            text="◀ DECK",
            size_hint_x=None,
            width=dp(95),
            background_normal="",
            background_color=ColorSystem.SURFACE_HOVER,
            color=ColorSystem.PRIMARY,
            bold=True,
            font_size="15sp"
        )
        self.btn_back.bind(on_release=self.on_back_clicked)
        self.header.add_widget(self.btn_back)
        
        # Module Title
        self.lbl_title = Label(
            text="Module",
            font_size="18sp",
            bold=True,
            color=ColorSystem.TEXT_PRIMARY,
            halign='left',
            valign='middle'
        )
        self.lbl_title.bind(size=self.lbl_title.setter('text_size'))
        self.header.add_widget(self.lbl_title)
        
        # Fork Button
        self.btn_fork = Button(
            text="📑 FORK",
            size_hint_x=None,
            width=dp(80),
            background_normal="",
            background_color=ColorSystem.SURFACE_HOVER,
            color=ColorSystem.TEXT_PRIMARY,
            bold=True,
            font_size="13sp"
        )
        self.btn_fork.bind(on_release=self.fork_current_module)
        self.header.add_widget(self.btn_fork)

        # Edit in Forge Button
        self.btn_edit_code = Button(
            text="✏️ CODE",
            size_hint_x=None,
            width=dp(80),
            background_normal="",
            background_color=ColorSystem.SURFACE_HOVER,
            color=ColorSystem.TEXT_PRIMARY,
            bold=True,
            font_size="13sp"
        )
        self.btn_edit_code.bind(on_release=self.open_in_forge)
        self.header.add_widget(self.btn_edit_code)
        
        self.layout.add_widget(self.header)
        
        # 2. Viewport Container for the loaded module widget
        self.viewport = BoxLayout(orientation='vertical')
        self.layout.add_widget(self.viewport)
        
        # 3. Bottom Inline Live AI Mutator Bar
        self.mutate_bar = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(60), padding=[dp(10), dp(8), dp(10), dp(8)], spacing=dp(8))
        with self.mutate_bar.canvas.before:
            Color(*ColorSystem.SURFACE)
            self.mutate_bg = Rectangle(size=self.mutate_bar.size, pos=self.mutate_bar.pos)
        self.mutate_bar.bind(size=self._update_mutate_rect, pos=self._update_mutate_rect)

        self.txt_mutate = TextInput(
            hint_text="⚡ Tweak live: e.g. 'Add gallons & drawing'...",
            multiline=False,
            font_size="14sp",
            background_color=ColorSystem.BG_DARK,
            foreground_color=ColorSystem.TEXT_PRIMARY,
            hint_text_color=ColorSystem.TEXT_HINT,
            cursor_color=ColorSystem.SECONDARY,
            padding=[dp(10), dp(10), dp(10), dp(10)]
        )
        self.txt_mutate.bind(on_text_validate=self.trigger_inline_mutation)
        self.mutate_bar.add_widget(self.txt_mutate)

        self.btn_mutate = Button(
            text="⚡ TWEAK",
            size_hint_x=None,
            width=dp(100),
            background_normal="",
            background_color=ColorSystem.SECONDARY,
            color=ColorSystem.TEXT_PRIMARY,
            bold=True,
            font_size="13sp"
        )
        self.btn_mutate.bind(on_release=self.trigger_inline_mutation)
        self.mutate_bar.add_widget(self.btn_mutate)

        self.layout.add_widget(self.mutate_bar)
        self.add_widget(self.layout)

    def _update_header_rect(self, instance, value):
        self.header_bg.pos = instance.pos
        self.header_bg.size = instance.size

    def _update_mutate_rect(self, instance, value):
        self.mutate_bg.pos = instance.pos
        self.mutate_bg.size = instance.size

    def set_module(self, descriptor, widget):
        prev_widget = self.active_module_widget
        if prev_widget is not None and prev_widget is not widget:
            for hook in ("on_pause", "on_unload"):
                if hasattr(prev_widget, hook):
                    try:
                        getattr(prev_widget, hook)()
                    except Exception as e:
                        print(f"[ModuleRunner] previous widget {hook} error: {e}")

        self.active_descriptor = descriptor
        self.active_module_widget = widget
        self.lbl_title.text = f"{descriptor.name}"

        self.viewport.clear_widgets()
        self.viewport.add_widget(widget)

        if hasattr(widget, 'on_resume'):
            try:
                widget.on_resume()
            except Exception as e:
                print(f"[ModuleRunner] on_resume error: {e}")
                from core.runner import build_error_boundary_widget
                err_widget = build_error_boundary_widget(
                    descriptor.name,
                    f"on_resume crashed: {type(e).__name__}: {e}",
                    on_fix_callback=lambda *_: self.open_in_forge(None),
                )
                self.active_module_widget = err_widget
                self.viewport.clear_widgets()
                self.viewport.add_widget(err_widget)

    def on_back_clicked(self, instance):
        if self.active_module_widget and hasattr(self.active_module_widget, 'on_pause'):
            try:
                self.active_module_widget.on_pause()
            except Exception as e:
                print(f"[ModuleRunner] on_pause error: {e}")
                
        if self.manager:
            self.manager.current = 'launcher'

    def fork_current_module(self, instance):
        if not self.active_descriptor:
            return
        new_desc = self.app_manager.module_mgr.fork(self.active_descriptor)
        Clock.schedule_once(lambda dt: self.app_manager.refresh_modules(), 0)
        Clock.schedule_once(lambda dt, d=new_desc: self.app_manager.launch_module(d), 0.05)

    def open_in_forge(self, instance):
        if not self.active_descriptor:
            return
        try:
            code = self.app_manager.module_mgr.read_code(self.active_descriptor)
            forge = self.manager.get_screen('forge')
            forge.load_descriptor_for_editing(self.active_descriptor, code)
            self.manager.current = 'forge'
        except Exception as e:
            print(f"Error opening code in forge: {e}")

    def trigger_inline_mutation(self, instance):
        instruction = self.txt_mutate.text.strip()
        if not instruction or not self.active_descriptor:
            return
        
        try:
            current_code = self.app_manager.module_mgr.read_code(self.active_descriptor)
        except Exception as e:
            print(f"Failed to read current code: {e}")
            return

        self.btn_mutate.text = "⏳ ..."
        is_json = self.active_descriptor.entrypoint.lower().endswith(".json")
        self.forge.mutate(current_code, instruction, is_json=is_json)

    def on_live_forge_success(self, instance, action, new_code, explanation):
        if action != "mutate":
            return
        self.btn_mutate.text = "⚡ TWEAK"
        self.txt_mutate.text = ""
        if not self.active_descriptor:
            return

        self.app_manager.module_mgr.save_code(self.active_descriptor, new_code)
        self.app_manager.launch_module(self.active_descriptor)

    def on_live_forge_error(self, instance, action, error_msg):
        self.btn_mutate.text = "⚡ TWEAK"
        print(f"[LiveForge Error] {error_msg}")
