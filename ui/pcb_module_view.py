"""
OpenHub Native PCB Chip Module Front-Panel View.

Renders any standalone Wireworld+ `circuit.json` chip module as an interactive
hardware faceplate featuring:
- Top live tick / electron status bar + RUN / PAUSED + STEP controls
- Hero digital readout banner reflecting the live state of nested sub-PCBs,
  displays, counters, latches, or copper oscillators
- Live mini Wireworld copper board viewport (tappable to spark/trigger!)
- Front tactile control buttons mapped from internal controls
"""
from kivy.clock import Clock
from kivy.graphics import Color, Line, RoundedRectangle
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label

from core.wireworld import (
    COPPER,
    THRESHOLD_OPS,
    TONE_PRESET_HZ,
    TONE_SCALES,
    TONE_SCALE_LABELS,
    WireworldEngine,
    _clean_ascii,
    _format_math_badge,
    _format_threshold_badge,
    _resolve_tone_freq,
)
from ui.pcb_canvas import WireworldPCBCanvas


class _ProxyTile:
    """Lightweight holder passed to `WireworldEngine._sync_composite_tile_state`."""

    def __init__(self, sub_engine):
        self.sub_engine = sub_engine
        self.state = {"active": False, "value": "--", "level": 0.0}


class PCBChipModuleWidget(BoxLayout):
    """Live front-panel widget for any native `.circuit.json` PCB module."""

    def __init__(
        self,
        circuit_data=None,
        engine=None,
        title="PCB Chip",
        descriptor=None,
        host_api=None,
        owns_clock=True,
        on_engine_mutated=None,
        **kwargs,
    ):
        super().__init__(orientation="vertical", padding=dp(10), spacing=dp(8), **kwargs)
        self.descriptor = descriptor
        self.host = host_api
        self.owns_clock = bool(owns_clock)
        self.on_engine_mutated = on_engine_mutated
        self._tick_ev = None

        hw_getter = lambda: getattr(self.host, "hardware", None) if self.host else None
        if engine is not None:
            self.engine = engine
            if getattr(self.engine, "hardware_getter", None) is None:
                self.engine.hardware_getter = hw_getter
        else:
            self.engine = WireworldEngine.from_dict(
                circuit_data or {},
                on_tile_signal=self._on_pcb_tile_signal,
                hardware_getter=hw_getter,
            )

        self._proxy = _ProxyTile(self.engine)
        self.engine._sync_composite_tile_state(self._proxy)

        with self.canvas.before:
            Color(0.045, 0.065, 0.095, 1.0)
            self._bg = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(14)])
            Color(0.14, 0.36, 0.30, 0.9)
            self._bdr = Line(rounded_rectangle=(self.x, self.y, self.width, self.height, dp(14)), width=1.2)
        self.bind(pos=self._sync_bg, size=self._sync_bg)

        # 1. Top Status & Simulation Strip
        hdr = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(32), spacing=dp(6))
        self.lbl_title = Label(
            text=_clean_ascii(title, "PCB Chip"),
            font_size="14sp",
            bold=True,
            color=(0.18, 0.94, 0.98, 1.0),
            halign="left",
            valign="middle",
            size_hint_x=0.44,
            shorten=True,
        )
        self.lbl_title.bind(size=self.lbl_title.setter("text_size"))
        hdr.add_widget(self.lbl_title)

        self.lbl_stats = Label(
            text="t=0  0e",
            font_size="10sp",
            bold=True,
            color=(0.68, 0.88, 0.82, 1.0),
            halign="right",
            valign="middle",
            size_hint_x=0.24,
        )
        self.lbl_stats.bind(size=self.lbl_stats.setter("text_size"))
        hdr.add_widget(self.lbl_stats)

        self.btn_run = Button(
            text="RUN" if self.engine.running else "PAUSED",
            size_hint_x=0.17,
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.12, 0.45, 0.28, 1.0) if self.engine.running else (0.38, 0.28, 0.14, 1.0),
            always_release=True,
        )
        self.btn_run.bind(on_release=self._toggle_run)
        hdr.add_widget(self.btn_run)

        self.btn_step = Button(
            text="STEP",
            size_hint_x=0.15,
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.16, 0.24, 0.34, 1.0),
            always_release=True,
        )
        self.btn_step.bind(on_release=self._step_once)
        hdr.add_widget(self.btn_step)
        self.add_widget(hdr)

        # 2. Hero Digital Readout Banner
        self.readout_box = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(52), padding=[dp(10), dp(4)])
        with self.readout_box.canvas.before:
            Color(0.03, 0.04, 0.06, 0.96)
            self._ro_bg = RoundedRectangle(pos=self.readout_box.pos, size=self.readout_box.size, radius=[dp(10)])
            Color(0.18, 0.56, 0.48, 0.75)
            self._ro_bdr = Line(rounded_rectangle=(self.readout_box.x, self.readout_box.y, self.readout_box.width, self.readout_box.height, dp(10)), width=1.1)
        self.readout_box.bind(pos=self._sync_ro, size=self._sync_ro)

        self.lbl_readout = Label(
            text=str(self._proxy.state.get("value", "READY")),
            font_size="22sp",
            bold=True,
            color=(0.98, 0.88, 0.36, 1.0),
            halign="center",
            valign="middle",
        )
        self.lbl_readout.bind(size=self.lbl_readout.setter("text_size"))
        self.readout_box.add_widget(self.lbl_readout)
        self.add_widget(self.readout_box)

        # 3. Live Mini Copper Board Viewport (tap any wire or chip to spark/trigger!)
        self.mini_canvas = WireworldPCBCanvas(
            engine=self.engine,
            on_status=self._set_status,
            size_hint=(1, 1),
        )
        self.mini_canvas.tool = "spark"
        self.add_widget(self.mini_canvas)

        # 4. Tactile Front Control Row
        self.ctrl_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(44), spacing=dp(6))
        self._ctrl_buttons = {}
        self._rebuild_controls()
        self.add_widget(self.ctrl_row)

        self.lbl_status = Label(
            text="Tap copper to spark or press front keycaps.",
            font_size="10sp",
            color=(0.68, 0.84, 0.88, 1.0),
            size_hint_y=None,
            height=dp(18),
            halign="left",
            valign="middle",
            shorten=True,
        )
        self.lbl_status.bind(size=self.lbl_status.setter("text_size"))
        self.add_widget(self.lbl_status)

        self._refresh_ui()

    def _sync_bg(self, *_a):
        self._bg.pos = self.pos
        self._bg.size = self.size
        self._bdr.rounded_rectangle = (self.x, self.y, self.width, self.height, dp(14))

    def _sync_ro(self, *_a):
        self._ro_bg.pos = self.readout_box.pos
        self._ro_bg.size = self.readout_box.size
        self._ro_bdr.rounded_rectangle = (
            self.readout_box.x,
            self.readout_box.y,
            self.readout_box.width,
            self.readout_box.height,
            dp(10),
        )

    def _rebuild_controls(self):
        self.ctrl_row.clear_widgets()
        self._ctrl_buttons = {}

        thr_t = next((t for t in self.engine.tiles.values() if t.kind == "threshold"), None)
        has_sensor = any(t.kind.startswith("sensor_") for t in self.engine.tiles.values())
        if thr_t is not None and not has_sensor:
            def _notify_mut():
                if callable(self.on_engine_mutated):
                    self.on_engine_mutated()

            def _step_thresh(delta):
                cur = float(thr_t.params.get("threshold", 10.0))
                thr_t.params["threshold"] = max(0.0, cur + delta)
                thr_t.badge = _format_threshold_badge(thr_t.params)
                thr_t.state["value"] = thr_t.badge
                if "op_btn" in self._ctrl_buttons:
                    self._ctrl_buttons["op_btn"].text = f"OP {thr_t.badge}"
                self._set_status(f"Gate set to {thr_t.badge}")
                self._refresh_ui()
                _notify_mut()

            def _cycle_op(*_a):
                cur_op = thr_t.params.get("op", "<")
                idx = THRESHOLD_OPS.index(cur_op) if cur_op in THRESHOLD_OPS else 0
                thr_t.params["op"] = THRESHOLD_OPS[(idx + 1) % len(THRESHOLD_OPS)]
                thr_t.badge = _format_threshold_badge(thr_t.params)
                thr_t.state["value"] = thr_t.badge
                if "op_btn" in self._ctrl_buttons:
                    self._ctrl_buttons["op_btn"].text = f"OP {thr_t.badge}"
                self._set_status(f"Gate operator: {thr_t.badge}")
                self._refresh_ui()
                _notify_mut()

            for key, lbl, cb, bg in (
                ("dec5", "-5", lambda *_: _step_thresh(-5.0), (0.18, 0.22, 0.34, 1.0)),
                ("dec1", "-1", lambda *_: _step_thresh(-1.0), (0.18, 0.26, 0.38, 1.0)),
                ("op_btn", f"OP {_format_threshold_badge(thr_t.params)}", _cycle_op, (0.34, 0.18, 0.44, 1.0)),
                ("inc1", "+1", lambda *_: _step_thresh(1.0), (0.18, 0.26, 0.38, 1.0)),
                ("inc5", "+5", lambda *_: _step_thresh(5.0), (0.18, 0.22, 0.34, 1.0)),
            ):
                btn = Button(
                    text=lbl,
                    font_size="11sp",
                    bold=True,
                    background_normal="",
                    background_color=bg,
                    color=(0.95, 0.99, 1.0, 1.0),
                    always_release=True,
                )
                btn.bind(on_release=cb)
                self._ctrl_buttons[key] = btn
                self.ctrl_row.add_widget(btn)
            return

        clk_t = next((t for t in self.engine.tiles.values() if t.kind == "clock"), None)
        has_dsp_cnt = any(t.kind in ("display", "counter") for t in self.engine.tiles.values())
        if clk_t is not None and not has_dsp_cnt:
            def _notify_clk():
                if callable(self.on_engine_mutated):
                    self.on_engine_mutated()

            def _toggle_clk(*_a):
                sw = next((t for t in self.engine.tiles.values() if t.kind == "switch"), None)
                if sw is not None:
                    self.engine.trigger_tile(sw.tile_id)
                else:
                    self.engine.trigger_tile(clk_t.tile_id)
                self.engine.step()
                self._refresh_ui()
                _notify_clk()

            def _step_period(delta):
                p = max(2, min(40, int(clk_t.params.get("period", 11)) + delta))
                clk_t.params["period"] = p
                clk_t.badge = f"CLK{p}"[:5]
                clk_t.state["value"] = f"{p}t"
                self._set_status(f"Clock period: {p}t")
                self._refresh_ui()
                _notify_clk()

            for key, lbl, cb, bg in (
                ("toggle", "RUN/STOP", _toggle_clk, (0.12, 0.36, 0.28, 1.0)),
                ("faster", "FASTER (-2t)", lambda *_: _step_period(-2), (0.28, 0.24, 0.10, 1.0)),
                ("slower", "SLOWER (+2t)", lambda *_: _step_period(2), (0.22, 0.20, 0.32, 1.0)),
            ):
                btn = Button(
                    text=lbl,
                    font_size="11sp",
                    bold=True,
                    background_normal="",
                    background_color=bg,
                    color=(0.95, 0.99, 1.0, 1.0),
                    always_release=True,
                )
                btn.bind(on_release=cb)
                self._ctrl_buttons[key] = btn
                self.ctrl_row.add_widget(btn)
            return

        tone_t = next((t for t in self.engine.tiles.values() if t.kind == "act_tone"), None)
        has_thr = any(t.kind == "threshold" for t in self.engine.tiles.values())
        if tone_t is not None and not has_thr:
            def _notify_tone():
                if callable(self.on_engine_mutated):
                    self.on_engine_mutated()

            def _play_now(*_a):
                btn_play = self.engine.tiles.get("btn_play")
                if btn_play is not None:
                    self.engine.trigger_tile("btn_play")
                else:
                    self.engine.trigger_tile(tone_t.tile_id)
                self.engine.step()
                self._refresh_ui()
                _notify_tone()

            def _cycle_scale(*_a):
                cur_s = str(tone_t.params.get("scale", "pentatonic")).lower()
                idx = TONE_SCALES.index(cur_s) if cur_s in TONE_SCALES else 0
                nxt = TONE_SCALES[(idx + 1) % len(TONE_SCALES)]
                tone_t.params["scale"] = nxt
                if nxt == "fixed":
                    tone_t.state["value"] = f"{int(round(float(tone_t.params.get('freq_hz', 440.0))))}Hz"
                elif tone_t.state.get("cv_payload"):
                    cv_hz = _resolve_tone_freq(tone_t, tone_t.state["cv_payload"], for_cv=True)
                    tone_t.state["cv_freq_hz"] = round(cv_hz, 2)
                    tone_t.state["value"] = f"{int(round(cv_hz))}Hz"
                lbl = TONE_SCALE_LABELS.get(nxt, nxt.upper())
                if "mode_btn" in self._ctrl_buttons:
                    self._ctrl_buttons["mode_btn"].text = lbl
                self._set_status(f"Tone pitch mode: {lbl}")
                self._refresh_ui()
                _notify_tone()

            def _step_base_hz(delta):
                cur_f = float(tone_t.params.get("freq_hz", 440.0))
                best_i = min(range(len(TONE_PRESET_HZ)), key=lambda i: abs(TONE_PRESET_HZ[i] - cur_f))
                nxt_f = TONE_PRESET_HZ[(best_i + (1 if delta > 0 else -1)) % len(TONE_PRESET_HZ)]
                tone_t.params["freq_hz"] = nxt_f
                cur_s = str(tone_t.params.get("scale", "pentatonic")).lower()
                if cur_s == "fixed" or not tone_t.state.get("cv_payload"):
                    tone_t.state["value"] = f"{int(round(nxt_f))}Hz"
                else:
                    cv_hz = _resolve_tone_freq(tone_t, tone_t.state["cv_payload"], for_cv=True)
                    tone_t.state["cv_freq_hz"] = round(cv_hz, 2)
                    tone_t.state["value"] = f"{int(round(cv_hz))}Hz"
                self._set_status(f"Base Hz: {int(round(nxt_f))}Hz")
                self._refresh_ui()
                _notify_tone()

            def _cycle_ms(*_a):
                durs = (60, 110, 200, 350)
                cur_ms = int(tone_t.params.get("ms", 110))
                idx = min(range(len(durs)), key=lambda i: abs(durs[i] - cur_ms))
                nxt_ms = durs[(idx + 1) % len(durs)]
                tone_t.params["ms"] = nxt_ms
                if "dur_btn" in self._ctrl_buttons:
                    self._ctrl_buttons["dur_btn"].text = f"{nxt_ms}ms"
                self._set_status(f"Tone duration: {nxt_ms}ms")
                self._refresh_ui()
                _notify_tone()

            cur_scale = str(tone_t.params.get("scale", "pentatonic")).lower()
            cur_ms = int(tone_t.params.get("ms", 110))
            for key, lbl, cb, bg in (
                ("play", "PLAY", _play_now, (0.10, 0.36, 0.44, 1.0)),
                ("mode_btn", TONE_SCALE_LABELS.get(cur_scale, "PENTA"), _cycle_scale, (0.34, 0.18, 0.46, 1.0)),
                ("hz_down", "HZ -", lambda *_: _step_base_hz(-1), (0.18, 0.24, 0.38, 1.0)),
                ("hz_up", "HZ +", lambda *_: _step_base_hz(1), (0.18, 0.24, 0.38, 1.0)),
                ("dur_btn", f"{cur_ms}ms", _cycle_ms, (0.20, 0.26, 0.24, 1.0)),
            ):
                btn = Button(
                    text=lbl,
                    font_size="11sp",
                    bold=True,
                    background_normal="",
                    background_color=bg,
                    color=(0.95, 0.99, 1.0, 1.0),
                    always_release=True,
                )
                btn.bind(on_release=cb)
                self._ctrl_buttons[key] = btn
                self.ctrl_row.add_widget(btn)
            return

        math_t = next((t for t in self.engine.tiles.values() if t.kind == "math_op"), None)
        if math_t is not None and not has_thr:
            def _notify_math():
                if callable(self.on_engine_mutated):
                    self.on_engine_mutated()

            def _step_math(delta):
                cur_v = float(math_t.params.get("operand", 40.0))
                math_t.params["operand"] = cur_v + delta
                badge_m = _format_math_badge(math_t.params)
                math_t.badge = badge_m
                math_t.state["value"] = badge_m
                if "op_btn" in self._ctrl_buttons:
                    self._ctrl_buttons["op_btn"].text = f"OP {badge_m}"
                self._set_status(f"Math Scale set to {badge_m}")
                self._refresh_ui()
                _notify_math()

            def _cycle_math_op(*_a):
                ops = ("+", "-", "*", "/", "%")
                cur_op = math_t.params.get("op", "*")
                idx = ops.index(cur_op) if cur_op in ops else 0
                math_t.params["op"] = ops[(idx + 1) % len(ops)]
                badge_m = _format_math_badge(math_t.params)
                math_t.badge = badge_m
                math_t.state["value"] = badge_m
                if "op_btn" in self._ctrl_buttons:
                    self._ctrl_buttons["op_btn"].text = f"OP {badge_m}"
                self._set_status(f"Math operator: {badge_m}")
                self._refresh_ui()
                _notify_math()

            for key, lbl, cb, bg in (
                ("dec10", "-10", lambda *_: _step_math(-10.0), (0.18, 0.22, 0.34, 1.0)),
                ("dec1", "-1", lambda *_: _step_math(-1.0), (0.18, 0.26, 0.38, 1.0)),
                ("op_btn", f"OP {_format_math_badge(math_t.params)}", _cycle_math_op, (0.10, 0.36, 0.34, 1.0)),
                ("inc1", "+1", lambda *_: _step_math(1.0), (0.18, 0.26, 0.38, 1.0)),
                ("inc10", "+10", lambda *_: _step_math(10.0), (0.18, 0.22, 0.34, 1.0)),
            ):
                btn = Button(
                    text=lbl,
                    font_size="11sp",
                    bold=True,
                    background_normal="",
                    background_color=bg,
                    color=(0.95, 0.99, 1.0, 1.0),
                    always_release=True,
                )
                btn.bind(on_release=cb)
                self._ctrl_buttons[key] = btn
                self.ctrl_row.add_widget(btn)
            return

        interactive = [
            t for t in self.engine.tiles.values()
            if t.kind in ("button", "switch", "latch", "clock", "pin_in", "sub_pcb")
        ]
        # Prefer dedicated inputs/buttons first so cards stay crisp
        priority = {"button": 0, "switch": 1, "latch": 2, "pin_in": 3, "clock": 4, "sub_pcb": 5}
        interactive.sort(key=lambda t: priority.get(t.kind, 9))

        for tile in interactive[:4]:
            col = tile.color
            btn = Button(
                text=f"[{tile.badge}] {tile.label}",
                font_size="11sp",
                bold=True,
                background_normal="",
                background_color=(col[0] * 0.34, col[1] * 0.34, col[2] * 0.34, 1.0),
                color=(0.95, 0.99, 1.0, 1.0),
                always_release=True,
            )
            btn.bind(on_release=lambda _x, tid=tile.tile_id: self._on_control_press(tid))
            self._ctrl_buttons[tile.tile_id] = btn
            self.ctrl_row.add_widget(btn)

        if not self._ctrl_buttons:
            btn_loop = Button(
                text="PAUSE / SPARK LOOP",
                font_size="11sp",
                bold=True,
                background_normal="",
                background_color=(0.08, 0.32, 0.38, 1.0),
                color=(0.24, 0.98, 1.0, 1.0),
                always_release=True,
            )
            btn_loop.bind(on_release=self._toggle_or_spark_loop)
            self._ctrl_buttons["__loop__"] = btn_loop
            self.ctrl_row.add_widget(btn_loop)

    def _on_control_press(self, tile_id):
        tile = self.engine.tiles.get(tile_id)
        if not tile:
            return
        if tile.kind == "pin_in":
            tile.state["active"] = True
            tile.state["_flash_ticks"] = 4
            self.engine.queue_emission(tile.tile_id, "OUT", {"value": 1, "pulse": True})
        else:
            self.engine.trigger_tile(tile_id)
        self.engine.step()
        self._set_status(f"Triggered {tile.label}.")
        self._refresh_ui()

    def _toggle_or_spark_loop(self, *_a):
        if self.engine.count_heads() == 0:
            for r in range(self.engine.rows):
                for c in range(self.engine.cols):
                    if self.engine.cells[r][c] == COPPER:
                        adj = None
                        for dc, dr in ((1, 0), (0, 1), (-1, 0), (0, -1)):
                            nc, nr = c + dc, r + dr
                            if self.engine.in_bounds(nc, nr) and self.engine.cells[nr][nc] == COPPER:
                                adj = (nc, nr)
                                break
                        self.engine.spark(c, r, tail_pos=adj)
                        self.engine.running = True
                        self._set_status("Sparked copper oscillator loop.")
                        self._refresh_ui()
                        return
        else:
            self.engine.running = not self.engine.running
            self._set_status("Loop running." if self.engine.running else "Loop paused.")
            self._refresh_ui()

    def _toggle_run(self, *_a):
        self.engine.running = not self.engine.running
        self._refresh_ui()

    def _step_once(self, *_a):
        self.engine.step()
        self._refresh_ui()

    def _set_status(self, msg):
        self.lbl_status.text = _clean_ascii(msg, "")

    def _on_pcb_tile_signal(self, tile, pin_name, payload):
        self._set_status(f"{tile.label} <- {pin_name}: {payload.get('value', 'PULSE')}")

    def _refresh_ui(self):
        self.engine._sync_composite_tile_state(self._proxy)
        val = str(self._proxy.state.get("value", "READY"))
        act = bool(self._proxy.state.get("active", False))
        self.lbl_readout.text = val
        self.lbl_readout.color = (0.28, 1.0, 0.84, 1.0) if act else (0.98, 0.84, 0.36, 1.0)
        self.lbl_stats.text = f"t={self.engine.tick_count}  {self.engine.count_heads()}e"
        self.btn_run.text = "RUN" if self.engine.running else "PAUSED"
        self.btn_run.background_color = (0.12, 0.45, 0.28, 1.0) if self.engine.running else (0.38, 0.28, 0.14, 1.0)
        self.mini_canvas.redraw()

    def _step_ca(self, _dt):
        if self.engine.running:
            self.engine.step()
        self._refresh_ui()

    def on_load(self, host_api):
        self.host = host_api

    def on_resume(self):
        if self.owns_clock and self._tick_ev is None:
            interval = 1.0 / max(1.0, float(self.engine.tick_hz))
            self._tick_ev = Clock.schedule_interval(self._step_ca, interval)
        self._refresh_ui()

    def on_pause(self):
        if self._tick_ev is not None:
            self._tick_ev.cancel()
            self._tick_ev = None

    def on_pcb_signal(self, pin_name, payload):
        pin_ins = [t for t in self.engine.tiles.values() if t.kind == "pin_in"]
        matched = [t for t in pin_ins if str(t.params.get("pin_name", "IN")).upper() == str(pin_name).upper()]
        targets = matched or pin_ins
        if targets:
            for pt in targets:
                self.engine.queue_emission(pt.tile_id, "OUT", payload or {"value": 1})
        else:
            for tile in self.engine.tiles.values():
                if tile.kind in ("button", "switch", "latch", "sub_pcb"):
                    self.engine.trigger_tile(tile.tile_id, payload=payload)
                    break
        self.engine.step()
        self._refresh_ui()

    def get_pcb_state(self):
        self.engine._sync_composite_tile_state(self._proxy)
        return {
            "tick": self.engine.tick_count,
            "heads": self.engine.count_heads(),
            "value": self._proxy.state.get("value", ""),
            "active": self._proxy.state.get("active", False),
        }
