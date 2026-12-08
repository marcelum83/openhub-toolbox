"""
Solar Energy Studio (OpenHubModule)
Interactive photovoltaic array simulator, battery SOC & autonomy planner,
and live Pixel tilt/compass/lux solar alignment tool.
"""

import datetime
import math
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.slider import Slider
from kivy.uix.widget import Widget
from kivy.graphics import Color, Rectangle, Line, Ellipse, Triangle
from kivy.metrics import dp, sp
from kivy.clock import Clock


def solar_declination_deg(day_of_year):
    """Approximate solar declination angle in degrees (-23.44 to +23.44)."""
    doy = max(1, min(366, int(day_of_year)))
    return 23.44 * math.sin(math.radians((360.0 / 365.0) * (doy - 81)))


def optimal_tilt_deg(latitude_deg, day_of_year):
    """Recommended fixed panel tilt (degrees from horizontal) for latitude and season."""
    decl = solar_declination_deg(day_of_year)
    # Solar noon zenith distance = |lat - decl|
    tilt = abs(float(latitude_deg) - decl)
    return max(0.0, min(75.0, tilt))


def solar_position(latitude_deg, day_of_year, solar_hour):
    """
    Compute (elevation_deg, azimuth_deg) for a given latitude, day of year, and solar hour (0-24).
    Azimuth is degrees clockwise from true North (0=N, 90=E, 180=S, 270=W).
    """
    lat_r = math.radians(max(-89.5, min(89.5, float(latitude_deg))))
    decl_r = math.radians(solar_declination_deg(day_of_year))
    hour_angle_r = math.radians(15.0 * (float(solar_hour) - 12.0))

    sin_elev = (
        math.sin(lat_r) * math.sin(decl_r)
        + math.cos(lat_r) * math.cos(decl_r) * math.cos(hour_angle_r)
    )
    sin_elev = max(-1.0, min(1.0, sin_elev))
    elev_r = math.asin(sin_elev)
    elev_deg = math.degrees(elev_r)

    cos_elev = max(1e-6, math.cos(elev_r))
    cos_az = (
        math.sin(decl_r) - math.sin(elev_r) * math.sin(lat_r)
    ) / (cos_elev * max(1e-6, math.cos(lat_r)))
    cos_az = max(-1.0, min(1.0, cos_az))
    az_deg = math.degrees(math.acos(cos_az))
    if hour_angle_r > 0:
        az_deg = 360.0 - az_deg
    return elev_deg, az_deg % 360.0


def panel_incidence_cos(sun_elev_deg, sun_az_deg, panel_tilt_deg, panel_az_deg):
    """Cosine of angle of incidence between sun vector and tilted panel normal."""
    if sun_elev_deg <= 0.0:
        return 0.0
    elev_r = math.radians(sun_elev_deg)
    tilt_r = math.radians(max(0.0, min(90.0, float(panel_tilt_deg))))
    az_diff_r = math.radians(float(sun_az_deg) - float(panel_az_deg))
    cos_inc = (
        math.sin(elev_r) * math.cos(tilt_r)
        + math.cos(elev_r) * math.sin(tilt_r) * math.cos(az_diff_r)
    )
    return max(0.0, cos_inc)


def lux_to_irradiance_wm2(lux):
    """Approximate daylight illuminance (Lux) to solar irradiance (W/m², ~115 lx per W/m²)."""
    return max(0.0, min(1200.0, float(lux) / 115.0))


def simulate_solar_day(
    array_wp=400.0,
    tilt_deg=35.0,
    azimuth_deg=180.0,
    battery_wh=2560.0,
    load_w=85.0,
    latitude_deg=51.5,
    day_of_year=172,
    cloud_cover=0.20,
    system_eff=0.82,
    initial_soc_pct=60.0,
    soc_floor_pct=10.0,
):
    """
    Simulate a 24-hour photovoltaic generation and LiFePO4 battery balance cycle.
    Returns a structured dict with hourly arrays and daily KPIs.
    """
    array_wp = max(10.0, float(array_wp))
    tilt_deg = max(0.0, min(85.0, float(tilt_deg)))
    azimuth_deg = float(azimuth_deg) % 360.0
    battery_wh = max(100.0, float(battery_wh))
    load_w = max(0.0, float(load_w))
    cloud = max(0.0, min(0.95, float(cloud_cover)))
    eff = max(0.3, min(1.0, float(system_eff)))
    charge_eff = 0.95

    pv_watts = []
    load_watts = []
    soc_pct = []
    irradiance_wm2 = []
    sun_elevations = []

    soc = max(soc_floor_pct, min(100.0, float(initial_soc_pct)))
    daily_yield_wh = 0.0
    daily_load_wh = 0.0
    daily_surplus_wh = 0.0
    blackout_hours = 0

    for hr in range(24):
        solar_hr = hr + 0.5
        elev_deg, sun_az_deg = solar_position(latitude_deg, day_of_year, solar_hr)
        sun_elevations.append(elev_deg)

        if elev_deg > 0.0:
            sin_e = math.sin(math.radians(elev_deg))
            # Clear-sky direct normal irradiance with atmospheric airmass attenuation
            airmass = min(10.0, 1.0 / max(0.10, sin_e))
            clear_dni = 980.0 * (0.76 ** (airmass ** 0.678))
            cos_inc = panel_incidence_cos(elev_deg, sun_az_deg, tilt_deg, azimuth_deg)

            # Direct beam shrinks strongly with cloud cover; diffuse sky still contributes
            direct_poa = clear_dni * cos_inc * (1.0 - 0.85 * cloud)
            sky_view = 0.5 * (1.0 + math.cos(math.radians(tilt_deg)))
            diffuse_poa = 140.0 * sin_e * sky_view * (0.35 + 0.65 * (1.0 - 0.45 * cloud))
            poa_wm2 = max(0.0, min(1150.0, direct_poa + diffuse_poa))
        else:
            poa_wm2 = 0.0

        irradiance_wm2.append(poa_wm2)
        gen_w = array_wp * (poa_wm2 / 1000.0) * eff
        pv_watts.append(gen_w)
        load_watts.append(load_w)

        net_wh = gen_w - load_w
        if net_wh >= 0.0:
            delta_soc = (net_wh * charge_eff / battery_wh) * 100.0
            new_soc = soc + delta_soc
            if new_soc > 100.0:
                daily_surplus_wh += ((new_soc - 100.0) / 100.0) * battery_wh
                soc = 100.0
            else:
                soc = new_soc
        else:
            delta_soc = (net_wh / battery_wh) * 100.0
            new_soc = soc + delta_soc
            if new_soc <= soc_floor_pct:
                soc = soc_floor_pct
                blackout_hours += 1
            else:
                soc = new_soc

        soc_pct.append(soc)
        daily_yield_wh += gen_w
        daily_load_wh += load_w

    opt_tilt = optimal_tilt_deg(latitude_deg, day_of_year)
    opt_az = 180.0 if float(latitude_deg) >= 0.0 else 0.0
    tilt_err = abs(tilt_deg - opt_tilt)
    az_diff = abs(((azimuth_deg - opt_az + 180.0) % 360.0) - 180.0)
    align_score = max(0.0, min(100.0, 100.0 - tilt_err * 0.9 - az_diff * 0.35))

    usable_wh = battery_wh * ((100.0 - soc_floor_pct) / 100.0)
    autonomy_days = (usable_wh / daily_load_wh) if daily_load_wh > 1e-6 else 99.9

    return {
        "pv_watts": pv_watts,
        "load_watts": load_watts,
        "soc_pct": soc_pct,
        "irradiance_wm2": irradiance_wm2,
        "sun_elevations": sun_elevations,
        "daily_yield_kwh": daily_yield_wh / 1000.0,
        "daily_load_kwh": daily_load_wh / 1000.0,
        "net_kwh": (daily_yield_wh - daily_load_wh) / 1000.0,
        "surplus_kwh": daily_surplus_wh / 1000.0,
        "peak_watts": max(pv_watts) if pv_watts else 0.0,
        "min_soc_pct": min(soc_pct) if soc_pct else initial_soc_pct,
        "end_soc_pct": soc_pct[-1] if soc_pct else initial_soc_pct,
        "autonomy_days": min(99.9, autonomy_days),
        "blackout_hours": blackout_hours,
        "optimal_tilt_deg": opt_tilt,
        "optimal_azimuth_deg": opt_az,
        "alignment_score": align_score,
    }


class SolarViewport(Widget):
    """Custom Kivy canvas rendering a live PV->MPPT->Battery schematic and 24h energy chart."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.sim = simulate_solar_day()
        self.tilt_deg = 35.0
        self.azimuth_deg = 180.0
        self.cloud_cover = 0.20
        self.array_wp = 400.0
        self.load_w = 85.0
        self.anim_phase = 0.0
        self.sim_hour = 12.0
        self.live_aim = False
        self.live_lux = 0.0

        self.bind(pos=self.redraw, size=self.redraw)

    def update_data(self, sim_result, tilt_deg, azimuth_deg, cloud_cover, array_wp, load_w, live_aim=False, live_lux=0.0):
        self.sim = sim_result
        self.tilt_deg = tilt_deg
        self.azimuth_deg = azimuth_deg
        self.cloud_cover = cloud_cover
        self.array_wp = array_wp
        self.load_w = load_w
        self.live_aim = live_aim
        self.live_lux = live_lux
        self.redraw()

    def step_animation(self, dt):
        self.anim_phase = (self.anim_phase + dt * 0.55) % 1.0
        self.sim_hour = (self.sim_hour + dt * 1.4) % 24.0
        self.redraw()

    def redraw(self, *args):
        self.canvas.clear()
        x0, y0 = self.x, self.y
        w, h = self.width, self.height
        if w < dp(40) or h < dp(40):
            return

        pad = dp(10)
        ix = x0 + pad
        iy = y0 + pad
        iw = w - 2 * pad
        ih = h - 2 * pad

        chart_h = ih * 0.52
        chart_y = iy + dp(8)
        schem_y = chart_y + chart_h + dp(12)
        schem_h = max(dp(44), ih - chart_h - dp(22))

        with self.canvas:
            # Dark obsidian backdrop + solar amber frame
            Color(0.05, 0.06, 0.09, 1.0)
            Rectangle(pos=(x0, y0), size=(w, h))
            Color(0.98, 0.72, 0.12, 0.45)
            Line(rectangle=(x0 + 1, y0 + 1, w - 2, h - 2), width=1.0)

            self._draw_schematic(ix, schem_y, iw, schem_h)
            self._draw_chart(ix, chart_y, iw, chart_h)

    def _draw_schematic(self, sx, sy, sw, sh):
        hr_idx = int(self.sim_hour) % 24
        cur_pv = self.sim["pv_watts"][hr_idx]
        cur_soc = self.sim["soc_pct"][hr_idx]
        cur_elev = self.sim["sun_elevations"][hr_idx]

        # Subtle horizon line
        ground_y = sy + sh * 0.14
        Color(0.20, 0.24, 0.32, 0.7)
        Line(points=[sx, ground_y, sx + sw, ground_y], width=1.0)

        # --- Sun Arc & Animated Sun ---
        sun_norm = max(0.0, min(1.0, (self.sim_hour - 5.0) / 14.0))
        sun_x = sx + sw * (0.06 + 0.30 * sun_norm)
        sun_arc = math.sin(sun_norm * math.pi) if 5.0 <= self.sim_hour <= 19.0 else 0.0
        sun_y = ground_y + sh * (0.18 + 0.62 * max(0.0, sun_arc))

        if cur_elev > 0.0:
            sun_alpha = max(0.30, 1.0 - 0.65 * self.cloud_cover)
            sr = dp(7)
            Color(1.0, 0.80, 0.18, sun_alpha * 0.25)
            Ellipse(pos=(sun_x - sr * 2.0, sun_y - sr * 2.0), size=(sr * 4.0, sr * 4.0))
            Color(1.0, 0.82, 0.18, sun_alpha)
            Ellipse(pos=(sun_x - sr, sun_y - sr), size=(sr * 2.0, sr * 2.0))
        else:
            # Night moon glyph
            mr = dp(5)
            Color(0.55, 0.70, 0.95, 0.75)
            Ellipse(pos=(sx + sw * 0.12 - mr, sy + sh * 0.78 - mr), size=(mr * 2, mr * 2))

        # --- Tilted PV Panel ---
        panel_cx = sx + sw * 0.22
        panel_base_y = ground_y
        mast_h = sh * 0.22
        pivot_y = panel_base_y + mast_h

        # Mount tripod / mast
        Color(0.45, 0.52, 0.62, 0.9)
        Line(points=[panel_cx, panel_base_y, panel_cx, pivot_y], width=dp(2.0))
        Line(points=[panel_cx - dp(12), panel_base_y, panel_cx + dp(12), panel_base_y], width=dp(2.0))

        # Panel bar angled at self.tilt_deg
        half_len = min(sw * 0.13, dp(42))
        tilt_rad = math.radians(self.tilt_deg)
        dx = math.cos(tilt_rad) * half_len
        dy = math.sin(tilt_rad) * half_len
        p1x, p1y = panel_cx - dx, pivot_y + dy
        p2x, p2y = panel_cx + dx, pivot_y - dy

        # Sunbeams hitting panel when daytime
        if cur_elev > 0.0 and cur_pv > 1.0:
            beam_alpha = max(0.15, min(0.75, (cur_pv / max(1.0, self.array_wp)) * 0.9))
            Color(1.0, 0.80, 0.20, beam_alpha)
            for frac in (-0.45, 0.0, 0.45):
                tx = panel_cx + dx * frac
                ty = pivot_y - dy * frac
                Line(points=[sun_x, sun_y - dp(6), tx, ty], width=1.1)

        # Panel frame + deep blue silicon glow
        Color(0.10, 0.36, 0.72, 1.0)
        Line(points=[p1x, p1y, p2x, p2y], width=dp(5.0))
        Color(0.35, 0.78, 1.0, 0.95)
        Line(points=[p1x, p1y, p2x, p2y], width=dp(1.6))

        # --- MPPT Charge Controller ---
        mppt_w = sw * 0.13
        mppt_h = sh * 0.34
        mppt_x = sx + sw * 0.44
        mppt_y = ground_y + sh * 0.18
        Color(0.12, 0.15, 0.22, 1.0)
        Rectangle(pos=(mppt_x, mppt_y), size=(mppt_w, mppt_h))
        Color(0.98, 0.72, 0.12, 0.85 if cur_pv > 5.0 else 0.35)
        Line(rectangle=(mppt_x, mppt_y, mppt_w, mppt_h), width=1.4)
        # Status LED on MPPT
        led_r = dp(2.8)
        if cur_pv > self.load_w:
            Color(0.18, 0.90, 0.48, 1.0)
        elif cur_pv > 5.0:
            Color(0.98, 0.72, 0.12, 1.0)
        else:
            Color(0.35, 0.42, 0.55, 0.8)
        Ellipse(
            pos=(mppt_x + mppt_w * 0.5 - led_r, mppt_y + mppt_h * 0.65 - led_r),
            size=(led_r * 2, led_r * 2),
        )

        # --- LiFePO4 Battery Bank ---
        bat_w = sw * 0.15
        bat_h = sh * 0.54
        bat_x = sx + sw * 0.65
        bat_y = ground_y + sh * 0.08
        # Terminal cap
        cap_w = bat_w * 0.36
        Color(0.55, 0.62, 0.72, 0.85)
        Rectangle(pos=(bat_x + (bat_w - cap_w) * 0.5, bat_y + bat_h), size=(cap_w, dp(4)))
        # Outer body
        Color(0.09, 0.11, 0.16, 1.0)
        Rectangle(pos=(bat_x, bat_y), size=(bat_w, bat_h))

        # SOC fill
        soc_frac = max(0.0, min(1.0, cur_soc / 100.0))
        if cur_soc >= 50.0:
            bat_rgba = (0.14, 0.85, 0.52, 0.88)
        elif cur_soc >= 25.0:
            bat_rgba = (0.96, 0.64, 0.12, 0.90)
        else:
            bat_rgba = (0.94, 0.28, 0.25, 0.92)
        fill_pad = dp(2.5)
        fill_h = max(dp(2), (bat_h - 2 * fill_pad) * soc_frac)
        Color(*bat_rgba)
        Rectangle(
            pos=(bat_x + fill_pad, bat_y + fill_pad),
            size=(bat_w - 2 * fill_pad, fill_h),
        )
        Color(0.70, 0.78, 0.88, 0.85)
        Line(rectangle=(bat_x, bat_y, bat_w, bat_h), width=1.3)

        # --- DC/AC Load Bus ---
        load_w_box = sw * 0.11
        load_h_box = sh * 0.34
        load_x = sx + sw * 0.87
        load_y = ground_y + sh * 0.18
        Color(0.14, 0.12, 0.20, 1.0)
        Rectangle(pos=(load_x, load_y), size=(load_w_box, load_h_box))
        Color(0.02, 0.78, 0.92, 0.85)
        Line(rectangle=(load_x, load_y, load_w_box, load_h_box), width=1.3)

        # --- Connecting Wires & Animated Energy Pulses ---
        wire_y = mppt_y + mppt_h * 0.5
        # PV -> MPPT
        Color(0.98, 0.72, 0.12, 0.65)
        Line(points=[panel_cx + dp(6), pivot_y, mppt_x, wire_y], width=1.5)
        # MPPT -> Battery
        Color(0.20, 0.85, 0.55, 0.65)
        Line(points=[mppt_x + mppt_w, wire_y, bat_x, wire_y], width=1.5)
        # Battery -> Load
        Color(0.02, 0.78, 0.92, 0.65)
        Line(points=[bat_x + bat_w, wire_y, load_x, wire_y], width=1.5)

        pr = dp(3.0)
        # Gold PV pulses when generating
        if cur_pv > 5.0:
            Color(1.0, 0.84, 0.20, 1.0)
            for i in range(2):
                u = (self.anim_phase + i * 0.5) % 1.0
                px = (panel_cx + dp(6)) + (mppt_x - (panel_cx + dp(6))) * u
                py = pivot_y + (wire_y - pivot_y) * u
                Ellipse(pos=(px - pr, py - pr), size=(pr * 2, pr * 2))

            Color(0.22, 0.95, 0.55, 1.0)
            u2 = self.anim_phase
            px2 = (mppt_x + mppt_w) + (bat_x - (mppt_x + mppt_w)) * u2
            Ellipse(pos=(px2 - pr, wire_y - pr), size=(pr * 2, pr * 2))

        # Cyan load draw pulses
        if self.load_w > 1.0:
            Color(0.10, 0.85, 1.0, 0.95)
            u3 = self.anim_phase
            px3 = (bat_x + bat_w) + (load_x - (bat_x + bat_w)) * u3
            Ellipse(pos=(px3 - pr, wire_y - pr), size=(pr * 2, pr * 2))

    def _draw_chart(self, cx, cy, cw, ch):
        # Chart backdrop
        Color(0.08, 0.10, 0.15, 1.0)
        Rectangle(pos=(cx, cy), size=(cw, ch))
        Color(0.22, 0.26, 0.34, 0.85)
        Line(rectangle=(cx, cy, cw, ch), width=1.0)

        # Horizontal reference gridlines (20% reserve floor, 50%, 80%)
        for frac, rgba in [
            (0.20, (0.94, 0.30, 0.25, 0.30)),
            (0.50, (0.35, 0.42, 0.55, 0.28)),
            (0.80, (0.15, 0.82, 0.48, 0.25)),
        ]:
            gy = cy + frac * ch
            Color(*rgba)
            Line(points=[cx, gy, cx + cw, gy], width=1.0)

        # Vertical 6-hour dividers (06:00, 12:00, 18:00)
        Color(0.24, 0.28, 0.36, 0.45)
        for hr in (6, 12, 18):
            gx = cx + (hr / 23.0) * cw
            Line(points=[gx, cy, gx, cy + ch], width=1.0)

        pv_series = self.sim["pv_watts"]
        soc_series = self.sim["soc_pct"]
        max_w = max(self.array_wp, self.load_w * 1.25, max(pv_series) if pv_series else 100.0, 50.0)

        # Load reference line (Coral / Orange-Red)
        load_y = cy + max(0.0, min(1.0, self.load_w / max_w)) * ch
        Color(0.95, 0.40, 0.28, 0.78)
        Line(points=[cx, load_y, cx + cw, load_y], width=1.3)

        # PV Generation curve (Solar Gold)
        pv_pts = []
        for i, val in enumerate(pv_series):
            px = cx + (i / 23.0) * cw
            py = cy + max(0.0, min(1.0, val / max_w)) * ch
            pv_pts.extend([px, py])
        Color(0.98, 0.74, 0.14, 0.98)
        Line(points=pv_pts, width=2.1)

        # Battery SOC curve (0-100% mapped onto chart height, Cyan/Mint)
        soc_pts = []
        for i, val in enumerate(soc_series):
            px = cx + (i / 23.0) * cw
            py = cy + max(0.0, min(1.0, val / 100.0)) * ch
            soc_pts.extend([px, py])
        Color(0.08, 0.88, 0.76, 0.98)
        Line(points=soc_pts, width=2.0)

        # Animated current-hour sweep line
        sweep_x = cx + (self.sim_hour / 23.0) * cw
        if sweep_x <= cx + cw:
            Color(1.0, 1.0, 1.0, 0.32)
            Line(points=[sweep_x, cy, sweep_x, cy + ch], width=1.0)


class OpenHubModule(BoxLayout):
    """Main OpenHub module for Photovoltaic Energy Modeling & Live Solar Alignment."""

    PCB_PINS = {
        "inputs": ["sun_pulse", "load_spike"],
        "outputs": ["battery_low", "surplus_power"],
    }

    def __init__(self, **kwargs):
        super().__init__(orientation="vertical", padding=dp(12), spacing=dp(7), **kwargs)
        self.host = None
        self.event_clock = None
        self.sensor_clock = None
        self.is_running = True
        self.live_aim = False
        self._aim_locked = False

        # Geographic / seasonal state (defaults to UK latitude & today's day of year)
        self.latitude_deg = 51.5
        self.day_of_year = datetime.date.today().timetuple().tm_yday
        self.azimuth_deg = 180.0
        self.live_lux = 0.0
        self.last_sim = {}

        # 1. Header Row
        header = BoxLayout(size_hint_y=None, height=dp(34), spacing=dp(8))
        self.title_lbl = Label(
            text="☀️ Solar Energy Studio",
            font_size=sp(17),
            bold=True,
            color=(0.98, 0.74, 0.14, 1.0),
            halign="left",
            valign="middle",
            size_hint_x=0.46,
        )
        self.title_lbl.bind(size=self.title_lbl.setter("text_size"))

        self.status_lbl = Label(
            text="Yield: -- kWh | Min SOC: --%",
            font_size=sp(13),
            color=(0.76, 0.82, 0.88, 1.0),
            halign="right",
            valign="middle",
            size_hint_x=0.54,
        )
        self.status_lbl.bind(size=self.status_lbl.setter("text_size"))

        header.add_widget(self.title_lbl)
        header.add_widget(self.status_lbl)
        self.add_widget(header)

        # 2. Metrics / Legend Strip
        self.metrics_lbl = Label(
            text="Gold: PV (W) | Cyan: SOC (%) | Red: Load (W)",
            font_size=sp(11),
            color=(0.66, 0.74, 0.84, 1.0),
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=dp(20),
        )
        self.metrics_lbl.bind(size=self.metrics_lbl.setter("text_size"))
        self.add_widget(self.metrics_lbl)

        # 3. Interactive Visual Viewport
        self.viewport = SolarViewport(size_hint_y=1.0)
        self.add_widget(self.viewport)

        # 4. Live Alignment Readout Banner (compact)
        self.aim_lbl = Label(
            text="Azimuth: 180° S | Optimal Tilt: --° | Alignment: --%",
            font_size=sp(11),
            bold=True,
            color=(0.08, 0.88, 0.76, 1.0),
            halign="center",
            valign="middle",
            size_hint_y=None,
            height=dp(20),
        )
        self.aim_lbl.bind(size=self.aim_lbl.setter("text_size"))
        self.add_widget(self.aim_lbl)

        # 5. Parameter Sliders
        sliders_box = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            height=dp(168),
            spacing=dp(4),
        )
        self.sl_array, self.lbl_array = self._add_slider_row(
            sliders_box, "Array Size", 100, 4000, 400, "Wp", decimals=0
        )
        self.sl_tilt, self.lbl_tilt = self._add_slider_row(
            sliders_box, "Panel Tilt", 0, 75, 35, "°", decimals=0
        )
        self.sl_batt, self.lbl_batt = self._add_slider_row(
            sliders_box, "Battery", 500, 15000, 2560, "Wh", decimals=0
        )
        self.sl_load, self.lbl_load = self._add_slider_row(
            sliders_box, "Avg Load", 10, 800, 85, "W", decimals=0
        )
        self.sl_cloud, self.lbl_cloud = self._add_slider_row(
            sliders_box, "Cloud Cover", 0, 90, 20, "%", decimals=0
        )
        self.add_widget(sliders_box)

        # 6. Bottom Controls & Presets
        ctrl_row = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(5))

        self.btn_toggle = Button(
            text="Pause",
            background_normal="",
            background_color=(0.85, 0.45, 0.05, 1.0),
            bold=True,
            font_size=sp(12),
        )
        self.btn_toggle.bind(on_press=self.toggle_animation)

        self.btn_aim = Button(
            text="Live Aim",
            background_normal="",
            background_color=(0.12, 0.36, 0.56, 1.0),
            bold=True,
            font_size=sp(12),
        )
        self.btn_aim.bind(on_press=self.toggle_live_aim)

        btn_van = Button(
            text="Van 400W",
            background_normal="",
            background_color=(0.16, 0.18, 0.26, 1.0),
            bold=True,
            font_size=sp(12),
        )
        btn_van.bind(on_press=lambda *_: self.apply_preset("van"))

        btn_cabin = Button(
            text="Cabin 2kW",
            background_normal="",
            background_color=(0.18, 0.22, 0.30, 1.0),
            bold=True,
            font_size=sp(12),
        )
        btn_cabin.bind(on_press=lambda *_: self.apply_preset("cabin"))

        btn_winter = Button(
            text="Winter",
            background_normal="",
            background_color=(0.24, 0.20, 0.38, 1.0),
            bold=True,
            font_size=sp(12),
        )
        btn_winter.bind(on_press=lambda *_: self.apply_preset("winter"))

        btn_summer = Button(
            text="Summer",
            background_normal="",
            background_color=(0.68, 0.48, 0.08, 1.0),
            bold=True,
            font_size=sp(12),
        )
        btn_summer.bind(on_press=lambda *_: self.apply_preset("summer"))

        for btn in (self.btn_toggle, self.btn_aim, btn_van, btn_cabin, btn_winter, btn_summer):
            ctrl_row.add_widget(btn)

        self.add_widget(ctrl_row)

        self.recalculate()
        self._start_clock()

    def _add_slider_row(self, parent, name, vmin, vmax, val, unit, decimals=0):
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

        slider = Slider(min=vmin, max=vmax, value=val, size_hint_x=0.53)

        val_lbl = Label(
            text=f"{val:.{decimals}f} {unit}",
            font_size=sp(12),
            bold=True,
            color=(0.98, 0.74, 0.14, 1.0),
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

    def _vibrate(self, ms=25):
        if self.host and getattr(self.host, "hardware", None):
            self.host.hardware.vibrate(ms)

    def apply_preset(self, preset_name):
        """Apply a named solar hardware/season scenario."""
        self._vibrate(25)
        key = str(preset_name).strip().lower()
        if key == "van":
            self.azimuth_deg = 180.0
            self.day_of_year = 172
            self.sl_array.value = 400
            self.sl_tilt.value = 15
            self.sl_batt.value = 2560
            self.sl_load.value = 75
            self.sl_cloud.value = 20
        elif key == "cabin":
            self.azimuth_deg = 180.0
            self.day_of_year = 140
            self.sl_array.value = 2000
            self.sl_tilt.value = 35
            self.sl_batt.value = 10240
            self.sl_load.value = 320
            self.sl_cloud.value = 25
        elif key == "winter":
            self.azimuth_deg = 180.0
            self.day_of_year = 355
            self.sl_tilt.value = 60
            self.sl_cloud.value = 55
        elif key == "summer":
            self.azimuth_deg = 180.0
            self.day_of_year = 172
            self.sl_tilt.value = 28
            self.sl_cloud.value = 10
        self.recalculate()

    def toggle_animation(self, *args):
        self._vibrate(25)
        self.is_running = not self.is_running
        if self.is_running:
            self.btn_toggle.text = "Pause"
            self.btn_toggle.background_color = (0.85, 0.45, 0.05, 1.0)
            self._start_clock()
        else:
            self.btn_toggle.text = "Play"
            self.btn_toggle.background_color = (0.15, 0.68, 0.38, 1.0)
            self._stop_clock()

    def toggle_live_aim(self, *args):
        """Toggle live Pixel IMU tilt + magnetometer azimuth + ambient lux polling."""
        self._vibrate(30)
        self.live_aim = not self.live_aim
        if self.live_aim:
            self.btn_aim.text = "Aim: ON"
            self.btn_aim.background_color = (0.12, 0.72, 0.45, 1.0)
            if self.host and getattr(self.host, "hardware", None):
                self.host.hardware.start_sensors()
            self._start_sensor_clock()
        else:
            self.btn_aim.text = "Live Aim"
            self.btn_aim.background_color = (0.12, 0.36, 0.56, 1.0)
            self._stop_sensor_clock()
            if self.host and getattr(self.host, "hardware", None):
                self.host.hardware.stop_sensors()
        self.recalculate()

    def _poll_sensors(self, dt):
        if not self.live_aim:
            return
        hw = getattr(self.host, "hardware", None) if self.host else None
        if hw is None:
            return

        pitch, _roll, _sim_o = hw.get_orientation_angles()
        heading, _sim_h = hw.get_compass_heading()
        lux, _sim_l = hw.get_lux()

        self.live_lux = float(lux)
        self.azimuth_deg = float(heading) % 360.0
        measured_tilt = max(0.0, min(75.0, abs(float(pitch))))
        self.sl_tilt.value = measured_tilt

        opt_t = self.last_sim.get("optimal_tilt_deg", 35.0)
        aligned_now = abs(measured_tilt - opt_t) <= 5.0
        if aligned_now and not self._aim_locked:
            self._aim_locked = True
            self._vibrate(40)
        elif not aligned_now:
            self._aim_locked = False

    def recalculate(self, *args):
        array_wp = float(self.sl_array.value)
        tilt_deg = float(self.sl_tilt.value)
        battery_wh = float(self.sl_batt.value)
        load_w = float(self.sl_load.value)
        cloud_pct = float(self.sl_cloud.value)

        sim = simulate_solar_day(
            array_wp=array_wp,
            tilt_deg=tilt_deg,
            azimuth_deg=self.azimuth_deg,
            battery_wh=battery_wh,
            load_w=load_w,
            latitude_deg=self.latitude_deg,
            day_of_year=self.day_of_year,
            cloud_cover=cloud_pct / 100.0,
        )
        self.last_sim = sim

        net_sign = "+" if sim["net_kwh"] >= 0 else ""
        self.status_lbl.text = (
            f"Yield: {sim['daily_yield_kwh']:.2f} kWh | Min SOC: {sim['min_soc_pct']:.0f}%"
        )
        self.metrics_lbl.text = (
            f"Peak: {sim['peak_watts']:.0f} W  |  Net: {net_sign}{sim['net_kwh']:.2f} kWh/d  |  "
            f"Autonomy: {sim['autonomy_days']:.1f}d  |  End SOC: {sim['end_soc_pct']:.0f}%"
        )

        cardinal = self._azimuth_to_cardinal(self.azimuth_deg)
        if self.live_aim:
            est_wm2 = lux_to_irradiance_wm2(self.live_lux)
            self.aim_lbl.text = (
                f"LIVE AIM: {self.azimuth_deg:.0f}° {cardinal} | Tilt {tilt_deg:.0f}° "
                f"(Opt {sim['optimal_tilt_deg']:.0f}°) | {est_wm2:.0f} W/m² | Score {sim['alignment_score']:.0f}%"
            )
        else:
            self.aim_lbl.text = (
                f"Azimuth: {self.azimuth_deg:.0f}° {cardinal}  |  "
                f"Optimal Tilt: {sim['optimal_tilt_deg']:.0f}°  |  "
                f"Alignment: {sim['alignment_score']:.0f}%  |  DOY {self.day_of_year}"
            )

        self.viewport.update_data(
            sim,
            tilt_deg=tilt_deg,
            azimuth_deg=self.azimuth_deg,
            cloud_cover=cloud_pct / 100.0,
            array_wp=array_wp,
            load_w=load_w,
            live_aim=self.live_aim,
            live_lux=self.live_lux,
        )

        # Emit opt-in PCB Lab pins on boundary events
        if self.host and hasattr(self.host, "emit_pin"):
            if sim["min_soc_pct"] <= 20.0:
                self.host.emit_pin("battery_low", value=round(sim["min_soc_pct"], 1))
            if sim["net_kwh"] > 0.5 and sim["end_soc_pct"] >= 95.0:
                self.host.emit_pin("surplus_power", value=round(sim["net_kwh"], 2))

    @staticmethod
    def _azimuth_to_cardinal(deg):
        dirs = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
        idx = int(((float(deg) % 360.0) + 22.5) // 45.0) % 8
        return dirs[idx]

    def get_world_state(self):
        """Structured snapshot for OpenHub's World Observation Bus."""
        return {
            "array_wp": round(float(self.sl_array.value), 1),
            "tilt_deg": round(float(self.sl_tilt.value), 1),
            "azimuth_deg": round(float(self.azimuth_deg), 1),
            "battery_wh": round(float(self.sl_batt.value), 1),
            "load_w": round(float(self.sl_load.value), 1),
            "cloud_pct": round(float(self.sl_cloud.value), 1),
            "latitude_deg": self.latitude_deg,
            "day_of_year": self.day_of_year,
            "live_aim": self.live_aim,
            "daily_yield_kwh": round(self.last_sim.get("daily_yield_kwh", 0.0), 3),
            "daily_load_kwh": round(self.last_sim.get("daily_load_kwh", 0.0), 3),
            "net_kwh": round(self.last_sim.get("net_kwh", 0.0), 3),
            "min_soc_pct": round(self.last_sim.get("min_soc_pct", 0.0), 1),
            "end_soc_pct": round(self.last_sim.get("end_soc_pct", 0.0), 1),
            "autonomy_days": round(self.last_sim.get("autonomy_days", 0.0), 2),
            "optimal_tilt_deg": round(self.last_sim.get("optimal_tilt_deg", 0.0), 1),
            "alignment_score": round(self.last_sim.get("alignment_score", 0.0), 1),
        }

    def handle_world_action(self, action):
        """Execute a structured action from an agent or remote controller."""
        if not isinstance(action, dict):
            return {"ok": False, "error": "Action must be a dict"}
        cmd = str(action.get("type", "")).lower()
        if cmd == "apply_preset":
            self.apply_preset(action.get("preset", "van"))
        elif cmd == "set_params":
            if "array_wp" in action:
                self.sl_array.value = max(100.0, min(4000.0, float(action["array_wp"])))
            if "tilt_deg" in action:
                self.sl_tilt.value = max(0.0, min(75.0, float(action["tilt_deg"])))
            if "battery_wh" in action:
                self.sl_batt.value = max(500.0, min(15000.0, float(action["battery_wh"])))
            if "load_w" in action:
                self.sl_load.value = max(10.0, min(800.0, float(action["load_w"])))
            if "cloud_pct" in action:
                self.sl_cloud.value = max(0.0, min(90.0, float(action["cloud_pct"])))
            if "azimuth_deg" in action:
                self.azimuth_deg = float(action["azimuth_deg"]) % 360.0
            if "day_of_year" in action:
                self.day_of_year = max(1, min(366, int(action["day_of_year"])))
            self.recalculate()
        elif cmd == "toggle_live_aim":
            self.toggle_live_aim()
        else:
            return {"ok": False, "error": f"Unknown action type '{cmd}'"}
        return {"ok": True, "state": self.get_world_state()}

    def _start_clock(self):
        if self.event_clock is None and self.is_running:
            self.event_clock = Clock.schedule_interval(self.viewport.step_animation, 1.0 / 30.0)

    def _stop_clock(self):
        if self.event_clock is not None:
            self.event_clock.cancel()
            self.event_clock = None

    def _start_sensor_clock(self):
        if self.sensor_clock is None and self.live_aim:
            self.sensor_clock = Clock.schedule_interval(self._poll_sensors, 1.0 / 10.0)

    def _stop_sensor_clock(self):
        if self.sensor_clock is not None:
            self.sensor_clock.cancel()
            self.sensor_clock = None

    # --- OpenHub Lifecycle Hooks ---
    def on_load(self, host_api):
        self.host = host_api
        if host_api and hasattr(host_api, "on_pin"):
            host_api.on_pin(
                "sun_pulse",
                lambda _pin, _payload: setattr(
                    self.sl_cloud, "value", max(0.0, float(self.sl_cloud.value) - 10.0)
                ),
            )
            host_api.on_pin(
                "load_spike",
                lambda _pin, _payload: setattr(
                    self.sl_load, "value", min(800.0, float(self.sl_load.value) + 50.0)
                ),
            )
        if host_api and hasattr(host_api, "register_world_bridge"):
            host_api.register_world_bridge(self.get_world_state, self.handle_world_action)

    def on_resume(self):
        self._start_clock()
        if self.live_aim:
            if self.host and getattr(self.host, "hardware", None):
                self.host.hardware.start_sensors()
            self._start_sensor_clock()

    def on_pause(self):
        self._stop_clock()
        self._stop_sensor_clock()
        if self.live_aim and self.host and getattr(self.host, "hardware", None):
            self.host.hardware.stop_sensors()
        if self.host and hasattr(self.host, "clear_pin_handlers"):
            self.host.clear_pin_handlers()
        if self.host and hasattr(self.host, "unregister_world_bridge"):
            self.host.unregister_world_bridge()
