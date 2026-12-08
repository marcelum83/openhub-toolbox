"""
OpenHub Hardware Abstraction Layer
Integrates plyer and Android native services (Camera2 Torch, Sensors, Vibrator, Audio) for Pixel 7a with desktop simulation fallbacks.
"""
import ctypes
import math
import os
import struct
import sys
import tempfile
import threading
import time
import wave

GRAVITY_EARTH = 9.80665


class AndroidNativeAccelerometer:
    """
    Reliable Android accelerometer reader for Pixel 7a / Android 12-15.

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
        self._last_accel = None  # (x, y, z) in Android m/s^2
        self._source = None  # "ndk" | "hardware" | "sdl" | None
        self._start_time = 0.0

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
        """
        Tier 1: Open Android's native 60Hz NDK ASensorManager accelerometer directly
        through libSDL2.so's SDL_Sensor* C API (zero PyJNIus, zero SDL_sysjoystick race).
        """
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

            count = int(num_fn())
            accel_idx = None
            for idx in range(count):
                if int(type_fn(idx)) == self.SDL_SENSOR_ACCEL:
                    accel_idx = idx
                    break
            if accel_idx is None:
                return False

            sensor_ptr = open_fn(accel_idx)
            if not sensor_ptr:
                return False

            self._ndk_sensor = sensor_ptr
            self._ndk_close_fn = close_fn

            def _read_ndk(_upd=upd_fn, _get=data_fn, _ptr=sensor_ptr):
                _upd()
                buf = (ctypes.c_float * 3)()
                if _get(_ptr, buf, 3) == 0:
                    return (float(buf[0]), float(buf[1]), float(buf[2]))
                return None

            self._ndk_getter = _read_ndk
            return True
        except Exception as exc:
            print(f"[AndroidNativeAccelerometer] NDK SDL_Sensor probe failed: {exc}")
            return False

    def _probe_sdl(self):
        if self._sdl_probed:
            return self._sdl_getter is not None
        self._sdl_probed = True
        if not self.is_android():
            return False

        lib = self._find_sdl2_lib()
        if lib is None:
            return False
        try:
            fn = getattr(lib, "Android_JNI_GetAccelerometerValues", None)
            if fn is None:
                return False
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
            return False

    def _nudge_sdl_surface_sensor(self):
        if self._sdl_nudge_done or not self.is_android():
            return
        self._sdl_nudge_done = True
        try:
            from jnius import autoclass
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            surface = PythonActivity.getSurface()
            if surface is not None:
                surface.enableSensor(1, True)  # Sensor.TYPE_ACCELEROMETER == 1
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
                surface.enableSensor(1, True)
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
            Hardware = autoclass("org.renpy.android.Hardware")
            self._hw_backend = Hardware
            return True
        except Exception as exc:
            print(f"[AndroidNativeAccelerometer] Hardware probe failed: {exc}")
            return False

    def _upgrade_hw_rate(self):
        """Upgrade org.renpy.android.Hardware accelerometer listener to SENSOR_DELAY_GAME (~50Hz)."""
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
        except Exception as exc:
            print(f"[AndroidNativeAccelerometer] Hardware enable failed: {exc}")
            return False

    def enable(self):
        self._start_time = time.monotonic()
        self._sdl_stale_polls = 0
        self._hw_fast_attempted = False
        self._probe_ndk_sensor()
        self._ensure_hw_enabled()
        self._probe_sdl()

    def disable(self):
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

    def read(self):
        """Return (ax, ay, az, source) in Android m/s^2, or None if unavailable."""
        # 0. Direct Android NDK ASensorManager via libSDL2.so SDL_Sensor* (60Hz, zero Java)
        if self._probe_ndk_sensor():
            try:
                sample = self._ndk_getter()
                if sample is not None:
                    ax, ay, az = sample
                    if (ax * ax + ay * ay + az * az) > 0.04:
                        self._last_accel = (ax, ay, az)
                        self._source = "ndk"
                        return ax, ay, az, "ndk"
            except Exception:
                pass

        # 1. Pure-Java org.renpy.android.Hardware (non-destructive read, zero SDL race)
        if self._ensure_hw_enabled():
            try:
                vals = self._hw_backend.accelerometerReading()
                if vals is not None and len(vals) >= 3:
                    ax, ay, az = float(vals[0]), float(vals[1]), float(vals[2])
                    if (ax * ax + ay * ay + az * az) > 0.04:
                        self._last_accel = (ax, ay, az)
                        self._source = "hardware"
                        return ax, ay, az, "hardware"
            except Exception:
                pass

        # 2. Fallback to libSDL2.so Android_JNI_GetAccelerometerValues with stale expiry
        if self._probe_sdl():
            try:
                sample = self._sdl_getter()
                if sample is not None:
                    ax, ay, az = sample
                    if (ax * ax + ay * ay + az * az) > 0.04:
                        self._last_sdl_accel = (ax, ay, az)
                        self._last_accel = (ax, ay, az)
                        self._source = "sdl"
                        self._sdl_stale_polls = 0
                        return ax, ay, az, "sdl"
            except Exception:
                pass

            self._sdl_stale_polls += 1
            if self._sdl_stale_polls == 6:
                self._nudge_sdl_surface_sensor()
            if self._last_sdl_accel is not None and self._sdl_stale_polls <= self.MAX_SDL_STALE_POLLS:
                return (*self._last_sdl_accel, "sdl")
            # Expired: SDL stopped delivering fresh frames (e.g. drained by SDL_sysjoystick)
            self._last_sdl_accel = None
            if self._source == "sdl":
                self._source = None

        return None

    @property
    def source(self):
        return self._source


class HardwareBridge:
    def __init__(self):
        self._plyer_available = False
        self._simulated_accel = [0.0, 0.0, 9.81] # [x, y, z] in m/s^2
        self._simulated_heading = 0.0 # Degrees [0 - 360]
        self._simulated_mic_level = 35.0 # dB
        self._simulated_lux = 350.0 # Lux (normal indoor room)
        self._simulated_pitch_hz = 440.0 # Hz (Concert A)
        self._torch_active = False
        self._is_polling = False
        self._tone_cache = {}
        self._tone_dir = os.path.join(tempfile.gettempdir(), "openhub_tones")
        self._last_tone_hz = 0.0
        self._tone_count = 0
        self._accel_source = "sim"
        self.android_accel = AndroidNativeAccelerometer()
        
        self.plyer_accel = None
        self.plyer_compass = None
        self.plyer_vibrator = None
        self.plyer_audio = None
        self.plyer_light = None
        
        self._camera_manager = None
        self._camera_id = None
        
        # Initialize Android native CameraManager for fast, direct LED torch control
        try:
            from jnius import autoclass
            PythonActivity = autoclass('org.kivy.android.PythonActivity')
            Context = autoclass('android.content.Context')
            activity = PythonActivity.mActivity
            if activity:
                self._camera_manager = activity.getSystemService(Context.CAMERA_SERVICE)
                if self._camera_manager:
                    ids = self._camera_manager.getCameraIdList()
                    if ids and len(ids) > 0:
                        self._camera_id = ids[0]
        except Exception:
            pass

        try:
            from plyer import accelerometer
            self.plyer_accel = accelerometer
        except Exception as e:
            print(f"[HardwareBridge] Accelerometer not available: {e}")

        try:
            from plyer import compass
            self.plyer_compass = compass
        except Exception as e:
            print(f"[HardwareBridge] Compass not available: {e}")

        try:
            from plyer import vibrator
            self.plyer_vibrator = vibrator
        except Exception as e:
            print(f"[HardwareBridge] Vibrator not available: {e}")

        try:
            from plyer import audio
            self.plyer_audio = audio
        except Exception as e:
            print(f"[HardwareBridge] Audio not available: {e}")

        try:
            from plyer import light
            self.plyer_light = light
        except Exception:
            pass

    def start_sensors(self):
        """Enable sensor polling."""
        self._is_polling = True
        if self.android_accel:
            try:
                self.android_accel.enable()
            except Exception as exc:
                print(f"[HardwareBridge] Native accelerometer enable error: {exc}")
        if self.plyer_accel:
            try:
                self.plyer_accel.enable()
            except Exception as exc:
                print(f"[HardwareBridge] Plyer accelerometer enable error: {exc}")
        if self.plyer_compass:
            try:
                self.plyer_compass.enable()
            except Exception:
                pass
        if self.plyer_light:
            try:
                self.plyer_light.enable()
            except Exception:
                pass

    def stop_sensors(self):
        """Disable sensor polling to preserve battery."""
        self._is_polling = False
        if self.android_accel:
            try:
                self.android_accel.disable()
            except Exception:
                pass
        if self.plyer_accel:
            try:
                self.plyer_accel.disable()
            except Exception:
                pass
        if self.plyer_compass:
            try:
                self.plyer_compass.disable()
            except Exception:
                pass
        if self.plyer_light:
            try:
                self.plyer_light.disable()
            except Exception:
                pass
        if self._torch_active:
            self.set_torch(False)

    def set_torch(self, state: bool):
        """Turns the physical LED camera flashlight on or off."""
        self._torch_active = bool(state)
        if self._camera_manager and self._camera_id:
            try:
                self._camera_manager.setTorchMode(self._camera_id, bool(state))
                return True
            except Exception as e:
                print(f"[HardwareBridge] Native Torch error: {e}")
        try:
            from plyer import flash
            if state:
                flash.on()
            else:
                flash.off()
            return True
        except Exception:
            pass
        return False

    def toggle_torch(self):
        """Toggles current torch state."""
        return self.set_torch(not self._torch_active)

    def is_torch_active(self):
        """Returns whether physical torch is currently illuminated."""
        return self._torch_active

    def get_accel_source(self):
        """Return active accelerometer backend: 'sdl', 'hardware', 'plyer', or 'sim'."""
        return self._accel_source

    def get_orientation_angles(self):
        """
        Returns (pitch_deg, roll_deg, is_simulated).
        Pitch: Tilt forward/backward (-90 to +90)
        Roll: Tilt left/right (-90 to +90)
        """
        x, y, z = 0.0, 0.0, 9.81
        simulated = True
        source = "sim"

        # 1. Native Android accelerometer (libSDL2.so 50Hz / org.renpy.android.Hardware)
        if self.android_accel:
            try:
                native = self.android_accel.read()
                if native is not None:
                    x, y, z, source = native
                    simulated = False
            except Exception:
                pass

        # 2. Fallback to plyer accelerometer
        if simulated and self.plyer_accel:
            try:
                reading = self.plyer_accel.acceleration
                if reading and reading[0] is not None:
                    x, y, z = float(reading[0]), float(reading[1]), float(reading[2])
                    simulated = False
                    source = "plyer"
            except Exception:
                pass

        if simulated:
            x, y, z = self._simulated_accel

        self._accel_source = source
        denom = math.sqrt(x * x + y * y + z * z)
        if denom == 0:
            return 0.0, 0.0, simulated

        roll = math.atan2(x, math.sqrt(y * y + z * z)) * (180.0 / math.pi)
        pitch = math.atan2(-y, z) * (180.0 / math.pi)

        return pitch, roll, simulated

    def set_simulated_accel(self, x, y, z):
        """Used for mouse/interactive testing on desktop."""
        self._simulated_accel = [x, y, z]

    def get_compass_heading(self):
        """Returns heading in degrees (0 = North, 90 = East, 180 = South, 270 = West)."""
        if self.plyer_compass:
            try:
                h = self.plyer_compass.heading
                if h is not None:
                    return float(h), False
            except Exception:
                pass
        return float(self._simulated_heading), True

    def set_simulated_heading(self, deg):
        self._simulated_heading = deg % 360.0

    def vibrate(self, duration_ms=50):
        """Trigger haptic feedback on Pixel 7a or log on desktop."""
        if self.plyer_vibrator:
            try:
                self.plyer_vibrator.vibrate(duration_ms / 1000.0)
                return
            except Exception:
                pass

    def get_audio_level_db(self):
        """Simulated or native microphone ambient decibel reading."""
        return self._simulated_mic_level

    def set_simulated_mic_level(self, db):
        """Sets simulated microphone decibel level in [0.0, 120.0] for desktop/headless use."""
        self._simulated_mic_level = max(0.0, min(120.0, float(db)))

    @staticmethod
    def _prepare_desktop_audio_env(modules=None, env=None, plat=None):
        """Guard against Kivy 2.3.1 SDL2 PulseAudio deadlock when audio initializes after Window on Linux."""
        mods = sys.modules if modules is None else modules
        environ = os.environ if env is None else env
        cur_plat = sys.platform if plat is None else plat
        if (
            str(cur_plat).startswith("linux")
            and "ANDROID_ARGUMENT" not in environ
            and "kivy.core.window" in mods
            and "kivy.core.audio" not in mods
        ):
            environ.setdefault("SDL_AUDIODRIVER", "alsa")
            return environ.get("SDL_AUDIODRIVER")
        return environ.get("SDL_AUDIODRIVER")

    def _ensure_tone_wav(self, freq_hz, duration_ms):
        """Generate or retrieve a cached mono 16-bit 22050Hz PCM WAV file via stdlib wave/struct."""
        freq_i = max(80, min(4000, int(round(float(freq_hz)))))
        dur_i = max(25, min(600, int(round(float(duration_ms)))))
        key = (freq_i, dur_i)
        cached = self._tone_cache.get(key)
        if cached and os.path.exists(cached[0]):
            return cached

        os.makedirs(self._tone_dir, exist_ok=True)
        wav_path = os.path.join(self._tone_dir, f"tone_{freq_i}hz_{dur_i}ms.wav")
        sample_rate = 22050
        n_samples = max(1, int(sample_rate * (dur_i / 1000.0)))
        fade = max(1, min(int(sample_rate * 0.008), n_samples // 4))

        if not os.path.exists(wav_path):
            frames = bytearray()
            two_pi_f_sr = 2.0 * math.pi * freq_i / float(sample_rate)
            for i in range(n_samples):
                if i < fade:
                    env = i / float(fade)
                elif i >= n_samples - fade:
                    env = (n_samples - 1 - i) / float(fade)
                else:
                    env = 1.0
                phase = two_pi_f_sr * i
                sample_val = (0.82 * math.sin(phase) + 0.18 * math.sin(2.0 * phase)) * (24000.0 * env)
                pcm = max(-32767, min(32767, int(round(sample_val))))
                frames.extend(struct.pack("<h", pcm))
            with wave.open(wav_path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                wf.writeframes(bytes(frames))

        sound = None
        try:
            self._prepare_desktop_audio_env()
            from kivy.core.audio import SoundLoader
            sound = SoundLoader.load(wav_path)
        except Exception:
            sound = None

        if len(self._tone_cache) >= 48:
            oldest_key = next(iter(self._tone_cache))
            self._tone_cache.pop(oldest_key, None)
        self._tone_cache[key] = (wav_path, sound)
        return wav_path, sound

    def play_tone(self, freq_hz=440.0, duration_ms=110, volume=0.45):
        """Synthesize and play a pure-Python PCM tone via Kivy SoundLoader (Android & desktop safe)."""
        self._last_tone_hz = float(freq_hz)
        self._tone_count += 1
        try:
            wav_path, sound = self._ensure_tone_wav(freq_hz, duration_ms)
        except Exception as exc:
            print(f"[HardwareBridge] Tone synth error: {exc}")
            return False
        if sound is not None:
            try:
                sound.volume = max(0.0, min(1.0, float(volume)))
                if getattr(sound, "state", "stop") == "play":
                    sound.stop()
                sound.play()
                return True
            except Exception:
                pass
        return bool(wav_path and os.path.exists(wav_path))

    def get_lux(self):
        """Returns ambient light illuminance in Lux and is_simulated boolean."""
        if self.plyer_light:
            try:
                lux = self.plyer_light.illumination
                if lux is not None:
                    return float(lux), False
            except Exception:
                pass
        return float(self._simulated_lux), True

    def set_simulated_lux(self, lux):
        self._simulated_lux = max(0.0, float(lux))

    def speak(self, text: str):
        """
        Speaks text on Google Pixel 7a using native Android Google Text-to-Speech
        or desktop simulation speech.
        """
        if not text:
            return
        import re
        cleaned = re.sub(r'```[\s\S]*?```', '', text)
        cleaned = re.sub(r'`[^`]*`', '', cleaned)
        cleaned = re.sub(r'https?://\S+', '', cleaned)
        cleaned = re.sub(r'\[.*?\]', '', cleaned)
        cleaned = re.sub(r'[\*\#\_]', '', cleaned).strip()
        if not cleaned:
            return

        # 1. Android Native TTS via Plyer
        try:
            from plyer import tts
            tts.speak(message=cleaned[:3000])
            return
        except Exception as pe:
            pass

        # 2. Android Native TextToSpeech via pyjnius
        try:
            from jnius import autoclass
            PythonActivity = autoclass('org.kivy.android.PythonActivity')
            TextToSpeech = autoclass('android.speech.tts.TextToSpeech')
            Locale = autoclass('java.util.Locale')
            activity = PythonActivity.mActivity
            if activity:
                if not hasattr(self, '_android_tts') or not self._android_tts:
                    self._android_tts = TextToSpeech(activity, None)
                    self._android_tts.setLanguage(Locale.US)
                self._android_tts.speak(cleaned[:3000], TextToSpeech.QUEUE_FLUSH, None, "openhub_tts")
                return
        except Exception:
            pass

        # 3. Desktop Linux Simulation fallback (spd-say or espeak)
        try:
            import subprocess
            if subprocess.run(["which", "spd-say"], capture_output=True).returncode == 0:
                subprocess.Popen(["spd-say", "-t", "female2", cleaned[:300]])
            elif subprocess.run(["which", "espeak"], capture_output=True).returncode == 0:
                subprocess.Popen(["espeak", cleaned[:300]])
        except Exception:
            pass

