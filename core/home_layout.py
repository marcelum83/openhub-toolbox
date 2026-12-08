"""
OpenHub Home Screen Layout Manager
Handles persistence and slot management for the Android-style Home Screen grid and bottom dock.
"""
import os
import json

class HomeLayoutManager:
    def __init__(self, root_dir=None, pinned_key="pinned_apps", positions_key="tile_positions"):
        if root_dir is None:
            root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.root_dir = os.path.abspath(root_dir)
        self.data_dir = os.path.join(self.root_dir, "data")
        os.makedirs(self.data_dir, exist_ok=True)
        self.layout_file = os.path.join(self.data_dir, "home_layout.json")
        self.pinned_key = pinned_key
        self.positions_key = positions_key
        self.layout_data = self.load()

    def get_default_layout(self):
        """Returns the Apps-First Home Screen grid, dock shortcuts, and separate PCB Lab chip list."""
        return {
            "version": 3,
            # Home Screen pinned Python/App module IDs in order of grid position
            "pinned_apps": [
                "agy_terminal",
                "earthship_thermal_sim",
                "solar_energy",
                "spirit_level",
                "compass",
                "metronome",
                "unit_converter",
                "stopwatch",
                "decibel_meter",
                "flashlight",
                "lux_meter",
                "pitch_tuner",
                "van_microgrid",
                "greenhouse_loop",
            ],
            # Separate pinned chip list for the dedicated Wireworld+ PCB Lab
            "pcb_pinned_chips": [
                "copper_loop",
                "pulse_counter",
                "signal_display",
                "loop_counter",
                "pulse_key",
                "copper_diode",
                "binary_counter",
                "toggle_latch",
                "delay_loop",
                "xor_gate",
                "and_gate",
                "haptic_led",
                "step_sequencer",
                "tone_synth",
                "poly_die",
                "gated_stopwatch",
            ],
            "tile_positions": {},
            "pcb_tile_positions": {},
            "board_zoom": 1.0,
            # Bottom dock shortcuts (max 4-5)
            "dock_apps": [
                {"id": "agent", "type": "system", "name": "Agent", "icon": "AI"},
                {"id": "forge", "type": "system", "name": "Forge", "icon": "DEV"},
                {"id": "pcb_lab", "type": "system", "name": "PCB", "icon": "PCB"},
                {"id": "settings", "type": "system", "name": "Sync", "icon": "CFG"},
            ],
        }

    def load(self):
        """Loads the layout from JSON file or creates defaults if missing, migrating v2 PCB-only layouts."""
        defaults = self.get_default_layout()
        if os.path.exists(self.layout_file):
            try:
                with open(self.layout_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if "pinned_apps" in data and isinstance(data["pinned_apps"], list):
                        if not isinstance(data.get("tile_positions"), dict):
                            data["tile_positions"] = {}
                        data.setdefault("board_zoom", 1.0)
                        if int(data.get("version", 1)) < 3:
                            # Preserve old v2 PCB layout in pcb_pinned_chips and switch Home to Apps-First
                            data["pcb_pinned_chips"] = list(data.get("pinned_apps") or defaults["pcb_pinned_chips"])
                            data["pcb_tile_positions"] = dict(data.get("tile_positions") or {})
                            data["pinned_apps"] = list(defaults["pinned_apps"])
                            data["tile_positions"] = {}
                            data["dock_apps"] = list(defaults["dock_apps"])
                            data["version"] = 3
                            self.save(data)
                        else:
                            data.setdefault("pcb_pinned_chips", list(defaults["pcb_pinned_chips"]))
                            data.setdefault("pcb_tile_positions", {})
                        return data
            except Exception as e:
                print(f"[HomeLayoutManager] Error reading layout file: {e}")

        self.save(defaults)
        return defaults

    def save(self, data=None):
        """Persists the layout data to disk."""
        if data is not None:
            self.layout_data = data
        try:
            with open(self.layout_file, "w", encoding="utf-8") as f:
                json.dump(self.layout_data, f, indent=2)
        except Exception as e:
            print(f"[HomeLayoutManager] Error saving layout file: {e}")

    def get_pinned_apps(self):
        return self.layout_data.get(self.pinned_key, [])

    def get_tile_positions(self):
        """Return `{mod_id: (col, row)}` for pinned apps with valid spatial coordinates."""
        pinned = set(self.get_pinned_apps())
        raw = self.layout_data.get(self.positions_key)
        if not isinstance(raw, dict):
            return {}
        out = {}
        for mod_id, coords in raw.items():
            if mod_id not in pinned:
                continue
            if isinstance(coords, (list, tuple)) and len(coords) >= 2:
                try:
                    c = max(0, int(coords[0]))
                    r = max(0, int(coords[1]))
                    out[mod_id] = (c, r)
                except (TypeError, ValueError):
                    pass
        return out

    def _next_free_cell(self, used_cells, cols=6):
        cols = max(1, int(cols))
        r = 0
        while True:
            for c in range(cols):
                if (c, r) not in used_cells:
                    return (c, r)
            r += 1

    def set_layout_snapshot(self, pinned_apps, tile_positions=None):
        """Atomically persist `pinned_apps` reading order and sparse `(col, row)` coordinates."""
        apps = list(pinned_apps)
        allowed = set(apps)
        norm_pos = {}
        for mod_id, coords in (tile_positions or {}).items():
            if mod_id in allowed and isinstance(coords, (list, tuple)) and len(coords) >= 2:
                norm_pos[mod_id] = [max(0, int(coords[0])), max(0, int(coords[1]))]
        self.layout_data[self.pinned_key] = apps
        self.layout_data[self.positions_key] = norm_pos
        self.save()

    def set_tile_position(self, mod_id, col, row, cols=6):
        """Place `mod_id` at `(col, row)`, swapping or vacating if already occupied, and persist."""
        cols = max(1, int(cols))
        target = (max(0, int(col)), max(0, int(row)))
        pinned = list(self.get_pinned_apps())
        pos_map = self.get_tile_positions()

        used = set(pos_map.values())
        for aid in pinned:
            if aid not in pos_map:
                cell = self._next_free_cell(used, cols=cols)
                pos_map[aid] = cell
                used.add(cell)

        prev_cell = pos_map.get(mod_id)
        occupant = next((k for k, v in pos_map.items() if v == target and k != mod_id), None)
        if occupant is not None:
            if prev_cell is not None:
                pos_map[occupant] = prev_cell
            else:
                used_now = set(pos_map.values()) | {target}
                pos_map[occupant] = self._next_free_cell(used_now, cols=cols)

        pos_map[mod_id] = target
        if mod_id not in pinned:
            pinned.append(mod_id)

        order_rank = {aid: i for i, aid in enumerate(pinned)}
        pinned.sort(key=lambda aid: (pos_map[aid][1], pos_map[aid][0], order_rank.get(aid, 0)))
        self.set_layout_snapshot(pinned, pos_map)

    def get_zoom(self):
        try:
            z = float(self.layout_data.get("board_zoom", 1.0))
        except (TypeError, ValueError):
            z = 1.0
        return max(0.45, min(1.35, z))

    def set_zoom(self, zoom):
        z = round(max(0.45, min(1.35, float(zoom))), 2)
        self.layout_data["board_zoom"] = z
        self.save()
        return z

    def is_pinned(self, mod_id):
        return mod_id in self.get_pinned_apps()

    def pin_app(self, mod_id, index=None):
        """Pins an app to the home screen grid."""
        pinned = self.get_pinned_apps()
        if mod_id in pinned:
            pinned.remove(mod_id)
        
        if index is not None and 0 <= index <= len(pinned):
            pinned.insert(index, mod_id)
        else:
            pinned.append(mod_id)

        pos_map = self.layout_data.get(self.positions_key)
        if isinstance(pos_map, dict):
            if index is not None:
                # Re-index explicitly ordered items cleanly when slot index was explicitly chosen
                pos_map.pop(mod_id, None)
            else:
                pos_map.pop(mod_id, None)
            
        self.layout_data[self.pinned_key] = pinned
        self.save()

    def unpin_app(self, mod_id):
        """Removes an app from the home screen grid."""
        pinned = self.get_pinned_apps()
        changed = False
        if mod_id in pinned:
            pinned.remove(mod_id)
            self.layout_data[self.pinned_key] = pinned
            changed = True
        pos_map = self.layout_data.get(self.positions_key)
        if isinstance(pos_map, dict) and mod_id in pos_map:
            pos_map.pop(mod_id, None)
            changed = True
        if changed:
            self.save()
            return True
        return False

    def reorder_pinned_apps(self, new_order, tile_positions=None):
        """Updates the list of pinned apps and optional spatial `(col, row)` coordinates."""
        apps = list(new_order)
        self.layout_data[self.pinned_key] = apps
        if tile_positions is not None and isinstance(tile_positions, dict):
            allowed = set(apps)
            self.layout_data[self.positions_key] = {
                k: [max(0, int(v[0])), max(0, int(v[1]))]
                for k, v in tile_positions.items()
                if k in allowed and isinstance(v, (list, tuple)) and len(v) >= 2
            }
        else:
            self.layout_data[self.positions_key] = {}
        self.save()
