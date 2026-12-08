"""
OpenHub Android-Style Home Screen & Swipe-Up App Drawer
Features:
- Android / Pixel-style customizable 4-column Home Screen grid with persistent storage
- 'At a Glance' live clock, date, and hardware sensor telemetry widget
- Fixed bottom dock with primary quick-launch shortcuts
- Swipe-up gesture + tap animated App Drawer with real-time search and category filtering
- Full Drag & Drop: long-press any app in the drawer or home screen to drag, pin, reorder, or remove
- Universal crisp icon badges (guaranteed zero missing-font tofu / square [x] boxes)
- Long-press context actions: Launch, Pin/Unpin, Edit Code, Fork, Promote, Publish, Delete
"""
import time
import datetime
from kivy.metrics import dp, sp
from kivy.uix.screenmanager import Screen
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.textinput import TextInput
from kivy.uix.popup import Popup
from kivy.uix.modalview import ModalView
from kivy.uix.widget import Widget
from kivy.graphics import Color, Rectangle, RoundedRectangle, Line
from kivy.animation import Animation
from kivy.clock import Clock
from kivy.core.window import Window

from ui.themes import ColorSystem
from ui.widget_card import WidgetCardOverlay
from ui.tactile_tile import TactileTileWidget
from ui.pcb_canvas import WireworldPCBPanel
from ui.xray_overlay import DeckXRayOverlay
from core.home_layout import HomeLayoutManager
from core.deck_controller import DeckCircuitController


from ui.modals import (
    ProgressBarWidget,
    UpdateModal,
    SettingsModal,
    CommunityHubModal,
    AppContextModal,
)

# Compatibility alias for existing callers/tests importing AppIconWidget
AppIconWidget = TactileTileWidget


class FloatingGhostIcon(Widget):
    """
    Floating tile visualizer that follows the touch/cursor during drag & drop.
    """
    def __init__(self, meta, title="", **kwargs):
        super().__init__(size_hint=(None, None), size=(dp(104), dp(82)), **kwargs)
        self.meta = meta
        self.title = title or ""
        with self.canvas:
            Color(0.14, 0.96, 1.0, 0.22)
            self.glow_rect = RoundedRectangle(
                size=(self.width + dp(10), self.height + dp(10)),
                pos=(self.x - dp(5), self.y - dp(5)),
                radius=[dp(19)],
            )
            bg = meta["bg"]
            Color(bg[0], bg[1], bg[2], 0.94)
            self.bg_rect = RoundedRectangle(size=self.size, pos=self.pos, radius=[dp(16)])
            Color(*meta["border"])
            self.border_line = Line(
                rounded_rectangle=(self.x, self.y, self.width, self.height, dp(16)),
                width=2.4,
            )

        self.lbl_badge = Label(
            text=meta.get("badge", "APP"),
            font_size="15sp",
            bold=True,
            color=meta["accent"],
            size=(self.width, dp(26)),
            pos=(self.x, self.y + dp(40)),
            halign="center",
            valign="middle",
        )
        self.lbl_badge.bind(size=self.lbl_badge.setter("text_size"))
        self.add_widget(self.lbl_badge)

        self.lbl_title = Label(
            text=self.title[:18],
            font_size="11sp",
            bold=True,
            color=(0.94, 0.97, 1.0, 1.0),
            size=(self.width - dp(10), dp(28)),
            pos=(self.x + dp(5), self.y + dp(10)),
            halign="center",
            valign="middle",
            shorten=True,
        )
        self.lbl_title.bind(size=self.lbl_title.setter("text_size"))
        self.add_widget(self.lbl_title)
        self.bind(pos=self._update_pos, size=self._update_pos)

    def _update_pos(self, *a):
        self.glow_rect.pos = (self.x - dp(5), self.y - dp(5))
        self.glow_rect.size = (self.width + dp(10), self.height + dp(10))
        self.bg_rect.pos = self.pos
        self.bg_rect.size = self.size
        self.border_line.rounded_rectangle = (self.x, self.y, self.width, self.height, dp(16))
        self.lbl_badge.size = (self.width, dp(26))
        self.lbl_badge.pos = (self.x, self.y + self.height - dp(38))
        self.lbl_title.size = (self.width - dp(10), dp(28))
        self.lbl_title.pos = (self.x + dp(5), self.y + dp(10))


class SwitchboardGridCanvas(FloatLayout):
    """Spatial free-placement grid canvas allowing tiles at arbitrary (col, row) slots with subtle bay guides."""

    def __init__(self, **kwargs):
        kwargs.setdefault("size_hint", (None, None))
        super().__init__(**kwargs)
        self.cols = 6
        self.rows = 4
        self.cell_w = dp(180)
        self.cell_h = dp(160)
        self.spacing = dp(12)
        self.pad_x = dp(14)
        self.pad_y = dp(12)
        self.highlight_slots = False
        self._relayout_dims = None
        self.bind(pos=self._on_bounds_change, size=self._on_bounds_change)

    def _on_bounds_change(self, *_args):
        self.do_layout()

    def cell_rect(self, col, row):
        x = self.x + self.pad_x + int(col) * (self.cell_w + self.spacing)
        y = self.top - self.pad_y - self.cell_h - int(row) * (self.cell_h + self.spacing)
        return (x, y, self.cell_w, self.cell_h)

    def point_to_cell(self, gx, gy):
        cols = max(1, int(self.cols or 1))
        rows = max(1, int(self.rows or 1))
        step_x = max(dp(20), self.cell_w + self.spacing)
        step_y = max(dp(20), self.cell_h + self.spacing)
        col = int((gx - (self.x + self.pad_x) + self.spacing * 0.5) // step_x)
        row = int(((self.top - self.pad_y) - gy + self.spacing * 0.5) // step_y)
        return (max(0, min(cols - 1, col)), max(0, min(rows - 1, row)))

    def redraw_grid_guides(self, *_args):
        self.canvas.before.clear()
        cols = max(1, int(self.cols or 1))
        rows = max(1, int(self.rows or 1))
        if self.width <= dp(20) or self.height <= dp(20):
            return
        rad = min(dp(12), max(dp(5), self.cell_h * 0.12))
        fill_a = 0.28 if self.highlight_slots else 0.12
        line_a = 0.44 if self.highlight_slots else 0.16
        with self.canvas.before:
            for r in range(rows):
                for c in range(cols):
                    cx, cy, cw, ch = self.cell_rect(c, r)
                    if self.highlight_slots:
                        Color(0.06, 0.16, 0.22, fill_a)
                    else:
                        Color(0.04, 0.06, 0.09, fill_a)
                    RoundedRectangle(pos=(cx, cy), size=(cw, ch), radius=[rad])
                    if self.highlight_slots:
                        Color(0.14, 0.80, 0.96, line_a)
                    else:
                        Color(0.16, 0.24, 0.34, line_a)
                    Line(rounded_rectangle=(cx, cy, cw, ch, rad), width=1.1 if self.highlight_slots else 0.9)

    def do_layout(self, *args):
        cols = max(1, int(self.cols or 1))
        placed = [c for c in self.children if hasattr(c, "_grid_cell") and c._grid_cell is not None]
        cur_dims = (cols, round(float(self.width), 1), round(float(self.height), 1))
        if self._relayout_dims != cur_dims and self.width > dp(40):
            avail_w = max(dp(120), self.width - self.pad_x * 2)
            self.cell_w = max(dp(64), (avail_w - max(0, cols - 1) * self.spacing) / cols)
            if placed and any(int(ch._grid_cell[0]) >= cols for ch in placed):
                ordered = sorted(placed, key=lambda ch: (ch._grid_cell[1], ch._grid_cell[0]))
                for idx, ch in enumerate(ordered):
                    ch._grid_cell = (idx % cols, idx // cols)
            max_row = max((int(ch._grid_cell[1]) for ch in placed), default=0)
            self.rows = max(2, max_row + 1)
            if self.height > dp(40):
                avail_h = max(dp(100), self.height - self.pad_y * 2)
                self.cell_h = max(dp(64), min(dp(220), (avail_h - max(0, self.rows - 1) * self.spacing) / self.rows))

        for ch in self.children:
            cell = getattr(ch, "_grid_cell", None)
            if cell is not None:
                cx, cy, cw, ch_h = self.cell_rect(cell[0], cell[1])
                ch.size = (cw, ch_h)
                ch.pos = (cx, cy)
        self.redraw_grid_guides()


class LauncherScreen(Screen):
    def __init__(self, app_manager, pcb_lab_mode=False, **kwargs):
        super().__init__(**kwargs)
        self.app_manager = app_manager
        self.pcb_lab_mode = bool(pcb_lab_mode)
        self.forge = app_manager.forge
        if self.pcb_lab_mode:
            self.layout_mgr = HomeLayoutManager(
                app_manager.module_mgr.root_dir,
                pinned_key="pcb_pinned_chips",
                positions_key="pcb_tile_positions",
            )
        else:
            self.layout_mgr = HomeLayoutManager(app_manager.module_mgr.root_dir)
        
        self.forge.bind(on_forge_success=self.on_forge_generated_module)
        self.forge.bind(on_forge_error=self.on_forge_error)

        self.permanent_tools = []
        self.scratch_tools = []
        self.all_descriptors = {}
        self.active_category = "ALL"
        self.drawer_open = False
        self.active_drag_source = None
        self._drag_gap_widget = None
        self._drag_gap_idx = None
        self._drag_gap_cell = None
        self._drag_orig_idx = None
        self._drag_orig_cells = {}
        self._drawer_gap_widget = None
        self.ghost_widget = None
        self.active_widget_card = None
        self.is_deck_flipped = False
        self.is_deck_flipping = False
        self.xray_enabled = False
        self.board_zoom = self.layout_mgr.get_zoom()
        self._pinch_touches = {}
        self._pinch_last_dist = None
        self.home_tile_widgets = {}

        self.deck_controller = DeckCircuitController(
            root_dir=app_manager.module_mgr.root_dir,
            hardware_bridge=app_manager.hardware,
            on_state_change=self._on_deck_state_change,
            on_sync_layout=self._sync_deck_from_layout,
        )

        self._touch_down_pos = None
        self._touch_down_time = 0

        # Root Layout: FloatLayout enables layered Home Screen + Full-coverage Drawer + Drag Overlay
        self.root_float = FloatLayout()
        with self.root_float.canvas.before:
            Color(*ColorSystem.BG_DARK)
            self.bg_rect = Rectangle(size=self.root_float.size, pos=self.root_float.pos)
        self.root_float.bind(size=self._update_bg, pos=self._update_bg)

        # ----------------------------------------------------
        # LAYER 1: HARDWARE CHASSIS (Slim Header + Tactile Matrix / PCB + Function Rail)
        # ----------------------------------------------------
        self.home_container = BoxLayout(orientation='vertical', size_hint=(1, 1), spacing=0)

        # 1A. Slim Hardware Chassis Header (Clock + Status + ACE + CA Hz + Flip Switch)
        self.top_toast_bar = BoxLayout(
            orientation='horizontal',
            size_hint_y=None,
            height=dp(48),
            padding=[dp(12), dp(5), dp(12), dp(5)],
            spacing=dp(8),
        )
        with self.top_toast_bar.canvas.before:
            Color(0.07, 0.08, 0.12, 1.0)
            self._hdr_bg = Rectangle(pos=self.top_toast_bar.pos, size=self.top_toast_bar.size)
            Color(0.16, 0.22, 0.30, 0.9)
            self._hdr_line = Line(points=[0, 0, 0, 0], width=1.1)

        def _sync_hdr(*_a):
            self._hdr_bg.pos = self.top_toast_bar.pos
            self._hdr_bg.size = self.top_toast_bar.size
            self._hdr_line.points = [self.top_toast_bar.x, self.top_toast_bar.y, self.top_toast_bar.right, self.top_toast_bar.y]

        self.top_toast_bar.bind(pos=_sync_hdr, size=_sync_hdr)

        if self.pcb_lab_mode:
            self.btn_back_apps = Button(
                text="◀ APPS",
                size_hint_x=None,
                width=dp(68),
                font_size="10sp",
                bold=True,
                background_normal="",
                background_color=(0.12, 0.16, 0.24, 1.0),
                color=ColorSystem.PRIMARY,
                always_release=True,
            )
            self.btn_back_apps.bind(on_release=lambda *_: setattr(self.manager, "current", "launcher") if self.manager else None)
            self.top_toast_bar.add_widget(self.btn_back_apps)

        self.lbl_time = Label(
            text="12:00",
            font_size="18sp",
            bold=True,
            color=ColorSystem.TEXT_PRIMARY,
            size_hint_x=None,
            width=dp(70),
            halign='left',
            valign='middle',
        )
        self.lbl_time.bind(size=self.lbl_time.setter('text_size'))
        if not self.pcb_lab_mode:
            self.top_toast_bar.add_widget(self.lbl_time)

        hdr_meta = BoxLayout(orientation='vertical', size_hint_x=1, spacing=0)
        self.lbl_date = Label(
            text="WIREWORLD PCB LAB" if self.pcb_lab_mode else "OPENHUB WORKBENCH",
            font_size="9sp",
            bold=True,
            color=ColorSystem.TEXT_MUTED,
            size_hint_y=None,
            height=dp(14),
            halign='left',
            valign='middle',
            shorten=True,
        )
        self.lbl_date.bind(size=self.lbl_date.setter('text_size'))
        hdr_meta.add_widget(self.lbl_date)

        self.lbl_toast = Label(
            text=(
                "Tap chip to pulse  |  2x-tap to expand"
                if self.pcb_lab_mode
                else "Tap app to launch  |  Hold to drag"
            ),
            font_size="10sp",
            bold=True,
            color=ColorSystem.PRIMARY,
            size_hint_y=None,
            height=dp(20),
            halign='left',
            valign='middle',
            shorten=True,
        )
        self.lbl_toast.bind(size=self.lbl_toast.setter('text_size'))
        hdr_meta.add_widget(self.lbl_toast)
        self.top_toast_bar.add_widget(hdr_meta)

        self.btn_ai_pill = Button(
            text="ACE",
            size_hint_x=None,
            width=dp(44),
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.18, 0.14, 0.30, 1.0),
            color=(0.82, 0.68, 1.0, 1.0),
            always_release=True,
        )
        self.btn_ai_pill.bind(on_release=lambda x: setattr(self.manager, 'current', 'agent'))
        if not self.pcb_lab_mode:
            self.top_toast_bar.add_widget(self.btn_ai_pill)

        self.btn_new_chip = Button(
            text="+ CHIP",
            size_hint_x=None,
            width=dp(58),
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.08, 0.28, 0.24, 1.0),
            color=(0.24, 0.98, 0.84, 1.0),
            always_release=True,
        )
        self.btn_new_chip.bind(on_release=self.prompt_new_chip)

        self.lbl_ca_badge = Label(
            text="CA 8Hz",
            font_size="10sp",
            bold=True,
            color=(0.35, 0.95, 0.72, 1.0),
            size_hint_x=None,
            width=dp(52),
            halign='right',
            valign='middle',
        )
        self.lbl_ca_badge.bind(size=self.lbl_ca_badge.setter('text_size'))

        self.btn_zoom_out = Button(
            text="-",
            size_hint_x=None,
            width=dp(24),
            font_size="12sp",
            bold=True,
            background_normal="",
            background_color=(0.11, 0.16, 0.22, 1.0),
            color=(0.74, 0.90, 1.0, 1.0),
            always_release=True,
        )
        self.btn_zoom_out.bind(on_release=lambda *_: self.adjust_board_zoom(-0.15))

        self.btn_zoom_reset = Button(
            text=f"{int(round(self.board_zoom * 100))}%",
            size_hint_x=None,
            width=dp(42),
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.10, 0.14, 0.20, 1.0),
            color=(0.82, 0.94, 1.0, 1.0),
            always_release=True,
        )
        self.btn_zoom_reset.bind(on_release=lambda *_: self.set_board_zoom(1.0))

        self.btn_zoom_in = Button(
            text="+",
            size_hint_x=None,
            width=dp(24),
            font_size="12sp",
            bold=True,
            background_normal="",
            background_color=(0.11, 0.16, 0.22, 1.0),
            color=(0.74, 0.90, 1.0, 1.0),
            always_release=True,
        )
        self.btn_zoom_in.bind(on_release=lambda *_: self.adjust_board_zoom(+0.15))

        self.btn_xray = Button(
            text="X-RAY",
            size_hint_x=None,
            width=dp(52),
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.12, 0.16, 0.22, 1.0),
            color=(0.68, 0.80, 0.90, 1.0),
            always_release=True,
        )
        self.btn_xray.bind(on_release=lambda *_: self.toggle_xray())

        self.btn_scenes = Button(
            text=self._board_badge_text(),
            size_hint_x=None,
            width=dp(94),
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.20, 0.16, 0.34, 1.0),
            color=(0.86, 0.82, 1.0, 1.0),
            shorten=True,
            always_release=True,
        )
        self.btn_scenes.bind(on_release=lambda *_: self.prompt_deck_scenes())

        self.btn_flip_deck = Button(
            text="⇄ FLIP PCB",
            size_hint_x=None,
            width=dp(84),
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.08, 0.28, 0.34, 1.0),
            color=(0.15, 0.96, 1.0, 1.0),
            always_release=True,
        )
        self.btn_flip_deck.bind(on_release=lambda *_: self.flip_deck())

        if self.pcb_lab_mode:
            # Row 1: Navigation, live CA tick badge, +CHIP, and FLIP PCB (fits 440px cleanly)
            for w in (
                self.lbl_ca_badge,
                self.btn_new_chip,
                self.btn_flip_deck,
            ):
                self.top_toast_bar.add_widget(w)
            self.home_container.add_widget(self.top_toast_bar)

            # Row 2: Slim PCB Control Sub-Bar (X-RAY, BOARD selector, Zoom, ACE)
            self.pcb_sub_bar = BoxLayout(
                orientation='horizontal',
                size_hint_y=None,
                height=dp(36),
                padding=[dp(10), dp(4), dp(10), dp(4)],
                spacing=dp(6),
            )
            with self.pcb_sub_bar.canvas.before:
                Color(0.06, 0.07, 0.10, 1.0)
                self._sub_bg = Rectangle(pos=self.pcb_sub_bar.pos, size=self.pcb_sub_bar.size)
                Color(0.14, 0.20, 0.28, 0.85)
                self._sub_line = Line(points=[0, 0, 0, 0], width=1.0)

            def _sync_sub(*_a):
                self._sub_bg.pos = self.pcb_sub_bar.pos
                self._sub_bg.size = self.pcb_sub_bar.size
                self._sub_line.points = [self.pcb_sub_bar.x, self.pcb_sub_bar.y, self.pcb_sub_bar.right, self.pcb_sub_bar.y]

            self.pcb_sub_bar.bind(pos=_sync_sub, size=_sync_sub)
            self.btn_pcb_run = Button(
                text="▶ RUN",
                size_hint_x=None,
                width=dp(58),
                font_size="10sp",
                bold=True,
                background_normal="",
                background_color=(0.10, 0.42, 0.28, 1.0),
                color=(0.35, 1.0, 0.65, 1.0),
                always_release=True,
            )
            self.btn_pcb_run.bind(on_release=lambda *_: self.toggle_pcb_clock())
            self.btn_scenes.size_hint_x = 1
            self.btn_xray.width = dp(54)
            self.btn_zoom_out.width = dp(24)
            self.btn_zoom_reset.width = dp(42)
            self.btn_zoom_in.width = dp(24)
            for w in (
                self.btn_pcb_run,
                self.btn_xray,
                self.btn_scenes,
                self.btn_zoom_out,
                self.btn_zoom_reset,
                self.btn_zoom_in,
                self.btn_ai_pill,
            ):
                self.pcb_sub_bar.add_widget(w)
            self.home_container.add_widget(self.pcb_sub_bar)
        else:
            self.btn_header_paste = Button(
                text="⊕ PASTE",
                size_hint_x=None,
                width=dp(68),
                font_size="10sp",
                bold=True,
                background_normal="",
                background_color=(0.10, 0.22, 0.32, 1.0),
                color=(0.30, 0.94, 1.0, 1.0),
                always_release=True,
            )
            self.btn_header_paste.bind(on_release=self.paste_and_run_python)
            self.top_toast_bar.add_widget(self.btn_header_paste)

            self.btn_open_pcb_lab = Button(
                text="PCB LAB",
                size_hint_x=None,
                width=dp(66),
                font_size="10sp",
                bold=True,
                background_normal="",
                background_color=(0.08, 0.28, 0.24, 1.0),
                color=(0.24, 0.98, 0.84, 1.0),
                always_release=True,
            )
            self.btn_open_pcb_lab.bind(
                on_release=lambda *_: (
                    setattr(self.manager, "current", "pcb_lab")
                    if (self.manager and self.manager.has_screen("pcb_lab"))
                    else self.flip_deck()
                )
            )
            self.top_toast_bar.add_widget(self.btn_open_pcb_lab)
            self.home_container.add_widget(self.top_toast_bar)

        # 1B. Flippable Stage: Front Tactile Switchboard <-> Back Wireworld+ Copper PCB
        self.deck_stage = FloatLayout(size_hint=(1, 1))
        self.deck_card_holder = BoxLayout(orientation='vertical', size_hint=(None, None))
        self.deck_stage.add_widget(self.deck_card_holder)

        self.home_scroll = ScrollView(do_scroll_x=False, do_scroll_y=True, effect_cls='ScrollEffect')
        self.home_grid = SwitchboardGridCanvas(size_hint=(None, None))
        self.home_scroll.bind(size=self._relayout_home_grid, width=self._relayout_home_grid)
        self.home_scroll.add_widget(self.home_grid)

        self.xray_overlay = DeckXRayOverlay(
            deck_controller=self.deck_controller,
            tile_widgets_getter=lambda: self.home_tile_widgets,
            viewport_widget=self.home_scroll,
            on_patch_modules=self._on_xray_patch_modules,
            size_hint=(None, None),
        )
        self.deck_stage.add_widget(self.xray_overlay)
        self.lbl_empty_board = Label(
            text="EMPTY BOARD\nOpen ALL APPS to drag chips here, tap +CHIP to forge one, or load a preset from BOARD.",
            halign="center",
            valign="middle",
            font_size="14sp",
            bold=True,
            color=(0.48, 0.66, 0.78, 0.78),
            size_hint=(None, None),
            opacity=0.0,
        )
        self.deck_stage.add_widget(self.lbl_empty_board)
        self.home_scroll.bind(
            scroll_x=lambda *_: self.xray_overlay.redraw(),
            scroll_y=lambda *_: self.xray_overlay.redraw(),
        )

        def _sync_deck_stage(*_args):
            if not self.is_deck_flipping:
                self.deck_card_holder.pos = self.deck_stage.pos
                self.deck_card_holder.size = self.deck_stage.size
            self.xray_overlay.pos = self.deck_stage.pos
            self.xray_overlay.size = self.deck_stage.size
            self.lbl_empty_board.pos = self.deck_stage.pos
            self.lbl_empty_board.size = self.deck_stage.size
            self.lbl_empty_board.text_size = (max(dp(180), self.deck_stage.width * 0.78), self.deck_stage.height)

        self.deck_stage.bind(pos=_sync_deck_stage, size=_sync_deck_stage)

        self.deck_pcb_panel = WireworldPCBPanel(
            engine=self.deck_controller.engine,
            on_open_module=self._open_module_from_pcb,
            on_preset=self._apply_deck_preset,
            on_open_boards=self.prompt_deck_scenes,
            on_circuit_changed=self.deck_controller.save_debounced,
            on_hz_change=self.deck_controller.set_tick_hz,
            chip_library_getter=getattr(app_manager.module_mgr, "list_pcb_chips", None),
            show_app_actions=True,
        )
        self.deck_card_holder.add_widget(self.home_scroll)
        self.home_container.add_widget(self.deck_stage)

        # 1C. Sleek Bottom Hardware Function Rail (ALL APPS + Function Keys)
        self.dock_container = BoxLayout(
            orientation='horizontal',
            size_hint_y=None,
            height=dp(58),
            padding=[dp(12), dp(6), dp(12), dp(6)],
            spacing=dp(8),
        )

        self.btn_open_drawer = Button(
            text="ALL APPS",
            font_size="11sp",
            bold=True,
            color=ColorSystem.BG_DARK,
            background_normal="",
            background_color=ColorSystem.PRIMARY,
            size_hint_x=None,
            width=dp(96),
            always_release=True,
        )
        self.btn_open_drawer.bind(on_release=lambda x: self.toggle_app_drawer(True))
        self.dock_container.add_widget(self.btn_open_drawer)

        self.dock_bar = BoxLayout(orientation='horizontal', size_hint=(1, 1), padding=[dp(4), dp(2), dp(4), dp(2)], spacing=dp(6))
        with self.dock_bar.canvas.before:
            Color(*ColorSystem.DOCK_BG)
            self.dock_bg = RoundedRectangle(size=self.dock_bar.size, pos=self.dock_bar.pos, radius=[dp(14)])
            Color(*ColorSystem.SURFACE_BORDER)
            self.dock_border = Line(rounded_rectangle=(self.dock_bar.x, self.dock_bar.y, self.dock_bar.width, self.dock_bar.height, dp(14)), width=1.1)

        def _update_dock_bg(inst, *_args):
            self.dock_bg.size = inst.size
            self.dock_bg.pos = inst.pos
            self.dock_border.rounded_rectangle = (inst.x, inst.y, inst.width, inst.height, dp(14))

        self.dock_bar.bind(size=_update_dock_bg, pos=_update_dock_bg)
        self.dock_container.add_widget(self.dock_bar)
        self.home_container.add_widget(self.dock_container)
        
        self.root_float.add_widget(self.home_container)

        # Non-interactive Home recessed "DROP HERE" gap indicator (visible during drag)
        self._drop_indicator = Widget(size_hint=(None, None), size=(dp(100), dp(100)), opacity=0)
        with self._drop_indicator.canvas:
            Color(0.03, 0.07, 0.11, 0.88)
            self._drop_ind_fill = RoundedRectangle(
                pos=self._drop_indicator.pos,
                size=self._drop_indicator.size,
                radius=[dp(14)],
            )
            Color(0.14, 0.94, 1.0, 0.24)
            self._drop_ind_glow = Line(
                rounded_rectangle=(
                    self._drop_indicator.x,
                    self._drop_indicator.y,
                    self._drop_indicator.width,
                    self._drop_indicator.height,
                    dp(14),
                ),
                width=4.0,
            )
            Color(0.24, 0.98, 1.0, 0.96)
            self._drop_ind_line = Line(
                rounded_rectangle=(
                    self._drop_indicator.x,
                    self._drop_indicator.y,
                    self._drop_indicator.width,
                    self._drop_indicator.height,
                    dp(14),
                ),
                width=2.2,
            )

        self._drop_ind_label = Label(
            text="DROP HERE",
            font_size="11sp",
            bold=True,
            color=(0.30, 0.96, 1.0, 0.90),
            size=self._drop_indicator.size,
            pos=self._drop_indicator.pos,
            halign="center",
            valign="middle",
        )
        self._drop_ind_label.bind(size=self._drop_ind_label.setter("text_size"))
        self._drop_indicator.add_widget(self._drop_ind_label)

        def _sync_drop_ind(*_a):
            self._drop_ind_fill.pos = self._drop_indicator.pos
            self._drop_ind_fill.size = self._drop_indicator.size
            rr = (
                self._drop_indicator.x,
                self._drop_indicator.y,
                self._drop_indicator.width,
                self._drop_indicator.height,
                dp(14),
            )
            self._drop_ind_glow.rounded_rectangle = rr
            self._drop_ind_line.rounded_rectangle = rr
            self._drop_ind_label.pos = self._drop_indicator.pos
            self._drop_ind_label.size = self._drop_indicator.size

        self._drop_indicator.bind(pos=_sync_drop_ind, size=_sync_drop_ind)
        self.root_float.add_widget(self._drop_indicator)

        # ----------------------------------------------------
        # LAYER 2: TOP REMOVE / DROP ZONE (Visible during Drag)
        # ----------------------------------------------------
        self.remove_drop_zone = BoxLayout(orientation='horizontal', size_hint=(1, None), height=dp(64), pos_hint={'top': 1}, padding=dp(10), opacity=0)
        with self.remove_drop_zone.canvas.before:
            Color(0.85, 0.20, 0.20, 0.95)
            self.remove_bg = RoundedRectangle(size=self.remove_drop_zone.size, pos=self.remove_drop_zone.pos, radius=[dp(0), dp(0), dp(18), dp(18)])
        self.remove_drop_zone.bind(size=lambda inst, v: setattr(self.remove_bg, 'size', inst.size) or setattr(self.remove_bg, 'pos', inst.pos))
        
        self.lbl_remove_text = Label(text="[X] DROP HERE TO REMOVE FROM HOME", font_size="14sp", bold=True, color=(1, 1, 1, 1), halign='center')
        self.remove_drop_zone.add_widget(self.lbl_remove_text)
        self.root_float.add_widget(self.remove_drop_zone)

        # ----------------------------------------------------
        # LAYER 3: APP DRAWER OVERLAY (Full Solid Slide-up Screen)
        # ----------------------------------------------------
        self.drawer_overlay = BoxLayout(
            orientation='vertical',
            size_hint=(1, 1),
            pos_hint={'x': 0, 'y': -1.05},
            padding=[dp(12), dp(8), dp(12), dp(12)],
            spacing=dp(8),
            opacity=0.0,
            disabled=True,
        )
        with self.drawer_overlay.canvas.before:
            Color(0.07, 0.07, 0.11, 1.0)
            self.drawer_bg = Rectangle(size=self.drawer_overlay.size, pos=self.drawer_overlay.pos)
            Color(*ColorSystem.PRIMARY)
            self.drawer_border = Line(points=[self.drawer_overlay.x, self.drawer_overlay.top, self.drawer_overlay.right, self.drawer_overlay.top], width=2.0)

        def _update_drawer_bg(inst, *args):
            self.drawer_bg.size = inst.size
            self.drawer_bg.pos = inst.pos
            self.drawer_border.points = [inst.x, inst.top, inst.right, inst.top]
            if hasattr(self, 'forge_pill') and hasattr(self, 'fp_bg'):
                self.fp_bg.size = self.forge_pill.size
                self.fp_bg.pos = self.forge_pill.pos
                self.fp_bdr.rounded_rectangle = (self.forge_pill.x, self.forge_pill.y, self.forge_pill.width, self.forge_pill.height, dp(12))
            if hasattr(self, 'drawer_scroll') and hasattr(self, 'drawer_scroll_bg'):
                self.drawer_scroll_bg.size = self.drawer_scroll.size
                self.drawer_scroll_bg.pos = self.drawer_scroll.pos
                self.drawer_scroll_bdr.rounded_rectangle = (self.drawer_scroll.x, self.drawer_scroll.y, self.drawer_scroll.width, self.drawer_scroll.height, dp(14))

        self.drawer_overlay.bind(size=_update_drawer_bg, pos=_update_drawer_bg)

        # Intercept touch events on the drawer when open to prevent fall-through to home screen
        orig_drawer_touch_down = self.drawer_overlay.on_touch_down
        def _drawer_on_touch_down(touch):
            if self.drawer_open and self.drawer_overlay.collide_point(*touch.pos):
                if orig_drawer_touch_down(touch):
                    return True
                return True
            return orig_drawer_touch_down(touch)
        self.drawer_overlay.on_touch_down = _drawer_on_touch_down

        # Top Header: Close Button Bar
        drawer_head = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(38), spacing=dp(8))
        btn_close_drawer = Button(
            text="▼ BACK TO HOME SCREEN",
            font_size="13sp",
            bold=True,
            color=ColorSystem.PRIMARY,
            background_normal="",
            background_color=ColorSystem.SURFACE_HOVER,
            size_hint=(1, 1),
            always_release=True
        )
        btn_close_drawer.bind(on_release=lambda x: self.toggle_app_drawer(False))
        drawer_head.add_widget(btn_close_drawer)
        
        btn_close_x = Button(
            text="✕",
            font_size="16sp",
            bold=True,
            color=ColorSystem.TEXT_PRIMARY,
            background_normal="",
            background_color=ColorSystem.SURFACE,
            size_hint_x=None,
            width=dp(44),
            always_release=True
        )
        btn_close_x.bind(on_release=lambda x: self.toggle_app_drawer(False))
        drawer_head.add_widget(btn_close_x)
        self.drawer_overlay.add_widget(drawer_head)

        # Search Bar
        search_box = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(46), spacing=dp(8))
        self.txt_search = TextInput(
            hint_text='Search all apps and tools...',
            multiline=False,
            font_size="15sp",
            background_color=ColorSystem.SURFACE,
            foreground_color=ColorSystem.TEXT_PRIMARY,
            hint_text_color=ColorSystem.TEXT_HINT,
            cursor_color=ColorSystem.PRIMARY,
            padding=[dp(12), dp(12), dp(12), dp(12)]
        )
        self.txt_search.bind(text=self.on_search_query_change)
        search_box.add_widget(self.txt_search)

        btn_clear_search = Button(
            text="✕",
            size_hint_x=None,
            width=dp(42),
            background_normal="",
            background_color=ColorSystem.SURFACE_HOVER,
            color=ColorSystem.TEXT_MUTED,
            font_size="14sp",
            always_release=True
        )
        btn_clear_search.bind(on_release=lambda x: setattr(self.txt_search, 'text', ''))
        search_box.add_widget(btn_clear_search)
        self.drawer_overlay.add_widget(search_box)

        # Category Chips
        self.cat_chips_box = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(38), spacing=dp(5))
        self.categories = (
            ["ALL", "BASICS", "LOGIC", "COUNTERS", "MACHINES", "I/O", "APPS"]
            if self.pcb_lab_mode
            else ["ALL", "TOOLS", "FIELD", "APPS", "SCRATCH", "HUB"]
        )
        self.cat_chip_btns = {}
        for cat in self.categories:
            b = Button(
                text=cat,
                background_normal="",
                background_color=ColorSystem.PRIMARY if cat == "ALL" else ColorSystem.SURFACE,
                color=ColorSystem.BG_DARK if cat == "ALL" else ColorSystem.TEXT_MUTED,
                bold=True,
                font_size="10sp",
                size_hint_y=None,
                height=dp(34),
                always_release=True
            )
            b.bind(on_release=lambda inst, c=cat: self.set_drawer_category(c))
            self.cat_chip_btns[cat] = b
            self.cat_chips_box.add_widget(b)
        self.drawer_overlay.add_widget(self.cat_chips_box)

        # Fast AI Creator Box inside Drawer
        self.forge_pill = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(44), padding=[dp(8), dp(4), dp(8), dp(4)], spacing=dp(6))
        with self.forge_pill.canvas.before:
            Color(0.12, 0.10, 0.18, 1.0)
            self.fp_bg = RoundedRectangle(size=self.forge_pill.size, pos=self.forge_pill.pos, radius=[dp(12)])
            Color(0.54, 0.36, 0.96, 0.7)
            self.fp_bdr = Line(rounded_rectangle=(self.forge_pill.x, self.forge_pill.y, self.forge_pill.width, self.forge_pill.height, dp(12)), width=1.0)
        def _update_forge_pill(inst, *_args):
            self.fp_bg.size = inst.size
            self.fp_bg.pos = inst.pos
            self.fp_bdr.rounded_rectangle = (inst.x, inst.y, inst.width, inst.height, dp(12))
        self.forge_pill.bind(size=_update_forge_pill, pos=_update_forge_pill)
        
        self.txt_create_quick = TextInput(
            hint_text=(
                'Forge PCB Chip: e.g. "clap torch", "D6 tone on 6"...'
                if self.pcb_lab_mode
                else 'Forge Python App: e.g. "solar angle calc", "battery timer"...'
            ),
            multiline=False,
            font_size="13sp",
            background_color=(0, 0, 0, 0),
            foreground_color=ColorSystem.TEXT_PRIMARY,
            hint_text_color=ColorSystem.TEXT_HINT,
            cursor_color=ColorSystem.SECONDARY,
            padding=[dp(6), dp(8), dp(6), dp(8)]
        )
        self.txt_create_quick.bind(on_text_validate=self.on_quick_create_submit)
        self.forge_pill.add_widget(self.txt_create_quick)

        self.btn_quick_create = Button(
            text="FORGE PCB" if self.pcb_lab_mode else "FORGE PY",
            size_hint_x=None,
            width=dp(80),
            background_normal="",
            background_color=ColorSystem.SECONDARY,
            color=(1, 1, 1, 1),
            bold=True,
            font_size="11sp",
            always_release=True
        )
        self.btn_quick_create.bind(on_release=self.on_quick_create_submit)
        self.forge_pill.add_widget(self.btn_quick_create)

        if not self.pcb_lab_mode:
            self.btn_paste_py = Button(
                text="PASTE",
                size_hint_x=None,
                width=dp(52),
                background_normal="",
                background_color=(0.18, 0.16, 0.34, 1.0),
                color=(0.82, 0.72, 1.0, 1.0),
                bold=True,
                font_size="10sp",
                always_release=True,
            )
            self.btn_paste_py.bind(on_release=self.paste_and_run_python)
            self.forge_pill.add_widget(self.btn_paste_py)

        self.btn_import_py = Button(
            text="+ PY",
            size_hint_x=None,
            width=dp(44),
            background_normal="",
            background_color=(0.08, 0.28, 0.34, 1.0),
            color=(0.24, 0.96, 1.0, 1.0),
            bold=True,
            font_size="11sp",
            always_release=True
        )
        self.btn_import_py.bind(on_release=self.prompt_import_python)
        self.forge_pill.add_widget(self.btn_import_py)
        self.drawer_overlay.add_widget(self.forge_pill)

        # Drawer 4-Column Grid of All Modules
        self.drawer_scroll = ScrollView(do_scroll_x=False, do_scroll_y=True, effect_cls='ScrollEffect')
        with self.drawer_scroll.canvas.before:
            Color(0.10, 0.10, 0.15, 1.0)
            self.drawer_scroll_bg = RoundedRectangle(size=self.drawer_scroll.size, pos=self.drawer_scroll.pos, radius=[dp(14)])
            Color(*ColorSystem.SURFACE_BORDER)
            self.drawer_scroll_bdr = Line(rounded_rectangle=(self.drawer_scroll.x, self.drawer_scroll.y, self.drawer_scroll.width, self.drawer_scroll.height, dp(14)), width=1.0)

        def _update_drawer_scroll_bg(inst, *args):
            self.drawer_scroll_bg.size = inst.size
            self.drawer_scroll_bg.pos = inst.pos
            self.drawer_scroll_bdr.rounded_rectangle = (inst.x, inst.y, inst.width, inst.height, dp(14))
            if hasattr(self, 'drawer_grid'):
                self.drawer_grid.cols = max(4, int((inst.width - dp(16)) // dp(92)))

        self.drawer_scroll.bind(size=_update_drawer_scroll_bg, pos=_update_drawer_scroll_bg)
        self.drawer_grid = GridLayout(cols=4, spacing=dp(10), padding=[dp(6), dp(8), dp(6), dp(8)], size_hint_y=None)
        self.drawer_grid.bind(minimum_height=self.drawer_grid.setter('height'))
        self.drawer_scroll.add_widget(self.drawer_grid)
        self.drawer_overlay.add_widget(self.drawer_scroll)

        self.root_float.add_widget(self.drawer_overlay)
        self.add_widget(self.root_float)

        Clock.schedule_interval(self._tick_clock, 1.0)
        self._tick_clock(0)
        self.rebuild_dock()
        try:
            Window.bind(on_drop_file=self._on_window_drop_file)
        except Exception:
            pass

    def toggle_pcb_clock(self, running=None):
        """Start or stop the Wireworld PCB simulation clock explicitly."""
        dc = getattr(self, "deck_controller", None)
        if not dc:
            return
        is_running = getattr(dc, "_clock_ev", None) is not None
        want_run = (not is_running) if running is None else bool(running)
        if want_run:
            dc.start_clock()
            if hasattr(self, "btn_pcb_run"):
                self.btn_pcb_run.text = "■ STOP"
                self.btn_pcb_run.background_color = (0.52, 0.16, 0.16, 1.0)
                self.btn_pcb_run.color = (1.0, 0.72, 0.72, 1.0)
            self.show_toast("PCB clock RUNNING")
        else:
            dc.stop_clock()
            if hasattr(self, "btn_pcb_run"):
                self.btn_pcb_run.text = "▶ RUN"
                self.btn_pcb_run.background_color = (0.10, 0.42, 0.28, 1.0)
                self.btn_pcb_run.color = (0.35, 1.0, 0.65, 1.0)
            if self.app_manager and getattr(self.app_manager, "hardware", None):
                try:
                    self.app_manager.hardware.set_torch(False)
                except Exception:
                    pass
            self.show_toast("PCB clock PAUSED (quiet)")

    def _update_bg(self, inst, val):
        self.bg_rect.pos = inst.pos
        self.bg_rect.size = inst.size

    def _tick_clock(self, dt):
        now = datetime.datetime.now()
        self.lbl_time.text = now.strftime("%H:%M")
        self.lbl_date.text = now.strftime("%A, %B %d")

    def show_toast(self, message):
        self.lbl_toast.text = message

    # ----------------------------------------------------
    # TOUCH & GESTURE ENGINE (Pinch/Wheel Zoom + Swipe Drawer)
    # ----------------------------------------------------
    def _touch_in_deck_stage(self, touch_pos):
        ds = getattr(self, "deck_stage", None)
        if ds is None:
            return False
        if self.parent is not None and ds.parent is not None:
            try:
                wx, wy = self.to_window(*touch_pos)
                dx, dy = ds.to_widget(wx, wy)
                return ds.collide_point(dx, dy)
            except Exception:
                pass
        return ds.collide_point(*touch_pos)

    def on_touch_down(self, touch):
        self._touch_down_pos = touch.pos
        self._touch_down_time = time.time()

        can_board_gesture = (
            not self.drawer_open
            and not self.is_deck_flipped
            and self.active_widget_card is None
            and self.active_drag_source is None
            and getattr(self.xray_overlay, "_drag_src_id", None) is None
            and self._touch_in_deck_stage(touch.pos)
        )
        if can_board_gesture and getattr(touch, "is_mouse_scrolling", False):
            mods = getattr(Window, "modifiers", ()) or ()
            if (not self.home_scroll.do_scroll_y) or ("ctrl" in mods):
                delta = 0.10 if touch.button == "scrolldown" else (-0.10 if touch.button == "scrollup" else 0.0)
                if delta:
                    self.adjust_board_zoom(delta)
                    return True

        t_uid = getattr(touch, "uid", None)
        if can_board_gesture and not getattr(touch, "is_mouse_scrolling", False) and t_uid is not None:
            self._pinch_touches[t_uid] = tuple(touch.pos)
            if len(self._pinch_touches) == 2:
                pts = list(self._pinch_touches.values())[:2]
                self._pinch_last_dist = ((pts[0][0] - pts[1][0]) ** 2 + (pts[0][1] - pts[1][1]) ** 2) ** 0.5
                for tw in self.home_tile_widgets.values():
                    if hasattr(tw, "_cancel_long_press"):
                        tw._cancel_long_press()
                self._touch_down_pos = None
                return True

        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        t_uid = getattr(touch, "uid", None)
        if t_uid is not None and t_uid in self._pinch_touches:
            self._pinch_touches[t_uid] = tuple(touch.pos)
            if len(self._pinch_touches) >= 2 and self.active_drag_source is None:
                pts = list(self._pinch_touches.values())[:2]
                d_now = ((pts[0][0] - pts[1][0]) ** 2 + (pts[0][1] - pts[1][1]) ** 2) ** 0.5
                d_prev = self._pinch_last_dist or d_now
                if d_prev > dp(12) and d_now > dp(12):
                    self.set_board_zoom(self.board_zoom * (d_now / d_prev), persist=False)
                self._pinch_last_dist = d_now
                return True

        if self._touch_down_pos:
            dy = touch.pos[1] - self._touch_down_pos[1]

            # Swipe Up to open drawer (restricted to bottom dock edge; disabled during drags or while flipped/expanded)
            if (
                not self.drawer_open
                and not self.is_deck_flipped
                and self.active_drag_source is None
                and self.active_widget_card is None
                and getattr(self.xray_overlay, "_drag_src_id", None) is None
                and dy > dp(40)
                and self._touch_down_pos[1] < self.y + dp(96)
            ):
                self._touch_down_pos = None
                self.toggle_app_drawer(True)
                return True

            # Swipe Down to close drawer (when near top of drawer)
            if (
                self.drawer_open
                and self.active_drag_source is None
                and dy < -dp(40)
                and self._touch_down_pos[1] > self.height * 0.65
            ):
                self._touch_down_pos = None
                self.toggle_app_drawer(False)
                return True

        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        t_uid = getattr(touch, "uid", None)
        if t_uid is not None and t_uid in self._pinch_touches:
            self._pinch_touches.pop(t_uid, None)
            if len(self._pinch_touches) < 2 and self._pinch_last_dist is not None:
                self._pinch_last_dist = None
                self.set_board_zoom(self.board_zoom, persist=True)
                return True
        return super().on_touch_up(touch)

    def toggle_app_drawer(self, open_drawer):
        self.drawer_open = open_drawer
        Animation.cancel_all(self.drawer_overlay)
        if open_drawer:
            self.drawer_overlay.disabled = False
            self.drawer_overlay.opacity = 1.0
        target_y = 0.0 if open_drawer else -1.05
        anim = Animation(pos_hint={'x': 0, 'y': target_y}, duration=0.20, t='out_cubic')

        def _sync_drawer_pos(*args):
            self.drawer_bg.size = self.drawer_overlay.size
            self.drawer_bg.pos = self.drawer_overlay.pos
            self.drawer_border.points = [self.drawer_overlay.x, self.drawer_overlay.top, self.drawer_overlay.right, self.drawer_overlay.top]
            if hasattr(self, 'fp_bg'):
                self.fp_bg.size = self.forge_pill.size
                self.fp_bg.pos = self.forge_pill.pos
                self.fp_bdr.rounded_rectangle = (self.forge_pill.x, self.forge_pill.y, self.forge_pill.width, self.forge_pill.height, dp(12))
            if hasattr(self, 'drawer_scroll_bg'):
                self.drawer_scroll_bg.size = self.drawer_scroll.size
                self.drawer_scroll_bg.pos = self.drawer_scroll.pos
                self.drawer_scroll_bdr.rounded_rectangle = (self.drawer_scroll.x, self.drawer_scroll.y, self.drawer_scroll.width, self.drawer_scroll.height, dp(14))

        def _on_complete(*args):
            _sync_drawer_pos()
            Clock.schedule_once(_sync_drawer_pos, 0)
            self.home_container.opacity = 0.0 if self.drawer_open else 1.0
            if not self.drawer_open:
                self.drawer_overlay.opacity = 0.0
                self.drawer_overlay.disabled = True

        if not open_drawer:
            self.home_container.opacity = 1.0

        anim.bind(on_progress=_sync_drawer_pos, on_complete=_on_complete)
        anim.start(self.drawer_overlay)
        if open_drawer and self.app_manager.hardware:
            self.app_manager.hardware.vibrate(25)

    def set_drawer_category(self, category):
        if category == "HUB":
            CommunityHubModal(self.app_manager).open()
            return

        self.active_category = category
        for cat, btn in self.cat_chip_btns.items():
            if cat == category:
                btn.background_color = ColorSystem.PRIMARY
                btn.color = ColorSystem.BG_DARK
            else:
                btn.background_color = ColorSystem.SURFACE
                btn.color = ColorSystem.TEXT_MUTED
        self.rebuild_drawer_grid()

    def on_search_query_change(self, inst, text):
        self.rebuild_drawer_grid(query=text.strip().lower())

    def update_all_modules(self, permanent, scratch):
        self.permanent_tools = permanent
        self.scratch_tools = scratch
        
        self.all_descriptors = {}
        for d in permanent:
            self.all_descriptors[d.id] = d
        for d in scratch:
            self.all_descriptors[d.id] = d

        self.rebuild_home_grid()
        self.rebuild_drawer_grid()
        self.rebuild_dock()
        if hasattr(self, "deck_pcb_panel"):
            self.deck_pcb_panel.rebuild_palette()

    def get_descriptor(self, mod_id):
        """Resolves descriptor by exact id, lowercase slug, alias, or directory name."""
        if not mod_id:
            return None
        if mod_id in self.all_descriptors:
            return self.all_descriptors[mod_id]
        
        m_low = mod_id.lower().replace("-", "_")
        for k, v in self.all_descriptors.items():
            if k.lower().replace("-", "_") == m_low:
                return v
        
        aliases = {
            "level": "spirit_level",
            "converter": "unit_converter",
            "decibel": "decibel_meter",
            "remote": "nexus_remote",
            "light": "flashlight",
            "tuner": "pitch_tuner",
        }
        target_alias = aliases.get(m_low)
        if target_alias and target_alias in self.all_descriptors:
            return self.all_descriptors[target_alias]
            
        for d in self.permanent_tools + self.scratch_tools:
            dir_name = d.entrypoint.split('/')[-2] if '/' in d.entrypoint else ''
            if dir_name == m_low:
                return d
            if m_low in d.name.lower():
                return d
        return None

    def rebuild_dock(self):
        self.dock_bar.clear_widgets()
        dock_items = self.layout_mgr.layout_data.get("dock_apps", [])

        for item in dock_items:
            i_type = item.get("type", "system")
            i_id = item.get("id")

            if i_type == "module":
                desc = self.get_descriptor(i_id)
                if desc:
                    icon_w = AppIconWidget(descriptor=desc, launcher_screen=self, is_home=True, compact_dock=True)
                else:
                    icon_w = AppIconWidget(system_shortcut=item, launcher_screen=self, is_home=True, compact_dock=True)
            else:
                icon_w = AppIconWidget(system_shortcut=item, launcher_screen=self, is_home=True, compact_dock=True)

            self.dock_bar.add_widget(icon_w)

    def set_board_zoom(self, zoom, persist=True):
        z = max(0.45, min(1.35, float(zoom)))
        if persist and hasattr(self, "layout_mgr"):
            z = self.layout_mgr.set_zoom(z)
        else:
            z = round(z, 2)
        self.board_zoom = z
        if hasattr(self, "btn_zoom_reset"):
            self.btn_zoom_reset.text = f"{int(round(z * 100))}%"
        self._relayout_home_grid()
        if hasattr(self, "xray_overlay"):
            Clock.schedule_once(lambda _dt: self.xray_overlay.redraw(), 0)
        return z

    def adjust_board_zoom(self, delta):
        z = self.set_board_zoom(self.board_zoom + delta, persist=True)
        self.show_toast(f"Board zoom: {int(round(z * 100))}%")
        return z

    def _calc_grid_metrics(self, placed_cells=()):
        scroll_w = float(self.home_scroll.width or self.width or dp(440))
        scroll_h = float(self.home_scroll.height or max(dp(360), (self.height or dp(860)) - dp(120)))
        pad_x = dp(14)
        pad_y = dp(12)
        base_spacing = dp(12)
        avail_w = max(dp(200), scroll_w - pad_x * 2)
        avail_h = max(dp(200), scroll_h - pad_y * 2)

        if avail_w < dp(500):
            base_cols = 3
        elif avail_w < dp(840):
            base_cols = 4
        elif avail_w < dp(1220):
            base_cols = 5
        else:
            base_cols = 6

        base_w = max(dp(92), (avail_w - (base_cols - 1) * base_spacing) / base_cols)
        n_tiles = max(len(placed_cells), len(self.home_tile_widgets), 1)
        est_rows = max(1, (n_tiles + base_cols - 1) // base_cols)
        if base_cols <= 3:
            base_h = max(dp(120), min(dp(156), base_w * 1.04))
        else:
            base_vis_rows = max(2, min(est_rows, 3 if avail_h < dp(640) else 4))
            target_h = (avail_h - (base_vis_rows - 1) * base_spacing) / base_vis_rows
            base_h = max(dp(135), min(dp(220), target_h))

        z = max(0.45, min(1.35, float(getattr(self, "board_zoom", 1.0) or 1.0)))
        spacing = max(dp(6), base_spacing * z)
        cell_w = max(dp(68), base_w * z)
        cell_h = max(dp(68), base_h * z)

        vis_cols = max(3, int((avail_w + spacing) // (cell_w + spacing)))
        vis_rows = max(3, int((avail_h + spacing) // (cell_h + spacing)))
        max_c = max((int(c) for c, _r in placed_cells), default=0)
        max_r = max((int(r) for _c, r in placed_cells), default=0)
        cols = max(vis_cols, max_c + 1)
        rows = max(vis_rows, max_r + 1)
        return cols, rows, cell_w, cell_h, spacing, pad_x, pad_y, scroll_w, scroll_h

    def _relayout_home_grid(self, *_args):
        placed_cells = [
            tuple(c._grid_cell)
            for c in self.home_grid.children
            if hasattr(c, "_grid_cell") and c._grid_cell is not None
        ]
        cols, rows, cell_w, cell_h, spacing, pad_x, pad_y, scroll_w, scroll_h = self._calc_grid_metrics(placed_cells)

        content_w = pad_x * 2 + cols * cell_w + max(0, cols - 1) * spacing
        content_h = pad_y * 2 + rows * cell_h + max(0, rows - 1) * spacing
        grid_w = max(scroll_w, content_w)
        grid_h = max(scroll_h, content_h)

        self.home_grid.cols = cols
        self.home_grid.rows = rows
        self.home_grid.cell_w = cell_w
        self.home_grid.cell_h = cell_h
        self.home_grid.spacing = spacing
        self.home_grid.pad_x = pad_x
        self.home_grid.pad_y = pad_y
        self.home_grid._relayout_dims = (cols, round(float(grid_w), 1), round(float(grid_h), 1))
        self.home_grid.size = (grid_w, grid_h)
        self.home_grid.do_layout()

        needs_scroll_x = content_w > scroll_w + dp(4)
        needs_scroll_y = content_h > scroll_h + dp(4)
        self.home_scroll.do_scroll_x = needs_scroll_x
        self.home_scroll.do_scroll_y = needs_scroll_y
        if not needs_scroll_x:
            self.home_scroll.scroll_x = 0.0
        if not needs_scroll_y:
            self.home_scroll.scroll_y = 1.0
        if getattr(self, "xray_enabled", False) and hasattr(self, "xray_overlay"):
            Clock.schedule_once(lambda _dt: self.xray_overlay.redraw(), 0)

    def toggle_xray(self, enabled=None):
        """Toggle Front-Deck copper & electron X-Ray overlay with live OUT->IN cable patching."""
        target = (not self.xray_enabled) if enabled is None else bool(enabled)
        self.xray_enabled = target
        if target:
            self.btn_xray.background_color = (0.10, 0.34, 0.30, 1.0)
            self.btn_xray.color = (0.24, 0.98, 0.88, 1.0)
            self.show_toast("X-RAY ON  |  Drag gold OUT tab -> cyan IN tab to patch cables")
        else:
            self.btn_xray.background_color = (0.12, 0.16, 0.22, 1.0)
            self.btn_xray.color = (0.68, 0.80, 0.90, 1.0)
            self.show_toast("X-RAY OFF")
        for tw in self.home_tile_widgets.values():
            if hasattr(tw, "set_xray_mode"):
                tw.set_xray_mode(target)
        if hasattr(self, "xray_overlay"):
            self.xray_overlay.set_visible_override(not self.is_deck_flipped)
            self.xray_overlay.set_enabled(target)
        return target

    def _on_xray_patch_modules(self, src_mod_id, dst_mod_id, dst_pin="IN"):
        ok, msg = self.deck_controller.patch_modules(src_mod_id, dst_mod_id, dst_pin=dst_pin)
        self.show_toast(msg)
        if ok and self.app_manager and self.app_manager.hardware:
            try:
                self.app_manager.hardware.vibrate(22)
            except Exception:
                pass
        if hasattr(self, "xray_overlay"):
            self.xray_overlay._bus_cache_key = None
            self.xray_overlay.redraw()
        if hasattr(self, "deck_pcb_panel"):
            self.deck_pcb_panel.canvas_view.redraw()
        return ok

    def _update_empty_board_hint(self):
        if hasattr(self, "lbl_empty_board"):
            show = bool(
                not self.home_tile_widgets
                and not self.is_deck_flipped
                and self.active_drag_source is None
            )
            self.lbl_empty_board.opacity = 1.0 if show else 0.0

    def _sync_deck_from_layout(self):
        pinned_ids = self.layout_mgr.get_pinned_apps()
        pinned_descs = []
        for mod_id in pinned_ids:
            desc = self.get_descriptor(mod_id)
            if desc:
                pinned_descs.append(desc)
        # Place/reorder locked app ICs cleanly (or wipe all app ICs when pinned_descs == [])
        for tid in list(self.deck_controller.engine.tiles.keys()):
            tile = self.deck_controller.engine.tiles[tid]
            if tile.kind == "module" and tid.startswith("app:"):
                self.deck_controller.engine.remove_tile(tid, force=True)
        self.deck_controller.sync_pinned_apps(pinned_descs)

    def rebuild_home_grid(self):
        self._cleanup_drag_gap()
        self.home_grid.clear_widgets()
        self.home_tile_widgets = {}
        pinned_ids = self.layout_mgr.get_pinned_apps()
        pinned_descs = []

        for mod_id in pinned_ids:
            desc = self.get_descriptor(mod_id)
            if desc:
                pinned_descs.append(desc)

        # Preserve intentionally empty boards (pinned_ids == []); only fall back if saved IDs are all missing
        if pinned_ids and not pinned_descs and self.permanent_tools:
            pinned_descs = list(self.permanent_tools)

        self.deck_controller.sync_pinned_apps(pinned_descs)

        pos_map = self.layout_mgr.get_tile_positions()
        init_cols = self._calc_grid_metrics(list(pos_map.values()))[0]
        used_cells = set()
        for desc in pinned_descs:
            if desc.id in pos_map and pos_map[desc.id] not in used_cells:
                used_cells.add(pos_map[desc.id])

        assigned = []
        for desc in pinned_descs:
            cell = pos_map.get(desc.id)
            if cell is None or cell in [c for c, _ in assigned]:
                cell = self.layout_mgr._next_free_cell(used_cells, cols=init_cols)
                used_cells.add(cell)
            assigned.append((cell, desc))

        assigned.sort(key=lambda item: (item[0][1], item[0][0]))

        for cell, desc in assigned:
            t_state = self.deck_controller.get_tile_visual_state(desc.id)
            tile_w = AppIconWidget(
                descriptor=desc,
                launcher_screen=self,
                is_home=True,
                tile_state=t_state,
                app_card_mode=(not self.pcb_lab_mode),
            )
            tile_w._grid_cell = cell
            if hasattr(tile_w, "set_xray_mode"):
                tile_w.set_xray_mode(self.xray_enabled)
            self.home_tile_widgets[desc.id] = tile_w
            self.home_grid.add_widget(tile_w)

        self._relayout_home_grid()
        self._update_empty_board_hint()

        if self.is_deck_flipped and hasattr(self, "deck_pcb_panel"):
            self.deck_pcb_panel.refresh()

    def on_tactile_tile_tap(self, descriptor):
        if not descriptor:
            return
        if not self.pcb_lab_mode:
            self.app_manager.launch_module(descriptor)
            return
        st = self.deck_controller.handle_front_tile_tap(descriptor.id)
        readout = st.get("readout") or ("ON" if st.get("active") else "OFF")
        self.show_toast(f"{descriptor.name} -> {readout} (pulsed PCB)")

    def _on_deck_state_change(self, mod_id, state_dict):
        if mod_id == "__tick__":
            if hasattr(self, "lbl_ca_badge"):
                hz = int(self.deck_controller.engine.tick_hz)
                heads = self.deck_controller.engine.count_heads()
                self.lbl_ca_badge.text = f"CA {hz}Hz" if heads == 0 else f"{heads}e {hz}Hz"
            if not self.is_deck_flipped:
                loop_w = self.home_tile_widgets.get("copper_loop")
                if loop_w is not None and loop_w._active and hasattr(loop_w, "advance_anim_tick"):
                    loop_w.advance_anim_tick()
            if self.is_deck_flipped and hasattr(self, "deck_pcb_panel"):
                self.deck_pcb_panel.canvas_view.redraw()
                if hasattr(self.deck_pcb_panel, "scope_strip"):
                    self.deck_pcb_panel.scope_strip.redraw()
            elif getattr(self, "xray_enabled", False) and hasattr(self, "xray_overlay"):
                self.xray_overlay.redraw()
            return

        tile_w = self.home_tile_widgets.get(mod_id)
        if tile_w is not None and hasattr(tile_w, "apply_visual_state"):
            tile_w.apply_visual_state(state_dict)
        if self.is_deck_flipped and hasattr(self, "deck_pcb_panel"):
            self.deck_pcb_panel.canvas_view.redraw()
        elif getattr(self, "xray_enabled", False) and hasattr(self, "xray_overlay"):
            self.xray_overlay.redraw()

    def _board_badge_text(self):
        name = getattr(self.deck_controller, "active_board_name", None) or "Starter"
        return f"BOARD: {name[:9]}"

    def _refresh_board_badge(self):
        if hasattr(self, "btn_scenes"):
            self.btn_scenes.text = self._board_badge_text()

    def _apply_deck_preset(self, preset_id):
        msg = self.deck_controller.apply_preset(preset_id)
        if hasattr(self, "deck_pcb_panel"):
            self.deck_pcb_panel.refresh()
        self._refresh_board_badge()
        self.show_toast(msg)
        return msg

    def _open_module_from_pcb(self, mod_id, flip_to_internals=False):
        desc = self.get_descriptor(mod_id)
        if not desc:
            return
        card = self.expand_widget_card(desc)
        if card and flip_to_internals:
            card.flip(to_back=True, animate=False)

    def flip_deck(self, to_back=None, animate=True):
        """Flip the entire Home Switchboard between Front Tactile Matrix & Back Wireworld PCB."""
        if self.is_deck_flipping:
            return
        target_back = (not self.is_deck_flipped) if to_back is None else bool(to_back)
        if target_back == self.is_deck_flipped:
            return

        def _swap_face():
            self.deck_card_holder.clear_widgets()
            self.is_deck_flipped = target_back
            if hasattr(self, "xray_overlay"):
                self.xray_overlay.set_visible_override(not self.is_deck_flipped)
            if self.is_deck_flipped:
                self.deck_card_holder.add_widget(self.deck_pcb_panel)
                self.btn_flip_deck.text = "⇄ FRONT"
                self.btn_flip_deck.background_color = (0.34, 0.22, 0.12, 1.0)
                self.btn_flip_deck.color = (1.0, 0.78, 0.34, 1.0)
                self.deck_pcb_panel.refresh()
                self.show_toast("PCB UNDERSIDE  |  Paint copper traces & spark signals")
            else:
                self.deck_card_holder.add_widget(self.home_scroll)
                self.btn_flip_deck.text = "⇄ FLIP PCB"
                self.btn_flip_deck.background_color = (0.10, 0.24, 0.30, 1.0)
                self.btn_flip_deck.color = (0.15, 0.94, 1.0, 1.0)
                self.show_toast("TACTILE MATRIX  |  Tap cap to pulse  |  Corner/2x-tap to expand")
                if getattr(self, "xray_enabled", False) and hasattr(self, "xray_overlay"):
                    Clock.schedule_once(lambda _dt: self.xray_overlay.redraw(), 0)
            self._update_empty_board_hint()

        if self.app_manager and self.app_manager.hardware:
            try:
                self.app_manager.hardware.vibrate(25)
            except Exception:
                pass

        if not animate or self.deck_stage.width <= dp(30):
            _swap_face()
            self.deck_card_holder.pos = self.deck_stage.pos
            self.deck_card_holder.size = self.deck_stage.size
            return

        self.is_deck_flipping = True
        if hasattr(self, "xray_overlay"):
            self.xray_overlay.set_visible_override(False)
        cx = self.deck_stage.center_x
        full_w = self.deck_stage.width
        anim_in = Animation(width=dp(16), x=cx - dp(8), duration=0.11, t="in_quad")

        def _mid(*_a):
            _swap_face()
            anim_out = Animation(width=full_w, x=cx - full_w * 0.5, duration=0.13, t="out_quad")
            anim_out.bind(on_complete=lambda *__: setattr(self, "is_deck_flipping", False))
            anim_out.start(self.deck_card_holder)

        anim_in.bind(on_complete=_mid)
        anim_in.start(self.deck_card_holder)

    def rebuild_drawer_grid(self, query=""):
        self.drawer_grid.clear_widgets()
        
        all_list = self.permanent_tools + self.scratch_tools
        for desc in all_list:
            if query and query not in desc.name.lower() and query not in desc.id.lower():
                continue
            
            if self.active_category == "SCRATCH" and not desc.is_scratch:
                continue
            elif self.active_category != "ALL" and self.active_category != "SCRATCH":
                if desc.category.upper() != self.active_category:
                    continue
            
            icon_w = AppIconWidget(descriptor=desc, launcher_screen=self, is_home=False)
            self.drawer_grid.add_widget(icon_w)

    # ----------------------------------------------------
    # DRAG & DROP ORCHESTRATION
    # ----------------------------------------------------
    def _cleanup_drag_gap(self):
        drawer_gap = getattr(self, "_drawer_gap_widget", None)
        if drawer_gap is not None and drawer_gap.parent is self.home_grid:
            self.home_grid.remove_widget(drawer_gap)
            self.home_grid.do_layout()
        gap_w = getattr(self, "_drag_gap_widget", None)
        if gap_w is not None and gap_w is not drawer_gap and hasattr(gap_w, "opacity"):
            gap_w.opacity = 1.0
        src = getattr(self, "active_drag_source", None)
        if src is not None and hasattr(src, "opacity"):
            src.opacity = 1.0
        self._drawer_gap_widget = None
        self._drag_gap_widget = None
        self._drag_gap_idx = None
        self._drag_gap_cell = None
        self._drag_orig_idx = None
        self._drag_orig_cells = {}
        if hasattr(self, "home_grid") and hasattr(self.home_grid, "highlight_slots"):
            self.home_grid.highlight_slots = False
            self.home_grid.redraw_grid_guides()
        if hasattr(self, "_drop_indicator"):
            self._drop_indicator.opacity = 0.0
        self._update_empty_board_hint()

    def _sync_drop_indicator_to_widget(self, gap_w):
        if gap_w is None:
            return
        try:
            wx0, wy0 = gap_w.to_window(*gap_w.pos)
            rx0, ry0 = self.root_float.to_widget(wx0, wy0)
            self._drop_indicator.pos = (rx0, ry0)
        except Exception:
            self._drop_indicator.pos = gap_w.pos
        self._drop_indicator.size = gap_w.size
        self._drop_indicator.opacity = 1.0

    def _snapshot_grid_cells(self):
        snap = {}
        cols = max(1, int(getattr(self.home_grid, "cols", 6) or 6))
        ordered = list(reversed(self.home_grid.children))
        for idx, ch in enumerate(ordered):
            if isinstance(ch, TactileTileWidget):
                cell = getattr(ch, "_grid_cell", None)
                if cell is None:
                    cell = (idx % cols, idx // cols)
                    ch._grid_cell = cell
                snap[ch] = (int(cell[0]), int(cell[1]))
        self._drag_orig_cells = snap
        return snap

    def _reorder_home_grid_by_cell(self):
        cell_children = [
            c for c in self.home_grid.children
            if hasattr(c, "_grid_cell") and c._grid_cell is not None
        ]
        other_children = [c for c in self.home_grid.children if c not in cell_children]
        cell_children.sort(key=lambda c: (int(c._grid_cell[1]), int(c._grid_cell[0])))
        for c in list(self.home_grid.children):
            self.home_grid.remove_widget(c)
        for c in other_children:
            self.home_grid.add_widget(c)
        for c in cell_children:
            self.home_grid.add_widget(c)
        return cell_children

    def _restore_orig_grid_cells(self):
        for w, cell in (self._drag_orig_cells or {}).items():
            w._grid_cell = tuple(cell)
        self._reorder_home_grid_by_cell()
        self.home_grid.do_layout()

    def _move_drag_gap_to_cell(self, target_cell):
        src_w = self.active_drag_source
        if src_w is None:
            return

        if not self._drag_orig_cells:
            self._snapshot_grid_cells()

        cols = max(1, int(getattr(self.home_grid, "cols", 6) or 6))
        rows = max(1, int(getattr(self.home_grid, "rows", 4) or 4))
        tx = max(0, min(cols - 1, int(target_cell[0])))
        ty = max(0, min(rows - 1, int(target_cell[1])))
        target = (tx, ty)

        if getattr(src_w, "is_home", False):
            gap_w = src_w
            if gap_w.parent is not self.home_grid:
                return
        else:
            gap_w = self._drawer_gap_widget
            if gap_w is None:
                ref_size = (
                    float(getattr(self.home_grid, "cell_w", dp(120))),
                    float(getattr(self.home_grid, "cell_h", dp(128))),
                )
                gap_w = Widget(size_hint=(None, None), size=ref_size, opacity=0.0)
                self._drawer_gap_widget = gap_w

        if gap_w.parent is self.home_grid and self._drag_gap_cell == target:
            self._drag_gap_widget = gap_w
            self._sync_drop_indicator_to_widget(gap_w)
            return

        orig_cells = dict(self._drag_orig_cells)
        other_cells = {w: cell for w, cell in orig_cells.items() if w is not gap_w}
        assigned = dict(other_cells)
        occ_by_cell = {cell: w for w, cell in assigned.items()}

        if target in occ_by_cell:
            t_slot = ty * cols + tx
            orig_self_cell = orig_cells.get(gap_w) if getattr(src_w, "is_home", False) else None
            orig_slot = (orig_self_cell[1] * cols + orig_self_cell[0]) if orig_self_cell is not None else None

            def _s2c(s):
                return (s % cols, s // cols)

            slid_left = False
            if orig_slot is not None and t_slot > orig_slot:
                run_slots = []
                cur_s = t_slot
                while _s2c(cur_s) in occ_by_cell:
                    run_slots.append(cur_s)
                    cur_s -= 1
                if cur_s >= 0 and cur_s == orig_slot and _s2c(cur_s) not in occ_by_cell:
                    for s in reversed(run_slots):
                        w_move = occ_by_cell.pop(_s2c(s))
                        nc = _s2c(s - 1)
                        assigned[w_move] = nc
                        occ_by_cell[nc] = w_move
                    slid_left = True

            if not slid_left:
                chain = []
                cur_s = t_slot
                while _s2c(cur_s) in occ_by_cell:
                    chain.append(cur_s)
                    cur_s += 1
                for s in reversed(chain):
                    w_move = occ_by_cell.pop(_s2c(s))
                    nc = _s2c(s + 1)
                    assigned[w_move] = nc
                    occ_by_cell[nc] = w_move

        for w, cell in assigned.items():
            w._grid_cell = cell
        gap_w._grid_cell = target
        if gap_w.parent is not self.home_grid:
            self.home_grid.add_widget(gap_w)

        ordered_cells = self._reorder_home_grid_by_cell()
        self.home_grid.do_layout()

        self._drag_gap_widget = gap_w
        self._drag_gap_cell = target
        self._drag_gap_idx = ordered_cells.index(gap_w) if gap_w in ordered_cells else 0
        self._sync_drop_indicator_to_widget(gap_w)
        if getattr(self, "xray_enabled", False) and hasattr(self, "xray_overlay"):
            Clock.schedule_once(lambda _dt: self.xray_overlay.redraw(), 0)

    def _move_drag_gap(self, target_idx):
        cols = max(1, int(getattr(self.home_grid, "cols", 6) or 6))
        idx = max(0, int(target_idx))
        self._move_drag_gap_to_cell((idx % cols, idx // cols))

    def start_drag(self, icon_widget, touch_pos):
        self._pinch_touches.clear()
        self._pinch_last_dist = None
        self._cleanup_drag_gap()
        self.active_drag_source = icon_widget
        self._snapshot_grid_cells()
        self._update_empty_board_hint()
        if hasattr(self, "home_grid") and hasattr(self.home_grid, "highlight_slots"):
            self.home_grid.highlight_slots = True
            self.home_grid.redraw_grid_guides()

        if getattr(icon_widget, "is_home", False) and getattr(icon_widget, "parent", None) is self.home_grid:
            icon_widget.opacity = 0.0
            ordered = list(reversed(self.home_grid.children))
            orig_idx = ordered.index(icon_widget)
            self._drag_orig_idx = orig_idx
            self._drag_gap_idx = orig_idx
            self._drag_gap_cell = getattr(icon_widget, "_grid_cell", None)
            self._drag_gap_widget = icon_widget
        else:
            if hasattr(icon_widget, "opacity"):
                icon_widget.opacity = 0.28
            if self.drawer_open:
                self.home_container.opacity = 1.0
                Animation.cancel_all(self.drawer_overlay)
                Animation(pos_hint={'x': 0, 'y': -0.95}, duration=0.16).start(self.drawer_overlay)

        anim_remove = Animation(opacity=1.0, duration=0.15)
        anim_remove.start(self.remove_drop_zone)

        if self.ghost_widget:
            self.root_float.remove_widget(self.ghost_widget)

        self.ghost_widget = FloatingGhostIcon(
            meta=icon_widget.meta,
            title=getattr(icon_widget, "app_name", ""),
        )
        self.ghost_widget.pos = (
            touch_pos[0] - self.ghost_widget.width * 0.5,
            touch_pos[1] - self.ghost_widget.height * 0.5,
        )
        self.root_float.add_widget(self.ghost_widget)
        self._update_drop_preview(touch_pos)

    def update_drag_ghost(self, touch_pos):
        if self.ghost_widget:
            self.ghost_widget.pos = (
                touch_pos[0] - self.ghost_widget.width * 0.5,
                touch_pos[1] - self.ghost_widget.height * 0.5,
            )
        self._update_drop_preview(touch_pos)

    def _find_home_drop_cell(self, touch_pos):
        if self.home_grid.parent is not None:
            wx, wy = self.root_float.to_window(*touch_pos)
            gx, gy = self.home_grid.to_widget(wx, wy)
        else:
            gx, gy = self.home_grid.to_widget(*touch_pos)
        return self.home_grid.point_to_cell(gx, gy)

    def _find_home_drop_index(self, touch_pos, include_append_slot=False):
        """Returns the target Home Grid slot index closest to touch_pos."""
        if not self.home_grid.children:
            return 0
        ordered = list(reversed(self.home_grid.children))
        if self.home_grid.parent is not None:
            wx, wy = self.root_float.to_window(*touch_pos)
            gx, gy = self.home_grid.to_widget(wx, wy)
        else:
            gx, gy = self.home_grid.to_widget(*touch_pos)

        for idx, child in enumerate(ordered):
            if child.collide_point(gx, gy):
                return idx

        last = ordered[-1]
        if gy < last.y or (last.y <= gy <= last.top and gx > last.right):
            return len(ordered) if include_append_slot else len(ordered) - 1

        best_idx = len(ordered) - 1
        best_d2 = float("inf")
        for idx, child in enumerate(ordered):
            d2 = (gx - child.center_x) ** 2 + (gy - child.center_y) ** 2
            if d2 < best_d2:
                best_d2 = d2
                best_idx = idx
        return best_idx

    def _update_drop_preview(self, touch_pos):
        src_w = self.active_drag_source
        if self.remove_drop_zone.collide_point(*touch_pos):
            self._drop_indicator.opacity = 0.0
            self.lbl_remove_text.text = "[X] RELEASE TO REMOVE FROM HOME"
            if self._drawer_gap_widget is not None and self._drawer_gap_widget.parent is self.home_grid:
                self.home_grid.remove_widget(self._drawer_gap_widget)
            self._restore_orig_grid_cells()
            self._drag_gap_idx = None
            self._drag_gap_cell = None
            return

        self.lbl_remove_text.text = "[X] DROP HERE TO REMOVE FROM HOME"

        hs_pos = touch_pos
        if self.home_scroll.parent is not None:
            try:
                wx, wy = self.root_float.to_window(*touch_pos)
                hs_pos = self.home_scroll.parent.to_widget(wx, wy)
            except Exception:
                hs_pos = touch_pos

        is_drawer_drag = src_w is not None and not getattr(src_w, "is_home", True)
        in_home = self.home_scroll.collide_point(*hs_pos) or (is_drawer_drag and touch_pos[1] > dp(80))
        if not in_home:
            self._drop_indicator.opacity = 0.0
            if self._drawer_gap_widget is not None and self._drawer_gap_widget.parent is self.home_grid:
                self.home_grid.remove_widget(self._drawer_gap_widget)
            self._restore_orig_grid_cells()
            self._drag_gap_idx = None
            self._drag_gap_cell = None
            return

        target_cell = self._find_home_drop_cell(touch_pos)
        self._move_drag_gap_to_cell(target_cell)

    def finish_drag(self, icon_widget, touch_pos, moved_dist=0.0):
        gap_idx = self._drag_gap_idx
        gap_cell = self._drag_gap_cell
        live_cells = {
            w.descriptor.id: (int(w._grid_cell[0]), int(w._grid_cell[1]))
            for w in self.home_grid.children
            if getattr(w, "descriptor", None) and getattr(w, "_grid_cell", None) is not None
        }
        was_moved = moved_dist > dp(18)
        self._cleanup_drag_gap()
        self.active_drag_source = None
        self._update_empty_board_hint()
        if hasattr(icon_widget, "opacity"):
            icon_widget.opacity = 1.0
        if hasattr(self, "lbl_remove_text"):
            self.lbl_remove_text.text = "[X] DROP HERE TO REMOVE FROM HOME"
        Animation(opacity=0.0, duration=0.15).start(self.remove_drop_zone)

        if self.ghost_widget:
            self.root_float.remove_widget(self.ghost_widget)
            self.ghost_widget = None

        # Drop onto Remove Bar at top
        if self.remove_drop_zone.collide_point(*touch_pos):
            if icon_widget.descriptor and icon_widget.is_home:
                self.layout_mgr.unpin_app(icon_widget.descriptor.id)
                self.show_toast(f"Removed '{icon_widget.descriptor.name}' from Home")
                self.rebuild_home_grid()
                if self.app_manager.hardware:
                    self.app_manager.hardware.vibrate(40)
            return

        hs_pos = touch_pos
        if self.home_scroll.parent is not None:
            try:
                wx, wy = self.root_float.to_window(*touch_pos)
                hs_pos = self.home_scroll.parent.to_widget(wx, wy)
            except Exception:
                hs_pos = touch_pos

        # Dragged from drawer onto Home Screen (places cleanly at dropped grid cell)
        if not icon_widget.is_home:
            if self.home_scroll.collide_point(*hs_pos) or touch_pos[1] > dp(80):
                if icon_widget.descriptor:
                    if gap_cell is not None:
                        new_positions = dict(live_cells)
                        new_positions[icon_widget.descriptor.id] = tuple(gap_cell)
                        new_pinned = sorted(
                            new_positions.keys(),
                            key=lambda mid: (new_positions[mid][1], new_positions[mid][0], mid),
                        )
                        self.layout_mgr.set_layout_snapshot(new_pinned, new_positions)
                        self.show_toast(
                            f"Pinned '{icon_widget.descriptor.name}' to col {gap_cell[0] + 1}, row {gap_cell[1] + 1}"
                        )
                    else:
                        target_idx = gap_idx if gap_idx is not None else self._find_home_drop_index(touch_pos, include_append_slot=True)
                        self.layout_mgr.pin_app(icon_widget.descriptor.id, index=target_idx)
                        self.show_toast(f"Pinned '{icon_widget.descriptor.name}' to slot {target_idx + 1}")
                    self.rebuild_home_grid()
                    if self.app_manager.hardware:
                        self.app_manager.hardware.vibrate(50)
            self.toggle_app_drawer(False)
        else:
            # Dropped onto any empty or occupied Home Grid cell -> commit spatial layout
            if was_moved and self.home_scroll.collide_point(*hs_pos) and icon_widget.descriptor:
                if gap_cell is not None and icon_widget.descriptor.id in live_cells:
                    new_positions = dict(live_cells)
                    new_pinned = sorted(
                        new_positions.keys(),
                        key=lambda mid: (new_positions[mid][1], new_positions[mid][0], mid),
                    )
                    self.layout_mgr.set_layout_snapshot(new_pinned, new_positions)
                    self.show_toast(
                        f"Moved '{icon_widget.descriptor.name}' to col {gap_cell[0] + 1}, row {gap_cell[1] + 1}"
                    )
                else:
                    target_idx = gap_idx if gap_idx is not None else self._find_home_drop_index(touch_pos)
                    self.layout_mgr.pin_app(icon_widget.descriptor.id, index=target_idx)
                    self.show_toast(f"Moved '{icon_widget.descriptor.name}' to slot {target_idx + 1}")
                self.rebuild_home_grid()
                if self.app_manager.hardware:
                    self.app_manager.hardware.vibrate(35)
            elif was_moved:
                self.rebuild_home_grid()
            else:
                AppContextModal(icon_widget.descriptor, is_pinned=True, launcher_screen=self).open()

    # ----------------------------------------------------
    # QUICK AI PCB FORGE, UNIFIED BOARDS & ACTIONS
    # ----------------------------------------------------
    def pack_current_board_as_chip(self, name=None, open_card=True):
        """Convert the current Deck Board (wires + wired ICs) into a reusable `.circuit.json` chip."""
        from core.wireworld import _clean_ascii
        bname = _clean_ascii(name or getattr(self.deck_controller, "active_board_name", "Board"), "Board Chip")[:24]
        if bname.lower() in ("starter", "blank", "pure ww"):
            bname = f"{bname} Chip"
        eng = self.deck_controller.export_board_as_chip_engine()
        desc = self.app_manager.module_mgr.create_pcb_chip(
            name=bname,
            engine=eng,
            category="Machines",
            archetype="pad",
            description=f"Packed reusable chip exported from board '{self.deck_controller.active_board_name}'.",
        )
        self.layout_mgr.pin_app(desc.id, index=0)
        self.app_manager.refresh_modules()
        self.show_toast(f"Packed board into chip '{desc.name}'!")
        if open_card:
            card = self.expand_widget_card(desc)
            if card:
                card.flip(to_back=True, animate=False)
        return desc

    def prompt_deck_scenes(self, *_a):
        content = BoxLayout(orientation='vertical', spacing=dp(8), padding=dp(12))
        content.add_widget(Label(
            text="Boards (Front Switchboard + Back PCB Traces):",
            font_size="13sp",
            bold=True,
            size_hint_y=None,
            height=dp(24),
            color=ColorSystem.PRIMARY,
        ))
        popup = Popup(title="Boards (Switchboard + Back PCB)", content=content, size_hint=(0.90, 0.78))

        scroll = ScrollView(size_hint_y=1)
        lst = BoxLayout(orientation='vertical', spacing=dp(6), size_hint_y=None)
        lst.bind(minimum_height=lst.setter('height'))

        for scene in self.deck_controller.list_scenes():
            btn = Button(
                text=scene["name"],
                size_hint_y=None,
                height=dp(38),
                font_size="12sp",
                bold=True,
                background_normal="",
                background_color=(0.12, 0.24, 0.34, 1.0) if scene.get("builtin") else (0.14, 0.30, 0.24, 1.0),
                color=(0.94, 0.98, 1.0, 1.0),
                always_release=True,
            )

            def _apply_sc(_b, sid=scene["id"]):
                popup.dismiss()
                _ok, msg = self.deck_controller.load_scene(sid, layout_mgr=self.layout_mgr)
                self.rebuild_home_grid()
                self._refresh_board_badge()
                self.show_toast(msg)
                if hasattr(self, "xray_overlay"):
                    self.xray_overlay._bus_cache_key = None
                    self.xray_overlay.redraw()
                if hasattr(self, "deck_pcb_panel"):
                    self.deck_pcb_panel.refresh()

            btn.bind(on_release=_apply_sc)
            lst.add_widget(btn)

        scroll.add_widget(lst)
        content.add_widget(scroll)

        save_row = BoxLayout(orientation='horizontal', spacing=dp(6), size_hint_y=None, height=dp(40))
        txt_sc = TextInput(hint_text="Board / Chip name...", multiline=False, font_size="13sp")
        btn_save = Button(
            text="SAVE BOARD",
            size_hint_x=None,
            width=dp(116),
            font_size="11sp",
            bold=True,
            background_normal="",
            background_color=ColorSystem.SUCCESS,
            always_release=True,
        )

        def _do_save(*_x):
            ok, msg = self.deck_controller.save_scene(
                txt_sc.text.strip() or "My Board",
                pinned_apps=self.layout_mgr.get_pinned_apps(),
                tile_positions=self.layout_mgr.get_tile_positions(),
            )
            self._refresh_board_badge()
            self.show_toast(msg)
            if ok:
                popup.dismiss()

        btn_save.bind(on_release=_do_save)
        save_row.add_widget(txt_sc)
        save_row.add_widget(btn_save)
        content.add_widget(save_row)

        act_row = BoxLayout(orientation='horizontal', spacing=dp(6), size_hint_y=None, height=dp(38))
        btn_pack_chip = Button(
            text="PACK BOARD AS CHIP",
            font_size="11sp",
            bold=True,
            background_normal="",
            background_color=(0.12, 0.34, 0.42, 1.0),
            color=(0.28, 0.98, 1.0, 1.0),
            always_release=True,
        )

        def _do_pack(*_x):
            popup.dismiss()
            self.pack_current_board_as_chip(txt_sc.text.strip() or None)

        btn_pack_chip.bind(on_release=_do_pack)
        act_row.add_widget(btn_pack_chip)

        btn_clear_w = Button(
            text="CLEAR WIRES",
            size_hint_x=None,
            width=dp(116),
            font_size="11sp",
            bold=True,
            background_normal="",
            background_color=(0.34, 0.18, 0.18, 1.0),
            color=(1.0, 0.84, 0.84, 1.0),
            always_release=True,
        )

        def _do_clear(*_x):
            popup.dismiss()
            _ok, msg = self.deck_controller.load_scene("clear_wires", layout_mgr=self.layout_mgr)
            self._refresh_board_badge()
            self.show_toast(msg)
            if hasattr(self, "xray_overlay"):
                self.xray_overlay._bus_cache_key = None
                self.xray_overlay.redraw()
            if hasattr(self, "deck_pcb_panel"):
                self.deck_pcb_panel.refresh()

        btn_clear_w.bind(on_release=_do_clear)
        act_row.add_widget(btn_clear_w)
        content.add_widget(act_row)
        popup.open()

    prompt_deck_boards = prompt_deck_scenes

    def forge_pcb_chip_from_prompt(self, prompt, use_llm=False, open_card=True):
        """Synchronously synthesize, copper-route, verify, save, and pin a native `.circuit.json` chip."""
        from core.circuit_forge import forge_pcb_circuit
        chips = self.app_manager.module_mgr.list_pcb_chips() if hasattr(self.app_manager.module_mgr, "list_pcb_chips") else []
        eng, meta, expl = forge_pcb_circuit(
            prompt,
            llm_router=getattr(self.forge, "llm", None),
            config=getattr(self.forge, "config", None),
            chip_library=chips,
            use_llm=use_llm,
        )
        desc = self.app_manager.module_mgr.create_pcb_chip(
            name=meta["name"],
            engine=eng,
            category=meta.get("category", "Basics"),
            archetype=meta.get("archetype", "pad"),
            badge=meta.get("badge"),
            color=meta.get("color"),
            description=meta.get("description"),
        )
        self.layout_mgr.pin_app(desc.id, index=0)
        self.app_manager.refresh_modules()
        if self.drawer_open:
            self.toggle_app_drawer(False)
        self.show_toast(expl)
        card = None
        if open_card:
            card = self.expand_widget_card(desc)
            if card:
                card.flip(to_back=True, animate=False)
        return desc, card, expl

    def on_quick_create_submit(self, *args):
        prompt = self.txt_create_quick.text.strip()
        if not prompt:
            return

        # If the user pasted a local `.py` file path, import it directly as a Python module
        expanded = os.path.expanduser(prompt.strip("'\""))
        if expanded.lower().endswith(".py") and os.path.isfile(expanded):
            self.txt_create_quick.text = ""
            self.import_python_module_path(expanded, launch=True)
            return

        self.btn_quick_create.text = "WAIT..."
        self.current_generating_prompt = prompt
        if self.pcb_lab_mode:
            self.show_toast(f"Forging PCB chip for '{prompt}'...")
            chips = self.app_manager.module_mgr.list_pcb_chips() if hasattr(self.app_manager.module_mgr, "list_pcb_chips") else []
            self.forge.generate_pcb_circuit(prompt, chip_library=chips)
        else:
            self.show_toast(f"Forging Python app for '{prompt}'...")
            self.forge.generate(prompt)

    def paste_and_run_python(self, *_args, raw_text=None):
        """One-tap clipboard Paste & Run for Gemini-generated Python OpenHubModule code."""
        try:
            from core.module_manager import strip_markdown_code_fences
            if raw_text is None:
                from kivy.core.clipboard import Clipboard
                raw_text = Clipboard.paste() or ""
            code = strip_markdown_code_fences(raw_text)
            if not code:
                self.show_toast("Clipboard is empty — copy Python code first")
                return None
            desc = self.app_manager.module_mgr.create_python_module(code, category="Apps")
            self.layout_mgr.pin_app(desc.id, index=0)
            self.app_manager.refresh_modules()
            if self.drawer_open:
                self.toggle_app_drawer(False)
            self.show_toast(f"📋 Installed '{desc.name}'")
            Clock.schedule_once(lambda dt, d=desc: self.app_manager.launch_module(d), 0.05)
            return desc
        except Exception as exc:
            self.show_toast(f"❌ Paste failed: {exc}")
            return None

    def _on_window_drop_file(self, window, file_path, *_args):
        """Handle OS drag-and-drop of `.py` OpenHubModule or `.json` PCB files onto the window."""
        try:
            path_str = file_path.decode("utf-8") if isinstance(file_path, (bytes, bytearray)) else str(file_path)
            path_str = path_str.strip()
            if path_str.lower().endswith(".py") and os.path.isfile(path_str):
                self.import_python_module_path(path_str, launch=True)
                return True
        except Exception as exc:
            self.show_toast(f"❌ Drop error: {exc}")
        return False

    def import_python_module_path(self, file_path, name=None, pin=True, launch=True):
        """Import a standalone `.py` OpenHubModule file, refresh the deck, and optionally launch it."""
        try:
            desc = self.app_manager.module_mgr.import_python_file(file_path, name=name)
            if pin:
                self.layout_mgr.pin_app(desc.id, index=0)
            self.app_manager.refresh_modules()
            if self.drawer_open:
                self.toggle_app_drawer(False)
            self.show_toast(f"🐍 Imported '{desc.name}'")
            if launch:
                Clock.schedule_once(lambda dt, d=desc: self.app_manager.launch_module(d), 0.05)
            return desc
        except Exception as exc:
            self.show_toast(f"❌ Python import failed: {exc}")
            return None

    def prompt_import_python(self, *_a):
        """Open a modal to drop/import a `.py` OpenHubModule from `input/` or any file path."""
        content = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(12))
        content.add_widget(Label(
            text="Import Python OpenHubModule (.py):",
            font_size="14sp",
            bold=True,
            size_hint_y=None,
            height=dp(26),
        ))
        txt_path = TextInput(
            hint_text="/path/to/module.py",
            multiline=False,
            font_size="13sp",
            size_hint_y=None,
            height=dp(42),
        )
        content.add_widget(txt_path)

        popup = Popup(title="Import Python Module (.py)", content=content, size_hint=(0.92, 0.68))

        def _do_import(fp):
            if not fp or not fp.strip():
                return
            popup.dismiss()
            self.import_python_module_path(fp.strip(), launch=True)

        btn_row = BoxLayout(orientation="horizontal", spacing=dp(8), size_hint_y=None, height=dp(42))
        btn_cancel = Button(
            text="Cancel",
            background_normal="",
            background_color=(0.22, 0.24, 0.32, 1.0),
            always_release=True,
        )
        btn_cancel.bind(on_release=lambda *_: popup.dismiss())
        btn_ok = Button(
            text="Import & Run",
            background_normal="",
            background_color=ColorSystem.SUCCESS,
            bold=True,
            always_release=True,
        )
        btn_ok.bind(on_release=lambda *_: _do_import(txt_path.text))
        btn_row.add_widget(btn_cancel)
        btn_row.add_widget(btn_ok)
        content.add_widget(btn_row)

        input_files = []
        if hasattr(self.app_manager.module_mgr, "list_input_python_files"):
            input_files = self.app_manager.module_mgr.list_input_python_files()

        if input_files:
            content.add_widget(Label(
                text="Ready in input/ folder:",
                font_size="12sp",
                color=ColorSystem.TEXT_MUTED,
                size_hint_y=None,
                height=dp(22),
            ))
            sv = ScrollView(size_hint=(1, 1))
            lst = BoxLayout(orientation="vertical", spacing=dp(6), size_hint_y=None)
            lst.bind(minimum_height=lst.setter("height"))
            for fp in input_files:
                b = Button(
                    text=f"🐍 {os.path.basename(fp)}",
                    size_hint_y=None,
                    height=dp(40),
                    background_normal="",
                    background_color=(0.12, 0.18, 0.26, 1.0),
                    color=(0.30, 0.94, 1.0, 1.0),
                    bold=True,
                    font_size="12sp",
                    always_release=True,
                )
                b.bind(on_release=lambda *_a, p=fp: _do_import(p))
                lst.add_widget(b)
            sv.add_widget(lst)
            content.add_widget(sv)

        popup.open()

    def on_forge_generated_module(self, instance, action, code, explanation):
        if action not in ("generate", "generate_pcb"):
            return
        if action == "generate_pcb" and not self.pcb_lab_mode:
            return
        if action == "generate" and self.pcb_lab_mode:
            return
        self.btn_quick_create.text = "FORGE PCB" if self.pcb_lab_mode else "FORGE PY"
        prompt_text = getattr(self, 'current_generating_prompt', 'tool')
        self.txt_create_quick.text = ""
        self.show_toast(f"Created: {explanation}")

        if action == "generate_pcb":
            import json
            from core.wireworld import WireworldEngine
            parsed = json.loads(code)
            meta = parsed.get("meta") or {}
            eng = WireworldEngine.from_dict(parsed.get("circuit") or {})
            desc = self.app_manager.module_mgr.create_pcb_chip(
                name=meta.get("name", prompt_text),
                engine=eng,
                category=meta.get("category", "Basics"),
                archetype=meta.get("archetype", "pad"),
                badge=meta.get("badge"),
                color=meta.get("color"),
                description=meta.get("description") or explanation,
            )
            self.layout_mgr.pin_app(desc.id, index=0)
            self.app_manager.refresh_modules()
            if self.drawer_open:
                self.toggle_app_drawer(False)
            card = self.expand_widget_card(desc)
            if card:
                card.flip(to_back=True, animate=False)
            return

        desc = self.app_manager.module_mgr.create_scratch(code, prompt=prompt_text)
        self.layout_mgr.pin_app(desc.id, index=0)
        Clock.schedule_once(lambda dt: self.app_manager.refresh_modules(), 0)
        Clock.schedule_once(lambda dt, d=desc: self.app_manager.launch_module(d), 0.05)

    def on_forge_error(self, instance, action, error_msg):
        self.btn_quick_create.text = "FORGE PCB" if self.pcb_lab_mode else "FORGE PY"
        self.show_toast(f"Forge error: {error_msg}")

    def edit_module(self, descriptor):
        try:
            code = self.app_manager.module_mgr.read_code(descriptor)
            forge_screen = self.manager.get_screen('forge')
            forge_screen.load_descriptor_for_editing(descriptor, code)
            setattr(self.manager, 'current', 'forge')
        except Exception as e:
            self.show_toast(f"❌ Edit error: {e}")

    def fork_module(self, descriptor):
        try:
            new_desc = self.app_manager.module_mgr.fork(descriptor)
            self.show_toast(f"📑 Forked '{descriptor.name}'")
            self.layout_mgr.pin_app(new_desc.id, index=0)
            Clock.schedule_once(lambda dt: self.app_manager.refresh_modules(), 0)
            Clock.schedule_once(lambda dt, d=new_desc: self.app_manager.launch_module(d), 0.05)
        except Exception as e:
            self.show_toast(f"❌ Fork error: {e}")

    def fork_to_builder(self, descriptor):
        """Expands the descriptor card directly to its PCB / visual editor (or Studio if installed)."""
        lib_desc = self.get_descriptor("lib_explorer")
        if lib_desc:
            self.app_manager.launch_module(lib_desc)
            runner = self.manager.get_screen('runner') if self.manager else None
            studio_w = getattr(runner, 'active_module_widget', None)
            if studio_w and hasattr(studio_w, 'fork_descriptor_into_builder'):
                studio_w.fork_descriptor_into_builder(descriptor, strategy="auto")
                self.show_toast(f"Loaded '{descriptor.name}' into Studio")
            return
        card = self.expand_widget_card(descriptor)
        if card:
            card.flip(to_back=True, animate=False)

    def expand_widget_card(self, descriptor, source_widget=None):
        """Double-tap morph-expands an app icon into an interactive, flippable Widget Card."""
        if not descriptor:
            return None
        # Cancel any lingering drag ghost or remove drop banner from slow double-tap
        self._cleanup_drag_gap()
        self.active_drag_source = None
        Animation.cancel_all(self.remove_drop_zone)
        self.remove_drop_zone.opacity = 0.0
        if self.ghost_widget is not None:
            self.root_float.remove_widget(self.ghost_widget)
            self.ghost_widget = None
        if self.active_widget_card is not None:
            self.active_widget_card.dismiss()
        if self.drawer_open:
            self.toggle_app_drawer(False)
        card = WidgetCardOverlay(descriptor=descriptor, launcher_screen=self, source_widget=source_widget)
        self.active_widget_card = card
        self.root_float.add_widget(card)
        card.pos = self.root_float.pos
        card.size = self.root_float.size
        card.open_animated()
        if self.app_manager and self.app_manager.hardware:
            self.app_manager.hardware.vibrate(25)
        return card

    def create_new_chip_module(self, name, category="Basics", open_card=True):
        """Create a blank native `.circuit.json` chip module, pin it, and open its PCB editor."""
        desc = self.app_manager.module_mgr.create_pcb_chip(name=name or "Custom Chip", category=category)
        self.layout_mgr.pin_app(desc.id, index=0)
        self.app_manager.refresh_modules()
        self.show_toast(f"Created new PCB chip '{desc.name}'")
        if open_card:
            card = self.expand_widget_card(desc)
            if card:
                card.flip(to_back=True, animate=False)
            return desc, card
        return desc, None

    def prompt_new_chip(self, *_a):
        content = BoxLayout(orientation='vertical', spacing=dp(10), padding=dp(14))
        content.add_widget(Label(text="New Wireworld+ PCB Chip Name:", font_size="14sp", bold=True, size_hint_y=None, height=dp(28)))
        txt_name = TextInput(text="My Custom Chip", multiline=False, font_size="15sp", size_hint_y=None, height=dp(44))
        content.add_widget(txt_name)
        popup = Popup(title="Create New PCB Chip", content=content, size_hint=(0.88, 0.36))
        btn_row = BoxLayout(orientation='horizontal', spacing=dp(8), size_hint_y=None, height=dp(42))
        btn_cancel = Button(text="Cancel", background_normal="", background_color=(0.22, 0.24, 0.32, 1.0), always_release=True)
        btn_cancel.bind(on_release=lambda *_: popup.dismiss())
        btn_ok = Button(text="Create & Wire PCB", background_normal="", background_color=ColorSystem.SUCCESS, bold=True, always_release=True)

        def _confirm(*_a2):
            popup.dismiss()
            self.create_new_chip_module(txt_name.text.strip() or "My Custom Chip")

        btn_ok.bind(on_release=_confirm)
        btn_row.add_widget(btn_cancel)
        btn_row.add_widget(btn_ok)
        content.add_widget(btn_row)
        popup.open()

    def prompt_save_scratch(self, descriptor):
        content = BoxLayout(orientation='vertical', spacing=dp(12), padding=dp(16))
        content.add_widget(Label(text=f"Save '{descriptor.name}' as Permanent Tool:", font_size="16sp"))
        name_in = TextInput(text=descriptor.name, multiline=False, font_size="16sp", size_hint_y=None, height=dp(52))
        content.add_widget(name_in)
        
        btn_row = BoxLayout(orientation='horizontal', spacing=dp(10), size_hint_y=None, height=dp(52))
        popup = Popup(title="Promote to Permanent Tool", content=content, size_hint=(0.9, 0.45))
        
        btn_ok = Button(text="Save to Toolbox", background_color=ColorSystem.PRIMARY, bold=True, font_size="15sp", always_release=True)
        def confirm_save(inst):
            final_name = name_in.text.strip() or descriptor.name
            try:
                self.app_manager.module_mgr.promote_to_permanent(descriptor, final_name)
                self.show_toast(f"💾 Saved '{final_name}' to Toolbox")
                Clock.schedule_once(lambda dt: self.app_manager.refresh_modules(), 0)
            except Exception as e:
                print(f"[Launcher] Error promoting module: {e}")
            popup.dismiss()
            
        btn_ok.bind(on_release=confirm_save)
        btn_row.add_widget(btn_ok)
        content.add_widget(btn_row)
        popup.open()

    def on_update_check_result(self, has_update, update_info, error):
        if error:
            return
        if has_update and update_info:
            modal = UpdateModal(update_info, self.app_manager.updater)
            modal.open()

    def on_nav_update_pressed(self, *args):
        updater = self.app_manager.updater
        if updater.latest_update_info:
            UpdateModal(updater.latest_update_info, updater).open()
        else:
            SettingsModal(updater, self.on_update_check_result, app_manager=self.app_manager).open()
