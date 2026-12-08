"""Tests for Horizon 2 & 3: +PY PCB Lab bridges, Off-Grid Digital Twin sensors, and ACE JIT push."""
import importlib.util
import json
import os
import tempfile

from core.deck_controller import DeckCircuitController
from core.module_manager import ModuleManager
from core.runner import ModuleLoader
from core.security import HostAPI
from core.sync_server import get_offgrid_sensors, ingest_offgrid_sensors
from core.wireworld import WireworldEngine
from ui.pcb_canvas import WireworldPCBPanel

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_python_bridge_chips_appear_in_pcb_palette_and_place_with_named_pins():
    mgr = ModuleManager(REPO_ROOT)
    chips = mgr.list_pcb_chips()
    py_chips = {c["id"]: c for c in chips if c.get("kind") == "python_bridge"}
    assert "earthship_thermal_sim" in py_chips
    assert "solar_energy" in py_chips

    eng = WireworldEngine(cols=18, rows=14, tick_hz=8.0)
    panel = WireworldPCBPanel(engine=eng, chip_library_getter=mgr.list_pcb_chips)
    assert "__chip__:earthship_thermal_sim" in panel._pal_btns
    btn, _col = panel._pal_btns["__chip__:earthship_thermal_sim"]
    assert btn.text.startswith("+PY:")

    tile = eng.create_python_bridge_tile(
        col=3,
        row=4,
        module_id="earthship_thermal_sim",
        label=py_chips["earthship_thermal_sim"]["name"],
        badge=py_chips["earthship_thermal_sim"]["badge"],
        color=py_chips["earthship_thermal_sim"]["color"],
        pcb_pins=py_chips["earthship_thermal_sim"]["pcb_pins"],
    )
    assert tile is not None
    assert tile.tile_id == "app:earthship_thermal_sim"
    in_names = [p["name"] for p in tile.pins if p.get("dir") == "in"]
    out_names = [p["name"] for p in tile.pins if p.get("dir") == "out"]
    assert len(in_names) == 1 and in_names[0].startswith("SUN")
    assert len(out_names) == 1 and out_names[0].startswith("FREEZ")


def test_offgrid_digital_twin_sensors_feed_earthship_module():
    snap = ingest_offgrid_sensors({
        "node": "van_pi_test",
        "outdoor_temp_c": -3.5,
        "cabin_temp_c": 19.2,
        "tank_temp_c": 41.8,
        "solar_w": 285.0,
        "battery_v": 13.1,
    })
    assert snap["source"] == "van_pi_test"
    assert snap["outdoor_temp_c"] == -3.5
    assert get_offgrid_sensors()["tank_temp_c"] == 41.8

    mgr = ModuleManager(REPO_ROOT)
    perm, _ = mgr.scan()
    desc = next(d for d in perm if d.id == "earthship_thermal_sim")
    host = HostAPI(desc.id, storage_root=REPO_ROOT)
    host.get_server_host = lambda: ""
    widget = ModuleLoader.load_module_widget(desc, host, safe=False)
    try:
        widget._poll_live_twin(0)
        assert abs(float(widget.sl_out.value) - (-3.5)) < 0.05
        assert "19.2" in widget.status_lbl.text
        assert "41.8" in widget.status_lbl.text
    finally:
        widget.on_pause()


def test_ace_openhub_bridge_tool_lists_catalog_and_validates_jit_schema():
    bridge_path = "/home/mike/Documents/Nexus_Core/ACE/workspace/tools/openhub_bridge.py"
    assert os.path.isfile(bridge_path)
    spec = importlib.util.spec_from_file_location("ace_openhub_bridge", bridge_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod.SCHEMA["function"]["name"] == "openhub_bridge"
    # Unreachable port triggers local catalog fallback cleanly
    out = json.loads(mod.execute(action="list_modules", host="127.0.0.1:19999"))
    assert out["ok"] is True
    assert out["count"] >= 15
