"""
Solar Panel Calculator (OpenHubModule)
Sizes solar panel count, series/parallel string wiring, MPPT controller ratings,
LiFePO4 battery bank capacity, roof area, and DC wire gauge.
"""

import math
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.slider import Slider
from kivy.uix.widget import Widget
from kivy.graphics import Color, Rectangle, RoundedRectangle, Line
from kivy.metrics import dp, sp


# Typical monocrystalline panel electrical & physical characteristics by wattage class
def estimate_panel_specs(panel_wp):
    """Return (vmp, voc, imp, area_m2) for a given panel rated wattage (Wp)."""
    wp = max(50.0, float(panel_wp))
    if wp <= 150.0:
        vmp, voc = 18.5, 22.4
    elif wp <= 260.0:
        vmp, voc = 20.4, 24.6
    elif wp <= 360.0:
        vmp, voc = 32.5, 39.2
    else:
        vmp, voc = 34.5, 41.8
    imp = wp / vmp
    # Modern ~21% efficient monocrystalline panel: ~210 W per m²
    area_m2 = wp / 210.0
    return vmp, voc, imp, area_m2


def choose_wire_gauge(current_a, system_v, one_way_m=6.0, max_drop_pct=3.0):
    """
    Recommend copper wire gauge (mm², AWG) keeping voltage drop <= max_drop_pct
    and respecting ampacity safety margins.
    """
    amps = max(0.1, float(current_a))
    volts = max(12.0, float(system_v))
    # Copper resistivity ~0.0175 Ohm*mm²/m, round-trip length = 2 * one_way_m
    max_vdrop = volts * (max_drop_pct / 100.0)
    req_mm2 = (2.0 * one_way_m * amps * 0.0175) / max(0.05, max_vdrop)

    # Standard solar DC cable sizes: (mm2, awg_label, max_amps)
    table = [
        (2.5, "14 AWG", 20.0),
        (4.0, "12 AWG", 30.0),
        (6.0, "10 AWG", 45.0),
        (10.0, "8 AWG", 65.0),
        (16.0, "6 AWG", 95.0),
        (25.0, "4 AWG", 130.0),
        (35.0, "2 AWG", 175.0),
        (50.0, "1/0 AWG", 230.0),
    ]
    for mm2, awg, ampacity in table:
        if mm2 >= req_mm2 and ampacity >= amps * 1.25:
            return mm2, awg
    return 50.0, "1/0 AWG+"


def choose_string_layout(panel_count, panel_voc, system_v):
    """
    Choose a practical (series, parallel) string layout for `panel_count` panels
    targeting an MPPT sweet spot above battery voltage and under safe Voc limits.
    """
    n = max(1, int(panel_count))
    cold_voc = panel_voc * 1.15  # -10°C cold-weather Voc margin

    # Target minimum Vmp/Voc overhead for MPPT tracking
    if system_v <= 12:
        max_mppt_v = 100.0
        min_series = 1
    elif system_v <= 24:
        max_mppt_v = 150.0
        min_series = 2 if panel_voc < 30.0 else 1
    else:
        max_mppt_v = 250.0
        min_series = 3 if panel_voc < 30.0 else 2

    max_series = max(1, int((max_mppt_v * 0.92) // max(1.0, cold_voc)))
    best = (1, n)
    best_score = -1e9

    for s in range(1, min(n, max_series) + 1):
        if n % s != 0:
            continue
        p = n // s
        score = 0.0
        if s >= min_series:
            score += 50.0
        # Prefer balanced / lower-current higher-voltage strings
        score += s * 8.0 - abs(s - p) * 1.5
        if score > best_score:
            best_score = score
            best = (s, p)

    # If prime panel count prevented a multi-series string above min_series, pick closest clean rectangle
    s, p = best
    if s < min_series and max_series >= min_series and n > 1:
        s = min(min_series, max_series)
        p = math.ceil(n / s)
    return s, p


def calculate_solar_system(
    daily_kwh=2.4,
    sun_hours=4.0,
    panel_wp=400.0,
    system_v=24,
    autonomy_days=2.0,
    efficiency=0.80,
    dod=0.80,
    cost_per_watt=0.85,
    grid_rate_kwh=0.28,
):
    """
    Compute complete solar panel array, stringing, MPPT, battery, wire gauge, and ROI metrics.
    """
    daily_kwh = max(0.1, float(daily_kwh))
    sun_hours = max(0.5, float(sun_hours))
    panel_wp = max(50.0, float(panel_wp))
    system_v = int(system_v) if int(system_v) in (12, 24, 48) else 24
    autonomy_days = max(0.5, float(autonomy_days))
    eff = max(0.50, min(0.95, float(efficiency)))
    dod = max(0.50, min(0.95, float(dod)))

    # 1. Required array wattage & panel count
    required_array_wp = (daily_kwh * 1000.0) / (sun_hours * eff)
    min_panels = max(1, math.ceil(required_array_wp / panel_wp))

    vmp, voc, imp, panel_area = estimate_panel_specs(panel_wp)
    series, parallel = choose_string_layout(min_panels, voc, system_v)
    installed_panels = series * parallel
    installed_wp = installed_panels * panel_wp
    est_daily_kwh = (installed_wp * sun_hours * eff) / 1000.0
    total_area_m2 = installed_panels * panel_area

    # 2. String electrical values
    string_vmp = series * vmp
    string_voc = series * voc
    cold_voc = string_voc * 1.15
    array_imp = parallel * imp

    # 3. MPPT charge controller sizing (battery-side charging amps * 1.25 safety factor)
    charge_amps = installed_wp / float(system_v)
    req_mppt_amps = math.ceil((charge_amps * 1.25) / 5.0) * 5
    if cold_voc <= 75.0:
        mppt_v_class = 75
    elif cold_voc <= 100.0:
        mppt_v_class = 100
    elif cold_voc <= 150.0:
        mppt_v_class = 150
    elif cold_voc <= 250.0:
        mppt_v_class = 250
    else:
        mppt_v_class = 450

    # 4. LiFePO4 battery sizing
    battery_kwh = (daily_kwh * autonomy_days) / dod
    battery_ah = (battery_kwh * 1000.0) / float(system_v)

    # 5. PV-to-MPPT wire gauge
    wire_mm2, wire_awg = choose_wire_gauge(array_imp, max(system_v, string_vmp), one_way_m=6.0)

    # 6. Cost & payback estimate (panels + balance of system multiplier)
    panel_cost = installed_wp * float(cost_per_watt)
    annual_kwh = est_daily_kwh * 365.0
    annual_savings = annual_kwh * float(grid_rate_kwh)
    payback_years = (panel_cost / annual_savings) if annual_savings > 1e-6 else 99.9

    return {
        "required_array_wp": required_array_wp,
        "min_panels": min_panels,
        "installed_panels": installed_panels,
        "series": series,
        "parallel": parallel,
        "installed_wp": installed_wp,
        "est_daily_kwh": est_daily_kwh,
        "total_area_m2": total_area_m2,
        "string_vmp": string_vmp,
        "string_voc": string_voc,
        "cold_voc": cold_voc,
        "array_imp": array_imp,
        "mppt_v_class": mppt_v_class,
        "mppt_amps": req_mppt_amps,
        "system_v": system_v,
        "battery_kwh": battery_kwh,
        "battery_ah": battery_ah,
        "wire_mm2": wire_mm2,
        "wire_awg": wire_awg,
        "panel_cost": panel_cost,
        "annual_kwh": annual_kwh,
        "annual_savings": annual_savings,
        "payback_years": payback_years,
    }


class PanelArrayCanvas(Widget):
    """Visualizes the calculated Series x Parallel solar panel grid and bus wiring."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.series = 2
        self.parallel = 2
        self.panel_wp = 400.0
        self.bind(pos=self.redraw, size=self.redraw)

    def set_layout(self, series, parallel, panel_wp):
        self.series = max(1, int(series))
        self.parallel = max(1, int(parallel))
        self.panel_wp = float(panel_wp)
        self.redraw()

    def redraw(self, *args):
        self.canvas.clear()
        x0, y0 = self.x, self.y
        w, h = self.width, self.height
        if w < dp(40) or h < dp(40):
            return

        pad = dp(12)
        ix = x0 + pad
        iy = y0 + pad
        iw = w - 2 * pad
        ih = h - 2 * pad

        # Cap rendered visual cells cleanly if huge commercial array
        cols = min(self.series, 8)
        rows = min(self.parallel, 6)

        with self.canvas:
            # Dark blueprint card background
            Color(0.06, 0.08, 0.12, 1.0)
            RoundedRectangle(pos=(x0, y0), size=(w, h), radius=[dp(10)])
            Color(0.16, 0.66, 0.96, 0.45)
            Line(rounded_rectangle=(x0 + 1, y0 + 1, w - 2, h - 2, dp(10)), width=1.1)

            # Vertical parallel combiner rails on left (-) and right (+)
            rail_l = ix + dp(6)
            rail_r = ix + iw - dp(6)
            grid_x = rail_l + dp(10)
            grid_w = max(dp(20), (rail_r - dp(10)) - grid_x)

            gap_x = dp(6)
            gap_y = dp(7)
            cell_w = max(dp(12), (grid_w - gap_x * (cols - 1)) / cols)
            cell_h = max(dp(10), (ih - gap_y * (rows - 1)) / rows)
            # Keep reasonable aspect ratio so single panels don't look stretched
            max_cell_w = min(cell_w, cell_h * 1.75)
            max_cell_h = min(cell_h, max_cell_w * 0.78)
            total_gw = max_cell_w * cols + gap_x * (cols - 1)
            total_gh = max_cell_h * rows + gap_y * (rows - 1)
            start_x = grid_x + (grid_w - total_gw) * 0.5
            start_y = iy + (ih - total_gh) * 0.5

            # Combiner rails
            if rows > 1:
                y_bot = start_y + max_cell_h * 0.5
                y_top = start_y + total_gh - max_cell_h * 0.5
                Color(0.25, 0.58, 0.95, 0.8)
                Line(points=[rail_l, y_bot, rail_l, y_top], width=dp(1.8))
                Color(0.96, 0.38, 0.28, 0.85)
                Line(points=[rail_r, y_bot, rail_r, y_top], width=dp(1.8))

            for r in range(rows):
                py = start_y + r * (max_cell_h + gap_y)
                mid_y = py + max_cell_h * 0.5

                # String leads to combiner rails
                Color(0.25, 0.58, 0.95, 0.75)
                Line(points=[rail_l, mid_y, start_x, mid_y], width=1.4)
                Color(0.96, 0.38, 0.28, 0.80)
                Line(points=[start_x + total_gw, mid_y, rail_r, mid_y], width=1.4)

                for c in range(cols):
                    px = start_x + c * (max_cell_w + gap_x)

                    # Panel silicon cell body
                    Color(0.08, 0.24, 0.48, 1.0)
                    Rectangle(pos=(px, py), size=(max_cell_w, max_cell_h))

                    # Subtle monocrystalline gridlines inside each panel
                    Color(0.32, 0.68, 0.95, 0.35)
                    Line(
                        points=[px + max_cell_w * 0.5, py + 1, px + max_cell_w * 0.5, py + max_cell_h - 1],
                        width=1.0,
                    )
                    Line(
                        points=[px + 1, mid_y, px + max_cell_w - 1, mid_y],
                        width=1.0,
                    )

                    # Silver aluminum frame
                    Color(0.70, 0.82, 0.95, 0.9)
                    Line(rectangle=(px, py, max_cell_w, max_cell_h), width=1.1)

                    # Series jumper wire to next panel in row
                    if c < cols - 1:
                        Color(0.98, 0.74, 0.14, 0.95)
                        Line(points=[px + max_cell_w, mid_y, px + max_cell_w + gap_x, mid_y], width=1.6)


class OpenHubModule(BoxLayout):
    """Main OpenHub module for Solar Panel Sizing & Wiring Calculation."""

    def __init__(self, **kwargs):
        super().__init__(orientation="vertical", padding=dp(12), spacing=dp(7), **kwargs)
        self.host = None
        self.system_v = 24
        self.last_result = {}

        # 1. Header Row
        header = BoxLayout(size_hint_y=None, height=dp(34), spacing=dp(8))
        title_lbl = Label(
            text="📐 Solar Panel Calculator",
            font_size=sp(17),
            bold=True,
            color=(0.16, 0.72, 0.98, 1.0),
            halign="left",
            valign="middle",
            size_hint_x=0.56,
        )
        title_lbl.bind(size=title_lbl.setter("text_size"))

        self.badge_lbl = Label(
            text="-- Panels | -- kWp",
            font_size=sp(13),
            bold=True,
            color=(0.98, 0.74, 0.14, 1.0),
            halign="right",
            valign="middle",
            size_hint_x=0.44,
        )
        self.badge_lbl.bind(size=self.badge_lbl.setter("text_size"))

        header.add_widget(title_lbl)
        header.add_widget(self.badge_lbl)
        self.add_widget(header)

        # 2. Visual Series x Parallel Array Diagram
        self.array_canvas = PanelArrayCanvas(size_hint_y=0.38)
        self.add_widget(self.array_canvas)

        # 3. KPI Results Grid (2x3 summary cards)
        kpi_grid = GridLayout(cols=2, rows=3, spacing=dp(6), size_hint_y=None, height=dp(118))
        self.kpi_panels = self._make_kpi_label(kpi_grid, (0.98, 0.74, 0.14, 1.0))
        self.kpi_string = self._make_kpi_label(kpi_grid, (0.16, 0.78, 0.98, 1.0))
        self.kpi_mppt = self._make_kpi_label(kpi_grid, (0.20, 0.90, 0.56, 1.0))
        self.kpi_battery = self._make_kpi_label(kpi_grid, (0.68, 0.56, 0.98, 1.0))
        self.kpi_wire = self._make_kpi_label(kpi_grid, (0.96, 0.56, 0.24, 1.0))
        self.kpi_roi = self._make_kpi_label(kpi_grid, (0.76, 0.86, 0.94, 1.0))
        self.add_widget(kpi_grid)

        # 4. System Voltage Selector Row (12V / 24V / 48V)
        volt_row = BoxLayout(size_hint_y=None, height=dp(32), spacing=dp(6))
        v_lbl = Label(
            text="Bus Voltage",
            font_size=sp(12),
            color=(0.80, 0.85, 0.92, 1.0),
            halign="left",
            valign="middle",
            size_hint_x=0.28,
        )
        v_lbl.bind(size=v_lbl.setter("text_size"))
        volt_row.add_widget(v_lbl)

        self.volt_buttons = {}
        for v in (12, 24, 48):
            btn = Button(
                text=f"{v}V",
                background_normal="",
                bold=True,
                font_size=sp(12),
            )
            btn.bind(on_press=lambda _inst, volts=v: self.set_system_voltage(volts))
            self.volt_buttons[v] = btn
            volt_row.add_widget(btn)
        self.add_widget(volt_row)

        # 5. Input Sliders
        sliders_box = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            height=dp(156),
            spacing=dp(4),
        )
        self.sl_kwh, _ = self._add_slider_row(sliders_box, "Daily Usage", 0.5, 25.0, 2.4, "kWh", decimals=1)
        self.sl_sun, _ = self._add_slider_row(sliders_box, "Peak Sun", 1.5, 7.5, 4.0, "h/d", decimals=1)
        self.sl_wp, _ = self._add_slider_row(sliders_box, "Panel Spec", 100, 600, 400, "Wp", decimals=0, step=10)
        self.sl_auto, _ = self._add_slider_row(sliders_box, "Autonomy", 1.0, 5.0, 2.0, "days", decimals=1)
        self.sl_eff, _ = self._add_slider_row(sliders_box, "System Eff", 65, 92, 80, "%", decimals=0)
        self.add_widget(sliders_box)

        # 6. Presets Row
        preset_row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(6))
        presets = [
            ("Van", "van", (0.14, 0.36, 0.56, 1.0)),
            ("Shed", "shed", (0.18, 0.24, 0.34, 1.0)),
            ("Cabin", "cabin", (0.24, 0.20, 0.42, 1.0)),
            ("Home", "home", (0.14, 0.50, 0.36, 1.0)),
        ]
        for label, key, rgba in presets:
            b = Button(
                text=label,
                background_normal="",
                background_color=rgba,
                bold=True,
                font_size=sp(12),
            )
            b.bind(on_press=lambda _inst, k=key: self.apply_preset(k))
            preset_row.add_widget(b)
        self.add_widget(preset_row)

        self._refresh_voltage_buttons()
        self.recalculate()

    def _make_kpi_label(self, parent, color):
        lbl = Label(
            text="--",
            font_size=sp(11.5),
            bold=True,
            color=color,
            halign="center",
            valign="middle",
        )
        lbl.bind(size=lbl.setter("text_size"))
        with lbl.canvas.before:
            Color(0.10, 0.12, 0.18, 1.0)
            bg = RoundedRectangle(pos=lbl.pos, size=lbl.size, radius=[dp(8)])
        lbl.bind(pos=lambda inst, val, r=bg: setattr(r, "pos", val))
        lbl.bind(size=lambda inst, val, r=bg: setattr(r, "size", val))
        parent.add_widget(lbl)
        return lbl

    def _add_slider_row(self, parent, name, vmin, vmax, val, unit, decimals=0, step=0):
        row = BoxLayout(orientation="horizontal", spacing=dp(6), size_hint_y=1.0)
        name_lbl = Label(
            text=name,
            font_size=sp(12),
            color=(0.82, 0.86, 0.92, 1.0),
            halign="left",
            valign="middle",
            size_hint_x=0.25,
        )
        name_lbl.bind(size=name_lbl.setter("text_size"))

        slider = Slider(min=vmin, max=vmax, value=val, step=step, size_hint_x=0.52)

        val_lbl = Label(
            text=f"{val:.{decimals}f} {unit}",
            font_size=sp(12),
            bold=True,
            color=(0.16, 0.72, 0.98, 1.0),
            halign="right",
            valign="middle",
            size_hint_x=0.23,
        )
        val_lbl.bind(size=val_lbl.setter("text_size"))

        def on_val(_inst, new_val):
            val_lbl.text = f"{new_val:.{decimals}f} {unit}"
            self.recalculate()

        slider.bind(value=on_val)
        row.add_widget(name_lbl)
        row.add_widget(slider)
        row.add_widget(val_lbl)
        parent.add_widget(row)
        return slider, val_lbl

    def _vibrate(self, ms=20):
        if self.host and getattr(self.host, "hardware", None):
            self.host.hardware.vibrate(ms)

    def _refresh_voltage_buttons(self):
        for v, btn in self.volt_buttons.items():
            if v == self.system_v:
                btn.background_color = (0.16, 0.66, 0.96, 1.0)
                btn.color = (0.04, 0.06, 0.10, 1.0)
            else:
                btn.background_color = (0.14, 0.16, 0.22, 1.0)
                btn.color = (0.78, 0.84, 0.90, 1.0)

    def set_system_voltage(self, volts):
        self._vibrate(20)
        self.system_v = int(volts)
        self._refresh_voltage_buttons()
        self.recalculate()

    def apply_preset(self, name):
        self._vibrate(25)
        key = str(name).strip().lower()
        if key == "van":
            self.system_v = 12
            self.sl_kwh.value = 1.2
            self.sl_sun.value = 4.0
            self.sl_wp.value = 200
            self.sl_auto.value = 2.0
            self.sl_eff.value = 80
        elif key == "shed":
            self.system_v = 24
            self.sl_kwh.value = 2.5
            self.sl_sun.value = 3.5
            self.sl_wp.value = 300
            self.sl_auto.value = 2.0
            self.sl_eff.value = 80
        elif key == "cabin":
            self.system_v = 24
            self.sl_kwh.value = 5.0
            self.sl_sun.value = 4.0
            self.sl_wp.value = 400
            self.sl_auto.value = 2.5
            self.sl_eff.value = 82
        elif key == "home":
            self.system_v = 48
            self.sl_kwh.value = 14.0
            self.sl_sun.value = 4.5
            self.sl_wp.value = 450
            self.sl_auto.value = 2.0
            self.sl_eff.value = 84
        self._refresh_voltage_buttons()
        self.recalculate()

    def recalculate(self, *args):
        res = calculate_solar_system(
            daily_kwh=float(self.sl_kwh.value),
            sun_hours=float(self.sl_sun.value),
            panel_wp=float(self.sl_wp.value),
            system_v=self.system_v,
            autonomy_days=float(self.sl_auto.value),
            efficiency=float(self.sl_eff.value) / 100.0,
        )
        self.last_result = res

        self.badge_lbl.text = (
            f"{res['installed_panels']}x {int(self.sl_wp.value)}W | {res['installed_wp']/1000:.2f} kWp"
        )
        self.kpi_panels.text = (
            f"ARRAY: {res['installed_panels']} Panels ({res['installed_wp']:.0f} Wp)\n"
            f"Area: {res['total_area_m2']:.1f} m² | Yield: {res['est_daily_kwh']:.1f} kWh/d"
        )
        self.kpi_string.text = (
            f"LAYOUT: {res['series']}S x {res['parallel']}P String\n"
            f"Vmp {res['string_vmp']:.0f}V | Cold Voc {res['cold_voc']:.0f}V | {res['array_imp']:.1f}A"
        )
        self.kpi_mppt.text = (
            f"MPPT CONTROLLER\n"
            f"{res['mppt_v_class']}V / {res['mppt_amps']}A ({res['system_v']}V Bus)"
        )
        self.kpi_battery.text = (
            f"LiFePO4 BATTERY (80% DoD)\n"
            f"{res['battery_kwh']:.1f} kWh | {res['battery_ah']:.0f} Ah @ {res['system_v']}V"
        )
        self.kpi_wire.text = (
            f"PV CABLE (6m Run, <3% Drop)\n"
            f"{res['wire_mm2']:.1f} mm² ({res['wire_awg']})"
        )
        self.kpi_roi.text = (
            f"EST. PANELS: ${res['panel_cost']:.0f}\n"
            f"Save ${res['annual_savings']:.0f}/yr ({res['payback_years']:.1f} yr ROI)"
        )

        self.array_canvas.set_layout(res["series"], res["parallel"], float(self.sl_wp.value))

    def get_world_state(self):
        return {
            "daily_kwh": round(float(self.sl_kwh.value), 2),
            "sun_hours": round(float(self.sl_sun.value), 2),
            "panel_wp": round(float(self.sl_wp.value), 0),
            "system_v": self.system_v,
            "autonomy_days": round(float(self.sl_auto.value), 1),
            "efficiency_pct": round(float(self.sl_eff.value), 0),
            "installed_panels": self.last_result.get("installed_panels", 0),
            "series": self.last_result.get("series", 1),
            "parallel": self.last_result.get("parallel", 1),
            "installed_wp": round(self.last_result.get("installed_wp", 0.0), 1),
            "mppt_v_class": self.last_result.get("mppt_v_class", 100),
            "mppt_amps": self.last_result.get("mppt_amps", 30),
            "battery_kwh": round(self.last_result.get("battery_kwh", 0.0), 2),
            "battery_ah": round(self.last_result.get("battery_ah", 0.0), 1),
            "wire_awg": self.last_result.get("wire_awg", ""),
        }

    def handle_world_action(self, action):
        if not isinstance(action, dict):
            return {"ok": False, "error": "Action must be a dict"}
        cmd = str(action.get("type", "")).lower()
        if cmd == "apply_preset":
            self.apply_preset(action.get("preset", "van"))
        elif cmd == "set_params":
            if "daily_kwh" in action:
                self.sl_kwh.value = max(0.5, min(25.0, float(action["daily_kwh"])))
            if "sun_hours" in action:
                self.sl_sun.value = max(1.5, min(7.5, float(action["sun_hours"])))
            if "panel_wp" in action:
                self.sl_wp.value = max(100.0, min(600.0, float(action["panel_wp"])))
            if "autonomy_days" in action:
                self.sl_auto.value = max(1.0, min(5.0, float(action["autonomy_days"])))
            if "efficiency_pct" in action:
                self.sl_eff.value = max(65.0, min(92.0, float(action["efficiency_pct"])))
            if "system_v" in action and int(action["system_v"]) in (12, 24, 48):
                self.system_v = int(action["system_v"])
                self._refresh_voltage_buttons()
            self.recalculate()
        else:
            return {"ok": False, "error": f"Unknown action type '{cmd}'"}
        return {"ok": True, "state": self.get_world_state()}

    # --- OpenHub Lifecycle Hooks ---
    def on_load(self, host_api):
        self.host = host_api
        if host_api and hasattr(host_api, "register_world_bridge"):
            host_api.register_world_bridge(self.get_world_state, self.handle_world_action)

    def on_resume(self):
        self.recalculate()

    def on_pause(self):
        if self.host and hasattr(self.host, "unregister_world_bridge"):
            self.host.unregister_world_bridge()
