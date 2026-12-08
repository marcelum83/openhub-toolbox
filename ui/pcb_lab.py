"""
OpenHub Dedicated Wireworld+ PCB Lab Screen
Hosts the tactile Wireworld+ Switchboard, copper PCB editor, X-Ray wiring,
board presets, `circuits/` chip library, and opt-in `PCB_PINS` Python bridges.
"""
from ui.launcher import LauncherScreen


class PCBLabScreen(LauncherScreen):
    """Dedicated Wireworld+ PCB workbench screen, cleanly separated from Apps Home."""

    def __init__(self, app_manager, **kwargs):
        kwargs.setdefault("name", "pcb_lab")
        super().__init__(app_manager, pcb_lab_mode=True, **kwargs)

    def on_enter(self, *args):
        """Start paused/quiet by default so PCB never makes noise or flashes torch unexpectedly."""
        if getattr(self, "deck_controller", None):
            self.toggle_pcb_clock(running=False)

    def on_leave(self, *args):
        """Stop the Wireworld CA clock, turn off torch, and flush pending saves when leaving PCB Lab."""
        self.toggle_pcb_clock(running=False)
        if getattr(self, "deck_controller", None):
            if getattr(self.deck_controller, "_save_ev", None) is not None:
                self.deck_controller.save_now()
