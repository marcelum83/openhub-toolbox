"""
OpenHub Security & Sandbox Broker
Manages permissions and provides a safe Host API proxy to dynamic modules.
"""
import os
import threading

_WORLD_BUS_LOCK = threading.RLock()
_WORLD_BRIDGES = {}  # module_id -> {"state_fn": callable, "action_fn": callable}
_LAST_WORLD_ID = None
import shutil

class TrustLevel:
    TRUSTED = "trusted"          # Full hardware, network & filesystem access
    COMMUNITY = "community"      # Sandboxed storage & approved APIs only
    EXPERIMENTAL = "experimental"# Explicit user approval required

class HostAPI:
    """
    The safe interface passed to OpenHub modules via module.on_load(host_api).
    """
    def __init__(self, module_id, trust_level=TrustLevel.TRUSTED, hardware_bridge=None, storage_root=None):
        self.module_id = module_id
        self.trust_level = trust_level
        self._hardware = hardware_bridge
        self._storage_root = (
            os.path.abspath(storage_root)
            if storage_root
            else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        )
        
        # Dedicated sandboxed storage directory for this module
        try:
            if storage_root:
                self._module_dir = os.path.join(self._storage_root, "modules_data", module_id)
                os.makedirs(self._module_dir, exist_ok=True)
            else:
                self._module_dir = os.path.abspath(f"./data/{module_id}")
                os.makedirs(self._module_dir, exist_ok=True)
        except Exception:
            self._module_dir = f"/tmp/{module_id}"

    @property
    def storage_root(self):
        """Root directory of the OpenHub host environment."""
        return self._storage_root

    @property
    def hardware(self):
        """Access hardware sensors if permitted."""
        return self._hardware

    def get_data_dir(self):
        """Returns the isolated private storage path for this module."""
        return self._module_dir

    def log(self, message):
        """Host logging utility."""
        print(f"[{self.module_id}] {message}")

    def notify(self, title, message):
        """Trigger a toast or notification if supported."""
        print(f"[NOTIFICATION] {title}: {message}")

    def get_server_host(self):
        """Retrieve configured PC server address from host settings."""
        from core.config import ConfigManager
        return ConfigManager(self._storage_root).get_server_host()

    def save_server_host(self, host):
        """Update and persist server address across host and modules."""
        from core.config import ConfigManager
        ConfigManager(self._storage_root).save_server_host(host)

    # --- Opt-In Python <-> PCB Lab Pin Bridge ---

    def emit_pin(self, pin_name, value=1):
        """Emit a signal pulse from this Python module onto the Wireworld+ PCB bus."""
        from core.pin_bus import get_pin_bus
        get_pin_bus().emit_output(self.module_id, pin_name, value=value)

    def on_pin(self, pin_name, callback):
        """Register a callback(pin_name, payload) for incoming PCB pulses on `pin_name` (or '*')."""
        from core.pin_bus import get_pin_bus
        get_pin_bus().register_input_handler(self.module_id, pin_name, callback)

    def clear_pin_handlers(self):
        """Unregister all PCB input pin handlers owned by this module."""
        from core.pin_bus import get_pin_bus
        get_pin_bus().unregister_module(self.module_id)

    # --- Off-Grid Digital Twin Sensor Bridge ---

    def get_live_sensors(self, timeout=1.5):
        """Fetch the latest off-grid hardware sensor snapshot from PC sync_server (or local memory)."""
        import json
        import urllib.request

        try:
            host = self.get_server_host()
            if host:
                with urllib.request.urlopen(f"http://{host}/api/sensors/live", timeout=timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    if isinstance(data, dict):
                        return data
        except Exception:
            pass
        try:
            from core.sync_server import get_offgrid_sensors
            return get_offgrid_sensors()
        except Exception:
            return {"source": "offline", "timestamp": 0.0}

    def send_actuator(self, target, value, timeout=1.5):
        """Dispatch an actuator command (e.g. pump, fan, dump_load) to the edge hardware hub."""
        import json
        import urllib.request

        payload = {str(target): value}
        try:
            host = self.get_server_host()
            if host:
                req = urllib.request.Request(
                    f"http://{host}/api/sensors/actuate",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
        except Exception:
            pass
        try:
            from core.sync_server import ingest_offgrid_sensors
            return {"ok": True, "actuators": ingest_offgrid_sensors({"actuators": payload}).get("actuators", {})}
        except Exception:
            return {"ok": False}

    # --- Unified Observation / Action Bus ---

    def register_world_bridge(self, state_fn, action_fn=None):
        """Register a running module's structured observation & action handlers."""
        global _LAST_WORLD_ID
        with _WORLD_BUS_LOCK:
            _WORLD_BRIDGES[self.module_id] = {
                "state_fn": state_fn,
                "action_fn": action_fn,
            }
            _LAST_WORLD_ID = self.module_id

    def unregister_world_bridge(self):
        """Remove this module from the active observation/action bus."""
        global _LAST_WORLD_ID
        with _WORLD_BUS_LOCK:
            _WORLD_BRIDGES.pop(self.module_id, None)
            if _LAST_WORLD_ID == self.module_id:
                _LAST_WORLD_ID = next(reversed(_WORLD_BRIDGES), None) if _WORLD_BRIDGES else None

    @staticmethod
    def list_world_modules():
        with _WORLD_BUS_LOCK:
            return list(_WORLD_BRIDGES.keys())

    @staticmethod
    def get_world_observation(module_id=None):
        """Return compact structured state from the active (or specified) world module."""
        with _WORLD_BUS_LOCK:
            target_id = module_id or _LAST_WORLD_ID
            entry = _WORLD_BRIDGES.get(target_id) if target_id else None
        if not entry or not callable(entry.get("state_fn")):
            return None
        try:
            obs = entry["state_fn"]()
            if isinstance(obs, dict):
                obs.setdefault("module_id", target_id)
            return obs
        except Exception as e:
            return {"module_id": target_id, "error": str(e)}

    @staticmethod
    def dispatch_world_action(action, module_id=None):
        """Execute a structured action on the active (or specified) world module."""
        with _WORLD_BUS_LOCK:
            target_id = module_id or _LAST_WORLD_ID
            entry = _WORLD_BRIDGES.get(target_id) if target_id else None
        if not entry or not callable(entry.get("action_fn")):
            return False, {"error": f"No active world action handler for '{target_id}'"}
        try:
            res = entry["action_fn"](action)
            return True, res if isinstance(res, dict) else {"result": res}
        except Exception as e:
            return False, {"error": str(e)}

def analyze_code_risk(code):
    """Static risk evaluation using AST analysis for dynamic modules."""
    try:
        from core.risk_analyzer import RiskAnalyzer
        ra = RiskAnalyzer()
        return ra.analyze(code)
    except Exception as e:
        return {"status": "Error", "reason": str(e), "risk_points": 0, "findings": []}

