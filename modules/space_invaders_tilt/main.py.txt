"""
OpenHub Module: Space Invaders Tilt
Tilt-controlled retro Space Invaders arcade game powered by the Pixel 7a IMU accelerometer.
Supports zero-angle calibration, axis invert, adjustable sensitivity, auto-fire,
destructible pixel bunkers, mystery UFO bonuses, chiptune SFX, haptics, and
touch/keyboard controls for desktop play.
"""

import ctypes
import json
import math
import os
import random
import sys

from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, Ellipse, Line, Rectangle, RoundedRectangle
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.label import Label
from kivy.uix.widget import Widget

GRAVITY_EARTH = 9.80665


class _AndroidTiltReader:
    """
    Self-contained native Android accelerometer reader for Space Invaders Tilt.
    Works immediately over Wi-Fi module sync without requiring an APK rebuild.

    Tier 1: org.renpy.android.Hardware pure-Java `generic3AxisSensor`
            (compiled into p4a classes.dex, upgraded to SENSOR_DELAY_GAME ~50Hz).
            Never clears its buffer on read and never races with SDL_PumpEvents.
    Tier 2: libSDL2.so `Android_JNI_GetAccelerometerValues(float[3])`
            with stale-sample expiry so it cannot freeze when SDL_sysjoystick drains bHasNewData.
    """

    MAX_SDL_STALE_POLLS = 12
    SDL_INIT_SENSOR = 0x00008000
    SDL_SENSOR_ACCEL = 1

    def __init__(self, sdl_getter=None, hw_backend=None, ndk_getter=None):
        self._ndk_getter = ndk_getter
        self._ndk_probed = ndk_getter is not None
        self._ndk_sensor = None
        self._ndk_close_fn = None
        self._sdl_getter = sdl_getter
        self._sdl_probed = sdl_getter is not None
        self._sdl_nudge_done = False
        self._sdl_stale_polls = 0
        self._last_sdl_accel = None
        self._hw_backend = hw_backend
        self._hw_probed = hw_backend is not None
        self._hw_enabled = False
        self._hw_fast_attempted = False
        self._last_accel = None
        self._source = None

    @staticmethod
    def is_android():
        return hasattr(sys, "getandroidapilevel") or ("ANDROID_ARGUMENT" in os.environ)

    def _find_sdl2_lib(self):
        candidates = []
        try:
            from jnius import autoclass
            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            if activity is not None:
                native_dir = activity.getApplicationInfo().nativeLibraryDir
                if native_dir:
                    candidates.append(os.path.join(str(native_dir), "libSDL2.so"))
        except Exception:
            pass
        try:
            with open("/proc/self/maps", "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if "libSDL2.so" in line:
                        parts = line.strip().split()
                        if parts and parts[-1].endswith("libSDL2.so") and "!" not in parts[-1]:
                            if parts[-1] not in candidates:
                                candidates.append(parts[-1])
                            break
        except Exception:
            pass
        candidates.extend(["libSDL2.so", None])
        for cand in candidates:
            try:
                lib = ctypes.CDLL(cand)
                if getattr(lib, "SDL_SensorOpen", None) is not None or getattr(lib, "Android_JNI_GetAccelerometerValues", None) is not None:
                    return lib
            except Exception:
                continue
        return None

    def _probe_ndk_sensor(self):
        if self._ndk_probed:
            return self._ndk_getter is not None
        self._ndk_probed = True
        if not self.is_android():
            return False
        lib = self._find_sdl2_lib()
        if lib is None:
            return False
        try:
            init_sub = getattr(lib, "SDL_InitSubSystem", None)
            num_fn = getattr(lib, "SDL_NumSensors", None)
            type_fn = getattr(lib, "SDL_SensorGetDeviceType", None)
            open_fn = getattr(lib, "SDL_SensorOpen", None)
            upd_fn = getattr(lib, "SDL_SensorUpdate", None)
            data_fn = getattr(lib, "SDL_SensorGetData", None)
            close_fn = getattr(lib, "SDL_SensorClose", None)
            if not all((init_sub, num_fn, type_fn, open_fn, upd_fn, data_fn)):
                return False
            init_sub.argtypes = [ctypes.c_uint32]
            init_sub.restype = ctypes.c_int
            num_fn.argtypes = []
            num_fn.restype = ctypes.c_int
            type_fn.argtypes = [ctypes.c_int]
            type_fn.restype = ctypes.c_int
            open_fn.argtypes = [ctypes.c_int]
            open_fn.restype = ctypes.c_void_p
            upd_fn.argtypes = []
            upd_fn.restype = None
            data_fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_float), ctypes.c_int]
            data_fn.restype = ctypes.c_int
            if close_fn is not None:
                close_fn.argtypes = [ctypes.c_void_p]
                close_fn.restype = None
            if init_sub(self.SDL_INIT_SENSOR) < 0:
                return False
            accel_idx = None
            for idx in range(int(num_fn())):
                if int(type_fn(idx)) == self.SDL_SENSOR_ACCEL:
                    accel_idx = idx
                    break
            if accel_idx is None:
                return False
            ptr = open_fn(accel_idx)
            if not ptr:
                return False
            self._ndk_sensor = ptr
            self._ndk_close_fn = close_fn

            def _read_ndk(_upd=upd_fn, _get=data_fn, _ptr=ptr):
                _upd()
                buf = (ctypes.c_float * 3)()
                if _get(_ptr, buf, 3) == 0:
                    return (float(buf[0]), float(buf[1]), float(buf[2]))
                return None

            self._ndk_getter = _read_ndk
            return True
        except Exception:
            return False

    def _probe_sdl(self):
        if self._sdl_probed:
            return self._sdl_getter is not None
        self._sdl_probed = True
        if not self.is_android():
            return False

        candidates = []
        try:
            from jnius import autoclass
            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            if activity is not None:
                native_dir = activity.getApplicationInfo().nativeLibraryDir
                if native_dir:
                    candidates.append(os.path.join(str(native_dir), "libSDL2.so"))
        except Exception:
            pass

        try:
            with open("/proc/self/maps", "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if "libSDL2.so" in line:
                        parts = line.strip().split()
                        if parts and parts[-1].endswith("libSDL2.so"):
                            if parts[-1] not in candidates:
                                candidates.append(parts[-1])
                            break
        except Exception:
            pass

        candidates.extend(["libSDL2.so", None])

        for cand in candidates:
            try:
                lib = ctypes.CDLL(cand)
                fn = getattr(lib, "Android_JNI_GetAccelerometerValues", None)
                if fn is None:
                    continue
                fn.argtypes = [ctypes.POINTER(ctypes.c_float)]
                fn.restype = ctypes.c_int

                def _read_sdl(_fn=fn):
                    buf = (ctypes.c_float * 3)()
                    if _fn(buf):
                        # SDLSurface.java calls onNativeAccel(-x/g, y/g, z/g)
                        return (
                            -float(buf[0]) * GRAVITY_EARTH,
                            float(buf[1]) * GRAVITY_EARTH,
                            float(buf[2]) * GRAVITY_EARTH,
                        )
                    return None

                self._sdl_getter = _read_sdl
                return True
            except Exception:
                continue
        return False

    def _nudge_sdl_surface_sensor(self):
        if self._sdl_nudge_done or not self.is_android():
            return
        self._sdl_nudge_done = True
        try:
            from jnius import autoclass
            surface = autoclass("org.kivy.android.PythonActivity").getSurface()
            if surface is not None:
                surface.enableSensor(1, True)
                return
        except Exception:
            pass
        try:
            from jnius import autoclass
            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            if activity is None:
                return
            Class = autoclass("java.lang.Class")
            sdl_cls = Class.forName("org.libsdl.app.SDLActivity")
            surf_field = sdl_cls.getDeclaredField("mSurface")
            surf_field.setAccessible(True)
            surface = surf_field.get(None)
            if surface is not None:
                surface.enableSensor(1, True)  # Sensor.TYPE_ACCELEROMETER == 1
        except Exception:
            pass

    def _probe_renpy_hardware(self):
        if self._hw_probed:
            return self._hw_backend is not None
        self._hw_probed = True
        if not self.is_android():
            return False
        try:
            from jnius import autoclass
            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            if activity is None:
                return False
            try:
                Class = autoclass("java.lang.Class")
                try:
                    hw_cls = Class.forName("org.renpy.android.Hardware")
                except Exception:
                    hw_cls = Class.forName("org.renpy.android.Hardware", True, activity.getClassLoader())
                ctx_field = hw_cls.getDeclaredField("context")
                ctx_field.setAccessible(True)
                if ctx_field.get(None) is None:
                    ctx_field.set(None, activity)
            except Exception:
                pass
            self._hw_backend = autoclass("org.renpy.android.Hardware")
            return True
        except Exception:
            return False

    def _upgrade_hw_rate(self):
        """Upgrade org.renpy.android.Hardware listener from SENSOR_DELAY_NORMAL to SENSOR_DELAY_GAME (~50Hz)."""
        if self._hw_fast_attempted or not self.is_android() or self._hw_backend is None:
            return
        self._hw_fast_attempted = True
        try:
            from jnius import autoclass
            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            sensor_listener = getattr(self._hw_backend, "accelerometerSensor", None)
            if activity is None or sensor_listener is None:
                return
            Context = autoclass("android.content.Context")
            Sensor = autoclass("android.hardware.Sensor")
            SensorManager = autoclass("android.hardware.SensorManager")
            sm = activity.getSystemService(Context.SENSOR_SERVICE)
            accel = sm.getDefaultSensor(Sensor.TYPE_ACCELEROMETER) if sm is not None else None
            if sm is not None and accel is not None:
                sm.unregisterListener(sensor_listener, accel)
                sm.registerListener(sensor_listener, accel, SensorManager.SENSOR_DELAY_GAME)
        except Exception:
            pass

    def _ensure_hw_enabled(self):
        if self._hw_enabled:
            return True
        if not self._probe_renpy_hardware():
            return False
        try:
            self._hw_backend.accelerometerEnable(True)
            self._hw_enabled = True
            self._upgrade_hw_rate()
            return True
        except Exception:
            return False

    def start(self):
        self._sdl_stale_polls = 0
        self._hw_fast_attempted = False
        self._probe_ndk_sensor()
        self._ensure_hw_enabled()
        self._probe_sdl()

    def stop(self):
        if self._ndk_sensor is not None and self._ndk_close_fn is not None:
            try:
                self._ndk_close_fn(self._ndk_sensor)
            except Exception:
                pass
            self._ndk_sensor = None
            self._ndk_getter = None
            self._ndk_probed = False
        if self._hw_enabled and self._hw_backend is not None:
            try:
                self._hw_backend.accelerometerEnable(False)
            except Exception:
                pass
            self._hw_enabled = False
        self._hw_fast_attempted = False
        self._sdl_stale_polls = 0
        self._last_sdl_accel = None

    def read_roll_deg(self):
        """Return (roll_deg, source) where source is 'ndk', 'hw', or 'sdl', or None if unavailable."""
        sample = None
        source = None

        # 0. Direct Android NDK ASensorManager via libSDL2.so SDL_Sensor* (60Hz)
        if self._probe_ndk_sensor():
            try:
                got = self._ndk_getter()
                if got is not None:
                    ax, ay, az = got
                    if (ax * ax + ay * ay + az * az) > 0.04:
                        self._last_accel = (ax, ay, az)
                        self._source = "ndk"
                        sample = self._last_accel
                        source = "ndk"
            except Exception:
                pass

        # 1. Pure-Java org.renpy.android.Hardware (non-destructive, zero SDL_PumpEvents race)
        if sample is None and self._ensure_hw_enabled():
            try:
                vals = self._hw_backend.accelerometerReading()
                if vals is not None and len(vals) >= 3:
                    ax, ay, az = float(vals[0]), float(vals[1]), float(vals[2])
                    if (ax * ax + ay * ay + az * az) > 0.04:
                        self._last_accel = (ax, ay, az)
                        self._source = "hw"
                        sample = self._last_accel
                        source = "hw"
            except Exception:
                pass

        # 2. Fallback to libSDL2.so with stale-sample expiry so it never freezes
        if sample is None and self._probe_sdl():
            try:
                got = self._sdl_getter()
                if got is not None:
                    ax, ay, az = got
                    if (ax * ax + ay * ay + az * az) > 0.04:
                        self._last_sdl_accel = (ax, ay, az)
                        self._last_accel = (ax, ay, az)
                        self._source = "sdl"
                        self._sdl_stale_polls = 0
                        sample = self._last_sdl_accel
                        source = "sdl"
            except Exception:
                pass

            if sample is None:
                self._sdl_stale_polls += 1
                if self._sdl_stale_polls == 6:
                    self._nudge_sdl_surface_sensor()
                if (
                    self._last_sdl_accel is not None
                    and self._sdl_stale_polls <= self.MAX_SDL_STALE_POLLS
                ):
                    sample = self._last_sdl_accel
                    source = "sdl"
                else:
                    self._last_sdl_accel = None
                    if self._source == "sdl":
                        self._source = None

        if sample is None:
            return None

        ax, ay, az = sample
        denom = math.sqrt(ax * ax + ay * ay + az * az)
        if denom <= 0.0:
            return None
        roll_deg = math.atan2(ax, math.sqrt(ay * ay + az * az)) * (180.0 / math.pi)
        return roll_deg, source


# Classic 2-frame 8x6 / 8x5 arcade pixel bitmaps (1 = lit pixel)
SPRITE_SQUID = (
    (
        "00011000",
        "00111100",
        "01111110",
        "11011011",
        "11111111",
        "01011010",
    ),
    (
        "00011000",
        "00111100",
        "01111110",
        "11011011",
        "11111111",
        "10100101",
    ),
)

SPRITE_CRAB = (
    (
        "01000010",
        "00100100",
        "01111110",
        "11011011",
        "11111111",
        "10100101",
    ),
    (
        "01000010",
        "10100101",
        "11111111",
        "11011011",
        "01111110",
        "00100100",
    ),
)

SPRITE_OCTOPUS = (
    (
        "00111100",
        "11111111",
        "11011011",
        "11111111",
        "01100110",
        "10011001",
    ),
    (
        "00111100",
        "11111111",
        "11011011",
        "11111111",
        "00111100",
        "01000010",
    ),
)

SPRITE_UFO = (
    "0011111100",
    "0111111110",
    "1101111011",
    "1111111111",
    "0011001100",
)

SPRITE_PLAYER = (
    "000010000",
    "000111000",
    "011111110",
    "111111111",
    "111111111",
)

ALIEN_ROWS = 5
ALIEN_COLS = 8
BUNKER_COUNT = 4
BUNKER_COLS = 7
BUNKER_ROWS = 4
BUNKER_MASK = (
    "0111110",
    "1111111",
    "1111111",
    "1100011",
)

SENSITIVITY_LEVELS = (
    ("LOW", 0.72),
    ("MED", 1.00),
    ("HIGH", 1.38),
)


class SpaceInvadersEngine:
    """
    Pure-Python Space Invaders game state & simulation in normalized [0..1] arena coordinates.
    (0, 0) is bottom-left; (1, 1) is top-right.
    """

    def __init__(self, rng=None):
        self.rng = rng if rng is not None else random.Random()

        # Persistent / user preferences
        self.high_score = 0
        self.best_wave = 1
        self.cal_roll = 0.0
        self.invert_tilt = False
        self.sensitivity_idx = 1  # MED
        self.deadzone_deg = 2.2
        self.max_tilt_deg = 26.0
        self.auto_fire = False
        self.sfx_enabled = True

        # Live tilt & input telemetry
        self.raw_roll = 0.0
        self.filtered_roll = 0.0
        self.steer_norm = 0.0  # [-1..+1]
        self.sensor_simulated = True
        self.sensor_source = "sim"
        self.manual_move = 0.0  # -1 left, 0 none, +1 right
        self.fire_held = False

        # Core game state
        self.state = "playing"  # "playing" | "paused" | "wave_clear" | "game_over"
        self.score = 0
        self.lives = 3
        self.wave = 1
        self.next_extra_life = 1500
        self.elapsed = 0.0
        self.wave_clear_timer = 0.0

        # Player cannon
        self.player_x = 0.5
        self.player_y = 0.075
        self.player_w = 0.095
        self.player_h = 0.042
        self.player_speed = 0.88
        self.player_invuln = 0.0
        self.fire_cooldown = 0.0
        self.fire_interval = 0.28
        self.max_player_bullets = 2

        # Entities
        self.aliens = []
        self.alien_dir = 1.0
        self.alien_anim_frame = 0
        self.alien_step_accum = 0.0
        self.enemy_fire_timer = 1.1
        self.player_bullets = []
        self.enemy_bullets = []
        self.bunkers = []
        self.ufo = None
        self.ufo_spawn_timer = 14.0
        self.particles = []
        self.popups = []
        self.screen_shake = 0.0
        self.damage_flash = 0.0

        # Background twinkling stars
        self.stars = [
            {
                "x": self.rng.random(),
                "y": self.rng.random(),
                "size": 1.0 + self.rng.random() * 1.6,
                "phase": self.rng.random() * math.tau,
                "speed": 1.4 + self.rng.random() * 2.2,
                "depth": 0.3 + self.rng.random() * 0.7,
            }
            for _ in range(44)
        ]

        # Event queue consumed by UI for audio/haptics
        self.events = []

        self.reset_game()

    @property
    def sensitivity_label(self):
        return SENSITIVITY_LEVELS[self.sensitivity_idx][0]

    @property
    def sensitivity_scale(self):
        return SENSITIVITY_LEVELS[self.sensitivity_idx][1]

    def cycle_sensitivity(self):
        self.sensitivity_idx = (self.sensitivity_idx + 1) % len(SENSITIVITY_LEVELS)
        return self.sensitivity_label

    def calibrate_neutral(self, raw_roll=None):
        if raw_roll is not None:
            self.raw_roll = float(raw_roll)
        self.cal_roll = self.raw_roll
        self.filtered_roll = 0.0
        self.steer_norm = 0.0

    def reset_game(self):
        self.state = "playing"
        self.score = 0
        self.lives = 3
        self.wave = 1
        self.next_extra_life = 1500
        self.player_x = 0.5
        self.player_invuln = 0.8
        self.fire_cooldown = 0.0
        self.wave_clear_timer = 0.0
        self.screen_shake = 0.0
        self.damage_flash = 0.0
        self.player_bullets = []
        self.enemy_bullets = []
        self.particles = []
        self.popups = []
        self.ufo = None
        self.ufo_spawn_timer = self.rng.uniform(12.0, 18.0)
        self.events = []
        self._build_bunkers()
        self._spawn_wave(1)

    def _build_bunkers(self):
        self.bunkers = []
        bunker_w = 0.135
        bunker_h = 0.056
        cell_w = bunker_w / BUNKER_COLS
        cell_h = bunker_h / BUNKER_ROWS
        base_y = 0.165
        centers = [0.16, 0.386, 0.614, 0.84]
        for cx in centers:
            x0 = cx - bunker_w * 0.5
            for r in range(BUNKER_ROWS):
                mask_row = BUNKER_MASK[r]
                # Top of bunker is r=0 in mask -> higher y
                cy = base_y + (BUNKER_ROWS - 1 - r) * cell_h
                for c in range(BUNKER_COLS):
                    if mask_row[c] == "1":
                        self.bunkers.append({
                            "x": x0 + c * cell_w,
                            "y": cy,
                            "w": cell_w,
                            "h": cell_h,
                            "hp": 2,
                        })

    def _spawn_wave(self, wave_num):
        self.wave = int(wave_num)
        if self.wave > self.best_wave:
            self.best_wave = self.wave
        self.aliens = []
        self.player_bullets = []
        self.enemy_bullets = []
        self.ufo = None
        self.alien_dir = 1.0
        self.alien_anim_frame = 0
        self.alien_step_accum = 0.0
        self.enemy_fire_timer = max(0.45, 1.15 - (self.wave - 1) * 0.08)

        # Slightly lower start each wave (capped so player always has fair room)
        wave_drop = min(0.11, (self.wave - 1) * 0.022)
        top_y = 0.84 - wave_drop
        spacing_x = 0.092
        spacing_y = 0.068
        alien_w = 0.064
        alien_h = 0.042
        total_w = (ALIEN_COLS - 1) * spacing_x
        start_x = 0.5 - total_w * 0.5

        for row in range(ALIEN_ROWS):
            # row 0 = bottom, row 4 = top
            if row == ALIEN_ROWS - 1:
                kind, pts = "squid", 30
            elif row >= 2:
                kind, pts = "crab", 20
            else:
                kind, pts = "octopus", 10

            y = top_y - (ALIEN_ROWS - 1 - row) * spacing_y
            for col in range(ALIEN_COLS):
                x = start_x + col * spacing_x
                self.aliens.append({
                    "row": row,
                    "col": col,
                    "x": x,
                    "y": y,
                    "w": alien_w,
                    "h": alien_h,
                    "kind": kind,
                    "points": pts,
                    "alive": True,
                })

    def compute_tilt_steer(self, raw_roll_deg):
        """
        Convert raw accelerometer roll (deg) into normalized steering [-1.0, +1.0].
        On Android portrait, tilting right edge down yields negative roll (x < 0),
        so steer_angle = -(raw_roll - cal_roll) makes tilting right steer right (+x).
        """
        self.raw_roll = float(raw_roll_deg)
        rel_roll = self.raw_roll - self.cal_roll
        signed = rel_roll if self.invert_tilt else -rel_roll

        # Smooth low-pass filter to eliminate micro-jitter
        alpha = 0.34
        self.filtered_roll = self.filtered_roll + alpha * (signed - self.filtered_roll)

        mag = abs(self.filtered_roll)
        if mag <= self.deadzone_deg:
            self.steer_norm = 0.0
            return 0.0

        span = max(4.0, self.max_tilt_deg - self.deadzone_deg)
        norm = min(1.0, (mag - self.deadzone_deg) / span)
        # Gentle non-linear curve for fine precision near center and snappy escapes at steeper tilt
        curved = (norm ** 1.15) * self.sensitivity_scale
        clamped = max(-1.25, min(1.25, math.copysign(curved, self.filtered_roll)))
        self.steer_norm = clamped
        return clamped

    def fire_player_shot(self):
        """Attempt to fire a player laser bolt. Returns True if fired."""
        if self.state != "playing":
            return False
        if self.fire_cooldown > 0.0:
            return False
        if len(self.player_bullets) >= self.max_player_bullets:
            return False

        self.player_bullets.append({
            "x": self.player_x,
            "y": self.player_y + self.player_h * 0.55,
            "w": 0.011,
            "h": 0.036,
            "vy": 1.32,
        })
        self.fire_cooldown = self.fire_interval
        self.events.append(("laser", 0))
        return True

    def _add_score(self, pts, x=None, y=None, color=(0.35, 1.0, 0.55, 1.0)):
        self.score += int(pts)
        if self.score > self.high_score:
            self.high_score = self.score
        if self.score >= self.next_extra_life:
            self.next_extra_life += 1500
            if self.lives < 5:
                self.lives += 1
                self.events.append(("extra_life", self.lives))
                self.popups.append({
                    "text": "+1 UP!",
                    "x": self.player_x,
                    "y": self.player_y + 0.08,
                    "life": 1.1,
                    "max_life": 1.1,
                    "color": (0.25, 1.0, 0.65, 1.0),
                })
        if x is not None and y is not None:
            self.popups.append({
                "text": f"+{int(pts)}",
                "x": x,
                "y": y,
                "life": 0.65,
                "max_life": 0.65,
                "color": color,
            })

    def _spawn_explosion(self, x, y, color, count=10, speed=0.35):
        for _ in range(count):
            angle = self.rng.random() * math.tau
            spd = speed * (0.35 + self.rng.random() * 0.85)
            life = 0.25 + self.rng.random() * 0.35
            self.particles.append({
                "x": x,
                "y": y,
                "vx": math.cos(angle) * spd,
                "vy": math.sin(angle) * spd,
                "size": 0.007 + self.rng.random() * 0.009,
                "life": life,
                "max_life": life,
                "color": color,
            })

    def _hit_player(self):
        if self.player_invuln > 0.0 or self.state != "playing":
            return
        self.lives -= 1
        self.player_invuln = 1.6
        self.screen_shake = 0.32
        self.damage_flash = 0.38
        self._spawn_explosion(self.player_x, self.player_y, (1.0, 0.38, 0.22, 1.0), count=18, speed=0.48)
        self.events.append(("player_hit", self.lives))
        if self.lives <= 0:
            self.lives = 0
            self.state = "game_over"
            self.events.append(("game_over", self.score))

    @staticmethod
    def _rects_overlap(ax, ay, aw, ah, bx, by, bw, bh):
        return (
            abs(ax - bx) * 2.0 < (aw + bw)
            and abs(ay - by) * 2.0 < (ah + bh)
        )

    def step(self, dt, raw_roll_deg=None):
        """Advance simulation by `dt` seconds. Returns list of emitted audio/haptic events."""
        dt = max(0.0, min(0.08, float(dt)))
        self.events = []
        self.elapsed += dt

        if raw_roll_deg is not None:
            self.compute_tilt_steer(raw_roll_deg)

        # Decay visual feedback timers even during wave_clear / game_over
        if self.screen_shake > 0.0:
            self.screen_shake = max(0.0, self.screen_shake - dt * 1.4)
        if self.damage_flash > 0.0:
            self.damage_flash = max(0.0, self.damage_flash - dt * 1.6)

        # Update particles & floating popups
        alive_particles = []
        for p in self.particles:
            p["life"] -= dt
            if p["life"] > 0.0:
                p["x"] += p["vx"] * dt
                p["y"] += p["vy"] * dt
                p["vx"] *= 0.96
                p["vy"] *= 0.96
                alive_particles.append(p)
        self.particles = alive_particles

        alive_popups = []
        for pop in self.popups:
            pop["life"] -= dt
            if pop["life"] > 0.0:
                pop["y"] += 0.075 * dt
                alive_popups.append(pop)
        self.popups = alive_popups

        if self.state == "paused" or self.state == "game_over":
            return self.events

        if self.state == "wave_clear":
            self.wave_clear_timer -= dt
            if self.wave_clear_timer <= 0.0:
                self.state = "playing"
                # Repair a little bunker damage between waves if completely wiped
                if len(self.bunkers) < 16:
                    self._build_bunkers()
                self._spawn_wave(self.wave + 1)
            return self.events

        # --- PLAYING STATE ---
        if self.player_invuln > 0.0:
            self.player_invuln = max(0.0, self.player_invuln - dt)
        if self.fire_cooldown > 0.0:
            self.fire_cooldown = max(0.0, self.fire_cooldown - dt)

        # 1. Move player via tilt + manual keyboard/button input
        combined_input = self.steer_norm + (self.manual_move * 0.95)
        combined_input = max(-1.35, min(1.35, combined_input))
        self.player_x += combined_input * self.player_speed * dt
        half_pw = self.player_w * 0.5
        self.player_x = max(half_pw + 0.02, min(1.0 - half_pw - 0.02, self.player_x))

        # 2. Fire if auto-fire or trigger held
        if self.auto_fire or self.fire_held:
            self.fire_player_shot()

        # 3. Mystery UFO saucer
        if self.ufo is None:
            self.ufo_spawn_timer -= dt
            if self.ufo_spawn_timer <= 0.0:
                direction = 1.0 if self.rng.random() < 0.5 else -1.0
                self.ufo = {
                    "x": -0.06 if direction > 0 else 1.06,
                    "y": 0.925,
                    "w": 0.11,
                    "h": 0.038,
                    "vx": direction * (0.24 + min(0.12, self.wave * 0.015)),
                    "points": self.rng.choice([50, 100, 150, 300]),
                }
                self.events.append(("ufo_spawn", 0))
        else:
            self.ufo["x"] += self.ufo["vx"] * dt
            if self.ufo["x"] < -0.12 or self.ufo["x"] > 1.12:
                self.ufo = None
                self.ufo_spawn_timer = self.rng.uniform(14.0, 22.0)

        # 4. Move alien formation
        living_aliens = [a for a in self.aliens if a["alive"]]
        total_aliens = max(1, len(self.aliens))
        alive_count = len(living_aliens)

        if alive_count == 0:
            self.state = "wave_clear"
            self.wave_clear_timer = 1.7
            self.events.append(("wave_clear", self.wave))
            return self.events

        # Classic arcade speed ramp as remaining aliens drop
        killed_ratio = 1.0 - (alive_count / float(total_aliens))
        wave_boost = 1.0 + min(1.15, (self.wave - 1) * 0.14)
        base_speed = (0.075 + 0.36 * (killed_ratio ** 1.7)) * wave_boost
        if alive_count == 1:
            base_speed *= 1.45

        dx = self.alien_dir * base_speed * dt
        self.alien_step_accum += abs(dx)
        if self.alien_step_accum >= 0.022:
            self.alien_step_accum = 0.0
            self.alien_anim_frame = 1 - self.alien_anim_frame

        hit_edge = False
        for a in living_aliens:
            nx = a["x"] + dx
            if (self.alien_dir > 0 and nx + a["w"] * 0.5 >= 0.97) or (
                self.alien_dir < 0 and nx - a["w"] * 0.5 <= 0.03
            ):
                hit_edge = True
                break

        if hit_edge:
            self.alien_dir *= -1.0
            drop_y = 0.034 + min(0.012, (self.wave - 1) * 0.002)
            for a in living_aliens:
                a["y"] -= drop_y
        else:
            for a in living_aliens:
                a["x"] += dx

        # Check if aliens crushed bunkers or reached player defense line
        surviving_bunkers = []
        for cell in self.bunkers:
            cx = cell["x"] + cell["w"] * 0.5
            cy = cell["y"] + cell["h"] * 0.5
            crushed = False
            for a in living_aliens:
                if self._rects_overlap(a["x"], a["y"], a["w"], a["h"], cx, cy, cell["w"], cell["h"]):
                    crushed = True
                    break
            if not crushed:
                surviving_bunkers.append(cell)
        self.bunkers = surviving_bunkers

        for a in living_aliens:
            if a["y"] - a["h"] * 0.5 <= self.player_y + self.player_h * 0.45:
                self.lives = 0
                self.state = "game_over"
                self.screen_shake = 0.45
                self.damage_flash = 0.5
                self.events.append(("game_over", self.score))
                return self.events

        # 5. Enemy firing (only bottom-most alive alien per column can fire)
        self.enemy_fire_timer -= dt
        max_enemy_bullets = min(6, 2 + self.wave // 2)
        if self.enemy_fire_timer <= 0.0 and len(self.enemy_bullets) < max_enemy_bullets:
            bottom_by_col = {}
            for a in living_aliens:
                col = a["col"]
                if col not in bottom_by_col or a["y"] < bottom_by_col[col]["y"]:
                    bottom_by_col[col] = a
            shooters = list(bottom_by_col.values())
            if shooters:
                # Bias slightly toward aliens near player_x for exciting dodging
                shooters.sort(key=lambda s: abs(s["x"] - self.player_x))
                pool = shooters[: max(1, min(3, len(shooters)))]
                shooter = self.rng.choice(pool if self.rng.random() < 0.65 else shooters)
                bolt_speed = 0.42 + min(0.28, (self.wave - 1) * 0.035)
                self.enemy_bullets.append({
                    "x": shooter["x"],
                    "y": shooter["y"] - shooter["h"] * 0.5,
                    "w": 0.013,
                    "h": 0.034,
                    "vy": -bolt_speed,
                    "zigzag": self.rng.random() < 0.45,
                })
            base_cd = max(0.32, 1.05 - (self.wave - 1) * 0.075)
            self.enemy_fire_timer = self.rng.uniform(base_cd * 0.65, base_cd * 1.25)

        # 6. Update player bullets & check collisions
        new_p_bullets = []
        for b in self.player_bullets:
            b["y"] += b["vy"] * dt
            if b["y"] > 1.02:
                continue

            consumed = False

            # Bunker collision
            for idx, cell in enumerate(self.bunkers):
                cx = cell["x"] + cell["w"] * 0.5
                cy = cell["y"] + cell["h"] * 0.5
                if self._rects_overlap(b["x"], b["y"], b["w"], b["h"], cx, cy, cell["w"], cell["h"]):
                    cell["hp"] -= 1
                    if cell["hp"] <= 0:
                        self.bunkers.pop(idx)
                    self._spawn_explosion(b["x"], b["y"], (0.20, 0.92, 0.48, 1.0), count=4, speed=0.18)
                    consumed = True
                    break
            if consumed:
                continue

            # UFO collision
            if self.ufo is not None and self._rects_overlap(
                b["x"], b["y"], b["w"], b["h"],
                self.ufo["x"], self.ufo["y"], self.ufo["w"], self.ufo["h"],
            ):
                pts = self.ufo["points"]
                self._add_score(pts, self.ufo["x"], self.ufo["y"], color=(1.0, 0.32, 0.48, 1.0))
                self._spawn_explosion(self.ufo["x"], self.ufo["y"], (1.0, 0.25, 0.42, 1.0), count=16, speed=0.42)
                self.screen_shake = 0.22
                self.events.append(("ufo_hit", pts))
                self.ufo = None
                self.ufo_spawn_timer = self.rng.uniform(15.0, 24.0)
                continue

            # Alien collision
            for a in living_aliens:
                if not a["alive"]:
                    continue
                if self._rects_overlap(b["x"], b["y"], b["w"], b["h"], a["x"], a["y"], a["w"], a["h"]):
                    a["alive"] = False
                    if a["kind"] == "squid":
                        col_rgb = (0.98, 0.36, 0.78, 1.0)
                    elif a["kind"] == "crab":
                        col_rgb = (0.14, 0.86, 0.98, 1.0)
                    else:
                        col_rgb = (0.35, 0.98, 0.42, 1.0)
                    self._add_score(a["points"], a["x"], a["y"], color=col_rgb)
                    self._spawn_explosion(a["x"], a["y"], col_rgb, count=9, speed=0.30)
                    self.events.append(("alien_hit", a["points"]))
                    consumed = True
                    break
            if consumed:
                continue

            # Mid-air bullet intercept!
            for e_idx, eb in enumerate(self.enemy_bullets):
                if self._rects_overlap(b["x"], b["y"], b["w"], b["h"], eb["x"], eb["y"], eb["w"] * 1.4, eb["h"]):
                    self.enemy_bullets.pop(e_idx)
                    self._spawn_explosion(b["x"], b["y"], (1.0, 0.92, 0.35, 1.0), count=6, speed=0.22)
                    consumed = True
                    break
            if consumed:
                continue

            new_p_bullets.append(b)
        self.player_bullets = new_p_bullets

        # 7. Update enemy bullets & check collisions
        new_e_bullets = []
        for eb in self.enemy_bullets:
            eb["y"] += eb["vy"] * dt
            if eb["y"] < -0.02:
                continue

            consumed = False
            # Bunker collision
            for idx, cell in enumerate(self.bunkers):
                cx = cell["x"] + cell["w"] * 0.5
                cy = cell["y"] + cell["h"] * 0.5
                if self._rects_overlap(eb["x"], eb["y"], eb["w"], eb["h"], cx, cy, cell["w"], cell["h"]):
                    cell["hp"] -= 1
                    if cell["hp"] <= 0:
                        self.bunkers.pop(idx)
                    self._spawn_explosion(eb["x"], eb["y"], (0.98, 0.52, 0.20, 1.0), count=5, speed=0.20)
                    consumed = True
                    break
            if consumed:
                continue

            # Player collision
            if self._rects_overlap(
                eb["x"], eb["y"], eb["w"], eb["h"],
                self.player_x, self.player_y, self.player_w * 0.85, self.player_h * 0.85,
            ):
                self._hit_player()
                continue

            new_e_bullets.append(eb)
        self.enemy_bullets = new_e_bullets

        # Check wave clear right after killing last alien
        if not any(a["alive"] for a in self.aliens):
            self.state = "wave_clear"
            self.wave_clear_timer = 1.7
            self.events.append(("wave_clear", self.wave))

        return self.events

    def get_snapshot(self):
        return {
            "state": self.state,
            "score": self.score,
            "high_score": self.high_score,
            "best_wave": self.best_wave,
            "wave": self.wave,
            "lives": self.lives,
            "aliens_remaining": sum(1 for a in self.aliens if a["alive"]),
            "player_x": round(self.player_x, 4),
            "raw_roll_deg": round(self.raw_roll, 2),
            "cal_roll_deg": round(self.cal_roll, 2),
            "steer_norm": round(self.steer_norm, 3),
            "invert_tilt": self.invert_tilt,
            "sensitivity": self.sensitivity_label,
            "auto_fire": self.auto_fire,
            "sfx_enabled": self.sfx_enabled,
            "sensor_simulated": self.sensor_simulated,
            "sensor_source": self.sensor_source,
            "ufo_active": self.ufo is not None,
            "bunker_cells": len(self.bunkers),
        }


class TiltBarWidget(Widget):
    """Compact live IMU tilt horizon gauge showing deadzone, neutral, and steering impulse."""

    def __init__(self, engine, **kwargs):
        super().__init__(**kwargs)
        self.engine = engine
        self.bind(pos=self.redraw, size=self.redraw)

    def redraw(self, *args):
        self.canvas.clear()
        x0, y0 = self.x, self.y
        w, h = self.width, self.height
        if w < dp(30) or h < dp(8):
            return

        cx = x0 + w * 0.5
        cy = y0 + h * 0.5
        steer = max(-1.0, min(1.0, self.engine.steer_norm))
        dz_ratio = min(0.25, self.engine.deadzone_deg / max(1.0, self.engine.max_tilt_deg))
        dz_px = (w * 0.46) * dz_ratio

        with self.canvas:
            # Track background
            Color(0.08, 0.10, 0.16, 1.0)
            RoundedRectangle(pos=(x0, y0), size=(w, h), radius=[dp(6)])
            Color(0.20, 0.26, 0.38, 0.75)
            Line(rounded_rectangle=(x0 + 1, y0 + 1, w - 2, h - 2, dp(6)), width=1.0)

            # Deadzone band around center
            Color(0.22, 0.30, 0.42, 0.45)
            Rectangle(pos=(cx - dz_px, y0 + dp(3)), size=(dz_px * 2.0, h - dp(6)))

            # Active tilt bar from center toward steer direction
            bar_len = abs(steer) * (w * 0.46)
            if bar_len > 1.5:
                if abs(steer) > 0.78:
                    Color(0.98, 0.74, 0.14, 0.92)
                else:
                    Color(0.15, 0.92, 0.48, 0.92)
                bx = cx if steer >= 0 else (cx - bar_len)
                RoundedRectangle(pos=(bx, y0 + dp(4)), size=(bar_len, h - dp(8)), radius=[dp(3)])

            # Center tick
            Color(0.85, 0.90, 0.98, 0.85)
            Line(points=[cx, y0 + dp(2), cx, y0 + h - dp(2)], width=1.4)

            # Moving puck
            px = cx + steer * (w * 0.46)
            pr = min(h * 0.36, dp(6))
            Color(1.0, 1.0, 1.0, 0.95)
            Ellipse(pos=(px - pr, cy - pr), size=(pr * 2.0, pr * 2.0))


class SpaceInvadersCanvas(Widget):
    """High-FPS Kivy canvas renderer and touch-fire/drag surface for SpaceInvadersEngine."""

    def __init__(self, engine, on_tap_restart=None, **kwargs):
        super().__init__(**kwargs)
        self.engine = engine
        self.on_tap_restart = on_tap_restart
        self._active_touch_uid = None
        self._drag_last_x = None
        self.bind(pos=self.redraw, size=self.redraw)

    def _draw_pixel_sprite(self, grid, cx, cy, w, h, color):
        rows = len(grid)
        cols = len(grid[0])
        pw = w / float(cols)
        ph = h / float(rows)
        left = cx - w * 0.5
        top = cy + h * 0.5
        Color(*color)
        for r, row_str in enumerate(grid):
            py = top - (r + 1) * ph
            for c, ch in enumerate(row_str):
                if ch == "1":
                    Rectangle(pos=(left + c * pw, py), size=(pw + 0.4, ph + 0.4))

    def on_touch_down(self, touch):
        if not self.collide_point(*touch.pos):
            return super().on_touch_down(touch)

        if self.engine.state == "game_over":
            if callable(self.on_tap_restart):
                self.on_tap_restart()
            return True

        self._active_touch_uid = touch.uid
        self._drag_last_x = touch.x
        self.engine.fire_held = True
        self.engine.fire_player_shot()
        return True

    def on_touch_move(self, touch):
        if touch.uid != self._active_touch_uid:
            return super().on_touch_move(touch)
        # Allow smooth touch-drag steering when sensor is simulated (desktop) or user drags horizontally
        if self.engine.sensor_simulated and self.width > dp(20):
            nx = (touch.x - self.x) / float(self.width)
            half_pw = self.engine.player_w * 0.5
            self.engine.player_x = max(half_pw + 0.02, min(1.0 - half_pw - 0.02, nx))
        self._drag_last_x = touch.x
        return True

    def on_touch_up(self, touch):
        if touch.uid == self._active_touch_uid:
            self._active_touch_uid = None
            self._drag_last_x = None
            self.engine.fire_held = False
            return True
        return super().on_touch_up(touch)

    def redraw(self, *args):
        self.canvas.clear()
        w, h = self.width, self.height
        if w < dp(40) or h < dp(40):
            return

        eng = self.engine
        shake_x = 0.0
        shake_y = 0.0
        if eng.screen_shake > 0.0:
            amp = eng.screen_shake * dp(11)
            shake_x = math.sin(eng.elapsed * 85.0) * amp
            shake_y = math.cos(eng.elapsed * 73.0) * amp * 0.6

        x0 = self.x + shake_x
        y0 = self.y + shake_y

        def sx(nx):
            return x0 + nx * w

        def sy(ny):
            return y0 + ny * h

        with self.canvas:
            # Deep space arcade cabinet backdrop
            Color(0.03, 0.04, 0.08, 1.0)
            RoundedRectangle(pos=(self.x, self.y), size=(w, h), radius=[dp(10)])

            # Subtle neon CRT cabinet border
            Color(0.14, 0.72, 0.44, 0.45)
            Line(rounded_rectangle=(self.x + 1, self.y + 1, w - 2, h - 2, dp(10)), width=1.2)

            # Twinkling parallax starfield
            parallax = -eng.steer_norm * 0.03
            for st in eng.stars:
                twinkle = 0.45 + 0.55 * math.sin(eng.elapsed * st["speed"] + st["phase"])
                star_x = (st["x"] + parallax * st["depth"]) % 1.0
                px = self.x + star_x * w
                py = self.y + st["y"] * h
                sz = dp(st["size"])
                Color(0.75, 0.88, 1.0, 0.22 + 0.50 * twinkle)
                Rectangle(pos=(px, py), size=(sz, sz))

            # Ground phosphor defense line
            ground_y = sy(0.032)
            Color(0.15, 0.92, 0.45, 0.65)
            Line(points=[self.x + dp(10), ground_y, self.x + w - dp(10), ground_y], width=1.4)

            # Destructible pixel bunkers
            for cell in eng.bunkers:
                if cell["hp"] >= 2:
                    Color(0.14, 0.88, 0.44, 0.95)
                else:
                    Color(0.86, 0.74, 0.16, 0.88)
                Rectangle(
                    pos=(sx(cell["x"]), sy(cell["y"])),
                    size=(cell["w"] * w - 0.8, cell["h"] * h - 0.8),
                )

            # Mystery UFO Saucer
            if eng.ufo is not None:
                u = eng.ufo
                glow = 0.75 + 0.25 * math.sin(eng.elapsed * 18.0)
                self._draw_pixel_sprite(
                    SPRITE_UFO,
                    sx(u["x"]),
                    sy(u["y"]),
                    u["w"] * w,
                    u["h"] * h,
                    (1.0, 0.22, 0.44, glow),
                )

            # Alien Formation
            frame = eng.alien_anim_frame
            for a in eng.aliens:
                if not a["alive"]:
                    continue
                if a["kind"] == "squid":
                    sprite = SPRITE_SQUID[frame]
                    col = (0.98, 0.34, 0.78, 1.0)
                elif a["kind"] == "crab":
                    sprite = SPRITE_CRAB[frame]
                    col = (0.14, 0.86, 0.98, 1.0)
                else:
                    sprite = SPRITE_OCTOPUS[frame]
                    col = (0.34, 0.98, 0.44, 1.0)
                self._draw_pixel_sprite(
                    sprite,
                    sx(a["x"]),
                    sy(a["y"]),
                    a["w"] * w,
                    a["h"] * h,
                    col,
                )

            # Player Laser Cannon (blinks while invulnerable)
            show_player = True
            if eng.player_invuln > 0.0 and int(eng.elapsed * 16.0) % 2 == 0:
                show_player = False
            if show_player and eng.lives > 0:
                # Subtle thruster glow under ship when tilting fast
                if abs(eng.steer_norm) > 0.15:
                    Color(0.18, 0.82, 1.0, 0.55)
                    thr_x = sx(eng.player_x) - math.copysign(eng.player_w * w * 0.48, eng.steer_norm)
                    thr_y = sy(eng.player_y - eng.player_h * 0.35)
                    Ellipse(pos=(thr_x - dp(3), thr_y - dp(3)), size=(dp(6), dp(6)))

                self._draw_pixel_sprite(
                    SPRITE_PLAYER,
                    sx(eng.player_x),
                    sy(eng.player_y),
                    eng.player_w * w,
                    eng.player_h * h,
                    (0.24, 0.98, 0.56, 1.0),
                )

            # Player Laser Bolts
            for b in eng.player_bullets:
                bw = max(dp(3), b["w"] * w)
                bh = max(dp(10), b["h"] * h)
                Color(0.55, 1.0, 0.72, 0.35)
                Rectangle(pos=(sx(b["x"]) - bw, sy(b["y"]) - bh * 0.5), size=(bw * 2.0, bh))
                Color(0.95, 1.0, 0.85, 1.0)
                Rectangle(pos=(sx(b["x"]) - bw * 0.5, sy(b["y"]) - bh * 0.5), size=(bw, bh))

            # Enemy Plasma Bolts
            for eb in eng.enemy_bullets:
                bw = max(dp(3.5), eb["w"] * w)
                bh = max(dp(9), eb["h"] * h)
                ex = sx(eb["x"])
                ey = sy(eb["y"])
                if eb.get("zigzag"):
                    zig = dp(3.5) * math.sin(eng.elapsed * 28.0 + ey * 0.15)
                    Color(1.0, 0.48, 0.20, 1.0)
                    Line(
                        points=[
                            ex - zig, ey + bh * 0.5,
                            ex + zig, ey,
                            ex - zig, ey - bh * 0.5,
                        ],
                        width=dp(2.0),
                    )
                else:
                    Color(1.0, 0.32, 0.38, 1.0)
                    Rectangle(pos=(ex - bw * 0.5, ey - bh * 0.5), size=(bw, bh))

            # Explosion Particles
            for p in eng.particles:
                alpha = max(0.0, min(1.0, p["life"] / max(0.01, p["max_life"])))
                r, g, b_c, _ = p["color"]
                Color(r, g, b_c, alpha)
                psz = max(dp(2.5), p["size"] * min(w, h))
                Rectangle(pos=(sx(p["x"]) - psz * 0.5, sy(p["y"]) - psz * 0.5), size=(psz, psz))

            # Damage red vignette flash
            if eng.damage_flash > 0.0:
                Color(0.98, 0.18, 0.22, min(0.35, eng.damage_flash * 0.75))
                RoundedRectangle(pos=(self.x, self.y), size=(w, h), radius=[dp(10)])


class OpenHubModule(BoxLayout):
    """Main OpenHub module for Space Invaders Tilt."""

    def __init__(self, **kwargs):
        super().__init__(orientation="vertical", padding=dp(10), spacing=dp(6), **kwargs)
        self.host = None
        self.engine = SpaceInvadersEngine()
        self._android_tilt = _AndroidTiltReader()
        self._tick_event = None
        self._sensor_retry_event = None
        self._keys_down = set()
        self._keyboard_bound = False
        self._last_saved_high = 0

        # 1. Top Arcade HUD Row
        hud = BoxLayout(size_hint_y=None, height=dp(38), spacing=dp(6))
        self.lbl_score = Label(
            text="SCORE 00000",
            font_size=sp(14),
            bold=True,
            color=(0.24, 0.98, 0.56, 1.0),
            halign="left",
            valign="middle",
            size_hint_x=0.36,
        )
        self.lbl_score.bind(size=self.lbl_score.setter("text_size"))

        self.lbl_wave = Label(
            text="W1 | HI 00000",
            font_size=sp(13),
            bold=True,
            color=(0.98, 0.76, 0.18, 1.0),
            halign="center",
            valign="middle",
            size_hint_x=0.36,
        )
        self.lbl_wave.bind(size=self.lbl_wave.setter("text_size"))

        self.lbl_lives = Label(
            text="♥♥♥",
            font_size=sp(15),
            bold=True,
            color=(1.0, 0.34, 0.46, 1.0),
            halign="right",
            valign="middle",
            size_hint_x=0.28,
        )
        self.lbl_lives.bind(size=self.lbl_lives.setter("text_size"))

        hud.add_widget(self.lbl_score)
        hud.add_widget(self.lbl_wave)
        hud.add_widget(self.lbl_lives)
        self.add_widget(hud)

        # 2. Arena Container (Canvas + Center Overlay Banner)
        arena_wrap = FloatLayout(size_hint_y=1.0)
        self.game_canvas = SpaceInvadersCanvas(
            self.engine,
            on_tap_restart=self.restart_game,
            size_hint=(1.0, 1.0),
            pos_hint={"x": 0.0, "y": 0.0},
        )
        arena_wrap.add_widget(self.game_canvas)

        self.overlay_lbl = Label(
            text="",
            font_size=sp(20),
            bold=True,
            color=(0.98, 0.98, 1.0, 1.0),
            halign="center",
            valign="middle",
            size_hint=(0.88, 0.30),
            pos_hint={"center_x": 0.5, "center_y": 0.54},
        )
        self.overlay_lbl.bind(size=self.overlay_lbl.setter("text_size"))
        arena_wrap.add_widget(self.overlay_lbl)
        self.add_widget(arena_wrap)

        # 3. Live IMU Tilt Gauge + Readout
        tilt_row = BoxLayout(size_hint_y=None, height=dp(24), spacing=dp(8))
        self.lbl_tilt = Label(
            text="TILT +0.0° (SIM)",
            font_size=sp(11),
            bold=True,
            color=(0.62, 0.80, 0.95, 1.0),
            halign="left",
            valign="middle",
            size_hint_x=0.38,
        )
        self.lbl_tilt.bind(size=self.lbl_tilt.setter("text_size"))
        self.tilt_bar = TiltBarWidget(self.engine, size_hint_x=0.62)
        tilt_row.add_widget(self.lbl_tilt)
        tilt_row.add_widget(self.tilt_bar)
        self.add_widget(tilt_row)

        # 4. Primary Action Bar (< | FIRE | >) for one-tap fire & desktop/fallback steering
        action_row = BoxLayout(size_hint_y=None, height=dp(54), spacing=dp(8))
        self.btn_left = Button(
            text="◀",
            size_hint_x=0.22,
            background_normal="",
            background_color=(0.12, 0.16, 0.24, 1.0),
            color=(0.82, 0.92, 1.0, 1.0),
            bold=True,
            font_size=sp(20),
        )
        self.btn_left.bind(
            on_press=lambda _i: self._set_manual_move(-1.0),
            on_release=lambda _i: self._clear_manual_move(-1.0),
        )

        self.btn_fire = Button(
            text="🔥 FIRE  (TAP ARENA)",
            size_hint_x=0.56,
            background_normal="",
            background_color=(0.14, 0.78, 0.42, 1.0),
            color=(0.03, 0.06, 0.04, 1.0),
            bold=True,
            font_size=sp(15),
        )
        self.btn_fire.bind(
            on_press=self._on_fire_press,
            on_release=self._on_fire_release,
        )

        self.btn_right = Button(
            text="▶",
            size_hint_x=0.22,
            background_normal="",
            background_color=(0.12, 0.16, 0.24, 1.0),
            color=(0.82, 0.92, 1.0, 1.0),
            bold=True,
            font_size=sp(20),
        )
        self.btn_right.bind(
            on_press=lambda _i: self._set_manual_move(1.0),
            on_release=lambda _i: self._clear_manual_move(1.0),
        )

        action_row.add_widget(self.btn_left)
        action_row.add_widget(self.btn_fire)
        action_row.add_widget(self.btn_right)
        self.add_widget(action_row)

        # 5. Utility Controls Row (ZERO | SENS | INV | AUTO | SFX | PAUSE | NEW)
        util_row = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(5))
        self.btn_zero = self._make_util_btn("ZERO", self.calibrate_tilt, (0.08, 0.52, 0.68, 1.0))
        self.btn_sens = self._make_util_btn("MED", self.toggle_sensitivity, (0.16, 0.20, 0.30, 1.0))
        self.btn_inv = self._make_util_btn("INV", self.toggle_invert, (0.16, 0.20, 0.30, 1.0))
        self.btn_auto = self._make_util_btn("AUTO", self.toggle_auto_fire, (0.16, 0.20, 0.30, 1.0))
        self.btn_sfx = self._make_util_btn("SFX", self.toggle_sfx, (0.18, 0.44, 0.30, 1.0))
        self.btn_pause = self._make_util_btn("PAUSE", self.toggle_pause, (0.24, 0.22, 0.34, 1.0))
        self.btn_new = self._make_util_btn("NEW", self.restart_game, (0.46, 0.18, 0.24, 1.0))

        for b in (
            self.btn_zero,
            self.btn_sens,
            self.btn_inv,
            self.btn_auto,
            self.btn_sfx,
            self.btn_pause,
            self.btn_new,
        ):
            util_row.add_widget(b)
        self.add_widget(util_row)

        self._refresh_button_styles()
        self._update_hud()

    def _make_util_btn(self, text, callback, color):
        btn = Button(
            text=text,
            background_normal="",
            background_color=color,
            color=(0.94, 0.96, 1.0, 1.0),
            bold=True,
            font_size=sp(10.5),
        )
        btn.bind(on_release=lambda _i: callback())
        return btn

    # --- Persistence ---
    def _prefs_path(self):
        if self.host and hasattr(self.host, "get_data_dir"):
            try:
                return os.path.join(self.host.get_data_dir(), "high_score.json")
            except Exception:
                pass
        return None

    def _load_prefs(self):
        path = self._prefs_path()
        if not path or not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.engine.high_score = max(0, int(data.get("high_score", 0)))
            self.engine.best_wave = max(1, int(data.get("best_wave", 1)))
            self.engine.invert_tilt = bool(data.get("invert_tilt", False))
            sens_idx = int(data.get("sensitivity_idx", 1))
            if 0 <= sens_idx < len(SENSITIVITY_LEVELS):
                self.engine.sensitivity_idx = sens_idx
            self.engine.auto_fire = bool(data.get("auto_fire", False))
            self.engine.sfx_enabled = bool(data.get("sfx_enabled", True))
            self._last_saved_high = self.engine.high_score
        except Exception:
            pass

    def _save_prefs(self):
        path = self._prefs_path()
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "high_score": self.engine.high_score,
                        "best_wave": self.engine.best_wave,
                        "invert_tilt": self.engine.invert_tilt,
                        "sensitivity_idx": self.engine.sensitivity_idx,
                        "auto_fire": self.engine.auto_fire,
                        "sfx_enabled": self.engine.sfx_enabled,
                    },
                    f,
                    indent=2,
                )
            self._last_saved_high = self.engine.high_score
        except Exception:
            pass

    # --- Controls ---
    def _set_manual_move(self, direction):
        self.engine.manual_move = float(direction)

    def _clear_manual_move(self, direction):
        if math.copysign(1.0, self.engine.manual_move) == math.copysign(1.0, direction):
            self.engine.manual_move = 0.0

    def _on_fire_press(self, *_args):
        if self.engine.state == "game_over":
            self.restart_game()
            return
        self.engine.fire_held = True
        self.engine.fire_player_shot()

    def _on_fire_release(self, *_args):
        self.engine.fire_held = False

    def _read_tilt_sensor(self):
        """
        Return (roll_deg, is_simulated, source_tag).
        Combines host.hardware (same plyer/HardwareBridge path as Solar Energy Studio)
        with _AndroidTiltReader (pure-Java org.renpy.android.Hardware 50Hz -> SDL2 fallback):
        - If host.hardware is already using a fast native backend ('hardware'/'sdl'), use it.
        - Otherwise prefer pure-Java 'hw' (50Hz) when live, else host.hardware 'imu' (plyer),
          else fresh 'sdl', else desktop simulated fallback.
        """
        host_roll = 0.0
        host_sim = True
        host_src = "sim"

        if self.host and getattr(self.host, "hardware", None):
            _, host_roll, host_sim = self.host.hardware.get_orientation_angles()
            if not host_sim:
                raw_src = (
                    self.host.hardware.get_accel_source()
                    if hasattr(self.host.hardware, "get_accel_source")
                    else "imu"
                )
                host_src = "hw" if raw_src == "hardware" else (raw_src or "imu")
                if host_src in ("hw", "sdl"):
                    return host_roll, False, host_src

        if self._android_tilt is not None:
            fb = self._android_tilt.read_roll_deg()
            if fb is not None:
                fb_roll, fb_src = fb
                # Prefer 50Hz pure-Java Hardware over 5Hz plyer; if host plyer is live, prefer it over SDL
                if fb_src == "hw" or host_sim:
                    return fb_roll, False, fb_src

        return host_roll, bool(host_sim), host_src

    def _ensure_sensors_active(self, *_args):
        """Post-resume health check: re-kick host sensors if still simulated on Android."""
        self._sensor_retry_event = None
        if not self.engine.sensor_simulated:
            return
        if not (self._android_tilt and self._android_tilt.is_android()):
            return
        hw = getattr(self.host, "hardware", None) if self.host else None
        if hw is not None:
            plyer_acc = getattr(hw, "plyer_accel", None)
            if plyer_acc is not None:
                try:
                    plyer_acc.disable()
                except Exception:
                    pass
            try:
                hw.start_sensors()
            except Exception:
                pass
        if self._android_tilt is not None:
            self._android_tilt.start()

    def calibrate_tilt(self):
        if self.engine.sensor_simulated:
            self._ensure_sensors_active()
        roll, sim, src = self._read_tilt_sensor()
        self.engine.sensor_simulated = sim
        self.engine.sensor_source = src
        self.engine.calibrate_neutral(roll)
        self._vibrate(35)
        self.btn_zero.text = "ZERO✓"
        Clock.schedule_once(lambda _dt: setattr(self.btn_zero, "text", "ZERO"), 0.8)

    def toggle_sensitivity(self):
        self.engine.cycle_sensitivity()
        self._vibrate(20)
        self._refresh_button_styles()
        self._save_prefs()

    def toggle_invert(self):
        self.engine.invert_tilt = not self.engine.invert_tilt
        self._vibrate(20)
        self._refresh_button_styles()
        self._save_prefs()

    def toggle_auto_fire(self):
        self.engine.auto_fire = not self.engine.auto_fire
        self._vibrate(20)
        self._refresh_button_styles()
        self._save_prefs()

    def toggle_sfx(self):
        self.engine.sfx_enabled = not self.engine.sfx_enabled
        self._refresh_button_styles()
        self._save_prefs()

    def toggle_pause(self):
        if self.engine.state == "playing":
            self.engine.state = "paused"
        elif self.engine.state == "paused":
            self.engine.state = "playing"
        self._refresh_button_styles()
        self._update_hud()

    def restart_game(self):
        self._vibrate(40)
        self.engine.reset_game()
        self._refresh_button_styles()
        self._update_hud()
        self.game_canvas.redraw()

    def _refresh_button_styles(self):
        self.btn_sens.text = self.engine.sensitivity_label
        self.btn_inv.background_color = (
            (0.92, 0.56, 0.12, 1.0) if self.engine.invert_tilt else (0.16, 0.20, 0.30, 1.0)
        )
        self.btn_auto.background_color = (
            (0.14, 0.72, 0.42, 1.0) if self.engine.auto_fire else (0.16, 0.20, 0.30, 1.0)
        )
        self.btn_sfx.background_color = (
            (0.18, 0.44, 0.30, 1.0) if self.engine.sfx_enabled else (0.24, 0.16, 0.18, 1.0)
        )
        self.btn_sfx.text = "SFX" if self.engine.sfx_enabled else "MUTE"
        self.btn_pause.text = "PLAY" if self.engine.state == "paused" else "PAUSE"

    # --- Desktop Keyboard Support (safe Window binding) ---
    def _on_key_down(self, _window, key, _scancode, codepoint, _modifiers):
        self._keys_down.add(key)
        # Left arrow (276) / 'a' (97), Right arrow (275) / 'd' (100), Space (32), 'p' (112), 'r' (114)
        if key in (276, 97):
            self.engine.manual_move = -1.0
        elif key in (275, 100):
            self.engine.manual_move = 1.0
        elif key == 32:
            if self.engine.state == "game_over":
                self.restart_game()
            else:
                self.engine.fire_held = True
                self.engine.fire_player_shot()
        elif key == 112:
            self.toggle_pause()
        elif key == 114:
            self.restart_game()
        return False

    def _on_key_up(self, _window, key, _scancode):
        self._keys_down.discard(key)
        if key in (276, 97, 275, 100):
            left_held = (276 in self._keys_down) or (97 in self._keys_down)
            right_held = (275 in self._keys_down) or (100 in self._keys_down)
            if left_held and not right_held:
                self.engine.manual_move = -1.0
            elif right_held and not left_held:
                self.engine.manual_move = 1.0
            else:
                self.engine.manual_move = 0.0
        elif key == 32:
            self.engine.fire_held = False
        return False

    # --- Hardware Audio & Haptics ---
    def _vibrate(self, ms=25):
        if self.host and getattr(self.host, "hardware", None):
            try:
                self.host.hardware.vibrate(ms)
            except Exception:
                pass

    def _play_tone(self, freq_hz, duration_ms=70, volume=0.32):
        if not self.engine.sfx_enabled:
            return
        if self.host and getattr(self.host, "hardware", None):
            try:
                self.host.hardware.play_tone(freq_hz=freq_hz, duration_ms=duration_ms, volume=volume)
            except Exception:
                pass

    def _dispatch_events(self, events):
        for ev, val in events:
            if ev == "laser":
                self._play_tone(880.0, 45, 0.22)
            elif ev == "alien_hit":
                pitch = 520.0 if val >= 30 else (410.0 if val >= 20 else 320.0)
                self._play_tone(pitch, 55, 0.28)
                self._vibrate(14)
            elif ev == "ufo_spawn":
                self._play_tone(640.0, 90, 0.24)
            elif ev == "ufo_hit":
                self._play_tone(1180.0, 140, 0.38)
                self._vibrate(55)
            elif ev == "player_hit":
                self._play_tone(150.0, 220, 0.45)
                self._vibrate(85)
            elif ev == "wave_clear":
                self._play_tone(784.0, 150, 0.35)
                self._vibrate(45)
            elif ev == "extra_life":
                self._play_tone(1046.0, 160, 0.35)
                self._vibrate(40)
            elif ev == "game_over":
                self._play_tone(110.0, 320, 0.45)
                self._vibrate(120)
                self._save_prefs()

    # --- Main Loop ---
    def _tick(self, dt):
        roll, sim, src = self._read_tilt_sensor()
        self.engine.sensor_simulated = sim
        self.engine.sensor_source = src

        events = self.engine.step(dt, raw_roll_deg=roll)
        if events:
            self._dispatch_events(events)

        if self.engine.high_score > self._last_saved_high:
            self._save_prefs()

        self._update_hud()
        self.game_canvas.redraw()
        self.tilt_bar.redraw()

    def _update_hud(self):
        eng = self.engine
        self.lbl_score.text = f"SCORE {eng.score:05d}"
        self.lbl_wave.text = f"W{eng.wave} | HI {eng.high_score:05d}"
        self.lbl_lives.text = "♥" * eng.lives if eng.lives > 0 else "DEAD"

        rel_tilt = eng.filtered_roll
        if eng.sensor_simulated:
            src_tag = " SIM"
        else:
            src_tag = f" {str(eng.sensor_source or 'imu').upper()}"
        self.lbl_tilt.text = f"TILT {rel_tilt:+.1f}°{src_tag}"

        if eng.state == "paused":
            self.overlay_lbl.text = "PAUSED\nTap PLAY to resume"
            self.overlay_lbl.color = (0.85, 0.92, 1.0, 1.0)
        elif eng.state == "wave_clear":
            self.overlay_lbl.text = f"WAVE {eng.wave} CLEARED!\nPreparing Wave {eng.wave + 1}..."
            self.overlay_lbl.color = (0.24, 0.98, 0.56, 1.0)
        elif eng.state == "game_over":
            self.overlay_lbl.text = (
                f"GAME OVER\nSCORE {eng.score:05d}  |  BEST {eng.high_score:05d}\n"
                f"Tap screen or FIRE to play again"
            )
            self.overlay_lbl.color = (1.0, 0.36, 0.42, 1.0)
        else:
            self.overlay_lbl.text = ""

    # --- World Observation & Action Bus ---
    def get_world_state(self):
        return self.engine.get_snapshot()

    def handle_world_action(self, action):
        if not isinstance(action, dict):
            return {"ok": False, "error": "Action must be a dict"}
        cmd = str(action.get("type", "")).strip().lower()
        if cmd == "fire":
            fired = self.engine.fire_player_shot()
            return {"ok": True, "fired": fired, "state": self.get_world_state()}
        if cmd == "tilt":
            roll = float(action.get("roll_deg", 0.0))
            dt = float(action.get("dt", 0.05))
            self.engine.step(dt, raw_roll_deg=roll)
            self._update_hud()
            return {"ok": True, "state": self.get_world_state()}
        if cmd == "calibrate":
            self.calibrate_tilt()
            return {"ok": True, "state": self.get_world_state()}
        if cmd == "toggle_invert":
            self.toggle_invert()
            return {"ok": True, "state": self.get_world_state()}
        if cmd == "toggle_auto_fire":
            self.toggle_auto_fire()
            return {"ok": True, "state": self.get_world_state()}
        if cmd == "toggle_pause":
            self.toggle_pause()
            return {"ok": True, "state": self.get_world_state()}
        if cmd == "restart":
            self.restart_game()
            return {"ok": True, "state": self.get_world_state()}
        return {"ok": False, "error": f"Unknown action type '{cmd}'"}

    # --- OpenHub Lifecycle Hooks ---
    def on_load(self, host_api):
        self.host = host_api
        self._load_prefs()
        self._refresh_button_styles()
        self._update_hud()
        if host_api and hasattr(host_api, "register_world_bridge"):
            host_api.register_world_bridge(self.get_world_state, self.handle_world_action)

    def on_resume(self):
        if self.host and getattr(self.host, "hardware", None):
            self.host.hardware.start_sensors()
        if self._android_tilt is not None:
            self._android_tilt.start()
        if not self._keyboard_bound:
            try:
                Window.bind(on_key_down=self._on_key_down, on_key_up=self._on_key_up)
                self._keyboard_bound = True
            except Exception:
                pass
        if self._tick_event is None:
            self._tick_event = Clock.schedule_interval(self._tick, 1.0 / 60.0)
        if self._sensor_retry_event is None:
            self._sensor_retry_event = Clock.schedule_once(self._ensure_sensors_active, 0.6)

    def on_pause(self):
        if self._sensor_retry_event is not None:
            self._sensor_retry_event.cancel()
            self._sensor_retry_event = None
        if self._tick_event is not None:
            self._tick_event.cancel()
            self._tick_event = None
        if self._keyboard_bound:
            try:
                Window.unbind(on_key_down=self._on_key_down, on_key_up=self._on_key_up)
            except Exception:
                pass
            self._keyboard_bound = False
        self._keys_down.clear()
        self.engine.fire_held = False
        self.engine.manual_move = 0.0
        self._save_prefs()
        if self._android_tilt is not None:
            self._android_tilt.stop()
        if self.host and getattr(self.host, "hardware", None):
            self.host.hardware.stop_sensors()
        if self.host and hasattr(self.host, "unregister_world_bridge"):
            self.host.unregister_world_bridge()
