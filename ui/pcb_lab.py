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
        """Start the Wireworld CA clock only while PCB Lab is active."""
        if getattr(self, "deck_controller", None):
            self.deck_controller.start_clock()

    def on_leave(self, *args):
        """Pause the Wireworld CA clock and flush pending saves when returning to Apps."""
        if getattr(self, "deck_controller", None):
            self.deck_controller.stop_clock()
            if getattr(self.deck_controller, "_save_ev", None) is not None:
                self.deck_controller.save_now()
