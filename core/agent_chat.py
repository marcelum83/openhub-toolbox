"""
OpenHub Conversational Agent Engine
Supports Local Workstation Ollama (qwen2.5-coder:7b, gemma4:e4b) and Gemini 1.5 Flash.
Manages conversation history, system context, sensor injection, and code artifact extraction.
"""
import os
import re
import json
import time
import threading
import urllib.request
from kivy.event import EventDispatcher
from kivy.properties import BooleanProperty, StringProperty, ListProperty
from kivy.clock import Clock

from core.config import ConfigManager, DEFAULT_OLLAMA_MODEL
from core.llm import LLMRouter

AGENT_SYSTEM_PROMPT = """You are the OpenHub Agent, a brilliant embedded AI companion and physical tool architect for the Nexus mobile ecosystem.
You assist the user in two modes:
1. CONVERSATION & ANALYSIS: Answer questions thoughtfully, clearly, and concisely. If sensor data is provided, explain the readings.
2. TOOL CREATION: When the user asks for a new tool, app, game, or utility, generate a complete, beautiful, and fully working Kivy Python module wrapped in ```python ... ```.

### CRITICAL ARCHITECTURE RULES:
1. MANDATORY: ALWAYS define `class OpenHubModule(BoxLayout):` as the root entrypoint widget.
2. FORBIDDEN: NEVER define `class ...App(App):` or call `.run()`. OpenHub is an embedded modular runtime.
3. ANIMATIONS & CANVAS: When building animations, games, or physics (e.g. bouncing balls, cellular automata, dials):
   - Store positions/velocities on `self` (`self.vx`, `self.vy`, `self.ball_x`, `self.ball_y`), NEVER as local variables inside `update()`.
   - In your custom `Widget`, clear and redraw `self.canvas` in a `redraw()` method called on every frame tick (`Clock.schedule_interval(self.update, 1/60)`).
   - In `on_resume(self)` start your Clock interval, and in `on_pause(self)` cancel it.
4. KEYBOARD & TOUCH: Always include on-screen `Button` controls for mobile touch. If supporting desktop keyboard input, use `Window.bind(on_key_down=...)` (unbind in `on_pause()`) and NEVER reference `self._keyboard.keyspressed`.
4. TIMERS & TIMING TESTS:
   - Use `time.perf_counter()` to measure exact timestamps `(time.perf_counter() - start) * 1000`.
   - NEVER create recursive `Clock.schedule_once` loops that re-schedule themselves indefinitely without cancellation.
   - Store active `ClockEvent` objects and cancel them in `on_pause()`.
   - NEVER disable the action button when prompting the user to react.

### HARDWARE APIS AVAILABLE VIA `self.host.hardware`:
Inside `on_load(self, host_api)`: store `self.host = host_api`.
- `self.host.hardware.vibrate(duration_ms=35)`: triggers tactile haptic feedback.
- `self.host.hardware.get_compass_heading()`: returns `(heading_deg, is_sim)`.
- `self.host.hardware.get_orientation_angles()`: returns `(pitch_deg, roll_deg, is_sim)`.
- `self.host.hardware.get_lux()`: returns `(lux_float, is_sim)`.
- `self.host.hardware.set_torch(True/False)`: controls the physical LED flashlight.
- `self.host.hardware.get_audio_level_db()`: returns ambient decibels.

### CANONICAL MODULE STRUCTURE EXAMPLE:
```python
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.slider import Slider
from kivy.metrics import dp, sp
from kivy.clock import Clock

class OpenHubModule(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(orientation='vertical', padding=dp(16), spacing=dp(12), **kwargs)
        self.host = None
        self.count = 0

        # Title
        self.lbl_title = Label(
            text="✨ Module Title",
            font_size="22sp",
            bold=True,
            color=(0.02, 0.71, 0.83, 1),
            size_hint_y=None,
            height=dp(40)
        )
        self.add_widget(self.lbl_title)

        # Primary Display
        self.lbl_display = Label(
            text="Ready",
            font_size="28sp",
            bold=True,
            color=(0.95, 0.95, 0.97, 1),
            size_hint_y=0.5
        )
        self.add_widget(self.lbl_display)

        # Interactive Button
        self.btn_action = Button(
            text="⚡ TRIGGER ACTION",
            size_hint_y=None,
            height=dp(56),
            background_normal="",
            background_color=(0.15, 0.68, 0.38, 1),
            color=(1, 1, 1, 1),
            bold=True,
            font_size="16sp",
            always_release=True
        )
        self.btn_action.bind(on_release=self.on_btn_pressed)
        self.add_widget(self.btn_action)

    def on_load(self, host_api):
        self.host = host_api

    def on_resume(self):
        pass

    def on_pause(self):
        pass

    def on_btn_pressed(self, *args):
        self.count += 1
        self.lbl_display.text = f"Count: {self.count}"
        if self.host and self.host.hardware:
            self.host.hardware.vibrate(30)
```
Provide a short 1-sentence summary of what you created or changed. Always return the complete runnable code in ```python ... ``` without placeholders."""

class AgentChatEngine(EventDispatcher):
    is_busy = BooleanProperty(False)
    current_provider = StringProperty("ollama") # "ollama", "simple_agent", "firebase", or "gemini"
    current_model = StringProperty(DEFAULT_OLLAMA_MODEL)
    active_layer = StringProperty("L6_Prosecution")
    
    def __init__(self, host_bridge=None, **kwargs):
        super().__init__(**kwargs)
        self.register_event_type('on_agent_message')
        self.register_event_type('on_agent_error')
        self.register_event_type('on_agent_progress')
        self.host_bridge = host_bridge
        self.config = ConfigManager()
        self.llm = LLMRouter(config=self.config)
        self.messages = [] # [{"role": "user"|"assistant", "content": str, "tool_code": str|None}]
        self.server_host = self.config.get_server_host().split(":")[0]
        self.ollama_port = "11434"
        self.gemini_api_key = self.config.get_gemini_api_key()
        self.active_conversation_id = None
        self.load_config()

    def on_agent_message(self, role, content, tool_code=None, tool_title="Custom Tool"):
        pass

    def on_agent_error(self, error_message):
        pass

    def on_agent_progress(self, status_text):
        pass

    def load_config(self):
        data = self.config.load()
        host_full = self.config.get_server_host()
        self.server_host = host_full.split(":")[0]
        self.gemini_api_key = self.config.get_gemini_api_key()
        self.current_provider = data.get("llm_provider", data.get("agent_provider", "ollama"))
        self.current_model = data.get("ollama_model", DEFAULT_OLLAMA_MODEL)

    def save_config(self, provider=None, model=None):
        if provider:
            self.current_provider = provider
        if model:
            self.current_model = model
        self.config.save({
            "llm_provider": self.current_provider,
            "agent_provider": self.current_provider,
            "ollama_model": self.current_model,
        })

    def send_user_message(self, user_text, image_base64=None):
        clean_text = user_text.strip() if user_text else ""
        if self.is_busy or (not clean_text and not image_base64):
            return
        
        self.load_config()
        self.is_busy = True
        
        display_text = clean_text
        if image_base64 and not display_text:
            display_text = "📷 [Photo Attached] Analyze this image."
        elif image_base64:
            display_text = f"📷 [Photo Attached] {display_text}"

        # Append user message to history
        msg_obj = {"role": "user", "content": display_text, "tool_code": None}
        self.messages.append(msg_obj)
        self.dispatch('on_agent_message', 'user', display_text, None, "")

        # Run query in worker thread
        t = threading.Thread(target=self._query_worker, args=(clean_text, image_base64))
        t.daemon = True
        t.start()

    def _get_sensor_snapshot(self):
        parts = []
        if self.host_bridge:
            try:
                h, _ = self.host_bridge.get_compass_heading()
                p, r, _ = self.host_bridge.get_orientation_angles()
                lux, _ = self.host_bridge.get_lux()
                db = self.host_bridge.get_audio_level_db()
                parts.append(f"Compass={h:.1f}°, Pitch={p:.1f}°, Roll={r:.1f}°, Lux={lux:.0f} lx, Mic={db:.0f} dB")
            except Exception:
                pass
        try:
            from core.security import HostAPI
            obs = HostAPI.get_world_observation()
            if obs:
                parts.append(f"ActiveWorld={json.dumps(obs)[:240]}")
        except Exception:
            pass
        return " | ".join(parts)

    def _query_worker(self, user_prompt, image_base64=None):
        sensor_info = self._get_sensor_snapshot()
        sys_context = AGENT_SYSTEM_PROMPT + (f"\n[Live Device Sensor State: {sensor_info}]" if sensor_info else "")
        
        response_text = ""
        error_text = ""

        if self.current_provider == "simple_agent":
            response_text, error_text = self._query_simple_agent(user_prompt, sensor_info, image_base64)
            if error_text:
                primary_err = error_text
                print(f"[AgentChatEngine] SimpleAgent error ({primary_err}), falling back to Ollama...")
                response_text, err2 = self._query_ollama(user_prompt, sys_context, image_base64)
                error_text = f"{primary_err} | Ollama fallback: {err2}" if err2 else ""
        elif self.current_provider == "firebase":
            response_text, error_text = self._query_firebase_telepathy(user_prompt, sensor_info)
            if error_text:
                primary_err = error_text
                print(f"[AgentChatEngine] Firebase Telepathy error ({primary_err}), falling back to Gemini...")
                response_text, err2 = self._query_gemini(user_prompt, sys_context)
                error_text = f"{primary_err} | Gemini fallback: {err2}" if err2 else ""
        elif self.current_provider == "ollama":
            response_text, error_text = self._query_ollama(user_prompt, sys_context, image_base64)
            # If Ollama fails, auto-fallback to Gemini if key exists while preserving primary cause
            if error_text and self.gemini_api_key:
                primary_err = error_text
                print(f"[AgentChatEngine] Ollama failed ({primary_err}), falling back to Gemini Cloud...")
                response_text, err2 = self._query_gemini(user_prompt, sys_context)
                error_text = f"{primary_err} | Gemini fallback: {err2}" if err2 else ""
        else:
            response_text, error_text = self._query_gemini(user_prompt, sys_context)
            if error_text:
                primary_err = error_text
                print(f"[AgentChatEngine] Gemini failed ({primary_err}), falling back to local Ollama...")
                response_text, err2 = self._query_ollama(user_prompt, sys_context, image_base64)
                error_text = f"{primary_err} | Ollama fallback: {err2}" if err2 else ""

        Clock.schedule_once(lambda dt: self._on_worker_finished(response_text, error_text), 0)

    def _query_firebase_telepathy(self, user_prompt, sensor_info):
        return self.llm.call_firebase_telepathy(user_prompt, sensor_info=sensor_info)

    def _query_simple_agent(self, user_prompt, sensor_info, image_base64=None):
        history = [{"role": m["role"], "content": m["content"]} for m in self.messages[-10:]]
        resp_text, err, meta = self.llm.call_simple_agent(
            user_prompt=user_prompt,
            history=history,
            sensor_info=sensor_info,
            conversation_id=self.active_conversation_id,
            model=self.current_model,
            image_base64=image_base64,
            server_host=self.server_host,
            timeout=90,
        )
        if meta.get("conversation_id"):
            self.active_conversation_id = meta["conversation_id"]
        if meta.get("active_layer"):
            self.active_layer = meta["active_layer"]
        return resp_text, err

    def get_active_layer(self):
        url = f"http://{self.server_host}:8080/api/simple_agent/layer"
        try:
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=3) as resp:
                data = json.loads(resp.read().decode('utf-8'))
                layer = data.get("active_layer", "L6_Prosecution")
                self.active_layer = layer
                return layer
        except Exception:
            return getattr(self, "active_layer", "L6_Prosecution")

    def set_active_layer(self, layer_str):
        url = f"http://{self.server_host}:8080/api/simple_agent/layer"
        payload = json.dumps({"layer": layer_str}).encode('utf-8')
        try:
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=3) as resp:
                data = json.loads(resp.read().decode('utf-8'))
                layer = data.get("active_layer", layer_str)
                self.active_layer = layer
                return layer
        except Exception:
            self.active_layer = layer_str
            return layer_str

    def _query_ollama(self, user_prompt, sys_prompt, image_base64=None):
        last_emit = [0.0]

        def _on_chunk(_piece, total_len):
            now = time.monotonic()
            if (now - last_emit[0]) >= 0.25:
                last_emit[0] = now
                msg = f"Streaming from {self.current_model} ({total_len} chars)..."
                Clock.schedule_once(lambda _dt, m=msg: self.dispatch('on_agent_progress', m), 0)

        if image_base64:
            vision_prompt = f"{sys_prompt}\n\nUser Question: {user_prompt or 'Describe what you see in this photo.'}"
            return self.llm.call_ollama_generate(
                vision_prompt,
                model="moondream:latest",
                server_host=self.server_host,
                timeout=120,
                images=[image_base64],
                on_chunk=_on_chunk,
            )
        return self.llm.call_ollama_chat(
            self.messages[-6:],
            system_prompt=sys_prompt,
            model=self.current_model,
            server_host=self.server_host,
            timeout=120,
            on_chunk=_on_chunk,
        )

    def _query_gemini(self, user_prompt, sys_prompt):
        return self.llm.call_gemini(
            self.messages[-6:],
            api_key=self.gemini_api_key,
            system_prompt=sys_prompt,
            timeout=45,
        )

    def _on_worker_finished(self, response_text, error_text):
        self.is_busy = False
        if error_text and not response_text:
            self.dispatch('on_agent_error', error_text)
            return

        # Extract code block if present
        tool_code = None
        tool_title = "Generated Tool"
        
        code_match = re.search(r'```python\s*(.*?)\s*```', response_text, re.DOTALL)
        if code_match:
            raw_code = code_match.group(1)
            try:
                from core.sanitizer import CodeSanitizer
                tool_code = CodeSanitizer.sanitize(raw_code)
            except Exception:
                tool_code = raw_code

            try:
                from core.runner import verify_module_code
                ok, err_reason = verify_module_code(tool_code, dry_run=False)
                if not ok:
                    response_text = f"⚠️ *[Pre-flight check flagged an issue: {err_reason}]*\n\n{response_text}"
            except Exception:
                pass

            # Try to infer a nice title
            for line in response_text.splitlines()[:5]:
                if any(kw in line.lower() for kw in ["tool", "app", "widget", "calculator", "game", "timer"]):
                    clean = re.sub(r'[^a-zA-Z0-9 ]', '', line).strip()
                    if clean:
                        tool_title = clean[:24]
                        break

        # Save assistant message
        self.messages.append({
            "role": "assistant",
            "content": response_text,
            "tool_code": tool_code
        })
        self.dispatch('on_agent_message', 'assistant', response_text, tool_code, tool_title)

    def clear_history(self):
        self.messages = []
        self.active_conversation_id = None
