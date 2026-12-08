"""Tests for dropping in and running standalone Python OpenHubModule (.py) files."""
import json
import os
import tempfile

from core.module_manager import ModuleManager, infer_python_module_meta, is_pcb_circuit_file
from core.runner import ModuleLoader, verify_module_code
from core.security import HostAPI
from ui.studio import ForgeStudioScreen


SAMPLE_PY_MODULE = '''"""
Sample Solar Tracker (OpenHubModule)
Tracks azimuth and elevation angles for a dual-axis panel.
"""
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label


class OpenHubModule(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(orientation="vertical", **kwargs)
        self.host = None
        self.add_widget(Label(text="Solar Tracker Ready"))

    def on_load(self, host_api):
        self.host = host_api
'''


def test_infer_python_module_meta_extracts_docstring_title_and_description():
    name, desc, badge = infer_python_module_meta(SAMPLE_PY_MODULE, fallback_name="gemini-code-123.py")
    assert name == "Sample Solar Tracker"
    assert "azimuth" in desc.lower()
    assert badge == "SST"


def test_import_python_file_creates_runnable_module_without_json_parsing():
    with tempfile.TemporaryDirectory() as tmp:
        src_path = os.path.join(tmp, "gemini-code-999.py")
        with open(src_path, "w", encoding="utf-8") as f:
            f.write(SAMPLE_PY_MODULE)

        mgr = ModuleManager(tmp)
        desc = mgr.import_python_file(src_path)

        assert desc.id == "sample_solar_tracker"
        assert desc.name == "Sample Solar Tracker"
        assert desc.entrypoint.endswith("main.py")
        assert os.path.isfile(desc.entrypoint)
        assert os.path.isfile(desc.entrypoint + ".txt")
        assert not is_pcb_circuit_file(desc.entrypoint)

        perm, _ = mgr.scan()
        assert any(d.id == "sample_solar_tracker" for d in perm)

        widget = ModuleLoader.load_module_widget(desc, HostAPI(desc.id), safe=False)
        assert type(widget).__name__ == "OpenHubModule"


def test_scanner_discovers_loose_python_file_dropped_in_modules_dir():
    with tempfile.TemporaryDirectory() as tmp:
        mgr = ModuleManager(tmp)
        dropped = os.path.join(mgr.modules_dir, "quick_drop_tool.py")
        with open(dropped, "w", encoding="utf-8") as f:
            f.write(SAMPLE_PY_MODULE)

        perm, _ = mgr.scan()
        found = [d for d in perm if d.id == "quick_drop_tool"]
        assert len(found) == 1
        assert found[0].entrypoint == dropped

        widget = ModuleLoader.load_module_widget(found[0], HostAPI(found[0].id), safe=False)
        assert type(widget).__name__ == "OpenHubModule"


def test_studio_does_not_overwrite_json_chip_with_python_code():
    with tempfile.TemporaryDirectory() as tmp:
        mgr = ModuleManager(tmp)
        pcb_desc = mgr.create_pcb_chip(name="Pulse Test Chip")
        orig_json = mgr.read_code(pcb_desc)

        class _DummyApp:
            module_mgr = mgr

        class _DummyLabel:
            text = ""

        studio = ForgeStudioScreen.__new__(ForgeStudioScreen)
        studio.app_manager = _DummyApp()
        studio.active_descriptor = pcb_desc
        studio.lbl_editor_title = _DummyLabel()

        new_desc, msg = studio._save_editor_code(SAMPLE_PY_MODULE, default_prompt="pasted_py")
        assert new_desc.entrypoint.endswith(".py")
        assert new_desc.id != pcb_desc.id
        assert ".py" in msg

        # Original circuit.json remains untouched valid JSON
        assert json.loads(mgr.read_code(pcb_desc)) == json.loads(orig_json)


def test_installed_earthship_thermal_sim_module_loads():
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    mgr = ModuleManager(repo_root)
    perm, _ = mgr.scan()
    found = [d for d in perm if d.id == "earthship_thermal_sim"]
    assert len(found) == 1
    desc = found[0]
    assert desc.entrypoint.endswith("main.py")

    code = mgr.read_code(desc)
    ok, msg = verify_module_code(code, dry_run=True)
    assert ok, msg


def test_modules_and_circuits_are_cleanly_separated():
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    mgr = ModuleManager(repo_root)
    perm, _ = mgr.scan()
    circuits = mgr.scan_circuits()

    # modules/ has Python / L-system apps and zero Wireworld circuit.json chips
    assert len(perm) >= 14
    assert all(not is_pcb_circuit_file(d.entrypoint) for d in perm)
    assert any(d.id == "earthship_thermal_sim" for d in perm)
    assert any(d.id == "spirit_level" for d in perm)

    # circuits/ has all 27 Wireworld PCB chips
    assert len(circuits) >= 27
    assert all(is_pcb_circuit_file(d.entrypoint) for d in circuits)


def test_paste_and_run_strips_markdown_fences_and_launches():
    from kivy.uix.screenmanager import ScreenManager
    from core.forge_agent import ForgeEngine
    from core.hardware import HardwareBridge
    from ui.launcher import LauncherScreen

    with tempfile.TemporaryDirectory() as tmp:
        class _MiniApp:
            def __init__(self):
                self.hardware = HardwareBridge()
                self.module_mgr = ModuleManager(tmp)
                self.forge = ForgeEngine()
                self.launched = []

            def refresh_modules(self):
                perm, scratch = self.module_mgr.scan()
                launcher.update_all_modules(perm, scratch)

            def launch_module(self, desc):
                self.launched.append(desc.id)

        app = _MiniApp()
        sm = ScreenManager()
        launcher = LauncherScreen(app, name="launcher")
        sm.add_widget(launcher)

        fenced = f"Here is your OpenHub module:\n```python\n{SAMPLE_PY_MODULE}\n```\nEnjoy!"
        desc = launcher.paste_and_run_python(raw_text=fenced)
        assert desc is not None
        assert desc.id == "sample_solar_tracker"
        assert desc.entrypoint.endswith("main.py")

        # Single-tap on Apps-First Home tile launches the app directly
        launcher.on_tactile_tile_tap(desc)
        assert "sample_solar_tracker" in app.launched


def test_opt_in_pcb_pins_bridge_exposes_only_declared_python_modules():
    from core.deck_controller import DeckCircuitController
    from core.module_manager import extract_python_pcb_pins

    PINNED_PY = '''"""
Thermostat Bridge (OpenHubModule)
"""
from kivy.uix.boxlayout import BoxLayout

class OpenHubModule(BoxLayout):
    PCB_PINS = {"inputs": ["boost"], "outputs": ["heat_on"]}
'''

    with tempfile.TemporaryDirectory() as tmp:
        mgr = ModuleManager(tmp)
        pure_desc = mgr.create_python_module(SAMPLE_PY_MODULE, mod_id="pure_app")
        bridge_desc = mgr.create_python_module(PINNED_PY, mod_id="thermo_bridge")

        assert extract_python_pcb_pins(pure_desc.entrypoint) is None
        assert extract_python_pcb_pins(bridge_desc.entrypoint) == {
            "inputs": ["boost"],
            "outputs": ["heat_on"],
        }

        chips = mgr.list_pcb_chips()
        chip_ids = {c["id"] for c in chips}
        assert "thermo_bridge" in chip_ids
        assert "pure_app" not in chip_ids

        # Verify live PinBus roundtrip between HostAPI and DeckCircuitController
        ctrl = DeckCircuitController(root_dir=tmp)
        ctrl.sync_pinned_apps([bridge_desc])
        host = HostAPI("thermo_bridge", storage_root=tmp)
        received = []
        host.on_pin("boost", lambda pin, payload: received.append((pin, payload)))
        try:
            host.emit_pin("heat_on", value=1)
            st = ctrl.get_tile_visual_state("thermo_bridge")
            assert st["active"] is True

            # Simulate an incoming PCB pulse to app:thermo_bridge
            tile_obj = ctrl.engine.tiles["app:thermo_bridge"]
            ctrl._on_engine_tile_signal(tile_obj, "boost", {"value": 1})
            assert len(received) == 1
            assert received[0][0] == "boost"
        finally:
            host.clear_pin_handlers()
            ctrl.stop_clock()


def test_pcb_lab_does_not_auto_run_clock_at_boot_or_on_enter():
    from core.forge_agent import ForgeEngine
    from core.hardware import HardwareBridge
    from ui.pcb_lab import PCBLabScreen

    with tempfile.TemporaryDirectory() as tmp:
        class _MiniApp:
            def __init__(self):
                self.hardware = HardwareBridge()
                self.module_mgr = ModuleManager(tmp)
                self.forge = ForgeEngine()

        app = _MiniApp()
        pcb = PCBLabScreen(app)
        assert getattr(pcb.deck_controller, "_clock_ev", None) is None
        pcb.on_enter()
        assert getattr(pcb.deck_controller, "_clock_ev", None) is None
        pcb.toggle_pcb_clock(running=True)
        assert getattr(pcb.deck_controller, "_clock_ev", None) is not None
        pcb.on_leave()
        assert getattr(pcb.deck_controller, "_clock_ev", None) is None
        assert app.hardware.is_torch_active() is False


