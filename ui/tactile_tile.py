"""
OpenHub Tactile Keycap & Backlit Hardware Switch Widget.

Renders chunky, backlit Stream Deck / Eurorack-style hardware tiles on the
Home Switchboard Matrix with:
- Full-tile machined socket well & raised bevel keycap with vertical press travel
- Luminous backlit active glow vs dark charcoal-tinted idle contrast
- Left (IN) & Right (OUT) copper edge pin tabs synced to the back-side PCB
- Top-left wide LED status bar + monogram badge; top-right corner expand trigger
- Archetype hardware indicators:
  * "switch": visual sliding toggle rocker track + ON/OFF state
  * "meter": 8-segment backlit LED bar graph + live sensor readout
  * "pad": recessed drum-pad trigger frame + dynamic state badge
- Compact modes for App Drawer tiles and bottom hardware function rail
"""
import math
import re
import time

from kivy.clock import Clock
from kivy.graphics import Color, Ellipse, InstructionGroup, Line, Rectangle, RoundedRectangle
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.label import Label

from ui.themes import ColorSystem


def _mix_color(a, b, t):
    return (
        a[0] * (1.0 - t) + b[0] * t,
        a[1] * (1.0 - t) + b[1] * t,
        a[2] * (1.0 - t) + b[2] * t,
        1.0,
    )


class TactileTileWidget(BoxLayout):
    """
    Physical backlit tactile keycap widget for OpenHub's Switchboard Matrix,
    Function Rail, and App Drawer.
    """

    def __init__(
        self,
        descriptor=None,
        system_shortcut=None,
        launcher_screen=None,
        is_home=False,
        tile_state=None,
        compact_dock=False,
        app_card_mode=False,
        **kwargs,
    ):
        self.compact_dock = bool(compact_dock)
        self.app_card_mode = bool(app_card_mode)
        self.descriptor = descriptor
        self.system_shortcut = system_shortcut
        self.launcher_screen = launcher_screen
        self.is_home = is_home
        self._show_tactile_chrome = bool(self.is_home and self.descriptor is not None and not self.compact_dock)

        if self.compact_dock:
            kwargs.setdefault("size_hint", (1, 1))
            pad = [dp(2), dp(2), dp(2), dp(2)]
        elif self._show_tactile_chrome:
            kwargs.setdefault("size_hint", (None, None))
            kwargs.setdefault("size", (dp(120), dp(128)))
            pad = [dp(2), dp(2), dp(2), dp(2)]
        else:
            kwargs.setdefault("size_hint", (None, None))
            kwargs.setdefault("size", (dp(82), dp(96)))
            pad = [dp(4), dp(2), dp(4), dp(2)]

        super().__init__(orientation="vertical", padding=pad, spacing=dp(3), **kwargs)

        self.touch_start_time = 0.0
        self.touch_start_pos = (0, 0)
        self._drag_start_launcher_pos = (0, 0)
        self.long_press_event = None
        self.is_dragging = False
        self._is_pressed = False
        self._last_tap_ts = 0.0
        self._pending_single_tap_ev = None

        self._active = False
        self._readout = ""
        self._archetype = "switch"
        self._level = 0.0
        self._in_flash = False
        self._out_flash = False
        self._xray_mode = False
        self._anim_phase = 0
        self._oled_box = None
        self._trace = []
        if tile_state:
            self._active = bool(tile_state.get("active", False))
            self._readout = str(tile_state.get("readout", ""))
            self._archetype = str(tile_state.get("archetype", "switch"))
            self._level = float(tile_state.get("level", 1.0 if self._active else 0.0))
            self._in_flash = bool(tile_state.get("in_flash", False))
            self._out_flash = bool(tile_state.get("out_flash", False))
            self._trace = list(tile_state.get("trace", []))

        if descriptor:
            mod_id = descriptor.id
            name = descriptor.name
            cat = descriptor.category
            is_scratch = descriptor.is_scratch
        else:
            shortcut = system_shortcut or {}
            mod_id = shortcut.get("id", "app")
            name = shortcut.get("name", "App")
            cat = "System"
            is_scratch = False

        self.mod_id = mod_id
        self.app_name = name
        self.app_category = str(cat or "Apps").upper()
        self.meta = ColorSystem.get_icon_meta(mod_id, cat, is_scratch)

        # Keycap container (kept named `icon_badge` for smooth WidgetCardOverlay morphing)
        badge_kwargs = (
            {"size_hint": (1, 1)}
            if (self._show_tactile_chrome or self.compact_dock)
            else {"size_hint": (None, None), "size": (dp(62), dp(60)), "pos_hint": {"center_x": 0.5}}
        )
        self.icon_badge = FloatLayout(**badge_kwargs)

        with self.icon_badge.canvas.before:
            # 1. Recessed hardware socket base
            self._well_col = Color(0.025, 0.03, 0.045, 0.98)
            self._well_rect = RoundedRectangle(size=self.icon_badge.size, pos=self.icon_badge.pos, radius=[dp(14)])

            # 2. Copper edge pin tabs (IN left, OUT right)
            self._pin_in_col = Color(0.75, 0.48, 0.20, 0.65)
            self._pin_in_rect = Rectangle(pos=self.icon_badge.pos, size=(dp(5), dp(16)))
            self._pin_out_col = Color(0.75, 0.48, 0.20, 0.65)
            self._pin_out_rect = Rectangle(pos=self.icon_badge.pos, size=(dp(5), dp(16)))

            # 3. Raised backlit keycap body + specular rim + border
            self.bg_color = Color(*self.meta["bg"])
            self.bg_rect = RoundedRectangle(size=self.icon_badge.size, pos=self.icon_badge.pos, radius=[dp(13)])
            self._rim_col = Color(1.0, 1.0, 1.0, 0.14)
            self._rim_line = Line(points=[0, 0, 0, 0], width=1.1)
            self.border_color = Color(*self.meta["border"])
            self.border_line = Line(
                rounded_rectangle=(self.icon_badge.x, self.icon_badge.y, self.icon_badge.width, self.icon_badge.height, dp(13)),
                width=1.5,
            )

            # 4. Top-left Status LED bar + active halo
            self._led_halo_col = Color(0.0, 0.0, 0.0, 0.0)
            self._led_halo = RoundedRectangle(pos=self.icon_badge.pos, size=(dp(26), dp(9)), radius=[dp(4)])
            self._led_col = Color(0.25, 0.28, 0.36, 0.9)
            self._led_dot = RoundedRectangle(pos=self.icon_badge.pos, size=(dp(20), dp(5)), radius=[dp(2.5)])

            # 5. Top-right Expand Corner Pill & Crisp Drawn Arrow
            self._exp_bg_col = Color(0.14, 0.18, 0.28, 0.0)
            self._exp_bg = RoundedRectangle(pos=self.icon_badge.pos, size=(dp(20), dp(20)), radius=[dp(6)])
            self._exp_icon_col = Color(0.75, 0.88, 0.98, 0.0)
            self._exp_arrow_1 = Line(points=[0, 0, 0, 0], width=1.3)
            self._exp_arrow_2 = Line(points=[0, 0, 0, 0], width=1.3)

        # Dynamic hardware archetype graphics layer (toggle rocker / segmented bar / pad frame)
        self._hw_group = InstructionGroup()
        self.icon_badge.canvas.before.add(self._hw_group)

        self.icon_badge.bind(size=self._update_badge, pos=self._update_badge)

        # Mini universal symbol (used in Drawer mode)
        self.lbl_symbol = Label(
            text=self.meta.get("symbol", "*"),
            font_size="11sp",
            color=self.meta["accent"],
            size_hint=(None, None),
            size=(dp(34), dp(14)),
            halign="center",
            valign="middle",
        )
        self.icon_badge.add_widget(self.lbl_symbol)

        # Bold monogram badge
        self.lbl_monogram = Label(
            text=self.meta.get("badge", "APP"),
            font_size="12sp" if self._show_tactile_chrome else "14sp",
            bold=True,
            color=self.meta["accent"],
            size_hint=(None, None),
            size=(dp(56), dp(20)),
            halign="left" if self._show_tactile_chrome else "center",
            valign="middle",
        )
        self.lbl_monogram.bind(size=self.lbl_monogram.setter("text_size"))
        self.icon_badge.add_widget(self.lbl_monogram)

        # Title Label (integrated inside keycap for home matrix & compact dock; below cap for drawer)
        self.lbl_title = Label(
            text=self.app_name,
            font_size="13sp" if self._show_tactile_chrome else "11sp",
            bold=self._show_tactile_chrome or self.compact_dock,
            color=ColorSystem.TEXT_PRIMARY,
            size_hint=(None, None) if (self._show_tactile_chrome or self.compact_dock) else (1, None),
            height=dp(26),
            halign="center",
            valign="middle" if (self._show_tactile_chrome or self.compact_dock) else "top",
            shorten=True,
            shorten_from="right",
            max_lines=2 if self._show_tactile_chrome else 1,
        )
        self.lbl_title.bind(size=self.lbl_title.setter("text_size"))

        # Live hardware readout label (ON / OFF / 350 lx / d20:13)
        self.lbl_readout = Label(
            text=self._readout if self._show_tactile_chrome else "",
            font_size="11sp",
            bold=True,
            color=(0.86, 0.92, 0.98, 0.98),
            size_hint=(None, None),
            size=(dp(64), dp(18)),
            halign="center",
            valign="middle",
            shorten=True,
        )
        self.lbl_readout.bind(size=self.lbl_readout.setter("text_size"))
        self.icon_badge.add_widget(self.lbl_readout)

        if self._show_tactile_chrome or self.compact_dock:
            self.icon_badge.add_widget(self.lbl_title)
            self.add_widget(self.icon_badge)
        else:
            self.add_widget(self.icon_badge)
            self.add_widget(self.lbl_title)

        self._refresh_visuals()

    def _rebuild_hw_graphics(self, cap_x, cap_y, cap_w, cap_h):
        self._hw_group.clear()
        if not self._show_tactile_chrome:
            return
        accent = self.meta["accent"]
        if self.app_card_mode:
            # Clean Apps-First card: subtle top badge pill + optional sensor readout pill only
            if self._oled_box is not None:
                ox, oy, ow, oh = self._oled_box
                self._hw_group.add(Color(0.03, 0.04, 0.07, 0.85))
                self._hw_group.add(RoundedRectangle(pos=(ox, oy), size=(ow, oh), radius=[dp(7)]))
                self._hw_group.add(Color(accent[0], accent[1], accent[2], 0.45))
                self._hw_group.add(Line(rounded_rectangle=(ox, oy, ow, oh, dp(7)), width=1.0))
            return
        arch = self._archetype
        ro_text = (self._readout or "").strip()

        if self._oled_box is not None:
            ox, oy, ow, oh = self._oled_box
            self._hw_group.add(Color(0.03, 0.04, 0.06, 0.86))
            self._hw_group.add(RoundedRectangle(pos=(ox, oy), size=(ow, oh), radius=[dp(6)]))
            self._hw_group.add(
                Color(*(accent[0], accent[1], accent[2], 0.55) if self._active else (0.28, 0.34, 0.44, 0.55))
            )
            self._hw_group.add(Line(rounded_rectangle=(ox, oy, ow, oh, dp(6)), width=1.0))

        m_bin4 = re.fullmatch(r"([01]{4}):(\d+)", ro_text)
        m_seq4 = re.fullmatch(r"S([1-4])", ro_text)

        if self.mod_id == "binary_counter" or m_bin4:
            bits = m_bin4.group(1) if m_bin4 else "0000"
            n_leds = 4
            bar_x = cap_x + dp(10)
            bar_w = max(dp(36), cap_w - dp(20))
            bar_y = cap_y + dp(7)
            bar_h = dp(12)
            gap = dp(4)
            led_w = max(dp(6), (bar_w - gap * (n_leds - 1)) / n_leds)
            for i in range(n_leds):
                lx = bar_x + i * (led_w + gap)
                is_lit = i < len(bits) and bits[i] == "1"
                if is_lit:
                    self._hw_group.add(Color(accent[0], accent[1], accent[2], 0.35))
                    self._hw_group.add(RoundedRectangle(pos=(lx - dp(1.5), bar_y - dp(1.5)), size=(led_w + dp(3), bar_h + dp(3)), radius=[dp(4)]))
                    self._hw_group.add(Color(*accent))
                    self._hw_group.add(RoundedRectangle(pos=(lx, bar_y), size=(led_w, bar_h), radius=[dp(3)]))
                else:
                    self._hw_group.add(Color(0.10, 0.12, 0.18, 0.92))
                    self._hw_group.add(RoundedRectangle(pos=(lx, bar_y), size=(led_w, bar_h), radius=[dp(3)]))
                    self._hw_group.add(Color(0.32, 0.36, 0.46, 0.65))
                    self._hw_group.add(Line(rounded_rectangle=(lx, bar_y, led_w, bar_h, dp(3)), width=1.0))
            return

        if self.mod_id == "step_sequencer" or m_seq4:
            active_step = int(m_seq4.group(1)) if m_seq4 else 1
            n_steps = 4
            bar_x = cap_x + dp(10)
            bar_w = max(dp(36), cap_w - dp(20))
            bar_y = cap_y + dp(7)
            bar_h = dp(12)
            gap = dp(4)
            pad_w = max(dp(6), (bar_w - gap * (n_steps - 1)) / n_steps)
            for i in range(n_steps):
                px = bar_x + i * (pad_w + gap)
                if (i + 1) == active_step:
                    self._hw_group.add(Color(0.18, 1.0, 0.68, 0.36))
                    self._hw_group.add(RoundedRectangle(pos=(px - dp(1.5), bar_y - dp(1.5)), size=(pad_w + dp(3), bar_h + dp(3)), radius=[dp(4)]))
                    self._hw_group.add(Color(0.24, 1.0, 0.72, 1.0))
                    self._hw_group.add(RoundedRectangle(pos=(px, bar_y), size=(pad_w, bar_h), radius=[dp(3)]))
                    self._hw_group.add(Color(0.95, 1.0, 0.98, 0.9))
                    self._hw_group.add(Line(rounded_rectangle=(px, bar_y, pad_w, bar_h, dp(3)), width=1.1))
                else:
                    self._hw_group.add(Color(0.10, 0.14, 0.18, 0.90))
                    self._hw_group.add(RoundedRectangle(pos=(px, bar_y), size=(pad_w, bar_h), radius=[dp(3)]))
                    self._hw_group.add(Color(0.24, 0.42, 0.36, 0.7))
                    self._hw_group.add(Line(rounded_rectangle=(px, bar_y, pad_w, bar_h, dp(3)), width=1.0))
            return

        if self.mod_id == "signal_scope" or len(self._trace) >= 2:
            bar_x = cap_x + dp(10)
            bar_w = max(dp(36), cap_w - dp(20))
            bar_y = cap_y + dp(6)
            bar_h = dp(17)
            self._hw_group.add(Color(0.03, 0.05, 0.08, 0.94))
            self._hw_group.add(RoundedRectangle(pos=(bar_x, bar_y), size=(bar_w, bar_h), radius=[dp(4)]))
            self._hw_group.add(Color(accent[0], accent[1], accent[2], 0.45))
            self._hw_group.add(Line(rounded_rectangle=(bar_x, bar_y, bar_w, bar_h, dp(4)), width=1.0))

            pts_data = (self._trace or [0] * 16)[-16:]
            if len(pts_data) < 2:
                pts_data = [0, 0]
            y_lo = bar_y + dp(3)
            y_hi = bar_y + bar_h - dp(3)
            dx = (bar_w - dp(6)) / float(max(1, len(pts_data) - 1))
            w_pts = []
            for idx_s, sv in enumerate(pts_data):
                sx = bar_x + dp(3) + idx_s * dx
                sy = y_hi if sv else y_lo
                if w_pts and abs(w_pts[-1] - sy) > 0.5:
                    w_pts.extend([sx, w_pts[-1], sx, sy])
                else:
                    w_pts.extend([sx, sy])
            self._hw_group.add(Color(*accent))
            self._hw_group.add(Line(points=w_pts, width=1.4))
            return

        if arch == "switch":
            rw = min(dp(42), max(dp(28), cap_w * 0.34))
            rh = dp(16)
            rx = cap_x + dp(10)
            ry = cap_y + dp(8)
            self._hw_group.add(
                Color(*(accent[0] * 0.35, accent[1] * 0.35, accent[2] * 0.35, 1.0) if self._active else (0.04, 0.05, 0.08, 0.96))
            )
            self._hw_group.add(RoundedRectangle(pos=(rx, ry), size=(rw, rh), radius=[dp(8)]))
            self._hw_group.add(Color(*(accent if self._active else (0.36, 0.42, 0.52, 0.85))))
            self._hw_group.add(Line(rounded_rectangle=(rx, ry, rw, rh, dp(8)), width=1.1))

            knob_d = rh - dp(4)
            kx = (rx + rw - knob_d - dp(2)) if self._active else (rx + dp(2))
            self._hw_group.add(Color(*(accent if self._active else (0.55, 0.60, 0.70, 0.95))))
            self._hw_group.add(Ellipse(pos=(kx, ry + dp(2)), size=(knob_d, knob_d)))

            if self.mod_id == "copper_loop":
                ring_r = dp(8)
                rcx = min(cap_x + cap_w - dp(46), rx + rw + dp(16))
                rcy = ry + rh * 0.5
                if rcx - ring_r > rx + rw + dp(2):
                    self._hw_group.add(Color(0.84, 0.54, 0.22, 0.85))
                    self._hw_group.add(Line(circle=(rcx, rcy, ring_r), width=1.5))
                    ang = 2.0 * math.pi * ((self._anim_phase % 12) / 12.0)
                    ex = rcx + math.cos(ang) * ring_r - dp(2.8)
                    ey = rcy + math.sin(ang) * ring_r - dp(2.8)
                    self._hw_group.add(Color(*(0.14, 0.98, 1.0, 1.0) if self._active else (0.94, 0.60, 0.22, 0.8)))
                    self._hw_group.add(Ellipse(pos=(ex, ey), size=(dp(5.6), dp(5.6))))

        elif arch == "meter":
            n_segs = 8
            bar_x = cap_x + dp(10)
            bar_w = max(dp(36), cap_w - dp(20))
            bar_y = cap_y + dp(8)
            bar_h = dp(7)
            gap = dp(2.5)
            seg_w = max(dp(2.0), (bar_w - gap * (n_segs - 1)) / n_segs)
            lit = int(round(max(0.0, min(1.0, self._level)) * n_segs))
            if self._level > 0.02 and lit == 0:
                lit = 1
            for i in range(n_segs):
                sx = bar_x + i * (seg_w + gap)
                if i < lit:
                    if i >= 7:
                        col = (1.0, 0.36, 0.32, 1.0)
                    elif i >= 5:
                        col = (1.0, 0.72, 0.16, 1.0)
                    else:
                        col = accent
                else:
                    col = (0.12, 0.15, 0.21, 0.88)
                self._hw_group.add(Color(*col))
                self._hw_group.add(RoundedRectangle(pos=(sx, bar_y), size=(seg_w, bar_h), radius=[dp(2)]))

        elif self._oled_box is None:
            # Drum-pad recessed readout frame (skipped when hero OLED frame is already drawn)
            px = cap_x + dp(10)
            py = cap_y + dp(7)
            pw = max(dp(30), cap_w - dp(20))
            ph = dp(20)
            self._hw_group.add(Color(0.04, 0.05, 0.08, 0.72))
            self._hw_group.add(RoundedRectangle(pos=(px, py), size=(pw, ph), radius=[dp(6)]))
            self._hw_group.add(Color(*(accent if self._active else (0.30, 0.35, 0.45, 0.65))))
            self._hw_group.add(Line(rounded_rectangle=(px, py, pw, ph, dp(6)), width=1.0))

    def _update_badge(self, inst, _val):
        x, y = inst.pos
        w, h = inst.size

        if self.compact_dock:
            lift = dp(0.5) if self._is_pressed else dp(2.0)
            cap_x = x + dp(1)
            cap_w = max(dp(20), w - dp(2))
            cap_y = y + lift
            cap_h = max(dp(18), h - dp(3))
            self._well_rect.pos = (cap_x, y)
            self._well_rect.size = (cap_w, cap_h)
            self.bg_rect.pos = (cap_x, cap_y)
            self.bg_rect.size = (cap_w, cap_h)
            self.border_line.rounded_rectangle = (cap_x, cap_y, cap_w, cap_h, dp(10))
            self._rim_line.points = [cap_x + dp(8), cap_y + cap_h - dp(1.2), cap_x + cap_w - dp(8), cap_y + cap_h - dp(1.2)]
            self._led_dot.pos = (cap_x + dp(7), cap_y + cap_h * 0.5 - dp(2.5))
            self._led_dot.size = (dp(5), dp(5))
            self.lbl_symbol.opacity = 0.0
            self.lbl_readout.opacity = 0.0
            if cap_w < dp(105):
                # Mobile dock: single crisp label without awkward ellipsis truncation
                self.lbl_monogram.opacity = 0.0
                self.lbl_title.opacity = 1.0
                self.lbl_title.font_size = "11sp"
                self.lbl_title.halign = "center"
                self.lbl_title.max_lines = 1
                self.lbl_title.size = (max(dp(24), cap_w - dp(16)), cap_h - dp(4))
                self.lbl_title.pos = (cap_x + dp(12), cap_y + dp(2))
            else:
                self.lbl_monogram.opacity = 1.0
                self.lbl_monogram.font_size = "10sp"
                self.lbl_monogram.halign = "center"
                self.lbl_monogram.size = (dp(34), dp(16))
                self.lbl_monogram.pos = (cap_x + dp(14), cap_y + (cap_h - dp(16)) * 0.5)
                self.lbl_title.opacity = 1.0
                self.lbl_title.font_size = "11sp"
                self.lbl_title.halign = "left"
                self.lbl_title.size = (max(dp(16), cap_w - dp(52)), cap_h - dp(4))
                self.lbl_title.pos = (cap_x + dp(48), cap_y + dp(2))
            self._hw_group.clear()
            return

        if not self._show_tactile_chrome:
            lift = 0.0 if self._is_pressed else dp(2.0)
            cap_y = y + lift
            cap_h = max(dp(16), h - dp(2.0))
            self._well_rect.pos = (x, y - dp(1))
            self._well_rect.size = (w, cap_h)
            self.bg_rect.pos = (x, cap_y)
            self.bg_rect.size = (w, cap_h)
            self.border_line.rounded_rectangle = (x, cap_y, w, cap_h, dp(14))
            self._rim_line.points = [x + dp(10), cap_y + cap_h - dp(1.2), x + w - dp(10), cap_y + cap_h - dp(1.2)]
            self.lbl_symbol.opacity = 1.0
            self.lbl_symbol.pos = (x + (w - self.lbl_symbol.width) * 0.5, cap_y + cap_h - dp(18))
            self.lbl_monogram.opacity = 1.0
            self.lbl_monogram.font_size = "14sp"
            self.lbl_monogram.halign = "center"
            self.lbl_monogram.size = (dp(56), dp(22))
            self.lbl_monogram.pos = (x + (w - self.lbl_monogram.width) * 0.5, cap_y + dp(10))
            self.lbl_readout.opacity = 0.0
            self._hw_group.clear()
            return

        # Clean Apps-First Home Card Layout (no PCB pin stubs, no fake OFF switches)
        if self.app_card_mode:
            lift = dp(0.5) if self._is_pressed else dp(2.5)
            cap_x = x + dp(2)
            cap_w = max(dp(24), w - dp(4))
            cap_y = y + lift
            cap_h = max(dp(24), h - dp(4))
            rad = min(dp(14), max(dp(8), cap_h * 0.14))

            self._well_rect.pos = (cap_x, y)
            self._well_rect.size = (cap_w, cap_h)
            self._well_rect.radius = [rad]
            self.bg_rect.pos = (cap_x, cap_y)
            self.bg_rect.size = (cap_w, cap_h)
            self.bg_rect.radius = [rad]
            self.border_line.rounded_rectangle = (cap_x, cap_y, cap_w, cap_h, rad)
            self._rim_line.points = [cap_x + dp(12), cap_y + cap_h - dp(1.4), cap_x + cap_w - dp(12), cap_y + cap_h - dp(1.4)]

            # Top row: accent dot + bold monogram badge
            self._led_dot.pos = (cap_x + dp(10), cap_y + cap_h - dp(16))
            self._led_dot.size = (dp(8), dp(8))
            self._led_halo.pos = (cap_x + dp(8), cap_y + cap_h - dp(18))
            self._led_halo.size = (dp(12), dp(12))

            self.lbl_symbol.opacity = 0.0
            self.lbl_monogram.opacity = 1.0
            sym = self.meta.get("symbol", "")
            bdg = self.meta.get("badge", "APP")
            self.lbl_monogram.text = f"{sym} {bdg}" if len(sym) <= 2 else bdg
            self.lbl_monogram.font_size = "11sp" if cap_w >= dp(100) else "9sp"
            self.lbl_monogram.halign = "left"
            self.lbl_monogram.size = (max(dp(24), cap_w - dp(30)), dp(18))
            self.lbl_monogram.pos = (cap_x + dp(22), cap_y + cap_h - dp(21))

            # Center: crisp 2-line app title
            self.lbl_title.opacity = 1.0
            self.lbl_title.font_size = "13sp" if cap_w >= dp(110) else "11sp"
            self.lbl_title.halign = "center"
            self.lbl_title.max_lines = 2
            self.lbl_title.size = (max(dp(28), cap_w - dp(14)), max(dp(28), cap_h * 0.42))
            self.lbl_title.pos = (cap_x + dp(7), cap_y + cap_h * 0.30)

            # Bottom: live sensor readout pill if numeric sensor tool, otherwise subtle category label
            ro_clean = (self._readout or "").strip()
            is_sensor_val = (
                self.mod_id in ("spirit_level", "level", "compass", "decibel_meter", "decibel", "lux_meter", "pitch_tuner")
                and bool(ro_clean)
                and ro_clean.upper() not in ("ON", "OFF", "READY", "IDLE")
            )
            self.lbl_readout.opacity = 1.0
            self._oled_box = None
            if is_sensor_val:
                self.lbl_readout.text = ro_clean
                self.lbl_readout.font_size = "12sp"
                self.lbl_readout.color = self.meta["accent"]
                ox, ow, oh, oy = cap_x + dp(10), max(dp(28), cap_w - dp(20)), dp(22), cap_y + dp(8)
                self.lbl_readout.halign = "center"
                self.lbl_readout.size = (ow, oh)
                self.lbl_readout.pos = (ox, oy)
                self._oled_box = (ox, oy, ow, oh)
            else:
                self.lbl_readout.text = self.app_category
                self.lbl_readout.font_size = "9sp"
                self.lbl_readout.color = (0.62, 0.70, 0.80, 0.85)
                self.lbl_readout.halign = "center"
                self.lbl_readout.size = (max(dp(28), cap_w - dp(16)), dp(16))
                self.lbl_readout.pos = (cap_x + dp(8), cap_y + dp(8))

            self._rebuild_hw_graphics(cap_x, cap_y, cap_w, cap_h)
            return

        # Full-tile Backlit Hardware Pad Layout
        compact_zoom = h < dp(105) or w < dp(105)
        lift = dp(0.5) if self._is_pressed else (dp(2.5) if compact_zoom else dp(4.0))
        cap_x = x + dp(2)
        cap_w = max(dp(24), w - dp(4))
        cap_y = y + lift
        cap_h = max(dp(24), h - (dp(3.5) if compact_zoom else dp(5)))
        rad = min(dp(13), max(dp(6), cap_h * 0.14))

        self._well_rect.pos = (cap_x, y)
        self._well_rect.size = (cap_w, cap_h)
        self._well_rect.radius = [rad]

        # Left & right copper edge pin tabs (enlarged patch jacks when X-RAY mode is active)
        pin_h = min(dp(28), max(dp(12), cap_h * 0.28)) if self._xray_mode else min(dp(20), max(dp(8), cap_h * 0.22))
        pin_w = dp(8) if self._xray_mode else dp(5)
        pin_y = y + (h - pin_h) * 0.5
        self._pin_in_rect.pos = (x - dp(2.0), pin_y)
        self._pin_in_rect.size = (pin_w, pin_h)
        self._pin_out_rect.pos = (x + w - pin_w + dp(2.0), pin_y)
        self._pin_out_rect.size = (pin_w, pin_h)

        # Raised keycap surface & upper bevel rim
        self.bg_rect.pos = (cap_x, cap_y)
        self.bg_rect.size = (cap_w, cap_h)
        self.bg_rect.radius = [rad]
        self.border_line.rounded_rectangle = (cap_x, cap_y, cap_w, cap_h, rad)
        self._rim_line.points = [cap_x + dp(10), cap_y + cap_h - dp(1.4), cap_x + cap_w - dp(10), cap_y + cap_h - dp(1.4)]

        # Top-left Status LED bar
        led_w = min(dp(22), max(dp(10), cap_w * 0.18))
        led_h = dp(4) if compact_zoom else dp(5)
        led_x = cap_x + (dp(7) if compact_zoom else dp(10))
        led_y = cap_y + cap_h - (dp(11) if compact_zoom else dp(14))
        self._led_dot.pos = (led_x, led_y)
        self._led_dot.size = (led_w, led_h)
        self._led_halo.pos = (led_x - dp(3), led_y - dp(2.5))
        self._led_halo.size = (led_w + dp(6), led_h + dp(5))

        # Top-right Expand corner pill
        ex_s = min(dp(22), max(dp(14), cap_h * 0.20))
        ex_x = cap_x + cap_w - ex_s - dp(5)
        ex_y = cap_y + cap_h - ex_s - dp(4)
        self._exp_bg.pos = (ex_x, ex_y)
        self._exp_bg.size = (ex_s, ex_s)
        ax1, ay1 = ex_x + dp(4), ex_y + dp(4)
        ax2, ay2 = ex_x + ex_s - dp(3.5), ex_y + ex_s - dp(3.5)
        self._exp_arrow_1.points = [ax1, ay1, ax2, ay2]
        self._exp_arrow_2.points = [ax2 - dp(5), ay2, ax2, ay2, ax2, ay2 - dp(5)]

        # Monogram badge beside LED bar
        self.lbl_symbol.opacity = 0.0
        self.lbl_monogram.opacity = 1.0
        self.lbl_monogram.font_size = "11sp" if cap_w >= dp(120) else ("9sp" if cap_w >= dp(88) else "8sp")
        self.lbl_monogram.halign = "left"
        badge_x = led_x + led_w + dp(5)
        badge_w = max(dp(18), ex_x - badge_x - dp(3))
        self.lbl_monogram.size = (badge_w, dp(14) if compact_zoom else dp(16))
        self.lbl_monogram.pos = (badge_x, cap_y + cap_h - (dp(16) if compact_zoom else dp(19)))

        ro_clean = (self._readout or "").strip()
        is_hero_val = bool(ro_clean) and ro_clean.upper() not in ("ON", "OFF", "READY", "RUN", "PAUSED", "IDLE")
        is_special_leds = (
            self.mod_id in ("binary_counter", "step_sequencer")
            or bool(re.fullmatch(r"[01]{4}:\d+", ro_clean))
            or bool(re.fullmatch(r"S[1-4]", ro_clean))
        )

        # App Name in upper-middle or middle band of keycap
        self.lbl_title.opacity = 1.0
        if is_hero_val or is_special_leds:
            title_h = max(dp(15), cap_h * 0.24)
            self.lbl_title.font_size = "12sp" if cap_w >= dp(120) else ("10sp" if cap_w >= dp(88) else "9sp")
            self.lbl_title.halign = "center"
            self.lbl_title.size = (max(dp(28), cap_w - dp(12)), title_h)
            title_min_y = cap_y + (dp(28) if compact_zoom else dp(48))
            top_pad = dp(17) if compact_zoom else dp(21)
            self.lbl_title.pos = (cap_x + dp(6), max(title_min_y, cap_y + cap_h - top_pad - title_h))
        else:
            self.lbl_title.font_size = "14sp" if cap_w >= dp(145) else ("12sp" if cap_w >= dp(105) else ("10sp" if cap_w >= dp(82) else "9sp"))
            self.lbl_title.halign = "center"
            title_h = max(dp(18), cap_h * 0.36)
            self.lbl_title.size = (max(dp(28), cap_w - dp(12)), title_h)
            self.lbl_title.pos = (cap_x + dp(6), cap_y + cap_h * (0.34 if compact_zoom else 0.36))

        # Bottom hardware widget + OLED hero readout
        self.lbl_readout.opacity = 1.0
        self._oled_box = None
        if self._archetype == "switch" and not is_hero_val:
            self.lbl_readout.font_size = "11sp" if cap_w >= dp(120) else "9sp"
            rw = min(dp(42), max(dp(24), cap_w * 0.34))
            rx = cap_x + (dp(7) if compact_zoom else dp(10))
            read_x = rx + rw + dp(4)
            read_w = max(dp(20), cap_x + cap_w - read_x - dp(7))
            self.lbl_readout.halign = "right"
            self.lbl_readout.size = (read_w, dp(16) if compact_zoom else dp(18))
            self.lbl_readout.pos = (read_x, cap_y + (dp(5) if compact_zoom else dp(7)))
        elif is_hero_val or is_special_leds:
            hero_sz = "18sp" if cap_w >= dp(145) else ("15sp" if cap_w >= dp(105) else ("12sp" if cap_w >= dp(82) else "10sp"))
            self.lbl_readout.font_size = hero_sz if is_hero_val else ("11sp" if cap_w >= dp(120) else "9sp")
            self.lbl_readout.halign = "center"
            ox = cap_x + (dp(6) if compact_zoom else dp(10))
            ow = max(dp(28), cap_w - (dp(12) if compact_zoom else dp(20)))
            oh = (dp(17) if compact_zoom else dp(24)) if is_hero_val else (dp(15) if compact_zoom else dp(18))
            oy = cap_y + ((dp(5) if compact_zoom else dp(8)) if (self._archetype == "pad" and not is_special_leds) else (dp(18) if compact_zoom else dp(24)))
            self.lbl_readout.size = (ow, oh)
            self.lbl_readout.pos = (ox, oy)
            if is_hero_val:
                self._oled_box = (ox, oy, ow, oh)
        elif self._archetype == "meter":
            self.lbl_readout.font_size = "11sp" if cap_w >= dp(120) else "9sp"
            self.lbl_readout.halign = "center"
            self.lbl_readout.size = (max(dp(28), cap_w - dp(12)), dp(15) if compact_zoom else dp(18))
            self.lbl_readout.pos = (cap_x + dp(6), cap_y + (dp(14) if compact_zoom else dp(17)))
        else:
            self.lbl_readout.font_size = "11sp" if cap_w >= dp(120) else "9sp"
            self.lbl_readout.halign = "center"
            self.lbl_readout.size = (max(dp(28), cap_w - dp(16)), dp(15) if compact_zoom else dp(18))
            self.lbl_readout.pos = (cap_x + dp(8), cap_y + (dp(5) if compact_zoom else dp(8)))

        self._rebuild_hw_graphics(cap_x, cap_y, cap_w, cap_h)

    def _refresh_visuals(self):
        base_bg = self.meta["bg"]
        accent = self.meta["accent"]
        border = self.meta["border"]
        gunmetal = (0.09, 0.105, 0.14, 1.0)

        if self.compact_dock:
            self.bg_color.rgba = _mix_color(gunmetal, base_bg, 0.65)
            self.border_color.rgba = (border[0], border[1], border[2], 0.85)
            self.border_line.width = 1.6 if self._is_pressed else 1.2
            self._rim_col.rgba = (1.0, 1.0, 1.0, 0.12)
            self._led_col.rgba = accent
            self._led_halo_col.rgba = (0.0, 0.0, 0.0, 0.0)
            self._pin_in_col.rgba = (0.0, 0.0, 0.0, 0.0)
            self._pin_out_col.rgba = (0.0, 0.0, 0.0, 0.0)
            self._exp_bg_col.rgba = (0.0, 0.0, 0.0, 0.0)
            self._exp_icon_col.rgba = (0.0, 0.0, 0.0, 0.0)
            self.lbl_readout.text = ""
        elif self._show_tactile_chrome and self.app_card_mode:
            self.bg_color.rgba = _mix_color(gunmetal, base_bg, 0.55)
            self.border_color.rgba = accent if self._is_pressed else (border[0], border[1], border[2], 0.72)
            self.border_line.width = 2.0 if self._is_pressed else 1.3
            self._rim_col.rgba = (1.0, 1.0, 1.0, 0.14)
            self._led_col.rgba = accent
            self._led_halo_col.rgba = (accent[0], accent[1], accent[2], 0.25)
            self._pin_in_col.rgba = (0.0, 0.0, 0.0, 0.0)
            self._pin_out_col.rgba = (0.0, 0.0, 0.0, 0.0)
            self._exp_bg_col.rgba = (0.0, 0.0, 0.0, 0.0)
            self._exp_icon_col.rgba = (0.0, 0.0, 0.0, 0.0)
        elif self._show_tactile_chrome:
            if self._active:
                self.bg_color.rgba = _mix_color((0.06, 0.08, 0.11, 1.0), accent, 0.34)
                self.border_color.rgba = accent
                self.border_line.width = 2.4 if self._is_pressed else 2.0
                self._rim_col.rgba = (1.0, 1.0, 1.0, 0.24)
                self._led_col.rgba = accent
                self._led_halo_col.rgba = (accent[0], accent[1], accent[2], 0.38)
            else:
                self.bg_color.rgba = _mix_color(gunmetal, accent, 0.12)
                self.border_color.rgba = (border[0], border[1], border[2], 0.68)
                self.border_line.width = 1.9 if self._is_pressed else 1.3
                self._rim_col.rgba = (1.0, 1.0, 1.0, 0.11)
                self._led_col.rgba = (0.24, 0.28, 0.36, 0.92)
                self._led_halo_col.rgba = (0.0, 0.0, 0.0, 0.0)

            if self._xray_mode:
                self._pin_in_col.rgba = (0.14, 0.96, 1.0, 1.0) if self._in_flash else (0.18, 0.78, 0.92, 0.92)
                self._pin_out_col.rgba = (1.0, 0.86, 0.24, 1.0) if self._out_flash else (0.98, 0.68, 0.22, 0.94)
            else:
                self._pin_in_col.rgba = (0.12, 0.96, 1.0, 1.0) if self._in_flash else (0.76, 0.48, 0.20, 0.68)
                self._pin_out_col.rgba = (1.0, 0.80, 0.22, 1.0) if self._out_flash else (0.76, 0.48, 0.20, 0.68)
            self._exp_bg_col.rgba = (0.14, 0.19, 0.30, 0.90)
            self._exp_icon_col.rgba = (0.78, 0.94, 1.0, 0.95)
            self.lbl_readout.text = self._readout
            self.lbl_readout.color = accent if self._active else (0.76, 0.82, 0.90, 0.92)
        else:
            self.bg_color.rgba = base_bg
            self.border_color.rgba = border
            self.border_line.width = 2.0 if self._is_pressed else 1.4
            self._rim_col.rgba = (1.0, 1.0, 1.0, 0.12)
            self._led_col.rgba = (0.0, 0.0, 0.0, 0.0)
            self._led_halo_col.rgba = (0.0, 0.0, 0.0, 0.0)
            self._pin_in_col.rgba = (0.0, 0.0, 0.0, 0.0)
            self._pin_out_col.rgba = (0.0, 0.0, 0.0, 0.0)
            self._exp_bg_col.rgba = (0.0, 0.0, 0.0, 0.0)
            self._exp_icon_col.rgba = (0.0, 0.0, 0.0, 0.0)
            self.lbl_readout.text = ""

        self._update_badge(self.icon_badge, self.icon_badge.size)

    def set_xray_mode(self, enabled):
        self._xray_mode = bool(enabled)
        self._refresh_visuals()

    def advance_anim_tick(self):
        self._anim_phase = (self._anim_phase + 1) % 12
        if self._show_tactile_chrome and self.mod_id == "copper_loop":
            self._update_badge(self.icon_badge, self.icon_badge.size)

    def apply_visual_state(self, state_dict):
        if not isinstance(state_dict, dict):
            return
        self._active = bool(state_dict.get("active", False))
        self._readout = str(state_dict.get("readout", ""))
        if "archetype" in state_dict:
            self._archetype = str(state_dict["archetype"])
        if "level" in state_dict:
            try:
                self._level = float(state_dict["level"])
            except (TypeError, ValueError):
                pass
        self._in_flash = bool(state_dict.get("in_flash", False))
        self._out_flash = bool(state_dict.get("out_flash", False))
        if "trace" in state_dict and isinstance(state_dict["trace"], (list, tuple)):
            self._trace = list(state_dict["trace"])
        self._refresh_visuals()

    def _set_pressed(self, pressed):
        self._is_pressed = bool(pressed)
        self._refresh_visuals()

    def _is_in_expand_corner(self, pos):
        if not self._show_tactile_chrome:
            return False
        lx, ly = self.icon_badge.to_widget(*pos)
        hit_s = min(dp(32), max(dp(22), self.icon_badge.width * 0.34), max(dp(22), self.icon_badge.height * 0.34))
        return (
            self.icon_badge.right - hit_s <= lx <= self.icon_badge.right + dp(4)
            and self.icon_badge.top - hit_s <= ly <= self.icon_badge.top + dp(4)
        )

    def _to_launcher_pos(self, pos):
        ls = self.launcher_screen
        if ls is not None and getattr(ls, "root_float", None) is not None and self.parent is not None:
            try:
                wx, wy = self.to_window(*pos)
                return ls.root_float.to_widget(wx, wy)
            except Exception:
                pass
        return tuple(pos)

    def on_touch_down(self, touch):
        if getattr(touch, "is_mouse_scrolling", False):
            return super().on_touch_down(touch)
        if not self.collide_point(*touch.pos):
            return super().on_touch_down(touch)

        if getattr(touch, "button", None) == "right" and self.descriptor and not self.compact_dock and self.launcher_screen:
            from ui.modals import AppContextModal
            AppContextModal(self.descriptor, is_pinned=self.is_home, launcher_screen=self.launcher_screen).open()
            return True

        touch.grab(self)
        self.touch_start_time = time.time()
        self.touch_start_pos = tuple(touch.pos)
        self._drag_start_launcher_pos = self._to_launcher_pos(touch.pos)
        self.is_dragging = False
        self._set_pressed(True)
        if self.descriptor is not None and not self.compact_dock and not self._is_in_expand_corner(touch.pos):
            self.long_press_event = Clock.schedule_once(lambda _dt, t=touch: self._on_long_press(t), 0.22)
        return True

    def on_touch_move(self, touch):
        if touch.grab_current is self:
            dx = abs(touch.pos[0] - self.touch_start_pos[0])
            dy = abs(touch.pos[1] - self.touch_start_pos[1])
            dist = (dx * dx + dy * dy) ** 0.5

            if not self.is_dragging:
                can_drag = bool(
                    self.descriptor is not None
                    and not self.compact_dock
                    and self.launcher_screen is not None
                    and not self._is_in_expand_corner(self.touch_start_pos)
                )
                start_direct = False
                yield_scroll = False
                if can_drag:
                    if self.is_home:
                        scroll_needed = bool(
                            getattr(getattr(self.launcher_screen, "home_scroll", None), "do_scroll_y", False)
                        )
                        if (not scroll_needed and dist > dp(10)) or (scroll_needed and dx > dp(12) and dx >= dy * 0.9):
                            start_direct = True
                        elif scroll_needed and dy > dp(14) and dy > dx:
                            yield_scroll = True
                    else:
                        if dx > dp(14) and dx > dy * 1.15:
                            start_direct = True
                        elif dy > dp(14) and dy >= dx:
                            yield_scroll = True
                elif dx > dp(14) or dy > dp(14):
                    yield_scroll = True

                if yield_scroll:
                    if self.long_press_event:
                        self.long_press_event.cancel()
                        self.long_press_event = None
                    self._set_pressed(False)
                    touch.ungrab(self)
                    return False

                if start_direct:
                    if self.long_press_event:
                        self.long_press_event.cancel()
                        self.long_press_event = None
                    self.is_dragging = True
                    self._set_pressed(False)
                    if getattr(self.launcher_screen, "app_manager", None) and self.launcher_screen.app_manager.hardware:
                        try:
                            self.launcher_screen.app_manager.hardware.vibrate(25)
                        except Exception:
                            pass
                    l_pos = self._to_launcher_pos(touch.pos)
                    self.launcher_screen.start_drag(self, l_pos)
                    self.launcher_screen.update_drag_ghost(l_pos)
                    return True

            if self.is_dragging and self.launcher_screen:
                self.launcher_screen.update_drag_ghost(self._to_launcher_pos(touch.pos))
            return True
        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        if touch.grab_current is self:
            touch.ungrab(self)
            self._set_pressed(False)
            if self.long_press_event:
                self.long_press_event.cancel()
                self.long_press_event = None

            if self.is_dragging:
                self.is_dragging = False
                self._last_tap_ts = 0.0
                end_pos = self._to_launcher_pos(touch.pos)
                start_l = getattr(self, "_drag_start_launcher_pos", self.touch_start_pos)
                moved_dist = (
                    (end_pos[0] - start_l[0]) ** 2
                    + (end_pos[1] - start_l[1]) ** 2
                ) ** 0.5
                if self.launcher_screen:
                    self.launcher_screen.finish_drag(self, end_pos, moved_dist=moved_dist)
                return True

            if self.collide_point(*touch.pos):
                if self._show_tactile_chrome:
                    if not self.app_card_mode and self._is_in_expand_corner(touch.pos):
                        self._last_tap_ts = 0.0
                        self._on_double_tap()
                        return True
                    now = time.time()
                    is_dbl = bool(getattr(touch, "is_double_tap", False)) or (now - self._last_tap_ts) < 0.30
                    if is_dbl:
                        self._last_tap_ts = 0.0
                        if self.launcher_screen and getattr(self.launcher_screen, "deck_controller", None):
                            self.launcher_screen.deck_controller.undo_last_tap(self.descriptor.id)
                        self._on_double_tap()
                    else:
                        self._last_tap_ts = now
                        if self.launcher_screen and hasattr(self.launcher_screen, "on_tactile_tile_tap"):
                            self.launcher_screen.on_tactile_tile_tap(self.descriptor)
                    return True

                if self.descriptor and not self.compact_dock:
                    now = time.time()
                    is_dbl = bool(getattr(touch, "is_double_tap", False)) or (now - self._last_tap_ts) < 0.30
                    if is_dbl:
                        if self._pending_single_tap_ev:
                            self._pending_single_tap_ev.cancel()
                            self._pending_single_tap_ev = None
                        self._last_tap_ts = 0.0
                        self._on_double_tap()
                    else:
                        self._last_tap_ts = now
                        if self._pending_single_tap_ev:
                            self._pending_single_tap_ev.cancel()
                        self._pending_single_tap_ev = Clock.schedule_once(
                            lambda _dt: self._fire_delayed_single_tap(), 0.28
                        )
                else:
                    self._on_tap()
            return True
        return super().on_touch_up(touch)

    def _fire_delayed_single_tap(self):
        self._pending_single_tap_ev = None
        self._on_tap()

    def _on_double_tap(self):
        if self.launcher_screen and self.descriptor:
            self.launcher_screen.expand_widget_card(self.descriptor, source_widget=self.icon_badge)

    def _on_long_press(self, touch):
        self.long_press_event = None
        self.is_dragging = True
        self._set_pressed(False)

        if self.launcher_screen and self.launcher_screen.app_manager.hardware:
            self.launcher_screen.app_manager.hardware.vibrate(35)

        if self.launcher_screen:
            self.launcher_screen.start_drag(self, self._to_launcher_pos(touch.pos))

    def _on_tap(self):
        if not self.launcher_screen:
            return

        if self.system_shortcut:
            s_id = self.system_shortcut.get("id")
            if s_id == "agent":
                setattr(self.launcher_screen.manager, "current", "agent")
            elif s_id == "forge":
                setattr(self.launcher_screen.manager, "current", "forge")
            elif s_id == "pcb_lab":
                if self.launcher_screen.manager and self.launcher_screen.manager.has_screen("pcb_lab"):
                    setattr(self.launcher_screen.manager, "current", "pcb_lab")
            elif s_id == "new_chip":
                self.launcher_screen.prompt_new_chip()
            elif s_id == "settings":
                self.launcher_screen.on_nav_update_pressed()
            elif s_id == "hub":
                from ui.modals import CommunityHubModal
                CommunityHubModal(self.launcher_screen.app_manager).open()
            return

        if self.descriptor:
            self.launcher_screen.app_manager.launch_module(self.descriptor)
