"""Tests for Hybrid Wireworld+ PCB engine, Whole-Deck flip, Tactile Tiles, and Fractal Card circuits."""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

os.environ.setdefault("KIVY_NO_ARGS", "1")
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from kivy.uix.screenmanager import ScreenManager

from core.circuit_forge import (
    compile_netlist_to_engine,
    forge_pcb_circuit,
    verify_forged_circuit,
)
from core.deck_controller import DeckCircuitController
from core.forge_agent import ForgeEngine
from core.fundamental_chips import (
    FUNDAMENTAL_SPECS,
    build_adder_2bit_circuit,
    build_delay_loop_circuit,
    build_full_adder_circuit,
    build_gated_stopwatch_circuit,
    build_half_adder_circuit,
    build_if_gate_circuit,
    build_lux_sensor_circuit,
    build_math_scale_circuit,
    build_mic_peak_circuit,
    build_poly_die_circuit,
    build_pulse_clock_circuit,
    build_shift_register_circuit,
    build_signal_scope_circuit,
    build_step_sequencer_circuit,
    build_tilt_imu_circuit,
    build_tone_synth_circuit,
    install_fundamental_modules,
)
from core.hardware import HardwareBridge
from core.home_layout import HomeLayoutManager
from core.module_manager import ModuleManager
from core.runner import ModuleLoader, verify_module_code
from core.security import HostAPI
from core.wireworld import (
    COPPER,
    EMPTY,
    HEAD,
    TAIL,
    CircuitTile,
    WireworldEngine,
    build_starter_internal_circuit,
    compile_circuit_to_module_code,
)
from core.codegen import extract_python_node_graph
from ui.launcher import LauncherScreen
from ui.pcb_canvas import WireworldPCBPanel
from ui.pcb_module_view import PCBChipModuleWidget
from ui.tactile_tile import TactileTileWidget
from ui.widget_card import WidgetCardOverlay, _circuit_sidecar_path, load_tile_circuit


class _DummyTouch:
    def __init__(self, x, y, is_double_tap=False):
        self.pos = (x, y)
        self.x = x
        self.y = y
        self.ox = x
        self.oy = y
        self.px = x
        self.py = y
        self.sx = 0.5
        self.sy = 0.5
        self.is_double_tap = is_double_tap
        self.is_mouse_scrolling = False
        self.button = "left"
        self.time_start = 0.0
        self.ud = {}
        self.grab_current = None
        self.grab_list = []
        self._stack = []

    def push(self, attrs=None):
        self._stack.append((self.pos, self.x, self.y))

    def pop(self):
        if self._stack:
            self.pos, self.x, self.y = self._stack.pop()

    def apply_transform_2d(self, transform):
        self.pos = transform(*self.pos)
        self.x, self.y = self.pos

    def grab(self, widget):
        self.grab_current = widget
        if widget not in self.grab_list:
            self.grab_list.append(widget)

    def ungrab(self, widget):
        if self.grab_current is widget:
            self.grab_current = None


class _DummyAppMgr:
    def __init__(self, mod_dir, hardware=None):
        self.module_mgr = ModuleManager(mod_dir)
        self.forge = ForgeEngine()
        self.hardware = hardware
        self.updater = SimpleNamespace(latest_update_info=None)
        self.launched = []

    def launch_module(self, desc):
        self.launched.append(desc.id)

    def refresh_modules(self):
        return self.module_mgr.scan()


class TestWireworldPCB(unittest.TestCase):
    def test_pure_wireworld_rules_clock_and_diode(self):
        eng = WireworldEngine(cols=16, rows=7)
        # 1. Basic single-cell propagation: HEAD -> TAIL -> COPPER, 1-head excites neighbor
        eng.draw_copper_line(1, 5, 5, 5)
        eng.set_cell(1, 5, HEAD)
        eng.step()
        self.assertEqual(eng.cells[5][1], TAIL)
        self.assertEqual(eng.cells[5][2], HEAD)
        eng.step()
        self.assertEqual(eng.cells[5][1], COPPER)
        self.assertEqual(eng.cells[5][2], TAIL)
        self.assertEqual(eng.cells[5][3], HEAD)

        # 2. Pure copper Wireworld clock loop sustains oscillation forever
        clk_eng = WireworldEngine(cols=14, rows=6)
        stamped = clk_eng.stamp_copper_clock(1, 1)
        self.assertGreater(stamped, 0)
        clk_eng.draw_copper_line(9, 2, 12, 2)
        seen_at_end = 0
        for _ in range(36):
            clk_eng.step()
            if clk_eng.cells[2][12] == HEAD:
                seen_at_end += 1
        self.assertGreaterEqual(seen_at_end, 2)

        # 3. Pure Wireworld copper diode: passes West -> East, blocks East -> West
        fwd = WireworldEngine(cols=12, rows=5)
        fwd.stamp_copper_diode(4, 1, direction="E")
        fwd.draw_copper_line(1, 2, 3, 2)
        fwd.draw_copper_line(8, 2, 10, 2)
        fwd.set_cell(2, 2, HEAD)
        fwd.set_cell(1, 2, TAIL)
        passed_east = False
        for _ in range(14):
            fwd.step()
            if fwd.cells[2][10] == HEAD:
                passed_east = True
                break
        self.assertTrue(passed_east)

        rev = WireworldEngine(cols=12, rows=5)
        rev.stamp_copper_diode(4, 1, direction="E")
        rev.draw_copper_line(1, 2, 3, 2)
        rev.draw_copper_line(8, 2, 10, 2)
        rev.set_cell(9, 2, HEAD)
        rev.set_cell(10, 2, TAIL)
        passed_west = False
        for _ in range(14):
            rev.step()
            if rev.cells[2][2] == HEAD:
                passed_west = True
                break
        self.assertFalse(passed_west)

    def test_hybrid_tiles_threshold_and_latch_delay_crossover(self):
        # Threshold + Latch + Delay test
        eng = WireworldEngine(cols=18, rows=10)
        btn = eng.add_tile_from_preset("button", col=1, row=5, tile_id="b1")
        thr = eng.add_tile_from_preset("threshold", col=5, row=5, tile_id="t1", params={"op": "<", "threshold": 50.0})
        dly = eng.add_tile_from_preset("delay", col=9, row=5, tile_id="d1", params={"delay": 3})
        lat = eng.add_tile_from_preset("latch", col=13, row=5, tile_id="l1")
        eng.draw_copper_line(btn.col + btn.w, 5, thr.col - 1, 5)
        eng.draw_copper_line(thr.col + thr.w, 5, dly.col - 1, 5)
        eng.draw_copper_line(dly.col + dly.w, 5, lat.col - 1, 5)

        # Value 120 fails (< 50) -> latch stays OFF
        eng.trigger_tile("b1", payload={"value": 120})
        for _ in range(20):
            eng.step()
        self.assertFalse(lat.state["active"])

        # Value 20 passes (< 50) -> propagates through delay -> flips latch ON
        eng.trigger_tile("b1", payload={"value": 20})
        for _ in range(20):
            eng.step()
        self.assertTrue(lat.state["active"])

        # AND gate coincidence test
        and_eng = WireworldEngine(cols=12, rows=8)
        b_a = and_eng.add_tile_from_preset("button", col=1, row=5, tile_id="ba")
        b_b = and_eng.add_tile_from_preset("button", col=1, row=2, tile_id="bb")
        gate = and_eng.add_tile_from_preset("and_gate", col=5, row=2, tile_id="ag")
        led = and_eng.add_tile_from_preset("act_led", col=9, row=3, tile_id="led")
        and_eng.draw_orthogonal_trace(b_a.col + b_a.w, b_a.row, gate.col - 1, gate.row + 2)
        and_eng.draw_orthogonal_trace(b_b.col + b_b.w, b_b.row, gate.col - 1, gate.row)
        and_eng.draw_copper_line(gate.col + gate.w, gate.row + 1, led.col - 1, led.row)

        and_eng.trigger_tile("ba")
        for _ in range(8):
            and_eng.step()
        self.assertFalse(led.state["active"])  # single input shouldn't fire AND

        and_eng.trigger_tile("ba")
        and_eng.trigger_tile("bb")
        for _ in range(10):
            and_eng.step()
            if led.state["active"]:
                break
        self.assertTrue(led.state["active"])

        # Crossover test: horizontal signal goes W->E without leaking to N->S
        xo_eng = WireworldEngine(cols=9, rows=9)
        xo = xo_eng.add_tile_from_preset("crossover", col=4, row=4, tile_id="x1")
        xo_eng.draw_copper_line(1, 4, 3, 4)
        xo_eng.draw_copper_line(5, 4, 7, 4)
        xo_eng.draw_copper_line(4, 1, 4, 3)
        xo_eng.draw_copper_line(4, 5, 4, 7)
        xo_eng.set_cell(2, 4, HEAD)
        xo_eng.set_cell(1, 4, TAIL)
        east_hit = False
        north_leak = False
        for _ in range(10):
            xo_eng.step()
            if xo_eng.cells[4][7] == HEAD:
                east_hit = True
            if xo_eng.cells[7][4] == HEAD or xo_eng.cells[1][4] == HEAD:
                north_leak = True
        self.assertTrue(east_hit)
        self.assertFalse(north_leak)

    def test_serialization_and_compile_to_verified_module(self):
        eng = WireworldEngine(cols=15, rows=15)
        clk = eng.add_tile_from_preset("clock", col=1, row=7, tile_id="c1", params={"period": 4})
        led = eng.add_tile_from_preset("act_led", col=7, row=7, tile_id="l1", label="Pulse LED")
        eng.draw_copper_line(clk.col + clk.w, clk.row, led.col - 1, led.row)

        raw = eng.to_dict()
        restored = WireworldEngine.from_dict(raw)
        self.assertEqual(restored.cols, 15)
        self.assertEqual(set(restored.tiles.keys()), {"c1", "l1"})

        code = compile_circuit_to_module_code(restored, title="Compiled PCB Test")
        ok, msg = verify_module_code(code, dry_run=True)
        self.assertTrue(ok, msg)

    def test_deck_controller_front_tap_propagates_to_downstream_tile_and_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            hw = HardwareBridge()
            hw.set_simulated_lux(25.0)  # Dark room < 50 lx threshold!
            ctrl = DeckCircuitController(root_dir=tmp, hardware_bridge=hw)

            descs = [
                SimpleNamespace(id="lux_meter", name="Lux Meter", category="Field", is_scratch=False),
                SimpleNamespace(id="flashlight", name="Flashlight", category="Field", is_scratch=False),
            ]
            ctrl.sync_pinned_apps(descs)

            # Clear preset helper wires and explicitly wire lux_meter OUT -> flashlight IN
            ctrl.engine.clear_all_non_locked()
            lux_t = ctrl.engine.tiles["app:lux_meter"]
            fl_t = ctrl.engine.tiles["app:flashlight"]
            ctrl.engine.draw_orthogonal_trace(lux_t.col + lux_t.w, lux_t.row, fl_t.col - 1, fl_t.row)

            # Tap Lux Meter on Front Tactile Matrix -> injects HEAD -> hits Flashlight IN
            ctrl.handle_front_tile_tap("lux_meter")
            self.assertFalse(ctrl.get_tile_visual_state("flashlight")["active"])
            for _ in range(18):
                ctrl.step()
                if ctrl.get_tile_visual_state("flashlight")["active"]:
                    break
            self.assertTrue(ctrl.get_tile_visual_state("flashlight")["active"])
            self.assertTrue(hw.is_torch_active())

            # Test undo_last_tap cleanly restores Flashlight before double-tap expand
            ctrl.handle_front_tile_tap("flashlight")
            self.assertFalse(ctrl.get_tile_visual_state("flashlight")["active"])
            self.assertTrue(ctrl.undo_last_tap("flashlight"))
            self.assertTrue(ctrl.get_tile_visual_state("flashlight")["active"])

    def test_launcher_flip_and_tactile_tile_gestures(self):
        with tempfile.TemporaryDirectory() as tmp:
            for mod_id, mod_name in (("flashlight", "Flashlight"), ("lux_meter", "Lux Meter")):
                mdir = os.path.join(tmp, "modules", mod_id)
                os.makedirs(mdir, exist_ok=True)
                with open(os.path.join(mdir, "main.py"), "w", encoding="utf-8") as f:
                    f.write(
                        "from kivy.uix.boxlayout import BoxLayout\n"
                        "from kivy.uix.label import Label\n"
                        "class OpenHubModule(BoxLayout):\n"
                        "    def __init__(self, **kwargs):\n"
                        "        super().__init__(**kwargs)\n"
                        "        self.add_widget(Label(text='OK'))\n"
                    )
                with open(os.path.join(mdir, "manifest.json"), "w", encoding="utf-8") as f:
                    json.dump({"id": mod_id, "name": mod_name, "category": "Field", "entrypoint": "main.py"}, f)

            hw = HardwareBridge()
            app_mgr = _DummyAppMgr(tmp, hardware=hw)
            sm = ScreenManager()
            launcher = LauncherScreen(app_mgr, name="launcher", pcb_lab_mode=True)
            launcher.size = (440, 860)
            sm.add_widget(launcher)
            launcher.layout_mgr.reorder_pinned_apps(["flashlight", "lux_meter"])
            perm, scratch = app_mgr.module_mgr.scan()
            launcher.update_all_modules(perm, scratch)

            try:
                tile_fl = launcher.home_tile_widgets["flashlight"]
                self.assertIsInstance(tile_fl, TactileTileWidget)
                tile_fl.pos = (20, 400)
                tile_fl.size = (82, 98)

                # Single tap toggles front tactile tile (does NOT launch full app)
                t_tap = _DummyTouch(tile_fl.center_x, tile_fl.center_y, is_double_tap=False)
                tile_fl.on_touch_down(t_tap)
                tile_fl.on_touch_up(t_tap)
                self.assertEqual(app_mgr.launched, [])
                self.assertTrue(launcher.deck_controller.get_tile_visual_state("flashlight")["active"])

                # Corner expand badge immediately opens WidgetCardOverlay
                tile_fl.icon_badge.pos = (28, 434)
                tile_fl.icon_badge.size = (66, 64)
                t_corner = _DummyTouch(tile_fl.icon_badge.right - 6, tile_fl.icon_badge.top - 6)
                tile_fl.on_touch_down(t_corner)
                tile_fl.on_touch_up(t_corner)
                card = launcher.active_widget_card
                self.assertIsInstance(card, WidgetCardOverlay)

                # Fractal flip defaults to Wireworld+ PCB mode, paints wire, and applies cleanly
                card.flip(to_back=True, animate=False)
                self.assertTrue(card.is_flipped)
                self.assertEqual(card.back_mode, "pcb")
                card.internal_engine.add_tile_from_preset("act_haptic", col=11, row=3, tile_id="hap_test")
                card.internal_engine.draw_copper_line(1, 3, 10, 3)
                ok = card.save_and_apply_circuit(animate=False)
                self.assertTrue(ok)
                self.assertFalse(card.is_flipped)
                self.assertTrue(card.descriptor.is_scratch)
                self.assertTrue(os.path.exists(_circuit_sidecar_path(card.descriptor)))
                card.dismiss()

                # Whole-Deck flip to Back PCB
                self.assertFalse(launcher.is_deck_flipped)
                launcher.flip_deck(to_back=True, animate=False)
                self.assertTrue(launcher.is_deck_flipped)
                self.assertIn(launcher.deck_pcb_panel, launcher.deck_card_holder.children)

                # Swipe up must NOT open drawer while flipped on PCB
                t_swipe_down = _DummyTouch(200, 200)
                t_swipe_move = _DummyTouch(200, 360)
                launcher.on_touch_down(t_swipe_down)
                launcher.on_touch_move(t_swipe_move)
                self.assertFalse(launcher.drawer_open)

                launcher.flip_deck(to_back=False, animate=False)
                self.assertFalse(launcher.is_deck_flipped)

                # Verify responsive chunky tile sizing across portrait & wide desktop
                launcher.home_scroll.size = (440, 740)
                launcher._relayout_home_grid()
                self.assertEqual(launcher.home_grid.cols, 3)
                self.assertGreater(tile_fl.width, 110)
                self.assertGreater(tile_fl.height, 115)

                launcher.home_scroll.size = (1600, 780)
                launcher._relayout_home_grid()
                self.assertEqual(launcher.home_grid.cols, 6)
                self.assertGreater(tile_fl.width, 200)
                self.assertGreater(tile_fl.height, 130)

                # Verify hardware tile archetypes and live meter/pad levels
                fl_st = launcher.deck_controller.get_tile_visual_state("flashlight")
                lux_st = launcher.deck_controller.get_tile_visual_state("lux_meter")
                self.assertEqual(fl_st["archetype"], "switch")
                self.assertEqual(lux_st["archetype"], "meter")
                self.assertAlmostEqual(lux_st["level"], 0.35, places=2)
                dice_st = launcher.deck_controller.handle_front_tile_tap("dice_roller")
                self.assertEqual(dice_st["archetype"], "pad")
                self.assertGreater(dice_st["level"], 0.0)
            finally:
                launcher.deck_controller.stop_clock()

    def test_recursive_nested_sub_pcb_chips_and_serialization(self):
        # Level 2 innermost chip: PIN_IN -> MATH(*2) -> PIN_OUT
        lvl2 = WireworldEngine(cols=13, rows=9)
        l2_in = lvl2.add_tile_from_preset("pin_in", col=1, row=4, tile_id="p2_in")
        l2_mul = lvl2.add_tile_from_preset("math_op", col=5, row=4, tile_id="mul2", params={"op": "*", "operand": 2.0})
        l2_out = lvl2.add_tile_from_preset("pin_out", col=9, row=4, tile_id="p2_out")
        lvl2.draw_copper_line(l2_in.col + l2_in.w, 4, l2_mul.col - 1, 4)
        lvl2.draw_copper_line(l2_mul.col + l2_mul.w, 4, l2_out.col - 1, 4)

        # Level 1 chip: PIN_IN -> MATH(+5) -> [Level 2 Sub-PCB] -> PIN_OUT
        lvl1 = WireworldEngine(cols=15, rows=9)
        l1_in = lvl1.add_tile_from_preset("pin_in", col=1, row=4, tile_id="p1_in")
        l1_add = lvl1.add_tile_from_preset("math_op", col=4, row=4, tile_id="add5", params={"op": "+", "operand": 5.0})
        l1_sub = lvl1.add_tile_from_preset("sub_pcb", col=8, row=4, tile_id="nested_mul", sub_engine=lvl2, label="Mul2")
        l1_out = lvl1.add_tile_from_preset("pin_out", col=12, row=4, tile_id="p1_out")
        lvl1.draw_copper_line(l1_in.col + l1_in.w, 4, l1_add.col - 1, 4)
        lvl1.draw_copper_line(l1_add.col + l1_add.w, 4, l1_sub.col - 1, 4)
        lvl1.draw_copper_line(l1_sub.col + l1_sub.w, 4, l1_out.col - 1, 4)

        # Level 0 root: BTN -> [Level 1 Chip] -> DSP
        root = WireworldEngine(cols=15, rows=9)
        btn = root.add_tile_from_preset("button", col=1, row=4, tile_id="btn")
        chip = root.add_tile_from_preset("sub_pcb", col=5, row=4, tile_id="outer_chip", sub_engine=lvl1, label="Calc")
        dsp = root.add_tile_from_preset("display", col=10, row=4, tile_id="dsp")
        root.draw_copper_line(btn.col + btn.w, 4, chip.col - 1, 4)
        root.draw_copper_line(chip.col + chip.w, 4, dsp.col - 1, 4)

        # Serialize and restore full 3-level nested tree
        restored = WireworldEngine.from_dict(root.to_dict())
        r_dsp = restored.tiles["dsp"]
        restored.trigger_tile("btn", payload={"value": 3})
        for _ in range(40):
            restored.step()
            if r_dsp.state.get("active"):
                break
        # (3 + 5) * 2 = 16
        self.assertTrue(r_dsp.state["active"])
        self.assertEqual(r_dsp.state["value"], "16")

    def test_polyhedral_dice_composite_pcb_and_panel_drill_down(self):
        dice_desc = SimpleNamespace(id="dice_roller", name="Polyhedral Dice")
        sample_dice_py = """
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
import random
class OpenHubModule(BoxLayout):
    def roll_d20(self, *a):
        return random.randint(1, 20)
"""
        nodes, wires = extract_python_node_graph(sample_dice_py, source_name=dice_desc.name)

        eng = build_starter_internal_circuit(descriptor=dice_desc, nodes=nodes, wires=wires)
        self.assertNotIn("latch", [t.kind for t in eng.tiles.values()])
        self.assertIn("sub_pcb", [t.kind for t in eng.tiles.values()])
        self.assertIn("display", [t.kind for t in eng.tiles.values()])
        self.assertIn("act_haptic", [t.kind for t in eng.tiles.values()])

        d20 = eng.tiles["die_d20"]
        self.assertIsNotNone(d20.sub_engine)
        sub_kinds = {t.kind for t in d20.sub_engine.tiles.values()}
        self.assertEqual(sub_kinds, {"clock", "counter", "sample", "pin_in", "pin_out"})

        # Step a few ticks so inner clock advances counter, then trigger Roll D20
        for _ in range(4):
            eng.step()
        eng.trigger_tile("btn_roll")
        dsp = eng.tiles["dsp_roll"]
        for _ in range(25):
            eng.step()
            if dsp.state.get("active"):
                break
        self.assertTrue(dsp.state["active"])
        rolled = int(dsp.state["value"])
        self.assertGreaterEqual(rolled, 1)
        self.assertLessEqual(rolled, 20)

        # Drill down & back up via WireworldPCBPanel breadcrumbs + compile to runnable module
        panel = WireworldPCBPanel(engine=eng, root_label=dice_desc.name)
        panel.canvas_view.selected_tile_id = "die_d20"
        self.assertTrue(panel.enter_selected_tile())
        self.assertIs(panel.engine, d20.sub_engine)
        self.assertIn("Poly Die", panel.lbl_breadcrumb.text)
        self.assertFalse(panel.btn_nav_up.disabled)

        # Atomic leaf IC (counter) inside D20 must NOT recursively wrap into sub_pcb on ENTER
        panel.canvas_view.selected_tile_id = "cnt_mod"
        panel._refresh_enter_button(d20.sub_engine.tiles["cnt_mod"])
        self.assertTrue(panel.btn_enter.disabled)
        self.assertFalse(panel.enter_selected_tile())
        self.assertIsNone(d20.sub_engine.tiles["cnt_mod"].sub_engine)
        self.assertIs(panel.engine, d20.sub_engine)
        self.assertTrue(panel.exit_sub_pcb())
        self.assertIs(panel.engine, eng)

        code = compile_circuit_to_module_code(eng, title="Polyhedral Dice")
        ok, msg = verify_module_code(code, dry_run=True)
        self.assertTrue(ok, msg)

    def test_data_compute_tiles_and_generic_ast_randint_mapping(self):
        eng = WireworldEngine(cols=18, rows=12)
        btn = eng.add_tile_from_preset("button", col=1, row=5, tile_id="b1")
        rng = eng.add_tile_from_preset("rng", col=4, row=5, tile_id="r1", params={"min": 1, "sides": 6})
        py_ic = eng.add_tile_from_preset("py_chip", col=8, row=5, tile_id="p1", params={"fn_name": "X10", "script": "out = int(value) * 10"})
        cnt = eng.add_tile_from_preset("counter", col=12, row=5, tile_id="c1", params={"step": 1, "mod": 3})
        dsp = eng.add_tile_from_preset("display", col=15, row=5, tile_id="d1")
        eng.draw_copper_line(btn.col + btn.w, 5, rng.col - 1, 5)
        eng.draw_copper_line(rng.col + rng.w, 5, py_ic.col - 1, 5)
        eng.draw_copper_line(py_ic.col + py_ic.w, 5, cnt.col - 1, 5)
        eng.draw_copper_line(cnt.col + cnt.w, 5, dsp.col - 1, 5)

        eng.trigger_tile("b1")
        for _ in range(25):
            eng.step()
            if dsp.state.get("active"):
                break
        self.assertTrue(dsp.state["active"])
        self.assertEqual(cnt.state["count"], 1)
        self.assertIn(int(rng.state["value"]), range(1, 7))
        self.assertEqual(int(py_ic.state["value"]), int(rng.state["value"]) * 10)

        # Counter RST pin resets count cleanly
        eng.set_cell(13, 7, HEAD)
        eng.step()
        self.assertEqual(cnt.state["count"], 0)
        self.assertEqual(cnt.state["value"], "0")

        # Generic AST extraction of random.randint(1, 6) synthesizes a real D6 rng IC
        custom_py = """
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
import random
class OpenHubModule(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.lbl = Label(text='0')
        self.btn = Button(text='Roll D6')
        self.btn.bind(on_release=self.roll_d6)
    def roll_d6(self, *a):
        self.lbl.text = str(random.randint(1, 6))
"""
        ast_nodes, ast_wires = extract_python_node_graph(custom_py, source_name="D6Test")
        custom_desc = SimpleNamespace(id="custom_d6_tool", name="D6 Roller")
        custom_pcb = build_starter_internal_circuit(descriptor=custom_desc, nodes=ast_nodes, wires=ast_wires)
        rng_tiles = [t for t in custom_pcb.tiles.values() if t.kind == "rng"]
        self.assertEqual(len(rng_tiles), 1)
        self.assertEqual(rng_tiles[0].badge, "D6")
        self.assertEqual(rng_tiles[0].params["sides"], 6)

    def test_pure_wireworld_xor_stamp_and_delay_coil(self):
        for fa, fb, exp in ((False, False, 0), (True, False, 1), (False, True, 1), (True, True, 0)):
            eng = WireworldEngine(cols=14, rows=11)
            stamped = eng.stamp_copper_xor(2, 2)
            self.assertEqual(stamped, 21)
            eng.draw_copper_line(0, 8, 1, 8)
            eng.draw_copper_line(0, 2, 1, 2)
            eng.draw_copper_line(11, 5, 13, 5)
            if fa:
                eng.set_cell(1, 8, HEAD)
                eng.set_cell(0, 8, TAIL)
            if fb:
                eng.set_cell(1, 2, HEAD)
                eng.set_cell(0, 2, TAIL)
            outs = 0
            for _ in range(25):
                eng.step()
                if eng.cells[5][13] == HEAD:
                    outs += 1
            self.assertEqual(outs, exp, f"XOR ({fa}, {fb}) failed")
            self.assertEqual(eng.count_heads(), 0)

        # Serpentine pure copper delay coil propagates payload without crosstalk
        delay_eng = build_delay_loop_circuit()
        delay_eng.queue_emission("pin_in", "OUT", {"value": 99})
        hits = []
        for _ in range(40):
            for tid, _pin, pl in delay_eng.step():
                if tid == "pin_out":
                    hits.append(pl.get("value"))
        self.assertEqual(hits, [99])
        self.assertEqual(delay_eng.count_heads(), 0)

    def test_fundamental_modules_scan_load_and_nested_execution(self):
        mgr = ModuleManager(ROOT_DIR)
        perm = mgr.scan_circuits()
        ids = {d.id for d in perm}
        expected_ids = {s["id"] for s in FUNDAMENTAL_SPECS}
        self.assertTrue(expected_ids.issubset(ids), f"Missing: {expected_ids - ids}")
        for d in perm:
            if d.id in expected_ids:
                self.assertTrue(d.entrypoint.endswith("circuit.json"))

        # Load Auto Counter (`loop_counter`: nested Copper Loop -> nested Pulse Counter -> Display)
        auto_desc = next(d for d in perm if d.id == "loop_counter")
        host = HostAPI(auto_desc.id, storage_root=ROOT_DIR)
        widget = ModuleLoader.load_module_widget(auto_desc, host)
        self.assertIsInstance(widget, PCBChipModuleWidget)
        try:
            for _ in range(50):
                widget.engine.step()
            st = widget.get_pcb_state()
            self.assertTrue(st["active"])
            self.assertIn("Cnt:", st["value"])
            cnt_num = int(st["value"].split(":", 1)[1].strip())
            self.assertGreaterEqual(cnt_num, 2)
        finally:
            widget.on_pause()

        # Load 4-Bit Ripple Counter (`binary_counter`: 4 nested DIV2 stages)
        bin_desc = next(d for d in perm if d.id == "binary_counter")
        bin_w = ModuleLoader.load_module_widget(bin_desc, HostAPI(bin_desc.id, storage_root=ROOT_DIR))
        self.assertIsInstance(bin_w, PCBChipModuleWidget)
        try:
            for expected_num in range(1, 5):
                bin_w.on_pcb_signal("IN", {"value": 1})
                for _ in range(30):
                    bin_w.engine.step()
                val = bin_w.get_pcb_state()["value"]
                self.assertEqual(val, f"{expected_num:04b}:{expected_num}")
        finally:
            bin_w.on_pause()

    def test_fractal_whole_deck_live_loop_to_counter_to_display_and_new_chip_nesting(self):
        with tempfile.TemporaryDirectory() as tmp:
            install_fundamental_modules(os.path.join(tmp, "circuits"))
            mgr = ModuleManager(tmp)
            perm = mgr.scan_circuits()
            layout = HomeLayoutManager(tmp, pinned_key="pcb_pinned_chips", positions_key="pcb_tile_positions")
            ctrl = DeckCircuitController(root_dir=tmp)
            try:
                by_id = {d.id: d for d in perm}
                pinned = [by_id[mid] for mid in layout.get_pinned_apps() if mid in by_id]
                ctrl.sync_pinned_apps(pinned)

                # Verify starter wiring runs live Copper Loop -> Pulse Counter -> Signal Readout
                for _ in range(45):
                    ctrl.step()
                cnt_st = ctrl.get_tile_visual_state("pulse_counter")
                dsp_st = ctrl.get_tile_visual_state("signal_display")
                self.assertTrue(cnt_st["active"])
                self.assertGreaterEqual(int(cnt_st["readout"]), 1)
                self.assertTrue(dsp_st["active"])
                self.assertGreaterEqual(int(dsp_st["readout"]), 1)

                # Tapping front Pulse Key pulses Copper Diode -> 4-Bit Ripple (`0001:1`)
                ctrl.handle_front_tile_tap("pulse_key")
                for _ in range(45):
                    ctrl.step()
                    if ctrl.get_tile_visual_state("binary_counter")["readout"] == "0001:1":
                        break
                self.assertEqual(ctrl.get_tile_visual_state("binary_counter")["readout"], "0001:1")

                # Create a custom PCB chip and nest saved module chips inside it via Panel drill-down
                custom_desc = mgr.create_pcb_chip("Clocked Ripple")
                chips = mgr.list_pcb_chips()
                loop_meta = next(ch for ch in chips if ch["id"] == "copper_loop")
                cnt_meta = next(ch for ch in chips if ch["id"] == "pulse_counter")

                eng = WireworldEngine(cols=14, rows=11)
                with open(loop_meta["circuit_path"], "r", encoding="utf-8") as f:
                    c_loop = eng.create_tile_from_circuit_dict(json.load(f), col=2, row=4, module_id="copper_loop")
                with open(cnt_meta["circuit_path"], "r", encoding="utf-8") as f:
                    c_cnt = eng.create_tile_from_circuit_dict(json.load(f), col=6, row=4, module_id="pulse_counter")
                eng.draw_copper_line(c_loop.col + c_loop.w, 4, c_cnt.col - 1, 4)
                mgr.save_pcb_chip(custom_desc, eng)

                panel = WireworldPCBPanel(
                    engine=eng,
                    chip_library_getter=mgr.list_pcb_chips,
                    root_label=custom_desc.name,
                )
                panel.canvas_view.selected_tile_id = c_cnt.tile_id
                self.assertTrue(panel.enter_selected_tile())
                self.assertIn("cnt_main", panel.engine.tiles)
                self.assertTrue(panel.exit_sub_pcb())
                self.assertIs(panel.engine, eng)

                # Verify LauncherScreen +WidgetCardOverlay workflow on native `.circuit.json`
                sm = ScreenManager()
                app_mgr = _DummyAppMgr(tmp)
                launcher = LauncherScreen(app_mgr, name="launcher")
                sm.add_widget(launcher)
                try:
                    p2, s2 = app_mgr.module_mgr.scan()
                    launcher.update_all_modules(p2, s2)
                    desc_new, card_new = launcher.create_new_chip_module("My Wave", open_card=True)
                    self.assertTrue(desc_new.entrypoint.endswith("circuit.json"))
                    self.assertIsNotNone(card_new)
                    self.assertTrue(card_new.is_flipped)
                    self.assertEqual(card_new.back_mode, "pcb")
                    self.assertTrue(card_new.save_and_apply_circuit(animate=False))
                    self.assertFalse(card_new.is_flipped)
                    self.assertIsInstance(card_new.live_widget, PCBChipModuleWidget)
                    saved_copy = card_new.save_as_new_chip("My Wave Copy", animate=False)
                    self.assertTrue(saved_copy.entrypoint.endswith("circuit.json"))
                    card_new.dismiss()
                finally:
                    launcher.deck_controller.stop_clock()
            finally:
                ctrl.stop_clock()

    def test_undo_redo_stack_across_wires_tiles_and_panel(self):
        eng = WireworldEngine(cols=14, rows=10)
        panel = WireworldPCBPanel(engine=eng, root_label="UndoLab")
        self.assertTrue(panel.btn_undo.disabled)
        self.assertTrue(panel.btn_redo.disabled)

        # Stroke 1 (manual or canvas drag): place button + wire stroke
        canvas = panel.canvas_view
        canvas.size = (420, 300)
        canvas.pos = (0, 0)
        canvas.select_place_preset("button") if False else panel.select_place_preset("button")
        canvas._handle_place(1, 5)
        self.assertEqual(len(eng.tiles), 1)
        self.assertTrue(eng.can_undo())
        self.assertFalse(panel.btn_undo.disabled)

        # Simulate continuous drag-stroke in WIRE tool across 4 cells -> 1 undo step!
        panel.set_tool("wire")
        ox, oy, cs = canvas.grid_metrics()
        p0 = (ox + 3.5 * cs, oy + 5.5 * cs)
        p1 = (ox + 6.5 * cs, oy + 5.5 * cs)
        t0 = _DummyTouch(*p0)
        t1 = _DummyTouch(*p1)
        canvas.on_touch_down(t0)
        t1.grab_current = canvas
        canvas.on_touch_move(t1)
        canvas.on_touch_up(t1)
        self.assertEqual(eng.count_wires(), 4)

        # Single undo reverts entire 4-cell drag stroke at once
        self.assertTrue(panel.undo())
        self.assertEqual(eng.count_wires(), 0)
        self.assertEqual(len(eng.tiles), 1)
        self.assertFalse(panel.btn_redo.disabled)

        # Undo again removes button
        self.assertTrue(panel.undo())
        self.assertEqual(len(eng.tiles), 0)

        # Redo brings button + wire stroke back in order
        self.assertTrue(panel.redo())
        self.assertEqual(len(eng.tiles), 1)
        self.assertTrue(panel.redo())
        self.assertEqual(eng.count_wires(), 4)
        self.assertTrue(panel.btn_redo.disabled)

    def test_pack_region_to_chip_preserves_behavior_and_reverses_on_undo(self):
        eng = WireworldEngine(cols=16, rows=12)
        btn = eng.add_tile_from_preset("button", col=1, row=5, tile_id="b1")
        cnt = eng.add_tile_from_preset("counter", col=6, row=5, tile_id="c1")
        dsp = eng.add_tile_from_preset("display", col=12, row=5, tile_id="d1")
        eng.draw_copper_line(btn.col + btn.w, 5, cnt.col - 1, 5)
        eng.draw_copper_line(cnt.col + cnt.w, 5, dsp.col - 1, 5)

        # Locked tile inside region must fail safely
        lock_t = eng.add_tile_from_preset("act_led", col=1, row=9, tile_id="lk")
        lock_t.locked = True
        bad_tile, bad_msg = eng.pack_region_to_chip(1, 8, 4, 10, label="Bad")
        self.assertIsNone(bad_tile)
        self.assertIn("locked", bad_msg.lower())
        eng.remove_tile("lk", force=True)

        # Select & pack counter region via WireworldPCBPanel (`SEL` + `PACK`)
        panel = WireworldPCBPanel(engine=eng, root_label="PackTest")
        panel.set_tool("select")
        panel.canvas_view.selection_rect = (5, 4, 8, 7)
        panel._on_selection_changed(panel.canvas_view.selection_rect)
        packed = panel.pack_selection(label="Cnt Chip")
        self.assertIsNotNone(packed)
        self.assertEqual(packed.kind, "sub_pcb")
        self.assertNotIn("c1", eng.tiles)
        self.assertIsNotNone(packed.find_pin("IN"))
        self.assertIsNotNone(packed.find_pin("OUT"))

        # Signal still flows: BTN -> [Cnt Chip] -> DSP == "1"
        eng.trigger_tile("b1")
        for _ in range(30):
            eng.step()
            if dsp.state.get("active"):
                break
        self.assertTrue(dsp.state["active"])
        self.assertEqual(dsp.state["value"], "1")

        # Undo restores original unpacked counter & wires completely
        self.assertTrue(panel.undo())
        self.assertIn("c1", eng.tiles)
        self.assertNotIn(packed.tile_id, eng.tiles)

    def test_trace_module_buses_pin_labels_and_front_deck_xray_overlay(self):
        with tempfile.TemporaryDirectory() as tmp:
            install_fundamental_modules(os.path.join(tmp, "circuits"))
            hw = HardwareBridge()
            app_mgr = _DummyAppMgr(tmp, hardware=hw)
            sm = ScreenManager()
            launcher = LauncherScreen(app_mgr, name="launcher", pcb_lab_mode=True)
            launcher.size = (640, 900)
            sm.add_widget(launcher)
            try:
                perm = app_mgr.module_mgr.scan_circuits()
                launcher.update_all_modules(perm, [])

                # Verify bus tracing finds starter Copper Loop -> Counter -> Display & Key -> Diode -> Binary Counter
                buses = launcher.deck_controller.engine.trace_module_buses()
                pairs = {(b["src"], b["dst"]) for b in buses}
                self.assertIn(("copper_loop", "pulse_counter"), pairs)
                self.assertIn(("pulse_counter", "signal_display"), pairs)
                self.assertIn(("pulse_key", "copper_diode"), pairs)
                self.assertIn(("copper_diode", "binary_counter"), pairs)

                # Assign deterministic viewport + tile widget geometry & enable X-RAY overlay
                launcher.deck_stage.pos = (0, 60)
                launcher.deck_stage.size = (640, 760)
                launcher.home_scroll.pos = (0, 60)
                launcher.home_scroll.size = (640, 760)
                for idx, mod_id in enumerate(launcher.layout_mgr.get_pinned_apps()):
                    tw = launcher.home_tile_widgets.get(mod_id)
                    if tw is not None:
                        col = idx % 4
                        row = idx // 4
                        tw.pos = (20 + col * 150, 620 - row * 160)
                        tw.size = (130, 130)
                launcher.xray_overlay.pos = (0, 60)
                launcher.xray_overlay.size = (640, 760)
                launcher.toggle_xray(True)
                self.assertTrue(launcher.xray_enabled)
                self.assertTrue(launcher.xray_overlay.enabled)

                # Step until at least one electron head sits on a traced bus path, then redraw X-Ray overlay
                found_head_on_bus = False
                for _ in range(15):
                    launcher.deck_controller.step()
                    for b in buses:
                        for c, r in b["path"]:
                            if launcher.deck_controller.engine.cells[r][c] == HEAD:
                                found_head_on_bus = True
                                break
                    if found_head_on_bus:
                        break
                self.assertTrue(found_head_on_bus)
                launcher.xray_overlay.redraw()
                self.assertGreater(len(launcher.xray_overlay.canvas.children), 0)

                # X-Ray overlay must NEVER intercept front tile touches
                touch_over_tile = _DummyTouch(80, 680)
                self.assertFalse(launcher.xray_overlay.on_touch_down(touch_over_tile))
                self.assertFalse(launcher.xray_overlay.on_touch_move(touch_over_tile))
                self.assertFalse(launcher.xray_overlay.on_touch_up(touch_over_tile))

                # Flipping to back PCB hides X-Ray overlay; PCB canvas renders pin silkscreen & selection cleanly
                launcher.flip_deck(to_back=True, animate=False)
                self.assertFalse(launcher.xray_overlay._visible_override)
                launcher.deck_pcb_panel.canvas_view.pos = (0, 0)
                launcher.deck_pcb_panel.canvas_view.size = (640, 640)
                launcher.deck_pcb_panel.canvas_view.selection_rect = (1, 18, 4, 21)
                launcher.deck_pcb_panel.canvas_view.redraw()
                self.assertTrue(launcher.deck_pcb_panel.canvas_view.show_pin_labels)
            finally:
                launcher.deck_controller.stop_clock()

    def test_atomic_ic_cannot_recursively_enter_and_cooldown_blocks_ghost_double_tap(self):
        mgr = ModuleManager(ROOT_DIR)
        perm = mgr.scan_circuits()
        auto_desc = next(d for d in perm if d.id == "loop_counter")
        with open(auto_desc.entrypoint, "r", encoding="utf-8") as f:
            eng = WireworldEngine.from_dict(json.load(f))

        panel = WireworldPCBPanel(engine=eng, root_label=auto_desc.name)
        canvas = panel.canvas_view
        canvas.size = (420, 300)
        canvas.pos = (0, 0)

        # Enter real nested Pulse Counter sub-chip once -> succeeds cleanly (depth 1)
        canvas.selected_tile_id = "chip_cnt"
        self.assertTrue(panel.enter_selected_tile())
        self.assertEqual(len(panel._nav_stack), 1)
        cnt_sub = panel.engine
        self.assertIn("cnt_main", cnt_sub.tiles)

        # Clicking an atomic leaf IC with stale is_double_tap=True right after entering must NOT enter
        cnt_tile = cnt_sub.tiles["cnt_main"]
        ox, oy, cs = canvas.grid_metrics()
        tx = ox + (cnt_tile.col + 0.5) * cs
        ty = oy + (cnt_tile.row + 0.5) * cs
        ghost_dbl = _DummyTouch(tx, ty, is_double_tap=True)
        canvas.on_touch_down(ghost_dbl)
        canvas.on_touch_up(ghost_dbl)
        self.assertEqual(len(panel._nav_stack), 1)
        self.assertIs(panel.engine, cnt_sub)

        # Even explicit ENTER / repeated clicks on atomic cnt_main return False and never wrap it
        panel._on_tile_selected(cnt_tile)
        self.assertTrue(panel.btn_enter.disabled)
        self.assertFalse(panel.enter_selected_tile())
        self.assertFalse(panel.enter_tile(cnt_tile))
        self.assertIsNone(cnt_tile.sub_engine)
        self.assertEqual(len(panel._nav_stack), 1)
        self.assertIn("atomic IC", panel.lbl_insp.text)

    def test_audio_synth_and_sensor_io_chips(self):
        hw = HardwareBridge()
        ok = hw.play_tone(freq_hz=329.63, duration_ms=60)
        self.assertTrue(ok)
        self.assertAlmostEqual(hw._last_tone_hz, 329.63, places=1)
        self.assertGreaterEqual(hw._tone_count, 1)
        wav_path, _snd = hw._tone_cache[(330, 60)]
        self.assertTrue(os.path.exists(wav_path))

        # act_tone maps pentatonic step numbers 1..4 onto C4..G4 cleanly
        tone_eng = build_tone_synth_circuit()
        tone_eng.hardware_getter = lambda: hw
        tone_eng.tiles["pin_in"].state["value"] = "IN"
        played_freqs = []
        for step_num in (1, 2, 3, 4):
            tone_eng.queue_emission("pin_in", "OUT", {"value": step_num})
            for _ in range(12):
                tone_eng.step()
            played_freqs.append(round(hw._last_tone_hz, 2))
        self.assertEqual(played_freqs, [261.63, 293.66, 329.63, 392.0])
        self.assertEqual(tone_eng.count_heads(), 0)

        # mic_peak: quiet 35 dB updates display only; loud 72 dB trips Clap>55 threshold & pin_out
        hw.set_simulated_mic_level(35.0)
        mic_eng = build_mic_peak_circuit()
        mic_eng.hardware_getter = lambda: hw
        clap_outs = []
        mic_eng.queue_emission("pin_in", "OUT", {"value": 1})
        for _ in range(18):
            for tid, _pin, pl in mic_eng.step():
                if tid == "pin_out":
                    clap_outs.append(pl.get("value"))
        self.assertEqual(clap_outs, [])
        self.assertEqual(mic_eng.tiles["dsp_mic"].state["value"], "35.0")

        hw.set_simulated_mic_level(72.0)
        mic_eng.queue_emission("pin_in", "OUT", {"value": 1})
        for _ in range(18):
            for tid, _pin, pl in mic_eng.step():
                if tid == "pin_out":
                    clap_outs.append(pl.get("value"))
        self.assertGreaterEqual(len(clap_outs), 1)
        self.assertTrue(all(v == 72.0 for v in clap_outs))
        self.assertEqual(mic_eng.tiles["dsp_mic"].state["value"], "72.0")

        # lux_sensor & tilt_imu poll hardware bridge cleanly
        hw.set_simulated_lux(45.0)
        lux_eng = build_lux_sensor_circuit()
        lux_eng.hardware_getter = lambda: hw
        lux_outs = []
        lux_eng.queue_emission("pin_in", "OUT", {"value": 1})
        for _ in range(12):
            for tid, _pin, pl in lux_eng.step():
                if tid == "pin_out":
                    lux_outs.append(pl.get("value"))
        self.assertEqual(lux_outs, [45.0])
        self.assertEqual(lux_eng.tiles["dsp_lux"].state["value"], "45.0")

        hw.set_simulated_accel(0.0, -4.5, 9.81)  # pitch ~ +24.6 deg > 15 threshold
        imu_eng = build_tilt_imu_circuit()
        imu_eng.hardware_getter = lambda: hw
        imu_outs = []
        imu_eng.queue_emission("pin_in", "OUT", {"value": 1})
        for _ in range(12):
            for tid, _pin, pl in imu_eng.step():
                if tid == "pin_out":
                    imu_outs.append(pl.get("value"))
        self.assertEqual(len(imu_outs), 1)
        self.assertGreater(imu_outs[0], 15.0)

    def test_tier2_composed_machines_execution(self):
        # 1. Half Adder: exact 4-row binary truth table with nested Copper XOR + AND Gate
        for fa, fb, exp_sum, exp_car in ((0, 0, 0, 0), (1, 0, 1, 0), (0, 1, 1, 0), (1, 1, 0, 1)):
            ha = build_half_adder_circuit()
            self.assertIsNotNone(ha.tiles["chip_xor"].sub_engine)
            self.assertIsNotNone(ha.tiles["chip_and"].sub_engine)
            if fa:
                ha.queue_emission("pin_a", "OUT", {"value": 1})
            if fb:
                ha.queue_emission("pin_b", "OUT", {"value": 1})
            sum_hits = 0
            car_hits = 0
            for _ in range(45):
                for tid, _pin, _pl in ha.step():
                    if tid == "pin_sum":
                        sum_hits += 1
                    elif tid == "pin_carry":
                        car_hits += 1
            self.assertEqual((sum_hits, car_hits), (exp_sum, exp_car), f"HalfAdder ({fa},{fb}) failed")
            self.assertEqual(ha.count_heads(), 0)

        # 2. Poly Die D20: manual tap & periodic clock produce true-random 1..20 (never sequential +1)
        die = build_poly_die_circuit()
        self.assertIn("rng_d20", die.tiles)
        self.assertEqual(die.tiles["rng_d20"].kind, "rng")
        die.trigger_tile("btn_roll")
        die_outs = []
        for _ in range(20):
            for tid, _pin, pl in die.step():
                if tid == "pin_out":
                    die_outs.append(int(pl.get("value")))
        self.assertEqual(len(die_outs), 1)
        self.assertGreaterEqual(die_outs[0], 1)
        self.assertLessEqual(die_outs[0], 20)
        self.assertEqual(int(die.tiles["dsp_die"].state["value"]), die_outs[0])
        self.assertEqual(die.count_heads(), 0)

        periodic_outs = []
        for _ in range(16):
            die.queue_emission("pin_in", "OUT", {"value": 1})
            for _ in range(11):
                for tid, _pin, pl in die.step():
                    if tid == "pin_out":
                        periodic_outs.append(int(pl.get("value")))
        for _ in range(15):
            for tid, _pin, pl in die.step():
                if tid == "pin_out":
                    periodic_outs.append(int(pl.get("value")))
        self.assertEqual(len(periodic_outs), 16)
        self.assertTrue(all(1 <= v <= 20 for v in periodic_outs))
        self.assertGreaterEqual(len(set(periodic_outs)), 4)
        self.assertFalse(
            all((periodic_outs[i + 1] - periodic_outs[i]) % 20 == 1 for i in range(len(periodic_outs) - 1))
        )
        self.assertEqual(die.count_heads(), 0)

        # 3. Gated Stopwatch: idle -> Run -> count up -> Pause freeze -> Reset to 0
        sw = build_gated_stopwatch_circuit()
        self.assertIsNotNone(sw.tiles["chip_cnt"].sub_engine)
        for _ in range(15):
            sw.step()
        self.assertEqual(sw.tiles["dsp_tim"].state["value"], "0")
        sw.trigger_tile("sw_run")
        for _ in range(36):
            sw.step()
        v_run = int(sw.tiles["dsp_tim"].state["value"])
        self.assertGreaterEqual(v_run, 4)
        sw.trigger_tile("sw_run")
        for _ in range(18):
            sw.step()
        v_pause = int(sw.tiles["dsp_tim"].state["value"])
        for _ in range(20):
            sw.step()
        self.assertEqual(int(sw.tiles["dsp_tim"].state["value"]), v_pause)
        sw.trigger_tile("btn_reset")
        for _ in range(25):
            sw.step()
        self.assertEqual(sw.tiles["dsp_tim"].state["value"], "0")
        self.assertEqual(sw.tiles["chip_cnt"].sub_engine.tiles["cnt_main"].state["count"], 0)

        # 4. 4-Step Seq cycling S1..S4 and driving Tone Synth with distinct notes
        seq = build_step_sequencer_circuit()
        steps_seen = []
        for _ in range(70):
            seq.step()
            v = seq.tiles["dsp_seq"].state["value"]
            if not steps_seen or steps_seen[-1] != v:
                steps_seen.append(v)
        self.assertEqual(steps_seen[:5], ["1", "2", "3", "4", "1"])

    def test_obstacle_avoiding_router_and_xray_front_deck_patching_and_eurorack_tiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            install_fundamental_modules(os.path.join(tmp, "circuits"))
            hw = HardwareBridge()
            app_mgr = _DummyAppMgr(tmp, hardware=hw)
            sm = ScreenManager()
            launcher = LauncherScreen(app_mgr, name="launcher", pcb_lab_mode=True)
            launcher.size = (640, 900)
            sm.add_widget(launcher)
            try:
                perm = app_mgr.module_mgr.scan_circuits()
                self.assertEqual(len(perm), len(FUNDAMENTAL_SPECS))
                launcher.update_all_modules(perm, [])

                # Silent startup: step_sequencer must NOT be pre-patched to tone_synth
                buses = launcher.deck_controller.engine.trace_module_buses()
                self.assertFalse(any(b["src"] == "step_sequencer" and b["dst"] == "tone_synth" for b in buses))

                # 1. Direct DeckCircuitController.patch_modules routes obstacle-free copper & triggers tones
                ok, _msg = launcher.deck_controller.patch_modules("step_sequencer", "tone_synth")
                self.assertTrue(ok)
                buses_after = launcher.deck_controller.engine.trace_module_buses()
                seq_bus = next(
                    (b for b in buses_after if b["src"] == "step_sequencer" and b["dst"] == "tone_synth"),
                    None,
                )
                self.assertIsNotNone(seq_bus)
                # Verify starter fan-out (copper_loop -> pulse_counter) stayed intact
                self.assertTrue(any(b["src"] == "copper_loop" and b["dst"] == "pulse_counter" for b in buses_after))

                for _ in range(36):
                    launcher.deck_controller.step()
                self.assertGreaterEqual(hw._tone_count, 1)

                # Unpatching removes step_sequencer->tone_synth while preserving starter buses
                ok_unpatch, _ = launcher.deck_controller.patch_modules("step_sequencer", "tone_synth")
                self.assertTrue(ok_unpatch)
                buses_un = launcher.deck_controller.engine.trace_module_buses()
                self.assertFalse(any(b["src"] == "step_sequencer" and b["dst"] == "tone_synth" for b in buses_un))
                self.assertTrue(any(b["src"] == "copper_loop" and b["dst"] == "pulse_counter" for b in buses_un))

                # Undo restores patch cleanly
                self.assertTrue(launcher.deck_controller.engine.undo())
                self.assertTrue(
                    any(b["src"] == "step_sequencer" and b["dst"] == "tone_synth" for b in launcher.deck_controller.engine.trace_module_buses())
                )
                launcher.deck_controller.patch_modules("step_sequencer", "tone_synth")  # clear again for UI drag test

                # 2. Front-Deck X-RAY OUT->IN tab drag-patching & non-blocking tile bodies
                launcher.deck_stage.pos = (0, 60)
                launcher.deck_stage.size = (640, 760)
                launcher.home_scroll.pos = (0, 60)
                launcher.home_scroll.size = (640, 760)
                for idx, mod_id in enumerate(launcher.layout_mgr.get_pinned_apps()):
                    tw = launcher.home_tile_widgets.get(mod_id)
                    if tw is not None:
                        col = idx % 4
                        row = idx // 4
                        tw.pos = (20 + col * 150, 620 - row * 160)
                        tw.size = (130, 130)
                launcher.xray_overlay.pos = (0, 60)
                launcher.xray_overlay.size = (640, 760)
                launcher.toggle_xray(True)

                w_seq = launcher.home_tile_widgets["step_sequencer"]
                w_snd = launcher.home_tile_widgets["tone_synth"]
                self.assertTrue(w_seq._xray_mode)

                # Center of tile still passes through (returns False)
                center_t = _DummyTouch(w_seq.center_x, w_seq.center_y)
                self.assertFalse(launcher.xray_overlay.on_touch_down(center_t))

                # Dragging from w_seq right OUT tab -> w_snd left IN tab returns True and patches real bus
                out_t = _DummyTouch(w_seq.right - 2, w_seq.center_y)
                self.assertTrue(launcher.xray_overlay.on_touch_down(out_t))
                move_t = _DummyTouch(w_snd.x + 2, w_snd.center_y)
                move_t.grab_current = launcher.xray_overlay
                self.assertTrue(launcher.xray_overlay.on_touch_move(move_t))
                self.assertTrue(launcher.xray_overlay.on_touch_up(move_t))
                self.assertTrue(
                    any(b["src"] == "step_sequencer" and b["dst"] == "tone_synth" for b in launcher.deck_controller.engine.trace_module_buses())
                )

                # Dragging again toggles the patch OFF
                out_t2 = _DummyTouch(w_seq.right - 2, w_seq.center_y)
                self.assertTrue(launcher.xray_overlay.on_touch_down(out_t2))
                move_t2 = _DummyTouch(w_snd.x + 2, w_snd.center_y)
                move_t2.grab_current = launcher.xray_overlay
                launcher.xray_overlay.on_touch_move(move_t2)
                launcher.xray_overlay.on_touch_up(move_t2)
                self.assertFalse(
                    any(b["src"] == "step_sequencer" and b["dst"] == "tone_synth" for b in launcher.deck_controller.engine.trace_module_buses())
                )

                # 3. Eurorack faceplates render OLED hero, 4-bit binary LED bank, 4-step seq, and spinning ring
                w_bin = launcher.home_tile_widgets["binary_counter"]
                w_bin.apply_visual_state({"active": True, "readout": "1000:8", "archetype": "meter", "level": 8 / 15.0})
                self.assertIsNotNone(w_bin._oled_box)
                self.assertGreater(len(w_bin._hw_group.children), 0)

                w_seq.apply_visual_state({"active": True, "readout": "S2", "archetype": "meter", "level": 0.5})
                self.assertIsNotNone(w_seq._oled_box)
                self.assertGreater(len(w_seq._hw_group.children), 0)

                w_loop = launcher.home_tile_widgets["copper_loop"]
                phase_before = w_loop._anim_phase
                w_loop.advance_anim_tick()
                self.assertEqual(w_loop._anim_phase, (phase_before + 1) % 12)
            finally:
                launcher.deck_controller.stop_clock()

    def test_tier3_fractal_full_adder_2bit_adder_shift_register_and_deck_scenes(self):
        # 1. Full Adder (3-level fractal): exact 8-row (A, B, Cin) truth table
        for a in (0, 1):
            for b in (0, 1):
                for cin in (0, 1):
                    fa = build_full_adder_circuit()
                    self.assertIsNotNone(fa.tiles["ha_1"].sub_engine)
                    self.assertIsNotNone(fa.tiles["ha_1"].sub_engine.tiles["chip_xor"].sub_engine)
                    if a:
                        fa.queue_emission("pin_a", "OUT", {"value": 1})
                    if b:
                        fa.queue_emission("pin_b", "OUT", {"value": 1})
                    if cin:
                        fa.queue_emission("pin_cin", "OUT", {"value": 1})
                    s_hits = 0
                    c_hits = 0
                    for _ in range(90):
                        for tid, _pin, _pl in fa.step():
                            if tid == "pin_sum":
                                s_hits += 1
                            elif tid == "pin_carry":
                                c_hits += 1
                    exp_s = (a + b + cin) & 1
                    exp_c = (a + b + cin) >> 1
                    self.assertEqual((s_hits, c_hits), (exp_s, exp_c), f"FullAdder ({a},{b},{cin}) failed")
                    self.assertEqual(fa.count_heads(), 0)

        # 2. 2-Bit Adder (4-level fractal): all 16 sums 0+0..3+3
        for a in range(4):
            for b in range(4):
                add2 = build_adder_2bit_circuit()
                self.assertIsNotNone(add2.tiles["fa_b1"].sub_engine.tiles["ha_1"].sub_engine.tiles["chip_xor"].sub_engine)
                if a & 1:
                    add2.queue_emission("pin_a0", "OUT", {"value": 1})
                if b & 1:
                    add2.queue_emission("pin_b0", "OUT", {"value": 1})
                if (a >> 1) & 1:
                    add2.queue_emission("pin_a1", "OUT", {"value": 1})
                if (b >> 1) & 1:
                    add2.queue_emission("pin_b1", "OUT", {"value": 1})
                s0 = s1 = co = 0
                for _ in range(120):
                    for tid, _pin, _pl in add2.step():
                        if tid == "pin_s0":
                            s0 += 1
                        elif tid == "pin_s1":
                            s1 += 1
                        elif tid == "pin_cout":
                            co += 1
                self.assertEqual((co << 2) | (s1 << 1) | s0, a + b, f"Adder2 ({a}+{b}) failed")
                self.assertEqual(add2.count_heads(), 0)

        # 3. 4-Bit Shift Register: push 1, 0, 1, 1, 0 -> 1000 -> 0100 -> 1010 -> 1101 -> 0110 (carry=1)
        sr = build_shift_register_circuit()
        proxy = CircuitTile("sr", "sub_pcb", "Shift", "SHF4", 0, 0, sub_engine=sr)
        for bit_in, exp_bits, exp_out in ((1, "1000", 0), (0, "0100", 0), (1, "1010", 0), (1, "1101", 0), (0, "0110", 1)):
            sr.trigger_tile("btn_push1" if bit_in else "btn_push0")
            outs = []
            for _ in range(60):
                for tid, _pin, pl in sr.step():
                    if tid == "pin_out":
                        outs.append(pl.get("value"))
            sr._sync_composite_tile_state(proxy)
            self.assertEqual(proxy.state["value"], f"{exp_bits}:{int(exp_bits, 2)}")
            self.assertEqual(outs, [exp_out])
            self.assertEqual(sr.count_heads(), 0)

        # 4. Deck Patch Scenes: synth_jam, binary_lab, clear_wires, save_scene + load_scene
        with tempfile.TemporaryDirectory() as tmp:
            install_fundamental_modules(os.path.join(tmp, "circuits"))
            hw = HardwareBridge()
            mgr = ModuleManager(tmp)
            perm = mgr.scan_circuits()
            by_id = {d.id: d for d in perm}
            layout = HomeLayoutManager(tmp, pinned_key="pcb_pinned_chips", positions_key="pcb_tile_positions")
            ctrl = DeckCircuitController(root_dir=tmp, hardware_bridge=hw)
            try:
                pinned = [by_id[mid] for mid in layout.get_pinned_apps() if mid in by_id]
                ctrl.sync_pinned_apps(pinned)

                ok_j, _msg = ctrl.load_scene("synth_jam")
                self.assertTrue(ok_j)
                buses_j = ctrl.engine.trace_module_buses()
                self.assertTrue(any(b["src"] == "step_sequencer" and b["dst"] == "tone_synth" for b in buses_j))
                for _ in range(36):
                    ctrl.step()
                self.assertGreaterEqual(hw._tone_count, 1)

                ok_s, _ = ctrl.save_scene("My Jam Rig")
                self.assertTrue(ok_s)
                scene_ids = [s["id"] for s in ctrl.list_scenes()]
                self.assertIn("custom:my_jam_rig", scene_ids)

                ctrl.load_scene("clear_wires")
                self.assertEqual(ctrl.engine.count_wires(), 0)

                ok_l, _ = ctrl.load_scene("custom:my_jam_rig")
                self.assertTrue(ok_l)
                self.assertTrue(
                    any(b["src"] == "step_sequencer" and b["dst"] == "tone_synth" for b in ctrl.engine.trace_module_buses())
                )
            finally:
                ctrl.stop_clock()

    def test_logic_scope_probes_payload_inspector_and_step_to_event(self):
        eng = WireworldEngine(cols=14, rows=9, tick_hz=8.0)
        btn = eng.add_tile_from_preset("button", col=1, row=4, tile_id="b1")
        cnt = eng.add_tile_from_preset("counter", col=5, row=4, tile_id="c1", params={"step": 1, "mod": 0})
        dsp = eng.add_tile_from_preset("display", col=10, row=4, tile_id="d1")
        eng.draw_copper_line(btn.col + btn.w, 4, cnt.col - 1, 4)
        eng.draw_copper_line(cnt.col + cnt.w, 4, dsp.col - 1, 4)

        panel = WireworldPCBPanel(engine=eng, root_label="ScopeLab")
        panel.size = (560, 480)
        canvas = panel.canvas_view
        canvas.size = (540, 320)
        canvas.pos = (0, 80)

        # Initially scope strip is hidden (height == 0)
        self.assertEqual(panel.scope_strip.height, 0)

        # Use PRB tool to probe wire cell (8,4) and tile cell (5,4)
        panel.set_tool("probe")
        ox, oy, cs = canvas.grid_metrics()
        for pc, pr in ((8, 4), (5, 4), (4, 4), (3, 4)):
            t_prb = _DummyTouch(ox + (pc + 0.5) * cs, oy + (pr + 0.5) * cs)
            canvas.on_touch_down(t_prb)
            canvas.on_touch_up(t_prb)

        # Max 3 probes enforced with rolling CH1..CH3 labels
        self.assertEqual(len(eng.probes), 3)
        self.assertEqual([p["id"] for p in eng.probes], ["CH1", "CH2", "CH3"])
        self.assertGreater(panel.scope_strip.height, 0)

        # Stepping with NEXT stops on CH3 (3,4) rising edge, CH2 (4,4) rising edge, then c1.IN event
        eng.trigger_tile("b1", payload={"value": 7})
        ticks_edge1, _f1 = eng.step_until_event(max_ticks=20)
        self.assertEqual(ticks_edge1, 1)
        self.assertEqual(eng.probes[2]["samples"][-1], 1)
        ticks_edge2, _f2 = eng.step_until_event(max_ticks=20)
        self.assertEqual(ticks_edge2, 1)
        self.assertEqual(eng.probes[1]["samples"][-1], 1)
        ticks_ev, fired_ev = eng.step_until_event(max_ticks=20)
        self.assertEqual(ticks_ev, 1)
        self.assertEqual(fired_ev[0][0], "c1")
        panel._step_to_event()
        panel.scope_strip.pos = (0, 36)
        panel.scope_strip.size = (540, 56)
        panel.scope_strip.redraw()
        self.assertGreater(len(panel.scope_strip.canvas.children), 0)

        # Inspect cell gives concise ASCII payload/state summary
        info = eng.inspect_cell(5, 4)
        self.assertIn("CNT", info["summary"])

        # Tapping same probe coordinate again toggles it OFF
        eng.add_probe(3, 4)
        self.assertEqual(len(eng.probes), 2)

        # Signal Scope chip & TactileTileWidget mini-oscilloscope rendering
        sc_eng = build_signal_scope_circuit()
        sc_eng.queue_emission("pin_in", "OUT", {"value": 42})
        sc_outs = []
        for _ in range(12):
            for tid, _pin, pl in sc_eng.step():
                if tid == "pin_out":
                    sc_outs.append(pl.get("value"))
        self.assertEqual(sc_outs, [42])
        self.assertEqual(sc_eng.tiles["dsp_scope"].state["value"], "42")

        desc_sc = SimpleNamespace(id="signal_scope", name="Signal Scope", category="I/O", is_scratch=False, archetype="meter")
        tile_sc = TactileTileWidget(
            descriptor=desc_sc,
            is_home=True,
            tile_state={"active": True, "readout": "42", "archetype": "meter", "trace": [0, 1, 0, 1, 1, 0]},
        )
        tile_sc.size = (140, 140)
        self.assertGreater(len(tile_sc._hw_group.children), 0)

    def test_ai_pcb_circuit_forge_end_to_end(self):
        prompts = [
            "clap-activated strobe torch",
            "D6 dice that plays a tone on 6",
            "4-step pentatonic melody synth",
            "dark room alarm light",
        ]
        for pr in prompts:
            eng, meta, expl = forge_pcb_circuit(pr, use_llm=False)
            ok, report = verify_forged_circuit(eng)
            self.assertTrue(ok, f"Failed '{pr}': {report}")
            self.assertTrue(meta["name"])
            self.assertTrue(meta["badge"])
            self.assertGreater(len(eng.tiles), 1)
            self.assertGreater(eng.count_wires(), 0)
            self.assertIn("Verified", expl)

        # End-to-end LauncherScreen prompt forge saves native circuit.json, pins it, & flips to PCB
        with tempfile.TemporaryDirectory() as tmp:
            install_fundamental_modules(os.path.join(tmp, "modules"))
            hw = HardwareBridge()
            app_mgr = _DummyAppMgr(tmp, hardware=hw)
            sm = ScreenManager()
            launcher = LauncherScreen(app_mgr, name="launcher")
            sm.add_widget(launcher)
            try:
                p0, s0 = app_mgr.module_mgr.scan()
                launcher.update_all_modules(p0, s0)
                desc, card, _expl = launcher.forge_pcb_chip_from_prompt("D6 dice that plays a tone on 6", use_llm=False)
                self.assertTrue(desc.entrypoint.endswith("circuit.json"))
                self.assertIn(desc.id, launcher.layout_mgr.get_pinned_apps())
                self.assertIsNotNone(card)
                self.assertTrue(card.is_flipped)
                self.assertEqual(card.back_mode, "pcb")
                self.assertGreater(card.internal_engine.count_wires(), 0)
                card.dismiss()
            finally:
                launcher.deck_controller.stop_clock()

    def test_hardware_audio_init_guard_and_live_tone_playback(self):
        # Linux desktop with Window loaded before audio sets ALSA fallback
        env_late = {}
        res = HardwareBridge._prepare_desktop_audio_env(
            modules={"kivy.core.window": object()},
            env=env_late,
            plat="linux",
        )
        self.assertEqual(res, "alsa")
        self.assertEqual(env_late.get("SDL_AUDIODRIVER"), "alsa")

        # Never overrides explicit SDL_AUDIODRIVER (e.g. dummy in CI)
        env_explicit = {"SDL_AUDIODRIVER": "dummy"}
        res_explicit = HardwareBridge._prepare_desktop_audio_env(
            modules={"kivy.core.window": object()},
            env=env_explicit,
            plat="linux",
        )
        self.assertEqual(res_explicit, "dummy")
        self.assertEqual(env_explicit.get("SDL_AUDIODRIVER"), "dummy")

        # Does not override when audio already initialized, on Android, or non-Linux
        env_audio_loaded = {}
        self.assertIsNone(
            HardwareBridge._prepare_desktop_audio_env(
                modules={"kivy.core.window": object(), "kivy.core.audio": object()},
                env=env_audio_loaded,
                plat="linux",
            )
        )
        self.assertEqual(env_audio_loaded, {})

        env_android = {"ANDROID_ARGUMENT": "1"}
        self.assertIsNone(
            HardwareBridge._prepare_desktop_audio_env(
                modules={"kivy.core.window": object()},
                env=env_android,
                plat="linux",
            )
        )
        self.assertNotIn("SDL_AUDIODRIVER", env_android)

        env_win = {}
        self.assertIsNone(
            HardwareBridge._prepare_desktop_audio_env(
                modules={"kivy.core.window": object()},
                env=env_win,
                plat="win32",
            )
        )
        self.assertEqual(env_win, {})

        # Verify pure-Python tone synthesis & playback returns True cleanly
        hw = HardwareBridge()
        self.assertTrue(hw.play_tone(freq_hz=329.63, duration_ms=60))

    def test_unified_boards_if_gate_d20_low_alert_and_pack_board_as_chip(self):
        # 1. If Gate circuit passes < 10 and blocks >= 10, with fine +-1 and operator cycling
        if_eng = build_if_gate_circuit()
        if_eng.queue_emission("pin_in", "OUT", {"value": 7})
        passed_vals = []
        led_lit = False
        for _ in range(20):
            for tid, _pin, pl in if_eng.step():
                if tid == "pin_out":
                    passed_vals.append(pl.get("value"))
            if if_eng.tiles["led_pass"].state["active"]:
                led_lit = True
        self.assertEqual(passed_vals, [7])
        self.assertTrue(if_eng.tiles["thr_if"].state["active"])
        self.assertTrue(led_lit)

        if_eng.queue_emission("pin_in", "OUT", {"value": 15})
        blocked_vals = []
        for _ in range(20):
            for tid, _pin, pl in if_eng.step():
                if tid == "pin_out":
                    blocked_vals.append(pl.get("value"))
        self.assertEqual(blocked_vals, [])
        self.assertFalse(if_eng.tiles["thr_if"].state["active"])

        # WireworldPCBPanel comparator operator cycling & fine +-1 steps
        panel = WireworldPCBPanel(if_eng)
        panel.canvas_view.selected_tile_id = "thr_if"
        panel._on_tile_selected(if_eng.tiles["thr_if"])
        self.assertEqual(panel.btn_pulse.text, "OP")
        panel._pulse_selected()
        self.assertEqual(if_eng.tiles["thr_if"].params["op"], "<=")
        panel._tweak_param(-1)
        self.assertEqual(if_eng.tiles["thr_if"].params["threshold"], 9.0)
        panel._tweak_param(+1)
        self.assertEqual(if_eng.tiles["thr_if"].params["threshold"], 10.0)

        # PCBChipModuleWidget front-panel controls for If Gate & Pulse Clock
        mutated = [0]
        chip_w = PCBChipModuleWidget(
            engine=build_if_gate_circuit(),
            title="If Gate",
            owns_clock=False,
            on_engine_mutated=lambda: mutated.__setitem__(0, mutated[0] + 1),
        )
        self.assertIn("op_btn", chip_w._ctrl_buttons)
        chip_w._ctrl_buttons["dec1"].trigger_action(duration=0)
        chip_w._ctrl_buttons["dec5"].trigger_action(duration=0)
        self.assertEqual(chip_w.engine.tiles["thr_if"].params["threshold"], 4.0)
        self.assertGreaterEqual(mutated[0], 2)

        # 2. Pulse Clock circuit periodically emits pulses and stops on Run/Stop switch
        clk_eng = build_pulse_clock_circuit()
        clk_outs = []
        for _ in range(30):
            for tid, _pin, pl in clk_eng.step():
                if tid == "pin_out":
                    clk_outs.append(pl.get("tick"))
        self.assertGreaterEqual(len(clk_outs), 2)
        clk_eng.trigger_tile("sw_en")
        for _ in range(10):
            clk_eng.step()
        self.assertFalse(clk_eng.tiles["clk_main"].state["active"])

        # 3. Unified Boards (D20 < 10 Alert) + custom board save/load + Pack Board as Chip
        with tempfile.TemporaryDirectory() as tmp:
            install_fundamental_modules(os.path.join(tmp, "modules"))
            hw = HardwareBridge()
            app_mgr = _DummyAppMgr(tmp, hardware=hw)
            sm = ScreenManager()
            launcher = LauncherScreen(app_mgr, name="launcher")
            sm.add_widget(launcher)
            try:
                p0, s0 = app_mgr.module_mgr.scan()
                self.assertEqual(len(p0), len(FUNDAMENTAL_SPECS))
                launcher.update_all_modules(p0, s0)
                self.assertEqual(launcher.deck_pcb_panel.btn_preset.text, "BOARDS")

                ok, msg = launcher.deck_controller.load_board("d20_low_alert", layout_mgr=launcher.layout_mgr)
                self.assertTrue(ok, msg)
                launcher.rebuild_home_grid()
                launcher._refresh_board_badge()
                self.assertEqual(launcher.btn_scenes.text, "BOARD: D20<10")
                pinned = launcher.layout_mgr.get_pinned_apps()
                self.assertIn("if_gate", pinned)
                self.assertIn("pulse_clock", pinned)

                buses = launcher.deck_controller.engine.trace_module_buses()
                pairs = {(b["src"], b["dst"]) for b in buses}
                self.assertIn(("pulse_clock", "poly_die"), pairs)
                self.assertIn(("poly_die", "if_gate"), pairs)
                self.assertIn(("if_gate", "tone_synth"), pairs)

                # Save board + restore after clearing
                ok_s, _ = launcher.deck_controller.save_board("Low Roll Rack", pinned_apps=pinned)
                self.assertTrue(ok_s)
                launcher.deck_controller.load_board("clear_wires", layout_mgr=launcher.layout_mgr)
                launcher.layout_mgr.reorder_pinned_apps(["copper_loop", "pulse_key"])
                ok_l, _ = launcher.deck_controller.load_board("custom:low_roll_rack", layout_mgr=launcher.layout_mgr)
                self.assertTrue(ok_l)
                self.assertEqual(launcher.layout_mgr.get_pinned_apps(), pinned)

                # Pack active board into a reusable .circuit.json chip nesting the board's sub-chips
                packed_desc = launcher.pack_current_board_as_chip("D20 Low Alert Chip", open_card=False)
                self.assertTrue(packed_desc.entrypoint.endswith("circuit.json"))
                self.assertIn(packed_desc.id, launcher.layout_mgr.get_pinned_apps())
                with open(packed_desc.entrypoint, "r", encoding="utf-8") as f:
                    packed_dict = json.load(f)
                packed_eng = WireworldEngine.from_dict(packed_dict, hardware_getter=lambda: hw)
                self.assertTrue(any(t.kind == "sub_pcb" for t in packed_eng.tiles.values()))
                self.assertTrue(any(t.kind == "pin_out" for t in packed_eng.tiles.values()))
                self.assertGreater(packed_eng.count_wires(), 0)

                # Legacy poly_die sub-circuit (cnt_d20 + smp_hold) auto-upgrades to rng_d20
                launcher.deck_controller.load_board("d20_low_alert", layout_mgr=launcher.layout_mgr)
                poly_tile = launcher.deck_controller.engine.tiles["app:poly_die"]
                legacy_eng = WireworldEngine(cols=8, rows=6)
                legacy_eng.add_tile_from_preset("counter", col=1, row=1, tile_id="cnt_d20")
                legacy_eng.add_tile_from_preset("sample", col=4, row=1, tile_id="smp_hold")
                poly_tile.sub_engine = legacy_eng
                pinned_now = launcher.layout_mgr.get_pinned_apps()
                launcher.deck_controller.sync_pinned_apps([d for d in p0 if d.id in pinned_now])
                upgraded = launcher.deck_controller.engine.tiles["app:poly_die"].sub_engine
                self.assertIn("rng_d20", upgraded.tiles)
                self.assertNotIn("cnt_d20", upgraded.tiles)
                launcher.deck_controller.save_now()
            finally:
                launcher.deck_controller.stop_clock()

        # 4. AI PCB Forge synthesizes periodic D20 + <10 comparator -> tone cleanly
        forged_eng, forged_meta, expl = forge_pcb_circuit(
            "periodically roll D20 and if < 10 play tone",
            use_llm=False,
        )
        ok_v, report = verify_forged_circuit(forged_eng)
        self.assertTrue(ok_v, report)
        kinds = {t.kind for t in forged_eng.tiles.values()}
        self.assertEqual(kinds, {"clock", "rng", "display", "threshold", "act_tone", "pin_out"})
        self.assertEqual(forged_eng.tiles["rng"].params["sides"], 20)
        self.assertEqual(forged_eng.tiles["thr"].params["op"], "<")
        self.assertEqual(forged_eng.tiles["thr"].params["threshold"], 10.0)

    def test_tone_synth_pitch_modes_freq_cv_math_scale_and_random_synth_board(self):
        """Tone Synth supports 5 scale modes + silent FREQ CV pin + Math Scale + Random Synth board."""
        hw = HardwareBridge()
        # 1. All 5 Tone Synth pitch modes on build_tone_synth_circuit()
        tone_eng = build_tone_synth_circuit()
        tone_eng.hardware_getter = lambda: hw
        hw_tone = tone_eng.tiles["hw_tone"]

        def _play_with(scale, value, base_hz=440.0):
            hw_tone.params["scale"] = scale
            hw_tone.params["freq_hz"] = base_hz
            hw_tone.state.pop("cv_freq_hz", None)
            tone_eng.queue_emission("pin_in", "OUT", {"value": value})
            for _ in range(12):
                tone_eng.step()
            self.assertEqual(tone_eng.count_heads(), 0)
            return hw._last_tone_hz

        self.assertAlmostEqual(_play_with("pentatonic", 1), 261.63, places=1)
        self.assertAlmostEqual(_play_with("chromatic", 1), 261.63, places=1)
        self.assertAlmostEqual(_play_with("chromatic", 10), 440.0, delta=0.8)
        self.assertAlmostEqual(_play_with("chromatic", 20), 783.99, delta=1.2)
        self.assertAlmostEqual(_play_with("linear", 10), 560.0, places=1)
        self.assertAlmostEqual(_play_with("raw", 640), 640.0, places=1)
        self.assertAlmostEqual(_play_with("fixed", 19, base_hz=330.0), 330.0, places=1)

        # 2. Separate FREQ CV pin latches frequency silently until Trigger IN fires
        hw2 = HardwareBridge()
        cv_eng = build_tone_synth_circuit()
        cv_eng.hardware_getter = lambda: hw2
        cv_eng.tiles["hw_tone"].params["scale"] = "raw"
        cv_eng.queue_emission("pin_freq", "OUT", {"value": 640})
        for _ in range(12):
            cv_eng.step()
        self.assertEqual(hw2._tone_count, 0)
        self.assertAlmostEqual(float(cv_eng.tiles["hw_tone"].state["cv_freq_hz"]), 640.0, places=1)
        self.assertEqual(cv_eng.count_heads(), 0)

        cv_eng.queue_emission("pin_in", "OUT", {"value": 1})
        for _ in range(12):
            cv_eng.step()
        self.assertEqual(hw2._tone_count, 1)
        self.assertAlmostEqual(hw2._last_tone_hz, 640.0, places=1)
        self.assertEqual(cv_eng.count_heads(), 0)

        # 3. Standalone Math Scale circuit scales payload (15 * 40 = 600) cleanly
        math_eng = build_math_scale_circuit()
        math_eng.queue_emission("pin_in", "OUT", {"value": 15})
        math_outs = []
        for _ in range(18):
            for tid, _pin, pl in math_eng.step():
                if tid == "pin_out":
                    math_outs.append(pl.get("value"))
        self.assertEqual(math_outs, [600])
        self.assertEqual(str(math_eng.tiles["dsp_out"].state["value"]), "600")
        self.assertEqual(math_eng.count_heads(), 0)

        # 4. PCBChipModuleWidget front-panel controls for Tone Synth & Math Scale
        tone_mut = [0]
        tone_w = PCBChipModuleWidget(
            engine=build_tone_synth_circuit(),
            title="Tone Synth",
            owns_clock=False,
            on_engine_mutated=lambda: tone_mut.__setitem__(0, tone_mut[0] + 1),
        )
        for key in ("play", "mode_btn", "hz_down", "hz_up", "dur_btn"):
            self.assertIn(key, tone_w._ctrl_buttons)
        tone_w._ctrl_buttons["mode_btn"].trigger_action(duration=0)
        self.assertEqual(tone_w.engine.tiles["hw_tone"].params["scale"], "chromatic")
        tone_w._ctrl_buttons["hz_up"].trigger_action(duration=0)
        self.assertGreater(tone_w.engine.tiles["hw_tone"].params["freq_hz"], 440.0)
        tone_w._ctrl_buttons["dur_btn"].trigger_action(duration=0)
        self.assertEqual(tone_w.engine.tiles["hw_tone"].params["ms"], 200)
        tone_w._ctrl_buttons["play"].trigger_action(duration=0)
        self.assertGreaterEqual(tone_mut[0], 4)

        math_mut = [0]
        math_w = PCBChipModuleWidget(
            engine=build_math_scale_circuit(),
            title="Math Scale",
            owns_clock=False,
            on_engine_mutated=lambda: math_mut.__setitem__(0, math_mut[0] + 1),
        )
        for key in ("dec10", "dec1", "op_btn", "inc1", "inc10"):
            self.assertIn(key, math_w._ctrl_buttons)
        math_w._ctrl_buttons["inc10"].trigger_action(duration=0)
        math_w._ctrl_buttons["dec1"].trigger_action(duration=0)
        self.assertEqual(math_w.engine.tiles["math_main"].params["operand"], 49.0)
        math_w._ctrl_buttons["op_btn"].trigger_action(duration=0)
        self.assertEqual(math_w.engine.tiles["math_main"].params["op"], "/")
        self.assertGreaterEqual(math_mut[0], 3)

        # 5. Random Synth board preset + X-RAY top-jack FREQ patching + legacy tone_synth upgrade
        with tempfile.TemporaryDirectory() as tmp:
            install_fundamental_modules(os.path.join(tmp, "modules"))
            hw3 = HardwareBridge()
            app_mgr = _DummyAppMgr(tmp, hardware=hw3)
            sm = ScreenManager()
            launcher = LauncherScreen(app_mgr, name="launcher")
            sm.add_widget(launcher)
            try:
                p0, s0 = app_mgr.module_mgr.scan()
                launcher.update_all_modules(p0, s0)
                ok, msg = launcher.deck_controller.load_board("random_synth", layout_mgr=launcher.layout_mgr)
                self.assertTrue(ok, msg)
                buses = launcher.deck_controller.engine.trace_module_buses()
                triples = {(b["src"], b["dst"], b.get("dst_pin", "IN")) for b in buses}
                self.assertIn(("pulse_clock", "poly_die", "IN"), triples)
                self.assertIn(("poly_die", "math_scale", "IN"), triples)
                self.assertIn(("math_scale", "tone_synth", "FREQ"), triples)
                self.assertIn(("copper_loop", "tone_synth", "IN"), triples)
                self.assertIn(("tone_synth", "signal_display", "IN"), triples)

                for _ in range(72):
                    launcher.deck_controller.step()
                self.assertGreaterEqual(hw3._tone_count, 1)

                # X-RAY top-jack FREQ toggle patch/unpatch on a distinct source
                ok_p, _ = launcher.deck_controller.patch_modules("poly_die", "tone_synth", dst_pin="FREQ")
                self.assertTrue(ok_p)
                triples2 = {(b["src"], b["dst"], b.get("dst_pin", "IN")) for b in launcher.deck_controller.engine.trace_module_buses()}
                self.assertIn(("poly_die", "tone_synth", "FREQ"), triples2)
                ok_u, _ = launcher.deck_controller.patch_modules("poly_die", "tone_synth", dst_pin="FREQ")
                self.assertTrue(ok_u)
                triples3 = {(b["src"], b["dst"], b.get("dst_pin", "IN")) for b in launcher.deck_controller.engine.trace_module_buses()}
                self.assertNotIn(("poly_die", "tone_synth", "FREQ"), triples3)

                # Legacy tone_synth without pin_freq auto-upgrades while preserving scale param
                tone_tile = launcher.deck_controller.engine.tiles["app:tone_synth"]
                legacy_tone = WireworldEngine(cols=10, rows=8)
                legacy_tone.add_tile_from_preset("pin_in", col=1, row=3, tile_id="pin_in")
                legacy_tone.add_tile_from_preset("act_tone", col=4, row=3, tile_id="hw_tone", params={"scale": "chromatic", "freq_hz": 523.25})
                tone_tile.sub_engine = legacy_tone
                pinned_now = launcher.layout_mgr.get_pinned_apps()
                launcher.deck_controller.sync_pinned_apps([d for d in p0 if d.id in pinned_now])
                upgraded_tone = launcher.deck_controller.engine.tiles["app:tone_synth"]
                self.assertIn("pin_freq", upgraded_tone.sub_engine.tiles)
                self.assertEqual(upgraded_tone.sub_engine.tiles["hw_tone"].params["scale"], "chromatic")
                self.assertIsNotNone(upgraded_tone.find_pin("FREQ"))
                launcher.deck_controller.save_now()
            finally:
                launcher.deck_controller.stop_clock()

        # 6. AI PCB Forge synthesizes random D20 -> tone frequency control cleanly
        forged_eng, forged_meta, _expl = forge_pcb_circuit(
            "control tone frequency with random d20",
            use_llm=False,
        )
        ok_f, report_f = verify_forged_circuit(forged_eng)
        self.assertTrue(ok_f, report_f)
        fkinds = {t.kind for t in forged_eng.tiles.values()}
        self.assertTrue({"clock", "rng", "act_tone"}.issubset(fkinds))

    def test_blank_board_is_empty_and_accepts_pin_and_preset_restore(self):
        """Blank Board clears tiles & wires completely, supports first-chip drag-drop, and restores presets."""
        from kivy.metrics import dp

        with tempfile.TemporaryDirectory() as tmp:
            install_fundamental_modules(os.path.join(tmp, "modules"))
            hw = HardwareBridge()
            app_mgr = _DummyAppMgr(tmp, hardware=hw)
            sm = ScreenManager()
            launcher = LauncherScreen(app_mgr, name="launcher")
            sm.add_widget(launcher)
            try:
                launcher.size = (1280, 900)
                launcher.root_float.size = (1280, 900)
                launcher.deck_stage.pos = (0, 60)
                launcher.deck_stage.size = (1280, 780)
                launcher.home_scroll.pos = (0, 60)
                launcher.home_scroll.size = (1280, 780)
                launcher.home_grid.pos = (0, 60)
                launcher.home_grid.size = (1280, 780)

                p0, s0 = app_mgr.module_mgr.scan()
                launcher.update_all_modules(p0, s0)
                self.assertGreater(len(launcher.home_tile_widgets), 0)

                # 1. Load Blank Board -> 0 front tiles, 0 PCB tiles, 0 wires, empty hint shown
                ok_b, _msg_b = launcher.deck_controller.load_board("blank_board", layout_mgr=launcher.layout_mgr)
                self.assertTrue(ok_b)
                launcher.rebuild_home_grid()
                launcher._refresh_board_badge()
                self.assertEqual(launcher.layout_mgr.get_pinned_apps(), [])
                self.assertEqual(len(launcher.home_tile_widgets), 0)
                self.assertEqual(len(launcher.deck_controller.engine.tiles), 0)
                self.assertEqual(launcher.deck_controller.engine.count_wires(), 0)
                self.assertEqual(launcher.btn_scenes.text, "BOARD: Blank")
                self.assertEqual(launcher.lbl_empty_board.opacity, 1.0)

                # 2. Drag/drop a chip from the drawer onto the empty Blank Board -> pins slot 0 & hides hint
                launcher.rebuild_drawer_grid()
                drawer_children = [
                    w for w in launcher.drawer_grid.children
                    if getattr(w, "descriptor", None) and w.descriptor.id == "poly_die"
                ]
                self.assertEqual(len(drawer_children), 1)
                poly_drawer = drawer_children[0]
                drop_pt = (200, 500)
                launcher.start_drag(poly_drawer, drop_pt)
                launcher.update_drag_ghost(drop_pt)
                launcher.finish_drag(poly_drawer, drop_pt, moved_dist=dp(120))

                self.assertEqual(launcher.layout_mgr.get_pinned_apps(), ["poly_die"])
                self.assertIn("app:poly_die", launcher.deck_controller.engine.tiles)
                self.assertEqual(launcher.lbl_empty_board.opacity, 0.0)

                # 3. Clear Wires keeps chips while wiping traces and displays Unwired badge
                launcher.deck_controller.patch_modules("poly_die", "poly_die")  # no-op check
                launcher.deck_controller.engine.draw_copper_line(1, 1, 5, 1)
                self.assertGreater(launcher.deck_controller.engine.count_wires(), 0)
                ok_cw, _ = launcher.deck_controller.load_board("clear_wires", layout_mgr=launcher.layout_mgr)
                self.assertTrue(ok_cw)
                launcher.rebuild_home_grid()
                launcher._refresh_board_badge()
                self.assertEqual(launcher.deck_controller.engine.count_wires(), 0)
                self.assertEqual(launcher.layout_mgr.get_pinned_apps(), ["poly_die"])
                self.assertEqual(launcher.btn_scenes.text, "BOARD: Unwired")

                # 4. Switching from Blank Board -> Starter restores default chips & wires buses
                launcher.deck_controller.load_board("blank_board", layout_mgr=launcher.layout_mgr)
                launcher.rebuild_home_grid()
                self.assertEqual(launcher.layout_mgr.get_pinned_apps(), [])
                ok_st, _ = launcher.deck_controller.load_board("starter", layout_mgr=launcher.layout_mgr)
                self.assertTrue(ok_st)
                launcher.rebuild_home_grid()
                self.assertGreater(len(launcher.layout_mgr.get_pinned_apps()), 0)
                self.assertGreater(launcher.deck_controller.engine.count_wires(), 0)
                launcher.deck_controller.save_now()
            finally:
                launcher.deck_controller.stop_clock()


if __name__ == "__main__":
    unittest.main()
