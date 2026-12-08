"""Tests for Space Invaders Tilt OpenHubModule."""
import os
import random
import tempfile

from core.hardware import AndroidNativeAccelerometer, GRAVITY_EARTH, HardwareBridge
from core.module_manager import ModuleManager
from core.runner import ModuleLoader, verify_module_code
from core.security import HostAPI
from modules.space_invaders_tilt.main import (
    ALIEN_COLS,
    ALIEN_ROWS,
    SpaceInvadersEngine,
    _AndroidTiltReader,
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


def test_android_native_accel_sdl_and_hardware_fallback():
    # Tier 1: org.renpy.android.Hardware pure-Java listener (non-destructive, zero SDL race)
    class _FakeRenpyHardware:
        def __init__(self):
            self.enabled = False
            self.readings = iter([[0.0, 0.0, 0.0], [3.5, 0.0, 9.1], [3.5, 0.0, 9.1]])

        def accelerometerEnable(self, flag):
            self.enabled = bool(flag)

        def accelerometerReading(self):
            return next(self.readings, [3.5, 0.0, 9.1])

    fake_hw_java = _FakeRenpyHardware()
    accel_hw = AndroidNativeAccelerometer(sdl_getter=None, hw_backend=fake_hw_java)
    accel_hw._sdl_probed = True
    hw_bridge = HardwareBridge()
    hw_bridge.android_accel = accel_hw
    hw_bridge.plyer_accel = None

    # First read returns defaultRv [0,0,0] -> ignored (still simulated)
    _, _, sim_init = hw_bridge.get_orientation_angles()
    assert sim_init is True
    assert fake_hw_java.enabled is True

    # Second read returns real Android gravity vector (+3.5, 0, 9.1) -> positive roll
    _, roll_hw, sim_hw = hw_bridge.get_orientation_angles()
    assert sim_hw is False
    assert hw_bridge.get_accel_source() == "hardware"
    assert roll_hw > 15.0

    hw_bridge.stop_sensors()
    assert fake_hw_java.enabled is False

    # Tier 2: SDL2 Android_JNI_GetAccelerometerValues fallback + stale expiry (never freezes)
    samples = iter([(-3.4, 0.0, 9.2)])
    accel_sdl = AndroidNativeAccelerometer(sdl_getter=lambda: next(samples, None), hw_backend=None)
    accel_sdl._hw_probed = True

    hw_sdl = HardwareBridge()
    hw_sdl.android_accel = accel_sdl
    hw_sdl.plyer_accel = None

    pitch1, roll1, sim1 = hw_sdl.get_orientation_angles()
    assert sim1 is False
    assert hw_sdl.get_accel_source() == "sdl"
    assert roll1 < -15.0

    # Brief gaps between 50Hz sensor ticks reuse cached sample
    pitch2, roll2, sim2 = hw_sdl.get_orientation_angles()
    assert sim2 is False
    assert abs(roll2 - roll1) < 1e-6
    assert abs(pitch2 - pitch1) < 1e-6

    # After MAX_SDL_STALE_POLLS consecutive empty polls (e.g. drained by SDL_sysjoystick),
    # SDL sample expires instead of freezing forever
    for _ in range(AndroidNativeAccelerometer.MAX_SDL_STALE_POLLS + 1):
        _, _, sim_stale = hw_sdl.get_orientation_angles()
    assert sim_stale is True
    assert hw_sdl.get_accel_source() == "sim"


def test_space_invaders_android_fallback_drives_ship_and_calibrates():
    mgr = ModuleManager(REPO_ROOT)
    perm, _ = mgr.scan()
    desc = [d for d in perm if d.id == "space_invaders_tilt"][0]

    # 1. Legacy APK HardwareBridge where plyer returns simulated (0, 0, True) -> falls back to _AndroidTiltReader
    class _LegacyBrokenHardware:
        def start_sensors(self):
            pass

        def stop_sensors(self):
            pass

        def get_orientation_angles(self):
            return 0.0, 0.0, True

        def vibrate(self, ms=25):
            pass

        def play_tone(self, **kwargs):
            pass

    with tempfile.TemporaryDirectory() as tmp_root:
        host = HostAPI(desc.id, hardware_bridge=_LegacyBrokenHardware(), storage_root=tmp_root)
        widget = ModuleLoader.load_module_widget(desc, host, safe=False)
        try:
            # Inject SDL2-backed _AndroidTiltReader with right-tilt sample (-3.6, 0, 9.1)
            reader = _AndroidTiltReader(sdl_getter=lambda: (-3.6, 0.0, 9.1))
            reader._hw_probed = True
            widget._android_tilt = reader
            start_x = widget.engine.player_x
            for _ in range(12):
                widget._tick(0.04)

            assert widget.engine.sensor_simulated is False
            assert widget.engine.sensor_source == "sdl"
            assert "SDL" in widget.lbl_tilt.text
            assert widget.engine.player_x > start_x + 0.04

            # Calibrating zeroes against the live Android fallback angle, not 0.0
            widget.calibrate_tilt()
            assert widget.engine.cal_roll < -15.0
            widget._tick(0.04)
            assert widget.engine.steer_norm == 0.0
        finally:
            widget.on_pause()

    # 2. Live plyer parity (same HardwareBridge path as Solar Energy Studio) works directly
    class _LegacyWorkingPlyerHardware(_LegacyBrokenHardware):
        def get_orientation_angles(self):
            return 10.0, -20.0, False

    with tempfile.TemporaryDirectory() as tmp_root:
        host = HostAPI(desc.id, hardware_bridge=_LegacyWorkingPlyerHardware(), storage_root=tmp_root)
        widget = ModuleLoader.load_module_widget(desc, host, safe=False)
        try:
            reader = _AndroidTiltReader(sdl_getter=None, hw_backend=None)
            reader._hw_probed = True
            reader._sdl_probed = True
            widget._android_tilt = reader
            start_x = widget.engine.player_x
            for _ in range(12):
                widget._tick(0.04)

            assert widget.engine.sensor_simulated is False
            assert widget.engine.sensor_source == "imu"
            assert "IMU" in widget.lbl_tilt.text
            assert widget.engine.player_x > start_x + 0.04
        finally:
            widget.on_pause()


def test_ndk_sdl_sensor_takes_priority_and_delivers_live_roll():
    sample = [-3.4, 0.2, 9.2]
    accel = AndroidNativeAccelerometer(ndk_getter=lambda: tuple(sample))
    got = accel.read()
    assert got is not None
    ax, ay, az, src = got
    assert src == "ndk"
    assert abs(ax - (-3.4)) < 1e-4

    reader = _AndroidTiltReader(ndk_getter=lambda: tuple(sample))
    roll, rsrc = reader.read_roll_deg()
    assert rsrc == "ndk"
    assert roll < -15.0
