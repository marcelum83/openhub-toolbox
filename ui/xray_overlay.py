"""
OpenHub Front-Deck Live X-Ray Copper & Electron Overlay.

Renders translucent tile-aligned copper buses and live moving Electron Heads /
Tails over the Front Tactile Switchboard without intercepting touch events.
"""
from kivy.graphics import Color, Ellipse, Line
from kivy.metrics import dp
from kivy.uix.widget import Widget

from core.wireworld import HEAD, TAIL


def _lerp_polyline(pts, t):
    """Interpolate `(x, y)` along polyline `pts` at normalized arc fraction `t in [0, 1]`."""
    if not pts:
        return (0.0, 0.0)
    if len(pts) == 1 or t <= 0.0:
        return pts[0]
    if t >= 1.0:
        return pts[-1]

    segs = []
    total = 0.0
    for i in range(len(pts) - 1):
        x0, y0 = pts[i]
        x1, y1 = pts[i + 1]
        d = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
        segs.append((d, x0, y0, x1, y1))
        total += d

    if total <= 1e-6:
        return pts[0]

    target = t * total
    acc = 0.0
    for d, x0, y0, x1, y1 in segs:
        if acc + d >= target and d > 1e-6:
            f = (target - acc) / d
            return (x0 + (x1 - x0) * f, y0 + (y1 - y0) * f)
        acc += d
    return pts[-1]


class DeckXRayOverlay(Widget):
    """
    Translucent overlay displaying live PCB signal paths over front keycaps
    with interactive OUT->IN copper cable drag-patching when X-RAY is active.
    """

    def __init__(
        self,
        deck_controller,
        tile_widgets_getter,
        viewport_widget=None,
        on_patch_modules=None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.deck_controller = deck_controller
        self.tile_widgets_getter = tile_widgets_getter
        self.viewport_widget = viewport_widget
        self.on_patch_modules = on_patch_modules
        self.enabled = False
        self._visible_override = True
        self._bus_cache_key = None
        self._cached_buses = []
        self._drag_src_id = None
        self._drag_start_pos = None
        self._drag_cur_pos = None
        self._hover_dst_id = None
        self._hover_dst_pin = "IN"

        self.bind(pos=self.redraw, size=self.redraw)

    def _viewport_bounds_y(self):
        vp = self.viewport_widget
        if vp is not None and vp.height > dp(110):
            vp_min_y = self.to_widget(*vp.to_window(vp.x, vp.y))[1] - dp(30)
            vp_max_y = self.to_widget(*vp.to_window(vp.x, vp.top))[1] + dp(30)
        else:
            vp_min_y = self.y - dp(30)
            vp_max_y = self.top + dp(30)
        return vp_min_y, vp_max_y

    def _top_pin_name(self, mod_id):
        eng = self.deck_controller.engine if self.deck_controller else None
        if eng is None or not mod_id:
            return None
        tile = eng.tiles.get(f"app:{mod_id}")
        if tile is None:
            return None
        for p in tile.pins:
            if p.get("side") == "N" and p.get("dir", "in") in ("in", "io"):
                return str(p.get("name", "FREQ"))
        return None

    def _port_pos(self, widget, side="out"):
        if side == "top":
            return self.to_widget(*widget.to_window(widget.center_x, widget.top - dp(2)))
        local_x = (widget.right - dp(2)) if side == "out" else (widget.x + dp(2))
        return self.to_widget(*widget.to_window(local_x, widget.center_y))

    def _hit_port(self, pos, side="out", exclude_id=None):
        tile_widgets = self.tile_widgets_getter() if callable(self.tile_widgets_getter) else {}
        if not tile_widgets:
            return None
        vp_min_y, vp_max_y = self._viewport_bounds_y()
        tx, ty = pos
        hit_r = dp(20) if side == "out" else dp(24)
        best_id = None
        best_d2 = hit_r * hit_r

        for mod_id, w in tile_widgets.items():
            if exclude_id is not None and mod_id == exclude_id:
                continue
            px, py = self._port_pos(w, side=side)
            if py < vp_min_y or py > vp_max_y:
                continue
            d2 = (tx - px) ** 2 + (ty - py) ** 2
            if d2 <= best_d2:
                best_d2 = d2
                best_id = mod_id

        if best_id is None and side == "in":
            for mod_id, w in tile_widgets.items():
                if exclude_id is not None and mod_id == exclude_id:
                    continue
                x0, y0 = self.to_widget(*w.to_window(w.x, w.y))
                x1, y1 = self.to_widget(*w.to_window(w.right, w.top))
                if y1 < vp_min_y or y0 > vp_max_y:
                    continue
                if (x0 - dp(4)) <= tx <= (x1 + dp(4)) and y0 <= ty <= y1:
                    return mod_id
        return best_id

    def _hit_in_target(self, pos, exclude_id=None):
        tile_widgets = self.tile_widgets_getter() if callable(self.tile_widgets_getter) else {}
        if not tile_widgets:
            return (None, "IN")
        vp_min_y, vp_max_y = self._viewport_bounds_y()
        tx, ty = pos

        # 1. Check North top aux jacks (e.g. FREQ CV, RST) first
        best_id = None
        best_pin = "IN"
        best_d2 = dp(20) ** 2
        for mod_id, w in tile_widgets.items():
            if exclude_id is not None and mod_id == exclude_id:
                continue
            top_pin = self._top_pin_name(mod_id)
            if not top_pin:
                continue
            px, py = self._port_pos(w, side="top")
            if py < vp_min_y or py > vp_max_y:
                continue
            d2 = (tx - px) ** 2 + (ty - py) ** 2
            if d2 <= best_d2:
                best_d2 = d2
                best_id = mod_id
                best_pin = top_pin
        if best_id is not None:
            return (best_id, best_pin)

        # 2. Fall back to West IN jack / tile body
        dst_id = self._hit_port(pos, side="in", exclude_id=exclude_id)
        return (dst_id, "IN") if dst_id is not None else (None, "IN")

    def on_touch_down(self, touch):
        if not (self.enabled and self._visible_override):
            return False
        src_id = self._hit_port(touch.pos, side="out")
        if not src_id:
            return False
        touch.grab(self)
        self._drag_src_id = src_id
        tile_widgets = self.tile_widgets_getter() if callable(self.tile_widgets_getter) else {}
        w_src = tile_widgets.get(src_id)
        self._drag_start_pos = self._port_pos(w_src, side="out") if w_src is not None else tuple(touch.pos)
        self._drag_cur_pos = tuple(touch.pos)
        self._hover_dst_id = None
        self._hover_dst_pin = "IN"
        self.redraw()
        return True

    def on_touch_move(self, touch):
        if touch.grab_current is self:
            self._drag_cur_pos = tuple(touch.pos)
            self._hover_dst_id, self._hover_dst_pin = self._hit_in_target(touch.pos, exclude_id=self._drag_src_id)
            self.redraw()
            return True
        return False

    def on_touch_up(self, touch):
        if touch.grab_current is self:
            touch.ungrab(self)
            src_id = self._drag_src_id
            dst_id, dst_pin = self._hit_in_target(touch.pos, exclude_id=src_id)
            self._drag_src_id = None
            self._drag_start_pos = None
            self._drag_cur_pos = None
            self._hover_dst_id = None
            self._hover_dst_pin = "IN"
            self._bus_cache_key = None
            if src_id and dst_id and callable(self.on_patch_modules):
                if dst_pin != "IN":
                    try:
                        self.on_patch_modules(src_id, dst_id, dst_pin)
                    except TypeError:
                        self.on_patch_modules(src_id, dst_id)
                else:
                    self.on_patch_modules(src_id, dst_id)
            self.redraw()
            return True
        return False

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        self._bus_cache_key = None
        if not self.enabled:
            self._drag_src_id = None
            self._drag_start_pos = None
            self._drag_cur_pos = None
            self._hover_dst_id = None
            self._hover_dst_pin = "IN"
        self.redraw()

    def set_visible_override(self, visible):
        self._visible_override = bool(visible)
        if not self._visible_override:
            self._drag_src_id = None
            self._drag_start_pos = None
            self._drag_cur_pos = None
            self._hover_dst_id = None
            self._hover_dst_pin = "IN"
        self.redraw()

    def _get_buses(self):
        eng = self.deck_controller.engine if self.deck_controller else None
        if eng is None:
            return []
        key = (eng.count_wires(), len(eng.tiles))
        if key != self._bus_cache_key:
            self._bus_cache_key = key
            self._cached_buses = eng.trace_module_buses()
        return self._cached_buses

    def _build_bus_polyline(self, x0, y0, x1, y1):
        if abs(y1 - y0) <= dp(18) and x1 >= x0 - dp(4):
            return [(x0, y0), (x1, y1)]
        pad = dp(10)
        mid_y = (y0 + y1) * 0.5
        return [
            (x0, y0),
            (x0 + pad, y0),
            (x0 + pad, mid_y),
            (x1 - pad, mid_y),
            (x1 - pad, y1),
            (x1, y1),
        ]

    def redraw(self, *_args):
        self.canvas.clear()
        if not (self.enabled and self._visible_override):
            return
        if self.width <= dp(10) or self.height <= dp(10) or not self.deck_controller:
            return

        eng = self.deck_controller.engine
        tile_widgets = self.tile_widgets_getter() if callable(self.tile_widgets_getter) else {}
        if not tile_widgets:
            return

        buses = self._get_buses()
        vp_min_y, vp_max_y = self._viewport_bounds_y()

        with self.canvas:
            # Render copper patch jacks on every visible tile
            for mod_id, w in tile_widgets.items():
                ix, iy = self._port_pos(w, side="in")
                ox, oy = self._port_pos(w, side="out")
                if max(iy, oy) < vp_min_y or min(iy, oy) > vp_max_y:
                    continue
                is_in_hover = (self._hover_dst_id == mod_id and self._hover_dst_pin == "IN")
                if is_in_hover:
                    Color(0.20, 1.0, 0.72, 0.42)
                    Ellipse(pos=(ix - dp(10), iy - dp(10)), size=(dp(20), dp(20)))
                    Color(0.24, 1.0, 0.78, 0.98)
                    Ellipse(pos=(ix - dp(5), iy - dp(5)), size=(dp(10), dp(10)))
                else:
                    Color(0.18, 0.86, 1.0, 0.78)
                    Ellipse(pos=(ix - dp(3.5), iy - dp(3.5)), size=(dp(7), dp(7)))

                top_pin = self._top_pin_name(mod_id)
                if top_pin:
                    tx, ty = self._port_pos(w, side="top")
                    if vp_min_y <= ty <= vp_max_y:
                        is_top_hover = (self._hover_dst_id == mod_id and self._hover_dst_pin == top_pin)
                        if is_top_hover:
                            Color(0.92, 0.36, 1.0, 0.44)
                            Ellipse(pos=(tx - dp(10), ty - dp(10)), size=(dp(20), dp(20)))
                            Color(0.96, 0.46, 1.0, 0.98)
                            Ellipse(pos=(tx - dp(5), ty - dp(5)), size=(dp(10), dp(10)))
                        else:
                            Color(0.88, 0.36, 0.98, 0.86)
                            Ellipse(pos=(tx - dp(3.5), ty - dp(3.5)), size=(dp(7), dp(7)))

                is_src = self._drag_src_id == mod_id
                Color(1.0, 0.82, 0.26, 0.98 if is_src else 0.84)
                r = dp(5.5) if is_src else dp(3.8)
                Ellipse(pos=(ox - r, oy - r), size=(r * 2, r * 2))

            for bus in buses:
                w_src = tile_widgets.get(bus["src"])
                w_dst = tile_widgets.get(bus["dst"])
                if not w_src or not w_dst:
                    continue

                sx, sy = self._port_pos(w_src, side="out")
                dst_pin = bus.get("dst_pin", "IN")
                top_pin = self._top_pin_name(bus["dst"])
                is_cv_bus = bool(top_pin and dst_pin == top_pin)
                dx, dy = self._port_pos(w_dst, side="top" if is_cv_bus else "in")

                if max(sy, dy) < vp_min_y or min(sy, dy) > vp_max_y:
                    continue

                if is_cv_bus:
                    pad = dp(10)
                    pts = [(sx, sy), (sx + pad, sy), (sx + pad, dy + pad), (dx, dy + pad), (dx, dy)]
                else:
                    pts = self._build_bus_polyline(sx, sy, dx, dy)
                flat = [coord for pt in pts for coord in pt]

                # Translucent outer glow + crisp trace core + solder tabs
                if is_cv_bus:
                    Color(0.86, 0.34, 0.96, 0.24)
                    Line(points=flat, width=dp(5.0))
                    Color(0.92, 0.42, 0.98, 0.78)
                    Line(points=flat, width=dp(2.0))
                    Color(1.0, 0.78, 0.28, 0.85)
                    Ellipse(pos=(sx - dp(3.5), sy - dp(3.5)), size=(dp(7), dp(7)))
                    Color(0.94, 0.42, 1.0, 0.90)
                    Ellipse(pos=(dx - dp(3.5), dy - dp(3.5)), size=(dp(7), dp(7)))
                else:
                    Color(0.86, 0.54, 0.20, 0.24)
                    Line(points=flat, width=dp(5.0))
                    Color(0.96, 0.68, 0.28, 0.72)
                    Line(points=flat, width=dp(2.0))
                    Color(1.0, 0.78, 0.28, 0.85)
                    Ellipse(pos=(sx - dp(3.5), sy - dp(3.5)), size=(dp(7), dp(7)))
                    Color(0.24, 0.88, 1.0, 0.85)
                    Ellipse(pos=(dx - dp(3.5), dy - dp(3.5)), size=(dp(7), dp(7)))

                # Overlay live traveling electron tails & heads along path
                path = bus["path"]
                n_cells = len(path)
                for idx, (c, r) in enumerate(path):
                    if not eng.in_bounds(c, r):
                        continue
                    st = eng.cells[r][c]
                    if st not in (HEAD, TAIL):
                        continue
                    t = idx / float(max(1, n_cells - 1))
                    px, py = _lerp_polyline(pts, t)
                    if st == TAIL:
                        Color(1.0, 0.44, 0.14, 0.82)
                        Ellipse(pos=(px - dp(4), py - dp(4)), size=(dp(8), dp(8)))
                    elif st == HEAD:
                        Color(0.10, 0.94, 1.0, 0.36)
                        Ellipse(pos=(px - dp(10), py - dp(10)), size=(dp(20), dp(20)))
                        Color(0.14, 0.98, 1.0, 0.96)
                        Ellipse(pos=(px - dp(5.5), py - dp(5.5)), size=(dp(11), dp(11)))
                        Color(1.0, 1.0, 1.0, 0.95)
                        Ellipse(pos=(px - dp(2.5), py - dp(2.5)), size=(dp(5), dp(5)))

            # Live rubber-band patch cable while dragging OUT -> IN/FREQ
            if self._drag_start_pos is not None and self._drag_cur_pos is not None:
                sx, sy = self._drag_start_pos
                is_cv_hover = False
                if self._hover_dst_id and self._hover_dst_id in tile_widgets:
                    top_p = self._top_pin_name(self._hover_dst_id)
                    is_cv_hover = bool(top_p and self._hover_dst_pin == top_p)
                    ex, ey = self._port_pos(tile_widgets[self._hover_dst_id], side="top" if is_cv_hover else "in")
                else:
                    ex, ey = self._drag_cur_pos
                drag_pts = self._build_bus_polyline(sx, sy, ex, ey)
                drag_flat = [coord for pt in drag_pts for coord in pt]
                if is_cv_hover:
                    Color(0.92, 0.38, 1.0, 0.34)
                    Line(points=drag_flat, width=dp(7.0))
                    Color(0.94, 0.48, 1.0, 0.96)
                    Line(points=drag_flat, width=dp(2.6))
                    Color(0.96, 0.56, 1.0, 0.98)
                    Ellipse(pos=(ex - dp(5.5), ey - dp(5.5)), size=(dp(11), dp(11)))
                else:
                    Color(0.14, 0.98, 1.0, 0.32)
                    Line(points=drag_flat, width=dp(7.0))
                    Color(0.98, 0.82, 0.24, 0.96)
                    Line(points=drag_flat, width=dp(2.6))
                    Color(0.24, 1.0, 0.86, 0.98)
                    Ellipse(pos=(ex - dp(5.5), ey - dp(5.5)), size=(dp(11), dp(11)))
