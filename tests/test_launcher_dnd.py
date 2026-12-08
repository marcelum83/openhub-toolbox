"""Tests for slot-aware Home Grid drag-and-drop reordering in LauncherScreen."""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("KIVY_NO_ARGS", "1")
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from kivy.metrics import dp
from kivy.uix.widget import Widget

from core.forge_agent import ForgeEngine
from core.home_layout import HomeLayoutManager
from core.module_manager import ModuleManager
from core.updater import UpdateManager
from ui.launcher import LauncherScreen
from ui.tactile_tile import TactileTileWidget


class _FakeAppMgr:
    def __init__(self, tmpdir):
        self.forge = ForgeEngine()
        self.module_mgr = ModuleManager(tmpdir)
        self.updater = UpdateManager(tmpdir)
        self.hardware = None

    def launch_module(self, desc):
        pass


class _FakeIcon:
    def __init__(self, mod_id, is_home=True):
        self.is_home = is_home
        self.descriptor = type("D", (), {"id": mod_id, "name": mod_id.title()})()


class _DummyTouch:
    def __init__(self, x, y):
        self.pos = (x, y)
        self.x = x
        self.y = y
        self.spos = (x, y)
        self.is_double_tap = False
        self.is_mouse_scrolling = False
        self.button = "left"
        self.grab_current = None
        self.grab_list = []
        self._stack = []
        self.ud = {}

    def push(self):
        self._stack.append((self.pos, self.x, self.y))

    def pop(self):
        if self._stack:
            self.pos, self.x, self.y = self._stack.pop()

    def apply_transform_2d(self, transform):
        self.x, self.y = transform(self.x, self.y)
        self.pos = (self.x, self.y)

    def grab(self, widget):
        self.grab_current = widget
        if widget not in self.grab_list:
            self.grab_list.append(widget)

    def ungrab(self, widget):
        if self.grab_current is widget:
            self.grab_current = None


class TestLauncherDragDrop(unittest.TestCase):
    def test_home_grid_slot_drop_and_reorder(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = _FakeAppMgr(tmpdir)
            ls = LauncherScreen(mgr, name="launcher")
            try:
                ls.size = (440, 860)
                ls.home_scroll.pos = (0, 140)
                ls.home_scroll.size = (440, 560)
                ls.layout_mgr = HomeLayoutManager(tmpdir)
                ls.layout_mgr.reorder_pinned_apps(["a", "b", "c"])

                # Populate 3 dummy children in visual order a, b, c (Kivy stores reversed)
                ls.home_grid.clear_widgets()
                w_a = Widget(pos=(10, 400), size=(82, 96))
                w_b = Widget(pos=(110, 400), size=(82, 96))
                w_c = Widget(pos=(210, 400), size=(82, 96))
                ls.home_grid.add_widget(w_a)
                ls.home_grid.add_widget(w_b)
                ls.home_grid.add_widget(w_c)

                # Drop 'a' onto slot 2 ('c') with moved_dist > dp(18) -> moves 'a' to index 2
                ls.finish_drag(_FakeIcon("a", is_home=True), (250, 440), moved_dist=dp(120))
                self.assertEqual(ls.layout_mgr.get_pinned_apps(), ["b", "c", "a"])

                # Wide desktop viewport expands responsive Home Grid columns cleanly
                ls.home_scroll.width = 1600
                self.assertGreater(ls.home_grid.cols, 4)
            finally:
                ls.deck_controller.stop_clock()

    def test_direct_drag_reorder_and_no_drawer_hijack_on_upward_drag(self):
        import json
        with tempfile.TemporaryDirectory() as tmpdir:
            for mod_id in ("t_a", "t_b", "t_c", "t_d"):
                mdir = os.path.join(tmpdir, "modules", mod_id)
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
                    json.dump({"id": mod_id, "name": mod_id.upper(), "category": "Basics", "entrypoint": "main.py"}, f)

            mgr = _FakeAppMgr(tmpdir)
            ls = LauncherScreen(mgr, name="launcher")
            try:
                ls.size = (1280, 900)
                ls.root_float.size = (1280, 900)
                ls.home_scroll.pos = (0, 58)
                ls.home_scroll.size = (1280, 790)
                ls.layout_mgr.reorder_pinned_apps(["t_a", "t_b", "t_c", "t_d"])
                perm, scratch = mgr.module_mgr.scan()
                ls.update_all_modules(perm, scratch)

                self.assertFalse(ls.home_scroll.do_scroll_y)
                w_a = ls.home_tile_widgets["t_a"]
                w_b = ls.home_tile_widgets["t_b"]
                w_c = ls.home_tile_widgets["t_c"]
                w_d = ls.home_tile_widgets["t_d"]
                self.assertIsInstance(w_a, TactileTileWidget)

                # Lay out real GridLayout geometry (2 cols x 2 rows) so tiles shift physically
                ls.home_grid.cols = 2
                ls.home_grid.pos = ls.home_scroll.pos
                ls.home_grid.width = 500
                ls.home_grid.height = 400
                ls.home_grid.do_layout()

                # Capture w_d's initial slot rect before drag reflow moves it
                d_target_center = w_d.center
                d_slot_pos = tuple(w_d.pos)

                # Drag 't_a' upward & right onto 't_d' without waiting 220ms
                t_down = _DummyTouch(w_a.center_x, w_a.center_y)
                ls.on_touch_down(t_down)
                if t_down.grab_current is not w_a:
                    w_a.on_touch_down(t_down)

                t_move = _DummyTouch(*d_target_center)
                t_move.grab_current = w_a
                w_a.on_touch_move(t_move)
                ls.on_touch_move(t_move)

                self.assertTrue(w_a.is_dragging)
                self.assertIs(ls.active_drag_source, w_a)
                self.assertFalse(ls.drawer_open)
                self.assertEqual(w_a.opacity, 0.0)
                self.assertEqual(ls._drag_gap_idx, 3)

                # Verify tiles have already reflowed around the open drop gap BEFORE release
                live_order = [c.descriptor.id for c in reversed(ls.home_grid.children)]
                self.assertEqual(live_order, ["t_b", "t_c", "t_d", "t_a"])
                self.assertEqual(tuple(round(v, 1) for v in w_a.pos), tuple(round(v, 1) for v in d_slot_pos))
                self.assertEqual(ls._drop_indicator.opacity, 1.0)
                self.assertAlmostEqual(ls._drop_indicator.x, w_a.x, delta=1.5)
                self.assertAlmostEqual(ls._drop_indicator.y, w_a.y, delta=1.5)

                t_up = _DummyTouch(*d_target_center)
                t_up.grab_current = w_a
                w_a.on_touch_up(t_up)

                self.assertIsNone(ls.active_drag_source)
                self.assertIsNone(ls._drag_gap_widget)
                self.assertEqual(w_a.opacity, 1.0)
                self.assertEqual(ls._drop_indicator.opacity, 0.0)
                self.assertEqual(ls.layout_mgr.get_pinned_apps(), ["t_b", "t_c", "t_d", "t_a"])
            finally:
                ls.deck_controller.stop_clock()

    def test_drawer_drag_opens_live_drop_gap_and_appends_in_blank_space(self):
        import json
        with tempfile.TemporaryDirectory() as tmpdir:
            for mod_id in ("t_a", "t_b", "t_c", "t_new"):
                mdir = os.path.join(tmpdir, "modules", mod_id)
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
                    json.dump({"id": mod_id, "name": mod_id.upper(), "category": "Basics", "entrypoint": "main.py"}, f)

            mgr = _FakeAppMgr(tmpdir)
            ls = LauncherScreen(mgr, name="launcher")
            try:
                ls.size = (1280, 900)
                ls.root_float.size = (1280, 900)
                ls.home_scroll.pos = (0, 58)
                ls.home_scroll.size = (1280, 790)
                ls.layout_mgr.reorder_pinned_apps(["t_a", "t_b", "t_c"])
                perm, scratch = mgr.module_mgr.scan()
                ls.update_all_modules(perm, scratch)

                ls.home_grid.cols = 6
                ls.home_grid.pos = ls.home_scroll.pos
                ls.home_grid.width = 1280
                ls.home_grid.height = 300
                ls.home_grid.do_layout()

                w_b = ls.home_tile_widgets["t_b"]
                w_c = ls.home_tile_widgets["t_c"]
                drawer_tile = next(
                    c for c in ls.drawer_grid.children if getattr(getattr(c, "descriptor", None), "id", None) == "t_new"
                )
                drawer_tile.size = (82, 96)
                drawer_tile.pos = (40, 200)

                # Start dragging drawer tile over slot 1 ('t_b') -> opens live gap between t_a and t_b
                ls.drawer_open = True
                ls.start_drag(drawer_tile, w_b.center)
                self.assertIsNotNone(ls._drawer_gap_widget)
                self.assertEqual(ls._drag_gap_idx, 1)
                self.assertEqual(ls._drop_indicator.opacity, 1.0)
                ordered_mid = list(reversed(ls.home_grid.children))
                self.assertIs(ordered_mid[1], ls._drawer_gap_widget)
                self.assertEqual(
                    [getattr(getattr(c, "descriptor", None), "id", "__GAP__") for c in ordered_mid],
                    ["t_a", "__GAP__", "t_b", "t_c"],
                )

                # Drag into the blank area past the last tile (to the right of w_c in 6-col row) -> appends at end
                blank_pos = (w_c.right + dp(260), w_c.center_y)
                ls.update_drag_ghost(blank_pos)
                self.assertEqual(ls._drag_gap_idx, 3)
                ordered_end = list(reversed(ls.home_grid.children))
                self.assertIs(ordered_end[3], ls._drawer_gap_widget)

                # Drop there -> commits t_new at index 3 and cleans up spacer widget completely
                ls.finish_drag(drawer_tile, blank_pos, moved_dist=dp(200))
                self.assertIsNone(ls._drawer_gap_widget)
                self.assertEqual(ls._drop_indicator.opacity, 0.0)
                self.assertEqual(ls.layout_mgr.get_pinned_apps(), ["t_a", "t_b", "t_c", "t_new"])
                self.assertTrue(all(isinstance(c, TactileTileWidget) for c in ls.home_grid.children))
            finally:
                ls.deck_controller.stop_clock()

    def _cell_center_in_root(self, ls, col, row):
        cx, cy, cw, ch = ls.home_grid.cell_rect(col, row)
        wx, wy = ls.home_grid.to_window(cx + cw * 0.5, cy + ch * 0.5)
        return ls.root_float.to_widget(wx, wy)

    def _setup_grid_launcher(self, tmpdir):
        import json
        for mod_id in ("t_a", "t_b", "t_c", "t_new"):
            mdir = os.path.join(tmpdir, "modules", mod_id)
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
                json.dump({"id": mod_id, "name": mod_id.upper(), "category": "Basics", "entrypoint": "main.py"}, f)

        mgr = _FakeAppMgr(tmpdir)
        ls = LauncherScreen(mgr, name="launcher")
        ls.size = (1280, 900)
        ls.root_float.size = (1280, 900)
        ls.deck_stage.pos = (0, 58)
        ls.deck_stage.size = (1280, 790)
        ls.home_scroll.pos = (0, 58)
        ls.home_scroll.size = (1280, 790)
        return mgr, ls

    def test_free_grid_placement_at_any_cell_and_custom_board_persistence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr, ls = self._setup_grid_launcher(tmpdir)
            try:
                ls.layout_mgr.reorder_pinned_apps(["t_a", "t_b", "t_c"])
                perm, scratch = mgr.module_mgr.scan()
                ls.update_all_modules(perm, scratch)

                w_a = ls.home_tile_widgets["t_a"]
                self.assertGreaterEqual(ls.home_grid.cols, 6)
                self.assertGreaterEqual(ls.home_grid.rows, 3)

                # Drag t_a onto arbitrary empty cell (3, 2) without shifting t_b (1, 0) or t_c (2, 0)
                target_3_2 = self._cell_center_in_root(ls, 3, 2)
                t_down = _DummyTouch(w_a.center_x, w_a.center_y)
                ls.on_touch_down(t_down)
                if t_down.grab_current is not w_a:
                    w_a.on_touch_down(t_down)
                t_move = _DummyTouch(*target_3_2)
                t_move.grab_current = w_a
                w_a.on_touch_move(t_move)
                self.assertEqual(ls._drag_gap_cell, (3, 2))
                t_up = _DummyTouch(*target_3_2)
                t_up.grab_current = w_a
                w_a.on_touch_up(t_up)

                pos_map = ls.layout_mgr.get_tile_positions()
                self.assertEqual(pos_map["t_a"], (3, 2))
                self.assertEqual(pos_map["t_b"], (1, 0))
                self.assertEqual(pos_map["t_c"], (2, 0))

                # Drag drawer tile t_new onto arbitrary empty cell (5, 1)
                drawer_tile = next(
                    c for c in ls.drawer_grid.children if getattr(getattr(c, "descriptor", None), "id", None) == "t_new"
                )
                target_5_1 = self._cell_center_in_root(ls, 5, 1)
                ls.drawer_open = True
                ls.start_drag(drawer_tile, target_5_1)
                ls.update_drag_ghost(target_5_1)
                self.assertEqual(ls._drag_gap_cell, (5, 1))
                ls.finish_drag(drawer_tile, target_5_1, moved_dist=dp(150))

                pos_map2 = ls.layout_mgr.get_tile_positions()
                self.assertEqual(pos_map2["t_new"], (5, 1))
                self.assertEqual(pos_map2["t_a"], (3, 2))

                # Save board & reload after Blank Board -> exact (col, row) positions preserved
                ok_s, _ = ls.deck_controller.save_board(
                    "Sparse Setup",
                    pinned_apps=ls.layout_mgr.get_pinned_apps(),
                    tile_positions=pos_map2,
                )
                self.assertTrue(ok_s)
                ls.deck_controller.load_board("blank_board", layout_mgr=ls.layout_mgr)
                ls.rebuild_home_grid()
                self.assertEqual(ls.layout_mgr.get_pinned_apps(), [])

                ok_l, _ = ls.deck_controller.load_board("custom:sparse_setup", layout_mgr=ls.layout_mgr)
                self.assertTrue(ok_l)
                ls.rebuild_home_grid()
                self.assertEqual(ls.layout_mgr.get_tile_positions(), pos_map2)
                self.assertEqual(ls.home_tile_widgets["t_a"]._grid_cell, (3, 2))
                self.assertEqual(ls.home_tile_widgets["t_new"]._grid_cell, (5, 1))
            finally:
                ls.deck_controller.stop_clock()

    def test_board_zoom_out_expands_visible_grid_and_persists_positions(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr, ls = self._setup_grid_launcher(tmpdir)
            try:
                ls.layout_mgr.set_layout_snapshot(
                    ["t_b", "t_a", "t_c"],
                    {"t_b": (0, 0), "t_a": (3, 2), "t_c": (5, 1)},
                )
                perm, scratch = mgr.module_mgr.scan()
                ls.update_all_modules(perm, scratch)

                cols_100 = ls.home_grid.cols
                rows_100 = ls.home_grid.rows
                w_c_100 = tuple(ls.home_tile_widgets["t_c"].size)

                ls.set_board_zoom(0.55)
                self.assertEqual(ls.btn_zoom_reset.text, "55%")
                self.assertGreater(ls.home_grid.cols, cols_100)
                self.assertGreater(ls.home_grid.rows, rows_100)
                self.assertEqual(ls.home_tile_widgets["t_a"]._grid_cell, (3, 2))
                self.assertEqual(ls.home_tile_widgets["t_c"]._grid_cell, (5, 1))
                self.assertLess(ls.home_tile_widgets["t_c"].width, w_c_100[0])
                self.assertAlmostEqual(ls.layout_mgr.get_zoom(), 0.55, places=2)

                ls.set_board_zoom(1.0)
                self.assertEqual(ls.btn_zoom_reset.text, "100%")
                self.assertAlmostEqual(ls.layout_mgr.get_zoom(), 1.0, places=2)
            finally:
                ls.deck_controller.stop_clock()


if __name__ == "__main__":
    unittest.main()

