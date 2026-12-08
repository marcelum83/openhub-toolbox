"""
Earthship Thermal Mass Simulator (OpenHubModule)
Interactive passive solar, rainwater thermal battery, and thermosiphon
underfloor heating model for a campervan + lean-to greenhouse retrofit.
"""

import math
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.slider import Slider
from kivy.uix.widget import Widget
from kivy.graphics import Color, Rectangle, Line, Ellipse
from kivy.metrics import dp, sp
from kivy.clock import Clock


class ThermalViewport(Widget):
    """Custom canvas rendering a live schematic and 24-hour thermal curve."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.hours_indoor = [18.0] * 24
        self.hours_tank = [35.0] * 24
        self.hours_outdoor = [2.0] * 24
        self.flow_phase = 0.0
        self.flow_active = True
        self.u_value = 0.25
        self.water_liters = 600.0
        self.collector_area = 4.5
        self.ua_watts_k = 8.0
        self.daily_solar_kwh = 4.5
        self.daily_loss_kwh = 3.5

        self.bind(pos=self.redraw, size=self.redraw)

    def update_data(
        self,
        indoor,
        tank,
        outdoor,
        u_value,
        water_liters,
        collector_area,
        ua_watts_k,
        daily_solar_kwh,
        daily_loss_kwh,
    ):
        self.hours_indoor = indoor
        self.hours_tank = tank
        self.hours_outdoor = outdoor
        self.u_value = u_value
        self.water_liters = water_liters
        self.collector_area = collector_area
        self.ua_watts_k = ua_watts_k
        self.daily_solar_kwh = daily_solar_kwh
        self.daily_loss_kwh = daily_loss_kwh
        self.redraw()

    def step_animation(self, dt):
        self.flow_phase = (self.flow_phase + dt * 0.45) % 1.0
        self.redraw()

    def redraw(self, *args):
        self.canvas.clear()
        x0, y0 = self.x, self.y
        w, h = self.width, self.height
        if w < dp(40) or h < dp(40):
            return

        pad = dp(10)
        inner_x = x0 + pad
        inner_y = y0 + pad
        inner_w = w - 2 * pad
        inner_h = h - 2 * pad

        # Split viewport: top 42% schematic, bottom 54% 24h temperature chart
        chart_h = inner_h * 0.54
        chart_y = inner_y + dp(14)
        schem_y = chart_y + chart_h + dp(14)
        schem_h = max(dp(40), inner_h - chart_h - dp(28))

        with self.canvas:
            # Dark cyber background & cyan viewport border
            Color(0.06, 0.06, 0.09, 1.0)
            Rectangle(pos=(x0, y0), size=(w, h))
            Color(0.02, 0.71, 0.83, 0.4)
            Line(rectangle=(x0 + 1, y0 + 1, w - 2, h - 2), width=1.0)

            # --- 1. SCHEMATIC (Top Section) ---
            self._draw_schematic(inner_x, schem_y, inner_w, schem_h)

            # --- 2. 24-HOUR CURVE (Bottom Section) ---
            self._draw_chart(inner_x, chart_y, inner_w, chart_h)

    def _draw_schematic(self, sx, sy, sw, sh):
        van_w = sw * 0.46
        van_h = sh * 0.62
        van_x = sx + sw * 0.08
        van_y = sy + sh * 0.14

        gh_w = sw * 0.28
        gh_x = van_x + van_w
        gh_y = van_y

        # Insulated umbrella roof (thickness scales with better insulation)
        insul_factor = max(0.0, min(1.0, (1.2 - self.u_value) / 1.05))
        roof_thick = dp(3) + dp(8) * insul_factor
        Color(0.18, 0.22, 0.28, 1.0)
        Rectangle(
            pos=(van_x - dp(8), van_y + van_h + dp(4)),
            size=(van_w + dp(16), roof_thick),
        )
        Color(0.02, 0.71, 0.83, 0.75)
        Line(
            points=[
                van_x - dp(12), van_y + van_h + dp(4) + roof_thick,
                van_x + van_w + dp(12), van_y + van_h + dp(4) + roof_thick,
            ],
            width=1.6,
        )

        # Campervan body
        avg_in = sum(self.hours_indoor) / 24.0
        warm_t = max(0.0, min(1.0, (avg_in - 5.0) / 18.0))
        Color(0.10 + 0.18 * warm_t, 0.14 + 0.06 * warm_t, 0.22 - 0.08 * warm_t, 0.9)
        Rectangle(pos=(van_x, van_y), size=(van_w, van_h))
        Color(0.55, 0.65, 0.75, 0.8)
        Line(rectangle=(van_x, van_y, van_w, van_h), width=1.2)

        # Lean-to greenhouse glazing
        Color(0.02, 0.71, 0.83, 0.14)
        Rectangle(pos=(gh_x, gh_y), size=(gh_w, van_h * 0.85))
        Color(0.02, 0.71, 0.83, 0.8)
        Line(
            points=[
                gh_x, gh_y + van_h * 0.95,
                gh_x + gh_w, gh_y + van_h * 0.35,
                gh_x + gh_w, gh_y,
                gh_x, gh_y,
            ],
            width=1.2,
        )

        # Rainwater thermal battery tank inside greenhouse
        tank_scale = max(0.35, min(1.0, self.water_liters / 2000.0))
        tank_w = gh_w * 0.42
        tank_h = van_h * (0.30 + 0.45 * tank_scale)
        tank_x = gh_x + gh_w * 0.16
        tank_y = gh_y + dp(3)

        avg_tank = sum(self.hours_tank) / 24.0
        tank_heat = max(0.0, min(1.0, (avg_tank - 15.0) / 45.0))
        Color(0.15 + 0.75 * tank_heat, 0.30 + 0.20 * tank_heat, 0.75 - 0.55 * tank_heat, 0.9)
        Rectangle(pos=(tank_x, tank_y), size=(tank_w, tank_h))
        Color(0.9, 0.95, 1.0, 0.7)
        Line(rectangle=(tank_x, tank_y, tank_w, tank_h), width=1.0)

        # Thermosiphon underfloor pipe loop
        loop_y_top = van_y + dp(8)
        loop_y_bot = van_y + dp(3)
        pipe_pts = [
            tank_x, tank_y + tank_h * 0.8,
            van_x + dp(10), loop_y_top,
            van_x + dp(10), loop_y_bot,
            tank_x, tank_y + dp(4),
        ]
        Color(0.95, 0.48, 0.12, 0.85)
        Line(points=pipe_pts[:4], width=1.6)
        Color(0.20, 0.55, 0.95, 0.85)
        Line(points=pipe_pts[2:], width=1.4)

        # Animated thermosiphon flow pulses
        for i in range(3):
            t = (self.flow_phase + i / 3.0) % 1.0
            if t < 0.5:
                u = t * 2.0
                px = tank_x + (van_x + dp(10) - tank_x) * u
                py = (tank_y + tank_h * 0.8) + (loop_y_top - (tank_y + tank_h * 0.8)) * u
                Color(1.0, 0.65, 0.15, 1.0)
            else:
                u = (t - 0.5) * 2.0
                px = (van_x + dp(10)) + (tank_x - (van_x + dp(10))) * u
                py = loop_y_bot + (tank_y + dp(4) - loop_y_bot) * u
                Color(0.25, 0.75, 1.0, 1.0)
            r = dp(3)
            Ellipse(pos=(px - r, py - r), size=(r * 2, r * 2))

        # Sun rays hitting greenhouse
        sun_x = gh_x + gh_w * 0.88
        sun_y = sy + sh * 0.88
        Color(0.98, 0.78, 0.15, 0.95)
        sr = dp(6)
        Ellipse(pos=(sun_x - sr, sun_y - sr), size=(sr * 2, sr * 2))
        Color(0.98, 0.78, 0.15, 0.35)
        for offset in (-dp(10), 0, dp(10)):
            Line(
                points=[sun_x + offset, sun_y - dp(8), gh_x + gh_w * 0.5 + offset, gh_y + van_h * 0.45],
                width=1.0,
            )

    def _draw_chart(self, cx, cy, cw, ch):
        # Chart frame
        Color(0.10, 0.11, 0.16, 1.0)
        Rectangle(pos=(cx, cy), size=(cw, ch))
        Color(0.22, 0.26, 0.34, 0.8)
        Line(rectangle=(cx, cy, cw, ch), width=1.0)

        t_min, t_max = -10.0, 65.0

        def map_y(temp):
            clamped = max(t_min, min(t_max, temp))
            return cy + ((clamped - t_min) / (t_max - t_min)) * ch

        # Horizontal reference gridlines (0°C, 18°C comfort, 40°C)
        for ref_t, rgba in [
            (0.0, (0.35, 0.55, 0.95, 0.30)),
            (18.0, (0.15, 0.80, 0.45, 0.40)),
            (40.0, (0.85, 0.45, 0.10, 0.25)),
        ]:
            gy = map_y(ref_t)
            Color(*rgba)
            Line(points=[cx, gy, cx + cw, gy], width=1.0)

        # Vertical 6-hour dividers
        Color(0.22, 0.25, 0.32, 0.45)
        for hr in (6, 12, 18):
            gx = cx + (hr / 23.0) * cw
            Line(points=[gx, cy, gx, cy + ch], width=1.0)

        def build_points(series):
            pts = []
            for i, val in enumerate(series):
                px = cx + (i / 23.0) * cw
                py = map_y(val)
                pts.extend([px, py])
            return pts

        # Plot Outdoor (Blue), Indoor (Cyan/Green), Water Tank (Amber)
        Color(0.35, 0.55, 0.95, 0.9)
        Line(points=build_points(self.hours_outdoor), width=1.4)

        Color(0.95, 0.52, 0.12, 0.9)
        Line(points=build_points(self.hours_tank), width=1.6)

        Color(0.02, 0.90, 0.72, 1.0)
        Line(points=build_points(self.hours_indoor), width=2.2)


class OpenHubModule(BoxLayout):
    """Main Open Hub module for Earthship Campervan Thermal Mass Modeling."""

    # Opt-in PCB Lab pins: wire `freeze_alert` to a LED/synth or pulse `sun_boost` from a clock
    PCB_PINS = {"inputs": ["sun_boost"], "outputs": ["freeze_alert"]}

    def __init__(self, **kwargs):
        super().__init__(orientation="vertical", padding=dp(12), spacing=dp(8), **kwargs)
        self.host = None
        self.event_clock = None
        self.is_running = True

        # Envelope surface area (m²) for campervan + small lean-to greenhouse
        self.envelope_area_m2 = 32.0
        self.target_indoor_c = 20.0

        # 1. Header Row
        header = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(8))
        self.title_lbl = Label(
            text="☀ Earthship Thermal Sim",
            font_size=sp(17),
            bold=True,
            color=(0.02, 0.71, 0.83, 1.0),
            halign="left",
            valign="middle",
            size_hint_x=0.48,
        )
        self.title_lbl.bind(size=self.title_lbl.setter("text_size"))

        self.status_lbl = Label(
            text="Min In: --°C | Tank: --°C",
            font_size=sp(13),
            color=(0.7, 0.7, 0.8, 1.0),
            halign="right",
            valign="middle",
            size_hint_x=0.52,
        )
        self.status_lbl.bind(size=self.status_lbl.setter("text_size"))

        header.add_widget(self.title_lbl)
        header.add_widget(self.status_lbl)
        self.add_widget(header)

        # 2. Legend / Metrics Strip
        self.metrics_lbl = Label(
            text="Cyan: Indoor  |  Amber: Tank  |  Blue: Outside  |  Green Line: 18°C",
            font_size=sp(11),
            color=(0.62, 0.72, 0.80, 1.0),
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=dp(20),
        )
        self.metrics_lbl.bind(size=self.metrics_lbl.setter("text_size"))
        self.add_widget(self.metrics_lbl)

        # 3. Main Interactive Viewport
        self.viewport = ThermalViewport(size_hint_y=1.0)
        self.add_widget(self.viewport)

        # 4. Slider Controls
        sliders_box = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            height=dp(170),
            spacing=dp(4),
        )
        self.sl_water, self.lbl_water = self._add_slider_row(
            sliders_box, "Water Mass", 100, 2000, 600, "L"
        )
        self.sl_uval, self.lbl_uval = self._add_slider_row(
            sliders_box, "Roof/Wall U", 0.15, 1.20, 0.25, "W/m²K", decimals=2
        )
        self.sl_solar, self.lbl_solar = self._add_slider_row(
            sliders_box, "Glazing/Coll", 1.0, 12.0, 4.5, "m²", decimals=1
        )
        self.sl_out, self.lbl_out = self._add_slider_row(
            sliders_box, "Winter Low", -10.0, 15.0, 0.0, "°C", decimals=1
        )
        self.sl_sun, self.lbl_sun = self._add_slider_row(
            sliders_box, "Sun Hours", 0.5, 8.0, 2.5, "h", decimals=1
        )
        self.add_widget(sliders_box)

        # 5. Bottom Control Row
        ctrl_row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))

        self.btn_toggle = Button(
            text="Pause",
            background_normal="",
            background_color=(0.85, 0.45, 0.05, 1.0),
            bold=True,
            font_size=sp(13),
        )
        self.btn_toggle.bind(on_press=self.toggle_animation)

        btn_winter = Button(
            text="UK Winter",
            background_normal="",
            background_color=(0.14, 0.14, 0.20, 1.0),
            bold=True,
            font_size=sp(13),
        )
        btn_winter.bind(on_press=lambda *_: self.apply_preset(800, 0.22, 5.5, -2.0, 2.0))

        btn_spring = Button(
            text="Spring",
            background_normal="",
            background_color=(0.18, 0.18, 0.26, 1.0),
            bold=True,
            font_size=sp(13),
        )
        btn_spring.bind(on_press=lambda *_: self.apply_preset(600, 0.28, 4.5, 6.0, 5.0))

        btn_bare = Button(
            text="Bare Van",
            background_normal="",
            background_color=(0.54, 0.36, 0.96, 0.9),
            bold=True,
            font_size=sp(13),
        )
        btn_bare.bind(on_press=lambda *_: self.apply_preset(150, 1.05, 2.0, 0.0, 2.5))

        self.live_twin_active = False
        self._twin_clock = None
        self.btn_twin = Button(
            text="Twin",
            background_normal="",
            background_color=(0.08, 0.30, 0.34, 1.0),
            color=(0.25, 0.96, 1.0, 1.0),
            bold=True,
            font_size=sp(13),
        )
        self.btn_twin.bind(on_press=self.toggle_live_twin)

        btn_reset = Button(
            text="Reset",
            background_normal="",
            background_color=(0.3, 0.1, 0.1, 1.0),
            color=(1.0, 0.4, 0.4, 1.0),
            bold=True,
            font_size=sp(13),
        )
        btn_reset.bind(on_press=lambda *_: self.apply_preset(600, 0.25, 4.5, 0.0, 2.5))

        for btn in (self.btn_toggle, btn_winter, btn_spring, btn_bare, self.btn_twin, btn_reset):
            ctrl_row.add_widget(btn)

        self.add_widget(ctrl_row)

        self.recalculate()
        self._start_clock()

    def _add_slider_row(self, parent, name, vmin, vmax, val, unit, decimals=0):
        row = BoxLayout(orientation="horizontal", spacing=dp(6), size_hint_y=1.0)
        name_lbl = Label(
            text=name,
            font_size=sp(12),
            color=(0.8, 0.85, 0.9, 1.0),
            halign="left",
            valign="middle",
            size_hint_x=0.26,
        )
        name_lbl.bind(size=name_lbl.setter("text_size"))

        slider = Slider(min=vmin, max=vmax, value=val, size_hint_x=0.52)

        val_lbl = Label(
            text=f"{val:.{decimals}f} {unit}",
            font_size=sp(12),
            bold=True,
            color=(0.02, 0.71, 0.83, 1.0),
            halign="right",
            valign="middle",
            size_hint_x=0.22,
        )
        val_lbl.bind(size=val_lbl.setter("text_size"))

        def on_val(instance, new_val):
            val_lbl.text = f"{new_val:.{decimals}f} {unit}"
            self.recalculate()

        slider.bind(value=on_val)
        row.add_widget(name_lbl)
        row.add_widget(slider)
        row.add_widget(val_lbl)
        parent.add_widget(row)
        return slider, val_lbl

    def _vibrate(self, ms=30):
        if self.host and getattr(self.host, "hardware", None):
            self.host.hardware.vibrate(ms)

    def apply_preset(self, water, uval, solar, out_low, sun_h):
        self._vibrate(30)
        self.sl_water.value = water
        self.sl_uval.value = uval
        self.sl_solar.value = solar
        self.sl_out.value = out_low
        self.sl_sun.value = sun_h
        self.recalculate()

    def toggle_animation(self, *args):
        self._vibrate(30)
        self.is_running = not self.is_running
        if self.is_running:
            self.btn_toggle.text = "Pause"
            self.btn_toggle.background_color = (0.85, 0.45, 0.05, 1.0)
            self._start_clock()
        else:
            self.btn_toggle.text = "Flow"
            self.btn_toggle.background_color = (0.15, 0.68, 0.38, 1.0)
            self._stop_clock()

    def recalculate(self, *args):
        """Run a 3-day hourly thermal balance to reach steady-state 24h cycle."""
        water_l = float(self.sl_water.value)
        u_val = float(self.sl_uval.value)
        coll_m2 = float(self.sl_solar.value)
        out_low = float(self.sl_out.value)
        sun_hrs = float(self.sl_sun.value)

        # Thermal capacities in Wh/K
        tank_cap_wh_k = water_l * 1.163       # Water: 4.186 kJ/kgK = 1.163 Wh/LK
        cabin_cap_wh_k = 180.0                # Lightweight van interior + framing
        ua_w_k = self.envelope_area_m2 * u_val
        tank_loss_w_k = 1.2                   # Well-insulated buffer tank loss
        floor_coupling_w_k = 32.0             # Underfloor radiant heat transfer

        # Effective solar thermal yield (~420 W/m² peak net into water)
        peak_solar_w = coll_m2 * 420.0
        sun_start = 12.0 - sun_hrs / 2.0
        sun_end = 12.0 + sun_hrs / 2.0

        t_tank = max(out_low + 15.0, 28.0)
        t_in = max(out_low + 8.0, 15.0)

        out_series, in_series, tank_series = [], [], []
        daily_solar_wh = 0.0
        daily_loss_wh = 0.0

        # Simulate 72 hours (3 identical days); keep final 24h for steady state
        for step in range(72):
            hr = step % 24
            # Diurnal outdoor curve: coldest at 04:00, warmest (+5°C) at 14:00
            t_out = out_low + 2.5 * (1.0 + math.sin((hr - 9.0) * math.pi / 12.0))

            # Solar gain during daylight window (sine bell curve)
            q_solar_w = 0.0
            if sun_start <= hr <= sun_end and sun_hrs > 0:
                phase = (hr - sun_start) / sun_hrs
                q_solar_w = peak_solar_w * math.sin(phase * math.pi)

            # Thermosiphon / underfloor loop transfers heat when cabin needs warmth
            q_floor_w = 0.0
            if t_tank > t_in and t_in < self.target_indoor_c:
                drive = t_tank - t_in
                demand_scale = min(1.0, (self.target_indoor_c - t_in) / 3.0)
                q_floor_w = floor_coupling_w_k * drive * demand_scale

            # Envelope & tank standby losses
            q_loss_cabin_w = ua_w_k * (t_in - t_out)
            q_loss_tank_w = tank_loss_w_k * (t_tank - (t_out + 4.0))

            # Update temperatures (1-hour step -> W * 1h = Wh)
            t_tank += (q_solar_w - q_floor_w - q_loss_tank_w) / tank_cap_wh_k
            t_tank = max(t_out, min(75.0, t_tank))

            t_in += (q_floor_w - q_loss_cabin_w) / cabin_cap_wh_k
            t_in = max(t_out, min(35.0, t_in))

            if step >= 48:
                out_series.append(t_out)
                in_series.append(t_in)
                tank_series.append(t_tank)
                daily_solar_wh += q_solar_w
                daily_loss_wh += max(0.0, q_loss_cabin_w)

        min_in = min(in_series)
        max_tank = max(tank_series)
        solar_kwh = daily_solar_wh / 1000.0
        loss_kwh = daily_loss_wh / 1000.0

        self.status_lbl.text = (
            f"Min In: {min_in:.1f}°C | Peak Tank: {max_tank:.1f}°C"
        )
        self.metrics_lbl.text = (
            f"UA: {ua_w_k:.1f} W/K  |  Gain: {solar_kwh:.1f} kWh/d  |  "
            f"Loss: {loss_kwh:.1f} kWh/d  |  Tank Cap: {tank_cap_wh_k / 1000:.2f} kWh/°C"
        )

        self.viewport.update_data(
            in_series,
            tank_series,
            out_series,
            u_val,
            water_l,
            coll_m2,
            ua_w_k,
            solar_kwh,
            loss_kwh,
        )
        if min_in < 5.0 and self.host and hasattr(self.host, "emit_pin"):
            self.host.emit_pin("freeze_alert", value=round(min_in, 1))

    def _start_clock(self):
        if self.event_clock is None and self.is_running:
            self.event_clock = Clock.schedule_interval(self.viewport.step_animation, 1.0 / 30.0)

    def _stop_clock(self):
        if self.event_clock is not None:
            self.event_clock.cancel()
            self.event_clock = None

    # --- Open Hub Lifecycle Hooks ---
    def on_load(self, host_api):
        self.host = host_api
        if host_api and hasattr(host_api, "on_pin"):
            host_api.on_pin(
                "sun_boost",
                lambda _pin, _payload: setattr(self.sl_sun, "value", min(8.0, float(self.sl_sun.value) + 0.5)),
            )

    def on_resume(self):
        self._start_clock()

    def toggle_live_twin(self, *_args):
        """Toggle live off-grid sensor polling (Pi / ESP32 digital twin mode)."""
        self._vibrate(25)
        self.live_twin_active = not self.live_twin_active
        if self.live_twin_active:
            self.btn_twin.text = "LIVE"
            self.btn_twin.background_color = (0.12, 0.68, 0.46, 1.0)
            self._poll_live_twin(0)
            if self._twin_clock is None:
                self._twin_clock = Clock.schedule_interval(self._poll_live_twin, 3.0)
        else:
            self.btn_twin.text = "Twin"
            self.btn_twin.background_color = (0.08, 0.30, 0.34, 1.0)
            if self._twin_clock is not None:
                self._twin_clock.cancel()
                self._twin_clock = None

    def _poll_live_twin(self, _dt):
        if not self.host or not hasattr(self.host, "get_live_sensors"):
            return
        snap = self.host.get_live_sensors(timeout=0.8)
        if not isinstance(snap, dict) or not snap.get("timestamp"):
            return
        if snap.get("outdoor_temp_c") is not None:
            self.sl_out.value = max(-10.0, min(15.0, float(snap["outdoor_temp_c"])))
        cab = snap.get("cabin_temp_c")
        tnk = snap.get("tank_temp_c")
        if cab is not None or tnk is not None:
            cab_s = f"{float(cab):.1f}°C" if cab is not None else "--"
            tnk_s = f"{float(tnk):.1f}°C" if tnk is not None else "--"
            self.status_lbl.text = f"LIVE Cab: {cab_s} | Tank: {tnk_s}"

    def on_pause(self):
        self._stop_clock()
        if getattr(self, "_twin_clock", None) is not None:
            self._twin_clock.cancel()
            self._twin_clock = None
        if self.host and hasattr(self.host, "clear_pin_handlers"):
            self.host.clear_pin_handlers()