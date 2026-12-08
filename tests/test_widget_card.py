import json
import os
import tempfile
import unittest
from types import SimpleNamespace

from kivy.input.motionevent import MotionEvent
from kivy.uix.screenmanager import ScreenManager

from core.forge_agent import ForgeEngine
from core.module_manager import ModuleManager
from core.scanner import ModuleDescriptor
from core.runner import verify_module_code
from core.codegen import extract_python_node_graph
from ui.launcher import AppIconWidget, LauncherScreen
from ui.widget_card import (
    NODE_PALETTE,
    NodeGraphCanvas,
    WidgetCardOverlay,
    compile_graph_to_code,
    load_node_graph,
)

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _DummyTouch:
    def __init__(self, x, y, is_double_tap=False):
        self.pos = (x, y)
        self.x = x
        self.y = y
        self.is_double_tap = is_double_tap
        self.grab_current = None
        self.grab_list = []

    def grab(self, widget):
        self.grab_current = widget
        if widget not in self.grab_list:
            self.grab_list.append(widget)

    def ungrab(self, widget):
        if self.grab_current is widget:
            self.grab_current = None


class _DummyAppMgr:
    def __init__(self, mod_dir):
        self.module_mgr = ModuleManager(mod_dir)
        self.forge = ForgeEngine()
        self.hardware = None
        self.updater = SimpleNamespace(latest_update_info=None)
        self.launched = []

    def launch_module(self, desc):
        self.launched.append(desc.id)

    def refresh_modules(self):
        return self.module_mgr.scan()


class TestWidgetCard(unittest.TestCase):
    def test_double_tap_expands_flips_wires_and_applies_fork(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = os.path.join(tmp, "modules", "mod_demo")
            os.makedirs(mod_dir, exist_ok=True)
            entry = os.path.join(mod_dir, "main.py")
            with open(entry, "w", encoding="utf-8") as f:
                f.write(
                    "from kivy.uix.boxlayout import BoxLayout\n"
                    "from kivy.uix.button import Button\n"
                    "from kivy.uix.label import Label\n"
                    "class OpenHubModule(BoxLayout):\n"
                    "    def __init__(self, **kwargs):\n"
                    "        super().__init__(**kwargs)\n"
                    "        self.paused = False\n"
                    "        self.add_widget(Label(text='Live HUD'))\n"
                    "        self.add_widget(Button(text='Ping'))\n"
                    "    def on_pause(self):\n"
                    "        self.paused = True\n"
                )
            with open(os.path.join(mod_dir, "manifest.json"), "w", encoding="utf-8") as f:
                json.dump({"id": "mod_demo", "name": "Demo Card", "category": "Tools", "entrypoint": "main.py"}, f)

            app_mgr = _DummyAppMgr(tmp)
            sm = ScreenManager()
            launcher = LauncherScreen(app_mgr, name="launcher")
            sm.add_widget(launcher)
            perm, scratch = app_mgr.module_mgr.scan()
            launcher.update_all_modules(perm, scratch)

            desc = launcher.get_descriptor("mod_demo")
            icon = AppIconWidget(descriptor=desc, launcher_screen=launcher, is_home=True)
            icon.size = (82, 96)
            icon.pos = (40, 40)

            # Simulate quick double-tap via AppIconWidget touch handlers
            t1 = _DummyTouch(icon.center_x, icon.center_y, is_double_tap=False)
            icon.on_touch_down(t1)
            icon.on_touch_up(t1)
            t2 = _DummyTouch(icon.center_x, icon.center_y, is_double_tap=True)
            icon.on_touch_down(t2)
            icon.on_touch_up(t2)

            # Single-tap launch should be cancelled and card overlay expanded!
            self.assertEqual(app_mgr.launched, [])
            card = launcher.active_widget_card
            self.assertIsInstance(card, WidgetCardOverlay)
            self.assertFalse(card.is_flipped)
            self.assertIsNotNone(card.live_widget)

            # Flip to Back Face (2D Node Graph Drag-and-Drop)
            card.flip(to_back=True, animate=False)
            self.assertTrue(card.is_flipped)
            self.assertTrue(card.live_widget.paused)
            initial_count = len(card.nodes)
            self.assertGreaterEqual(initial_count, 2)

            # Drop a new functionality node from palette & wire an existing node -> new node
            haptic_preset = next(p for p in NODE_PALETTE if p["ptype"] == "vibrate")
            new_node = card.graph_canvas.add_node_from_preset(haptic_preset, rx=0.72, ry=0.35)
            self.assertEqual(len(card.nodes), initial_count + 1)

            src_id = card.nodes[0]["id"]
            card.graph_canvas.on_output_port_tap(src_id)
            card.graph_canvas.on_input_port_tap(new_node["id"])
            self.assertIn([src_id, new_node["id"]], card.wires)

            # Save & Apply compiles verified code, forks permanent module non-destructively, writes .graph.json, and flips front
            ok = card.save_and_apply_graph(animate=False)
            self.assertTrue(ok)
            self.assertFalse(card.is_flipped)
            self.assertNotEqual(card.descriptor.id, "mod_demo")
            self.assertTrue(card.descriptor.is_scratch)

            from ui.widget_card import _graph_sidecar_path
            sidecar = _graph_sidecar_path(card.descriptor)
            self.assertIsNotNone(sidecar)
            self.assertTrue(os.path.exists(sidecar))
            saved_code = app_mgr.module_mgr.read_code(card.descriptor)
            self.assertIn("vibrate(45)", saved_code)

            card.dismiss()
            self.assertIsNone(launcher.active_widget_card)

    def test_compile_graph_to_code_injects_wired_actions(self):
        nodes = [
            {"id": "n1", "kind": "button", "label": "Fire", "endpoint": "/go", "script": 'state["last_output"] = "boom"', "color": (0, 1, 1, 1)},
            {"id": "n2", "kind": "condition", "label": "Gate", "condition": "bool(value)", "script": "pass", "color": (1, 0, 1, 1), "ui_hidden": True},
            {"id": "n3", "kind": "label", "label": "HUD", "endpoint": "/hud", "script": 'log("hud")', "color": (1, 0.5, 0, 1)},
            {"id": "n4", "kind": "ticker", "label": "Tick", "interval": 0.5, "script": 'state["ticks"] = state.get("ticks", 0) + 1', "color": (1, 0.8, 0, 1), "ui_hidden": True},
        ]
        code, is_json = compile_graph_to_code(nodes, [["n1", "n2"], ["n2", "n3"], ["n4", "n3"]], title="Wired Demo", prefer_json=False)
        self.assertFalse(is_json)
        self.assertIn("if bool(value):", code)
        self.assertIn("self.w_n3.text =", code)
        self.assertIn("Clock.schedule_interval", code)
        ok, msg = verify_module_code(code, dry_run=True)
        self.assertTrue(ok, msg)

    def test_ast_signal_graph_extraction_and_drag_to_wire(self):
        py_src = """
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.clock import Clock

class OpenHubModule(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.btn_ping = Button(text='Ping Node')
        self.btn_ping.bind(on_release=self.on_ping)
    def on_ping(self, *args):
        self.host.hardware.vibrate(30)
    def on_tick(self, dt):
        pass
    def on_resume(self):
        Clock.schedule_interval(self.on_tick, 2.0)
"""
        nodes, wires = extract_python_node_graph(py_src, source_name="PingDemo")
        labels = [n["label"] for n in nodes]
        self.assertIn("Ping Node", labels)
        self.assertIn("On Ping", labels)
        self.assertTrue(any("Clock" in l for l in labels))
        self.assertGreaterEqual(len(wires), 2)

        # Verify drag-to-wire rubber-band connects two nodes on canvas
        from ui.widget_card import NodeGraphCanvas
        canvas = NodeGraphCanvas(size=(420, 320), pos=(0, 0))
        a = canvas.add_node_from_preset(NODE_PALETTE[0], rx=0.1, ry=0.5)
        b = canvas.add_node_from_preset(next(p for p in NODE_PALETTE if p["ptype"] == "label"), rx=0.7, ry=0.5)
        canvas.reposition_nodes()
        nw_b = canvas.node_widgets[b["id"]]
        canvas.begin_wire_drag(a["id"], (0, 0))
        canvas.update_wire_drag(nw_b.center)
        self.assertEqual(canvas.hover_target_id, b["id"])
        canvas.finish_wire_drag(nw_b.center)
        self.assertIn([a["id"], b["id"]], canvas.wires)

    def test_real_stopwatch_non_overlapping_3col_and_prompt_wiring(self):
        with tempfile.TemporaryDirectory() as tmp:
            sw_dir = os.path.join(tmp, "modules", "stopwatch")
            os.makedirs(sw_dir, exist_ok=True)
            with open(os.path.join(sw_dir, "main.py"), "w", encoding="utf-8") as f:
                f.write(
                    "from kivy.uix.boxlayout import BoxLayout\n"
                    "from kivy.uix.button import Button\n"
                    "from kivy.uix.label import Label\n"
                    "from kivy.clock import Clock\n"
                    "class OpenHubModule(BoxLayout):\n"
                    "    def __init__(self, **kwargs):\n"
                    "        super().__init__(**kwargs)\n"
                    "        self.elapsed = 0.0\n"
                    "        self.lbl_time = Label(text='00:00.00')\n"
                    "        self.add_widget(self.lbl_time)\n"
                    "        b1 = Button(text='Start')\n"
                    "        b1.bind(on_release=self.on_start_btn)\n"
                    "        b2 = Button(text='Reset')\n"
                    "        b2.bind(on_release=self.on_reset_btn)\n"
                    "    def on_start_btn(self, *a):\n"
                    "        Clock.schedule_interval(self.update_time, 0.1)\n"
                    "    def on_reset_btn(self, *a):\n"
                    "        self.elapsed = 0.0\n"
                    "        self.lbl_time.text = '00:00.00'\n"
                    "    def update_time(self, dt):\n"
                    "        self.elapsed += dt\n"
                    "        self.lbl_time.text = f'{self.elapsed:.2f}'\n"
                )
            with open(os.path.join(sw_dir, "manifest.json"), "w", encoding="utf-8") as f:
                json.dump({"id": "stopwatch", "name": "Precision Stopwatch", "category": "Tools", "entrypoint": "main.py"}, f)

            mgr = ModuleManager(tmp)
            perm, _ = mgr.scan()
            stopwatch_desc = next(d for d in perm if d.id == "stopwatch")
            nodes, wires = load_node_graph(stopwatch_desc, mgr)

            # Verify handler -> display wiring exists (e.g. Update Time -> 00:00.00)
            by_id = {n["id"]: n for n in nodes}
            wire_labels = [(by_id[s]["label"], by_id[d]["label"]) for s, d in wires if s in by_id and d in by_id]
            self.assertTrue(any("00:00.00" in dst for _src, dst in wire_labels), wire_labels)

            # Verify zero vertical/horizontal node overlap on canvas
            canvas = NodeGraphCanvas(size=(520, 420), pos=(0, 0))
            canvas.set_viewport_height(420)
            canvas.set_graph(nodes, wires)
            canvas.reposition_nodes()
            boxes = list(canvas.node_widgets.values())
            for i in range(len(boxes)):
                for j in range(i + 1, len(boxes)):
                    w1, w2 = boxes[i], boxes[j]
                    overlap_x = (w1.x < w2.right) and (w2.x < w1.right)
                    overlap_y = (w1.y < w2.top) and (w2.y < w1.top)
                    self.assertFalse(overlap_x and overlap_y, f"Overlap between {w1.node_data['label']} and {w2.node_data['label']}")

            # Verify offline Prompt-to-Nodes synthesizer builds chained Condition + Action nodes
            app_mgr = _DummyAppMgr(tmp)
            sm = ScreenManager()
            launcher = LauncherScreen(app_mgr, name="launcher")
            sm.add_widget(launcher)
            try:
                card = launcher.expand_widget_card(stopwatch_desc)
                before_cnt = len(card.nodes)
                card.prompt_add_nodes("vibrate if slider > 70", use_llm=False)
                self.assertGreaterEqual(len(card.nodes), before_cnt + 3)
                labels = [n["label"] for n in card.nodes]
                self.assertTrue(any("Slider" in l for l in labels))
                self.assertTrue(any("70" in l for l in labels))
                self.assertTrue(any("Haptic" in l for l in labels))
                card.dismiss()
            finally:
                launcher.deck_controller.stop_clock()

    def test_widget_card_opens_centered_before_layout_and_on_resize(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = os.path.join(tmp, "modules", "mod_center")
            os.makedirs(mod_dir, exist_ok=True)
            with open(os.path.join(mod_dir, "main.py"), "w", encoding="utf-8") as f:
                f.write(
                    "from kivy.uix.boxlayout import BoxLayout\n"
                    "from kivy.uix.label import Label\n"
                    "class OpenHubModule(BoxLayout):\n"
                    "    def __init__(self, **kwargs):\n"
                    "        super().__init__(**kwargs)\n"
                    "        self.add_widget(Label(text='Centered'))\n"
                )
            with open(os.path.join(mod_dir, "manifest.json"), "w", encoding="utf-8") as f:
                json.dump({"id": "mod_center", "name": "Center Mod", "category": "Tools", "entrypoint": "main.py"}, f)

            app_mgr = _DummyAppMgr(tmp)
            launcher = LauncherScreen(app_mgr, name="launcher")
            launcher.size = (440, 860)
            launcher.root_float.size = (440, 860)
            launcher.root_float.pos = (0, 0)
            try:
                perm, scratch = app_mgr.module_mgr.scan()
                launcher.update_all_modules(perm, scratch)
                desc = launcher.get_descriptor("mod_center")
                src_icon = AppIconWidget(descriptor=desc, launcher_screen=launcher, is_home=True)
                src_icon.pos = (20, 40)
                src_icon.size = (120, 120)

                card = launcher.expand_widget_card(desc, source_widget=src_icon)
                tx, ty, tw, th = card._target_card_geometry()
                self.assertAlmostEqual(tx + tw * 0.5, 220.0, delta=1.5)
                self.assertAlmostEqual(ty + th * 0.5, 430.0, delta=1.5)
                self.assertIsNotNone(card._open_anim)

                # Resizing/maximizing cancels in-flight open animation & centers in 1920x1080
                launcher.root_float.size = (1920, 1080)
                launcher.root_float.do_layout()
                card.size = (1920, 1080)
                self.assertIsNone(card._open_anim)
                self.assertAlmostEqual(card.card_frame.center_x, 960.0, delta=1.5)
                self.assertAlmostEqual(card.card_frame.center_y, 540.0, delta=1.5)
                card.dismiss()
            finally:
                launcher.deck_controller.stop_clock()


if __name__ == "__main__":
    unittest.main()
