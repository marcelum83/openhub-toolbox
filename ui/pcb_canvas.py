"""
OpenHub Copper Wireworld+ PCB Canvas & Interactive Studio Panel.

Renders any `WireworldEngine` as a dark emerald/obsidian printed circuit board
with etched copper traces, glowing cyan Electron Heads, fiery amber Electron
Tails, gold/cyan pin solder pads, and tactile IC tile packages.

Reused identically on BOTH the Whole-Deck PCB (back of Home Matrix) and the
Per-Tile Internal PCB (back of expanded WidgetCardOverlay).
"""
from kivy.clock import Clock
from kivy.core.text import Label as CoreLabel
from kivy.graphics import Color, Ellipse, Line, Rectangle, RoundedRectangle
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView
from kivy.uix.widget import Widget

from core.wireworld import (
    COPPER,
    DICE_SIDES,
    EMPTY,
    HEAD,
    PROBE_COLORS,
    TAIL,
    THRESHOLD_OPS,
    TILE_BODY,
    TILE_PRESETS,
    TONE_PRESET_HZ,
    TONE_SCALES,
    TONE_SCALE_LABELS,
    _clean_ascii,
    _format_math_badge,
    _format_threshold_badge,
)

# Color tokens for etched PCB visuals
PCB_BG = (0.03, 0.07, 0.055, 1.0)
PCB_BORDER = (0.14, 0.36, 0.26, 0.90)
PCB_GRID_LINE = (0.07, 0.16, 0.12, 0.55)
COPPER_COLOR = (0.80, 0.50, 0.20, 0.92)
COPPER_TRACE = (0.72, 0.44, 0.17, 0.88)
HEAD_COLOR = (0.12, 0.96, 1.0, 1.0)
HEAD_AURA = (0.10, 0.90, 1.0, 0.28)
TAIL_COLOR = (1.0, 0.42, 0.14, 1.0)
TILE_FILL = (0.08, 0.11, 0.16, 0.98)

TOOL_COLORS = {
    "wire": (0.85, 0.55, 0.22, 1.0),
    "spark": (0.12, 0.94, 1.0, 1.0),
    "probe": (0.98, 0.42, 0.88, 1.0),
    "erase": (0.92, 0.34, 0.30, 1.0),
    "move": (0.54, 0.78, 0.98, 1.0),
    "select": (0.24, 0.94, 0.72, 1.0),
    "place": (0.28, 0.88, 0.52, 1.0),
}


def _short_pin_name(name):
    raw = _clean_ascii(name, "PIN").upper()
    if raw == "IN_A":
        return "A"
    if raw == "IN_B":
        return "B"
    if raw == "TRIG":
        return "TRG"
    return raw[:3]


class WireworldPCBCanvas(Widget):
    """Interactive copper-trace & Wireworld+ tile grid renderer/editor."""

    def __init__(
        self,
        engine,
        on_select_tile=None,
        on_circuit_changed=None,
        on_status=None,
        on_enter_tile=None,
        on_selection_changed=None,
        on_probes_changed=None,
        chip_library_getter=None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.engine = engine
        self.on_select_tile = on_select_tile
        self.on_circuit_changed = on_circuit_changed
        self.on_status = on_status
        self.on_enter_tile = on_enter_tile
        self.on_selection_changed = on_selection_changed
        self.on_probes_changed = on_probes_changed
        self.chip_library_getter = chip_library_getter

        self.tool = "wire"  # wire, spark, erase, move, select, place
        self.place_kind = "clock"  # preset kind or "__ww_clock__" / "__ww_diode__" / "__ww_xor__"
        self.selected_tile_id = next(iter(engine.tiles), None) if engine else None
        self.show_pin_labels = True
        self.selection_rect = None
        self._sel_anchor = None
        self._stroke_undo_pushed = False

        self._label_cache = {}
        self._last_cell = None
        self._dragging_tile_id = None
        self._drag_offset = (0, 0)
        self._touched_moved = False
        self._last_tile_tap = (None, 0.0)
        self._nav_cooldown_until = 0.0

        self.bind(pos=self.redraw, size=self.redraw)

    def set_engine(self, engine):
        self.engine = engine
        self.selection_rect = None
        self._sel_anchor = None
        self._last_tile_tap = (None, 0.0)
        self._nav_cooldown_until = Clock.get_time() + 0.35
        if engine and self.selected_tile_id not in engine.tiles:
            self.selected_tile_id = next(iter(engine.tiles), None)
        self.redraw()

    def _get_text_texture(self, text, font_size_px, bold=True):
        key = (str(text), int(font_size_px), bool(bold))
        tex = self._label_cache.get(key)
        if tex is None:
            try:
                lbl = CoreLabel(text=str(text), font_size=max(8, int(font_size_px)), bold=bold)
                lbl.refresh()
                tex = lbl.texture
                if len(self._label_cache) > 256:
                    self._label_cache.clear()
                self._label_cache[key] = tex
            except Exception:
                tex = None
        return tex

    def grid_metrics(self):
        eng = self.engine
        cols = eng.cols if eng else 21
        rows = eng.rows if eng else 23
        pad = dp(6)
        usable_w = max(dp(40), self.width - pad * 2)
        usable_h = max(dp(40), self.height - pad * 2)
        cell_size = min(usable_w / cols, usable_h / rows)
        ox = self.x + (self.width - cell_size * cols) * 0.5
        oy = self.y + (self.height - cell_size * rows) * 0.5
        return ox, oy, cell_size

    def pos_to_cell(self, pos):
        ox, oy, cs = self.grid_metrics()
        if cs <= 0:
            return None, None
        c = int((pos[0] - ox) // cs)
        r = int((pos[1] - oy) // cs)
        if self.engine and self.engine.in_bounds(c, r):
            return c, r
        return None, None

    def redraw(self, *_args):
        self.canvas.clear()
        eng = self.engine
        if not eng or self.width <= dp(10) or self.height <= dp(10):
            return

        ox, oy, cs = self.grid_metrics()
        cols, rows = eng.cols, eng.rows
        board_w = cols * cs
        board_h = rows * cs
        cells = eng.cells

        with self.canvas:
            # 1. Solder-mask PCB substrate
            Color(*PCB_BG)
            RoundedRectangle(pos=(ox - dp(3), oy - dp(3)), size=(board_w + dp(6), board_h + dp(6)), radius=[dp(10)])
            Color(*PCB_BORDER)
            Line(
                rounded_rectangle=(ox - dp(3), oy - dp(3), board_w + dp(6), board_h + dp(6), dp(10)),
                width=1.2,
            )

            # 2. Subtle PCB grid lines
            Color(*PCB_GRID_LINE)
            for c in range(cols + 1):
                gx = ox + c * cs
                Line(points=[gx, oy, gx, oy + board_h], width=1.0)
            for r in range(rows + 1):
                gy = oy + r * cs
                Line(points=[ox, gy, ox + board_w, gy], width=1.0)

            # 3. Etched Copper Traces & Electrons (connect neighboring wire cells!)
            wire_states = (COPPER, HEAD, TAIL)
            trace_w = max(dp(1.6), cs * 0.25)
            pad_inset = cs * 0.25
            pad_size = max(dp(3.0), cs - pad_inset * 2)

            for r in range(rows):
                row_c = cells[r]
                for c in range(cols):
                    st = row_c[c]
                    if st not in wire_states:
                        continue
                    cx = ox + (c + 0.5) * cs
                    cy = oy + (r + 0.5) * cs

                    # Connect copper bridges to East, North, NE, SE to avoid double drawing
                    Color(*COPPER_TRACE)
                    for dc, dr in ((1, 0), (0, 1), (1, 1), (1, -1)):
                        nc, nr = c + dc, r + dr
                        if 0 <= nc < cols and 0 <= nr < rows and cells[nr][nc] in wire_states:
                            nx = ox + (nc + 0.5) * cs
                            ny = oy + (nr + 0.5) * cs
                            Line(points=[cx, cy, nx, ny], width=trace_w)

            # Draw pads & bright electron heads/tails on top of connecting traces
            for r in range(rows):
                row_c = cells[r]
                for c in range(cols):
                    st = row_c[c]
                    if st not in wire_states:
                        continue
                    px = ox + c * cs + pad_inset
                    py = oy + r * cs + pad_inset
                    if st == COPPER:
                        Color(*COPPER_COLOR)
                        RoundedRectangle(pos=(px, py), size=(pad_size, pad_size), radius=[max(dp(1.5), pad_size * 0.22)])
                    elif st == TAIL:
                        Color(*TAIL_COLOR)
                        RoundedRectangle(pos=(px - cs * 0.04, py - cs * 0.04), size=(pad_size + cs * 0.08, pad_size + cs * 0.08), radius=[max(dp(2), pad_size * 0.28)])
                    elif st == HEAD:
                        Color(*HEAD_AURA)
                        Ellipse(
                            pos=(ox + c * cs - cs * 0.12, oy + r * cs - cs * 0.12),
                            size=(cs * 1.24, cs * 1.24),
                        )
                        Color(*HEAD_COLOR)
                        RoundedRectangle(
                            pos=(px - cs * 0.08, py - cs * 0.08),
                            size=(pad_size + cs * 0.16, pad_size + cs * 0.16),
                            radius=[max(dp(2.5), pad_size * 0.32)],
                        )
                        Color(1.0, 1.0, 1.0, 0.92)
                        Ellipse(
                            pos=(ox + (c + 0.36) * cs, oy + (r + 0.36) * cs),
                            size=(cs * 0.28, cs * 0.28),
                        )

            # 4. Tile Pin Terminal Pads & Metallic IC Legs
            for tile in eng.tiles.values():
                for pin in tile.pins:
                    tc, tr = tile.get_pin_terminal(pin)
                    ac, ar = tile.get_pin_anchor_cell(pin)
                    if not eng.in_bounds(tc, tr):
                        continue
                    tx = ox + (tc + 0.5) * cs
                    ty = oy + (tr + 0.5) * cs
                    ax = ox + (ac + 0.5) * cs
                    ay = oy + (ar + 0.5) * cs
                    flashing = (tile.tile_id, pin.get("name")) in eng.pin_flashes
                    pdir = pin.get("dir", "in")

                    if flashing:
                        leg_col = (0.20, 1.0, 1.0, 1.0)
                    elif pdir == "out":
                        leg_col = (0.98, 0.78, 0.28, 0.85)
                    elif pdir == "io":
                        leg_col = (0.45, 0.92, 0.82, 0.85)
                    else:
                        leg_col = (0.30, 0.78, 0.96, 0.85)

                    Color(*leg_col)
                    Line(points=[ax, ay, tx, ty], width=max(dp(1.4), cs * 0.16))
                    pad_r = cs * (0.28 if flashing else 0.22)
                    Line(circle=(tx, ty, pad_r), width=max(dp(1.2), cs * 0.10))

                    if self.show_pin_labels and cs >= dp(13) and (len(tile.pins) >= 2 or tile.tile_id == self.selected_tile_id):
                        ptxt = _short_pin_name(pin.get("name", ""))
                        p_px = max(7, min(11, int(cs * 0.27)))
                        ptex = self._get_text_texture(ptxt, p_px, bold=True)
                        if ptex is not None and ptex.width > 0:
                            side = pin.get("side", "E")
                            if side in ("W", "E"):
                                lx = tx - ptex.width * 0.5
                                ly = ty + pad_r + dp(1.5)
                            else:
                                lx = tx + pad_r + dp(2.0)
                                ly = ty - ptex.height * 0.5
                            Rectangle(texture=ptex, pos=(lx, ly), size=ptex.size)

            # 5. IC Tile Packages & Crisp Cached Silkscreen Labels
            for tile in eng.tiles.values():
                tx = ox + tile.col * cs + dp(1.5)
                ty = oy + tile.row * cs + dp(1.5)
                tw = tile.w * cs - dp(3.0)
                th = tile.h * cs - dp(3.0)
                is_sel = tile.tile_id == self.selected_tile_id
                is_act = bool(tile.state.get("active", False))

                if is_act:
                    Color(
                        min(1.0, tile.color[0] * 0.28 + 0.08),
                        min(1.0, tile.color[1] * 0.28 + 0.10),
                        min(1.0, tile.color[2] * 0.28 + 0.10),
                        0.98,
                    )
                else:
                    Color(*TILE_FILL)
                RoundedRectangle(pos=(tx, ty), size=(tw, th), radius=[max(dp(4), cs * 0.24)])

                Color(*(1.0, 1.0, 1.0, 0.98) if is_sel else tile.color)
                Line(
                    rounded_rectangle=(tx, ty, tw, th, max(dp(4), cs * 0.24)),
                    width=dp(2.0) if is_sel else dp(1.3),
                )

                # Top-left status LED on IC package
                led_d = max(dp(4.0), min(dp(8.0), cs * 0.30))
                if is_act:
                    Color(*tile.color)
                else:
                    Color(0.22, 0.26, 0.34, 0.9)
                Ellipse(pos=(tx + dp(3), ty + th - led_d - dp(3)), size=(led_d, led_d))

                # Nested-chip indicator in top-right corner when tile holds a sub-PCB
                if tile.sub_engine is not None or tile.kind in ("sub_pcb", "module"):
                    die_s = max(dp(5.0), min(dp(9.0), cs * 0.34))
                    Color(1.0, 0.84, 0.28, 0.92 if tile.sub_engine is not None else 0.45)
                    Line(
                        rectangle=(tx + tw - die_s - dp(3), ty + th - die_s - dp(3), die_s, die_s),
                        width=dp(1.1),
                    )

                # Silkscreen badge texture
                badge_px = max(9, min(16, int(cs * (0.48 if tile.w >= 2 else 0.42))))
                tex = self._get_text_texture(tile.badge, badge_px, bold=True)
                if tex is not None and tex.width > 0:
                    Color(0.95, 0.98, 1.0, 1.0)
                    t_w = min(tw - dp(4), tex.width)
                    t_h = min(th - dp(4), tex.height)
                    val_str = str(tile.state.get("value", "") or "")
                    y_shift = dp(3) if (tile.h >= 2 and val_str) else 0
                    Rectangle(
                        texture=tex,
                        pos=(tx + (tw - t_w) * 0.5, ty + (th - t_h) * 0.5 + y_shift),
                        size=(t_w, t_h),
                    )

                # Optional secondary live readout on 2x2 tiles
                if tile.h >= 2 and tile.state.get("value"):
                    val_txt = _clean_ascii(str(tile.state.get("value")), "")[:8]
                    if val_txt:
                        v_px = max(9, int(cs * (0.42 if tile.kind in ("display", "rng", "counter") else 0.34)))
                        v_tex = self._get_text_texture(val_txt, v_px, bold=tile.kind in ("display", "rng", "counter"))
                        if v_tex is not None and v_tex.width > 0:
                            if tile.kind == "display" and is_act:
                                Color(1.0, 0.96, 0.65, 1.0)
                            else:
                                Color(tile.color[0], tile.color[1], tile.color[2], 0.96)
                            vw = min(tw - dp(4), v_tex.width)
                            vh = min(th * 0.44, v_tex.height)
                            Rectangle(
                                texture=v_tex,
                                pos=(tx + (tw - vw) * 0.5, ty + dp(2.5)),
                                size=(vw, vh),
                            )

            # 6. Box-Select Marquee Overlay (for SEL -> PACK)
            if self.selection_rect is not None:
                sc0, sr0, sc1, sr1 = self.selection_rect
                c_lo = max(0, min(sc0, sc1))
                c_hi = min(cols - 1, max(sc0, sc1))
                r_lo = max(0, min(sr0, sr1))
                r_hi = min(rows - 1, max(sr0, sr1))
                sx = ox + c_lo * cs
                sy = oy + r_lo * cs
                sw = (c_hi - c_lo + 1) * cs
                sh = (r_hi - r_lo + 1) * cs
                Color(0.14, 0.88, 0.66, 0.16)
                Rectangle(pos=(sx, sy), size=(sw, sh))
                Color(0.24, 0.98, 0.78, 0.92)
                Line(rectangle=(sx, sy, sw, sh), width=dp(1.6))

            # 7. Multi-Channel Logic Probes (CH1, CH2, CH3)
            for idx, probe in enumerate(getattr(eng, "probes", ()) or ()):
                pc, pr = probe["cell"]
                if not eng.in_bounds(pc, pr):
                    continue
                pcol = PROBE_COLORS[idx % len(PROBE_COLORS)]
                cx = ox + (pc + 0.5) * cs
                cy = oy + (pr + 0.5) * cs
                pr_rad = max(dp(5), cs * 0.44)
                Color(*pcol)
                Line(circle=(cx, cy, pr_rad), width=dp(1.6))
                ptex = self._get_text_texture(str(idx + 1), max(8, int(cs * 0.34)), bold=True)
                if ptex is not None and ptex.width > 0:
                    Rectangle(texture=ptex, pos=(cx - ptex.width * 0.5, cy + pr_rad + dp(1)), size=ptex.size)

    def _emit_status(self, msg):
        if callable(self.on_status):
            self.on_status(msg)

    def _notify_changed(self):
        if callable(self.on_circuit_changed):
            self.on_circuit_changed()

    def _push_undo_once(self):
        if not self._stroke_undo_pushed and self.engine:
            self.engine.push_undo()
            self._stroke_undo_pushed = True

    def _notify_selection(self):
        if callable(self.on_selection_changed):
            self.on_selection_changed(self.selection_rect)

    def _select_tile(self, tile):
        self.selected_tile_id = tile.tile_id if tile else None
        if callable(self.on_select_tile):
            self.on_select_tile(tile)
        self.redraw()

    def on_touch_down(self, touch):
        if not self.collide_point(*touch.pos) or not self.engine:
            return super().on_touch_down(touch)
        c, r = self.pos_to_cell(touch.pos)
        if c is None:
            return True

        touch.grab(self)
        self._last_cell = (c, r)
        self._touched_moved = False
        self._dragging_tile_id = None
        self._stroke_undo_pushed = False
        tile = self.engine.tile_at(c, r)

        if self.tool == "select":
            self._sel_anchor = (c, r)
            self.selection_rect = (c, r, c, r)
            self._notify_selection()
            self.redraw()
            return True

        if self.tool == "move":
            if tile:
                self._select_tile(tile)
                self._dragging_tile_id = tile.tile_id
                self._drag_offset = (c - tile.col, r - tile.row)
            return True

        if self.tool == "place":
            self._handle_place(c, r)
            return True

        if self.tool == "erase":
            if tile:
                if tile.locked:
                    self._select_tile(tile)
                    self._emit_status(f"'{tile.label}' is a pinned Deck app (locked).")
                else:
                    lbl = tile.label
                    self._push_undo_once()
                    self.engine.remove_tile(tile.tile_id)
                    if self.selected_tile_id == tile.tile_id:
                        self._select_tile(None)
                    self._emit_status(f"Removed '{lbl}'.")
                    self._notify_changed()
                    self.redraw()
            else:
                if self.engine.cells[r][c] in (COPPER, HEAD, TAIL):
                    self._push_undo_once()
                    if self.engine.erase_line(c, r, c, r):
                        self._notify_changed()
                        self.redraw()
            return True

        if self.tool == "probe":
            added, probe = self.engine.add_probe(c, r)
            info = self.engine.inspect_cell(c, r)
            if tile is not None:
                self._select_tile(tile)
            if added and probe:
                self._emit_status(f"Probed {probe['id']} {info['summary']}")
            else:
                self._emit_status(f"Removed probe at ({c},{r}) | {info['summary']}")
            if callable(self.on_probes_changed):
                self.on_probes_changed()
            self.redraw()
            return True

        if self.tool == "spark":
            if tile:
                self._select_tile(tile)
                self.engine.trigger_tile(tile.tile_id)
                self.engine.step()
                self._emit_status(f"Pulsed '{tile.label}'!")
                self.redraw()
            else:
                if self.engine.spark(c, r):
                    self._emit_status(f"Injected Electron Head at ({c},{r}).")
                    self.redraw()
                else:
                    self._emit_status("Tap copper wire or a tile to spark.")
            return True

        # Default: "wire" tool — double-tap a composite chip drills into its nested PCB!
        if tile:
            now = Clock.get_time()
            last_id, last_ts = self._last_tile_tap
            same_tile_fast = last_id == tile.tile_id and (now - last_ts) < 0.38
            kivy_dbl = bool(getattr(touch, "is_double_tap", False)) and last_id == tile.tile_id
            is_dbl = (now >= self._nav_cooldown_until) and (same_tile_fast or kivy_dbl)
            self._select_tile(tile)
            if is_dbl and callable(self.on_enter_tile):
                self._last_tile_tap = (None, 0.0)
                self.on_enter_tile(tile)
            else:
                self._last_tile_tap = (tile.tile_id, now)
            return True

        self._last_tile_tap = (None, 0.0)
        if self.engine.cells[r][c] == EMPTY:
            self._push_undo_once()
            if self.engine.draw_copper_line(c, r, c, r):
                self._notify_changed()
                self.redraw()
        return True

    def on_touch_move(self, touch):
        if touch.grab_current is not self or not self.engine:
            return super().on_touch_move(touch)
        c, r = self.pos_to_cell(touch.pos)
        if c is None or (c, r) == self._last_cell:
            return True
        prev_c, prev_r = self._last_cell or (c, r)
        self._touched_moved = True

        if self.tool == "select" and self._sel_anchor is not None:
            ac, ar = self._sel_anchor
            self.selection_rect = (min(ac, c), min(ar, r), max(ac, c), max(ar, r))
            self._notify_selection()
            self.redraw()
        elif self.tool == "move" and self._dragging_tile_id:
            target_c = c - self._drag_offset[0]
            target_r = r - self._drag_offset[1]
            self._push_undo_once()
            if self.engine.move_tile(self._dragging_tile_id, target_c, target_r):
                self._notify_changed()
                self.redraw()
        elif self.tool == "wire":
            self._push_undo_once()
            if self.engine.draw_copper_line(prev_c, prev_r, c, r):
                self._notify_changed()
                self.redraw()
        elif self.tool == "erase":
            self._push_undo_once()
            if self.engine.erase_line(prev_c, prev_r, c, r):
                self._notify_changed()
                self.redraw()
        elif self.tool == "spark":
            if self.engine.spark(c, r, tail_pos=(prev_c, prev_r)):
                self.redraw()

        self._last_cell = (c, r)
        return True

    def on_touch_up(self, touch):
        if touch.grab_current is self:
            touch.ungrab(self)
            self._dragging_tile_id = None
            self._last_cell = None
            self._stroke_undo_pushed = False
            self._sel_anchor = None
            return True
        return super().on_touch_up(touch)

    def _handle_place(self, c, r):
        self.engine.push_undo()
        if self.place_kind == "__ww_clock__":
            n = self.engine.stamp_copper_clock(c, r)
            if n > 0:
                self._emit_status("Stamped pure Wireworld Copper Clock!")
                self._notify_changed()
                self.tool = "wire"
            else:
                self._emit_status("Need 8x3 clear space for Copper Clock.")
            self.redraw()
            return

        if self.place_kind == "__ww_diode__":
            n = self.engine.stamp_copper_diode(c, r, direction="E")
            if n > 0:
                self._emit_status("Stamped pure Wireworld Diode (->).")
                self._notify_changed()
                self.tool = "wire"
            else:
                self._emit_status("Need 4x3 clear space for Copper Diode.")
            self.redraw()
            return

        if self.place_kind == "__ww_xor__":
            n = self.engine.stamp_copper_xor(c, r)
            if n > 0:
                self._emit_status("Stamped pure Wireworld XOR gate (9x7).")
                self._notify_changed()
                self.tool = "wire"
            else:
                self._emit_status("Need 9x7 clear space for Copper XOR.")
            self.redraw()
            return

        if str(self.place_kind).startswith("__chip__:"):
            chip_id = self.place_kind.split(":", 1)[1]
            chips = self.chip_library_getter() if callable(self.chip_library_getter) else []
            chip_meta = next((ch for ch in chips if ch.get("id") == chip_id), None)
            if chip_meta and chip_meta.get("circuit_path"):
                import json
                with open(chip_meta["circuit_path"], "r", encoding="utf-8") as f:
                    c_dict = json.load(f)
                tile = self.engine.create_tile_from_circuit_dict(
                    c_dict,
                    col=c,
                    row=r,
                    label=chip_meta.get("name"),
                    badge=chip_meta.get("badge"),
                    color=chip_meta.get("color"),
                    module_id=chip_meta.get("id"),
                )
                if tile:
                    self._select_tile(tile)
                    self._emit_status(f"Placed nested [{tile.badge}] {tile.label}.")
                    self._notify_changed()
                    self.tool = "wire"
                else:
                    self._emit_status("Blocked: choose an open spot on the PCB.")
                self.redraw()
                return
            if chip_meta and chip_meta.get("kind") == "python_bridge":
                tile = self.engine.create_python_bridge_tile(
                    col=c,
                    row=r,
                    module_id=chip_meta.get("id"),
                    label=chip_meta.get("name"),
                    badge=chip_meta.get("badge"),
                    color=chip_meta.get("color"),
                    pcb_pins=chip_meta.get("pcb_pins"),
                )
                if tile:
                    self._select_tile(tile)
                    pins_d = chip_meta.get("pcb_pins") or {}
                    ins = ",".join(pins_d.get("inputs") or []) or "-"
                    outs = ",".join(pins_d.get("outputs") or []) or "-"
                    self._emit_status(f"Placed PY [{tile.badge}] IN:{ins} -> OUT:{outs}")
                    self._notify_changed()
                    self.tool = "wire"
                else:
                    self._emit_status("Blocked: choose an open spot for Python bridge.")
                self.redraw()
                return

        tile = self.engine.add_tile_from_preset(self.place_kind, col=c, row=r)
        if tile:
            self._select_tile(tile)
            self._emit_status(f"Placed {tile.label} ({tile.badge}) - trace copper with WIRE.")
            self._notify_changed()
            self.tool = "wire"
        else:
            self._emit_status("Blocked: choose an open spot on the PCB.")
        self.redraw()


class LogicScopeStrip(Widget):
    """Multi-channel square-wave logic analyzer strip for probed PCB signals."""

    def __init__(self, engine, **kwargs):
        super().__init__(**kwargs)
        self.engine = engine
        self._label_cache = {}
        self.bind(pos=self.redraw, size=self.redraw)

    def _get_text_texture(self, text, font_size_px=10):
        key = (str(text), int(font_size_px))
        tex = self._label_cache.get(key)
        if tex is None:
            try:
                lbl = CoreLabel(text=str(text), font_size=max(8, int(font_size_px)), bold=True)
                lbl.refresh()
                tex = lbl.texture
                if len(self._label_cache) > 128:
                    self._label_cache.clear()
                self._label_cache[key] = tex
            except Exception:
                tex = None
        return tex

    def refresh(self, engine=None):
        if engine is not None:
            self.engine = engine
        probes = getattr(self.engine, "probes", ()) if self.engine else ()
        if probes:
            self.height = dp(56)
            self.opacity = 1.0
        else:
            self.height = 0
            self.opacity = 0.0
        self.redraw()

    def redraw(self, *_args):
        self.canvas.clear()
        eng = self.engine
        probes = getattr(eng, "probes", ()) if eng else ()
        if not probes or self.height <= dp(10) or self.width <= dp(24):
            return

        with self.canvas:
            Color(0.03, 0.045, 0.075, 0.98)
            RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(6)])
            Color(0.14, 0.36, 0.34, 0.90)
            Line(rounded_rectangle=(self.x, self.y, self.width, self.height, dp(6)), width=1.1)

            n_ch = len(probes)
            row_h = max(dp(12), (self.height - dp(6)) / max(1, n_ch))
            lbl_w = min(dp(96), self.width * 0.28)
            wx0 = self.x + lbl_w + dp(4)
            wx1 = self.right - dp(6)
            w_span = max(dp(20), wx1 - wx0)

            for idx, p in enumerate(probes):
                col = PROBE_COLORS[idx % len(PROBE_COLORS)]
                by = self.top - dp(3) - (idx + 1) * row_h
                y_lo = by + dp(2)
                y_hi = by + row_h - dp(2)

                # Channel label + latest payload readout
                pl = p.get("last_payload")
                pl_s = f" v={pl.get('value')}" if isinstance(pl, dict) and "value" in pl else ""
                ltxt = f"{p['id']} {p['label']}{pl_s}"[:15]
                tex = self._get_text_texture(ltxt, 9)
                if tex is not None and tex.width > 0:
                    Color(*col)
                    tw = min(lbl_w - dp(4), tex.width)
                    th = min(row_h - dp(1), tex.height)
                    Rectangle(texture=tex, pos=(self.x + dp(4), by + (row_h - th) * 0.5), size=(tw, th))

                # Subtle baseline
                Color(col[0], col[1], col[2], 0.18)
                Line(points=[wx0, y_lo, wx1, y_lo], width=1.0)

                samples = list(p.get("samples") or [])
                if samples:
                    max_s = 48
                    dx = w_span / float(max(1, max_s - 1))
                    pts = []
                    offset = max(0, max_s - len(samples))
                    for si, sv in enumerate(samples[-max_s:]):
                        sx0 = wx0 + (offset + si) * dx
                        sx1 = sx0 + dx
                        sy = y_hi if sv else y_lo
                        if pts and abs(pts[-1] - sy) > 0.5:
                            pts.extend([sx0, sy])
                        elif not pts:
                            pts.extend([sx0, sy])
                        pts.extend([sx1, sy])
                    Color(*col)
                    Line(points=pts, width=dp(1.4))


class WireworldPCBPanel(BoxLayout):
    """
    Complete Wireworld+ PCB workbench: Tool/Sim bar, Palette strip, PCB Canvas,
    and Selected-Tile Inspector.
    """

    def __init__(
        self,
        engine,
        on_open_module=None,
        on_preset=None,
        on_open_boards=None,
        on_circuit_changed=None,
        on_hz_change=None,
        chip_library_getter=None,
        show_app_actions=False,
        root_label="PCB",
        **kwargs,
    ):
        super().__init__(orientation="vertical", spacing=dp(4), padding=[dp(4), dp(2)], **kwargs)
        self._root_engine = engine
        self.engine = engine
        self.on_open_module = on_open_module
        self.on_preset = on_preset
        self.on_open_boards = on_open_boards
        self.on_circuit_changed = on_circuit_changed
        self.on_hz_change = on_hz_change
        self.chip_library_getter = chip_library_getter
        self.show_app_actions = show_app_actions
        self._root_label = _clean_ascii(root_label, "PCB")
        self._nav_stack = []  # list of (engine, label)
        self._preset_cycle_idx = 0

        # 0. Breadcrumb Navigation Strip (for drilling inside nested PCB chips)
        nav_bar = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(26), spacing=dp(6))
        self.btn_nav_up = Button(
            text="< UP",
            size_hint_x=None,
            width=dp(62),
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.12, 0.16, 0.22, 1.0),
            color=(0.55, 0.62, 0.72, 1.0),
            always_release=True,
        )
        self.btn_nav_up.bind(on_release=lambda *_: self.exit_sub_pcb())
        nav_bar.add_widget(self.btn_nav_up)

        self.lbl_breadcrumb = Label(
            text=f"{self._root_label} (Root)",
            font_size="10sp",
            bold=True,
            color=(0.20, 0.92, 0.86, 1.0),
            halign="left",
            valign="middle",
            shorten=True,
        )
        self.lbl_breadcrumb.bind(size=self.lbl_breadcrumb.setter("text_size"))
        nav_bar.add_widget(self.lbl_breadcrumb)

        self.btn_undo = Button(
            text="UNDO",
            size_hint_x=None,
            width=dp(50),
            font_size="9sp",
            bold=True,
            background_normal="",
            background_color=(0.12, 0.16, 0.22, 1.0),
            color=(0.55, 0.62, 0.72, 1.0),
            always_release=True,
        )
        self.btn_undo.bind(on_release=lambda *_: self.undo())
        nav_bar.add_widget(self.btn_undo)

        self.btn_redo = Button(
            text="REDO",
            size_hint_x=None,
            width=dp(50),
            font_size="9sp",
            bold=True,
            background_normal="",
            background_color=(0.12, 0.16, 0.22, 1.0),
            color=(0.55, 0.62, 0.72, 1.0),
            always_release=True,
        )
        self.btn_redo.bind(on_release=lambda *_: self.redo())
        nav_bar.add_widget(self.btn_redo)
        self.add_widget(nav_bar)

        # 1. Top Tool & Simulation Bar
        tool_bar = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(32), spacing=dp(2))
        self._tool_btns = {}
        for t_id, t_lbl in (("wire", "WIRE"), ("spark", "SPARK"), ("probe", "PRB"), ("erase", "ERASE"), ("move", "MOVE"), ("select", "SEL")):
            btn = Button(
                text=t_lbl,
                font_size="9sp",
                bold=True,
                background_normal="",
                background_color=(0.14, 0.18, 0.25, 1.0),
                color=(0.90, 0.95, 1.0, 1.0),
                always_release=True,
            )
            btn.bind(on_release=lambda _x, tid=t_id: self.set_tool(tid))
            self._tool_btns[t_id] = btn
            tool_bar.add_widget(btn)

        self.btn_run = Button(
            text="RUN",
            font_size="9sp",
            bold=True,
            background_normal="",
            background_color=(0.12, 0.45, 0.28, 1.0),
            color=(1, 1, 1, 1),
            always_release=True,
        )
        self.btn_run.bind(on_release=self._toggle_run)
        tool_bar.add_widget(self.btn_run)

        self.btn_step = Button(
            text="STEP",
            font_size="9sp",
            bold=True,
            background_normal="",
            background_color=(0.16, 0.24, 0.34, 1.0),
            color=(0.82, 0.95, 1.0, 1.0),
            always_release=True,
        )
        self.btn_step.bind(on_release=self._step_once)
        tool_bar.add_widget(self.btn_step)

        self.btn_step_event = Button(
            text="NEXT",
            font_size="9sp",
            bold=True,
            background_normal="",
            background_color=(0.24, 0.18, 0.36, 1.0),
            color=(0.94, 0.80, 1.0, 1.0),
            always_release=True,
        )
        self.btn_step_event.bind(on_release=self._step_to_event)
        tool_bar.add_widget(self.btn_step_event)

        self.btn_hz = Button(
            text=f"{int(engine.tick_hz)}Hz",
            font_size="9sp",
            bold=True,
            background_normal="",
            background_color=(0.18, 0.22, 0.30, 1.0),
            color=(0.98, 0.80, 0.30, 1.0),
            always_release=True,
        )
        self.btn_hz.bind(on_release=self._cycle_hz)
        tool_bar.add_widget(self.btn_hz)

        self.btn_preset = Button(
            text="BOARDS" if callable(on_open_boards) else "PRESET",
            font_size="9sp",
            bold=True,
            background_normal="",
            background_color=(0.28, 0.20, 0.46, 1.0),
            color=(0.92, 0.86, 1.0, 1.0),
            always_release=True,
        )
        self.btn_preset.bind(
            on_release=(lambda *_: self.on_open_boards()) if callable(on_open_boards) else self._cycle_preset
        )
        tool_bar.add_widget(self.btn_preset)
        self.add_widget(tool_bar)

        # 2. Horizontal Palette Strip (Wireworld pure stamps + Hybrid ICs + Saved Module Chips)
        pal_scroll = ScrollView(size_hint_y=None, height=dp(30), do_scroll_y=False, do_scroll_x=True)
        self.pal_row = BoxLayout(orientation="horizontal", size_hint_x=None, spacing=dp(4), padding=[dp(2), 0])
        self.pal_row.bind(minimum_width=self.pal_row.setter("width"))
        self._pal_btns = {}

        pal_scroll.add_widget(self.pal_row)
        self.add_widget(pal_scroll)

        # 3. PCB Canvas
        self.canvas_view = WireworldPCBCanvas(
            engine=engine,
            on_select_tile=self._on_tile_selected,
            on_circuit_changed=self._handle_canvas_changed,
            on_status=self.set_status,
            on_enter_tile=self.enter_tile,
            on_selection_changed=self._on_selection_changed,
            on_probes_changed=lambda: self.scope_strip.refresh(self.engine),
            chip_library_getter=chip_library_getter,
            size_hint=(1, 1),
        )
        self.add_widget(self.canvas_view)
        self.rebuild_palette()

        # 3B. Multi-Channel Logic Analyzer Scope Strip (expands when probes are active)
        self.scope_strip = LogicScopeStrip(engine=engine, size_hint_y=None, height=0, opacity=0.0)
        self.add_widget(self.scope_strip)

        # 4. Selected Tile Quick Inspector Bar
        insp = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(32), spacing=dp(3))
        self.lbl_insp = Label(
            text="WIRE: draw copper | 2x-tap chip or ENTER to drill inside",
            font_size="10sp",
            color=(0.76, 0.90, 0.86, 1.0),
            halign="left",
            valign="middle",
            shorten=True,
            size_hint_x=0.33 if show_app_actions else 0.40,
        )
        self.lbl_insp.bind(size=self.lbl_insp.setter("text_size"))
        insp.add_widget(self.lbl_insp)

        self.btn_pack = Button(
            text="PACK",
            size_hint_x=0.11,
            font_size="9sp",
            bold=True,
            background_normal="",
            background_color=(0.14, 0.20, 0.28, 1.0),
            color=(0.65, 0.85, 0.82, 1.0),
            always_release=True,
        )
        self.btn_pack.bind(on_release=lambda *_: self.pack_selection())
        insp.add_widget(self.btn_pack)

        self.btn_pulse = Button(
            text="PULSE",
            size_hint_x=0.12,
            font_size="9sp",
            bold=True,
            background_normal="",
            background_color=(0.08, 0.34, 0.42, 1.0),
            color=(0.72, 0.98, 1.0, 1.0),
            always_release=True,
        )
        self.btn_pulse.bind(on_release=self._pulse_selected)
        insp.add_widget(self.btn_pulse)

        self.btn_param_dec = Button(
            text="-",
            size_hint_x=0.06,
            font_size="12sp",
            bold=True,
            background_normal="",
            background_color=(0.18, 0.22, 0.30, 1.0),
            always_release=True,
        )
        self.btn_param_dec.bind(on_release=lambda _x: self._tweak_param(-1))
        insp.add_widget(self.btn_param_dec)

        self.btn_param_inc = Button(
            text="+",
            size_hint_x=0.06,
            font_size="12sp",
            bold=True,
            background_normal="",
            background_color=(0.18, 0.22, 0.30, 1.0),
            always_release=True,
        )
        self.btn_param_inc.bind(on_release=lambda _x: self._tweak_param(+1))
        insp.add_widget(self.btn_param_inc)

        self.btn_enter = Button(
            text="ENTER",
            size_hint_x=0.12,
            font_size="9sp",
            bold=True,
            background_normal="",
            background_color=(0.14, 0.34, 0.28, 1.0),
            color=(0.25, 0.98, 0.80, 1.0),
            always_release=True,
        )
        self.btn_enter.bind(on_release=lambda *_: self.enter_selected_tile())
        insp.add_widget(self.btn_enter)

        if show_app_actions:
            self.btn_app_action = Button(
                text="OPEN",
                size_hint_x=0.11,
                font_size="9sp",
                bold=True,
                background_normal="",
                background_color=(0.24, 0.20, 0.44, 1.0),
                color=(0.90, 0.85, 1.0, 1.0),
                always_release=True,
            )
            self.btn_app_action.bind(on_release=self._open_selected_module)
            insp.add_widget(self.btn_app_action)

        self.btn_del_tile = Button(
            text="DEL",
            size_hint_x=0.09 if show_app_actions else 0.13,
            font_size="9sp",
            bold=True,
            background_normal="",
            background_color=(0.38, 0.16, 0.18, 1.0),
            color=(1.0, 0.80, 0.80, 1.0),
            always_release=True,
        )
        self.btn_del_tile.bind(on_release=self._delete_selected_tile)
        insp.add_widget(self.btn_del_tile)

        self.add_widget(insp)
        self._refresh_tool_buttons()
        self._refresh_run_button()
        self._refresh_breadcrumb()
        self._refresh_undo_buttons()
        self._refresh_enter_button(self._selected_tile())

    def rebuild_palette(self):
        self.pal_row.clear_widgets()
        self._pal_btns = {}

        stamp_items = [
            {"kind": "__ww_clock__", "label": "+WW-CLK", "color": (0.12, 0.90, 0.96, 1.0)},
            {"kind": "__ww_diode__", "label": "+WW-DIO", "color": (0.86, 0.56, 0.20, 1.0)},
            {"kind": "__ww_xor__", "label": "+WW-XOR", "color": (0.64, 0.42, 0.98, 1.0)},
        ] + [
            {"kind": p["kind"], "label": f"+{p['badge']}", "color": p["color"]}
            for p in TILE_PRESETS
        ]

        if callable(self.chip_library_getter):
            for ch in self.chip_library_getter() or []:
                col = tuple(ch.get("color") or (0.18, 0.92, 0.76, 1.0))[:4]
                prefix = "+PY:" if ch.get("kind") == "python_bridge" else "+M:"
                stamp_items.append({
                    "kind": f"__chip__:{ch['id']}",
                    "label": f"{prefix}{_clean_ascii(ch.get('badge', 'IC'), 'IC')[:4]}",
                    "color": col,
                })

        for item in stamp_items:
            col = item["color"]
            b = Button(
                text=item["label"],
                size_hint=(None, None),
                size=(dp(66), dp(28)),
                font_size="9sp",
                bold=True,
                background_normal="",
                background_color=(col[0] * 0.26, col[1] * 0.26, col[2] * 0.26, 1.0),
                color=(0.95, 0.98, 1.0, 1.0),
                always_release=True,
            )
            b.bind(on_release=lambda _x, k=item["kind"]: self.select_place_preset(k))
            self._pal_btns[item["kind"]] = (b, col)
            self.pal_row.add_widget(b)

    def _refresh_breadcrumb(self):
        if self._nav_stack:
            parts = [self._root_label] + [lbl for _eng, lbl in self._nav_stack]
            self.lbl_breadcrumb.text = " > ".join(parts)
            self.btn_nav_up.disabled = False
            self.btn_nav_up.background_color = (0.10, 0.34, 0.42, 1.0)
            self.btn_nav_up.color = (0.20, 0.96, 1.0, 1.0)
        else:
            self.lbl_breadcrumb.text = f"{self._root_label} (Root)"
            self.btn_nav_up.disabled = True
            self.btn_nav_up.background_color = (0.12, 0.16, 0.22, 1.0)
            self.btn_nav_up.color = (0.48, 0.54, 0.64, 1.0)

    def _handle_canvas_changed(self):
        self._refresh_undo_buttons()
        if callable(self.on_circuit_changed):
            self.on_circuit_changed()

    def _refresh_undo_buttons(self):
        can_u = bool(self.engine and self.engine.can_undo())
        can_r = bool(self.engine and self.engine.can_redo())
        if hasattr(self, "btn_undo"):
            self.btn_undo.disabled = not can_u
            self.btn_undo.background_color = (0.14, 0.26, 0.36, 1.0) if can_u else (0.12, 0.16, 0.22, 1.0)
            self.btn_undo.color = (0.72, 0.96, 1.0, 1.0) if can_u else (0.45, 0.52, 0.62, 1.0)
        if hasattr(self, "btn_redo"):
            self.btn_redo.disabled = not can_r
            self.btn_redo.background_color = (0.14, 0.26, 0.36, 1.0) if can_r else (0.12, 0.16, 0.22, 1.0)
            self.btn_redo.color = (0.72, 0.96, 1.0, 1.0) if can_r else (0.45, 0.52, 0.62, 1.0)

    def _on_selection_changed(self, rect):
        if rect is None:
            if hasattr(self, "btn_pack"):
                self.btn_pack.background_color = (0.14, 0.20, 0.28, 1.0)
                self.btn_pack.color = (0.65, 0.85, 0.82, 1.0)
            return
        c0, r0, c1, r1 = rect
        bw = abs(c1 - c0) + 1
        bh = abs(r1 - r0) + 1
        if hasattr(self, "btn_pack"):
            self.btn_pack.background_color = (0.14, 0.44, 0.32, 1.0)
            self.btn_pack.color = (0.28, 1.0, 0.82, 1.0)
        self.set_status(f"Selected {bw}x{bh} region - tap PACK to collapse into a chip.")

    def undo(self):
        if not self.engine or not self.engine.undo():
            self.set_status("Nothing to undo.")
            self._refresh_undo_buttons()
            return False
        self.canvas_view.selection_rect = None
        if self.canvas_view.selected_tile_id not in self.engine.tiles:
            self.canvas_view.selected_tile_id = next(iter(self.engine.tiles), None)
        self._on_selection_changed(None)
        self._handle_canvas_changed()
        self.canvas_view.redraw()
        self.set_status("Undid last PCB change.")
        return True

    def redo(self):
        if not self.engine or not self.engine.redo():
            self.set_status("Nothing to redo.")
            self._refresh_undo_buttons()
            return False
        self.canvas_view.selection_rect = None
        if self.canvas_view.selected_tile_id not in self.engine.tiles:
            self.canvas_view.selected_tile_id = next(iter(self.engine.tiles), None)
        self._on_selection_changed(None)
        self._handle_canvas_changed()
        self.canvas_view.redraw()
        self.set_status("Redid PCB change.")
        return True

    def pack_selection(self, label=None):
        rect = self.canvas_view.selection_rect
        if not rect:
            self.set_status("Use SEL to drag a box around copper/ICs first.")
            return None
        tile, msg = self.engine.pack_region_to_chip(*rect, label=label or "Sub Chip")
        self.canvas_view.selection_rect = None
        self._on_selection_changed(None)
        self.set_tool("wire")
        if tile is not None:
            self.canvas_view._select_tile(tile)
        self._handle_canvas_changed()
        self.set_status(msg)
        self.canvas_view.redraw()
        return tile

    def _can_enter_tile(self, tile):
        if not tile:
            return False
        if tile.sub_engine is not None:
            return True
        if tile.kind == "module" and self.show_app_actions and callable(self.on_open_module):
            return True
        return False

    def _refresh_enter_button(self, tile=None):
        if not hasattr(self, "btn_enter"):
            return
        can_enter = self._can_enter_tile(tile if tile is not None else self._selected_tile())
        self.btn_enter.disabled = not can_enter
        if can_enter:
            self.btn_enter.background_color = (0.14, 0.34, 0.28, 1.0)
            self.btn_enter.color = (0.25, 0.98, 0.80, 1.0)
        else:
            self.btn_enter.background_color = (0.12, 0.16, 0.22, 1.0)
            self.btn_enter.color = (0.45, 0.52, 0.62, 1.0)

    def enter_tile(self, tile):
        """Drill into a composite chip's nested Wireworld+ PCB (never auto-wraps leaf ICs)."""
        if not tile:
            return False
        if tile.sub_engine is not None:
            sub_eng = tile.sub_engine
        elif tile.kind == "module" and self.show_app_actions and callable(self.on_open_module):
            mod_id = tile.params.get("module_id") or tile.tile_id.replace("app:", "", 1)
            self.on_open_module(mod_id, flip_to_internals=True)
            return True
        else:
            self._refresh_enter_button(tile)
            self.set_status(f"[{tile.badge}] {tile.label} is an atomic IC (use SEL + PACK to wrap into a chip).")
            return False

        self._nav_stack.append((self.engine, f"{tile.label} ({tile.badge})"))
        self.engine = sub_eng
        self.canvas_view.set_engine(sub_eng)
        self.scope_strip.refresh(sub_eng)
        self._on_selection_changed(None)
        self._refresh_breadcrumb()
        self._refresh_run_button()
        self._refresh_undo_buttons()
        self._refresh_enter_button(self._selected_tile())
        self.set_status(f"Inside [{tile.badge}] {tile.label} PCB.")
        return True

    def enter_selected_tile(self):
        tile = self._selected_tile()
        if not tile:
            self.set_status("Select a chip first to drill inside.")
            return False
        return self.enter_tile(tile)

    def exit_sub_pcb(self):
        if not self._nav_stack:
            return False
        parent_eng, _lbl = self._nav_stack.pop()
        self.engine = parent_eng
        self.canvas_view.set_engine(parent_eng)
        self.scope_strip.refresh(parent_eng)
        self._on_selection_changed(None)
        self._refresh_breadcrumb()
        self._refresh_run_button()
        self._refresh_undo_buttons()
        self._refresh_enter_button(self._selected_tile())
        self.set_status(f"Returned to {self.lbl_breadcrumb.text}.")
        return True

    def set_tool(self, tool_id):
        if tool_id != "select" and self.canvas_view.selection_rect is not None:
            self.canvas_view.selection_rect = None
            self._on_selection_changed(None)
        self.canvas_view.tool = tool_id
        self._refresh_tool_buttons()
        hints = {
            "wire": "WIRE: draw copper | 2x-tap chip to drill in.",
            "spark": "SPARK: tap copper or tile to inject signal.",
            "probe": "PRB: tap wire/pin to plot waveform & inspect payload.",
            "erase": "ERASE: swipe copper or tap tile to delete.",
            "move": "MOVE: drag any IC tile to new coordinates.",
            "select": "SEL: drag box over region, then tap PACK.",
            "place": f"PLACE ({self.canvas_view.place_kind}): tap open PCB grid.",
        }
        self.set_status(hints.get(tool_id, ""))
        self.canvas_view.redraw()

    def select_place_preset(self, kind):
        self.canvas_view.place_kind = kind
        self.set_tool("place")

    def _refresh_tool_buttons(self):
        active_tool = self.canvas_view.tool
        for tid, btn in self._tool_btns.items():
            col = TOOL_COLORS[tid]
            if tid == active_tool:
                btn.background_color = col
                btn.color = (0.04, 0.06, 0.08, 1.0)
            else:
                btn.background_color = (0.14, 0.18, 0.25, 1.0)
                btn.color = (0.88, 0.94, 0.98, 1.0)

        for kind, (btn, col) in self._pal_btns.items():
            if active_tool == "place" and self.canvas_view.place_kind == kind:
                btn.background_color = col
                btn.color = (0.04, 0.06, 0.08, 1.0)
            else:
                btn.background_color = (col[0] * 0.26, col[1] * 0.26, col[2] * 0.26, 1.0)
                btn.color = (0.95, 0.98, 1.0, 1.0)

    def _refresh_run_button(self):
        running = self._root_engine.running and self.engine.running
        if running:
            self.btn_run.text = "RUN"
            self.btn_run.background_color = (0.12, 0.45, 0.28, 1.0)
        else:
            self.btn_run.text = "PAUSED"
            self.btn_run.background_color = (0.38, 0.28, 0.14, 1.0)

    def _toggle_run(self, *_a):
        target = not self._root_engine.running
        self._root_engine.running = target
        self.engine.running = target
        self._refresh_run_button()
        self.set_status("CA running." if target else "CA paused (use STEP).")

    def _step_once(self, *_a):
        self._root_engine.step()
        self.canvas_view.redraw()
        self.scope_strip.redraw()
        self.set_status(f"Stepped -> tick {self.engine.tick_count} (heads={self.engine.count_heads()}).")

    def _step_to_event(self, *_a):
        ticks, fired = self._root_engine.step_until_event(max_ticks=64)
        self.canvas_view.redraw()
        self.scope_strip.redraw()
        if fired:
            tid, pin, _pl = fired[0]
            self.set_status(f"Stepped {ticks}t -> {tid}.{pin} fired ({len(fired)} event).")
        else:
            self.set_status(f"Stepped {ticks}t -> no bus event (heads={self.engine.count_heads()}).")

    def _cycle_hz(self, *_a):
        speeds = (4.0, 8.0, 14.0, 2.0)
        cur = float(self._root_engine.tick_hz)
        nxt = speeds[0]
        for idx, s in enumerate(speeds):
            if abs(cur - s) < 0.6:
                nxt = speeds[(idx + 1) % len(speeds)]
                break
        self._root_engine.tick_hz = nxt
        self.engine.tick_hz = nxt
        self.btn_hz.text = f"{int(nxt)}Hz"
        if callable(self.on_hz_change):
            self.on_hz_change(nxt)
        elif callable(self.on_circuit_changed):
            self.on_circuit_changed()
        self.set_status(f"CA clock set to {int(nxt)} Hz.")

    def _cycle_preset(self, *_a):
        if self._nav_stack:
            self.set_status("Return to Root (< UP) to switch presets.")
            return
        self.engine.push_undo()
        presets = ("starter", "clock_strobe", "pure_wireworld", "clear_wires")
        pid = presets[self._preset_cycle_idx % len(presets)]
        self._preset_cycle_idx += 1
        if callable(self.on_preset):
            msg = self.on_preset(pid)
            if msg:
                self.set_status(msg)
        else:
            if pid == "clear_wires":
                self.engine.clear_all_non_locked()
                self.set_status("Cleared PCB traces.")
            elif pid == "pure_wireworld":
                self.engine.clear_wires()
                self.engine.stamp_copper_clock(1, 1)
                self.engine.stamp_copper_diode(10, 1, direction="E")
                self.set_status("Stamped Copper Clock & Diode.")
            else:
                self.engine.stamp_copper_clock(1, 1)
                self.set_status("Added Wireworld Clock loop.")
            self._handle_canvas_changed()
        self._refresh_undo_buttons()
        self.canvas_view.redraw()

    def set_status(self, msg):
        self.lbl_insp.text = _clean_ascii(msg, "")

    def _selected_tile(self):
        tid = self.canvas_view.selected_tile_id
        return self.engine.tiles.get(tid) if tid else None

    def _on_tile_selected(self, tile):
        self._refresh_tool_buttons()
        self._refresh_enter_button(tile)
        if hasattr(self, "btn_pulse"):
            if tile and tile.kind == "act_tone":
                self.btn_pulse.text = "MODE"
            elif tile and tile.kind in ("threshold", "math_op"):
                self.btn_pulse.text = "OP"
            else:
                self.btn_pulse.text = "PULSE"
        if not tile:
            self.set_status("No tile selected.")
            return
        val = tile.state.get("value", "")
        sub_tag = " [CHIP]" if tile.sub_engine is not None else ""
        pin_sig = " ".join(f"{_short_pin_name(p.get('name'))}:{p.get('side')}" for p in tile.pins[:4])
        pin_str = f" | {pin_sig}" if pin_sig else ""
        self.set_status(f"[{tile.badge}]{sub_tag} {tile.label} ({val}){pin_str}")

    def _pulse_selected(self, *_a):
        tile = self._selected_tile()
        if not tile:
            return
        if tile.kind == "threshold":
            self.engine.push_undo()
            cur_op = tile.params.get("op", "<")
            idx = THRESHOLD_OPS.index(cur_op) if cur_op in THRESHOLD_OPS else 0
            tile.params["op"] = THRESHOLD_OPS[(idx + 1) % len(THRESHOLD_OPS)]
            tile.badge = _format_threshold_badge(tile.params)
            tile.state["value"] = tile.badge
            self._handle_canvas_changed()
            self._on_tile_selected(tile)
            self.canvas_view.redraw()
            return
        if tile.kind == "math_op":
            ops = ("+", "-", "*", "/", "%")
            self.engine.push_undo()
            cur_op = tile.params.get("op", "+")
            idx = ops.index(cur_op) if cur_op in ops else 0
            tile.params["op"] = ops[(idx + 1) % len(ops)]
            tile.badge = _format_math_badge(tile.params)
            tile.state["value"] = tile.badge
            self._handle_canvas_changed()
            self._on_tile_selected(tile)
            self.canvas_view.redraw()
            return
        if tile.kind == "act_tone":
            self.engine.push_undo()
            cur_s = str(tile.params.get("scale", "pentatonic")).lower()
            idx = TONE_SCALES.index(cur_s) if cur_s in TONE_SCALES else 0
            nxt = TONE_SCALES[(idx + 1) % len(TONE_SCALES)]
            tile.params["scale"] = nxt
            self._handle_canvas_changed()
            self._on_tile_selected(tile)
            self.set_status(f"Tone scale: {TONE_SCALE_LABELS.get(nxt, nxt)}")
            self.canvas_view.redraw()
            return
        self.engine.trigger_tile(tile.tile_id)
        self._root_engine.step()
        self._on_tile_selected(tile)
        self.canvas_view.redraw()

    def _tweak_param(self, delta):
        tile = self._selected_tile()
        if not tile:
            return
        k = tile.kind
        if k in ("clock", "sensor_lux", "sensor_tilt", "sensor_compass", "sensor_mic", "delay", "threshold", "rng", "counter", "math_op", "act_haptic", "act_tone") or (k == "sub_pcb" and "sides" in tile.params):
            self.engine.push_undo()
        if k in ("clock", "sensor_lux", "sensor_tilt", "sensor_compass", "sensor_mic"):
            p = max(2, min(40, int(tile.params.get("period", 8)) + delta * 2))
            tile.params["period"] = p
            if k == "clock":
                tile.badge = f"CLK{p}"[:5]
            tile.state["value"] = f"{p}t"
        elif k == "delay":
            d = max(1, min(20, int(tile.params.get("delay", 4)) + delta))
            tile.params["delay"] = d
            tile.badge = f"DLY{d}"[:5]
            tile.state["value"] = f"{d}t"
        elif k == "threshold":
            cur_t = float(tile.params.get("threshold", 50.0))
            step = 1.0 if (cur_t < 20.0 or (cur_t == 20.0 and delta < 0)) else 5.0
            t = max(0.0, cur_t + delta * step)
            tile.params["threshold"] = t
            tile.badge = _format_threshold_badge(tile.params)
            tile.state["value"] = tile.badge
        elif k == "rng" or (k == "sub_pcb" and "sides" in tile.params):
            cur_s = int(tile.params.get("sides", 20))
            idx = DICE_SIDES.index(cur_s) if cur_s in DICE_SIDES else 5
            nxt_s = DICE_SIDES[(idx + (1 if delta > 0 else -1)) % len(DICE_SIDES)]
            tile.params["sides"] = nxt_s
            tile.badge = f"D{nxt_s}"[:5]
            tile.state["value"] = f"d{nxt_s}"
            if tile.sub_engine is not None:
                for sub_t in tile.sub_engine.tiles.values():
                    if sub_t.kind == "counter":
                        sub_t.params["mod"] = nxt_s
                        sub_t.badge = f"M{nxt_s}"[:5]
        elif k == "counter":
            mods = (0, 4, 6, 8, 10, 12, 20, 60, 100)
            cur_m = int(tile.params.get("mod", 0))
            idx = mods.index(cur_m) if cur_m in mods else 0
            nxt_m = mods[(idx + (1 if delta > 0 else -1)) % len(mods)]
            tile.params["mod"] = nxt_m
            tile.badge = f"M{nxt_m}"[:5] if nxt_m > 0 else "CNT"
        elif k == "math_op":
            cur_v = float(tile.params.get("operand", 1.0))
            step = 1.0 if (abs(cur_v) < 20.0 or (cur_v == 20.0 and delta < 0) or (cur_v == -20.0 and delta > 0)) else 5.0
            val = cur_v + delta * step
            tile.params["operand"] = val
            tile.badge = _format_math_badge(tile.params)
            tile.state["value"] = tile.badge
        elif k == "act_haptic":
            ms = max(10, min(150, int(tile.params.get("ms", 40)) + delta * 10))
            tile.params["ms"] = ms
            tile.state["value"] = f"{ms}ms"
        elif k == "act_tone":
            cur_f = float(tile.params.get("freq_hz", 440.0))
            best_i = min(range(len(TONE_PRESET_HZ)), key=lambda i: abs(TONE_PRESET_HZ[i] - cur_f))
            nxt_f = TONE_PRESET_HZ[(best_i + (1 if delta > 0 else -1)) % len(TONE_PRESET_HZ)]
            tile.params["freq_hz"] = nxt_f
            tile.state["value"] = f"{int(round(nxt_f))}Hz"
        else:
            self.engine.trigger_tile(tile.tile_id)
            self._root_engine.step()
        self._handle_canvas_changed()
        self._on_tile_selected(tile)
        self.canvas_view.redraw()

    def _delete_selected_tile(self, *_a):
        tile = self._selected_tile()
        if not tile:
            return
        if tile.locked:
            self.set_status(f"'{tile.label}' is pinned on Deck.")
            return
        lbl = tile.label
        self.engine.push_undo()
        self.engine.remove_tile(tile.tile_id)
        self.canvas_view.selected_tile_id = next(iter(self.engine.tiles), None)
        self._handle_canvas_changed()
        self.set_status(f"Deleted '{lbl}'.")
        self.canvas_view.redraw()

    def _open_selected_module(self, *_a):
        tile = self._selected_tile()
        if tile and tile.kind == "module" and callable(self.on_open_module):
            mod_id = tile.params.get("module_id") or tile.tile_id.replace("app:", "", 1)
            self.on_open_module(mod_id, flip_to_internals=True)

    def refresh(self):
        self.btn_hz.text = f"{int(self._root_engine.tick_hz)}Hz"
        self._refresh_run_button()
        self._refresh_breadcrumb()
        self._refresh_undo_buttons()
        self._refresh_enter_button(self._selected_tile())
        self.scope_strip.refresh(self.engine)
        self.canvas_view.redraw()
