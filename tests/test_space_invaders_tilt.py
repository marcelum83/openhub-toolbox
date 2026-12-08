"""Tests for Space Invaders Tilt OpenHubModule."""
import os
import random
import tempfile

from core.hardware import HardwareBridge
from core.module_manager import ModuleManager
from core.runner import ModuleLoader, verify_module_code
from core.security import HostAPI
from modules.space_invaders_tilt.main import (
    ALIEN_COLS,
    ALIEN_ROWS,
    SpaceInvadersEngine,
)


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_tilt_steering_deadzone_calibration_and_invert():
    eng = SpaceInvadersEngine(rng=random.Random(42))
    start_x = eng.player_x

    # Tiny tilt inside deadzone produces zero movement
    for _ in range(10):
        eng.step(0.05, raw_roll_deg=1.0)
    assert eng.steer_norm == 0.0
    assert abs(eng.player_x - start_x) < 1e-6

    # Negative Android roll (tilting right edge down) moves player right (+x)
    for _ in range(15):
        eng.step(0.05, raw_roll_deg=-18.0)
    assert eng.steer_norm > 0.2
    assert eng.player_x > start_x + 0.05

    # Calibrating at current angle re-zeros steering
    eng.calibrate_neutral(-18.0)
    assert eng.cal_roll == -18.0
    eng.step(0.05, raw_roll_deg=-18.0)
    assert eng.steer_norm == 0.0

    # Inverting axis reverses steering direction
    eng.calibrate_neutral(0.0)
    eng.player_x = 0.5
    eng.invert_tilt = True
    for _ in range(15):
        eng.step(0.05, raw_roll_deg=-18.0)
    assert eng.steer_norm < -0.2
    assert eng.player_x < 0.45


def test_shooting_alien_hit_bunker_erosion_and_wave_clear():
    eng = SpaceInvadersEngine(rng=random.Random(7))
    assert len(eng.aliens) == ALIEN_ROWS * ALIEN_COLS
    initial_bunkers = len(eng.bunkers)
    assert initial_bunkers > 0

    # Remove bunkers temporarily to test direct alien hit cleanly
    saved_bunkers = list(eng.bunkers)
    eng.bunkers = []
    target = eng.aliens[0]
    eng.player_x = target["x"]
    assert eng.fire_player_shot() is True

    hit_seen = False
    for _ in range(60):
        events = eng.step(0.03, raw_roll_deg=0.0)
        if any(ev == "alien_hit" for ev, _ in events):
            hit_seen = True
            break
    assert hit_seen is True
    assert eng.score >= 10
    assert eng.high_score == eng.score

    # Test bunker erosion from player bullet
    eng.bunkers = saved_bunkers
    cell = eng.bunkers[0]
    eng.player_x = cell["x"] + cell["w"] * 0.5
    eng.fire_cooldown = 0.0
    eng.player_bullets = []
    assert eng.fire_player_shot() is True
    for _ in range(40):
        eng.step(0.02, raw_roll_deg=0.0)
    assert any(c["hp"] < 2 for c in eng.bunkers) or len(eng.bunkers) < initial_bunkers

    # Killing the last remaining alien triggers wave_clear and advances to wave 2
    for a in eng.aliens:
        a["alive"] = False
    last_alien = eng.aliens[-1]
    last_alien["alive"] = True
    # Place close enough vertically so bullet intercepts before fast last-alien dodges
    last_alien["x"] = 0.5
    last_alien["y"] = 0.16
    eng.bunkers = []
    eng.player_x = 0.5
    eng.fire_cooldown = 0.0
    eng.player_bullets = []
    assert eng.fire_player_shot() is True
    cleared = False
    for _ in range(50):
        events = eng.step(0.02, raw_roll_deg=0.0)
        if any(ev == "wave_clear" for ev, _ in events):
            cleared = True
            break
    assert cleared is True
    assert eng.state == "wave_clear"

    # Wait out wave clear banner -> Wave 2 spawns fresh formation
    for _ in range(45):
        eng.step(0.05, raw_roll_deg=0.0)
    assert eng.state == "playing"
    assert eng.wave == 2
    assert sum(1 for a in eng.aliens if a["alive"]) == ALIEN_ROWS * ALIEN_COLS


def test_alien_formation_edge_bounce_and_descent():
    eng = SpaceInvadersEngine(rng=random.Random(11))
    initial_y = eng.aliens[0]["y"]
    initial_dir = eng.alien_dir

    # Step until formation reaches right edge, reverses, and drops
    bounced = False
    for _ in range(250):
        eng.step(0.03, raw_roll_deg=0.0)
        if eng.alien_dir != initial_dir:
            bounced = True
            break
    assert bounced is True
    assert eng.aliens[0]["y"] < initial_y - 0.02


def test_ufo_bonus_and_player_damage_game_over():
    eng = SpaceInvadersEngine(rng=random.Random(99))
    eng.bunkers = []
    # Clear aliens in center column so player laser has a clear shot to the UFO
    for a in eng.aliens:
        if abs(a["x"] - 0.5) < 0.2:
            a["alive"] = False
    eng.ufo = {
        "x": 0.5,
        "y": 0.925,
        "w": 0.12,
        "h": 0.05,
        "vx": 0.0,
        "points": 150,
    }
    eng.player_x = 0.5
    assert eng.fire_player_shot() is True
    ufo_hit = False
    for _ in range(50):
        events = eng.step(0.03, raw_roll_deg=0.0)
        if any(ev == "ufo_hit" for ev, _ in events):
            ufo_hit = True
            break
    assert ufo_hit is True
    assert eng.score >= 150
    assert eng.ufo is None

    # Repeated enemy hits reduce lives to 0 -> game_over
    eng.lives = 1
    eng.player_invuln = 0.0
    eng.enemy_bullets = [{
        "x": eng.player_x,
        "y": eng.player_y + 0.01,
        "w": 0.02,
        "h": 0.04,
        "vy": -0.5,
        "zigzag": False,
    }]
    events = eng.step(0.02, raw_roll_deg=0.0)
    assert any(ev == "game_over" for ev, _ in events)
    assert eng.state == "game_over"
    assert eng.lives == 0


def test_space_invaders_tilt_module_scans_verifies_loads_and_bridges():
    mgr = ModuleManager(REPO_ROOT)
    perm, _ = mgr.scan()
    found = [d for d in perm if d.id == "space_invaders_tilt"]
    assert len(found) == 1
    desc = found[0]
    assert desc.entrypoint.endswith("main.py")
    assert desc.badge == "INV"
    assert desc.category == "Apps"

    code = mgr.read_code(desc)
    ok, msg = verify_module_code(code, dry_run=True)
    assert ok, msg

    hw = HardwareBridge()
    with tempfile.TemporaryDirectory() as tmp_root:
        host = HostAPI(desc.id, hardware_bridge=hw, storage_root=tmp_root)
        widget = ModuleLoader.load_module_widget(desc, host, safe=False)
        try:
            assert type(widget).__name__ == "OpenHubModule"
            assert widget.engine.state == "playing"

            # Simulated Pixel tilt drives ship movement through HardwareBridge
            start_x = widget.engine.player_x
            hw.set_simulated_accel(-4.0, 0.0, 9.0)  # negative roll -> steer right
            for _ in range(12):
                widget._tick(0.04)
            assert widget.engine.player_x > start_x + 0.03
            assert "TILT" in widget.lbl_tilt.text

            # World Observation & Action Bus integration
            obs = HostAPI.get_world_observation("space_invaders_tilt")
            assert obs is not None
            assert obs["wave"] == 1
            assert obs["aliens_remaining"] == ALIEN_ROWS * ALIEN_COLS

            ok_act, res = HostAPI.dispatch_world_action(
                {"type": "fire"},
                module_id="space_invaders_tilt",
            )
            assert ok_act is True
            assert res["ok"] is True
            assert res["fired"] is True

            ok_pause, res_pause = HostAPI.dispatch_world_action(
                {"type": "toggle_pause"},
                module_id="space_invaders_tilt",
            )
            assert ok_pause is True
            assert res_pause["state"]["state"] == "paused"

            ok_restart, res_restart = HostAPI.dispatch_world_action(
                {"type": "restart"},
                module_id="space_invaders_tilt",
            )
            assert ok_restart is True
            assert res_restart["state"]["state"] == "playing"
            assert res_restart["state"]["score"] == 0
        finally:
            widget.on_pause()
