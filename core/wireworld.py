"""
OpenHub Hybrid Wireworld+ Cellular Automata Circuit Engine.

Combines classic 4-state Wireworld (EMPTY, COPPER, HEAD, TAIL) with snap-in
multi-cell functional IC tiles (Clock, Switch, Button, AND, Latch, Delay,
Threshold, Diode, Crossover, Hardware Sensors, Actuators, and App Modules)
that carry optional typed JSON payloads alongside electron heads.

Pure Python stdlib only — zero numpy or heavy native deps so Android APKs
stay fast and lightweight.
"""
import copy
from collections import deque
import heapq
import json
import math
import random
import re
import textwrap
import threading
import time

# Cell states
EMPTY = 0
COPPER = 1
HEAD = 2
TAIL = 3
TILE_BODY = 4

MAX_SUB_DEPTH = 6
MAX_HISTORY = 40
DICE_SIDES = (4, 6, 8, 10, 12, 20, 100)
PENTATONIC_HZ = (261.63, 293.66, 329.63, 392.00, 440.00, 523.25, 587.33, 659.25)
TONE_PRESET_HZ = (220.0, 261.63, 293.66, 329.63, 392.0, 440.0, 523.25, 659.25, 880.0)
TONE_SCALES = ("pentatonic", "chromatic", "linear", "raw", "fixed")
TONE_SCALE_LABELS = {
    "pentatonic": "PENTA",
    "chromatic": "CHROM",
    "linear": "LIN Hz",
    "raw": "RAW Hz",
    "fixed": "FIXED",
}
TONE_SCALE_SHORT = {
    "pentatonic": "PEN",
    "chromatic": "CHR",
    "linear": "LIN",
    "raw": "RAW",
    "fixed": "FIX",
}
PROBE_COLORS = (
    (0.14, 0.96, 1.0, 1.0),
    (1.0, 0.80, 0.22, 1.0),
    (0.98, 0.42, 0.88, 1.0),
)

MOORE_OFFSETS = (
    (-1, -1), (0, -1), (1, -1),
    (-1, 0),           (1, 0),
    (-1, 1),  (0, 1),  (1, 1),
)

SIDE_OFFSETS = {
    "W": (-1, 0),
    "E": (1, 0),
    "N": (0, 1),
    "S": (0, -1),
}

OPPOSITE_SIDE = {"W": "E", "E": "W", "N": "S", "S": "N"}


def _clean_ascii(text, fallback="TILE"):
    cleaned = "".join(ch for ch in str(text or "") if 32 <= ord(ch) < 127).strip()
    return cleaned or fallback


def _short_badge(text, fallback="MOD"):
    cleaned = "".join(ch for ch in str(text or "") if ch.isalnum())
    return cleaned[:4].upper() if cleaned else fallback


def infer_chip_pins_and_size(circuit_dict):
    """
    Inspect `pin_in` and `pin_out` tiles in a circuit dict and compute a valid
    outer IC bounding box `(w, h, pins)` with >=1-cell Moore spacing between pins
    sharing the same edge.
    """
    tiles = list((circuit_dict or {}).get("tiles", []))
    in_tiles = [t for t in tiles if t.get("kind") == "pin_in"]
    out_tiles = [t for t in tiles if t.get("kind") == "pin_out"]
    in_tiles.sort(key=lambda t: (-int(t.get("row", 0)), int(t.get("col", 0))))
    out_tiles.sort(key=lambda t: (-int(t.get("row", 0)), int(t.get("col", 0))))

    in_names = []
    for t in in_tiles:
        pname = str((t.get("params") or {}).get("pin_name", "IN") or "IN").strip().upper()
        if pname not in in_names:
            in_names.append(pname)

    out_names = []
    for t in out_tiles:
        pname = str((t.get("params") or {}).get("pin_name", "OUT") or "OUT").strip().upper()
        if pname not in out_names:
            out_names.append(pname)

    pins = []
    aux_top_names = ("RST", "FREQ", "CV")
    aux_top = [n for n in in_names if n in aux_top_names]
    non_aux = [n for n in in_names if n not in aux_top_names]

    if len(in_names) == 0:
        w, h = 2, 2
    elif len(in_names) == 1:
        w, h = 2, 2
        pins.append({"name": in_names[0], "side": "W", "offset": 0, "dir": "in"})
    elif len(aux_top) == 1 and len(non_aux) == 1:
        w, h = 2, 2
        pins.append({"name": non_aux[0], "side": "W", "offset": 0, "dir": "in"})
        pins.append({"name": aux_top[0], "side": "N", "offset": 1, "dir": "in"})
    else:
        w, h = 2, 3
        ordered = non_aux if non_aux else in_names
        if len(ordered) >= 1:
            pins.append({"name": ordered[0], "side": "W", "offset": 2, "dir": "in"})
        if len(ordered) >= 2:
            pins.append({"name": ordered[1], "side": "W", "offset": 0, "dir": "in"})
        if aux_top:
            pins.append({"name": aux_top[0], "side": "N", "offset": 1, "dir": "in"})
        elif len(ordered) >= 3:
            pins.append({"name": ordered[2], "side": "N", "offset": 1, "dir": "in"})

    if out_names:
        out_y = 1 if h >= 3 else 0
        pins.append({"name": out_names[0], "side": "E", "offset": out_y, "dir": "out"})
        if len(out_names) >= 2:
            pins.append({"name": out_names[1], "side": "S", "offset": 1, "dir": "out"})

    return w, h, pins


class CircuitTile:
    """An IC tile placed onto a Wireworld+ PCB grid with directional copper pins and optional nested sub-PCB."""

    def __init__(
        self,
        tile_id,
        kind,
        label,
        badge,
        col,
        row,
        w=2,
        h=2,
        color=(0.02, 0.71, 0.83, 1.0),
        pins=None,
        params=None,
        state=None,
        locked=False,
        sub_engine=None,
    ):
        self.tile_id = str(tile_id)
        self.kind = str(kind)
        self.label = _clean_ascii(label, "Tile")
        self.badge = _clean_ascii(badge, "MOD")[:5]
        self.col = int(col)
        self.row = int(row)
        self.w = max(1, int(w))
        self.h = max(1, int(h))
        self.color = tuple(float(c) for c in color[:4]) if len(color) >= 4 else (0.02, 0.71, 0.83, 1.0)
        self.pins = copy.deepcopy(pins) if pins is not None else [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ]
        self.params = copy.deepcopy(params) if params is not None else {}
        self.state = copy.deepcopy(state) if state is not None else {"active": False, "value": ""}
        self.locked = bool(locked)
        self.sub_engine = sub_engine

    def occupies(self, c, r):
        return self.col <= c < (self.col + self.w) and self.row <= r < (self.row + self.h)

    def get_pin_terminal(self, pin):
        side = pin.get("side", "E")
        offset = int(pin.get("offset", 0))
        if side == "W":
            return (self.col - 1, self.row + offset)
        if side == "E":
            return (self.col + self.w, self.row + offset)
        if side == "N":
            return (self.col + offset, self.row + self.h)
        if side == "S":
            return (self.col + offset, self.row - 1)
        return (self.col + self.w, self.row)

    def get_pin_anchor_cell(self, pin):
        """Return the internal tile cell immediately adjacent to the pin terminal."""
        side = pin.get("side", "E")
        offset = int(pin.get("offset", 0))
        if side == "W":
            return (self.col, self.row + offset)
        if side == "E":
            return (self.col + self.w - 1, self.row + offset)
        if side == "N":
            return (self.col + offset, self.row + self.h - 1)
        if side == "S":
            return (self.col + offset, self.row)
        return (self.col, self.row)

    def find_pin(self, name):
        for p in self.pins:
            if p.get("name") == name:
                return p
        return None

    def to_dict(self):
        data = {
            "tile_id": self.tile_id,
            "kind": self.kind,
            "label": self.label,
            "badge": self.badge,
            "col": self.col,
            "row": self.row,
            "w": self.w,
            "h": self.h,
            "color": list(self.color),
            "pins": copy.deepcopy(self.pins),
            "params": copy.deepcopy(self.params),
            "state": {
                "active": bool(self.state.get("active", False)),
                "value": self.state.get("value", ""),
            },
            "locked": self.locked,
        }
        if "count" in self.state:
            data["state"]["count"] = int(self.state["count"])
        if "held" in self.state:
            data["state"]["held"] = self.state["held"]
        if "level" in self.state:
            data["state"]["level"] = float(self.state["level"])
        if self.sub_engine is not None:
            data["sub_circuit"] = self.sub_engine.to_dict()
        return data

    @classmethod
    def from_dict(cls, data, hardware_getter=None, async_ai=True, depth=0):
        sub_eng = None
        if isinstance(data.get("sub_circuit"), dict) and depth < MAX_SUB_DEPTH:
            sub_eng = WireworldEngine.from_dict(
                data["sub_circuit"],
                hardware_getter=hardware_getter,
                async_ai=async_ai,
                depth=depth + 1,
            )
        return cls(
            tile_id=data["tile_id"],
            kind=data.get("kind", "button"),
            label=data.get("label", "Tile"),
            badge=data.get("badge", "MOD"),
            col=data.get("col", 0),
            row=data.get("row", 0),
            w=data.get("w", 2),
            h=data.get("h", 2),
            color=tuple(data.get("color", (0.02, 0.71, 0.83, 1.0))),
            pins=data.get("pins"),
            params=data.get("params"),
            state=data.get("state"),
            locked=bool(data.get("locked", False)),
            sub_engine=sub_eng,
        )


TILE_PRESETS = [
    {
        "kind": "sub_pcb",
        "label": "PCB Chip",
        "badge": "CHIP",
        "w": 2,
        "h": 2,
        "color": (0.18, 0.92, 0.76, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {},
        "state": {"active": False, "value": "SUB"},
    },
    {
        "kind": "pin_in",
        "label": "Chip Input",
        "badge": "IN",
        "w": 2,
        "h": 1,
        "color": (0.15, 0.90, 1.0, 1.0),
        "pins": [
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {"pin_name": "IN"},
        "state": {"active": False, "value": "IN"},
    },
    {
        "kind": "pin_out",
        "label": "Chip Output",
        "badge": "OUT",
        "w": 2,
        "h": 1,
        "color": (1.0, 0.78, 0.22, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
        ],
        "params": {"pin_name": "OUT"},
        "state": {"active": False, "value": "OUT"},
    },
    {
        "kind": "rng",
        "label": "Die RNG",
        "badge": "D20",
        "w": 2,
        "h": 2,
        "color": (0.86, 0.34, 0.96, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {"min": 1, "sides": 20},
        "state": {"active": False, "value": "d20"},
    },
    {
        "kind": "counter",
        "label": "Counter",
        "badge": "CNT",
        "w": 2,
        "h": 2,
        "color": (0.22, 0.72, 0.98, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "RST", "side": "N", "offset": 1, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {"step": 1, "mod": 0},
        "state": {"active": False, "value": "0", "count": 0},
    },
    {
        "kind": "sample",
        "label": "Sample Hold",
        "badge": "SMP",
        "w": 2,
        "h": 3,
        "color": (0.96, 0.52, 0.24, 1.0),
        "pins": [
            {"name": "VAL", "side": "W", "offset": 2, "dir": "in"},
            {"name": "TRIG", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 1, "dir": "out"},
        ],
        "params": {},
        "state": {"active": False, "value": "1", "held": 1},
    },
    {
        "kind": "math_op",
        "label": "Math Op",
        "badge": "+1",
        "w": 2,
        "h": 2,
        "color": (0.12, 0.86, 0.76, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {"op": "+", "operand": 1.0},
        "state": {"active": False, "value": "+1"},
    },
    {
        "kind": "display",
        "label": "Readout",
        "badge": "DSP",
        "w": 2,
        "h": 2,
        "color": (1.0, 0.76, 0.16, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
        ],
        "params": {"prefix": ""},
        "state": {"active": False, "value": "--"},
    },
    {
        "kind": "py_chip",
        "label": "Python IC",
        "badge": "PY",
        "w": 2,
        "h": 2,
        "color": (0.62, 0.44, 1.0, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {"script": "out = value", "fn_name": "run"},
        "state": {"active": False, "value": "PY"},
    },
    {
        "kind": "clock",
        "label": "Clock Pulse",
        "badge": "CLK",
        "w": 2,
        "h": 1,
        "color": (0.98, 0.72, 0.20, 1.0),
        "pins": [
            {"name": "EN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {"period": 8},
        "state": {"active": True, "value": "8t"},
    },
    {
        "kind": "switch",
        "label": "Toggle Switch",
        "badge": "SW",
        "w": 2,
        "h": 1,
        "color": (0.15, 0.78, 0.45, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {},
        "state": {"active": False, "value": "OFF"},
    },
    {
        "kind": "button",
        "label": "Pulse Button",
        "badge": "BTN",
        "w": 2,
        "h": 1,
        "color": (0.02, 0.71, 0.83, 1.0),
        "pins": [
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {},
        "state": {"active": False, "value": "TAP"},
    },
    {
        "kind": "and_gate",
        "label": "AND Gate",
        "badge": "AND",
        "w": 2,
        "h": 3,
        "color": (0.76, 0.46, 0.98, 1.0),
        "pins": [
            {"name": "IN_A", "side": "W", "offset": 2, "dir": "in"},
            {"name": "IN_B", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 1, "dir": "out"},
        ],
        "params": {"window": 2},
        "state": {"active": False, "value": "A&B"},
    },
    {
        "kind": "latch",
        "label": "Flip Latch",
        "badge": "LAT",
        "w": 2,
        "h": 1,
        "color": (0.54, 0.36, 0.96, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {},
        "state": {"active": False, "value": "OFF"},
    },
    {
        "kind": "delay",
        "label": "Delay Line",
        "badge": "DLY",
        "w": 2,
        "h": 1,
        "color": (0.25, 0.65, 0.98, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {"delay": 4},
        "state": {"active": False, "value": "4t"},
    },
    {
        "kind": "threshold",
        "label": "If Threshold",
        "badge": "<50",
        "w": 2,
        "h": 1,
        "color": (0.94, 0.45, 0.95, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {"op": "<", "threshold": 50.0},
        "state": {"active": False, "value": "<50"},
    },
    {
        "kind": "diode",
        "label": "1-Way Diode",
        "badge": "DIO",
        "w": 1,
        "h": 1,
        "color": (0.92, 0.60, 0.22, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {},
        "state": {"active": False, "value": "->"},
    },
    {
        "kind": "crossover",
        "label": "Wire Bridge",
        "badge": "X",
        "w": 1,
        "h": 1,
        "color": (0.42, 0.85, 0.78, 1.0),
        "pins": [
            {"name": "W", "side": "W", "offset": 0, "dir": "io"},
            {"name": "E", "side": "E", "offset": 0, "dir": "io"},
            {"name": "N", "side": "N", "offset": 0, "dir": "io"},
            {"name": "S", "side": "S", "offset": 0, "dir": "io"},
        ],
        "params": {},
        "state": {"active": False, "value": "+"},
    },
    {
        "kind": "sensor_lux",
        "label": "Lux Sensor",
        "badge": "LUX",
        "w": 2,
        "h": 2,
        "color": (0.98, 0.62, 0.16, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {"period": 12},
        "state": {"active": True, "value": "350lx"},
    },
    {
        "kind": "sensor_tilt",
        "label": "Tilt IMU",
        "badge": "IMU",
        "w": 2,
        "h": 2,
        "color": (0.18, 0.86, 0.56, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {"period": 10},
        "state": {"active": True, "value": "0.0deg"},
    },
    {
        "kind": "sensor_compass",
        "label": "Compass",
        "badge": "CMP",
        "w": 2,
        "h": 2,
        "color": (0.65, 0.45, 1.0, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {"period": 12},
        "state": {"active": True, "value": "0deg"},
    },
    {
        "kind": "sensor_mic",
        "label": "Mic Peak",
        "badge": "MIC",
        "w": 2,
        "h": 2,
        "color": (0.96, 0.34, 0.32, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {"period": 10},
        "state": {"active": True, "value": "35dB"},
    },
    {
        "kind": "act_tone",
        "label": "Tone Synth",
        "badge": "SND",
        "w": 2,
        "h": 2,
        "color": (0.24, 0.86, 1.0, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "FREQ", "side": "N", "offset": 1, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {"freq_hz": 440.0, "ms": 110, "scale": "pentatonic"},
        "state": {"active": False, "value": "440Hz"},
    },
    {
        "kind": "act_torch",
        "label": "LED Torch",
        "badge": "LGT",
        "w": 2,
        "h": 2,
        "color": (0.98, 0.86, 0.22, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {},
        "state": {"active": False, "value": "OFF"},
    },
    {
        "kind": "act_haptic",
        "label": "Haptic Buzz",
        "badge": "HAP",
        "w": 2,
        "h": 1,
        "color": (0.94, 0.34, 0.52, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {"ms": 40},
        "state": {"active": False, "value": "40ms"},
    },
    {
        "kind": "act_led",
        "label": "Signal LED",
        "badge": "LED",
        "w": 2,
        "h": 1,
        "color": (0.10, 0.94, 0.72, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
        ],
        "params": {},
        "state": {"active": False, "value": "IDLE"},
    },
    {
        "kind": "act_ai",
        "label": "AI Ask",
        "badge": "AI",
        "w": 2,
        "h": 2,
        "color": (0.45, 0.64, 1.0, 1.0),
        "pins": [
            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
        ],
        "params": {"prompt": "Summarize current signal briefly."},
        "state": {"active": False, "value": "READY"},
    },
]

PRESETS_BY_KIND = {p["kind"]: p for p in TILE_PRESETS}


def _bresenham(c0, r0, c1, r1):
    points = []
    dx = abs(c1 - c0)
    dy = abs(r1 - r0)
    sc = 1 if c0 < c1 else -1
    sr = 1 if r0 < r1 else -1
    err = dx - dy
    c, r = c0, r0
    while True:
        points.append((c, r))
        if c == c1 and r == r1:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            c += sc
        if e2 < dx:
            err += dx
            r += sr
    return points


def _extract_numeric(payload, default=1.0):
    if isinstance(payload, dict):
        for k in ("value", "pitch", "lux", "heading", "db", "roll"):
            if k in payload and payload[k] is not None:
                try:
                    return float(payload[k])
                except (TypeError, ValueError):
                    pass
        if "state" in payload:
            return 1.0 if payload["state"] else 0.0
        return float(default)
    if isinstance(payload, (int, float)):
        return float(payload)
    if isinstance(payload, bool):
        return 1.0 if payload else 0.0
    return float(default)


THRESHOLD_OPS = ("<", "<=", "==", ">=", ">", "!=")


def _eval_threshold(val, op, target):
    if op == "<":
        return val < target
    if op == "<=":
        return val <= target
    if op == ">":
        return val > target
    if op == ">=":
        return val >= target
    if op == "==":
        return abs(val - target) < 1e-6
    if op == "!=":
        return abs(val - target) >= 1e-6
    return bool(val)


def _format_threshold_badge(params):
    op = params.get("op", "<")
    t = params.get("threshold", 50.0)
    if float(t).is_integer():
        return f"{op}{int(t)}"[:5]
    return f"{op}{t:g}"[:5]


def _format_math_badge(params):
    op = params.get("op", "+")
    v = float(params.get("operand", 1.0))
    if v.is_integer():
        return f"{op}{int(v)}"[:5]
    return f"{op}{v:g}"[:5]


def _eval_math(val, op, operand):
    if op == "+":
        res = val + operand
    elif op == "-":
        res = val - operand
    elif op == "*":
        res = val * operand
    elif op == "/":
        res = (val / operand) if abs(operand) > 1e-9 else 0.0
    elif op == "%":
        res = (val % operand) if abs(operand) > 1e-9 else 0.0
    else:
        res = val
    if abs(res - round(res)) < 1e-6:
        return int(round(res))
    return round(res, 2)


def _resolve_tone_freq(tile, payload, for_cv=False):
    """Map an incoming numeric payload (e.g. step 1..20, CV Hz, or scale index) onto a note/Hz."""
    base_hz = float(tile.params.get("freq_hz", 440.0))
    scale = str(tile.params.get("scale", "pentatonic")).lower()

    def _clamp_hz(f):
        return max(80.0, min(4000.0, float(f)))

    if not for_cv and scale == "fixed":
        return _clamp_hz(base_hz)
    if isinstance(payload, dict) and "freq_hz" in payload and payload["freq_hz"] is not None:
        try:
            return _clamp_hz(float(payload["freq_hz"]))
        except (TypeError, ValueError):
            pass
    if not for_cv and tile.state.get("cv_freq_hz") is not None:
        try:
            return _clamp_hz(float(tile.state["cv_freq_hz"]))
        except (TypeError, ValueError):
            pass
    if (
        isinstance(payload, dict)
        and "value" in payload
        and isinstance(payload["value"], (int, float))
        and not isinstance(payload["value"], bool)
    ):
        val = float(payload["value"])
        effective_scale = ("raw" if val >= 60.0 else "linear") if (for_cv and scale == "fixed") else scale
        if effective_scale == "pentatonic":
            v = int(round(val))
            idx = ((v - 1) % len(PENTATONIC_HZ)) if v >= 1 else (abs(v) % len(PENTATONIC_HZ))
            return _clamp_hz(PENTATONIC_HZ[idx] * (base_hz / 440.0))
        if effective_scale == "chromatic":
            c4_base = 261.63 * (base_hz / 440.0)
            return _clamp_hz(c4_base * (2.0 ** ((val - 1.0) / 12.0)))
        if effective_scale == "linear":
            return _clamp_hz((160.0 + val * 40.0) * (base_hz / 440.0))
        if effective_scale == "raw":
            return _clamp_hz(val)
    return _clamp_hz(base_hz)


_SAFE_PY_BUILTINS = {
    "int": int,
    "float": float,
    "str": str,
    "bool": bool,
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "len": len,
    "sum": sum,
}


class WireworldEngine:
    """
    Deterministic Hybrid Wireworld+ Cellular Automata simulator.
    """

    def __init__(
        self,
        cols=21,
        rows=23,
        tick_hz=8.0,
        on_tile_signal=None,
        hardware_getter=None,
        async_ai=True,
    ):
        self.cols = max(5, int(cols))
        self.rows = max(5, int(rows))
        self.tick_hz = max(1.0, float(tick_hz))
        self.running = True
        self.tick_count = 0

        self.cells = [[EMPTY for _ in range(self.cols)] for _ in range(self.rows)]
        self.payloads = {}  # (c, r) -> dict
        self.tiles = {}  # tile_id -> CircuitTile
        self.pin_flashes = {}  # (tile_id, pin_name) -> remaining ticks
        self.pending_emissions = []  # list of (tile_id, pin_name, payload_dict)
        self.probes = []  # list of up to 3 logic probe channel dicts
        self._undo_stack = []
        self._redo_stack = []
        self._lock = threading.RLock()

        self.on_tile_signal = on_tile_signal
        self.hardware_getter = hardware_getter
        self.async_ai = async_ai

    def _get_hardware(self):
        if callable(self.hardware_getter):
            return self.hardware_getter()
        return self.hardware_getter

    def in_bounds(self, c, r):
        return 0 <= c < self.cols and 0 <= r < self.rows

    def tile_at(self, c, r):
        for tile in self.tiles.values():
            if tile.occupies(c, r):
                return tile
        return None

    def is_tile_cell(self, c, r):
        if not self.in_bounds(c, r):
            return False
        return self.cells[r][c] == TILE_BODY

    def set_cell(self, c, r, state, payload=None):
        if not self.in_bounds(c, r):
            return False
        if self.cells[r][c] == TILE_BODY:
            return False
        self.cells[r][c] = int(state)
        if state == HEAD and payload is not None:
            self.payloads[(c, r)] = dict(payload)
        else:
            self.payloads.pop((c, r), None)
        return True

    def draw_copper_line(self, c0, r0, c1, r1):
        changed = 0
        for c, r in _bresenham(int(c0), int(r0), int(c1), int(r1)):
            if self.in_bounds(c, r) and self.cells[r][c] != TILE_BODY:
                if self.cells[r][c] == EMPTY:
                    self.cells[r][c] = COPPER
                    changed += 1
        return changed

    def draw_orthogonal_trace(self, c0, r0, c1, r1, horiz_first=True):
        """Route a tidy L-shaped copper trace between two grid cells, nudging around tiles if needed."""
        pts = []
        if horiz_first:
            mid_c, mid_r = c1, r0
            pts.extend(_bresenham(c0, r0, mid_c, mid_r))
            pts.extend(_bresenham(mid_c, mid_r, c1, r1))
        else:
            mid_c, mid_r = c0, r1
            pts.extend(_bresenham(c0, r0, mid_c, mid_r))
            pts.extend(_bresenham(mid_c, mid_r, c1, r1))
        changed = 0
        for c, r in pts:
            if self.in_bounds(c, r) and self.cells[r][c] != TILE_BODY:
                if self.cells[r][c] == EMPTY:
                    self.cells[r][c] = COPPER
                    changed += 1
        return changed

    def erase_line(self, c0, r0, c1, r1):
        changed = 0
        for c, r in _bresenham(int(c0), int(r0), int(c1), int(r1)):
            if self.in_bounds(c, r) and self.cells[r][c] != TILE_BODY:
                if self.cells[r][c] != EMPTY:
                    self.cells[r][c] = EMPTY
                    self.payloads.pop((c, r), None)
                    changed += 1
        return changed

    def clear_wires(self):
        with self._lock:
            for r in range(self.rows):
                for c in range(self.cols):
                    if self.cells[r][c] != TILE_BODY:
                        self.cells[r][c] = EMPTY
            self.payloads.clear()
            self.pending_emissions.clear()

    def clear_all_non_locked(self):
        with self._lock:
            for tid in [k for k, t in self.tiles.items() if not t.locked]:
                self.remove_tile(tid, force=True)
            self.clear_wires()

    def add_tile(self, tile):
        if tile.col < 0 or tile.row < 0 or tile.col + tile.w > self.cols or tile.row + tile.h > self.rows:
            return False
        for existing in self.tiles.values():
            if existing.tile_id == tile.tile_id:
                continue
            overlap_c = tile.col < existing.col + existing.w and existing.col < tile.col + tile.w
            overlap_r = tile.row < existing.row + existing.h and existing.row < tile.row + tile.h
            if overlap_c and overlap_r:
                return False
        if tile.tile_id in self.tiles:
            self.remove_tile(tile.tile_id, force=True)
        self.tiles[tile.tile_id] = tile
        for r in range(tile.row, tile.row + tile.h):
            for c in range(tile.col, tile.col + tile.w):
                self.cells[r][c] = TILE_BODY
                self.payloads.pop((c, r), None)
        return True

    def add_tile_from_preset(self, kind, col, row, tile_id=None, params=None, label=None, sub_engine=None):
        preset = PRESETS_BY_KIND.get(kind)
        if not preset:
            return None
        if tile_id is None:
            idx = 1
            while f"{kind}_{idx}" in self.tiles:
                idx += 1
            tile_id = f"{kind}_{idx}"
        merged_params = copy.deepcopy(preset.get("params", {}))
        if params:
            merged_params.update(params)
        badge = preset["badge"]
        if kind == "threshold":
            badge = _format_threshold_badge(merged_params)
        elif kind == "clock":
            badge = f"CLK{int(merged_params.get('period', 8))}"[:5]
        elif kind == "delay":
            badge = f"DLY{int(merged_params.get('delay', 4))}"[:5]
        elif kind == "rng":
            sides = int(merged_params.get("sides", 20))
            badge = f"D{sides}"[:5]
        elif kind == "counter":
            mod_v = int(merged_params.get("mod", 0))
            badge = f"M{mod_v}"[:5] if mod_v > 0 else "CNT"
        elif kind == "math_op":
            badge = _format_math_badge(merged_params)
        elif kind == "py_chip" and merged_params.get("fn_name"):
            badge = _short_badge(merged_params["fn_name"], "PY")
        elif kind == "sub_pcb" and "sides" in merged_params:
            badge = f"D{int(merged_params['sides'])}"[:5]

        if kind == "sub_pcb" and sub_engine is None:
            sub_engine = WireworldEngine(cols=11, rows=9, tick_hz=self.tick_hz, hardware_getter=self.hardware_getter, async_ai=self.async_ai)
            p_in = sub_engine.add_tile_from_preset("pin_in", col=1, row=4, tile_id="pin_in")
            p_out = sub_engine.add_tile_from_preset("pin_out", col=8, row=4, tile_id="pin_out")
            if p_in and p_out:
                sub_engine.draw_copper_line(p_in.col + p_in.w, 4, p_out.col - 1, 4)

        tile = CircuitTile(
            tile_id=tile_id,
            kind=kind,
            label=label or preset["label"],
            badge=badge,
            col=col,
            row=row,
            w=preset["w"],
            h=preset["h"],
            color=preset["color"],
            pins=preset["pins"],
            params=merged_params,
            state=preset.get("state", {"active": False, "value": ""}),
            locked=False,
            sub_engine=sub_engine,
        )
        if self.add_tile(tile):
            return tile
        return None

    def remove_tile(self, tile_id, force=False):
        tile = self.tiles.get(tile_id)
        if not tile:
            return False
        if tile.locked and not force:
            return False
        del self.tiles[tile_id]
        for r in range(tile.row, tile.row + tile.h):
            for c in range(tile.col, tile.col + tile.w):
                if self.in_bounds(c, r) and self.cells[r][c] == TILE_BODY:
                    self.cells[r][c] = EMPTY
        return True

    def move_tile(self, tile_id, new_col, new_row):
        tile = self.tiles.get(tile_id)
        if not tile:
            return False
        new_col = int(new_col)
        new_row = int(new_row)
        if new_col < 0 or new_row < 0 or new_col + tile.w > self.cols or new_row + tile.h > self.rows:
            return False
        for existing in self.tiles.values():
            if existing.tile_id == tile_id:
                continue
            overlap_c = new_col < existing.col + existing.w and existing.col < new_col + tile.w
            overlap_r = new_row < existing.row + existing.h and existing.row < new_row + tile.h
            if overlap_c and overlap_r:
                return False
        for r in range(tile.row, tile.row + tile.h):
            for c in range(tile.col, tile.col + tile.w):
                if self.in_bounds(c, r):
                    self.cells[r][c] = EMPTY
        tile.col = new_col
        tile.row = new_row
        for r in range(tile.row, tile.row + tile.h):
            for c in range(tile.col, tile.col + tile.w):
                self.cells[r][c] = TILE_BODY
                self.payloads.pop((c, r), None)
        return True

    def stamp_copper_clock(self, c, r):
        """
        Stamp a classic self-sustaining 12-tick pure Wireworld copper clock loop
        at bottom-left (c, r) with a 2-cell East lead-out stub.
        """
        # Loop occupies cols c..c+5, rows r..r+2, plus lead-out at c+6..c+7, row r+1
        copper_cells = [
            (c + 1, r + 2), (c + 2, r + 2), (c + 3, r + 2), (c + 4, r + 2),
            (c, r + 1), (c + 5, r + 1), (c + 6, r + 1), (c + 7, r + 1),
            (c + 1, r), (c + 2, r), (c + 3, r), (c + 4, r),
        ]
        if any(not self.in_bounds(px, py) or self.cells[py][px] == TILE_BODY for px, py in copper_cells):
            return 0
        for px, py in copper_cells:
            self.cells[py][px] = COPPER
            self.payloads.pop((px, py), None)
        self.cells[r + 2][c + 1] = HEAD
        self.payloads[(c + 1, r + 2)] = {"value": 1, "clock": "wireworld"}
        self.cells[r + 2][c + 2] = TAIL
        return len(copper_cells)

    def stamp_copper_diode(self, c, r, direction="E"):
        """
        Stamp a verified 7-cell pure Wireworld copper diode (width 4, height 3).
        Allows signals along `direction` ('E' or 'W') and blocks reverse pulses.
        """
        if direction == "W":
            rel = [
                (0, 1),
                (1, 0), (1, 2),
                (2, 0), (2, 1), (2, 2),
                (3, 1),
            ]
        else:
            rel = [
                (0, 1),
                (1, 0), (1, 1), (1, 2),
                (2, 0), (2, 2),
                (3, 1),
            ]
        abs_pts = [(c + dc, r + dr) for dc, dr in rel]
        if any(not self.in_bounds(px, py) or self.cells[py][px] == TILE_BODY for px, py in abs_pts):
            return 0
        # Ensure central hollow cell inside the fork stays EMPTY so diode logic works!
        hollow = (c + 2, r + 1) if direction != "W" else (c + 1, r + 1)
        if self.in_bounds(*hollow) and self.cells[hollow[1]][hollow[0]] != TILE_BODY:
            self.cells[hollow[1]][hollow[0]] = EMPTY
        for px, py in abs_pts:
            self.cells[py][px] = COPPER
            self.payloads.pop((px, py), None)
        return len(abs_pts)

    def stamp_copper_xor(self, c, r):
        """
        Stamp a verified pure 4-state Wireworld XOR gate (9x7 footprint, origin bottom-left (c, r)).
        Inputs at (c, r+6) and (c, r); output at (c+8, r+3).
        """
        rel = [
            (0, 6), (1, 6), (2, 6),
            (3, 5),
            (2, 4), (3, 4), (4, 4), (5, 4),
            (2, 3), (5, 3), (6, 3), (7, 3), (8, 3),
            (2, 2), (3, 2), (4, 2), (5, 2),
            (3, 1),
            (0, 0), (1, 0), (2, 0),
        ]
        hollows = [(3, 3), (4, 3), (4, 5), (4, 1)]
        abs_pts = [(c + dc, r + dr) for dc, dr in rel]
        if any(not self.in_bounds(px, py) or self.cells[py][px] == TILE_BODY for px, py in abs_pts):
            return 0
        for hdc, hdr in hollows:
            hx, hy = c + hdc, r + hdr
            if self.in_bounds(hx, hy) and self.cells[hy][hx] != TILE_BODY:
                self.cells[hy][hx] = EMPTY
                self.payloads.pop((hx, hy), None)
        for px, py in abs_pts:
            self.cells[py][px] = COPPER
            self.payloads.pop((px, py), None)
        return len(abs_pts)

    def queue_emission(self, tile_id, pin_name="OUT", payload=None):
        with self._lock:
            self.pending_emissions.append((tile_id, pin_name, dict(payload or {"value": 1})))

    def spark(self, c, r, payload=None, tail_pos=None):
        """
        Inject an Electron Head onto copper cell (c, r), or trigger a tile if tapped.
        Optional `tail_pos` sets an adjacent copper cell to TAIL to direct the wave.
        """
        if not self.in_bounds(c, r):
            return False
        tile = self.tile_at(c, r)
        if tile is not None:
            return self.trigger_tile(tile.tile_id, payload=payload)
        if self.cells[r][c] in (COPPER, TAIL, HEAD):
            self.cells[r][c] = HEAD
            self.payloads[(c, r)] = dict(payload or {"value": 1, "spark": True})
            if tail_pos is not None:
                tc, tr = int(tail_pos[0]), int(tail_pos[1])
                if (tc, tr) != (c, r) and self.in_bounds(tc, tr) and self.cells[tr][tc] == COPPER:
                    self.cells[tr][tc] = TAIL
                    self.payloads.pop((tc, tr), None)
            return True
        return False

    def _run_py_tile(self, tile, payload):
        script = (tile.params.get("script") or "out = value").strip()
        pl = dict(payload or {})
        val = pl.get("value", 1)
        ns = {
            "value": val,
            "payload": pl,
            "state": tile.state,
            "random": random,
            "math": math,
            "time": time,
            "out": val,
        }
        try:
            exec(compile(script, "<py_chip>", "exec"), {"__builtins__": _SAFE_PY_BUILTINS}, ns)
            res = ns.get("out", ns.get("val", ns.get("result", val)))
            tile.state["active"] = True
            tile.state["value"] = _clean_ascii(str(res), "OK")[:8]
            return {"value": res}
        except Exception:
            tile.state["active"] = False
            tile.state["value"] = "ERR"
            return {"value": "ERR", "error": True}

    def _step_counter_tile(self, tile, pname="IN"):
        if pname == "RST":
            tile.state["count"] = 0
            tile.state["active"] = False
            tile.state["value"] = "0"
            return None
        step_v = int(tile.params.get("step", 1))
        mod_v = int(tile.params.get("mod", 0))
        cur = int(tile.state.get("count", 0)) + step_v
        if mod_v > 0:
            cur = ((cur - 1) % mod_v) + 1
        tile.state["count"] = cur
        tile.state["active"] = True
        tile.state["value"] = str(cur)
        return {"value": cur}

    def ensure_tile_sub_engine(self, tile):
        """Return tile.sub_engine, or wrap an atomic tile into an editable nested sub-PCB."""
        if tile.sub_engine is not None:
            return tile.sub_engine
        if tile.kind in ("pin_in", "pin_out") or tile.tile_id == "core_ic":
            return None
        sub = WireworldEngine(
            cols=13,
            rows=9,
            tick_hz=self.tick_hz,
            hardware_getter=self.hardware_getter,
            async_ai=self.async_ai,
        )
        inner_kind = tile.kind if tile.kind in PRESETS_BY_KIND and tile.kind not in ("module", "sub_pcb") else "py_chip"
        inner_params = copy.deepcopy(tile.params) if inner_kind == tile.kind else {"fn_name": tile.badge, "script": "out = value"}
        inner = sub.add_tile_from_preset(
            inner_kind,
            col=5,
            row=3 if PRESETS_BY_KIND[inner_kind]["h"] >= 2 else 4,
            tile_id="core_ic",
            params=inner_params,
            label=tile.label,
        )
        in_row = 4
        out_row = 4
        in_p = next((p for p in inner.pins if p.get("dir") in ("in", "io")), None) if inner else None
        out_p = next((p for p in inner.pins if p.get("dir") in ("out", "io")), None) if inner else None
        if inner and in_p and in_p.get("side") == "W":
            in_row = inner.row + int(in_p.get("offset", 0))
        if inner and out_p and out_p.get("side") == "E":
            out_row = inner.row + int(out_p.get("offset", 0))

        p_in = sub.add_tile_from_preset("pin_in", col=1, row=in_row, tile_id="pin_in")
        p_out = sub.add_tile_from_preset("pin_out", col=10, row=out_row, tile_id="pin_out")
        if p_in and inner and in_p:
            tc, tr = inner.get_pin_terminal(in_p)
            sub.draw_orthogonal_trace(p_in.col + p_in.w, p_in.row, tc, tr)
        if inner and p_out:
            if out_p:
                tc, tr = inner.get_pin_terminal(out_p)
                sub.draw_orthogonal_trace(tc, tr, p_out.col - 1, p_out.row)
            elif p_in:
                sub.draw_orthogonal_trace(p_in.col + p_in.w, p_in.row, p_out.col - 1, p_out.row)
        tile.sub_engine = sub
        if tile.kind not in ("module", "sub_pcb"):
            tile.kind = "sub_pcb"
        return sub

    def _sync_composite_tile_state(self, tile):
        """Synchronize a composite (`sub_pcb` / `module`) tile's external state from its live sub_engine."""
        sub = tile.sub_engine
        if sub is None:
            return
        bit_tiles = [t for t in sub.tiles.values() if "bit_index" in (t.params or {})]
        if len(bit_tiles) >= 2:
            bit_tiles.sort(key=lambda t: int(t.params.get("bit_index", 0)), reverse=True)
            bits = "".join("1" if t.state.get("active") else "0" for t in bit_tiles)
            dec = int(bits, 2)
            tile.state["active"] = dec > 0
            tile.state["value"] = f"{bits}:{dec}"
            tile.state["level"] = dec / float(max(1, (1 << len(bit_tiles)) - 1))
            return

        math_t = next((t for t in sub.tiles.values() if t.kind == "math_op"), None)
        if math_t is not None:
            dsp_m = next((t for t in sub.tiles.values() if t.kind == "display"), None)
            badge_m = _format_math_badge(math_t.params)
            tile.badge = badge_m[:5]
            raw_m = dsp_m.state.get("value") if dsp_m is not None else math_t.state.get("value")
            has_res = raw_m is not None and str(raw_m).strip() not in ("", "--", badge_m)
            tile.state["active"] = bool((dsp_m.state.get("active") if dsp_m else False) or math_t.state.get("active"))
            tile.state["value"] = _clean_ascii(f"{badge_m}:{raw_m}" if has_res else badge_m, badge_m)[:10]
            if has_res:
                m_num = re.search(r"-?\d+(?:\.\d+)?", str(raw_m))
                tile.state["level"] = max(0.05, min(1.0, abs(float(m_num.group(0))) / 1000.0)) if m_num else 0.5
            else:
                tile.state["level"] = 0.0
            return

        dsp = next((t for t in sub.tiles.values() if t.kind == "display"), None)
        if dsp is not None:
            pref = str(dsp.params.get("prefix", "") or "")
            raw_v = dsp.state.get("value", "--")
            sw_gate = next((t for t in sub.tiles.values() if t.kind == "switch"), None)
            thr_t = next((t for t in sub.tiles.values() if t.kind == "threshold"), None)
            if sw_gate is not None:
                tile.state["active"] = bool(sw_gate.state.get("active", False))
            elif thr_t is not None and any(t.kind == "act_led" for t in sub.tiles.values()):
                tile.state["active"] = bool(thr_t.state.get("active", False))
            else:
                tile.state["active"] = bool(dsp.state.get("active", False))
            tile.state["value"] = _clean_ascii(f"{pref}{raw_v}", "--")[:10]
            m_num = re.search(r"-?\d+(?:\.\d+)?", str(raw_v))
            if m_num:
                fv = float(m_num.group(0))
                if pref == "d20:":
                    tile.state["level"] = max(0.05, min(1.0, fv / 20.0))
                elif pref == "S":
                    tile.state["level"] = max(0.0, min(1.0, fv / 4.0))
                elif any(t.kind == "sensor_lux" for t in sub.tiles.values()):
                    tile.state["level"] = max(0.0, min(1.0, fv / 1000.0))
                elif any(t.kind == "sensor_mic" for t in sub.tiles.values()):
                    tile.state["level"] = max(0.0, min(1.0, fv / 100.0))
                elif any(t.kind == "sensor_tilt" for t in sub.tiles.values()):
                    tile.state["level"] = max(0.0, min(1.0, (fv + 45.0) / 90.0))
                else:
                    tile.state["level"] = min(1.0, abs(fv) / 16.0) if abs(fv) > 0 else 0.0
            else:
                tile.state["level"] = 1.0 if tile.state["active"] else 0.0
            return

        cnt_t = next((t for t in sub.tiles.values() if t.kind == "counter"), None)
        if cnt_t is not None:
            cnt = int(cnt_t.state.get("count", 0))
            mod_v = int(cnt_t.params.get("mod", 0))
            tile.state["active"] = bool(cnt_t.state.get("active", False))
            tile.state["value"] = str(cnt)
            if mod_v > 0:
                tile.state["level"] = max(0.0, min(1.0, cnt / float(mod_v)))
            else:
                tile.state["level"] = (((cnt - 1) % 8) + 1) / 8.0 if cnt > 0 else 0.0
            return

        clk_t = next((t for t in sub.tiles.values() if t.kind == "clock"), None)
        if clk_t is not None:
            running = bool(clk_t.state.get("active", True))
            sw_gate = next((t for t in sub.tiles.values() if t.kind == "switch"), None)
            if sw_gate is not None:
                running = running and bool(sw_gate.state.get("active", True))
            per = int(clk_t.params.get("period", 8))
            tile.state["active"] = running
            tile.state["value"] = f"CLK {per}t" if running else "STOP"
            tile.state["level"] = 1.0 if running else 0.0
            return

        sw_t = next((t for t in sub.tiles.values() if t.kind in ("act_torch", "switch", "latch")), None)
        if sw_t is not None:
            act = bool(sw_t.state.get("active", False))
            tile.state["active"] = act
            tile.state["value"] = "ON" if act else "OFF"
            tile.state["level"] = 1.0 if act else 0.0
            return

        thr_t = next((t for t in sub.tiles.values() if t.kind == "threshold"), None)
        if thr_t is not None:
            cond = _format_threshold_badge(thr_t.params)
            last_in = thr_t.state.get("last_in")
            tile.state["active"] = bool(thr_t.state.get("active", False))
            tile.state["value"] = _clean_ascii(f"{cond}:{last_in}" if last_in is not None else cond, cond)[:10]
            tile.state["level"] = 1.0 if tile.state["active"] else 0.0
            return

        led_t = next((t for t in sub.tiles.values() if t.kind in ("act_tone", "act_led", "act_haptic")), None)
        if led_t is not None:
            act = bool(led_t.state.get("active", False))
            tile.state["active"] = act
            if led_t.kind == "act_tone":
                scale = str(led_t.params.get("scale", "pentatonic")).lower()
                m_short = TONE_SCALE_SHORT.get(scale, "PEN")
                val = str(led_t.state.get("value", f"{int(round(float(led_t.params.get('freq_hz', 440.0))))}Hz"))
                tile.state["value"] = _clean_ascii(f"{val} {m_short}", val)[:10]
                m_hz = re.search(r"(\d+(?:\.\d+)?)", val)
                if m_hz:
                    hz = float(m_hz.group(1))
                    tile.state["level"] = max(0.05, min(1.0, (hz - 80.0) / 1000.0))
                else:
                    tile.state["level"] = 1.0 if act else 0.0
            else:
                tile.state["value"] = _clean_ascii(str(led_t.state.get("value", "IDLE")), "IDLE")[:10]
                tile.state["level"] = 1.0 if act else 0.0
            return

        heads = sub.count_heads()
        has_pin_in = any(t.kind == "pin_in" for t in sub.tiles.values())
        if not has_pin_in:
            act = bool(sub.running and heads > 0)
            tile.state["active"] = act
            tile.state["value"] = "RUN" if act else ("PAUSED" if not sub.running else "IDLE")
            tile.state["level"] = 1.0 if act else 0.0
        else:
            tile.state["active"] = heads > 0
            tile.state["value"] = f"{heads}e" if heads > 0 else "READY"
            tile.state["level"] = min(1.0, heads / 3.0) if heads > 0 else 0.0

    def trigger_composite_front(self, tile, payload=None):
        """Generic front-tap trigger for any composite PCB chip (`sub_pcb` / `module`)."""
        sub = tile.sub_engine
        if sub is None:
            return False
        pl = dict(payload or {})

        primary_btn = next(
            (
                t for t in sub.tiles.values()
                if t.kind == "button"
                and "reset" not in t.label.lower()
                and "rst" not in t.tile_id.lower()
            ),
            None,
        )
        if primary_btn is not None:
            sub.trigger_tile(primary_btn.tile_id, payload=pl)
        else:
            sw = next((t for t in sub.tiles.values() if t.kind in ("switch", "latch", "act_torch")), None)
            if sw is not None:
                sub.trigger_tile(sw.tile_id, payload=pl)
            else:
                clk = next((t for t in sub.tiles.values() if t.kind == "clock"), None)
                if clk is not None:
                    sub.trigger_tile(clk.tile_id)
                else:
                    pin_ins = [t for t in sub.tiles.values() if t.kind == "pin_in"]
                    if pin_ins:
                        target_pin = next(
                            (p for p in pin_ins if str(p.params.get("pin_name", "IN")).upper() in ("IN", "IN_A")),
                            pin_ins[0],
                        )
                        target_pin.state["active"] = True
                        target_pin.state["_flash_ticks"] = 4
                        sub.queue_emission(target_pin.tile_id, "OUT", pl or {"value": 1, "pulse": True})
                    else:
                        sub_tiles = [t for t in sub.tiles.values() if t.sub_engine is not None]
                        if sub_tiles:
                            sub.trigger_composite_front(sub_tiles[0], payload=pl)
                        else:
                            if sub.count_heads() == 0:
                                sparked = False
                                for r in range(sub.rows):
                                    for c in range(sub.cols):
                                        if sub.cells[r][c] == COPPER:
                                            adj = None
                                            for dc, dr in ((1, 0), (0, 1), (-1, 0), (0, -1)):
                                                nc, nr = c + dc, r + dr
                                                if sub.in_bounds(nc, nr) and sub.cells[nr][nc] == COPPER:
                                                    adj = (nc, nr)
                                                    break
                                            sub.spark(c, r, payload=pl or {"value": 1}, tail_pos=adj)
                                            sparked = True
                                            break
                                    if sparked:
                                        break
                                sub.running = True
                            else:
                                sub.running = not sub.running

        self._sync_composite_tile_state(tile)
        return True

    def create_tile_from_circuit_dict(
        self,
        circuit_dict,
        col,
        row,
        tile_id=None,
        label=None,
        badge=None,
        color=None,
        module_id=None,
        locked=False,
        kind="sub_pcb",
        params=None,
    ):
        """Instantiate a composite CircuitTile from any `circuit.json` dict and add it to this PCB."""
        w, h, pins = infer_chip_pins_and_size(circuit_dict)
        sub_eng = WireworldEngine.from_dict(
            copy.deepcopy(circuit_dict),
            hardware_getter=self.hardware_getter,
            async_ai=self.async_ai,
        )
        base_id = re.sub(r"[^a-zA-Z0-9_]", "_", str(module_id or kind or "chip")) or "chip"
        if tile_id is None:
            idx = 1
            while f"{base_id}_{idx}" in self.tiles:
                idx += 1
            tile_id = f"{base_id}_{idx}"
        merged_params = copy.deepcopy(params) if params else {}
        if module_id:
            merged_params["module_id"] = module_id
        lbl = label or circuit_dict.get("name") or (module_id.replace("_", " ").title() if module_id else "PCB Chip")
        bdg = badge or circuit_dict.get("badge") or _short_badge(lbl, "CHIP")
        col_rgba = tuple(color) if color else tuple(circuit_dict.get("color", (0.18, 0.92, 0.76, 1.0)))
        tile = CircuitTile(
            tile_id=tile_id,
            kind=kind,
            label=lbl,
            badge=bdg,
            col=col,
            row=row,
            w=w,
            h=h,
            color=col_rgba,
            pins=pins,
            params=merged_params,
            state={"active": False, "value": "READY"},
            locked=locked,
            sub_engine=sub_eng,
        )
        self._sync_composite_tile_state(tile)
        if self.add_tile(tile):
            return tile
        return None

    def create_python_bridge_tile(
        self,
        col,
        row,
        module_id,
        label=None,
        badge=None,
        color=None,
        pcb_pins=None,
    ):
        """Place a live Python `OpenHubModule` bridge IC onto the PCB with named IN/OUT pins."""
        pins_spec = pcb_pins or {"inputs": ["IN"], "outputs": ["OUT"]}
        in_names = list(pins_spec.get("inputs") or [])
        out_names = list(pins_spec.get("outputs") or [])
        w = 2
        h = 3 if max(len(in_names), len(out_names)) >= 2 else 2

        pins = []
        for idx, pname in enumerate(in_names[:2]):
            offset = (2 if idx == 0 else 0) if h >= 3 else 0
            short_p = _clean_ascii(pname, "IN")[:6].upper()
            pins.append({"name": short_p, "side": "W", "offset": offset, "dir": "in"})
        for idx, pname in enumerate(out_names[:2]):
            if idx == 0:
                offset = 1 if h >= 3 else 0
                short_p = _clean_ascii(pname, "OUT")[:6].upper()
                pins.append({"name": short_p, "side": "E", "offset": offset, "dir": "out"})
            else:
                short_p = _clean_ascii(pname, "OUT2")[:6].upper()
                pins.append({"name": short_p, "side": "S", "offset": 1, "dir": "out"})
        if not pins:
            pins = [
                {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
                {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
            ]

        tid = f"app:{module_id}"
        if tid in self.tiles:
            self.remove_tile(tid, force=True)

        lbl = _clean_ascii(label or module_id.replace("_", " ").title(), "Py App")
        bdg = _short_badge(badge or lbl, "PY")
        col_rgba = tuple(color[:4]) if color else (0.02, 0.78, 0.88, 1.0)
        tile = CircuitTile(
            tile_id=tid,
            kind="module",
            label=lbl,
            badge=bdg,
            col=col,
            row=row,
            w=w,
            h=h,
            color=col_rgba,
            pins=pins,
            params={
                "module_id": module_id,
                "pcb_pins": {"inputs": in_names, "outputs": out_names},
                "python_bridge": True,
            },
            state={"active": False, "value": "PY"},
            locked=False,
        )
        if self.add_tile(tile):
            return tile
        return None

    def trigger_tile(self, tile_id, payload=None):
        """Manually pulse or toggle a tile (from PCB tap or Front Deck tap)."""
        tile = self.tiles.get(tile_id)
        if not tile:
            return False
        pl = dict(payload or {})
        kind = tile.kind

        if tile.sub_engine is not None and kind in ("sub_pcb", "module"):
            return self.trigger_composite_front(tile, payload=pl)

        if kind in ("switch", "latch", "act_torch"):
            new_active = not bool(tile.state.get("active", False))
            tile.state["active"] = new_active
            tile.state["value"] = "ON" if new_active else "OFF"
            if kind == "act_torch":
                hw = self._get_hardware()
                if hw:
                    try:
                        hw.set_torch(new_active)
                    except Exception:
                        pass
            pl.setdefault("state", new_active)
            pl.setdefault("value", 1 if new_active else 0)
            self.queue_emission(tile_id, "OUT", pl)
            return True

        if kind == "rng":
            lo = int(tile.params.get("min", 1))
            hi = max(lo, int(tile.params.get("sides", 20)))
            v = random.randint(lo, hi)
            tile.state["active"] = True
            tile.state["value"] = str(v)
            self.queue_emission(tile_id, "OUT", {"value": v, "sides": hi, "text": f"d{hi}:{v}"})
            return True

        if kind == "counter":
            out_pl = self._step_counter_tile(tile, "IN")
            if out_pl is not None:
                self.queue_emission(tile_id, "OUT", out_pl)
            return True

        if kind == "math_op":
            val = _extract_numeric(pl, 0.0)
            res = _eval_math(val, tile.params.get("op", "+"), float(tile.params.get("operand", 1.0)))
            tile.state["active"] = True
            tile.state["value"] = str(res)[:8]
            self.queue_emission(tile_id, "OUT", {"value": res})
            return True

        if kind == "py_chip":
            out_pl = self._run_py_tile(tile, pl)
            self.queue_emission(tile_id, "OUT", out_pl)
            return True

        if kind == "sample":
            held = tile.state.get("held", 1)
            tile.state["active"] = True
            tile.state["value"] = str(held)[:6]
            self.queue_emission(tile_id, "OUT", {"value": held, "sampled": True})
            return True

        if kind == "display":
            val = pl.get("value", tile.state.get("value", "--"))
            tile.state["active"] = True
            tile.state["value"] = _clean_ascii(str(val), "--")[:8]
            return True

        if kind == "clock":
            tile.state["active"] = not bool(tile.state.get("active", True))
            tile.state["value"] = f"{int(tile.params.get('period', 8))}t" if tile.state["active"] else "STOP"
            return True

        if kind in ("sensor_lux", "sensor_tilt", "sensor_compass", "sensor_mic"):
            pl = self._read_sensor_payload(tile)
            self.queue_emission(tile_id, "OUT", pl)
            return True

        if kind == "act_tone":
            ms = int(tile.params.get("ms", 110))
            freq = _resolve_tone_freq(tile, pl)
            hw = self._get_hardware()
            if hw:
                try:
                    hw.play_tone(freq_hz=freq, duration_ms=ms)
                except Exception:
                    pass
            tile.state["active"] = True
            tile.state["_flash_ticks"] = 4
            tile.state["value"] = f"{int(round(freq))}Hz"
            out_pl = dict(pl)
            out_pl["freq_hz"] = round(freq, 2)
            out_pl["value"] = round(freq, 2)
            self.queue_emission(tile_id, "OUT", out_pl)
            return True

        if kind == "act_haptic":
            ms = int(tile.params.get("ms", 40))
            hw = self._get_hardware()
            if hw:
                try:
                    hw.vibrate(ms)
                except Exception:
                    pass
            tile.state["active"] = True
            tile.state["value"] = f"{ms}ms"
            self.queue_emission(tile_id, "OUT", pl or {"value": ms, "haptic": True})
            return True

        if kind == "act_led":
            tile.state["active"] = not bool(tile.state.get("active", False))
            tile.state["value"] = "LIT" if tile.state["active"] else "IDLE"
            return True

        if kind == "act_ai":
            self._run_ai_tile(tile, pl)
            return True

        # Default (button, pin_in, module, etc.) -> emit pulse on OUT
        out_pin = tile.find_pin("OUT")
        if out_pin is not None:
            if not pl:
                val = tile.params.get("value", 1)
                pl = {"value": val, "pulse": True, "source": tile_id}
            self.queue_emission(tile_id, "OUT", pl)
            return True
        return False

    def _read_sensor_payload(self, tile):
        hw = self._get_hardware()
        kind = tile.kind
        if kind == "sensor_lux":
            lux = 350.0
            if hw:
                try:
                    lux, _ = hw.get_lux()
                except Exception:
                    pass
            tile.state["value"] = f"{lux:.0f}lx"
            return {"value": round(float(lux), 1), "unit": "lx"}
        if kind == "sensor_tilt":
            pitch, roll = 0.0, 0.0
            if hw:
                try:
                    pitch, roll, _ = hw.get_orientation_angles()
                except Exception:
                    pass
            tile.state["value"] = f"{pitch:+.0f}deg"
            return {"value": round(float(pitch), 1), "pitch": round(float(pitch), 1), "roll": round(float(roll), 1), "unit": "deg"}
        if kind == "sensor_compass":
            heading = 0.0
            if hw:
                try:
                    heading, _ = hw.get_compass_heading()
                except Exception:
                    pass
            tile.state["value"] = f"{heading:.0f}deg"
            return {"value": round(float(heading), 1), "unit": "deg"}
        if kind == "sensor_mic":
            db = 35.0
            if hw:
                try:
                    db = hw.get_audio_level_db()
                except Exception:
                    pass
            tile.state["value"] = f"{db:.0f}dB"
            return {"value": round(float(db), 1), "unit": "dB"}
        return {"value": 1}

    def _run_ai_tile(self, tile, payload):
        prompt = str(tile.params.get("prompt", "Summarize current signal briefly."))
        val_txt = ""
        if isinstance(payload, dict) and payload:
            val_txt = f" Signal={payload.get('value', payload)}."
        full_prompt = f"{prompt}{val_txt}".strip()
        tile.state["active"] = True
        tile.state["value"] = "AI..."

        def _exec():
            reply_txt = ""
            try:
                from core.llm import LLMRouter
                reply, err = LLMRouter().generate(full_prompt, fallback=True)
                reply_txt = (reply or err or "AI OK").strip()
            except Exception as exc:
                reply_txt = f"AI:{exc}"
            short_txt = _clean_ascii(reply_txt, "AI OK")[:48]
            tile.state["active"] = False
            tile.state["value"] = short_txt[:10]
            self.queue_emission(tile.tile_id, "OUT", {"value": short_txt, "text": short_txt, "ai": True})

        if self.async_ai:
            threading.Thread(target=_exec, daemon=True).start()
        else:
            _exec()

    def step(self, depth=0):
        """
        Advance the Wireworld+ automaton (and any nested sub-PCB chips) by one discrete tick.
        Returns a list of `(tile_id, pin_name, payload)` events that fired on tile inputs.
        """
        with self._lock:
            emitted_heads = []  # list of (tile_id, pin_name, (tc, tr), payload)
            fired_inputs = []   # list of (tile, pin_name, payload)

            # Flush externally queued emissions (UI taps, async AI completions, parent bridges)
            if self.pending_emissions:
                queued = list(self.pending_emissions)
                self.pending_emissions.clear()
                for tid, pname, pl in queued:
                    tile = self.tiles.get(tid)
                    if tile:
                        pin = tile.find_pin(pname)
                        if pin:
                            term = tile.get_pin_terminal(pin)
                            emitted_heads.append((tid, pname, term, dict(pl or {"value": 1})))

            # Precompute crossover perpendicular terminal isolations so a 1x1 bridge never leaks diagonally
            blocked_diag = set()
            for tile in self.tiles.values():
                if tile.kind == "crossover":
                    cx, cy = tile.col, tile.row
                    horiz = ((cx - 1, cy), (cx + 1, cy))
                    vert = ((cx, cy - 1), (cx, cy + 1))
                    for h_pt in horiz:
                        for v_pt in vert:
                            blocked_diag.add((h_pt, v_pt))
                            blocked_diag.add((v_pt, h_pt))

            # 1. Pure Wireworld CA cell transition
            next_cells = [[EMPTY for _ in range(self.cols)] for _ in range(self.rows)]
            next_payloads = {}
            cells = self.cells
            payloads = self.payloads

            for r in range(self.rows):
                row_c = cells[r]
                next_row = next_cells[r]
                for c in range(self.cols):
                    st = row_c[c]
                    if st == TILE_BODY:
                        next_row[c] = TILE_BODY
                    elif st == EMPTY:
                        next_row[c] = EMPTY
                    elif st == HEAD:
                        next_row[c] = TAIL
                    elif st == TAIL:
                        next_row[c] = COPPER
                    elif st == COPPER:
                        head_neighbors = 0
                        inherited_pl = None
                        for dc, dr in MOORE_OFFSETS:
                            nc, nr = c + dc, r + dr
                            if 0 <= nc < self.cols and 0 <= nr < self.rows:
                                if cells[nr][nc] == HEAD:
                                    if blocked_diag and ((c, r), (nc, nr)) in blocked_diag:
                                        continue
                                    head_neighbors += 1
                                    if inherited_pl is None and (nc, nr) in payloads:
                                        inherited_pl = payloads[(nc, nr)]
                                    if head_neighbors > 2:
                                        break
                        if head_neighbors in (1, 2):
                            next_row[c] = HEAD
                            if inherited_pl is not None:
                                next_payloads[(c, r)] = dict(inherited_pl)
                        else:
                            next_row[c] = COPPER

            # 2. Tile input pin arrivals & reactions (trigger once per HEAD cell)
            for tile in list(self.tiles.values()):
                kind = tile.kind
                suppress = set(tile.state.pop("_suppress_in", ()))
                next_suppress = set()

                # Decay transient LED visual active pulse for non-latching indicators
                if kind in ("act_led", "act_haptic", "act_tone", "pin_in", "pin_out"):
                    flash_ticks = int(tile.state.get("_flash_ticks", 0))
                    if flash_ticks > 0:
                        flash_ticks -= 1
                        tile.state["_flash_ticks"] = flash_ticks
                        if flash_ticks == 0:
                            tile.state["active"] = False

                for pin in tile.pins:
                    pdir = pin.get("dir", "in")
                    if pdir not in ("in", "io"):
                        continue
                    pname = pin.get("name", "IN")
                    if pname in suppress:
                        continue
                    tc, tr = tile.get_pin_terminal(pin)
                    if not self.in_bounds(tc, tr):
                        continue
                    if cells[tr][tc] != HEAD:
                        continue

                    pl = dict(payloads.get((tc, tr)) or {"value": 1})
                    self.pin_flashes[(tile.tile_id, pname)] = 4
                    fired_inputs.append((tile, pname, pl))

                    # Composite PCB chip bridge: route incoming HEAD to internal PIN_IN tiles
                    if tile.sub_engine is not None and kind in ("sub_pcb", "module"):
                        sub_ins = [st for st in tile.sub_engine.tiles.values() if st.kind == "pin_in"]
                        matched = [st for st in sub_ins if st.params.get("pin_name", "IN") == pname]
                        targets = matched if matched else (sub_ins if pname == "IN" else [])
                        for pt in targets:
                            pt.state["active"] = True
                            pt.state["_flash_ticks"] = 4
                            pt.state["value"] = _clean_ascii(str(pl.get("value", "IN")), "IN")[:6]
                            tile.sub_engine.queue_emission(pt.tile_id, "OUT", pl)
                        continue

                    if kind == "pin_out":
                        tile.state["active"] = True
                        tile.state["_flash_ticks"] = 4
                        tile.state["value"] = _clean_ascii(str(pl.get("value", "OUT")), "OUT")[:8]
                        continue

                    if kind == "crossover":
                        opp_name = OPPOSITE_SIDE.get(pname)
                        opp_pin = tile.find_pin(opp_name) if opp_name else None
                        if opp_pin:
                            term = tile.get_pin_terminal(opp_pin)
                            emitted_heads.append((tile.tile_id, opp_name, term, pl))
                            next_suppress.add(opp_name)

                    elif kind == "diode":
                        if pname == "IN":
                            out_p = tile.find_pin("OUT")
                            if out_p:
                                emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), pl))

                    elif kind == "clock":
                        if pname == "EN":
                            if "state" in pl:
                                tile.state["active"] = bool(pl["state"])
                            else:
                                tile.state["active"] = not bool(tile.state.get("active", True))
                            tile.state["value"] = f"{int(tile.params.get('period', 8))}t" if tile.state["active"] else "STOP"

                    elif kind == "switch":
                        new_act = bool(pl["state"]) if "state" in pl else not bool(tile.state.get("active", False))
                        tile.state["active"] = new_act
                        tile.state["value"] = "ON" if new_act else "OFF"
                        out_p = tile.find_pin("OUT")
                        if out_p:
                            emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), {"state": new_act, "value": 1 if new_act else 0}))

                    elif kind == "latch":
                        new_act = not bool(tile.state.get("active", False))
                        tile.state["active"] = new_act
                        tile.state["value"] = "ON" if new_act else "OFF"
                        out_p = tile.find_pin("OUT")
                        if out_p:
                            emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), {"state": new_act, "value": 1 if new_act else 0}))

                    elif kind == "rng":
                        lo = int(tile.params.get("min", 1))
                        hi = max(lo, int(tile.params.get("sides", 20)))
                        v = random.randint(lo, hi)
                        tile.state["active"] = True
                        tile.state["value"] = str(v)
                        out_p = tile.find_pin("OUT")
                        if out_p:
                            emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), {"value": v, "sides": hi, "text": f"d{hi}:{v}"}))

                    elif kind == "counter":
                        out_pl = self._step_counter_tile(tile, pname)
                        if out_pl is not None:
                            out_p = tile.find_pin("OUT")
                            if out_p:
                                emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), out_pl))

                    elif kind == "sample":
                        if pname == "VAL":
                            held = pl.get("value", 1)
                            tile.state["held"] = held
                            tile.state["active"] = bool(held) and str(held).strip() not in ("0", "0.0", "False", "OFF")
                            tile.state["value"] = _clean_ascii(str(held), "1")[:6]
                        elif pname == "TRIG":
                            held = tile.state.get("held", 1)
                            tile.state["active"] = bool(held) and str(held).strip() not in ("0", "0.0", "False", "OFF")
                            tile.state["value"] = _clean_ascii(str(held), "1")[:6]
                            out_p = tile.find_pin("OUT")
                            if out_p:
                                emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), {"value": held, "sampled": True}))

                    elif kind == "math_op":
                        val = _extract_numeric(pl, 0.0)
                        res = _eval_math(val, tile.params.get("op", "+"), float(tile.params.get("operand", 1.0)))
                        tile.state["active"] = True
                        tile.state["value"] = str(res)[:8]
                        out_p = tile.find_pin("OUT")
                        if out_p:
                            emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), {"value": res}))

                    elif kind == "display":
                        val = pl.get("value", pl.get("text", "ON"))
                        tile.state["active"] = True
                        tile.state["value"] = _clean_ascii(str(val), "ON")[:8]

                    elif kind == "py_chip":
                        out_pl = self._run_py_tile(tile, pl)
                        out_p = tile.find_pin("OUT")
                        if out_p:
                            emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), out_pl))

                    elif kind == "and_gate":
                        hits = tile.state.setdefault("_hits", {})
                        hit_pls = tile.state.setdefault("_hit_pls", {})
                        hits[pname] = self.tick_count
                        hit_pls[pname] = pl
                        t_a = hits.get("IN_A")
                        t_b = hits.get("IN_B")
                        win = int(tile.params.get("window", 2))
                        if t_a is not None and t_b is not None and abs(t_a - t_b) <= win:
                            merged = {}
                            merged.update(hit_pls.get("IN_A") or {})
                            merged.update(hit_pls.get("IN_B") or {})
                            merged["value"] = 1
                            merged["and"] = True
                            hits["IN_A"] = None
                            hits["IN_B"] = None
                            tile.state["active"] = True
                            tile.state["value"] = "TRUE"
                            out_p = tile.find_pin("OUT")
                            if out_p:
                                emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), merged))
                        else:
                            tile.state["active"] = False
                            tile.state["value"] = pname

                    elif kind == "delay":
                        d_ticks = max(1, int(tile.params.get("delay", 4)))
                        q = tile.state.setdefault("_queue", [])
                        q.append([d_ticks, pl])
                        tile.state["active"] = True
                        tile.state["value"] = f"Q{len(q)}"

                    elif kind == "threshold":
                        val = _extract_numeric(pl, default=0.0)
                        op = str(tile.params.get("op", "<"))
                        thresh = float(tile.params.get("threshold", 50.0))
                        passed = _eval_threshold(val, op, thresh)
                        tile.state["active"] = passed
                        tile.state["last_in"] = f"{val:g}"
                        tile.state["value"] = f"{val:g}"
                        if passed:
                            out_p = tile.find_pin("OUT")
                            if out_p:
                                emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), pl))

                    elif kind in ("sensor_lux", "sensor_tilt", "sensor_compass", "sensor_mic"):
                        s_pl = self._read_sensor_payload(tile)
                        out_p = tile.find_pin("OUT")
                        if out_p:
                            emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), s_pl))

                    elif kind == "act_tone":
                        if pname == "FREQ":
                            cv_hz = _resolve_tone_freq(tile, pl, for_cv=True)
                            tile.state["cv_freq_hz"] = round(cv_hz, 2)
                            tile.state["cv_payload"] = dict(pl)
                            tile.state["value"] = f"{int(round(cv_hz))}Hz"
                            continue
                        ms = int(tile.params.get("ms", 110))
                        freq = _resolve_tone_freq(tile, pl)
                        hw = self._get_hardware()
                        if hw:
                            try:
                                hw.play_tone(freq_hz=freq, duration_ms=ms)
                            except Exception:
                                pass
                        tile.state["active"] = True
                        tile.state["_flash_ticks"] = 4
                        tile.state["value"] = f"{int(round(freq))}Hz"
                        out_p = tile.find_pin("OUT")
                        if out_p:
                            out_pl = dict(pl)
                            out_pl["freq_hz"] = round(freq, 2)
                            out_pl["value"] = round(freq, 2)
                            emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), out_pl))

                    elif kind == "act_torch":
                        new_act = bool(pl["state"]) if "state" in pl else not bool(tile.state.get("active", False))
                        tile.state["active"] = new_act
                        tile.state["value"] = "ON" if new_act else "OFF"
                        hw = self._get_hardware()
                        if hw:
                            try:
                                hw.set_torch(new_act)
                            except Exception:
                                pass
                        out_p = tile.find_pin("OUT")
                        if out_p:
                            emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), {"state": new_act, "value": 1 if new_act else 0}))

                    elif kind == "act_haptic":
                        ms = int(tile.params.get("ms", 40))
                        hw = self._get_hardware()
                        if hw:
                            try:
                                hw.vibrate(ms)
                            except Exception:
                                pass
                        tile.state["active"] = True
                        tile.state["_flash_ticks"] = 3
                        tile.state["value"] = f"{ms}ms"
                        out_p = tile.find_pin("OUT")
                        if out_p:
                            emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), pl))

                    elif kind == "act_led":
                        tile.state["active"] = True
                        tile.state["_flash_ticks"] = 5
                        val = pl.get("value", "ON")
                        tile.state["value"] = _clean_ascii(str(val), "ON")[:8]

                    elif kind == "act_ai":
                        self._run_ai_tile(tile, pl)

                if next_suppress:
                    tile.state["_suppress_in"] = list(next_suppress)

                # Step nested sub-PCB engine and bubble any PIN_OUT firings back out
                if tile.sub_engine is not None and depth < MAX_SUB_DEPTH:
                    if tile.sub_engine.running:
                        sub_fired = tile.sub_engine.step(depth=depth + 1)
                        for sub_tid, _sub_pin, sub_pl in sub_fired:
                            sub_t = tile.sub_engine.tiles.get(sub_tid)
                            if sub_t and sub_t.kind == "pin_out":
                                out_name = str(sub_t.params.get("pin_name", "OUT"))
                                out_p = tile.find_pin(out_name) or tile.find_pin("OUT")
                                if out_p:
                                    emitted_heads.append((tile.tile_id, out_p["name"], tile.get_pin_terminal(out_p), dict(sub_pl)))
                    self._sync_composite_tile_state(tile)

                # 3. Per-tick autonomous generators (clock, delay countdown, periodic sensors)
                if kind == "clock" and tile.state.get("active", True):
                    period = max(2, int(tile.params.get("period", 8)))
                    if self.tick_count % period == 0:
                        out_p = tile.find_pin("OUT")
                        if out_p:
                            emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), {"value": 1, "tick": self.tick_count}))

                elif kind == "delay":
                    q = tile.state.get("_queue") or []
                    still = []
                    for item in q:
                        item[0] -= 1
                        if item[0] <= 0:
                            out_p = tile.find_pin("OUT")
                            if out_p:
                                emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), item[1]))
                        else:
                            still.append(item)
                    tile.state["_queue"] = still
                    if not still:
                        tile.state["active"] = False
                        tile.state["value"] = f"{int(tile.params.get('delay', 4))}t"

                elif kind in ("sensor_lux", "sensor_tilt", "sensor_compass", "sensor_mic") and tile.state.get("active", True):
                    period = max(2, int(tile.params.get("period", 12)))
                    if self.tick_count > 0 and self.tick_count % period == 0:
                        s_pl = self._read_sensor_payload(tile)
                        out_p = tile.find_pin("OUT")
                        if out_p:
                            emitted_heads.append((tile.tile_id, "OUT", tile.get_pin_terminal(out_p), s_pl))

            # 4. Inject emitted electron heads onto terminal copper cells
            for tid, pname, (tc, tr), pl in emitted_heads:
                self.pin_flashes[(tid, pname)] = 4
                if self.in_bounds(tc, tr) and next_cells[tr][tc] in (COPPER, TAIL):
                    next_cells[tr][tc] = HEAD
                    next_payloads[(tc, tr)] = dict(pl or {"value": 1})

            # Decay visual pin flash timers
            for k in list(self.pin_flashes.keys()):
                self.pin_flashes[k] -= 1
                if self.pin_flashes[k] <= 0:
                    del self.pin_flashes[k]

            self.cells = next_cells
            self.payloads = next_payloads
            self.tick_count += 1

            # Record multi-channel logic probe samples for waveform strip
            if self.probes:
                fired_by_tile = {t.tile_id: pl for t, _pn, pl in fired_inputs}
                for p in self.probes:
                    pc, pr = p["cell"]
                    if not self.in_bounds(pc, pr):
                        p["samples"].append(0)
                        continue
                    st = next_cells[pr][pc]
                    if st == HEAD:
                        val = 1
                        if (pc, pr) in next_payloads:
                            p["last_payload"] = dict(next_payloads[(pc, pr)])
                    elif st == TILE_BODY:
                        t = self.tile_at(pc, pr)
                        val = 1 if (t and (t.tile_id in fired_by_tile or bool(t.state.get("active", False)))) else 0
                        if t and t.tile_id in fired_by_tile:
                            p["last_payload"] = dict(fired_by_tile[t.tile_id])
                    else:
                        val = 0
                    p["samples"].append(val)

        # Invoke external signal callback outside internal lock
        if self.on_tile_signal and fired_inputs:
            for tile, pname, pl in fired_inputs:
                try:
                    self.on_tile_signal(tile, pname, pl)
                except Exception as exc:
                    print(f"[WireworldEngine] on_tile_signal error: {exc}")

        return [(t.tile_id, pname, pl) for t, pname, pl in fired_inputs]

    def count_wires(self):
        cnt = 0
        for r in range(self.rows):
            for c in range(self.cols):
                if self.cells[r][c] in (COPPER, HEAD, TAIL):
                    cnt += 1
        return cnt

    def count_heads(self):
        cnt = 0
        for r in range(self.rows):
            for c in range(self.cols):
                if self.cells[r][c] == HEAD:
                    cnt += 1
        return cnt

    def to_dict(self):
        wire_cells = []
        for r in range(self.rows):
            for c in range(self.cols):
                st = self.cells[r][c]
                if st in (COPPER, HEAD, TAIL):
                    wire_cells.append([c, r, st])
        return {
            "version": 1,
            "format": "wireworld_pcb",
            "cols": self.cols,
            "rows": self.rows,
            "tick_hz": self.tick_hz,
            "running": self.running,
            "wires": wire_cells,
            "tiles": [t.to_dict() for t in self.tiles.values()],
        }

    @classmethod
    def from_dict(cls, data, on_tile_signal=None, hardware_getter=None, async_ai=True, depth=0):
        eng = cls(
            cols=int(data.get("cols", 21)),
            rows=int(data.get("rows", 23)),
            tick_hz=float(data.get("tick_hz", 8.0)),
            on_tile_signal=on_tile_signal,
            hardware_getter=hardware_getter,
            async_ai=async_ai,
        )
        eng.running = bool(data.get("running", True))
        for tdata in data.get("tiles", []):
            tile = CircuitTile.from_dict(tdata, hardware_getter=hardware_getter, async_ai=async_ai, depth=depth)
            eng.add_tile(tile)
        for item in data.get("wires", []):
            if len(item) >= 3:
                c, r, st = int(item[0]), int(item[1]), int(item[2])
                if st in (COPPER, HEAD, TAIL) and eng.in_bounds(c, r) and eng.cells[r][c] != TILE_BODY:
                    eng.cells[r][c] = st
        return eng

    def push_undo(self):
        """Capture current circuit state onto the undo stack cleanly."""
        with self._lock:
            snap = self.to_dict()
            if self._undo_stack and self._undo_stack[-1] == snap:
                return False
            self._undo_stack.append(snap)
            if len(self._undo_stack) > MAX_HISTORY:
                del self._undo_stack[:-MAX_HISTORY]
            self._redo_stack.clear()
            return True

    def can_undo(self):
        return bool(self._undo_stack)

    def can_redo(self):
        return bool(self._redo_stack)

    def restore_snapshot(self, snap):
        """Restore serialized circuit dict in-place so active external references remain valid."""
        with self._lock:
            self.cols = max(5, int(snap.get("cols", self.cols)))
            self.rows = max(5, int(snap.get("rows", self.rows)))
            self.tick_hz = max(1.0, float(snap.get("tick_hz", self.tick_hz)))
            self.running = bool(snap.get("running", True))
            self.cells = [[EMPTY for _ in range(self.cols)] for _ in range(self.rows)]
            self.payloads.clear()
            self.tiles.clear()
            self.pin_flashes.clear()
            self.pending_emissions.clear()

            for tdata in snap.get("tiles", []):
                tile = CircuitTile.from_dict(
                    tdata,
                    hardware_getter=self.hardware_getter,
                    async_ai=self.async_ai,
                )
                self.add_tile(tile)
            for item in snap.get("wires", []):
                if len(item) >= 3:
                    c, r, st = int(item[0]), int(item[1]), int(item[2])
                    if st in (COPPER, HEAD, TAIL) and self.in_bounds(c, r) and self.cells[r][c] != TILE_BODY:
                        self.cells[r][c] = st

    def undo(self):
        with self._lock:
            if not self._undo_stack:
                return False
            cur = self.to_dict()
            prev = self._undo_stack.pop()
            self._redo_stack.append(cur)
            if len(self._redo_stack) > MAX_HISTORY:
                del self._redo_stack[:-MAX_HISTORY]
            self.restore_snapshot(prev)
            return True

    def redo(self):
        with self._lock:
            if not self._redo_stack:
                return False
            cur = self.to_dict()
            nxt = self._redo_stack.pop()
            self._undo_stack.append(cur)
            if len(self._undo_stack) > MAX_HISTORY:
                del self._undo_stack[:-MAX_HISTORY]
            self.restore_snapshot(nxt)
            return True

    def pack_region_to_chip(self, c0, r0, c1, r1, label="Sub Chip", badge=None):
        """
        Collapse a rectangular board region (wires + unlocked ICs) into a nested
        `sub_pcb` chip with inferred boundary `pin_in` / `pin_out` ports and
        automatic outer copper reconnection.
        """
        with self._lock:
            c_min = max(0, min(int(c0), int(c1)))
            c_max = min(self.cols - 1, max(int(c0), int(c1)))
            r_min = max(0, min(int(r0), int(r1)))
            r_max = min(self.rows - 1, max(int(r0), int(r1)))

            # Expand bounding box to cover any partially overlapping tiles completely
            expanded = True
            while expanded:
                expanded = False
                for t in self.tiles.values():
                    if t.col <= c_max and c_min <= (t.col + t.w - 1) and t.row <= r_max and r_min <= (t.row + t.h - 1):
                        if t.locked:
                            return None, "Cannot pack locked Deck module tiles."
                        if t.col < c_min:
                            c_min = t.col
                            expanded = True
                        if t.col + t.w - 1 > c_max:
                            c_max = t.col + t.w - 1
                            expanded = True
                        if t.row < r_min:
                            r_min = t.row
                            expanded = True
                        if t.row + t.h - 1 > r_max:
                            r_max = t.row + t.h - 1
                            expanded = True

            inner_tiles = [
                t for t in self.tiles.values()
                if c_min <= t.col and (t.col + t.w - 1) <= c_max and r_min <= t.row and (t.row + t.h - 1) <= r_max
            ]
            inner_wires = []
            for r in range(r_min, r_max + 1):
                for c in range(c_min, c_max + 1):
                    st = self.cells[r][c]
                    if st in (COPPER, HEAD, TAIL):
                        inner_wires.append((c, r, st))

            if not inner_tiles and not inner_wires:
                return None, "Select copper or ICs to pack."

            wire_states = (COPPER, HEAD, TAIL)

            def _is_interior_pin_anchor(ic, ir, side):
                t = self.tile_at(ic, ir)
                if not t or t not in inner_tiles:
                    return False
                for p in t.pins:
                    if p.get("side") == side and t.get_pin_anchor_cell(p) == (ic, ir):
                        return True
                return False

            # Detect external copper boundary crossings grouped by contiguous runs
            crossings = {"W": [], "E": [], "N": [], "S": []}

            def _collect_run(coords):
                runs = []
                cur = []
                for ec, er, ic, ir, is_body in coords:
                    if not cur:
                        cur = [(ec, er, ic, ir, is_body)]
                    else:
                        prev = cur[-1]
                        if abs(ec - prev[0]) + abs(er - prev[1]) == 1:
                            cur.append((ec, er, ic, ir, is_body))
                        else:
                            runs.append(cur[len(cur) // 2])
                            cur = [(ec, er, ic, ir, is_body)]
                if cur:
                    runs.append(cur[len(cur) // 2])
                return runs

            if c_min > 0:
                ec = c_min - 1
                pts = []
                for r in range(r_max, r_min - 1, -1):
                    if self.cells[r][ec] in wire_states:
                        in_st = self.cells[r][c_min]
                        if in_st in wire_states:
                            pts.append((ec, r, c_min, r, False))
                        elif _is_interior_pin_anchor(c_min, r, "W"):
                            pts.append((ec, r, c_min, r, True))
                crossings["W"] = _collect_run(pts)

            if c_max < self.cols - 1:
                ec = c_max + 1
                pts = []
                for r in range(r_max, r_min - 1, -1):
                    if self.cells[r][ec] in wire_states:
                        in_st = self.cells[r][c_max]
                        if in_st in wire_states:
                            pts.append((ec, r, c_max, r, False))
                        elif _is_interior_pin_anchor(c_max, r, "E"):
                            pts.append((ec, r, c_max, r, True))
                crossings["E"] = _collect_run(pts)

            if r_max < self.rows - 1:
                er = r_max + 1
                pts = []
                for c in range(c_min, c_max + 1):
                    if self.cells[er][c] in wire_states:
                        in_st = self.cells[c][r_max]
                        if in_st in wire_states:
                            pts.append((c, er, c, r_max, False))
                        elif _is_interior_pin_anchor(c, r_max, "N"):
                            pts.append((c, er, c, r_max, True))
                crossings["N"] = _collect_run(pts)

            if r_min > 0:
                er = r_min - 1
                pts = []
                for c in range(c_min, c_max + 1):
                    if self.cells[er][c] in wire_states:
                        in_st = self.cells[c][r_min]
                        if in_st in wire_states:
                            pts.append((c, er, c, r_min, False))
                        elif _is_interior_pin_anchor(c, r_min, "S"):
                            pts.append((c, er, c, r_min, True))
                crossings["S"] = _collect_run(pts)

            # Build padded sub-engine preserving internal circuit topology & signals
            pad_w, pad_e, pad_s, pad_n = 4, 4, 3, 3
            box_w = c_max - c_min + 1
            box_h = r_max - r_min + 1
            sub = WireworldEngine(
                cols=box_w + pad_w + pad_e,
                rows=box_h + pad_s + pad_n,
                tick_hz=self.tick_hz,
                hardware_getter=self.hardware_getter,
                async_ai=self.async_ai,
            )
            ox = pad_w - c_min
            oy = pad_s - r_min

            for t in inner_tiles:
                tdata = t.to_dict()
                tdata["col"] = t.col + ox
                tdata["row"] = t.row + oy
                tdata["locked"] = False
                sub.add_tile(CircuitTile.from_dict(tdata, hardware_getter=self.hardware_getter, async_ai=self.async_ai))

            for c, r, st in inner_wires:
                sub.cells[r + oy][c + ox] = st
                if st == HEAD and (c, r) in self.payloads:
                    sub.payloads[(c + ox, r + oy)] = dict(self.payloads[(c, r)])

            port_links = []  # (ext_c, ext_r, edge, pin_name)

            # West inputs -> pin_in
            w_cross = crossings["W"]
            w_names = ["IN"] if len(w_cross) == 1 else [f"IN_{chr(65 + min(i, 25))}" for i in range(len(w_cross))]
            for idx, (ec, er, ic, ir, is_body) in enumerate(w_cross[:3]):
                pname = w_names[idx]
                pr = max(1, min(sub.rows - 2, ir + oy))
                pin_t = None
                for dr in (0, 1, -1, 2, -2):
                    rr = max(1, min(sub.rows - 2, pr + dr))
                    cand = sub.add_tile_from_preset("pin_in", col=1, row=rr, params={"pin_name": pname}, label=pname)
                    if cand:
                        pin_t = cand
                        break
                if pin_t:
                    tgt_c = (ic + ox - 1) if is_body else (ic + ox)
                    tgt_r = ir + oy
                    sub.draw_orthogonal_trace(pin_t.col + pin_t.w, pin_t.row, tgt_c, tgt_r, horiz_first=True)
                    port_links.append((ec, er, "W", pname))

            # North inputs -> pin_in (RST if 1 West pin else IN_N)
            for idx, (ec, er, ic, ir, is_body) in enumerate(crossings["N"][:1]):
                pname = "RST" if len(w_cross) == 1 else "IN_N"
                pin_t = sub.add_tile_from_preset("pin_in", col=1, row=sub.rows - 2, params={"pin_name": pname}, label=pname)
                if pin_t:
                    tgt_c = ic + ox
                    tgt_r = (ir + oy + 1) if is_body else (ir + oy)
                    sub.draw_orthogonal_trace(pin_t.col + pin_t.w, pin_t.row, tgt_c, tgt_r, horiz_first=True)
                    port_links.append((ec, er, "N", pname))

            # East outputs -> pin_out
            e_cross = crossings["E"]
            e_names = ["OUT"] if len(e_cross) == 1 else ["OUT" if i == 0 else f"OUT_{i+1}" for i in range(len(e_cross))]
            for idx, (ec, er, ic, ir, is_body) in enumerate(e_cross[:2]):
                pname = e_names[idx]
                pr = max(1, min(sub.rows - 2, ir + oy))
                pin_t = None
                for dr in (0, -1, 1, -2, 2):
                    rr = max(1, min(sub.rows - 2, pr + dr))
                    cand = sub.add_tile_from_preset("pin_out", col=sub.cols - 3, row=rr, params={"pin_name": pname}, label=pname)
                    if cand:
                        pin_t = cand
                        break
                if pin_t:
                    src_c = (ic + ox + 1) if is_body else (ic + ox)
                    src_r = ir + oy
                    sub.draw_orthogonal_trace(src_c, src_r, pin_t.col - 1, pin_t.row, horiz_first=True)
                    port_links.append((ec, er, "E", pname))

            # South outputs -> pin_out
            for idx, (ec, er, ic, ir, is_body) in enumerate(crossings["S"][:1]):
                pname = "OUT" if not e_cross else "OUT_S"
                pin_t = sub.add_tile_from_preset("pin_out", col=sub.cols - 3, row=1, params={"pin_name": pname}, label=pname)
                if pin_t:
                    src_c = ic + ox
                    src_r = (ir + oy - 1) if is_body else (ir + oy)
                    sub.draw_orthogonal_trace(src_c, src_r, pin_t.col - 1, pin_t.row, horiz_first=False)
                    port_links.append((ec, er, "S", pname))

            # If region has standalone copper (no crossings or inner pin_out), add OUT on rightmost wire
            has_any_out = any(t.kind == "pin_out" for t in sub.tiles.values())
            if not has_any_out and inner_wires:
                rc, rr, _ = max(inner_wires, key=lambda item: (item[0], item[1]))
                pin_t = sub.add_tile_from_preset("pin_out", col=sub.cols - 3, row=rr + oy, params={"pin_name": "OUT"}, label="OUT")
                if pin_t:
                    sub.draw_copper_line(rc + ox + 1, rr + oy, pin_t.col - 1, rr + oy)

            # Mutate parent board atomically with Undo snapshot
            self.push_undo()
            for t in inner_tiles:
                self.remove_tile(t.tile_id, force=True)
            for r in range(r_min, r_max + 1):
                for c in range(c_min, c_max + 1):
                    if self.cells[r][c] != TILE_BODY:
                        self.cells[r][c] = EMPTY
                        self.payloads.pop((c, r), None)

            sub_dict = sub.to_dict()
            w, h, _pins = infer_chip_pins_and_size(sub_dict)
            pref_c = max(0, min(self.cols - w, c_min + max(0, (box_w - w) // 2)))
            pref_r = max(0, min(self.rows - h, r_min + max(0, (box_h - h) // 2)))

            # Try centered spot, then offsets inside/near box
            candidates = [(pref_c, pref_r)]
            for dr in range(-2, box_h + 2):
                for dc in range(-2, box_w + 2):
                    cc, rr = c_min + dc, r_min + dr
                    if 0 <= cc <= self.cols - w and 0 <= rr <= self.rows - h and (cc, rr) not in candidates:
                        candidates.append((cc, rr))

            placed_tile = None
            bdg = badge or _short_badge(label, "PACK")
            for cand_c, cand_r in candidates:
                t_new = self.create_tile_from_circuit_dict(
                    sub_dict,
                    col=cand_c,
                    row=cand_r,
                    label=label,
                    badge=bdg,
                    color=(0.18, 0.92, 0.76, 1.0),
                    kind="sub_pcb",
                )
                if t_new is not None:
                    placed_tile = t_new
                    break

            if placed_tile is None:
                self.undo()
                self._redo_stack.clear()
                return None, "Not enough open space around selection for packed chip."

            # Reconnect external copper crossings to the packed chip's terminals
            for ec, er, edge, pname in port_links:
                pin_obj = placed_tile.find_pin(pname) or placed_tile.find_pin("IN" if edge in ("W", "N") else "OUT")
                if pin_obj:
                    tc, tr = placed_tile.get_pin_terminal(pin_obj)
                    self.draw_orthogonal_trace(ec, er, tc, tr, horiz_first=(edge in ("W", "E")))

            return placed_tile, f"Packed {len(inner_tiles)} ICs & {len(inner_wires)} copper cells -> [{placed_tile.badge}]."

    def trace_module_buses(self):
        """
        Discover copper signal buses connecting pinned `module` ICs on this board.
        Returns list of `{'src': src_mod_id, 'dst': dst_mod_id, 'path': [(c, r), ...]}`.
        """
        from collections import deque

        mod_tiles = [t for t in self.tiles.values() if t.kind == "module"]
        if len(mod_tiles) < 2:
            return []

        wire_states = (COPPER, HEAD, TAIL)
        in_terminals = {}
        for dst in mod_tiles:
            dst_mod = dst.params.get("module_id") or dst.tile_id.replace("app:", "", 1)
            for p in dst.pins:
                if p.get("dir", "in") in ("in", "io"):
                    tc, tr = dst.get_pin_terminal(p)
                    if self.in_bounds(tc, tr):
                        in_terminals[(tc, tr)] = (dst_mod, str(p.get("name", "IN")))

        buses = []
        seen_pairs = set()
        for src in mod_tiles:
            src_mod = src.params.get("module_id") or src.tile_id.replace("app:", "", 1)
            for sp in src.pins:
                if sp.get("dir", "in") not in ("out", "io"):
                    continue
                start = src.get_pin_terminal(sp)
                if not self.in_bounds(*start) or self.cells[start[1]][start[0]] not in wire_states:
                    continue

                q = deque([start])
                parent = {start: None}
                while q:
                    cur = q.popleft()
                    if cur != start and cur in in_terminals:
                        dst_mod, dst_pin = in_terminals[cur]
                        if dst_mod != src_mod and (src_mod, dst_mod, dst_pin) not in seen_pairs:
                            seen_pairs.add((src_mod, dst_mod, dst_pin))
                            path = []
                            node = cur
                            while node is not None:
                                path.append(node)
                                node = parent[node]
                            path.reverse()
                            buses.append({"src": src_mod, "dst": dst_mod, "dst_pin": dst_pin, "path": path})
                            continue

                    cx, cy = cur
                    for dc, dr in MOORE_OFFSETS:
                        nc, nr = cx + dc, cy + dr
                        nxt = (nc, nr)
                        if nxt in parent or not self.in_bounds(nc, nr):
                            continue
                        if self.cells[nr][nc] in wire_states:
                            parent[nxt] = cur
                            q.append(nxt)
        return buses

    def route_copper_trace(self, c0, r0, c1, r1, avoid_existing=True):
        """
        Route an obstacle-avoiding orthogonal copper path from `(c0, r0)` to `(c1, r1)`.
        Penalizes crossing or Moore-touching unrelated copper traces and returns `[(c, r), ...]`.
        """
        start = (int(c0), int(r0))
        goal = (int(c1), int(r1))
        if not self.in_bounds(*start) or not self.in_bounds(*goal):
            return []
        if self.cells[start[1]][start[0]] == TILE_BODY or self.cells[goal[1]][goal[0]] == TILE_BODY:
            return []

        other_terms = set()
        for t in self.tiles.values():
            for p in t.pins:
                pt = t.get_pin_terminal(p)
                if pt != start and pt != goal:
                    other_terms.add(pt)

        wire_states = (COPPER, HEAD, TAIL)
        pq = [(0.0, start[0], start[1], -1)]
        best = {(start[0], start[1], -1): 0.0}
        parent = {}
        dirs = ((1, 0), (-1, 0), (0, 1), (0, -1))
        goal_state = None

        while pq:
            cost, cx, cy, pdir = heapq.heappop(pq)
            if (cx, cy) == goal:
                goal_state = (cx, cy, pdir)
                break
            if cost > best.get((cx, cy, pdir), 1e18):
                continue
            for d_idx, (dc, dr) in enumerate(dirs):
                nx, ny = cx + dc, cy + dr
                if not self.in_bounds(nx, ny) or self.cells[ny][nx] == TILE_BODY:
                    continue
                step_c = 1.0 + (0.2 if pdir != -1 and pdir != d_idx else 0.0)
                if avoid_existing and (nx, ny) != goal:
                    if self.cells[ny][nx] in wire_states:
                        step_c += 45.0
                    else:
                        for mdc, mdr in MOORE_OFFSETS:
                            mx, my = nx + mdc, ny + mdr
                            if (mx, my) in (start, goal, (cx, cy)):
                                continue
                            if self.in_bounds(mx, my) and self.cells[my][mx] in wire_states:
                                step_c += 18.0
                                break
                    if (nx, ny) in other_terms:
                        step_c += 30.0
                nc = cost + step_c
                st_key = (nx, ny, d_idx)
                if nc < best.get(st_key, 1e18):
                    best[st_key] = nc
                    parent[st_key] = (cx, cy, pdir)
                    heapq.heappush(pq, (nc, nx, ny, d_idx))

        if goal_state is None:
            return []

        path = []
        cur = goal_state
        while cur is not None:
            path.append((cur[0], cur[1]))
            cur = parent.get(cur)
        path.reverse()
        for px, py in path:
            if self.cells[py][px] == EMPTY:
                self.cells[py][px] = COPPER
        return path

    def erase_bus_path(self, path, keep_cells=None):
        """Erase copper cells along `path` (preserving `keep_cells` shared by other buses)."""
        keep = set(keep_cells or ())
        removed = 0
        for pt in path or ():
            c, r = int(pt[0]), int(pt[1])
            if (c, r) in keep:
                continue
            if self.in_bounds(c, r) and self.cells[r][c] in (COPPER, HEAD, TAIL):
                self.cells[r][c] = EMPTY
                self.payloads.pop((c, r), None)
                removed += 1
        return removed

    def add_probe(self, c, r, label=None):
        """Toggle a multi-channel waveform logic probe (max 3 channels) at grid `(c, r)`."""
        c, r = int(c), int(r)
        if not self.in_bounds(c, r):
            return False, None
        for idx, p in enumerate(self.probes):
            if p["cell"] == (c, r):
                self.probes.pop(idx)
                for reidx, rem in enumerate(self.probes):
                    rem["id"] = f"CH{reidx + 1}"
                return False, None

        if label is None:
            pin_lbl = None
            for t in self.tiles.values():
                if t.occupies(c, r):
                    pin_lbl = f"{t.badge}"
                    break
                for pin in t.pins:
                    if t.get_pin_terminal(pin) == (c, r):
                        pin_lbl = f"{t.badge}.{pin.get('name', 'PIN')}"
                        break
                if pin_lbl:
                    break
            label = pin_lbl or f"({c},{r})"

        if len(self.probes) >= 3:
            self.probes.pop(0)
        entry = {
            "id": f"CH{len(self.probes) + 1}",
            "cell": (c, r),
            "label": _clean_ascii(label, f"({c},{r})")[:12],
            "samples": deque(maxlen=48),
            "last_payload": None,
        }
        self.probes.append(entry)
        for reidx, rem in enumerate(self.probes):
            rem["id"] = f"CH{reidx + 1}"
        return True, entry

    def remove_probe(self, c, r):
        c, r = int(c), int(r)
        for idx, p in enumerate(self.probes):
            if p["cell"] == (c, r):
                self.probes.pop(idx)
                for reidx, rem in enumerate(self.probes):
                    rem["id"] = f"CH{reidx + 1}"
                return True
        return False

    def clear_probes(self):
        self.probes.clear()

    def inspect_cell(self, c, r):
        """Inspect cell state, attached tile/pin, and carried Electron Head payload."""
        c, r = int(c), int(r)
        if not self.in_bounds(c, r):
            return {"cell": (c, r), "state": "OOB", "payload": None, "tile": None, "pin": None, "summary": "Out of bounds"}

        state_names = {EMPTY: "EMPTY", COPPER: "COPPER", HEAD: "HEAD", TAIL: "TAIL", TILE_BODY: "TILE"}
        st_code = self.cells[r][c]
        st_name = state_names.get(st_code, "UNKNOWN")
        pl = dict(self.payloads[(c, r)]) if (c, r) in self.payloads else None
        tile = self.tile_at(c, r)
        pin_hit = None
        if tile is None:
            for t in self.tiles.values():
                for pin in t.pins:
                    if t.get_pin_terminal(pin) == (c, r):
                        pin_hit = (t, pin)
                        break
                if pin_hit:
                    break

        if tile is not None:
            val_s = tile.state.get("value", "")
            summary = f"[{tile.badge}] {tile.label}" + (f" ({val_s})" if val_s != "" else "")
        else:
            pin_tag = f" -> [{pin_hit[0].badge}].{pin_hit[1].get('name', 'PIN')}" if pin_hit else ""
            pl_tag = ""
            if pl:
                parts = []
                if "value" in pl:
                    parts.append(f"val={pl['value']}")
                if "freq_hz" in pl:
                    parts.append(f"freq={pl['freq_hz']}")
                if "state" in pl and "value" not in pl:
                    parts.append(f"state={pl['state']}")
                if parts:
                    pl_tag = " " + " ".join(parts)
            summary = f"({c},{r}) {st_name}{pin_tag}{pl_tag}"

        return {
            "cell": (c, r),
            "state": st_name,
            "payload": pl,
            "tile": tile,
            "pin": pin_hit,
            "summary": summary,
        }

    def step_until_event(self, max_ticks=64):
        """Advance discrete CA ticks until a tile input fires or a probe sees a rising edge."""
        last_fired = []
        limit = max(1, int(max_ticks))
        ticks = 0
        for _ in range(limit):
            prev_vals = [p["samples"][-1] if p["samples"] else 0 for p in self.probes]
            last_fired = self.step()
            ticks += 1
            rising = any(
                (p["samples"][-1] if p["samples"] else 0) == 1 and prev == 0
                for p, prev in zip(self.probes, prev_vals)
            )
            if last_fired or rising:
                break
        return ticks, last_fired


def build_dice_sub_circuit(sides=20):
    """
    Build the nested Wireworld+ PCB inside the `D20` composite die chip:
      Clock(2t) -> Counter(mod=sides) -> SampleHold.VAL
      PinIn(Trig) ----------------------> SampleHold.TRIG -> PinOut(Rolled)
    """
    sub = WireworldEngine(cols=13, rows=11, tick_hz=8.0)
    clk = sub.add_tile_from_preset("clock", col=1, row=8, tile_id="clk_spin", params={"period": 2}, label="Spin Clk")
    cnt = sub.add_tile_from_preset("counter", col=4, row=8, tile_id="cnt_mod", params={"step": 1, "mod": int(sides)}, label=f"1..{sides} Ring")
    cnt.state["count"] = random.randint(1, max(1, int(sides)))
    cnt.state["value"] = str(cnt.state["count"])

    p_in = sub.add_tile_from_preset("pin_in", col=1, row=6, tile_id="pin_trig", params={"pin_name": "IN"}, label="Roll Trig")
    smp = sub.add_tile_from_preset("sample", col=8, row=6, tile_id="smp_hold", label="Sample Hold")
    smp.state["held"] = cnt.state["count"]
    smp.state["value"] = str(cnt.state["count"])
    p_out = sub.add_tile_from_preset("pin_out", col=11, row=7, tile_id="pin_res", params={"pin_name": "OUT"}, label="Rolled #")

    if clk and cnt:
        sub.draw_copper_line(clk.col + clk.w, 8, cnt.col - 1, 8)
    if cnt and smp:
        sub.draw_copper_line(cnt.col + cnt.w, 8, smp.col - 1, 8)
    if p_in and smp:
        sub.draw_copper_line(p_in.col + p_in.w, 6, smp.col - 1, 6)
    if smp and p_out:
        sub.draw_copper_line(smp.col + smp.w, 7, p_out.col - 1, 7)
    return sub


def build_starter_internal_circuit(descriptor=None, nodes=None, wires=None, cols=15, rows=15):
    """
    Build a pre-wired internal Wireworld+ PCB for any module when opened & flipped.
    Uses recursive composite PCB chips (`sub_pcb`), real data/compute tiles
    (`rng`, `counter`, `sample`, `math_op`, `display`, `py_chip`), and AST analysis.
    """
    eng = WireworldEngine(cols=cols, rows=rows, tick_hz=8.0)
    mod_id = (getattr(descriptor, "id", "") or "").lower()
    mod_name = _clean_ascii(getattr(descriptor, "name", "Tool"), "Tool")

    # 1. Polyhedral Dice: [Deck IN] + [Roll D20] -> [D20 Sub-PCB] -> [Roll Display] + [Buzz 30ms] + [Deck OUT]
    if "dice" in mod_id:
        p_in = eng.add_tile_from_preset("pin_in", col=1, row=11, tile_id="deck_in", label="Deck IN")
        btn = eng.add_tile_from_preset("button", col=1, row=8, tile_id="btn_roll", label="Roll D20")
        d20_sub = build_dice_sub_circuit(sides=20)
        d20 = eng.add_tile_from_preset(
            "sub_pcb",
            col=5,
            row=8,
            tile_id="die_d20",
            params={"sides": 20},
            label="Poly Die",
            sub_engine=d20_sub,
        )
        d20.state["value"] = "d20"
        dsp = eng.add_tile_from_preset("display", col=11, row=11, tile_id="dsp_roll", params={"prefix": "Roll: "}, label="Roll: -")
        p_out = eng.add_tile_from_preset("pin_out", col=12, row=8, tile_id="deck_out", label="Deck OUT")
        hap = eng.add_tile_from_preset("act_haptic", col=11, row=4, tile_id="out_hap", params={"ms": 30}, label="Buzz 30ms")

        if btn and d20:
            eng.draw_copper_line(btn.col + btn.w, 8, d20.col - 1, 8)
        if p_in and d20:
            eng.draw_orthogonal_trace(p_in.col + p_in.w, 11, d20.col - 1, 8, horiz_first=True)
        if d20 and p_out:
            eng.draw_copper_line(d20.col + d20.w, 8, p_out.col - 1, 8)
        if d20 and dsp:
            eng.draw_orthogonal_trace(8, 8, dsp.col - 1, 11, horiz_first=False)
        if d20 and hap:
            eng.draw_orthogonal_trace(8, 8, hap.col - 1, 4, horiz_first=False)
        return eng



    # 2. Precision Stopwatch: [Start/Stop] -> [Tick Clock] -> [Counter] -> [00:00 Display], plus [Reset] -> Counter.RST
    if "stopwatch" in mod_id:
        sw = eng.add_tile_from_preset("switch", col=1, row=11, tile_id="sw_run", label="Start/Stop")
        clk = eng.add_tile_from_preset("clock", col=4, row=11, tile_id="clk_sec", params={"period": 6}, label="Tick")
        clk.state["active"] = False
        clk.state["value"] = "STOP"
        cnt = eng.add_tile_from_preset("counter", col=8, row=11, tile_id="cnt_sec", params={"step": 1, "mod": 0}, label="Seconds")
        dsp = eng.add_tile_from_preset("display", col=11, row=6, tile_id="dsp_time", params={"prefix": "t="}, label="00:00.00")
        btn_rst = eng.add_tile_from_preset("button", col=1, row=6, tile_id="btn_reset", label="Reset")

        if sw and clk:
            eng.draw_copper_line(sw.col + sw.w, 11, clk.col - 1, 11)
        if clk and cnt:
            eng.draw_copper_line(clk.col + clk.w, 11, cnt.col - 1, 11)
        if cnt and dsp:
            eng.draw_orthogonal_trace(cnt.col + cnt.w, 11, dsp.col - 1, 6, horiz_first=True)
        if btn_rst and cnt:
            rst_c, rst_r = cnt.get_pin_terminal(cnt.find_pin("RST"))
            eng.draw_copper_line(btn_rst.col + btn_rst.w, 6, 5, 6)
            eng.draw_copper_line(5, 6, 5, rst_r)
            eng.draw_copper_line(5, rst_r, rst_c, rst_r)
        return eng



    # 3. Spirit Level: [Tilt IMU] -> splits to [Pitch Display] and [<1 Level] -> [Lock Buzz]
    if "level" in mod_id:
        imu = eng.add_tile_from_preset("sensor_tilt", col=1, row=8, tile_id="sns_imu", params={"period": 8})
        dsp = eng.add_tile_from_preset("display", col=11, row=11, tile_id="dsp_pitch", params={"prefix": "Tilt: "}, label="Pitch")
        thr = eng.add_tile_from_preset("threshold", col=6, row=5, tile_id="if_level", params={"op": "<", "threshold": 1.0}, label="Level <1")
        hap = eng.add_tile_from_preset("act_haptic", col=11, row=5, tile_id="out_hap", params={"ms": 25}, label="Lock Buzz")

        if imu and dsp:
            eng.draw_orthogonal_trace(imu.col + imu.w, 8, dsp.col - 1, 11, horiz_first=False)
        if imu and thr:
            eng.draw_orthogonal_trace(imu.col + imu.w, 8, thr.col - 1, 5, horiz_first=False)
        if thr and hap:
            eng.draw_copper_line(thr.col + thr.w, 5, hap.col - 1, 5)
        return eng



    # 4. Digital Compass: [Compass] -> splits to [Heading Display] and [<15 North] -> [North LED]
    if "compass" in mod_id:
        cmp_t = eng.add_tile_from_preset("sensor_compass", col=1, row=8, tile_id="sns_cmp", params={"period": 8})
        dsp = eng.add_tile_from_preset("display", col=11, row=11, tile_id="dsp_hdg", params={"prefix": "H:"}, label="Heading")
        thr = eng.add_tile_from_preset("threshold", col=6, row=5, tile_id="if_north", params={"op": "<", "threshold": 15.0}, label="North <15")
        led = eng.add_tile_from_preset("act_led", col=11, row=5, tile_id="out_led", label="North LED")

        if cmp_t and dsp:
            eng.draw_orthogonal_trace(cmp_t.col + cmp_t.w, 8, dsp.col - 1, 11, horiz_first=False)
        if cmp_t and thr:
            eng.draw_orthogonal_trace(cmp_t.col + cmp_t.w, 8, thr.col - 1, 5, horiz_first=False)
        if thr and led:
            eng.draw_copper_line(thr.col + thr.w, 5, led.col - 1, 5)
        return eng



    # 5. Flagship Hardware Sensors / Torch / Metronome
    if "flashlight" in mod_id or "torch" in mod_id:
        sw = eng.add_tile_from_preset("switch", col=1, row=10, tile_id="sw_main", label="Power Key")
        clk = eng.add_tile_from_preset("clock", col=1, row=5, tile_id="clk_strobe", params={"period": 6}, label="Strobe Clk")
        clk.state["active"] = False
        clk.state["value"] = "STOP"
        torch = eng.add_tile_from_preset("act_torch", col=7, row=9, tile_id="out_torch", label="LED Torch")
        led = eng.add_tile_from_preset("act_led", col=11, row=9, tile_id="out_led", label="Status LED")
        if sw and torch:
            eng.draw_orthogonal_trace(sw.col + sw.w, sw.row, torch.col - 1, torch.row)
        if clk and torch:
            eng.draw_orthogonal_trace(clk.col + clk.w, clk.row, torch.col - 1, torch.row)
        if torch and led:
            eng.draw_orthogonal_trace(torch.col + torch.w, torch.row, led.col - 1, led.row)
        return eng



    if "lux" in mod_id:
        lux = eng.add_tile_from_preset("sensor_lux", col=1, row=9, tile_id="sns_lux", params={"period": 8})
        thr = eng.add_tile_from_preset("threshold", col=6, row=9, tile_id="if_dark", params={"op": "<", "threshold": 120.0})
        led = eng.add_tile_from_preset("act_led", col=11, row=9, tile_id="out_led", label="Dark Alert")
        if lux and thr:
            eng.draw_orthogonal_trace(lux.col + lux.w, lux.row, thr.col - 1, thr.row)
        if thr and led:
            eng.draw_orthogonal_trace(thr.col + thr.w, thr.row, led.col - 1, led.row)
        return eng



    if "metronome" in mod_id:
        clk = eng.add_tile_from_preset("clock", col=1, row=9, tile_id="clk_beat", params={"period": 4}, label="120 BPM")
        hap = eng.add_tile_from_preset("act_haptic", col=6, row=9, tile_id="out_hap", params={"ms": 25}, label="Beat Buzz")
        led = eng.add_tile_from_preset("act_led", col=11, row=9, tile_id="out_led", label="Beat LED")
        if clk and hap:
            eng.draw_orthogonal_trace(clk.col + clk.w, clk.row, hap.col - 1, hap.row)
        if hap and led:
            eng.draw_orthogonal_trace(hap.col + hap.w, hap.row, led.col - 1, led.row)
        return eng



    # 6. Generic AST-to-PCB Mapper (real RNG, Counter, PY compute chips & Displays)
    in_specs = []
    mid_specs = []
    out_specs = []
    for n in (nodes or []):
        nk = (n.get("kind") or "").lower()
        nscript = n.get("script") or ""
        nlow = nscript.lower()
        lbl = n.get("label", "Node")

        if nk == "ticker":
            in_specs.append(("clock", lbl, {"period": max(2, int(round(float(n.get("interval", 1.0)) * 4)))}))
        elif nk == "toggle":
            in_specs.append(("switch", lbl, {}))
        elif nk in ("button", "input", "slider"):
            in_specs.append(("button", lbl, {}))
        elif nk == "condition":
            mid_specs.append(("threshold", lbl, {}))
        elif nk == "logic_gate":
            m_rng = re.search(r"random\.randint\(\s*(\d+)\s*,\s*(\d+)\s*\)", nscript)
            if m_rng:
                lo, hi = int(m_rng.group(1)), int(m_rng.group(2))
                mid_specs.append(("rng", lbl, {"min": lo, "sides": hi}))
            elif "+=" in nscript or "count" in nlow or "score" in nlow or "elapsed" in nlow:
                mid_specs.append(("counter", lbl, {"step": 1, "mod": 0}))
            elif "llmrouter" in nlow:
                mid_specs.append(("act_ai", lbl, {}))
            else:
                fn_short = _short_badge(lbl, "PY")
                mid_specs.append(("py_chip", lbl, {"fn_name": fn_short, "script": "out = value"}))
            if "vibrate" in nlow:
                out_specs.append(("act_haptic", "Haptic", {"ms": 30}))
            if "set_torch" in nlow or "torch" in nlow:
                out_specs.append(("act_torch", "Torch", {}))
        elif "vibrate" in nlow:
            out_specs.append(("act_haptic", lbl, {"ms": 30}))
        elif "torch" in nlow:
            out_specs.append(("act_torch", lbl, {}))
        elif nk in ("llm",) or "llmrouter" in nlow:
            mid_specs.append(("act_ai", lbl, {}))
        elif nk in ("label", "gauge"):
            out_specs.append(("display", lbl, {}))

    if not in_specs:
        in_specs = [("button", f"{_short_badge(mod_name)} Btn", {})]
    if not mid_specs:
        mid_specs = [("py_chip", _short_badge(mod_name, "FN"), {"fn_name": _short_badge(mod_name, "PY"), "script": "out = value"})]
    if not out_specs:
        out_specs = [("display", f"{_short_badge(mod_name)} Out", {})]

    in_tiles = []
    for idx, (k, lbl, prms) in enumerate(in_specs[:2]):
        r = 10 - idx * 4
        t = eng.add_tile_from_preset(k, col=1, row=r, tile_id=f"in_{idx+1}", params=prms, label=lbl)
        if t:
            in_tiles.append(t)

    mid_tiles = []
    for idx, (k, lbl, prms) in enumerate(mid_specs[:2]):
        r = 10 - idx * 5
        t = eng.add_tile_from_preset(k, col=6, row=r, tile_id=f"mid_{idx+1}", params=prms, label=lbl)
        if t:
            mid_tiles.append(t)

    out_tiles = []
    for idx, (k, lbl, prms) in enumerate(out_specs[:2]):
        r = 10 - idx * 5
        t = eng.add_tile_from_preset(k, col=11, row=r, tile_id=f"out_{idx+1}", params=prms, label=lbl)
        if t:
            out_tiles.append(t)

    for idx, src in enumerate(in_tiles):
        dst = mid_tiles[idx % len(mid_tiles)] if mid_tiles else (out_tiles[0] if out_tiles else None)
        if dst:
            eng.draw_orthogonal_trace(src.col + src.w, src.row, dst.col - 1, dst.row)

    for idx, dst in enumerate(out_tiles):
        src = mid_tiles[idx % len(mid_tiles)] if mid_tiles else (in_tiles[0] if in_tiles else None)
        if src:
            eng.draw_orthogonal_trace(src.col + src.w, src.row, dst.col - 1, dst.row, horiz_first=False)

    return eng


def compile_circuit_to_module_code(engine, title="Circuit App"):
    """
    Compile any recursive WireworldEngine circuit into a standalone runnable
    OpenHubModule Python file with live digital readouts, tactile controls,
    and Fractal Deck PCB hooks.
    """
    safe_title = _clean_ascii(title, "Circuit App")
    circuit_json = json.dumps(engine.to_dict(), indent=2)

    code = f'''"""
OpenHub Compiled Wireworld+ Circuit Module: {safe_title}
Auto-generated from tactile PCB editor. Runs live recursive copper CA
propagation with digital readouts, tactile controls, and Deck PCB hooks.
"""
import json
from kivy.clock import Clock
from kivy.graphics import Color, RoundedRectangle
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label

from core.wireworld import HEAD, COPPER, TAIL, WireworldEngine

CIRCUIT_SPEC = json.loads({circuit_json!r})


class OpenHubModule(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(orientation="vertical", padding=dp(12), spacing=dp(8), **kwargs)
        self.host = None
        self._tick_ev = None
        self.engine = WireworldEngine.from_dict(
            CIRCUIT_SPEC,
            on_tile_signal=self._on_pcb_tile_signal,
            hardware_getter=lambda: getattr(self.host, "hardware", None) if self.host else None,
        )

        with self.canvas.before:
            Color(0.05, 0.07, 0.10, 1.0)
            self._bg = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(14)])
        self.bind(pos=self._sync_bg, size=self._sync_bg)

        hdr = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(34), spacing=dp(8))
        self.lbl_title = Label(
            text={safe_title!r},
            font_size="16sp",
            bold=True,
            color=(0.10, 0.92, 0.96, 1.0),
            halign="left",
            valign="middle",
        )
        self.lbl_title.bind(size=self.lbl_title.setter("text_size"))
        hdr.add_widget(self.lbl_title)

        self.lbl_stats = Label(
            text="CA 0t",
            font_size="11sp",
            color=(0.70, 0.86, 0.80, 1.0),
            size_hint_x=None,
            width=dp(120),
            halign="right",
            valign="middle",
        )
        self.lbl_stats.bind(size=self.lbl_stats.setter("text_size"))
        hdr.add_widget(self.lbl_stats)
        self.add_widget(hdr)

        # Digital readout banners for `display` ICs
        self.dsp_labels = {{}}
        for tile in self.engine.tiles.values():
            if tile.kind == "display":
                pref = tile.params.get("prefix", "")
                lbl = Label(
                    text=f"{{pref}}{{tile.state.get('value', '--')}}",
                    font_size="24sp",
                    bold=True,
                    color=(1.0, 0.86, 0.30, 1.0),
                    size_hint_y=None,
                    height=dp(48),
                    halign="center",
                    valign="middle",
                )
                lbl.bind(size=lbl.setter("text_size"))
                self.dsp_labels[tile.tile_id] = lbl
                self.add_widget(lbl)

        self.grid = GridLayout(cols=2, spacing=dp(8), size_hint_y=1)
        self.tile_buttons = {{}}
        for tile in self.engine.tiles.values():
            if tile.kind in ("pin_in", "pin_out", "display"):
                continue
            btn = Button(
                text=f"[{{tile.badge}}] {{tile.label}}\\n{{tile.state.get('value', '')}}",
                font_size="12sp",
                bold=True,
                background_normal="",
                background_color=self._btn_bg(tile),
                color=(0.95, 0.98, 1.0, 1.0),
                always_release=True,
            )
            btn.bind(on_release=lambda _x, tid=tile.tile_id: self._on_tile_press(tid))
            self.tile_buttons[tile.tile_id] = btn
            self.grid.add_widget(btn)
        if not self.tile_buttons:
            self.grid.add_widget(Label(text="Copper Wireworld Circuit Active", color=(0.7, 0.9, 0.8, 1)))
        self.add_widget(self.grid)

        self.lbl_log = Label(
            text="Tap any keycap to inject electron pulse into copper circuit.",
            font_size="11sp",
            color=(0.68, 0.82, 0.88, 1.0),
            size_hint_y=None,
            height=dp(24),
            halign="left",
            valign="middle",
        )
        self.lbl_log.bind(size=self.lbl_log.setter("text_size"))
        self.add_widget(self.lbl_log)

    def _sync_bg(self, *_a):
        self._bg.pos = self.pos
        self._bg.size = self.size

    def _btn_bg(self, tile):
        c = tile.color
        scale = 0.55 if tile.state.get("active") else 0.22
        return (c[0] * scale, c[1] * scale, c[2] * scale, 1.0)

    def _on_tile_press(self, tile_id):
        self.engine.trigger_tile(tile_id)
        self.engine.step()
        self._refresh_ui()

    def _on_pcb_tile_signal(self, tile, pin_name, payload):
        self.lbl_log.text = f"{{tile.label}} <- {{pin_name}}: {{payload.get('value', 'PULSE')}}"

    def _refresh_ui(self):
        self.lbl_stats.text = f"t={{self.engine.tick_count}}  H={{self.engine.count_heads()}}"
        for tid, lbl in self.dsp_labels.items():
            tile = self.engine.tiles.get(tid)
            if tile:
                pref = tile.params.get("prefix", "")
                lbl.text = f"{{pref}}{{tile.state.get('value', '--')}}"
        for tid, btn in self.tile_buttons.items():
            tile = self.engine.tiles.get(tid)
            if tile:
                btn.background_color = self._btn_bg(tile)
                btn.text = f"[{{tile.badge}}] {{tile.label}}\\n{{tile.state.get('value', '')}}"

    def _step_ca(self, _dt):
        if self.engine.running:
            self.engine.step()
            self._refresh_ui()

    def on_load(self, host_api):
        self.host = host_api

    def on_resume(self):
        if self._tick_ev is None:
            interval = 1.0 / max(1.0, self.engine.tick_hz)
            self._tick_ev = Clock.schedule_interval(self._step_ca, interval)

    def on_pause(self):
        if self._tick_ev is not None:
            self._tick_ev.cancel()
            self._tick_ev = None

    def on_pcb_signal(self, pin_name, payload):
        """Fractal hook called by DeckCircuitController when an electron hits this app IC."""
        pin_ins = [t for t in self.engine.tiles.values() if t.kind == "pin_in"]
        if pin_ins:
            for pt in pin_ins:
                self.engine.queue_emission(pt.tile_id, "OUT", payload or {{"value": 1}})
        else:
            for tile in self.engine.tiles.values():
                if tile.kind in ("button", "switch", "sub_pcb", "rng", "counter", "act_torch", "act_led"):
                    self.engine.trigger_tile(tile.tile_id, payload=payload)
                    break
        self.engine.step()
        self._refresh_ui()

    def get_pcb_state(self):
        return {{
            "tick": self.engine.tick_count,
            "heads": self.engine.count_heads(),
        }}
'''
    return textwrap.dedent(code)
