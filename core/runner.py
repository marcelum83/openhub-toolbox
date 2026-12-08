"""
OpenHub Module Runner
Dynamically imports and mounts Kivy Widgets/Apps into the Host ScreenManager.
"""
import ast
import os
import sys
import inspect
import importlib.util
from kivy.uix.widget import Widget
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.scrollview import ScrollView
from kivy.app import App
from kivy.metrics import dp


FORBIDDEN_CODE_PATTERNS = (
    ("_keyboard.keyspressed", "References unsupported 'self._keyboard.keyspressed' attribute; use Window.bind(on_key_down=...) and touch Buttons."),
)


def verify_module_code(code, host_api=None, dry_run=True):
    """
    Pre-flight verification for dynamic Kivy module code.
    Checks Python syntax, forbidden anti-patterns, and optionally performs a headless
    instantiation dry-run (`on_load`, `on_resume`, and guaranteed `on_pause` cleanup).
    Returns `(is_valid: bool, message: str)`.
    """
    if not code or not code.strip():
        return False, "Module code is empty."

    try:
        tree = ast.parse(code)
        compile(tree, "<openhub_verify>", "exec")
    except SyntaxError as e:
        return False, f"SyntaxError at line {e.lineno}: {e.msg}"

    for pattern, reason in FORBIDDEN_CODE_PATTERNS:
        if pattern in code:
            return False, reason

    if not dry_run:
        return True, "Static verification passed."

    if host_api is None:
        try:
            from core.security import HostAPI
            host_api = HostAPI("__verify__")
        except Exception:
            host_api = None

    ns = {}
    instance = None
    try:
        exec(compile(tree, "<openhub_verify>", "exec"), ns)
        cls = ns.get("OpenHubModule")
        if isinstance(cls, type):
            instance = cls()
        else:
            for obj in ns.values():
                if isinstance(obj, type) and issubclass(obj, Widget) and obj not in (Widget, BoxLayout):
                    instance = obj()
                    break
        if instance is None:
            for obj in ns.values():
                if isinstance(obj, type) and issubclass(obj, App) and obj is not App:
                    app_inst = obj()
                    class _DummyRoot:
                        width = 800
                        height = 1200
                    app_inst.root = _DummyRoot()
                    if hasattr(app_inst, "build"):
                        instance = app_inst.build()
                    break
        if instance is None:
            return False, "No OpenHubModule, Widget, or App subclass found."

        if hasattr(instance, "on_load"):
            instance.on_load(host_api)
        if hasattr(instance, "on_resume"):
            instance.on_resume()
        return True, "Dry-run verification passed."
    except Exception as e:
        return False, f"Runtime dry-run error: {type(e).__name__}: {e}"
    finally:
        if instance is not None and hasattr(instance, "on_pause"):
            try:
                instance.on_pause()
            except Exception:
                pass


def build_error_boundary_widget(title, error_message, on_fix_callback=None):
    """Build a friendly in-app error boundary card when a module fails to load or resume."""
    root = BoxLayout(orientation="vertical", padding=dp(16), spacing=dp(12))

    header = Label(
        text=f"⚠️ Module Error: {title}",
        font_size="20sp",
        bold=True,
        color=(0.98, 0.35, 0.35, 1),
        size_hint_y=None,
        height=dp(38),
        halign="left",
        valign="middle",
    )
    header.bind(size=header.setter("text_size"))
    root.add_widget(header)

    hint = Label(
        text="OpenHub caught this crash inside an isolated error boundary so the launcher stayed alive.",
        font_size="13sp",
        color=(0.75, 0.78, 0.85, 1),
        size_hint_y=None,
        height=dp(40),
        halign="left",
        valign="top",
    )
    hint.bind(size=hint.setter("text_size"))
    root.add_widget(hint)

    scroll = ScrollView(size_hint_y=1)
    lbl_err = Label(
        text=str(error_message or "Unknown error"),
        font_size="13sp",
        color=(1.0, 0.82, 0.82, 1),
        size_hint_y=None,
        halign="left",
        valign="top",
    )
    lbl_err.bind(
        width=lambda inst, val: setattr(inst, "text_size", (val - dp(8), None)),
        texture_size=lambda inst, val: setattr(inst, "height", max(dp(80), val[1] + dp(12))),
    )
    scroll.add_widget(lbl_err)
    root.add_widget(scroll)

    if on_fix_callback:
        btn_fix = Button(
            text="🔧 AUTO-FIX / OPEN IN FORGE",
            size_hint_y=None,
            height=dp(50),
            background_normal="",
            background_color=(0.54, 0.36, 0.96, 1),
            color=(1, 1, 1, 1),
            bold=True,
            always_release=True,
        )
        btn_fix.bind(on_release=on_fix_callback)
        root.add_widget(btn_fix)

    return root


class ModuleLoader:
    @staticmethod
    def load_module_widget(module_descriptor, host_api, safe=False, on_fix_callback=None):
        """
        Dynamically loads the entrypoint file and instantiates the main widget.
        Supports:
        1. OpenHubModule class with on_load(host_api)
        2. Kivy App subclasses (calls app.build())
        3. Standalone Widget subclasses
        4. Declarative L-system JSON seeds (.json)
        When `safe=True`, exceptions return an Error Boundary widget instead of raising.
        """
        try:
            return ModuleLoader._load_module_widget_inner(module_descriptor, host_api)
        except Exception as e:
            if not safe:
                raise
            title = getattr(module_descriptor, "name", None) or getattr(module_descriptor, "id", "Module")
            return build_error_boundary_widget(title, f"{type(e).__name__}: {e}", on_fix_callback=on_fix_callback)

    @staticmethod
    def _load_module_widget_inner(module_descriptor, host_api):
        entrypoint = module_descriptor.entrypoint
        if not os.path.exists(entrypoint):
            # Check for .txt companion or .pyc compiled fallback
            txt_path = entrypoint + ".txt"
            pyc_path = entrypoint + "c" if entrypoint.endswith(".py") else entrypoint.replace(".py", ".pyc")
            if os.path.exists(txt_path):
                try:
                    import shutil
                    shutil.copyfile(txt_path, entrypoint)
                except Exception:
                    pass
            elif os.path.exists(pyc_path) and not entrypoint.lower().endswith(".json"):
                entrypoint = pyc_path
            else:
                raise FileNotFoundError(f"Entrypoint file not found: {entrypoint}")

        # 0. Wireworld+ PCB Chip or L-system JSON entrypoint
        if entrypoint.lower().endswith(".json"):
            import json
            with open(entrypoint, "r", encoding="utf-8") as f:
                raw_json = json.load(f)
            if isinstance(raw_json, dict) and (
                raw_json.get("format") == "wireworld_pcb"
                or ("cols" in raw_json and "rows" in raw_json and "tiles" in raw_json)
            ):
                from ui.pcb_module_view import PCBChipModuleWidget
                return PCBChipModuleWidget(
                    circuit_data=raw_json,
                    title=getattr(module_descriptor, "name", "PCB Chip"),
                    descriptor=module_descriptor,
                    host_api=host_api,
                )
            from core.lsystem_ui import build_widget_from_seed_file
            return build_widget_from_seed_file(entrypoint, host_api=host_api)

        # Add module directory to sys.path so it can import local helpers
        mod_dir = os.path.dirname(entrypoint)
        if mod_dir not in sys.path:
            sys.path.insert(0, mod_dir)

        spec = importlib.util.spec_from_file_location(f"openhub_mod_{module_descriptor.id}", entrypoint)
        if spec is None or spec.loader is None:
            raise ImportError(f"Could not create module spec for {entrypoint}")

        module = importlib.util.module_from_spec(spec)
        if spec.name in sys.modules:
            del sys.modules[spec.name]
        sys.modules[spec.name] = module
        try:
            spec.loader.exec_module(module)
        except Exception as e:
            raise RuntimeError(f"Error executing module code '{entrypoint}': {e}")

        # 1. Search for OpenHubModule first (Standard Architecture)
        if hasattr(module, "OpenHubModule"):
            cls = getattr(module, "OpenHubModule")
            instance = cls()
            if hasattr(instance, "on_load"):
                try:
                    instance.on_load(host_api)
                except Exception as e:
                    print(f"[ModuleLoader] Warning during on_load: {e}")
            return instance

        # 2. Search for Kivy App subclass (like standalone scripts)
        for name, obj in inspect.getmembers(module):
            if inspect.isclass(obj) and issubclass(obj, App) and obj != App:
                try:
                    app_instance = obj()
                    # Provide dummy root if script references self.root during build
                    class DummyRoot:
                        width = 800
                        height = 1200
                    app_instance.root = DummyRoot()
                    if hasattr(app_instance, "build"):
                        root_widget = app_instance.build()
                        if root_widget is not None:
                            if hasattr(root_widget, "on_load"):
                                try:
                                    root_widget.on_load(host_api)
                                except Exception:
                                    pass
                            return root_widget
                except Exception as e:
                    print(f"[ModuleLoader] App.build() error: {e}")

        # 3. Search for any Widget subclass
        for name, obj in inspect.getmembers(module):
            if inspect.isclass(obj) and issubclass(obj, Widget) and obj != Widget and obj != BoxLayout:
                try:
                    instance = obj()
                    if hasattr(instance, "on_load"):
                        try:
                            instance.on_load(host_api)
                        except Exception:
                            pass
                    # Wrap inside a full-screen BoxLayout container
                    container = BoxLayout(orientation='vertical')
                    container.add_widget(instance)
                    return container
                except Exception as e:
                    print(f"[ModuleLoader] Widget instantiation error: {e}")

        # Fallback if no widget found
        box = BoxLayout(orientation='vertical', padding=20)
        box.add_widget(Label(text=f"Loaded `{os.path.basename(entrypoint)}` successfully,\nbut no Kivy Widget or App class was detected."))
        return box
