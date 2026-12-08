"""
OpenHub Hardware Abstraction Layer
Integrates plyer and Android native services (Camera2 Torch, Sensors, Vibrator, Audio) for Pixel 7a with desktop simulation fallbacks.
"""
import math
import os
import struct
import sys
import tempfile
import threading
import time
import wave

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
        if self.plyer_accel:
            try:
                self.plyer_accel.enable()
            except Exception:
                pass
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

    def get_orientation_angles(self):
        """
        Returns (pitch_deg, roll_deg, is_simulated).
        Pitch: Tilt forward/backward (-90 to +90)
        Roll: Tilt left/right (-90 to +90)
        """
        x, y, z = 0.0, 0.0, 9.81
        simulated = True

        if self.plyer_accel:
            try:
                reading = self.plyer_accel.acceleration
                if reading and reading[0] is not None:
                    x, y, z = reading[0], reading[1], reading[2]
                    simulated = False
            except Exception:
                pass

        if simulated:
            x, y, z = self._simulated_accel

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

