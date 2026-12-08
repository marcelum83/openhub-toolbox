"""
OpenHub Opt-In Python <-> Wireworld PCB Pin Bus

Allows Python `OpenHubModule` apps that declare:
    PCB_PINS = {"inputs": ["trigger"], "outputs": ["alert"]}
to exchange live pulses with the Wireworld+ PCB Lab without coupling pure
Python apps to the PCB engine.
"""
import threading


class PinBus:
    """Thread-safe signal broker between Python OpenHubModules and the PCB Lab."""

    def __init__(self):
        self._lock = threading.RLock()
        # (module_id, pin_name) -> list[callable(pin_name, payload)]
        self._input_handlers = {}
        # list[callable(module_id, pin_name, value)]
        self._pcb_listeners = []

    def register_input_handler(self, module_id, pin_name, callback):
        if not module_id or not pin_name or not callable(callback):
            return
        key = (str(module_id), str(pin_name))
        with self._lock:
            handlers = self._input_handlers.setdefault(key, [])
            if callback not in handlers:
                handlers.append(callback)

    def unregister_module(self, module_id):
        mid = str(module_id)
        with self._lock:
            for key in [k for k in self._input_handlers if k[0] == mid]:
                self._input_handlers.pop(key, None)

    def register_pcb_listener(self, callback):
        if not callable(callback):
            return
        with self._lock:
            if callback not in self._pcb_listeners:
                self._pcb_listeners.append(callback)

    def unregister_pcb_listener(self, callback):
        with self._lock:
            if callback in self._pcb_listeners:
                self._pcb_listeners.remove(callback)

    def emit_output(self, module_id, pin_name, value=1):
        """Called by a Python module to pulse an output pin onto the PCB Lab."""
        with self._lock:
            listeners = list(self._pcb_listeners)
        for cb in listeners:
            try:
                cb(str(module_id), str(pin_name), value)
            except Exception as exc:
                print(f"[PinBus] PCB listener error for {module_id}.{pin_name}: {exc}")

    def emit_input(self, module_id, pin_name="IN", payload=None):
        """Called by PCB Lab when a Wireworld pulse arrives at a Python module's input pin."""
        mid = str(module_id)
        pname = str(pin_name or "IN")
        with self._lock:
            exact = list(self._input_handlers.get((mid, pname), ()))
            wild = list(self._input_handlers.get((mid, "*"), ()))
            # If the PCB fired generic "IN", also notify any single-input handler
            any_in = []
            if pname == "IN" and not exact:
                for (m, p), cbs in self._input_handlers.items():
                    if m == mid and p != "*":
                        any_in.extend(cbs)
        seen = set()
        for cb in exact + wild + any_in:
            if id(cb) in seen:
                continue
            seen.add(id(cb))
            try:
                cb(pname, payload if payload is not None else {"value": 1})
            except Exception as exc:
                print(f"[PinBus] Input handler error for {mid}.{pname}: {exc}")


_GLOBAL_PIN_BUS = PinBus()


def get_pin_bus():
    """Return the process-wide shared PinBus instance."""
    return _GLOBAL_PIN_BUS
