"""Tests for Solar Energy Studio OpenHubModule."""
import os
import tempfile

from core.deck_controller import DeckCircuitController
from core.hardware import HardwareBridge
from core.module_manager import ModuleManager, extract_python_pcb_pins
from core.runner import ModuleLoader, verify_module_code
from core.security import HostAPI
from modules.solar_energy.main import (
    lux_to_irradiance_wm2,
    optimal_tilt_deg,
    panel_incidence_cos,
    simulate_solar_day,
    solar_declination_deg,
    solar_position,
)


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_solar_geometry_and_optimal_tilt():
    # Summer solstice has positive declination (~+23.4 deg), winter negative (~-23.4 deg)
    assert 20.0 < solar_declination_deg(172) <= 23.5
    assert -23.5 <= solar_declination_deg(355) < -20.0

    # At latitude 51.5N, winter optimal tilt should be significantly steeper than summer
    summer_tilt = optimal_tilt_deg(51.5, 172)
    winter_tilt = optimal_tilt_deg(51.5, 355)
    assert 25.0 <= summer_tilt <= 32.0
    assert 70.0 <= winter_tilt <= 75.0
    assert winter_tilt > summer_tilt

    # Solar noon at 51.5N should face roughly due South (~180 deg) with high elevation in summer
    elev, az = solar_position(51.5, 172, 12.0)
    assert elev > 55.0
    assert 170.0 <= az <= 190.0

    # Midnight in winter is below the horizon
    elev_night, _ = solar_position(51.5, 355, 0.0)
    assert elev_night < 0.0
    assert panel_incidence_cos(elev_night, 0.0, 35.0, 180.0) == 0.0


def test_simulate_solar_day_yield_and_battery_dynamics():
    summer_clear = simulate_solar_day(
        array_wp=1000.0,
        tilt_deg=30.0,
        azimuth_deg=180.0,
        battery_wh=5000.0,
        load_w=80.0,
        latitude_deg=51.5,
        day_of_year=172,
        cloud_cover=0.05,
    )
    winter_cloudy = simulate_solar_day(
        array_wp=1000.0,
        tilt_deg=30.0,
        azimuth_deg=180.0,
        battery_wh=5000.0,
        load_w=80.0,
        latitude_deg=51.5,
        day_of_year=355,
        cloud_cover=0.75,
    )

    assert len(summer_clear["pv_watts"]) == 24
    assert len(summer_clear["soc_pct"]) == 24
    assert summer_clear["daily_yield_kwh"] > winter_cloudy["daily_yield_kwh"] * 3.0
    assert summer_clear["peak_watts"] > 600.0
    assert summer_clear["net_kwh"] > 0.0
    assert winter_cloudy["net_kwh"] < summer_clear["net_kwh"]
    assert 10.0 <= summer_clear["min_soc_pct"] <= 100.0
    assert 10.0 <= winter_cloudy["min_soc_pct"] <= 100.0
    assert summer_clear["autonomy_days"] > 1.0
    assert lux_to_irradiance_wm2(115000.0) == 1000.0


def test_solar_energy_module_scans_verifies_and_loads_cleanly():
    mgr = ModuleManager(REPO_ROOT)
    perm, _ = mgr.scan()
    found = [d for d in perm if d.id == "solar_energy"]
    assert len(found) == 1
    desc = found[0]
    assert desc.entrypoint.endswith("main.py")
    assert desc.badge == "SOL"
    assert desc.category == "Field"

    code = mgr.read_code(desc)
    ok, msg = verify_module_code(code, dry_run=True)
    assert ok, msg

    hw = HardwareBridge()
    host = HostAPI(desc.id, hardware_bridge=hw, storage_root=REPO_ROOT)
    widget = ModuleLoader.load_module_widget(desc, host, safe=False)
    try:
        assert type(widget).__name__ == "OpenHubModule"
        assert widget.last_sim["daily_yield_kwh"] > 0.0

        # Presets update sliders and recalculate
        widget.apply_preset("cabin")
        assert widget.sl_array.value == 2000
        assert widget.sl_batt.value == 10240

        widget.apply_preset("winter")
        assert widget.day_of_year == 355
        assert widget.sl_tilt.value == 60

        # Live sensor aim polls simulated hardware bridge cleanly
        hw.set_simulated_heading(175.0)
        hw.set_simulated_lux(69000.0)
        hw.set_simulated_accel(0.0, -4.9, 8.5)
        widget.toggle_live_aim()
        assert widget.live_aim is True
        widget._poll_sensors(0.1)
        assert abs(widget.azimuth_deg - 175.0) < 0.5
        assert widget.live_lux == 69000.0
        assert "LIVE AIM" in widget.aim_lbl.text

        # World Observation & Action Bus integration
        obs = HostAPI.get_world_observation("solar_energy")
        assert obs is not None
        assert obs["array_wp"] == 2000.0
        ok_act, res = HostAPI.dispatch_world_action(
            {"type": "set_params", "array_wp": 1200, "cloud_pct": 10},
            module_id="solar_energy",
        )
        assert ok_act is True
        assert res["ok"] is True
        assert res["state"]["array_wp"] == 1200.0
    finally:
        widget.on_pause()


def test_solar_energy_pcb_pins_bridge():
    mgr = ModuleManager(REPO_ROOT)
    perm, _ = mgr.scan()
    desc = next(d for d in perm if d.id == "solar_energy")

    pins = extract_python_pcb_pins(desc.entrypoint)
    assert pins == {
        "inputs": ["sun_pulse", "load_spike"],
        "outputs": ["battery_low", "surplus_power"],
    }

    with tempfile.TemporaryDirectory() as tmp:
        ctrl = DeckCircuitController(root_dir=tmp)
        ctrl.sync_pinned_apps([desc])
        host = HostAPI(desc.id, storage_root=tmp)
        widget = ModuleLoader.load_module_widget(desc, host, safe=False)
        try:
            # Force heavy load + heavy cloud to trigger battery_low output pin
            widget.sl_array.value = 100
            widget.sl_batt.value = 600
            widget.sl_load.value = 500
            widget.sl_cloud.value = 90
            widget.recalculate()
            st = ctrl.get_tile_visual_state("solar_energy")
            assert st["active"] is True

            # Incoming PCB load_spike pulse bumps Avg Load by +50W
            before_load = widget.sl_load.value
            tile_obj = ctrl.engine.tiles["app:solar_energy"]
            ctrl._on_engine_tile_signal(tile_obj, "load_spike", {"value": 1})
            assert widget.sl_load.value == before_load + 50.0
        finally:
            widget.on_pause()
            ctrl.stop_clock()
