"""Tests for Solar Panel Calculator OpenHubModule."""
import os

from core.module_manager import ModuleManager
from core.runner import ModuleLoader, verify_module_code
from core.security import HostAPI
from modules.solar_panel_calc.main import (
    calculate_solar_system,
    choose_string_layout,
    choose_wire_gauge,
    estimate_panel_specs,
)


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_panel_specs_and_wire_gauge_sizing():
    vmp, voc, imp, area = estimate_panel_specs(400.0)
    assert voc > vmp > 30.0
    assert 10.0 < imp < 13.0
    assert 1.7 < area < 2.1

    small_mm2, small_awg = choose_wire_gauge(10.0, 48.0, one_way_m=6.0)
    heavy_mm2, heavy_awg = choose_wire_gauge(60.0, 12.0, one_way_m=6.0)
    assert heavy_mm2 > small_mm2
    assert "AWG" in small_awg and "AWG" in heavy_awg


def test_string_layout_respects_mppt_cold_voc_limits():
    # 48V bus with 400W panels (Voc ~41.8V -> cold Voc ~48V): should wire in series >= 2
    s, p = choose_string_layout(panel_count=6, panel_voc=41.8, system_v=48)
    assert s >= 2
    assert s * p >= 6
    assert s * 41.8 * 1.15 <= 250.0

    # 12V bus with 200W panels (Voc ~24.6V): stays safely under 100V MPPT limit
    s12, p12 = choose_string_layout(panel_count=4, panel_voc=24.6, system_v=12)
    assert s12 * p12 >= 4
    assert s12 * 24.6 * 1.15 <= 100.0


def test_calculate_solar_system_sizing_outputs():
    res = calculate_solar_system(
        daily_kwh=4.0,
        sun_hours=4.0,
        panel_wp=400.0,
        system_v=24,
        autonomy_days=2.0,
        efficiency=0.80,
    )
    # 4000 Wh / (4h * 0.8) = 1250 Wp -> at least 4 x 400W panels
    assert res["min_panels"] == 4
    assert res["installed_panels"] >= 4
    assert res["installed_wp"] == res["installed_panels"] * 400.0
    assert res["est_daily_kwh"] >= 4.0
    # 4 kWh * 2 days / 0.8 DoD = 10 kWh -> ~416.7 Ah at 24V
    assert abs(res["battery_kwh"] - 10.0) < 0.01
    assert abs(res["battery_ah"] - (10000.0 / 24.0)) < 0.5
    assert res["mppt_v_class"] >= res["cold_voc"]
    assert res["mppt_amps"] >= (res["installed_wp"] / 24.0) * 1.25
    assert res["payback_years"] > 0.0


def test_solar_panel_calc_module_scans_verifies_and_loads_cleanly():
    mgr = ModuleManager(REPO_ROOT)
    perm, _ = mgr.scan()
    found = [d for d in perm if d.id == "solar_panel_calc"]
    assert len(found) == 1
    desc = found[0]
    assert desc.entrypoint.endswith("main.py")
    assert desc.badge == "SPC"
    assert desc.category == "Tools"

    code = mgr.read_code(desc)
    ok, msg = verify_module_code(code, dry_run=True)
    assert ok, msg

    host = HostAPI(desc.id, storage_root=REPO_ROOT)
    widget = ModuleLoader.load_module_widget(desc, host, safe=False)
    try:
        assert type(widget).__name__ == "OpenHubModule"
        assert widget.last_result["installed_panels"] >= 1

        # Presets and voltage toggles update calculation cleanly
        widget.apply_preset("home")
        assert widget.system_v == 48
        assert widget.sl_kwh.value == 14.0
        assert widget.last_result["installed_panels"] >= 8

        widget.set_system_voltage(12)
        assert widget.system_v == 12
        assert widget.last_result["system_v"] == 12

        # World Observation & Action Bus integration
        obs = HostAPI.get_world_observation("solar_panel_calc")
        assert obs is not None
        assert obs["system_v"] == 12
        ok_act, res = HostAPI.dispatch_world_action(
            {"type": "set_params", "daily_kwh": 3.0, "panel_wp": 300, "system_v": 24},
            module_id="solar_panel_calc",
        )
        assert ok_act is True
        assert res["ok"] is True
        assert res["state"]["system_v"] == 24
        assert res["state"]["panel_wp"] == 300.0
    finally:
        widget.on_pause()
