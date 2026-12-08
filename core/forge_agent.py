"""
OpenHub Forge Engine
Autonomous AI engineering backend that generates, mutates, fixes, and explains Kivy modules.
Works across Gemini API, local Ollama endpoints, or smart offline template synthesizers.
"""
import os
import re
import ast
import json
import threading
import urllib.request
from kivy.clock import Clock
from kivy.event import EventDispatcher
from kivy.properties import BooleanProperty

from core.config import ConfigManager
from core.llm import LLMRouter

class ForgeEngine(EventDispatcher):
    is_working = BooleanProperty(False)
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.register_event_type('on_forge_success')
        self.register_event_type('on_forge_error')
        self.config = ConfigManager()
        self.llm = LLMRouter(config=self.config)
        self.gemini_api_key = self.load_api_key()
        self.ollama_url = os.getenv("OLLAMA_URL", f"{self.config.get_ollama_host()}/api/generate")
        self.ollama_model = os.getenv("OLLAMA_MODEL", self.config.get_ollama_model())

    def load_api_key(self):
        return self.config.get_gemini_api_key()

    def on_forge_success(self, action, code, explanation):
        pass

    def on_forge_error(self, action, error_message):
        pass

    # --- Core Public API ---

    def generate(self, prompt):
        """Generate a brand new Kivy tool from a natural language prompt."""
        self._dispatch_async("generate", prompt=prompt)

    def generate_pcb_circuit(self, prompt, chip_library=None):
        """Synthesize and verify a native Wireworld+ `.circuit.json` chip from a prompt."""
        if self.is_working:
            return
        self.is_working = True
        libs = list(chip_library or [])

        def _pcb_worker():
            try:
                from core.circuit_forge import forge_pcb_circuit
                eng, meta, expl = forge_pcb_circuit(
                    prompt,
                    llm_router=self.llm,
                    config=self.config,
                    chip_library=libs,
                    use_llm=True,
                )
                payload = json.dumps({"circuit": eng.to_dict(), "meta": meta}, indent=2)
                Clock.schedule_once(lambda _dt: self._deliver_success("generate_pcb", payload, expl), 0.05)
            except Exception as exc:
                msg = str(exc)
                Clock.schedule_once(lambda _dt: self._deliver_error("generate_pcb", msg), 0.05)

        t = threading.Thread(target=_pcb_worker, daemon=True)
        t.daemon = True
        t.start()

    def mutate(self, current_code, instruction, is_json=None):
        """Mutate and extend an existing Kivy code buffer or L-system JSON seed."""
        if is_json is None:
            is_json = self._looks_like_json_seed(current_code)
        self._dispatch_async("mutate", prompt=instruction, current_code=current_code, is_json=is_json)

    def fix(self, current_code, error_message):
        """Diagnose and fix a syntax or runtime error in the code."""
        prompt = f"Fix the following error in the Kivy application:\nError: {error_message}"
        self._dispatch_async("fix", prompt=prompt, current_code=current_code, is_json=False)

    @staticmethod
    def _looks_like_json_seed(text):
        try:
            obj = json.loads(text)
            return isinstance(obj, dict) and "node_type" in obj
        except Exception:
            return False

    # --- Internal Background Loop ---

    def _dispatch_async(self, action, prompt="", current_code="", is_json=False):
        if self.is_working:
            return
        self.is_working = True
        t = threading.Thread(target=self._worker, args=(action, prompt, current_code, is_json))
        t.daemon = True
        t.start()

    def _worker(self, action, prompt, current_code, is_json=False):
        if is_json:
            system_prompt = """You are an expert OpenHub L-System UI Seed architect.
Modify the provided JSON seed according to the user's instruction.
Supported node_types:
- Containers (have "children": [...]): module_container, row_container, grid_container
- Leaves: sensor_readout, actuator_slider, actuator_toggle, action_button, gauge_bar, sparkline_chart, homeostasis_rule, status_banner
Preserve existing fields ("base_url", "simulate_offline", endpoints) unless asked to change them.
Return ONLY the complete valid JSON wrapped in ```json ... ``` plus a 1-sentence summary."""
            user_message = f"Action: {action.upper()}\nInstruction: {prompt}\n\nExisting Seed:\n```json\n{current_code}\n```"
        else:
            system_prompt = """You are an expert Kivy and Python developer embedded in OpenHub.
Your task is to write or modify a standalone, responsive Kivy widget or application.

RULES:
1. MANDATORY: Define `class OpenHubModule(BoxLayout):` as the root entrypoint.
2. FORBIDDEN: Never define `class ...App(App):` or call `App().run()`.
3. ANIMATIONS & CANVAS: Store state/velocity as instance variables (`self.vx`, `self.ball_x`), and redraw the canvas on each `Clock.schedule_interval` tick.
4. TIMERS & TIMING TESTS: Use `time.perf_counter()` to measure timestamps `(time.perf_counter() - start) * 1000`. Cancel active `ClockEvent`s in `on_pause()`.
5. Use responsive metrics `dp()` and `sp()` from `kivy.metrics`.
6. Set `always_release=True` on buttons for smooth touchscreen activation.
7. Implement `on_load(self, host_api)` to access hardware if needed (`self.host.hardware.vibrate()`, etc.).
8. Return the complete, runnable Python code wrapped in ```python ... ``` without placeholders.

EXAMPLE TEMPLATE:
```python
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.metrics import dp, sp

class OpenHubModule(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(orientation='vertical', padding=dp(16), spacing=dp(12), **kwargs)
        self.host = None
        self.add_widget(Label(text="✨ Custom Tool", font_size="22sp", bold=True, size_hint_y=None, height=dp(40)))
        btn = Button(text="⚡ RUN", size_hint_y=None, height=dp(54), always_release=True, bold=True)
        btn.bind(on_release=self.on_btn)
        self.add_widget(btn)

    def on_load(self, host_api):
        self.host = host_api

    def on_btn(self, *args):
        if self.host and self.host.hardware:
            self.host.hardware.vibrate(30)
```
Provide a short 1-sentence summary of what you created or changed.
"""
            user_message = f"Action: {action.upper()}\nInstruction: {prompt}"
            if current_code and current_code.strip():
                user_message += f"\n\nExisting Code:\n```python\n{current_code}\n```"

        full_prompt = f"{system_prompt}\n\n{user_message}"
        provider_pref = self.config.get_agent_provider()
        pref = "gemini" if (provider_pref == "gemini" and self.gemini_api_key) else "ollama"
        response_text, error_msg = self.llm.generate(
            user_message,
            provider=pref,
            system_prompt=system_prompt,
            ollama_model=self.ollama_model,
            ollama_url=self.ollama_url,
            gemini_api_key=self.gemini_api_key,
            fallback=True,
        )

        # 3. Fallback Synthesizer
        if not response_text:
            if is_json:
                response_text = self._fallback_json_mutator(prompt, current_code)
            else:
                response_text = self._fallback_synthesizer(prompt, current_code)

        if is_json:
            seed_text = self._extract_json(response_text)
            explanation = self._extract_explanation(response_text)
            if not self._is_valid_json_seed(seed_text):
                Clock.schedule_once(lambda dt: self._deliver_error(action, "Generated JSON seed is invalid."), 0.1)
            else:
                Clock.schedule_once(lambda dt: self._deliver_success(action, seed_text, explanation), 0.1)
            return

        code = self._extract_code(response_text)
        explanation = self._extract_explanation(response_text)

        from core.runner import verify_module_code
        is_valid, verify_msg = verify_module_code(code, dry_run=False)
        if not is_valid:
            # One automatic repair attempt using LLMRouter before returning error
            repair_prompt = (
                f"Fix this Kivy OpenHubModule Python code so it passes verification.\n"
                f"Error: {verify_msg}\n\nCode:\n```python\n{code}\n```"
            )
            repaired_resp, _ = self.llm.generate(
                repair_prompt,
                provider="gemini" if (self.config.get_agent_provider() == "gemini" and self.gemini_api_key) else "ollama",
                ollama_model=self.ollama_model,
                ollama_url=self.ollama_url,
                gemini_api_key=self.gemini_api_key,
                fallback=True,
            )
            if repaired_resp:
                repaired_code = self._extract_code(repaired_resp)
                ok2, msg2 = verify_module_code(repaired_code, dry_run=False)
                if ok2:
                    code = repaired_code
                    is_valid, verify_msg = ok2, msg2
                else:
                    verify_msg = msg2

        if not is_valid:
            Clock.schedule_once(lambda dt: self._deliver_error(action, f"Generated code failed verification: {verify_msg}"), 0.1)
        else:
            Clock.schedule_once(lambda dt: self._deliver_success(action, code, explanation), 0.1)

    def _deliver_success(self, action, code, explanation):
        self.is_working = False
        self.dispatch('on_forge_success', action, code, explanation)

    def _deliver_error(self, action, error_message):
        self.is_working = False
        self.dispatch('on_forge_error', action, error_message)

    def _extract_code(self, text):
        match = re.search(r"```python\s*(.*?)\s*```", text, re.DOTALL)
        raw = match.group(1).strip() if match else text.strip()
        try:
            from core.sanitizer import CodeSanitizer
            return CodeSanitizer.sanitize(raw)
        except Exception:
            return raw

    def _extract_json(self, text):
        match = re.search(r"```json\s*(.*?)\s*```", text, re.DOTALL)
        if not match:
            match = re.search(r"```\s*(\{.*\})\s*```", text, re.DOTALL)
        raw = match.group(1).strip() if match else text.strip()
        try:
            parsed = json.loads(raw)
            return json.dumps(parsed, indent=2)
        except Exception:
            return raw

    def _extract_explanation(self, text):
        cleaned = re.sub(r"```(?:python|json)?\s*.*?\s*```", "", text, flags=re.DOTALL).strip()
        lines = [l for l in cleaned.split("\n") if l.strip()]
        return lines[0] if lines else "Operation completed successfully."

    def _is_valid_python(self, code):
        try:
            ast.parse(code)
            return True
        except SyntaxError:
            return False

    def _is_valid_json_seed(self, text):
        try:
            obj = json.loads(text)
            return isinstance(obj, dict) and isinstance(obj.get("node_type"), str)
        except Exception:
            return False

    def _fallback_json_mutator(self, prompt, current_code=""):
        try:
            seed = json.loads(current_code)
            if not isinstance(seed, dict):
                seed = {"node_type": "module_container", "title": "Hardware Node", "children": []}
        except Exception:
            seed = {"node_type": "module_container", "title": "Hardware Node", "children": []}

        children = seed.setdefault("children", [])
        low = prompt.lower()
        clean_label = re.sub(r"^(add|create|insert|make)\s+(a|an|the)?\s*", "", prompt.strip(), flags=re.IGNORECASE).strip()
        label = clean_label.title() if clean_label else "New Node"
        slug = re.sub(r"[^a-z0-9_]+", "_", label.lower()).strip("_") or "node"

        if any(k in low for k in ("slider", "dimmer", "speed", "level control")):
            new_node = {
                "node_type": "actuator_slider",
                "label": label,
                "control_endpoint": f"/{slug}/set",
                "range": [0, 100],
                "step": 5,
                "initial": 0,
                "unit": "%",
            }
        elif any(k in low for k in ("toggle", "switch", "pump", "fan", "heater", "relay", "light")):
            new_node = {
                "node_type": "actuator_toggle",
                "label": label,
                "control_endpoint": f"/{slug}/power",
                "initial": False,
            }
        elif any(k in low for k in ("button", "reset", "trigger", "reboot")):
            new_node = {
                "node_type": "action_button",
                "label": label,
                "control_endpoint": f"/{slug}/trigger",
                "tone": "primary",
            }
        elif any(k in low for k in ("rule", "homeostasis", "thermostat", "reflex", "cutoff")):
            new_node = {
                "node_type": "homeostasis_rule",
                "id": slug,
                "label": label,
                "sensor_endpoint": "/env/temp",
                "operator": ">",
                "threshold": 26.0,
                "hysteresis": 1.0,
                "unit": "°C",
                "target_endpoint": f"/{slug}/power",
                "target_payload": {"state": True},
                "restore_payload": {"state": False},
                "sim_value": 22.0,
                "sim_range": [16.0, 30.0],
            }
        elif any(k in low for k in ("sparkline", "chart", "graph", "trend")):
            new_node = {
                "node_type": "sparkline_chart",
                "label": label,
                "data_endpoint": f"/{slug}",
                "sim_value": 50,
                "sim_range": [10, 90],
            }
        elif any(k in low for k in ("gauge", "bar", "tank")):
            new_node = {
                "node_type": "gauge_bar",
                "label": label,
                "data_endpoint": f"/{slug}",
                "range": [0, 100],
                "unit": "%",
                "sim_value": 65,
                "sim_range": [10, 95],
            }
        else:
            new_node = {
                "node_type": "sensor_readout",
                "label": label,
                "data_endpoint": f"/{slug}",
                "unit": "",
                "sim_value": 24.0,
                "sim_range": [15.0, 35.0],
            }

        children.append(new_node)
        return f"Added {new_node['node_type']} '{label}' to JSON seed.\n\n```json\n{json.dumps(seed, indent=2)}\n```"

    def _fallback_synthesizer(self, prompt, current_code=""):
        return f"""Created interactive tool for: {prompt}

```python
import math
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.slider import Slider
from kivy.uix.textinput import TextInput

class OpenHubModule(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(orientation='vertical', padding=16, spacing=12, **kwargs)
        
        # Header
        self.add_widget(Label(
            text="{prompt.title()}",
            font_size="22sp",
            bold=True,
            size_hint_y=None,
            height=40,
            color=(0.02, 0.71, 0.83, 1)
        ))
        
        # Parameter 1: Diameter / Value A
        self.add_widget(Label(text="Primary Input (e.g. Dimension A):", size_hint_y=None, height=25, color=(0.7,0.7,0.8,1)))
        self.val_a = Slider(min=1, max=100, value=20, size_hint_y=None, height=40)
        self.val_a.bind(value=self.recalculate)
        self.add_widget(self.val_a)
        
        # Parameter 2: Height / Value B
        self.add_widget(Label(text="Secondary Input (e.g. Dimension B):", size_hint_y=None, height=25, color=(0.7,0.7,0.8,1)))
        self.val_b = Slider(min=1, max=100, value=50, size_hint_y=None, height=40)
        self.val_b.bind(value=self.recalculate)
        self.add_widget(self.val_b)
        
        # Output Readout Card
        self.lbl_result = Label(
            text="Result: Calculating...",
            font_size="24sp",
            bold=True,
            color=(0.15, 0.68, 0.38, 1),
            size_hint_y=0.4
        )
        self.add_widget(self.lbl_result)
        
        self.recalculate()

    def on_load(self, host_api):
        self.host = host_api

    def recalculate(self, *args):
        a = self.val_a.value
        b = self.val_b.value
        # Generic volumetric / ratio computation
        output = math.pi * ((a / 2.0) ** 2) * b
        litres = output * 0.001
        gallons = litres * 0.264172
        self.lbl_result.text = f"{{litres:.1f}} Litres\\n({{gallons:.1f}} Gallons)"
```
"""

# Backwards compatibility alias
ForgeAgent = ForgeEngine
