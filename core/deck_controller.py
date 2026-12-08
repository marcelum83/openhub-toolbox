"""
OpenHub Whole-Deck Tactile Switchboard & Wireworld+ Circuit Controller.

Bridges the Front Tactile Keycap Matrix (`TactileTileWidget`), `HardwareBridge`,
and the Back-Side `WireworldEngine` PCB where every pinned app sits as a live
2x2 IC chip with IN/OUT/AUX copper terminal pads.
"""
import json
import os
import random

from kivy.clock import Clock

from core.module_manager import is_pcb_circuit_file
from core.wireworld import (
    CircuitTile,
    WireworldEngine,
    _clean_ascii,
    _short_badge,
    infer_chip_pins_and_size,
)
from ui.themes import ColorSystem

# 4x4 pinned app slot coordinates on a 21x23 Wireworld PCB grid (top-to-bottom)
DECK_SLOT_COLS = (1, 6, 11, 16)
DECK_SLOT_ROWS = (19, 14, 9, 4)

METER_MODULES = {
    "lux_meter", "compass", "spirit_level", "decibel_meter", "pitch_tuner",
    "pulse_counter", "loop_counter", "binary_counter", "signal_display", "delay_loop",
    "step_sequencer", "lux_sensor", "tilt_imu", "mic_peak",
    "adder_2bit", "shift_register", "signal_scope", "math_scale",
}
PAD_MODULES = {
    "dice_roller", "reaction", "stopwatch", "cellular_automata", "bouncing_ball", "monster_battle",
    "pulse_key", "copper_diode", "xor_gate", "and_gate",
    "half_adder", "poly_die", "tone_synth", "full_adder",
}

DECK_SCENES = [
    {"id": "starter", "name": "Starter Bus (Loop->CNT + Key->BIN4)", "short": "Starter", "builtin": True},
    {
        "id": "d20_low_alert",
        "name": "D20 < 10 Alert (Clock -> D20 -> If<10 -> Tone)",
        "short": "D20<10",
        "builtin": True,
        "pinned_apps": [
            "pulse_clock",
            "poly_die",
            "if_gate",
            "tone_synth",
            "signal_display",
            "haptic_led",
            "copper_loop",
            "pulse_counter",
            "pulse_key",
            "toggle_latch",
            "binary_counter",
            "step_sequencer",
        ],
    },
    {
        "id": "random_synth",
        "name": "Random Synth (D20 -> Math -> Tone FREQ + Loop -> TRIG)",
        "short": "Rnd Synth",
        "builtin": True,
        "pinned_apps": [
            "pulse_clock",
            "poly_die",
            "math_scale",
            "tone_synth",
            "signal_display",
            "if_gate",
            "copper_loop",
            "haptic_led",
            "pulse_key",
            "toggle_latch",
            "binary_counter",
            "step_sequencer",
        ],
    },
    {"id": "synth_jam", "name": "Synth Jam (4-Step Seq -> Tone Synth)", "short": "Synth Jam", "builtin": True},
    {"id": "binary_lab", "name": "Binary Lab (Loop -> BIN4 -> Torch)", "short": "Binary Lab", "builtin": True},
    {"id": "clap_torch", "name": "Clap Reflex (Mic/Key -> Latch -> Torch)", "short": "Clap", "builtin": True},
    {"id": "pure_wireworld", "name": "Pure Copper Clock + Diode", "short": "Pure WW", "builtin": True},
    {
        "id": "blank_board",
        "name": "Blank Board (Empty Canvas)",
        "short": "Blank",
        "builtin": True,
        "pinned_apps": [],
    },
    {"id": "clear_wires", "name": "Clear Copper Traces (Keep Chips)", "short": "Unwired", "builtin": True},
]
DECK_BOARDS = DECK_SCENES


def _tile_archetype(mod_id, desc=None):
    explicit = getattr(desc, "archetype", None) if desc is not None else None
    if explicit in ("switch", "meter", "pad"):
        return explicit
    if mod_id in METER_MODULES:
        return "meter"
    if mod_id in PAD_MODULES:
        return "pad"
    return "switch"


class DeckCircuitController:
    """Manages persistent Whole-Deck Wireworld+ PCB and live front-tile state."""

    def __init__(self, root_dir, hardware_bridge=None, on_state_change=None, on_sync_layout=None):
        self.root_dir = os.path.abspath(root_dir)
        self.data_dir = os.path.join(self.root_dir, "data")
        os.makedirs(self.data_dir, exist_ok=True)
        self.circuit_file = os.path.join(self.data_dir, "deck_circuit.json")
        self.scenes_file = os.path.join(self.data_dir, "deck_scenes.json")

        self.hardware = hardware_bridge
        self.on_state_change = on_state_change
        self.on_sync_layout = on_sync_layout
        self.tile_states = {}  # mod_id -> {active, readout, in_flash, out_flash, undo_prev}
        self._last_undo = {}   # mod_id -> previous state snapshot
        self._clock_ev = None
        self._save_ev = None
        self._needs_starter = False
        self.active_board_name = "Starter"

        self.engine = self._load_or_init_engine()
        try:
            from core.pin_bus import get_pin_bus
            get_pin_bus().register_pcb_listener(self._on_python_pin_output)
        except Exception:
            pass

    def _on_python_pin_output(self, mod_id, pin_name, value=1):
        """Receive an opt-in `host.emit_pin(...)` pulse from a Python module and emit on the PCB."""
        tid = f"app:{mod_id}"
        tile = self.engine.tiles.get(tid)
        if tile is None:
            return
        st = self._ensure_tile_state(mod_id)
        st["active"] = bool(value)
        st["readout"] = f"{pin_name}:{value}"[:10]
        st["out_flash"] = True
        tile.state["active"] = bool(value)
        tile.state["value"] = st["readout"]
        out_pin_name = "OUT"
        out_pins = [
            p.get("name") for p in getattr(tile, "pins", ())
            if isinstance(p, dict) and p.get("dir") == "out" and p.get("name")
        ]
        if out_pins:
            short_req = str(pin_name or "")[:6].lower()
            matched = next((pn for pn in out_pins if pn.lower() == short_req), None)
            out_pin_name = matched or out_pins[0]
        self.engine.queue_emission(tid, out_pin_name, {"pin": pin_name, "value": value, "source": mod_id})
        self._notify_state(mod_id)

    def _load_or_init_engine(self):
        if os.path.exists(self.circuit_file):
            try:
                with open(self.circuit_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and "cols" in data and "rows" in data:
                    self.active_board_name = str(data.get("board_name") or "Starter")
                    eng = WireworldEngine.from_dict(
                        data,
                        on_tile_signal=self._on_engine_tile_signal,
                        hardware_getter=lambda: self.hardware,
                    )
                    return eng
            except Exception as exc:
                print(f"[DeckCircuitController] Error loading deck_circuit.json: {exc}")

        self._needs_starter = True
        return WireworldEngine(
            cols=21,
            rows=23,
            tick_hz=8.0,
            on_tile_signal=self._on_engine_tile_signal,
            hardware_getter=lambda: self.hardware,
        )

    def _slot_coords_for_index(self, idx):
        col = DECK_SLOT_COLS[idx % len(DECK_SLOT_COLS)]
        row_idx = idx // len(DECK_SLOT_COLS)
        if row_idx < len(DECK_SLOT_ROWS):
            row = DECK_SLOT_ROWS[row_idx]
        else:
            row = max(1, 4 - (row_idx - 3) * 3)
        return col, row

    def _ensure_tile_state(self, mod_id, desc=None):
        if mod_id not in self.tile_states:
            active = False
            archetype = _tile_archetype(mod_id, desc=desc)
            readout = "OFF" if archetype == "switch" else "READY"
            level = 0.0
            if mod_id == "flashlight" and self.hardware:
                try:
                    active = bool(self.hardware.is_torch_active())
                    readout = "ON" if active else "OFF"
                    level = 1.0 if active else 0.0
                except Exception:
                    pass
            elif mod_id == "lux_meter":
                readout = "350 lx"
                level = 0.35
            elif mod_id == "decibel_meter":
                readout = "35 dB"
                level = 0.35
            elif mod_id == "compass":
                readout = "0deg"
                level = 0.0
            elif mod_id == "spirit_level":
                readout = "+0/+0"
                level = 0.5
            elif mod_id == "pitch_tuner":
                readout = "440 Hz"
                level = 0.5
            elif mod_id == "dice_roller":
                readout = "d20"
                level = 0.0
            elif mod_id == "metronome":
                readout = "OFF"
                level = 0.0
            self.tile_states[mod_id] = {
                "active": active,
                "readout": readout,
                "archetype": archetype,
                "level": level,
                "in_flash": False,
                "out_flash": False,
                "trace": [0] * 16 if mod_id == "signal_scope" else [],
            }
        elif desc is not None and getattr(desc, "archetype", None) in ("switch", "meter", "pad"):
            self.tile_states[mod_id]["archetype"] = desc.archetype
        return self.tile_states[mod_id]

    def get_tile_visual_state(self, mod_id):
        return dict(self._ensure_tile_state(mod_id))

    def _notify_state(self, mod_id):
        if callable(self.on_state_change):
            try:
                self.on_state_change(mod_id, self.get_tile_visual_state(mod_id))
            except Exception as exc:
                print(f"[DeckCircuitController] Listener error: {exc}")

    def _load_pcb_dict_for_descriptor(self, desc):
        entry = getattr(desc, "entrypoint", "")
        if not is_pcb_circuit_file(entry):
            return None
        try:
            with open(entry, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def sync_pinned_apps(self, descriptors):
        """
        Synchronize pinned Home Screen modules with locked IC chips on the
        Whole-Deck Wireworld PCB without clobbering user-drawn copper traces.
        """
        descs = list(descriptors or [])
        wanted_ids = {f"app:{d.id}": d for d in descs}

        # Remove app ICs that were unpinned
        for tid in list(self.engine.tiles.keys()):
            tile = self.engine.tiles[tid]
            if tile.kind == "module" and tid.startswith("app:") and tid not in wanted_ids:
                self.engine.remove_tile(tid, force=True)

        # Preserve already-placed app ICs; place missing ones into free grid slots
        for idx, desc in enumerate(descs):
            tid = f"app:{desc.id}"
            st = self._ensure_tile_state(desc.id, desc=desc)
            meta = ColorSystem.get_icon_meta(desc.id, desc.category, desc.is_scratch)
            pcb_dict = self._load_pcb_dict_for_descriptor(desc)

            if tid in self.engine.tiles:
                t = self.engine.tiles[tid]
                t.label = _clean_ascii(desc.name, desc.id)
                t.badge = getattr(desc, "badge", None) or _short_badge(meta.get("badge", desc.id))
                col_raw = getattr(desc, "color", None) or meta.get("border", (0.02, 0.71, 0.83, 1.0))
                t.color = tuple(col_raw[:4])
                t.locked = True
                if pcb_dict is not None:
                    legacy_poly_die = (
                        desc.id == "poly_die"
                        and t.sub_engine is not None
                        and "cnt_d20" in t.sub_engine.tiles
                        and "smp_hold" in t.sub_engine.tiles
                        and "rng_d20" not in t.sub_engine.tiles
                    )
                    legacy_tone_synth = (
                        desc.id == "tone_synth"
                        and t.sub_engine is not None
                        and "pin_freq" not in t.sub_engine.tiles
                    )
                    saved_tone_params = None
                    if legacy_tone_synth:
                        old_hw = t.sub_engine.tiles.get("hw_tone")
                        if old_hw is not None:
                            saved_tone_params = {
                                k: old_hw.params[k]
                                for k in ("freq_hz", "ms", "scale")
                                if k in old_hw.params
                            }
                    if t.sub_engine is None or legacy_poly_die or legacy_tone_synth:
                        t.sub_engine = WireworldEngine.from_dict(
                            pcb_dict,
                            hardware_getter=lambda: self.hardware,
                        )
                    if legacy_tone_synth:
                        if saved_tone_params and "hw_tone" in t.sub_engine.tiles:
                            t.sub_engine.tiles["hw_tone"].params.update(saved_tone_params)
                        _w, _h, new_pins = infer_chip_pins_and_size(pcb_dict)
                        if t.h == 2 and all(p.get("offset", 0) <= 1 for p in new_pins):
                            t.pins = new_pins
                        elif t.h >= 3:
                            t.pins = new_pins
                    self.engine._sync_composite_tile_state(t)
                    st["active"] = bool(t.state.get("active", False))
                    st["readout"] = str(t.state.get("value", st["readout"]))
                    st["level"] = float(t.state.get("level", st["level"]))
                    if legacy_poly_die or legacy_tone_synth:
                        self.save_debounced()
                continue

            col, row = self._slot_coords_for_index(idx)
            placed = False
            candidates = [(col, row)]
            for s_idx in range(16):
                candidates.append(self._slot_coords_for_index(s_idx))

            for cand_c, cand_r in candidates:
                if pcb_dict is not None:
                    tile = self.engine.create_tile_from_circuit_dict(
                        pcb_dict,
                        col=cand_c,
                        row=cand_r,
                        tile_id=tid,
                        label=desc.name,
                        badge=getattr(desc, "badge", None) or meta.get("badge", _short_badge(desc.id)),
                        color=getattr(desc, "color", None) or meta.get("border", (0.02, 0.71, 0.83, 1.0)),
                        module_id=desc.id,
                        locked=True,
                        kind="module",
                    )
                    if tile is not None:
                        st["active"] = bool(tile.state.get("active", False))
                        st["readout"] = str(tile.state.get("value", st["readout"]))
                        st["level"] = float(tile.state.get("level", st["level"]))
                        placed = True
                        break
                else:
                    tile = CircuitTile(
                        tile_id=tid,
                        kind="module",
                        label=desc.name,
                        badge=meta.get("badge", _short_badge(desc.id)),
                        col=cand_c,
                        row=cand_r,
                        w=2,
                        h=2,
                        color=meta.get("border", (0.02, 0.71, 0.83, 1.0)),
                        pins=[
                            {"name": "IN", "side": "W", "offset": 0, "dir": "in"},
                            {"name": "OUT", "side": "E", "offset": 0, "dir": "out"},
                            {"name": "AUX", "side": "N", "offset": 0, "dir": "out"},
                        ],
                        params={"module_id": desc.id},
                        state={"active": st["active"], "value": st["readout"]},
                        locked=True,
                    )
                    if self.engine.add_tile(tile):
                        placed = True
                        break
            if not placed:
                pass

        if self._needs_starter:
            self._needs_starter = False
            self.apply_preset("starter", keep_existing=True)

    def reload_module_tile_circuit(self, mod_id, new_engine):
        """Hot-reload a Deck module tile's live `sub_engine` after editing inside WidgetCardOverlay."""
        tid = f"app:{mod_id}"
        tile = self.engine.tiles.get(tid)
        if not tile:
            return False
        c_dict = new_engine.to_dict()
        tile.sub_engine = WireworldEngine.from_dict(c_dict, hardware_getter=lambda: self.hardware)
        _w, _h, pins = infer_chip_pins_and_size(c_dict)
        if tile.h == 2 and all(p.get("offset", 0) <= 1 for p in pins):
            tile.pins = pins
        elif tile.h >= 3:
            tile.pins = pins
        self.engine._sync_composite_tile_state(tile)
        st = self._ensure_tile_state(mod_id)
        st["active"] = bool(tile.state.get("active", False))
        st["readout"] = str(tile.state.get("value", st["readout"]))
        st["level"] = float(tile.state.get("level", st["level"]))
        self._notify_state(mod_id)
        self.save_debounced()
        return True

    def _wire_tile_pins(self, src_id, src_pin, dst_id, dst_pin, horiz_first=True):
        src_t = self.engine.tiles.get(src_id)
        dst_t = self.engine.tiles.get(dst_id)
        if not src_t or not dst_t:
            return False
        sp = src_t.find_pin(src_pin) or src_t.find_pin("OUT")
        dp = dst_t.find_pin(dst_pin) or dst_t.find_pin("IN")
        if not sp or not dp:
            return False
        sc, sr = src_t.get_pin_terminal(sp)
        dc, dr = dst_t.get_pin_terminal(dp)
        self.engine.draw_orthogonal_trace(sc, sr, dc, dr, horiz_first=horiz_first)
        return True

    def patch_modules(self, src_mod_id, dst_mod_id, dst_pin="IN"):
        """
        Toggle a live copper trace bus between `src_mod_id` OUT and `dst_mod_id` `dst_pin`
        using obstacle-avoiding routing, full undo support, and fan-out preservation.
        """
        if not src_mod_id or not dst_mod_id or src_mod_id == dst_mod_id:
            return False, "Select two distinct tiles to patch."

        src_t = self.engine.tiles.get(f"app:{src_mod_id}")
        dst_t = self.engine.tiles.get(f"app:{dst_mod_id}")
        if not src_t or not dst_t:
            return False, "Missing source or destination module IC."

        sp = src_t.find_pin("OUT") or next((p for p in src_t.pins if p.get("dir") in ("out", "io")), None)
        dp = dst_t.find_pin(dst_pin) or dst_t.find_pin("IN") or next((p for p in dst_t.pins if p.get("dir") in ("in", "io")), None)
        if not sp or not dp:
            return False, "Selected chips lack OUT/IN pins."

        target_pin = dp.get("name", "IN")
        buses = self.engine.trace_module_buses()
        existing = next(
            (b for b in buses if b["src"] == src_mod_id and b["dst"] == dst_mod_id and b.get("dst_pin", "IN") == target_pin),
            None,
        )
        pin_suffix = f".{target_pin}" if target_pin != "IN" else ""
        if existing is not None:
            self.engine.push_undo()
            keep_cells = set()
            for b in buses:
                if b["src"] == src_mod_id and b["dst"] == dst_mod_id and b.get("dst_pin", "IN") == target_pin:
                    continue
                keep_cells.update(b["path"])
            self.engine.erase_bus_path(existing["path"], keep_cells=keep_cells)
            self.save_debounced()
            self._notify_state(src_mod_id)
            self._notify_state(dst_mod_id)
            return True, f"Unpatched {src_t.label} -x- {dst_t.label}{pin_suffix}"

        sc, sr = src_t.get_pin_terminal(sp)
        dc, dr = dst_t.get_pin_terminal(dp)
        self.engine.push_undo()
        path = self.engine.route_copper_trace(sc, sr, dc, dr, avoid_existing=True)
        if not path:
            self.engine.draw_orthogonal_trace(sc, sr, dc, dr, horiz_first=True)
            post_buses = self.engine.trace_module_buses()
            if not any(
                b["src"] == src_mod_id and b["dst"] == dst_mod_id and b.get("dst_pin", "IN") == target_pin
                for b in post_buses
            ):
                self.engine.undo()
                return False, f"No clear lane from {src_t.label} to {dst_t.label}{pin_suffix}"

        self.save_debounced()
        self._notify_state(src_mod_id)
        self._notify_state(dst_mod_id)
        return True, f"Patched {src_t.label} -> {dst_t.label}{pin_suffix}"

    def _patch_pair(self, src_mod_id, dst_mod_id, dst_pin="IN"):
        """Route a clean obstacle-avoiding copper trace between two pinned modules without pushing undo."""
        src_t = self.engine.tiles.get(f"app:{src_mod_id}")
        dst_t = self.engine.tiles.get(f"app:{dst_mod_id}")
        if not src_t or not dst_t or src_t is dst_t:
            return False
        sp = src_t.find_pin("OUT") or next((p for p in src_t.pins if p.get("dir") in ("out", "io")), None)
        dp = dst_t.find_pin(dst_pin) or dst_t.find_pin("IN") or next((p for p in dst_t.pins if p.get("dir") in ("in", "io")), None)
        if not sp or not dp:
            return False
        target_pin = dp.get("name", "IN")
        sc, sr = src_t.get_pin_terminal(sp)
        dc, dr = dst_t.get_pin_terminal(dp)
        path = self.engine.route_copper_trace(sc, sr, dc, dr, avoid_existing=True)
        if path:
            return True
        self.engine.draw_orthogonal_trace(sc, sr, dc, dr, horiz_first=True)
        return any(
            b["src"] == src_mod_id and b["dst"] == dst_mod_id and b.get("dst_pin", "IN") == target_pin
            for b in self.engine.trace_module_buses()
        )

    def _load_custom_scenes(self):
        if os.path.exists(self.scenes_file):
            try:
                with open(self.scenes_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {}

    def list_scenes(self):
        """Return built-in Deck patch scenes plus user-saved scenes."""
        out = [dict(s) for s in DECK_SCENES]
        custom = self._load_custom_scenes()
        for sid, sdata in custom.items():
            out.append({"id": f"custom:{sid}", "name": sdata.get("name", sid), "builtin": False})
        return out

    def save_scene(self, name, pinned_apps=None, tile_positions=None):
        """Snapshot current Board (Front pinned layout + spatial coordinates + Back copper traces)."""
        clean_name = _clean_ascii(name, "My Board")[:28]
        slug = "".join(ch if ch.isalnum() else "_" for ch in clean_name.lower()).strip("_") or "board"
        snap = self.engine.to_dict()
        extra_tiles = [t for t in snap.get("tiles", []) if not t.get("locked")]
        scenes = self._load_custom_scenes()
        entry = {
            "name": clean_name,
            "wires": snap.get("wires", []),
            "tiles": extra_tiles,
        }
        if pinned_apps is not None:
            entry["pinned_apps"] = list(pinned_apps)
        if isinstance(tile_positions, dict):
            entry["tile_positions"] = {
                k: [int(v[0]), int(v[1])]
                for k, v in tile_positions.items()
                if isinstance(v, (list, tuple)) and len(v) >= 2
            }
        scenes[slug] = entry
        try:
            with open(self.scenes_file, "w", encoding="utf-8") as f:
                json.dump(scenes, f, indent=2)
        except Exception as exc:
            return False, f"Failed to save board: {exc}"
        self.active_board_name = clean_name
        self.save_now()
        return True, f"Saved board '{clean_name}'."

    def load_scene(self, scene_id, layout_mgr=None):
        """Load any built-in or user-saved Board (Front layout + Back PCB) with full Undo support."""
        self.engine.push_undo()
        if str(scene_id).startswith("custom:"):
            sid = str(scene_id).split(":", 1)[1]
            scenes = self._load_custom_scenes()
            sdata = scenes.get(sid)
            if not sdata:
                return False, "Board not found."
            if layout_mgr is not None and isinstance(sdata.get("pinned_apps"), list):
                layout_mgr.reorder_pinned_apps(
                    list(sdata["pinned_apps"]),
                    tile_positions=sdata.get("tile_positions"),
                )
                if callable(self.on_sync_layout):
                    self.on_sync_layout()
            self.engine.clear_all_non_locked()
            from core.wireworld import CircuitTile, COPPER, HEAD, TAIL, TILE_BODY
            for tdata in sdata.get("tiles", []):
                tile = CircuitTile.from_dict(tdata, hardware_getter=lambda: self.hardware)
                self.engine.add_tile(tile)
            for item in sdata.get("wires", []):
                if len(item) >= 3:
                    c, r, st = int(item[0]), int(item[1]), int(item[2])
                    if st in (COPPER, HEAD, TAIL) and self.engine.in_bounds(c, r) and self.engine.cells[r][c] != TILE_BODY:
                        self.engine.cells[r][c] = st
            self.active_board_name = str(sdata.get("name", sid))
            self.save_now()
            return True, f"Loaded board '{self.active_board_name}'."

        meta = next((s for s in DECK_SCENES if s["id"] == scene_id), None)
        if layout_mgr is not None and meta:
            if isinstance(meta.get("pinned_apps"), list):
                layout_mgr.reorder_pinned_apps(list(meta["pinned_apps"]))
                if callable(self.on_sync_layout):
                    self.on_sync_layout()
            elif scene_id not in ("clear_wires", "pure_wireworld") and not layout_mgr.get_pinned_apps():
                default_pins = list(layout_mgr.get_default_layout().get("pinned_apps", []))
                layout_mgr.reorder_pinned_apps(default_pins)
                if callable(self.on_sync_layout):
                    self.on_sync_layout()
        if meta:
            self.active_board_name = meta.get("short") or meta["name"]
        msg = self.apply_preset(scene_id)
        return True, msg

    list_boards = list_scenes
    save_board = save_scene
    load_board = load_scene

    def export_board_as_chip_engine(self):
        """Export the active wired Whole-Deck PCB (and nested chips) into a reusable chip engine."""
        from core.wireworld import COPPER, HEAD, TAIL, TILE_BODY

        active_tiles = []
        for t in self.engine.tiles.values():
            has_wire = False
            for p in t.pins:
                tc, tr = t.get_pin_terminal(p)
                if self.engine.in_bounds(tc, tr) and self.engine.cells[tr][tc] in (COPPER, HEAD, TAIL):
                    has_wire = True
                    break
            if (not t.locked) or has_wire:
                active_tiles.append(t)

        if not active_tiles:
            active_tiles = list(self.engine.tiles.values())

        wire_cells = [
            (c, r, self.engine.cells[r][c])
            for r in range(self.engine.rows)
            for c in range(self.engine.cols)
            if self.engine.cells[r][c] in (COPPER, HEAD, TAIL)
        ]

        if not active_tiles and not wire_cells:
            return WireworldEngine(cols=14, rows=9, tick_hz=self.engine.tick_hz)

        coords_c = []
        coords_r = []
        for t in active_tiles:
            coords_c.extend((t.col, t.col + t.w - 1))
            coords_r.extend((t.row, t.row + t.h - 1))
        for c, r, _st in wire_cells:
            coords_c.append(c)
            coords_r.append(r)

        min_c, max_c = min(coords_c), max(coords_c)
        min_r, max_r = min(coords_r), max(coords_r)
        has_pin_out = any(t.kind == "pin_out" for t in active_tiles)

        col_off = 2 - min_c
        row_off = 1 - min_r
        new_cols = max(14, (max_c - min_c + 1) + 2 + (5 if not has_pin_out else 2))
        new_rows = max(9, (max_r - min_r + 1) + 2)

        out_eng = WireworldEngine(cols=new_cols, rows=new_rows, tick_hz=self.engine.tick_hz)
        for t in active_tiles:
            td = t.to_dict()
            if td.get("kind") == "module":
                td["kind"] = "sub_pcb"
            td["locked"] = False
            td["col"] = int(t.col) + col_off
            td["row"] = int(t.row) + row_off
            cloned = CircuitTile.from_dict(td, hardware_getter=lambda: self.hardware)
            out_eng.add_tile(cloned)

        for c, r, st in wire_cells:
            nc, nr = c + col_off, r + row_off
            if out_eng.in_bounds(nc, nr) and out_eng.cells[nr][nc] != TILE_BODY:
                out_eng.cells[nr][nc] = st

        if not has_pin_out and out_eng.tiles:
            right_t = max(
                out_eng.tiles.values(),
                key=lambda x: (1 if (x.find_pin("OUT") or any(p.get("dir") in ("out", "io") for p in x.pins)) else 0, x.col + x.w),
            )
            sp = right_t.find_pin("OUT") or next((p for p in right_t.pins if p.get("dir") in ("out", "io")), None)
            if sp is not None:
                sc, sr = right_t.get_pin_terminal(sp)
                po_col = min(out_eng.cols - 3, max(1, right_t.col + right_t.w + 2))
                po_row = max(1, min(out_eng.rows - 2, sr))
                if not out_eng.tile_at(po_col, po_row) and not out_eng.tile_at(po_col + 1, po_row):
                    p_out = out_eng.add_tile_from_preset("pin_out", col=po_col, row=po_row, tile_id="pin_out", label="Board OUT")
                    if p_out is not None:
                        dc, dr = p_out.get_pin_terminal(p_out.find_pin("IN"))
                        path = out_eng.route_copper_trace(sc, sr, dc, dr, avoid_existing=True)
                        if not path:
                            out_eng.draw_orthogonal_trace(sc, sr, dc, dr, horiz_first=True)
        return out_eng

    def apply_preset(self, preset_id, keep_existing=False):
        """Apply a clean Wireworld+ circuit preset or patch scene onto the Whole-Deck PCB."""
        meta_b = next((s for s in DECK_SCENES if s["id"] == preset_id), None)
        if meta_b:
            self.active_board_name = meta_b.get("short") or meta_b["name"]
        self.engine.clear_all_non_locked()

        if preset_id == "blank_board":
            for tid in list(self.engine.tiles.keys()):
                tile = self.engine.tiles[tid]
                if tile.kind == "module" and tid.startswith("app:"):
                    self.engine.remove_tile(tid, force=True)
            self.engine.clear_all_non_locked()
            self.active_board_name = "Blank"
            self.save_now()
            return "Loaded Blank Board (empty canvas)."

        if preset_id == "clear_wires":
            self.save_now()
            return "Cleared copper traces."

        if preset_id == "pure_wireworld":
            self.engine.stamp_copper_clock(1, 0)
            self.engine.stamp_copper_diode(10, 0, direction="E")
            self.engine.draw_copper_line(8, 1, 9, 1)
            led = self.engine.add_tile_from_preset("act_led", col=16, row=1, tile_id="deck_led", label="WW Pulse")
            if led:
                self.engine.draw_copper_line(14, 1, 15, 1)
            self.save_now()
            return "Stamped pure Wireworld Clock + Diode."

        if preset_id == "clock_strobe":
            clk = self.engine.add_tile_from_preset("clock", col=1, row=1, tile_id="deck_clk", params={"period": 8}, label="8t Clock")
            target = self.engine.tiles.get("app:haptic_led") or self.engine.tiles.get("app:flashlight")
            if not target:
                app_tiles = [t for t in self.engine.tiles.values() if t.kind == "module"]
                target = app_tiles[0] if app_tiles else None
            if clk and target:
                self.engine.draw_orthogonal_trace(clk.col + clk.w, clk.row, target.col - 1, target.row)
            self.save_now()
            return "Wired Clock -> Target tile."

        if preset_id == "d20_low_alert":
            wired = 0
            clk_src = "pulse_clock" if "app:pulse_clock" in self.engine.tiles else "copper_loop"
            if "app:if_gate" in self.engine.tiles:
                pairs = (
                    (clk_src, "poly_die"),
                    ("poly_die", "if_gate"),
                    ("if_gate", "tone_synth"),
                    ("poly_die", "signal_display"),
                    ("if_gate", "haptic_led"),
                )
                for src, dst in pairs:
                    if self._patch_pair(src, dst):
                        wired += 1
            else:
                if self._patch_pair(clk_src, "poly_die"):
                    wired += 1
                thr = self.engine.add_tile_from_preset(
                    "threshold",
                    col=8,
                    row=7,
                    tile_id="deck_if_lt10",
                    params={"op": "<", "threshold": 10.0},
                    label="If <10",
                )
                die_t = self.engine.tiles.get("app:poly_die")
                dst_t = self.engine.tiles.get("app:tone_synth") or self.engine.tiles.get("app:haptic_led")
                if thr and die_t and dst_t:
                    sc, sr = die_t.get_pin_terminal(die_t.find_pin("OUT"))
                    tc, tr = thr.get_pin_terminal(thr.find_pin("IN"))
                    if self.engine.route_copper_trace(sc, sr, tc, tr, avoid_existing=True):
                        wired += 1
                    oc, orow = thr.get_pin_terminal(thr.find_pin("OUT"))
                    dc, dr = dst_t.get_pin_terminal(dst_t.find_pin("IN"))
                    if self.engine.route_copper_trace(oc, orow, dc, dr, avoid_existing=True):
                        wired += 1
            self.active_board_name = "D20<10"
            self.save_now()
            return f"Loaded D20 < 10 Alert board ({wired} buses)."

        if preset_id == "random_synth":
            wired = 0
            tone_t = self.engine.tiles.get("app:tone_synth")
            if tone_t is not None and tone_t.sub_engine is not None:
                hw_tone = tone_t.sub_engine.tiles.get("hw_tone")
                if hw_tone is not None:
                    hw_tone.params["scale"] = "raw"
                self.engine._sync_composite_tile_state(tone_t)
            clk_src = "pulse_clock" if "app:pulse_clock" in self.engine.tiles else "copper_loop"
            for src, dst, dpin in (
                (clk_src, "poly_die", "IN"),
                ("poly_die", "math_scale", "IN"),
                ("math_scale", "tone_synth", "FREQ"),
                ("copper_loop", "tone_synth", "IN"),
                ("tone_synth", "signal_display", "IN"),
            ):
                if self._patch_pair(src, dst, dst_pin=dpin):
                    wired += 1
            self.active_board_name = "Rnd Synth"
            self.save_now()
            return f"Loaded Random Synth board ({wired} buses)."

        if preset_id == "synth_jam":
            wired = 0
            for src, dst in (
                ("step_sequencer", "tone_synth"),
                ("copper_loop", "pulse_counter"),
                ("pulse_counter", "signal_display"),
                ("pulse_key", "poly_die"),
            ):
                if self._patch_pair(src, dst):
                    wired += 1
            self.save_now()
            return f"Loaded Synth Jam scene ({wired} buses)."

        if preset_id == "binary_lab":
            wired = 0
            for src, dst in (
                ("copper_loop", "binary_counter"),
                ("binary_counter", "toggle_latch"),
                ("toggle_latch", "haptic_led"),
                ("pulse_key", "delay_loop"),
                ("delay_loop", "pulse_counter"),
                ("pulse_counter", "signal_display"),
            ):
                if self._patch_pair(src, dst):
                    wired += 1
            self.save_now()
            return f"Loaded Binary Lab scene ({wired} buses)."

        if preset_id == "clap_torch":
            wired = 0
            trig = "mic_peak" if "app:mic_peak" in self.engine.tiles else "pulse_key"
            for src, dst in (
                (trig, "toggle_latch"),
                ("toggle_latch", "haptic_led"),
                ("step_sequencer", "signal_display"),
            ):
                if self._patch_pair(src, dst):
                    wired += 1
            self.save_now()
            return f"Loaded Clap Reflex scene ({wired} buses)."

        # Default "starter" preset: connect fundamental buses (Copper Loop -> Pulse Counter -> Signal Readout; Pulse Key -> Diode -> Binary Counter -> Toggle Latch)
        wired_any = False
        if self._wire_tile_pins("app:copper_loop", "OUT", "app:pulse_counter", "IN"):
            wired_any = True
        if self._wire_tile_pins("app:pulse_counter", "OUT", "app:signal_display", "IN"):
            wired_any = True
        if self._wire_tile_pins("app:pulse_key", "OUT", "app:copper_diode", "IN"):
            wired_any = True
        if self._wire_tile_pins("app:copper_diode", "OUT", "app:binary_counter", "IN"):
            wired_any = True
        if self._wire_tile_pins("app:binary_counter", "OUT", "app:toggle_latch", "IN"):
            wired_any = True

        # Fallback for custom/legacy test decks
        if not wired_any:
            lux_t = self.engine.tiles.get("app:lux_meter")
            flash_t = self.engine.tiles.get("app:flashlight")
            if lux_t and flash_t:
                thr = self.engine.add_tile_from_preset(
                    "threshold",
                    col=8,
                    row=2,
                    tile_id="deck_if_dark",
                    params={"op": "<", "threshold": 50.0},
                    label="If Dark <50",
                )
                if thr:
                    self.engine.draw_orthogonal_trace(lux_t.col + lux_t.w, lux_t.row, thr.col - 1, thr.row, horiz_first=False)
                    self.engine.draw_orthogonal_trace(thr.col + thr.w, thr.row, flash_t.col - 1, flash_t.row, horiz_first=True)
            else:
                clk = self.engine.add_tile_from_preset("clock", col=1, row=1, tile_id="deck_clk", params={"period": 8}, label="Pulse Clk")
                led = self.engine.add_tile_from_preset("act_led", col=7, row=1, tile_id="deck_led", label="Bus LED")
                if clk and led:
                    self.engine.draw_orthogonal_trace(clk.col + clk.w, clk.row, led.col - 1, led.row)
        self.save_now()
        return "Loaded Starter PCB circuit."

    def handle_front_tile_tap(self, mod_id):
        """
        Execute tactile front-face action for a pinned tile and inject an Electron Head
        onto its back-side Wireworld OUT pin (or drive its internal sub_engine directly).
        """
        st = self._ensure_tile_state(mod_id)
        snap = dict(st)

        tid = f"app:{mod_id}"
        tile = self.engine.tiles.get(tid)
        if tile and tile.sub_engine is not None:
            snap["_sub_running"] = bool(tile.sub_engine.running)
            sw_t = next((t for t in tile.sub_engine.tiles.values() if t.kind in ("switch", "latch", "act_torch")), None)
            if sw_t is not None:
                snap["_sub_sw"] = (sw_t.tile_id, bool(sw_t.state.get("active", False)))
            self._last_undo[mod_id] = snap

            self.engine.trigger_composite_front(tile)
            new_active = bool(tile.state.get("active", False))
            readout = str(tile.state.get("value", "ON" if new_active else "OFF"))
            level = float(tile.state.get("level", 1.0 if new_active else 0.0))
            st["active"] = new_active
            st["readout"] = readout
            st["level"] = level
            st["out_flash"] = True
            if self.hardware:
                try:
                    self.hardware.vibrate(18)
                except Exception:
                    pass
            self._notify_state(mod_id)
            return dict(st)

        self._last_undo[mod_id] = snap

        payload = {"source": mod_id, "value": 1}
        new_active = not bool(st["active"])
        readout = "ON" if new_active else "OFF"
        level = 1.0 if new_active else 0.0

        if mod_id == "flashlight":
            if self.hardware:
                try:
                    self.hardware.set_torch(new_active)
                except Exception:
                    pass
            payload = {"state": new_active, "value": 1 if new_active else 0, "source": mod_id}

        elif mod_id == "lux_meter":
            lux = 350.0
            if self.hardware:
                try:
                    lux, _ = self.hardware.get_lux()
                except Exception:
                    pass
            readout = f"{lux:.0f} lx"
            level = max(0.0, min(1.0, float(lux) / 1000.0))
            payload = {"value": round(float(lux), 1), "unit": "lx", "source": mod_id}

        elif mod_id == "compass":
            h = 0.0
            if self.hardware:
                try:
                    h, _ = self.hardware.get_compass_heading()
                except Exception:
                    pass
            readout = f"{h:.0f}deg"
            level = (float(h) % 360.0) / 360.0
            payload = {"value": round(float(h), 1), "unit": "deg", "source": mod_id}

        elif mod_id == "spirit_level":
            p, r = 0.0, 0.0
            if self.hardware:
                try:
                    p, r, _ = self.hardware.get_orientation_angles()
                except Exception:
                    pass
            readout = f"{p:+.0f}/{r:+.0f}"
            level = max(0.0, min(1.0, (float(p) + 45.0) / 90.0))
            payload = {"value": round(float(p), 1), "pitch": round(float(p), 1), "roll": round(float(r), 1), "source": mod_id}

        elif mod_id == "decibel_meter":
            db = 35.0
            if self.hardware:
                try:
                    db = self.hardware.get_audio_level_db()
                except Exception:
                    pass
            readout = f"{db:.0f} dB"
            level = max(0.0, min(1.0, float(db) / 100.0))
            payload = {"value": round(float(db), 1), "unit": "dB", "source": mod_id}

        elif mod_id == "dice_roller":
            roll = random.randint(1, 20)
            new_active = True
            readout = f"d20:{roll}"
            level = max(0.05, min(1.0, roll / 20.0))
            payload = {"value": roll, "pulse": True, "source": mod_id}

        elif mod_id == "metronome":
            readout = "120 BPM" if new_active else "OFF"
            level = 1.0 if new_active else 0.0
            payload = {"state": new_active, "value": 120 if new_active else 0, "source": mod_id}

        else:
            payload = {"state": new_active, "value": 1 if new_active else 0, "source": mod_id}

        st["active"] = new_active
        st["readout"] = readout
        st["level"] = level
        st["out_flash"] = True

        if tile:
            tile.state["active"] = new_active
            tile.state["value"] = readout
            self.engine.queue_emission(tid, "OUT", payload)

        if self.hardware:
            try:
                self.hardware.vibrate(18)
            except Exception:
                pass

        self._notify_state(mod_id)
        return dict(st)

    def undo_last_tap(self, mod_id):
        """Restore prior tile state when a single tap becomes a double-tap expand."""
        prev = self._last_undo.pop(mod_id, None)
        if not prev:
            return False
        clean_prev = {k: v for k, v in prev.items() if not str(k).startswith("_")}
        self.tile_states[mod_id] = clean_prev
        if mod_id == "flashlight" and self.hardware:
            try:
                self.hardware.set_torch(bool(prev.get("active", False)))
            except Exception:
                pass
        tile = self.engine.tiles.get(f"app:{mod_id}")
        if tile:
            if tile.sub_engine is not None:
                if "_sub_running" in prev:
                    tile.sub_engine.running = bool(prev["_sub_running"])
                if "_sub_sw" in prev:
                    sw_id, sw_act = prev["_sub_sw"]
                    sw_t = tile.sub_engine.tiles.get(sw_id)
                    if sw_t is not None:
                        sw_t.state["active"] = bool(sw_act)
                        sw_t.state["value"] = "ON" if sw_act else "OFF"
                tile.sub_engine.pending_emissions.clear()
            tile.state["active"] = bool(prev.get("active", False))
            tile.state["value"] = prev.get("readout", "")
            tile.state["level"] = float(prev.get("level", 0.0))
        self._notify_state(mod_id)
        return True

    def _on_engine_tile_signal(self, tile, pin_name, payload):
        """Called by WireworldEngine when an Electron Head enters a tile's IN pin."""
        if tile.kind != "module":
            return
        mod_id = tile.params.get("module_id") or tile.tile_id.replace("app:", "", 1)
        st = self._ensure_tile_state(mod_id)

        if tile.sub_engine is not None:
            st["in_flash"] = True
            st["active"] = bool(tile.state.get("active", st["active"]))
            st["readout"] = str(tile.state.get("value", st["readout"]))
            st["level"] = float(tile.state.get("level", st["level"]))
            self._notify_state(mod_id)
            return

        if "state" in payload:
            new_active = bool(payload["state"])
        else:
            new_active = not bool(st["active"])

        st["active"] = new_active
        st["in_flash"] = True
        if mod_id == "flashlight":
            st["readout"] = "ON" if new_active else "OFF"
            st["level"] = 1.0 if new_active else 0.0
            if self.hardware:
                try:
                    self.hardware.set_torch(new_active)
                except Exception:
                    pass
        elif "value" in payload and not isinstance(payload["value"], bool):
            val = payload["value"]
            if isinstance(val, (int, float)):
                st["readout"] = f"{val:g}"
                st["level"] = max(0.0, min(1.0, float(val) / 100.0))
            else:
                st["readout"] = str(val)[:8]
                st["level"] = 1.0 if new_active else 0.0
        else:
            st["readout"] = "ON" if new_active else "OFF"
            st["level"] = 1.0 if new_active else 0.0

        tile.state["active"] = new_active
        tile.state["value"] = st["readout"]
        try:
            from core.pin_bus import get_pin_bus
            get_pin_bus().emit_input(mod_id, pin_name or "IN", payload)
        except Exception:
            pass
        self._notify_state(mod_id)

    def step(self):
        """Advance Whole-Deck Wireworld CA by one tick, updating metronome & live composite tiles."""
        met_state = self.tile_states.get("metronome")
        if met_state and met_state.get("active") and (self.engine.tick_count % 4 == 0):
            met_tile = self.engine.tiles.get("app:metronome")
            if met_tile:
                met_state["out_flash"] = True
                self.engine.queue_emission("app:metronome", "OUT", {"value": 120, "beat": True})

        for mod_id, st in self.tile_states.items():
            if st.get("in_flash") or st.get("out_flash"):
                st["in_flash"] = False
                st["out_flash"] = False
                self._notify_state(mod_id)

        fired = self.engine.step()

        # Sync live front-tile visuals from composite PCB module sub_engines
        for tid, tile in self.engine.tiles.items():
            if tile.kind == "module" and tid.startswith("app:") and tile.sub_engine is not None:
                mod_id = tile.params.get("module_id") or tid[4:]
                st = self._ensure_tile_state(mod_id)
                new_act = bool(tile.state.get("active", False))
                new_val = str(tile.state.get("value", st.get("readout", "")))
                new_lvl = float(tile.state.get("level", st.get("level", 0.0)))
                if (
                    st.get("active") != new_act
                    or st.get("readout") != new_val
                    or abs(float(st.get("level", 0.0)) - new_lvl) > 1e-4
                ):
                    st["active"] = new_act
                    st["readout"] = new_val
                    st["level"] = new_lvl
                    self._notify_state(mod_id)

        # Notify front tiles if their OUT pin flashed this tick
        for (tid, pname), _rem in self.engine.pin_flashes.items():
            if tid.startswith("app:") and pname in ("OUT", "AUX"):
                mod_id = tid[4:]
                if mod_id in self.tile_states and not self.tile_states[mod_id].get("out_flash"):
                    self.tile_states[mod_id]["out_flash"] = True
                    self._notify_state(mod_id)

        # Update live oscilloscope waveform history if `signal_scope` is present
        scope_st = self.tile_states.get("signal_scope")
        if scope_st is not None:
            tr = list(scope_st.get("trace") or [0] * 15)
            tr.append(1 if (scope_st.get("in_flash") or scope_st.get("active")) else 0)
            if len(tr) > 18:
                tr = tr[-18:]
            scope_st["trace"] = tr
            self._notify_state("signal_scope")

        return fired

    def _on_clock_tick(self, _dt):
        if self.engine.running:
            self.step()
        if callable(self.on_state_change):
            # Notify PCB view refresh sentinel
            try:
                self.on_state_change("__tick__", {"tick": self.engine.tick_count})
            except Exception:
                pass

    def start_clock(self):
        self.stop_clock()
        interval = 1.0 / max(1.0, float(self.engine.tick_hz))
        self._clock_ev = Clock.schedule_interval(self._on_clock_tick, interval)

    def stop_clock(self):
        if self._clock_ev is not None:
            self._clock_ev.cancel()
            self._clock_ev = None

    def set_tick_hz(self, hz):
        self.engine.tick_hz = max(1.0, float(hz))
        if self._clock_ev is not None:
            self.start_clock()
        self.save_debounced()

    def save_debounced(self, delay=0.5):
        if self._save_ev is not None:
            self._save_ev.cancel()
        self._save_ev = Clock.schedule_once(lambda _dt: self.save_now(), delay)

    def save_now(self):
        if self._save_ev is not None:
            self._save_ev.cancel()
            self._save_ev = None
        try:
            payload = self.engine.to_dict()
            payload["board_name"] = self.active_board_name
            with open(self.circuit_file, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
        except Exception as exc:
            print(f"[DeckCircuitController] Save error: {exc}")
