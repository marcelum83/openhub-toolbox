"""
OpenHub Design System & Color Tokens
Obsidian dark background with glowing neon cyberpunk accents.
"""
import os


def register_bundled_fonts():
    """Register bundled DejaVu Sans & Mono fonts so symbols/code render cleanly without tofu boxes."""
    try:
        from kivy.core.text import LabelBase
        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        fonts_dir = os.path.join(root_dir, "assets", "fonts")
        sans_reg = os.path.join(fonts_dir, "DejaVuSans.ttf")
        sans_bold = os.path.join(fonts_dir, "DejaVuSans-Bold.ttf")
        mono_reg = os.path.join(fonts_dir, "DejaVuSansMono.ttf")
        mono_bold = os.path.join(fonts_dir, "DejaVuSansMono-Bold.ttf")
        if os.path.isfile(sans_reg):
            LabelBase.register(
                name="Roboto",
                fn_regular=sans_reg,
                fn_bold=sans_bold if os.path.isfile(sans_bold) else sans_reg,
            )
        if os.path.isfile(mono_reg):
            LabelBase.register(
                name="Mono",
                fn_regular=mono_reg,
                fn_bold=mono_bold if os.path.isfile(mono_bold) else mono_reg,
            )
    except Exception:
        pass


register_bundled_fonts()


class ColorSystem:
    # Backgrounds
    BG_DARK = (0.05, 0.05, 0.08, 1.0)       # #0D0D14
    SURFACE = (0.09, 0.09, 0.13, 1.0)       # #171721
    SURFACE_HOVER = (0.13, 0.13, 0.19, 1.0) # #212130
    SURFACE_BORDER = (0.2, 0.2, 0.28, 0.6)
    DRAWER_BG = (0.07, 0.07, 0.11, 0.98)     # Deep dark overlay
    DOCK_BG = (0.10, 0.10, 0.15, 0.85)       # Translucent dock
    
    # Accent Colors
    PRIMARY = (0.02, 0.71, 0.83, 1.0)       # Cyber Cyan #05B4D4
    SECONDARY = (0.54, 0.36, 0.96, 1.0)     # Neon Violet #8A5CF5
    SUCCESS = (0.15, 0.68, 0.38, 1.0)       # Emerald Green #27AE60
    WARNING = (0.95, 0.61, 0.07, 1.0)       # Amber Gold #F39C12
    DANGER = (0.91, 0.30, 0.24, 1.0)        # Crimson Red #E74C3C
    ORANGE = (0.95, 0.45, 0.15, 1.0)        # Flame Orange
    TEAL = (0.05, 0.80, 0.75, 1.0)          # Electric Teal
    MAGENTA = (0.85, 0.20, 0.65, 1.0)       # Cyber Magenta
    
    # Text
    TEXT_PRIMARY = (0.95, 0.95, 0.97, 1.0)
    TEXT_MUTED = (0.65, 0.65, 0.75, 1.0)
    TEXT_HINT = (0.45, 0.45, 0.55, 1.0)

    # Icon Palettes Mapping (Universal Monograms + Roboto-safe Accents)
    MODULE_ICONS = {
        "copper_loop": {"badge": "LOOP", "symbol": "(~)", "bg": (0.04, 0.19, 0.22, 1.0), "border": (0.10, 0.90, 0.96, 1.0), "accent": (0.25, 0.98, 1.0, 1.0)},
        "pulse_key": {"badge": "KEY", "symbol": "[*]", "bg": (0.05, 0.16, 0.24, 1.0), "border": (0.16, 0.78, 1.0, 1.0), "accent": (0.35, 0.88, 1.0, 1.0)},
        "toggle_latch": {"badge": "LAT", "symbol": "[-]", "bg": (0.05, 0.20, 0.14, 1.0), "border": (0.15, 0.82, 0.48, 1.0), "accent": (0.28, 0.96, 0.60, 1.0)},
        "copper_diode": {"badge": "DIO", "symbol": "->|", "bg": (0.24, 0.14, 0.04, 1.0), "border": (0.94, 0.60, 0.18, 1.0), "accent": (1.0, 0.74, 0.30, 1.0)},
        "delay_loop": {"badge": "DLY", "symbol": "~~~", "bg": (0.06, 0.15, 0.26, 1.0), "border": (0.26, 0.64, 0.98, 1.0), "accent": (0.45, 0.78, 1.0, 1.0)},
        "xor_gate": {"badge": "XOR", "symbol": "^=", "bg": (0.16, 0.08, 0.26, 1.0), "border": (0.64, 0.42, 0.98, 1.0), "accent": (0.78, 0.62, 1.0, 1.0)},
        "and_gate": {"badge": "AND", "symbol": "&=", "bg": (0.22, 0.07, 0.24, 1.0), "border": (0.86, 0.36, 0.94, 1.0), "accent": (0.96, 0.56, 1.0, 1.0)},
        "pulse_counter": {"badge": "CNT", "symbol": "+1", "bg": (0.04, 0.17, 0.24, 1.0), "border": (0.20, 0.76, 1.0, 1.0), "accent": (0.38, 0.88, 1.0, 1.0)},
        "loop_counter": {"badge": "AUTO", "symbol": "o+#", "bg": (0.04, 0.21, 0.18, 1.0), "border": (0.12, 0.92, 0.74, 1.0), "accent": (0.26, 1.0, 0.84, 1.0)},
        "binary_counter": {"badge": "BIN4", "symbol": "0101", "bg": (0.24, 0.16, 0.04, 1.0), "border": (0.98, 0.74, 0.18, 1.0), "accent": (1.0, 0.84, 0.34, 1.0)},
        "signal_display": {"badge": "DSP", "symbol": "[8]", "bg": (0.24, 0.17, 0.04, 1.0), "border": (1.0, 0.78, 0.20, 1.0), "accent": (1.0, 0.88, 0.40, 1.0)},
        "haptic_led": {"badge": "OUT", "symbol": "\\*/", "bg": (0.24, 0.09, 0.05, 1.0), "border": (0.96, 0.44, 0.24, 1.0), "accent": (1.0, 0.58, 0.36, 1.0)},
        "tone_synth": {"badge": "SND", "symbol": "~#~", "bg": (0.04, 0.17, 0.26, 1.0), "border": (0.24, 0.86, 1.0, 1.0), "accent": (0.42, 0.94, 1.0, 1.0)},
        "lux_sensor": {"badge": "LUX", "symbol": "(+)", "bg": (0.24, 0.14, 0.04, 1.0), "border": (0.98, 0.62, 0.16, 1.0), "accent": (1.0, 0.76, 0.30, 1.0)},
        "tilt_imu": {"badge": "IMU", "symbol": "<o>", "bg": (0.04, 0.20, 0.14, 1.0), "border": (0.18, 0.86, 0.56, 1.0), "accent": (0.32, 0.98, 0.70, 1.0)},
        "mic_peak": {"badge": "MIC", "symbol": "|v|", "bg": (0.24, 0.06, 0.08, 1.0), "border": (0.96, 0.34, 0.32, 1.0), "accent": (1.0, 0.48, 0.44, 1.0)},
        "half_adder": {"badge": "ADD", "symbol": "+^&", "bg": (0.06, 0.14, 0.28, 1.0), "border": (0.46, 0.72, 1.0, 1.0), "accent": (0.62, 0.84, 1.0, 1.0)},
        "poly_die": {"badge": "D20", "symbol": "<20>", "bg": (0.20, 0.06, 0.26, 1.0), "border": (0.84, 0.34, 0.98, 1.0), "accent": (0.94, 0.54, 1.0, 1.0)},
        "gated_stopwatch": {"badge": "TIM", "symbol": "t=", "bg": (0.04, 0.15, 0.26, 1.0), "border": (0.16, 0.68, 0.98, 1.0), "accent": (0.36, 0.82, 1.0, 1.0)},
        "step_sequencer": {"badge": "SEQ", "symbol": "S14", "bg": (0.04, 0.22, 0.16, 1.0), "border": (0.12, 0.94, 0.62, 1.0), "accent": (0.30, 1.0, 0.76, 1.0)},
        "full_adder": {"badge": "FADD", "symbol": "A+B+C", "bg": (0.09, 0.11, 0.28, 1.0), "border": (0.56, 0.50, 1.0, 1.0), "accent": (0.72, 0.68, 1.0, 1.0)},
        "adder_2bit": {"badge": "ADD2", "symbol": "00+11", "bg": (0.06, 0.14, 0.28, 1.0), "border": (0.42, 0.60, 1.0, 1.0), "accent": (0.60, 0.78, 1.0, 1.0)},
        "shift_register": {"badge": "SHF4", "symbol": ">>>>", "bg": (0.24, 0.12, 0.04, 1.0), "border": (0.96, 0.56, 0.22, 1.0), "accent": (1.0, 0.72, 0.36, 1.0)},
        "signal_scope": {"badge": "OSC", "symbol": "_/~\\_", "bg": (0.03, 0.20, 0.16, 1.0), "border": (0.12, 0.96, 0.68, 1.0), "accent": (0.28, 1.0, 0.80, 1.0)},
        "if_gate": {"badge": "<10", "symbol": "<?>", "bg": (0.20, 0.08, 0.24, 1.0), "border": (0.94, 0.45, 0.95, 1.0), "accent": (0.98, 0.64, 1.0, 1.0)},
        "pulse_clock": {"badge": "CLK", "symbol": "|~|", "bg": (0.22, 0.15, 0.04, 1.0), "border": (0.98, 0.72, 0.20, 1.0), "accent": (1.0, 0.84, 0.36, 1.0)},
        "math_scale": {"badge": "*40", "symbol": "x+/", "bg": (0.04, 0.22, 0.20, 1.0), "border": (0.12, 0.88, 0.78, 1.0), "accent": (0.28, 1.0, 0.90, 1.0)},
        "new_chip": {"badge": "+IC", "symbol": "[+]", "bg": (0.06, 0.22, 0.18, 1.0), "border": (0.18, 0.92, 0.76, 1.0), "accent": (0.35, 1.0, 0.86, 1.0)},
        "level": {"badge": "LVL", "symbol": "(o)", "bg": (0.06, 0.20, 0.14, 1.0), "border": (0.15, 0.75, 0.40, 1.0), "accent": (0.20, 0.90, 0.50, 1.0)},
        "spirit_level": {"badge": "LVL", "symbol": "(o)", "bg": (0.06, 0.20, 0.14, 1.0), "border": (0.15, 0.75, 0.40, 1.0), "accent": (0.20, 0.90, 0.50, 1.0)},
        "metronome": {"badge": "MET", "symbol": "||:", "bg": (0.22, 0.12, 0.04, 1.0), "border": (0.95, 0.60, 0.05, 1.0), "accent": (1.0, 0.70, 0.15, 1.0)},
        "converter": {"badge": "CVT", "symbol": "<->", "bg": (0.04, 0.18, 0.24, 1.0), "border": (0.02, 0.71, 0.83, 1.0), "accent": (0.10, 0.85, 1.0, 1.0)},
        "unit_converter": {"badge": "CVT", "symbol": "<->", "bg": (0.04, 0.18, 0.24, 1.0), "border": (0.02, 0.71, 0.83, 1.0), "accent": (0.10, 0.85, 1.0, 1.0)},
        "compass": {"badge": "CMP", "symbol": "^N^", "bg": (0.16, 0.06, 0.22, 1.0), "border": (0.54, 0.36, 0.96, 1.0), "accent": (0.70, 0.50, 1.0, 1.0)},
        "stopwatch": {"badge": "TIM", "symbol": "00:", "bg": (0.06, 0.16, 0.25, 1.0), "border": (0.15, 0.55, 0.95, 1.0), "accent": (0.30, 0.70, 1.0, 1.0)},
        "decibel": {"badge": "dB", "symbol": "~v~", "bg": (0.24, 0.06, 0.10, 1.0), "border": (0.91, 0.30, 0.24, 1.0), "accent": (1.0, 0.40, 0.35, 1.0)},
        "decibel_meter": {"badge": "dB", "symbol": "~v~", "bg": (0.24, 0.06, 0.10, 1.0), "border": (0.91, 0.30, 0.24, 1.0), "accent": (1.0, 0.40, 0.35, 1.0)},
        "reaction": {"badge": "RXT", "symbol": ">>!", "bg": (0.24, 0.16, 0.04, 1.0), "border": (0.98, 0.75, 0.10, 1.0), "accent": (1.0, 0.85, 0.20, 1.0)},
        "monster_battle": {"badge": "RPG", "symbol": "+x+", "bg": (0.16, 0.05, 0.26, 1.0), "border": (0.85, 0.20, 0.65, 1.0), "accent": (1.0, 0.35, 0.80, 1.0)},
        "nexus_remote": {"badge": "PC", "symbol": "[_]", "bg": (0.05, 0.16, 0.24, 1.0), "border": (0.02, 0.71, 0.83, 1.0), "accent": (0.10, 0.85, 1.0, 1.0)},
        "flashlight": {"badge": "LGT", "symbol": "\\*/", "bg": (0.22, 0.20, 0.05, 1.0), "border": (0.95, 0.85, 0.15, 1.0), "accent": (1.0, 0.95, 0.30, 1.0)},
        "lux_meter": {"badge": "LUX", "symbol": "(+)", "bg": (0.24, 0.14, 0.04, 1.0), "border": (0.95, 0.55, 0.10, 1.0), "accent": (1.0, 0.65, 0.20, 1.0)},
        "pitch_tuner": {"badge": "TUN", "symbol": "#/*", "bg": (0.08, 0.08, 0.25, 1.0), "border": (0.40, 0.45, 0.95, 1.0), "accent": (0.55, 0.60, 1.0, 1.0)},
        "cellular_automata": {"badge": "BIO", "symbol": ":::", "bg": (0.06, 0.22, 0.18, 1.0), "border": (0.10, 0.80, 0.60, 1.0), "accent": (0.20, 0.95, 0.75, 1.0)},
        "dice_roller": {"badge": "DCE", "symbol": "[5]", "bg": (0.20, 0.06, 0.22, 1.0), "border": (0.75, 0.30, 0.90, 1.0), "accent": (0.90, 0.45, 1.0, 1.0)},
        "bouncing_ball": {"badge": "BAL", "symbol": "(O)", "bg": (0.24, 0.10, 0.05, 1.0), "border": (0.95, 0.45, 0.15, 1.0), "accent": (1.0, 0.55, 0.25, 1.0)},
        "agent": {"badge": "ACE", "symbol": "<*>", "bg": (0.18, 0.06, 0.26, 1.0), "border": (0.65, 0.35, 0.95, 0.9), "accent": (0.80, 0.50, 1.0, 1.0)},
        "forge": {"badge": "DEV", "symbol": "</>", "bg": (0.05, 0.20, 0.22, 1.0), "border": (0.05, 0.80, 0.75, 1.0), "accent": (0.15, 0.95, 0.90, 1.0)},
        "eclipse_mud": {"badge": "EP", "symbol": "***", "bg": (0.12, 0.05, 0.22, 1.0), "border": (0.02, 0.71, 0.83, 1.0), "accent": (0.70, 0.40, 1.0, 1.0)},
        "eclipse_survivors": {"badge": "SURV", "symbol": "+x+", "bg": (0.22, 0.06, 0.08, 1.0), "border": (0.95, 0.45, 0.15, 1.0), "accent": (1.0, 0.65, 0.25, 1.0)},
        "settings": {"badge": "CFG", "symbol": "{*}", "bg": (0.12, 0.12, 0.16, 1.0), "border": (0.60, 0.60, 0.70, 1.0), "accent": (0.80, 0.80, 0.90, 1.0)},
        "pcb_lab": {"badge": "PCB", "symbol": "⇄", "bg": (0.04, 0.20, 0.16, 1.0), "border": (0.15, 0.92, 0.74, 1.0), "accent": (0.30, 1.0, 0.84, 1.0)},
        "agy_terminal": {"badge": "AGY", "symbol": ">_", "bg": (0.06, 0.16, 0.24, 1.0), "border": (0.15, 0.92, 0.96, 1.0), "accent": (0.35, 0.98, 1.0, 1.0)},
        "earthship_thermal_sim": {"badge": "THRM", "symbol": "☀", "bg": (0.05, 0.18, 0.20, 1.0), "border": (0.02, 0.78, 0.86, 1.0), "accent": (0.22, 0.92, 0.98, 1.0)},
        "solar_energy": {"badge": "SOL", "symbol": "☀", "bg": (0.22, 0.15, 0.04, 1.0), "border": (0.98, 0.72, 0.16, 1.0), "accent": (1.0, 0.84, 0.30, 1.0)},
        "solar_panel_calc": {"badge": "PV", "symbol": "⚡", "bg": (0.20, 0.13, 0.05, 1.0), "border": (0.95, 0.64, 0.18, 1.0), "accent": (1.0, 0.78, 0.34, 1.0)},
        "van_microgrid": {"badge": "GRID", "symbol": "⚡", "bg": (0.05, 0.20, 0.16, 1.0), "border": (0.14, 0.84, 0.62, 1.0), "accent": (0.30, 0.98, 0.76, 1.0)},
        "greenhouse_loop": {"badge": "GROW", "symbol": "✦", "bg": (0.05, 0.20, 0.12, 1.0), "border": (0.18, 0.84, 0.44, 1.0), "accent": (0.35, 0.96, 0.58, 1.0)},
        "space_invaders_tilt": {"badge": "INV", "symbol": "★", "bg": (0.14, 0.08, 0.24, 1.0), "border": (0.64, 0.40, 0.98, 1.0), "accent": (0.80, 0.60, 1.0, 1.0)},
    }

    @classmethod
    def get_icon_meta(cls, mod_id, category="Tools", is_scratch=False):
        """Returns {badge, symbol, bg, border, accent} for a module id."""
        key = mod_id.lower().replace("-", "_")
        if key in cls.MODULE_ICONS:
            return cls.MODULE_ICONS[key]
        
        if is_scratch or "tmp_" in key or "scratch" in key:
            # Generate short 3-letter badge from name or slug
            clean = "".join(c for c in key if c.isalpha())
            b_txt = clean[:3].upper() if len(clean) >= 3 else "LAB"
            return {
                "badge": b_txt,
                "symbol": "<+>",
                "bg": (0.18, 0.06, 0.26, 1.0),
                "border": (0.65, 0.35, 0.95, 0.9),
                "accent": (0.80, 0.50, 1.0, 1.0)
            }
        
        cat_lower = (category or "").lower()
        clean = "".join(c for c in key if c.isalpha())
        b_txt = clean[:3].upper() if len(clean) >= 3 else "MOD"

        if "field" in cat_lower or "sensor" in cat_lower:
            return {"badge": b_txt, "symbol": "~*~", "bg": (0.06, 0.18, 0.18, 1.0), "border": (0.10, 0.80, 0.60, 0.9), "accent": (0.20, 0.95, 0.75, 1.0)}
        elif "agent" in cat_lower or "ai" in cat_lower:
            return {"badge": b_txt, "symbol": "<*>", "bg": (0.18, 0.06, 0.26, 1.0), "border": (0.65, 0.35, 0.95, 0.9), "accent": (0.80, 0.50, 1.0, 1.0)}
        elif "experiment" in cat_lower or "game" in cat_lower:
            return {"badge": b_txt, "symbol": "+x+", "bg": (0.22, 0.06, 0.18, 1.0), "border": (0.85, 0.20, 0.65, 0.9), "accent": (1.0, 0.35, 0.80, 1.0)}
        else:
            return {"badge": b_txt, "symbol": "[*]", "bg": (0.06, 0.16, 0.24, 1.0), "border": (0.02, 0.71, 0.83, 0.9), "accent": (0.10, 0.85, 1.0, 1.0)}

