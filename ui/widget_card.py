"""
OpenHub Spatial Widget Card Overlay & Visual Python/Kivy Node Editor:
- Morphs & expands any launcher AppIconWidget into a live interactive Widget Card.
- Flips cleanly with a 2-phase squeeze-expand card flip animation to reveal a
  scrollable 3-column 2D Visual Python / Kivy Node Graph on the back face.
- Features AST Python <-> Signal Graph extraction, drag-from-palette node creation,
  live animated Bezier signal pulses, drag-to-wire connections, AI Prompt-to-Nodes,
  topological Tidy layout, multi-line Python node editor, Code Peek, and Save & Apply.
"""
import copy
import json
import os
import re
import textwrap
import threading

from kivy.animation import Animation
from kivy.clock import Clock
from kivy.graphics import Color, Ellipse, Line, RoundedRectangle
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.label import Label
from kivy.uix.modalview import ModalView
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

from core.llm import LLMRouter
from core.module_manager import is_pcb_circuit_file
from core.runner import ModuleLoader, verify_module_code
from core.security import HostAPI
from core.wireworld import (
    WireworldEngine,
    _short_badge,
    build_starter_internal_circuit,
    compile_circuit_to_module_code,
)
from core.codegen import (
    WIDGET_CATALOG,
    extract_nodes_from_seed,
    extract_python_node_graph,
    generate_lsystem_seed_data,
    generate_python_module_code,
)
from ui.pcb_canvas import WireworldPCBPanel
from ui.pcb_module_view import PCBChipModuleWidget
from ui.themes import ColorSystem


NODE_PALETTE = [
    {
        "ptype": "button",
        "kind": "button",
        "label": "Trigger Btn",
        "role": "input",
        "color": (0.02, 0.71, 0.83, 1.0),
        "script": 'state["last_output"] = f"{widget_label} fired"\nlog(state["last_output"])',
    },
    {
        "ptype": "slider",
        "kind": "slider",
        "label": "Level Slider",
        "role": "input",
        "color": (0.54, 0.36, 0.96, 1.0),
        "script": 'state["level"] = float(value)\nstate["last_output"] = f"Level: {int(value)}%"\nlog(state["last_output"])',
    },
    {
        "ptype": "toggle",
        "kind": "toggle",
        "label": "Power Switch",
        "role": "input",
        "color": (0.15, 0.68, 0.38, 1.0),
        "script": 'state["active"] = bool(value)\nstate["last_output"] = f"Switch -> {\'ON\' if value else \'OFF\'}"\nlog(state["last_output"])',
    },
    {
        "ptype": "input",
        "kind": "input",
        "label": "Text Input",
        "role": "input",
        "color": (0.12, 0.78, 0.72, 1.0),
        "script": 'state["last_output"] = str(value)\nlog(f"Input: {value}")',
    },
    {
        "ptype": "ticker",
        "kind": "ticker",
        "label": "Clock 1.0s",
        "role": "input",
        "interval": 1.0,
        "ui_hidden": True,
        "color": (0.98, 0.72, 0.20, 1.0),
        "script": 'state["tick"] = state.get("tick", 0) + 1\nstate["last_output"] = f"Tick #{state[\'tick\']}"',
    },
    {
        "ptype": "condition",
        "kind": "condition",
        "label": "If Gate (>50)",
        "role": "logic",
        "condition": "(float(value) > 50 if isinstance(value, (int, float)) else bool(value))",
        "ui_hidden": True,
        "color": (0.92, 0.45, 0.95, 1.0),
        "script": 'log("Condition passed")',
    },
    {
        "ptype": "label",
        "kind": "label",
        "label": "HUD Readout",
        "role": "action",
        "color": (0.95, 0.61, 0.07, 1.0),
        "script": 'log(str(state.get("last_output", widget_label)))',
    },
    {
        "ptype": "gauge",
        "kind": "gauge",
        "label": "Level Gauge",
        "role": "action",
        "color": (0.91, 0.30, 0.24, 1.0),
        "script": 'log("Gauge updated")',
    },
    {
        "ptype": "llm",
        "kind": "llm",
        "label": "AI Ask",
        "role": "logic",
        "ui_hidden": True,
        "color": (0.45, 0.62, 1.0, 1.0),
        "script": (
            'from core.llm import LLMRouter\n'
            'prompt_txt = str(value if isinstance(value, str) and value.strip() else state.get("last_output", "Summarize current sensors briefly."))\n'
            'reply, err = LLMRouter().generate(prompt_txt, fallback=True)\n'
            'state["last_output"] = (reply or err or "AI ready")[:80]\n'
            'log(state["last_output"])'
        ),
    },
    {
        "ptype": "vibrate",
        "kind": "button",
        "label": "Haptic Pulse",
        "role": "action",
        "color": (0.94, 0.34, 0.50, 1.0),
        "script": 'if host and host.hardware:\n    host.hardware.vibrate(45)\nstate["last_output"] = "Vibrated 45ms"\nlog("Haptic pulse!")',
    },
    {
        "ptype": "torch",
        "kind": "toggle",
        "label": "LED Torch",
        "role": "action",
        "color": (0.98, 0.78, 0.22, 1.0),
        "script": 'if host and host.hardware:\n    host.hardware.set_torch(bool(value))\nstate["last_output"] = f"Torch: {bool(value)}"\nlog(state["last_output"])',
    },
    {
        "ptype": "sensor",
        "kind": "button",
        "label": "Read Sensors",
        "role": "logic",
        "color": (0.20, 0.82, 0.72, 1.0),
        "script": (
            'if host and host.hardware:\n'
            '    h, _ = host.hardware.get_compass_heading()\n'
            '    lx, _ = host.hardware.get_lux()\n'
            '    state["last_output"] = f"H:{h:.0f}deg Lux:{lx:.0f}"\n'
            '    log(state["last_output"])'
        ),
    },
    {
        "ptype": "world_step",
        "kind": "button",
        "label": "World Step",
        "role": "action",
        "color": (0.35, 0.85, 0.48, 1.0),
        "script": (
            'from core.security import HostAPI\n'
            'ok, res = HostAPI.dispatch_world_action({"move": "RIGHT"})\n'
            'state["last_output"] = f"World: {res.get(\'agent\', res.get(\'player\', res))}"\n'
            'log(state["last_output"])'
        ),
    },
    {
        "ptype": "module",
        "kind": "module",
        "label": "Embed Mod",
        "role": "action",
        "color": (0.76, 0.56, 0.98, 1.0),
        "module_id": "spirit_level",
        "script": 'log("Embedded module active")',
    },
]


def _graph_sidecar_path(descriptor):
    if not descriptor:
        return None
    base_dir = getattr(descriptor, "path", None)
    if not base_dir and getattr(descriptor, "entrypoint", None):
        base_dir = os.path.dirname(descriptor.entrypoint)
    if not base_dir:
        return None
    mod_id = getattr(descriptor, "id", "mod")
    return os.path.join(base_dir, f"{mod_id}.graph.json")


def _circuit_sidecar_path(descriptor):
    if not descriptor:
        return None
    base_dir = getattr(descriptor, "path", None)
    if not base_dir and getattr(descriptor, "entrypoint", None):
        base_dir = os.path.dirname(descriptor.entrypoint)
    if not base_dir:
        return None
    mod_id = getattr(descriptor, "id", "mod")
    return os.path.join(base_dir, f"{mod_id}.circuit.json")


def load_tile_circuit(descriptor, nodes=None, wires=None):
    """Load native Wireworld PCB `.json`, saved `.circuit.json` sidecar, or starter PCB."""
    entry = getattr(descriptor, "entrypoint", "") if descriptor else ""
    if entry and is_pcb_circuit_file(entry):
        try:
            with open(entry, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict) and "cols" in saved and "rows" in saved:
                return WireworldEngine.from_dict(saved)
        except Exception:
            pass
    sidecar = _circuit_sidecar_path(descriptor)
    if sidecar and os.path.exists(sidecar):
        try:
            with open(sidecar, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict) and "cols" in saved and "rows" in saved:
                return WireworldEngine.from_dict(saved)
        except Exception:
            pass
    return build_starter_internal_circuit(descriptor=descriptor, nodes=nodes, wires=wires)


def save_tile_circuit_sidecar(descriptor, engine):
    sidecar = _circuit_sidecar_path(descriptor)
    if not sidecar:
        return
    try:
        with open(sidecar, "w", encoding="utf-8") as f:
            json.dump(engine.to_dict(), f, indent=2)
    except Exception as e:
        print(f"[WidgetCard] Could not save circuit sidecar: {e}")


def _clean_ascii(text):
    cleaned = "".join(ch for ch in str(text or "") if 32 <= ord(ch) < 127).strip()
    return cleaned or "Node"


def auto_layout_nodes(nodes, wires=None):
    """Arrange nodes strictly into non-overlapping left/middle/right columns by signal role."""
    cols = {0: [], 1: [], 2: []}
    for n in nodes:
        role = n.get("role", "logic")
        kind = n.get("kind", "button")
        if kind in ("button", "slider", "toggle", "input", "ticker") and role == "input":
            cols[0].append(n)
        elif kind in ("condition", "logic_gate", "llm") or (n.get("ui_hidden") and role == "logic"):
            cols[1].append(n)
        elif kind in ("label", "gauge", "module") or role == "action":
            cols[2].append(n)
        else:
            cols[1].append(n)

    active_cols = [c for c in (0, 1, 2) if cols[c]]
    if len(active_cols) == 2:
        x_map = {active_cols[0]: 0.05, active_cols[1]: 0.95}
    elif len(active_cols) == 1:
        x_map = {active_cols[0]: 0.5}
    else:
        # Since rx maps linearly over [0 .. width - node_w], 0.0 / 0.5 / 1.0 place
        # left, centered, and right-aligned columns with guaranteed gutters!
        x_map = {0: 0.0, 1: 0.5, 2: 1.0}

    for col_idx, group in cols.items():
        cnt = len(group)
        for i, item in enumerate(group):
            ry = 1.0 - (i / max(1, cnt - 1)) if cnt > 1 else 0.5
            item["rx"] = x_map.get(col_idx, 0.5)
            item["ry"] = round(max(0.0, min(1.0, ry)), 3)


def _auto_layout_nodes(extracted, existing_wires=None):
    """Assign ids, roles, clean ASCII titles, coordinates, and fallback wires."""
    nodes = []
    for idx, spec in enumerate(extracted):
        n = copy.deepcopy(spec)
        n["id"] = n.get("id") or f"n{idx + 1}"
        n["label"] = _clean_ascii(n.get("label", "Node"))
        kind = n.get("kind", "button")
        if "role" not in n:
            if kind in ("button", "toggle", "slider", "input", "ticker"):
                n["role"] = "input"
            elif kind in ("condition", "logic_gate", "llm"):
                n["role"] = "logic"
            else:
                n["role"] = "action"
        nodes.append(n)

    wires = list(existing_wires or [])
    if not wires:
        inputs = [n for n in nodes if n["role"] == "input"]
        others = [n for n in nodes if n["role"] != "input"]
        if inputs and others:
            for i, src in enumerate(inputs):
                wires.append([src["id"], others[i % len(others)]["id"]])

    if any("rx" not in n or "ry" not in n for n in nodes):
        auto_layout_nodes(nodes, wires)
    return nodes, wires


def load_node_graph(descriptor, module_mgr):
    """Build an interactive `(nodes, wires)` graph for any OpenHub module."""
    sidecar = _graph_sidecar_path(descriptor)
    if sidecar and os.path.exists(sidecar):
        try:
            with open(sidecar, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict) and isinstance(saved.get("nodes"), list) and saved["nodes"]:
                return saved["nodes"], saved.get("wires", [])
        except Exception:
            pass

    code = ""
    if module_mgr and descriptor:
        try:
            code = module_mgr.read_code(descriptor)
        except Exception:
            code = ""

    entry = getattr(descriptor, "entrypoint", "") or ""
    if entry.lower().endswith(".json"):
        try:
            extracted = extract_nodes_from_seed(json.loads(code))
        except Exception:
            extracted = []
        if extracted:
            return _auto_layout_nodes(extracted[:8])
    elif code.strip():
        ast_nodes, ast_wires = extract_python_node_graph(code, source_name=getattr(descriptor, "name", "Tool"))
        if ast_nodes:
            return _auto_layout_nodes(ast_nodes[:12], ast_wires)

    by_kind = {s["kind"]: s for s in WIDGET_CATALOG}
    fallback = [
        {
            "kind": "button",
            "kivy_module": by_kind["button"]["kivy_module"],
            "kivy_class": by_kind["button"]["kivy_class"],
            "lsystem_type": by_kind["button"]["lsystem_type"],
            "is_container": False,
            "label": f"Trigger {_clean_ascii(getattr(descriptor, 'name', 'Action'))[:16]}",
            "endpoint": "/action/trigger",
            "script": by_kind["button"]["default_script"],
            "color": by_kind["button"]["color"],
            "role": "input",
        },
        {
            "kind": "label",
            "kivy_module": by_kind["label"]["kivy_module"],
            "kivy_class": by_kind["label"]["kivy_class"],
            "lsystem_type": by_kind["label"]["lsystem_type"],
            "is_container": False,
            "label": f"{_clean_ascii(getattr(descriptor, 'name', 'Module'))} Readout",
            "endpoint": "/sensor/read",
            "script": by_kind["label"]["default_script"],
            "color": by_kind["label"]["color"],
            "role": "action",
        },
    ]
    return _auto_layout_nodes(fallback)


def save_node_graph_sidecar(descriptor, nodes, wires):
    sidecar = _graph_sidecar_path(descriptor)
    if not sidecar:
        return
    try:
        with open(sidecar, "w", encoding="utf-8") as f:
            json.dump({"nodes": nodes, "wires": wires}, f, indent=2)
    except Exception as e:
        print(f"[WidgetCard] Could not save graph sidecar: {e}")


def synthesize_nodes_from_prompt(prompt_text):
    """
    Deterministic fast node-pattern synthesizer from natural language prompt
    (used as immediate offline engine & fallback when LLMRouter returns unparsed JSON).
    Returns `(new_presets, chain_edges)` list.
    """
    low = (prompt_text or "").lower()
    presets_by_type = {p["ptype"]: p for p in NODE_PALETTE}
    chain = []

    if any(k in low for k in ("every", "timer", "clock", "loop", "second", "interval")):
        p = copy.deepcopy(presets_by_type["ticker"])
        m = re.search(r"(\d+(?:\.\d+)?)\s*s", low)
        if m:
            dt = max(0.2, float(m.group(1)))
            p["interval"] = dt
            p["label"] = f"Clock {dt:g}s"
        chain.append(p)
    elif "slider" in low:
        chain.append(copy.deepcopy(presets_by_type["slider"]))
    elif any(k in low for k in ("switch", "toggle")):
        chain.append(copy.deepcopy(presets_by_type["toggle"]))
    elif "input" in low or "text" in low:
        chain.append(copy.deepcopy(presets_by_type["input"]))
    else:
        chain.append(copy.deepcopy(presets_by_type["button"]))

    m_gt = re.search(r"(if|>|<|above|below|when)\s*(?:value\s*)?([><]=?)?\s*(\d+(?:\.\d+)?)", low)
    if m_gt or "if " in low:
        cond_p = copy.deepcopy(presets_by_type["condition"])
        if m_gt and m_gt.group(3):
            op = m_gt.group(2) or ("<" if ("<" in low or "below" in low) else ">")
            val = m_gt.group(3)
            cond_p["condition"] = f"(float(value) {op} {val} if isinstance(value, (int, float)) else bool(value))"
            cond_p["label"] = f"If ({op}{val})"
        chain.append(cond_p)

    if any(k in low for k in ("compass", "sensor", "lux", "heading")):
        chain.append(copy.deepcopy(presets_by_type["sensor"]))
    if any(k in low for k in ("ai", "ask", "llm", "ollama", "summarize")):
        chain.append(copy.deepcopy(presets_by_type["llm"]))
    if any(k in low for k in ("vibrat", "haptic", "buzz", "pulse")):
        chain.append(copy.deepcopy(presets_by_type["vibrate"]))
    if any(k in low for k in ("torch", "flash", "light")):
        chain.append(copy.deepcopy(presets_by_type["torch"]))
    if any(k in low for k in ("world", "maze", "step", "move")):
        chain.append(copy.deepcopy(presets_by_type["world_step"]))
    if any(k in low for k in ("gauge", "bar", "meter")):
        chain.append(copy.deepcopy(presets_by_type["gauge"]))
    if any(k in low for k in ("hud", "display", "label", "show", "log")) or len(chain) == 1:
        chain.append(copy.deepcopy(presets_by_type["label"]))

    return chain


def compile_graph_to_code(nodes, wires, title="Card Tool", prefer_json=False):
    """
    Wire-aware compiler: turns `(nodes, wires)` DAG into executable Python `OpenHubModule`
    or L-system JSON seed.
    """
    by_id = {n["id"]: n for n in nodes}
    outgoing = {}
    for edge in wires:
        if len(edge) != 2:
            continue
        src_id, dst_id = edge[0], edge[1]
        if src_id in by_id and dst_id in by_id and src_id != dst_id:
            outgoing.setdefault(src_id, []).append(dst_id)

    def _safe_ident(nid):
        return re.sub(r"[^a-zA-Z0-9_]", "_", str(nid))

    def _emit_chain(curr_id, indent, visited):
        if curr_id in visited:
            return []
        visited = visited | {curr_id}
        dst = by_id[curr_id]
        dkind = dst.get("kind", "button")
        d_safe = _safe_ident(curr_id)
        pad = " " * indent
        out = [f"{pad}# -> {dst.get('label', curr_id)}"]

        if dkind == "condition":
            cond = (dst.get("condition") or "bool(value)").strip()
            out.append(f"{pad}if {cond}:")
            children = outgoing.get(curr_id, [])
            if children:
                for nxt_id in children:
                    out.extend(_emit_chain(nxt_id, indent + 4, visited))
            else:
                out.append(f"{pad}    pass")
            return out

        if dkind == "label":
            out.append(f"{pad}if hasattr(self, 'w_{d_safe}'):")
            out.append(f"{pad}    self.w_{d_safe}.text = str(state.get('last_output', value))")
        elif dkind == "gauge":
            out.append(f"{pad}if hasattr(self, 'w_{d_safe}'):")
            out.append(f"{pad}    self.w_{d_safe}.value = float(value) if isinstance(value, (int, float)) else 100.0")
        else:
            raw_s = textwrap.dedent((dst.get("script") or "").strip())
            for sl in raw_s.splitlines():
                out.append(f"{pad}{sl}" if sl.strip() else "")

        for nxt_id in outgoing.get(curr_id, []):
            out.extend(_emit_chain(nxt_id, indent, visited))
        return out

    compiled_specs = []
    for n in nodes:
        spec = copy.deepcopy(n)
        nid = n["id"]
        if n.get("kind") not in ("condition",):
            base_script = textwrap.dedent((spec.get("script") or "").strip())
            extra_lines = []
            for dst_id in outgoing.get(nid, []):
                extra_lines.extend(_emit_chain(dst_id, 0, {nid}))
            if extra_lines:
                spec["script"] = (base_script + "\n" + "\n".join(extra_lines)).strip()
        compiled_specs.append(spec)

    if prefer_json:
        seed = generate_lsystem_seed_data(compiled_specs, title=title)
        return json.dumps(seed, indent=2), True

    code = generate_python_module_code(compiled_specs, title=title)
    return code, False


class _PaletteGhost(Widget):
    def __init__(self, label, color, **kwargs):
        super().__init__(size_hint=(None, None), size=(dp(116), dp(34)), **kwargs)
        with self.canvas:
            Color(color[0] * 0.35, color[1] * 0.35, color[2] * 0.35, 0.95)
            self._rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(8)])
            Color(*color)
            self._bdr = Line(rounded_rectangle=(self.x, self.y, self.width, self.height, dp(8)), width=1.6)
        self._lbl = Label(text=label, font_size="11sp", bold=True, color=(1, 1, 1, 1), size=self.size, pos=self.pos)
        self.add_widget(self._lbl)
        self.bind(pos=self._sync)

    def _sync(self, *_a):
        self._rect.pos = self.pos
        self._rect.size = self.size
        self._bdr.rounded_rectangle = (self.x, self.y, self.width, self.height, dp(8))
        self._lbl.pos = self.pos


class NodePaletteChip(Button):
    """Tap or drag a node preset chip directly onto the NodeGraphCanvas."""

    def __init__(self, preset, card_overlay, **kwargs):
        self.preset = preset
        self.card_overlay = card_overlay
        col = preset["color"]
        super().__init__(
            text=f"+ {preset['label']}",
            size_hint=(None, None),
            size=(dp(106), dp(30)),
            font_size="11sp",
            bold=True,
            background_normal="",
            background_color=(col[0] * 0.25, col[1] * 0.25, col[2] * 0.25, 1.0),
            color=(0.95, 0.97, 1.0, 1.0),
            always_release=True,
            **kwargs,
        )
        with self.canvas.after:
            Color(*col)
            self._bdr = Line(rounded_rectangle=(self.x, self.y, self.width, self.height, dp(7)), width=1.2)
        self.bind(pos=self._sync, size=self._sync)
        self._start_pos = (0, 0)
        self._dragging = False
        self._ghost = None

    def _sync(self, *_a):
        self._bdr.rounded_rectangle = (self.x, self.y, self.width, self.height, dp(7))

    def on_touch_down(self, touch):
        if self.collide_point(*touch.pos):
            touch.grab(self)
            self._start_pos = touch.pos
            self._dragging = False
            return True
        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        if touch.grab_current is self:
            dist = ((touch.pos[0] - self._start_pos[0]) ** 2 + (touch.pos[1] - self._start_pos[1]) ** 2) ** 0.5
            if dist > dp(10):
                self._dragging = True
                if self._ghost is None:
                    self._ghost = _PaletteGhost(self.preset["label"], self.preset["color"])
                    self.card_overlay.add_widget(self._ghost)
                gx, gy = self.card_overlay.to_widget(*self.to_window(*touch.pos))
                self._ghost.pos = (gx - dp(58), gy - dp(17))
            return True
        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        if touch.grab_current is self:
            touch.ungrab(self)
            win_pos = self.to_window(*touch.pos)
            if self._ghost is not None:
                self.card_overlay.remove_widget(self._ghost)
                self._ghost = None
            if self._dragging:
                self._dragging = False
                self.card_overlay.drop_palette_preset(self.preset, win_pos)
            elif self.collide_point(*touch.pos):
                self.card_overlay.spawn_palette_preset(self.preset)
            return True
        return super().on_touch_up(touch)


class NodeScriptModal(ModalView):
    """Multi-line Python & Flow Node Inspector Modal."""

    def __init__(self, node_data, on_save, **kwargs):
        super().__init__(size_hint=(0.90, 0.78), auto_dismiss=True, **kwargs)
        self.node_data = node_data
        self.on_save_cb = on_save
        col = tuple(node_data.get("color", (0.02, 0.71, 0.83, 1.0)))

        root = BoxLayout(orientation="vertical", padding=dp(14), spacing=dp(8))
        with root.canvas.before:
            Color(0.08, 0.10, 0.15, 1.0)
            self._bg = RoundedRectangle(pos=root.pos, size=root.size, radius=[dp(16)])
            Color(*col)
            self._bdr = Line(rounded_rectangle=(root.x, root.y, root.width, root.height, dp(16)), width=1.6)
        root.bind(pos=self._sync_bg, size=self._sync_bg)

        lbl_head = Label(
            text=f"EDIT NODE [{node_data.get('kind', 'node').upper()}]",
            font_size="15sp",
            bold=True,
            color=col,
            size_hint_y=None,
            height=dp(30),
            halign="left",
        )
        lbl_head.bind(size=lbl_head.setter("text_size"))
        root.add_widget(lbl_head)

        row_lbl = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(38), spacing=dp(8))
        row_lbl.add_widget(Label(text="Label:", size_hint_x=0.22, font_size="12sp", color=(0.8, 0.85, 0.92, 1)))
        self.txt_label = TextInput(
            text=str(node_data.get("label", "")),
            multiline=False,
            font_size="13sp",
            background_color=(0.12, 0.14, 0.21, 1),
            foreground_color=(1, 1, 1, 1),
        )
        row_lbl.add_widget(self.txt_label)
        root.add_widget(row_lbl)

        self.txt_param = None
        if node_data.get("kind") == "condition":
            p_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(38), spacing=dp(8))
            p_row.add_widget(Label(text="If Expr:", size_hint_x=0.22, font_size="12sp", color=(0.95, 0.6, 1.0, 1)))
            self.txt_param = TextInput(
                text=str(node_data.get("condition", "bool(value)")),
                multiline=False,
                font_size="12sp",
                background_color=(0.12, 0.14, 0.21, 1),
                foreground_color=(1, 0.9, 1, 1),
            )
            p_row.add_widget(self.txt_param)
            root.add_widget(p_row)
        elif node_data.get("kind") == "ticker":
            p_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(38), spacing=dp(8))
            p_row.add_widget(Label(text="Sec (dt):", size_hint_x=0.22, font_size="12sp", color=(0.98, 0.72, 0.2, 1)))
            self.txt_param = TextInput(
                text=str(node_data.get("interval", 1.0)),
                multiline=False,
                font_size="12sp",
                background_color=(0.12, 0.14, 0.21, 1),
                foreground_color=(1, 0.95, 0.8, 1),
            )
            p_row.add_widget(self.txt_param)
            root.add_widget(p_row)

        snip_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(32), spacing=dp(6))
        presets = [
            ("+ Vibrate", 'if host and host.hardware:\n    host.hardware.vibrate(40)'),
            ("+ Output", 'state["last_output"] = str(value)\nlog(state["last_output"])'),
            ("+ Compass", 'if host and host.hardware:\n    h, _ = host.hardware.get_compass_heading()\n    state["last_output"] = f"{h:.0f}deg"'),
            ("+ World", 'from core.security import HostAPI\nHostAPI.dispatch_world_action({"move": "RIGHT"})'),
        ]
        for s_lbl, s_code in presets:
            b = Button(
                text=s_lbl,
                font_size="10sp",
                bold=True,
                background_normal="",
                background_color=(0.16, 0.22, 0.34, 1),
                color=(0.85, 0.95, 1, 1),
                always_release=True,
            )
            b.bind(on_release=lambda _x, c=s_code: self._insert_snippet(c))
            snip_row.add_widget(b)
        root.add_widget(snip_row)

        self.txt_script = TextInput(
            text=str(node_data.get("script", "")),
            multiline=True,
            font_size="12sp",
            background_color=(0.06, 0.08, 0.12, 1),
            foreground_color=(0.78, 0.96, 0.84, 1),
            size_hint_y=1,
        )
        root.add_widget(self.txt_script)

        foot = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(44), spacing=dp(8))
        btn_cancel = Button(
            text="CANCEL",
            size_hint_x=0.35,
            bold=True,
            background_normal="",
            background_color=(0.24, 0.26, 0.34, 1),
            always_release=True,
        )
        btn_cancel.bind(on_release=lambda *_: self.dismiss())
        foot.add_widget(btn_cancel)

        btn_ok = Button(
            text="APPLY NODE",
            size_hint_x=0.65,
            bold=True,
            background_normal="",
            background_color=ColorSystem.SUCCESS,
            always_release=True,
        )
        btn_ok.bind(on_release=self._save)
        foot.add_widget(btn_ok)
        root.add_widget(foot)
        self.add_widget(root)

    def _sync_bg(self, inst, _val):
        self._bg.pos = inst.pos
        self._bg.size = inst.size
        self._bdr.rounded_rectangle = (inst.x, inst.y, inst.width, inst.height, dp(16))

    def _insert_snippet(self, code):
        cur = self.txt_script.text.rstrip()
        self.txt_script.text = f"{cur}\n{code}".strip() if cur else code

    def _save(self, *_a):
        self.node_data["label"] = self.txt_label.text.strip() or self.node_data.get("label", "Node")
        self.node_data["script"] = self.txt_script.text
        if self.txt_param is not None:
            if self.node_data.get("kind") == "condition":
                self.node_data["condition"] = self.txt_param.text.strip() or "bool(value)"
            elif self.node_data.get("kind") == "ticker":
                try:
                    self.node_data["interval"] = max(0.1, float(self.txt_param.text.strip()))
                except Exception:
                    pass
        if self.on_save_cb:
            self.on_save_cb(self.node_data)
        self.dismiss()


class CodePeekModal(ModalView):
    """Live compiled Python OpenHubModule viewer for the current visual node graph."""

    def __init__(self, title, code_text, stats_text="", **kwargs):
        super().__init__(size_hint=(0.92, 0.82), auto_dismiss=True, **kwargs)
        root = BoxLayout(orientation="vertical", padding=dp(14), spacing=dp(8))
        with root.canvas.before:
            Color(0.06, 0.08, 0.12, 1.0)
            self._bg = RoundedRectangle(pos=root.pos, size=root.size, radius=[dp(16)])
            Color(0.02, 0.71, 0.83, 1.0)
            self._bdr = Line(rounded_rectangle=(root.x, root.y, root.width, root.height, dp(16)), width=1.4)
        root.bind(pos=self._sync, size=self._sync)

        lbl = Label(
            text=f"COMPILED PYTHON: {title} ({stats_text})",
            font_size="14sp",
            bold=True,
            color=(0.02, 0.71, 0.83, 1),
            size_hint_y=None,
            height=dp(30),
            halign="left",
        )
        lbl.bind(size=lbl.setter("text_size"))
        root.add_widget(lbl)

        txt = TextInput(
            text=code_text,
            readonly=True,
            font_size="11sp",
            background_color=(0.04, 0.05, 0.08, 1),
            foreground_color=(0.78, 0.94, 0.86, 1),
            size_hint_y=1,
        )
        root.add_widget(txt)

        btn_close = Button(
            text="CLOSE PREVIEW",
            size_hint_y=None,
            height=dp(42),
            bold=True,
            background_normal="",
            background_color=(0.20, 0.25, 0.36, 1),
            always_release=True,
        )
        btn_close.bind(on_release=lambda *_: self.dismiss())
        root.add_widget(btn_close)
        self.add_widget(root)

    def _sync(self, inst, _val):
        self._bg.pos = inst.pos
        self._bg.size = inst.size
        self._bdr.rounded_rectangle = (inst.x, inst.y, inst.width, inst.height, dp(16))


class GraphNodeWidget(FloatLayout):
    """Draggable, responsive-width node card with crisp Roboto-safe labels and IN/OUT sockets."""

    def __init__(self, node_data, graph_canvas, **kwargs):
        super().__init__(size_hint=(None, None), size=(dp(136), dp(68)), **kwargs)
        self.node_data = node_data
        self.graph_canvas = graph_canvas
        col = tuple(node_data.get("color", (0.02, 0.71, 0.83, 1.0)))
        self.accent = col

        with self.canvas.before:
            Color(0.09, 0.11, 0.17, 0.98)
            self._bg = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(9)])
            Color(col[0], col[1], col[2], 0.28)
            self._hdr = RoundedRectangle(pos=(self.x, self.top - dp(20)), size=(self.width, dp(20)), radius=[dp(9), dp(9), 0, 0])
            self._bdr_col = Color(*col)
            self._bdr = Line(rounded_rectangle=(self.x, self.y, self.width, self.height, dp(9)), width=1.4)
        self.bind(pos=self._sync, size=self._sync)

        self.lbl_title = Label(
            text="",
            font_size="10sp",
            bold=True,
            color=(0.96, 0.98, 1.0, 1.0),
            size_hint=(None, None),
            size=(self.width - dp(40), dp(20)),
            pos_hint={"x": 0.04, "top": 1.0},
            halign="left",
            valign="middle",
            shorten=True,
        )
        self.lbl_title.bind(size=self.lbl_title.setter("text_size"))
        self.add_widget(self.lbl_title)

        btn_edit = Button(
            text="E",
            size_hint=(None, None),
            size=(dp(18), dp(18)),
            pos_hint={"right": 0.84, "top": 0.98},
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.18, 0.22, 0.34, 0.95),
            color=(0.85, 0.95, 1.0, 1.0),
            always_release=True,
        )
        btn_edit.bind(on_release=lambda *_: self.graph_canvas.open_node_modal(self.node_data["id"]))
        self.add_widget(btn_edit)
        self.btn_edit = btn_edit

        btn_del = Button(
            text="X",
            size_hint=(None, None),
            size=(dp(18), dp(18)),
            pos_hint={"right": 0.98, "top": 0.98},
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.35, 0.14, 0.18, 0.95),
            color=(1.0, 0.75, 0.75, 1.0),
            always_release=True,
        )
        btn_del.bind(on_release=lambda *_: self.graph_canvas.remove_node(self.node_data["id"]))
        self.add_widget(btn_del)
        self.btn_del = btn_del

        self.lbl_sub = Label(
            text="",
            font_size="9sp",
            color=(0.72, 0.80, 0.92, 1.0),
            size_hint=(None, None),
            size=(self.width - dp(12), dp(20)),
            pos_hint={"center_x": 0.5, "y": 0.36},
            halign="center",
            valign="middle",
            shorten=True,
        )
        self.lbl_sub.bind(size=self.lbl_sub.setter("text_size"))
        self.add_widget(self.lbl_sub)

        self.btn_in = Button(
            text="> IN",
            size_hint=(None, None),
            size=(dp(44), dp(20)),
            pos_hint={"x": 0.04, "y": 0.05},
            font_size="9sp",
            bold=True,
            background_normal="",
            background_color=(0.14, 0.20, 0.30, 1.0),
            color=(0.65, 0.88, 1.0, 1.0),
            always_release=True,
        )
        self.btn_in.bind(on_release=lambda *_: self.graph_canvas.on_input_port_tap(self.node_data["id"]))
        self.add_widget(self.btn_in)

        self.btn_out = Button(
            text="OUT >",
            size_hint=(None, None),
            size=(dp(48), dp(20)),
            pos_hint={"right": 0.96, "y": 0.05},
            font_size="9sp",
            bold=True,
            background_normal="",
            background_color=(0.12, 0.28, 0.34, 1.0),
            color=(0.30, 0.95, 1.0, 1.0),
            always_release=True,
        )
        self.add_widget(self.btn_out)

        self._drag_offset = (0, 0)
        self._moved = False
        self._wire_dragging = False
        self._wire_start_pos = (0, 0)
        self.refresh_text()

    def set_wire_highlight(self, is_source=False, is_selected=False, is_drop_target=False):
        self.btn_out.background_color = (0.02, 0.71, 0.83, 1.0) if is_source else (0.12, 0.28, 0.34, 1.0)
        self.btn_out.color = (0.05, 0.06, 0.10, 1.0) if is_source else (0.30, 0.95, 1.0, 1.0)
        self.btn_in.background_color = (0.15, 0.72, 0.42, 1.0) if is_drop_target else (0.14, 0.20, 0.30, 1.0)
        self._bdr.width = 2.6 if (is_source or is_selected or is_drop_target) else 1.4

    def get_in_anchor(self):
        return (self.x + dp(3), self.y + dp(12))

    def get_out_anchor(self):
        return (self.right - dp(3), self.y + dp(12))

    def refresh_text(self):
        self.lbl_title.text = _clean_ascii(self.node_data.get("label", "Node"))
        kind = self.node_data.get("kind", "node")
        if kind == "condition":
            sub_txt = f"if {self.node_data.get('condition', 'value')}"
        elif kind == "ticker":
            sub_txt = f"every {self.node_data.get('interval', 1.0):g}s"
        else:
            raw_s = (self.node_data.get("script") or "").strip().splitlines()
            sub_txt = raw_s[0] if raw_s else (self.node_data.get("endpoint") or kind)
        self.lbl_sub.text = _clean_ascii(sub_txt)[:22]

    def _sync(self, *_a):
        self._bg.pos = self.pos
        self._bg.size = self.size
        self._hdr.pos = (self.x, self.top - dp(20))
        self._hdr.size = (self.width, dp(20))
        self._bdr.rounded_rectangle = (self.x, self.y, self.width, self.height, dp(9))
        self.lbl_title.size = (max(dp(36), self.width - dp(44)), dp(20))
        self.lbl_sub.size = (max(dp(40), self.width - dp(12)), dp(20))

    def on_touch_down(self, touch):
        if not self.collide_point(*touch.pos):
            return False
        if self.btn_out.collide_point(*touch.pos):
            touch.grab(self)
            self._wire_dragging = True
            self._wire_start_pos = touch.pos
            self.graph_canvas.begin_wire_drag(self.node_data["id"], touch.pos)
            return True
        for child in (self.btn_in, self.btn_edit, self.btn_del):
            if child.collide_point(*touch.pos):
                return super().on_touch_down(touch)
        touch.grab(self)
        self._wire_dragging = False
        self._drag_offset = (touch.x - self.x, touch.y - self.y)
        self._moved = False
        return True

    def on_touch_move(self, touch):
        if touch.grab_current is self:
            if self._wire_dragging:
                self.graph_canvas.update_wire_drag(touch.pos)
                return True
            nx = touch.x - self._drag_offset[0]
            ny = touch.y - self._drag_offset[1]
            max_x = max(self.graph_canvas.x, self.graph_canvas.right - self.width)
            max_y = max(self.graph_canvas.y, self.graph_canvas.top - self.height)
            nx = max(self.graph_canvas.x + dp(4), min(nx, max_x - dp(4)))
            ny = max(self.graph_canvas.y + dp(4), min(ny, max_y - dp(4)))
            self.pos = (nx, ny)
            w = max(1.0, self.graph_canvas.width - self.width - dp(8))
            h = max(1.0, self.graph_canvas.height - self.height - dp(8))
            self.node_data["rx"] = round((nx - self.graph_canvas.x - dp(4)) / w, 3)
            self.node_data["ry"] = round((ny - self.graph_canvas.y - dp(4)) / h, 3)
            self._moved = True
            self.graph_canvas.redraw_wires()
            return True
        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        if touch.grab_current is self:
            touch.ungrab(self)
            if self._wire_dragging:
                self._wire_dragging = False
                dist = ((touch.pos[0] - self._wire_start_pos[0]) ** 2 + (touch.pos[1] - self._wire_start_pos[1]) ** 2) ** 0.5
                if dist < dp(12):
                    self.graph_canvas.cancel_wire_drag()
                    self.graph_canvas.on_output_port_tap(self.node_data["id"])
                else:
                    self.graph_canvas.finish_wire_drag(touch.pos)
                return True
            if not self._moved:
                self.graph_canvas.select_node(self.node_data["id"])
            return True
        return super().on_touch_up(touch)


class NodeGraphCanvas(FloatLayout):
    """Scrollable 2D Interactive Node Graph Canvas with non-overlapping 3 columns + animated wire pulses."""

    def __init__(self, on_select_node=None, on_status=None, on_open_modal=None, **kwargs):
        super().__init__(size_hint_y=None, height=dp(320), **kwargs)
        self.nodes = []
        self.wires = []
        self.node_widgets = {}
        self.pending_wire_src = None
        self.selected_node_id = None
        self.hover_target_id = None
        self._drag_wire_src = None
        self._drag_wire_pos = None
        self._min_view_height = dp(300)
        self._pulse_phase = 0.0
        self._pulse_ev = None

        self.on_select_node_cb = on_select_node
        self.on_status_cb = on_status
        self.on_open_modal_cb = on_open_modal

        with self.canvas.before:
            Color(0.05, 0.06, 0.10, 1.0)
            self._bg = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(12)])
            Color(0.18, 0.24, 0.36, 0.85)
            self._bdr = Line(rounded_rectangle=(self.x, self.y, self.width, self.height, dp(12)), width=1.1)

        self.wire_layer = Widget(size_hint=(1, 1))
        self.add_widget(self.wire_layer)
        self.bind(pos=self._sync_layout, size=self._sync_layout)

    def set_viewport_height(self, vh):
        self._min_view_height = max(dp(220), vh)
        self._update_canvas_height()

    def _update_canvas_height(self):
        # Compute required virtual height based on max column count so cards never overlap
        col_buckets = [0, 0, 0]
        for n in self.nodes:
            rx = float(n.get("rx", 0.5))
            if rx < 0.28:
                col_buckets[0] += 1
            elif rx < 0.72:
                col_buckets[1] += 1
            else:
                col_buckets[2] += 1
        max_rows = max(col_buckets + [1])
        needed_h = max(self._min_view_height, max_rows * dp(86) + dp(16))
        if abs(self.height - needed_h) > 1.0:
            self.height = needed_h

    def _sync_layout(self, *_a):
        self._bg.pos = self.pos
        self._bg.size = self.size
        self._bdr.rounded_rectangle = (self.x, self.y, self.width, self.height, dp(12))
        self.reposition_nodes()

    def start_pulse_animation(self):
        if self._pulse_ev is None:
            self._pulse_ev = Clock.schedule_interval(self._tick_pulse, 1.0 / 24.0)

    def stop_pulse_animation(self):
        if self._pulse_ev is not None:
            self._pulse_ev.cancel()
            self._pulse_ev = None

    def _tick_pulse(self, dt):
        if not self.wires or not self.parent:
            return
        self._pulse_phase = (self._pulse_phase + dt * 0.55) % 1.0
        self.redraw_wires()

    def set_graph(self, nodes, wires):
        for w in list(self.node_widgets.values()):
            self.remove_widget(w)
        self.node_widgets.clear()
        self.nodes = nodes
        self.wires = wires
        self.pending_wire_src = None
        self.selected_node_id = nodes[0]["id"] if nodes else None
        for n in self.nodes:
            nw = GraphNodeWidget(n, self)
            self.node_widgets[n["id"]] = nw
            self.add_widget(nw)
        self._update_canvas_height()
        self.reposition_nodes()
        self.refresh_highlights()

    def tidy_layout(self):
        auto_layout_nodes(self.nodes, self.wires)
        self._update_canvas_height()
        self.reposition_nodes()
        if self.on_status_cb:
            self.on_status_cb("Auto-arranged nodes into 3 clean columns.")

    def reposition_nodes(self):
        if self.width <= dp(20) or self.height <= dp(20):
            return
        # Dynamically size node cards so 3 columns fit side-by-side even on narrow phones
        col_w = min(dp(146), max(dp(94), (self.width - dp(28)) / 3.25))
        for n in self.nodes:
            nw = self.node_widgets.get(n["id"])
            if not nw:
                continue
            nw.size = (col_w, dp(68))
            avail_w = max(dp(20), self.width - nw.width - dp(8))
            avail_h = max(dp(20), self.height - nw.height - dp(8))
            rx = max(0.0, min(1.0, float(n.get("rx", 0.2))))
            ry = max(0.0, min(1.0, float(n.get("ry", 0.5))))
            nw.pos = (self.x + dp(4) + rx * avail_w, self.y + dp(4) + ry * avail_h)
        self.redraw_wires()

    def redraw_wires(self):
        self.wire_layer.canvas.clear()
        with self.wire_layer.canvas:
            Color(0.16, 0.22, 0.34, 0.42)
            step = dp(28)
            if self.width > dp(40) and self.height > dp(40):
                gx = self.x + dp(14)
                while gx < self.right - dp(10):
                    gy = self.y + dp(14)
                    while gy < self.top - dp(10):
                        Ellipse(pos=(gx - dp(1), gy - dp(1)), size=(dp(2), dp(2)))
                        gy += step
                    gx += step

            for idx, edge in enumerate(self.wires):
                if len(edge) != 2:
                    continue
                src_w = self.node_widgets.get(edge[0])
                dst_w = self.node_widgets.get(edge[1])
                if not src_w or not dst_w:
                    continue
                x1, y1 = src_w.get_out_anchor()
                x2, y2 = dst_w.get_in_anchor()
                dx = max(dp(28), abs(x2 - x1) * 0.48)
                cx1, cy1 = x1 + dx, y1
                cx2, cy2 = x2 - dx, y2
                Color(*src_w.accent)
                Line(bezier=[x1, y1, cx1, cy1, cx2, cy2, x2, y2], width=1.8)
                Ellipse(pos=(x1 - dp(3), y1 - dp(3)), size=(dp(6), dp(6)))
                Ellipse(pos=(x2 - dp(3), y2 - dp(3)), size=(dp(6), dp(6)))

                # Animated signal pulse bead sliding along cubic Bezier wire
                t = (self._pulse_phase + idx * 0.19) % 1.0
                mt = 1.0 - t
                px = (mt ** 3) * x1 + 3 * (mt ** 2) * t * cx1 + 3 * mt * (t ** 2) * cx2 + (t ** 3) * x2
                py = (mt ** 3) * y1 + 3 * (mt ** 2) * t * cy1 + 3 * mt * (t ** 2) * cy2 + (t ** 3) * y2
                Color(1.0, 1.0, 1.0, 0.92)
                Ellipse(pos=(px - dp(3), py - dp(3)), size=(dp(6), dp(6)))

            if self._drag_wire_src and self._drag_wire_pos:
                src_w = self.node_widgets.get(self._drag_wire_src)
                if src_w:
                    x1, y1 = src_w.get_out_anchor()
                    x2, y2 = self._drag_wire_pos
                    dx = max(dp(28), abs(x2 - x1) * 0.45)
                    Color(0.30, 0.98, 1.0, 0.95)
                    Line(bezier=[x1, y1, x1 + dx, y1, x2 - dx, y2, x2, y2], width=2.4)
                    Ellipse(pos=(x2 - dp(4.5), y2 - dp(4.5)), size=(dp(9), dp(9)))

    def refresh_highlights(self):
        for nid, nw in self.node_widgets.items():
            nw.set_wire_highlight(
                is_source=(nid == self.pending_wire_src or nid == self._drag_wire_src),
                is_selected=(nid == self.selected_node_id),
                is_drop_target=(nid == self.hover_target_id),
            )

    def begin_wire_drag(self, src_id, pos):
        self._drag_wire_src = src_id
        self._drag_wire_pos = pos
        self.hover_target_id = None
        self.refresh_highlights()
        self.redraw_wires()

    def update_wire_drag(self, pos):
        self._drag_wire_pos = pos
        target = None
        for nid, nw in self.node_widgets.items():
            if nid != self._drag_wire_src and nw.collide_point(*pos):
                target = nid
                break
        if target != self.hover_target_id:
            self.hover_target_id = target
            self.refresh_highlights()
        self.redraw_wires()

    def cancel_wire_drag(self):
        self._drag_wire_src = None
        self._drag_wire_pos = None
        self.hover_target_id = None
        self.refresh_highlights()
        self.redraw_wires()

    def finish_wire_drag(self, pos):
        src_id = self._drag_wire_src
        target_id = None
        for nid, nw in self.node_widgets.items():
            if nid != src_id and nw.collide_point(*pos):
                target_id = nid
                break
        self.cancel_wire_drag()
        if src_id and target_id:
            self.toggle_wire(src_id, target_id)

    def toggle_wire(self, src_id, dst_id):
        if src_id == dst_id:
            return
        pair = [src_id, dst_id]
        if pair in self.wires:
            self.wires.remove(pair)
            msg = f"Removed wire {src_id} -> {dst_id}."
        else:
            self.wires.append(pair)
            msg = f"Wired {src_id} -> {dst_id}!"
        self.redraw_wires()
        if self.on_status_cb:
            self.on_status_cb(msg)

    def on_output_port_tap(self, node_id):
        if self.pending_wire_src == node_id:
            self.pending_wire_src = None
            if self.on_status_cb:
                self.on_status_cb("Wire cancelled.")
        else:
            self.pending_wire_src = node_id
            if self.on_status_cb:
                self.on_status_cb("Tap target node's '> IN' (or drag 'OUT >' onto node).")
        self.refresh_highlights()

    def on_input_port_tap(self, target_id):
        if not self.pending_wire_src:
            before = len(self.wires)
            self.wires[:] = [w for w in self.wires if w[1] != target_id]
            removed = before - len(self.wires)
            self.redraw_wires()
            if self.on_status_cb:
                self.on_status_cb(
                    f"Disconnected {removed} wire(s)." if removed else "Drag 'OUT >' onto a node to wire."
                )
            return
        src = self.pending_wire_src
        self.pending_wire_src = None
        self.toggle_wire(src, target_id)
        self.refresh_highlights()

    def select_node(self, node_id):
        self.selected_node_id = node_id
        self.refresh_highlights()
        if self.on_select_node_cb:
            self.on_select_node_cb(node_id)

    def open_node_modal(self, node_id):
        self.select_node(node_id)
        if self.on_open_modal_cb:
            self.on_open_modal_cb(node_id)

    def remove_node(self, node_id):
        self.nodes[:] = [n for n in self.nodes if n["id"] != node_id]
        self.wires[:] = [w for w in self.wires if w[0] != node_id and w[1] != node_id]
        nw = self.node_widgets.pop(node_id, None)
        if nw:
            self.remove_widget(nw)
        if self.pending_wire_src == node_id:
            self.pending_wire_src = None
        if self.selected_node_id == node_id:
            self.selected_node_id = self.nodes[0]["id"] if self.nodes else None
        self._update_canvas_height()
        self.redraw_wires()
        self.refresh_highlights()
        if self.on_select_node_cb and self.selected_node_id:
            self.on_select_node_cb(self.selected_node_id)

    def add_node_from_preset(self, preset, rx=None, ry=None):
        by_kind = {s["kind"]: s for s in WIDGET_CATALOG}
        cat = by_kind.get(preset["kind"], by_kind["button"])
        used = {n["id"] for n in self.nodes}
        idx = len(self.nodes) + 1
        while f"n{idx}" in used:
            idx += 1
        nid = f"n{idx}"
        if rx is None or ry is None:
            role = preset.get("role", "logic")
            col_rx = 0.0 if role == "input" else (1.0 if role == "action" else 0.5)
            col_ry = max(0.05, 0.95 - (len(self.nodes) % 4) * 0.25)
            rx, ry = col_rx, col_ry
        node_spec = {
            "id": nid,
            "kind": preset.get("kind", cat["kind"]),
            "kivy_module": cat["kivy_module"],
            "kivy_class": cat["kivy_class"],
            "lsystem_type": cat["lsystem_type"],
            "is_container": False,
            "label": _clean_ascii(preset["label"]),
            "endpoint": cat["default_endpoint"],
            "script": preset["script"],
            "color": preset["color"],
            "role": preset.get("role", "logic"),
            "rx": round(max(0.0, min(1.0, rx)), 3),
            "ry": round(max(0.0, min(1.0, ry)), 3),
        }
        if preset.get("ui_hidden"):
            node_spec["ui_hidden"] = True
        if preset.get("interval") is not None:
            node_spec["interval"] = preset["interval"]
        if preset.get("condition"):
            node_spec["condition"] = preset["condition"]
        if preset.get("module_id"):
            node_spec["module_id"] = preset["module_id"]

        self.nodes.append(node_spec)
        nw = GraphNodeWidget(node_spec, self)
        self.node_widgets[nid] = nw
        self.add_widget(nw)
        self._update_canvas_height()
        self.reposition_nodes()
        self.select_node(nid)
        return node_spec


class WidgetCardOverlay(FloatLayout):
    """
    Spatial expanded Widget Card overlay anchored onto LauncherScreen.root_float.
    - Morphs from tapped AppIconWidget -> expanded card
    - Flips cleanly between Live Front Face & Scrollable 3-Column Node Graph
    """

    def __init__(self, descriptor, launcher_screen, source_widget=None, **kwargs):
        super().__init__(size_hint=(1, 1), **kwargs)
        self.descriptor = descriptor
        self.launcher_screen = launcher_screen
        self.app_manager = launcher_screen.app_manager
        self.source_widget = source_widget
        self.is_flipped = False
        self.is_flipping = False
        self.back_mode = "pcb"  # "pcb" (Wireworld+ circuit) or "nodes" (AST node graph)
        self._internal_ca_ev = None
        self._open_anim = None
        self.live_widget = None
        self._loaded_inspector_script = None

        self.meta = ColorSystem.get_icon_meta(descriptor.id, descriptor.category, descriptor.is_scratch)
        self.nodes, self.wires = load_node_graph(descriptor, self.app_manager.module_mgr)
        self.internal_engine = load_tile_circuit(descriptor, self.nodes, self.wires)
        self.internal_engine.hardware_getter = lambda: self.app_manager.hardware

        with self.canvas.before:
            self._scrim_col = Color(0.02, 0.03, 0.05, 0.0)
            self._scrim = RoundedRectangle(pos=self.pos, size=self.size, radius=[0])
        self.bind(pos=self._sync_scrim, size=self._sync_scrim)

        self.card_frame = BoxLayout(
            orientation="vertical",
            size_hint=(None, None),
            padding=dp(12),
            spacing=dp(7),
        )
        with self.card_frame.canvas.before:
            Color(0.08, 0.09, 0.14, 0.99)
            self._card_bg = RoundedRectangle(pos=self.card_frame.pos, size=self.card_frame.size, radius=[dp(22)])
            self._card_bdr_col = Color(*self.meta["border"])
            self._card_bdr = Line(
                rounded_rectangle=(self.card_frame.x, self.card_frame.y, self.card_frame.width, self.card_frame.height, dp(22)),
                width=1.8,
            )
        self.card_frame.bind(pos=self._sync_card, size=self._sync_card)

        header = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(40), spacing=dp(6))
        self.lbl_card_title = Label(
            text=f"{self.meta.get('badge', 'APP')}  {descriptor.name}",
            font_size="15sp",
            bold=True,
            color=ColorSystem.TEXT_PRIMARY,
            halign="left",
            valign="middle",
            size_hint_x=0.46,
            shorten=True,
        )
        self.lbl_card_title.bind(size=self.lbl_card_title.setter("text_size"))
        header.add_widget(self.lbl_card_title)

        self.btn_flip = Button(
            text="FLIP PCB",
            size_hint_x=0.22,
            font_size="11sp",
            bold=True,
            background_normal="",
            background_color=(0.18, 0.24, 0.42, 1.0),
            color=ColorSystem.PRIMARY,
            always_release=True,
        )
        self.btn_flip.bind(on_release=lambda *_: self.flip())
        header.add_widget(self.btn_flip)

        self.btn_fullscreen = Button(
            text="FULL",
            size_hint_x=0.20,
            font_size="11sp",
            bold=True,
            background_normal="",
            background_color=(0.14, 0.22, 0.24, 1.0),
            color=(0.70, 0.95, 0.85, 1.0),
            always_release=True,
        )
        self.btn_fullscreen.bind(on_release=self._open_fullscreen)
        header.add_widget(self.btn_fullscreen)

        btn_close = Button(
            text="X",
            size_hint_x=0.12,
            font_size="12sp",
            bold=True,
            background_normal="",
            background_color=(0.30, 0.14, 0.16, 1.0),
            color=(1.0, 0.82, 0.82, 1.0),
            always_release=True,
        )
        btn_close.bind(on_release=lambda *_: self.dismiss())
        header.add_widget(btn_close)
        self.card_frame.add_widget(header)

        self.face_holder = BoxLayout(orientation="vertical", size_hint=(1, 1))
        self.card_frame.add_widget(self.face_holder)

        self.front_face = self._build_front_face()
        self.back_face = self._build_back_face()
        self.face_holder.add_widget(self.front_face)

        self.add_widget(self.card_frame)
        self.bind(pos=self._on_parent_resize, size=self._on_parent_resize)

    def _sync_scrim(self, *_a):
        self._scrim.pos = self.pos
        self._scrim.size = self.size

    def _sync_card(self, *_a):
        self._card_bg.pos = self.card_frame.pos
        self._card_bg.size = self.card_frame.size
        self._card_bdr.rounded_rectangle = (
            self.card_frame.x,
            self.card_frame.y,
            self.card_frame.width,
            self.card_frame.height,
            dp(22),
        )

    def _target_card_geometry(self):
        pw = ph = ox = oy = 0.0
        for container in (
            self.parent,
            getattr(self.launcher_screen, "root_float", None),
            self.launcher_screen,
            self,
        ):
            if container is not None and container.width > dp(120) and container.height > dp(120):
                ox, oy = (self.x, self.y) if container is self else container.pos
                pw, ph = container.width, container.height
                break
        if pw <= dp(120) or ph <= dp(120):
            ox, oy, pw, ph = 0.0, 0.0, dp(440), dp(860)
        tw = min(dp(760), max(dp(300), pw * 0.92))
        th = min(dp(800), max(dp(440), ph * 0.84))
        tx = ox + (pw - tw) * 0.5
        ty = oy + (ph - th) * 0.5
        return (tx, ty, tw, th)

    def _on_parent_resize(self, *_a):
        if self._open_anim is not None:
            Animation.cancel_all(self.card_frame)
            self._open_anim = None
        if not self.is_flipping:
            tx, ty, tw, th = self._target_card_geometry()
            self.card_frame.pos = (tx, ty)
            self.card_frame.size = (tw, th)

    def open_animated(self):
        if self.parent is not None and self.parent.width > dp(120) and self.parent.height > dp(120):
            self.pos = self.parent.pos
            self.size = self.parent.size
        tx, ty, tw, th = self._target_card_geometry()
        Animation.cancel_all(self.card_frame)
        self._open_anim = None
        if self.source_widget is not None:
            sx, sy = self.source_widget.to_window(*self.source_widget.pos)
            lx, ly = self.to_widget(sx, sy)
            self.card_frame.pos = (lx, ly)
            self.card_frame.size = self.source_widget.size
        else:
            self.card_frame.size = (tw * 0.45, th * 0.45)
            self.card_frame.pos = (tx + (tw - self.card_frame.width) * 0.5, ty + (th - self.card_frame.height) * 0.5)

        Animation(a=0.82, duration=0.18).start(self._scrim_col)
        anim = Animation(pos=(tx, ty), size=(tw, th), duration=0.22, t="out_cubic")

        def _on_open_done(*_a):
            if self._open_anim is anim:
                self._open_anim = None
            if not self.is_flipping:
                fx, fy, fw, fh = self._target_card_geometry()
                self.card_frame.pos = (fx, fy)
                self.card_frame.size = (fw, fh)

        anim.bind(on_complete=_on_open_done)
        self._open_anim = anim
        anim.start(self.card_frame)

    def _build_front_face(self):
        box = BoxLayout(orientation="vertical", spacing=dp(6))
        self.front_viewport = BoxLayout(orientation="vertical", size_hint=(1, 1))
        box.add_widget(self.front_viewport)
        self._load_live_front_module()

        hint = Label(
            text="Live interactive widget card  |  Tap FLIP PCB to wire internals",
            font_size="10sp",
            color=ColorSystem.TEXT_MUTED,
            size_hint_y=None,
            height=dp(18),
        )
        box.add_widget(hint)
        return box

    def _load_live_front_module(self):
        self._pause_live_widget()
        self.front_viewport.clear_widgets()
        try:
            root_dir = self.launcher_screen.app_manager.module_mgr.root_dir
            host_api = HostAPI(
                module_id=self.descriptor.id,
                trust_level=self.descriptor.trust_level,
                hardware_bridge=self.app_manager.hardware,
                storage_root=os.path.dirname(root_dir),
            )
            if is_pcb_circuit_file(getattr(self.descriptor, "entrypoint", "")):
                widget = PCBChipModuleWidget(
                    engine=self.internal_engine,
                    title=self.descriptor.name,
                    descriptor=self.descriptor,
                    host_api=host_api,
                    owns_clock=True,
                    on_engine_mutated=self._on_front_chip_mutated,
                )
            else:
                widget = ModuleLoader.load_module_widget(self.descriptor, host_api, safe=True)
            self.live_widget = widget
            self.front_viewport.add_widget(widget)
            if hasattr(widget, "on_resume"):
                widget.on_resume()
        except Exception as e:
            self.front_viewport.add_widget(Label(text=f"Card preview error: {e}", color=(1, 0.5, 0.5, 1)))

    def _build_back_face(self):
        back = BoxLayout(orientation="vertical", spacing=dp(5))

        # Mode switch strip: Fractal Wireworld+ PCB <-> Classic AST Node Graph
        mode_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(28), spacing=dp(6))
        self.btn_mode_pcb = Button(
            text="WIREWORLD PCB",
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.10, 0.34, 0.28, 1.0),
            color=(0.20, 0.96, 0.80, 1.0),
            always_release=True,
        )
        self.btn_mode_pcb.bind(on_release=lambda *_: self.set_back_mode("pcb"))
        mode_row.add_widget(self.btn_mode_pcb)

        self.btn_mode_nodes = Button(
            text="NODE GRAPH",
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.14, 0.16, 0.24, 1.0),
            color=(0.75, 0.80, 0.90, 1.0),
            always_release=True,
        )
        self.btn_mode_nodes.bind(on_release=lambda *_: self.set_back_mode("nodes"))
        mode_row.add_widget(self.btn_mode_nodes)
        back.add_widget(mode_row)

        self.back_mode_holder = BoxLayout(orientation="vertical", size_hint=(1, 1))
        back.add_widget(self.back_mode_holder)

        self.pcb_subview = self._build_pcb_subview()
        self.nodes_subview = self._build_nodes_subview()
        self.set_back_mode(self.back_mode)
        return back

    def _build_pcb_subview(self):
        box = BoxLayout(orientation="vertical", spacing=dp(5))
        chip_getter = getattr(self.app_manager.module_mgr, "list_pcb_chips", None)
        self.pcb_panel = WireworldPCBPanel(
            engine=self.internal_engine,
            on_hz_change=self._on_internal_hz_change,
            chip_library_getter=chip_getter,
            show_app_actions=False,
            root_label=self.descriptor.name,
        )
        box.add_widget(self.pcb_panel)

        foot = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(38), spacing=dp(5))
        btn_apply_pcb = Button(
            text="SAVE & APPLY PCB",
            size_hint_x=0.44,
            font_size="11sp",
            bold=True,
            background_normal="",
            background_color=ColorSystem.SUCCESS,
            color=(1, 1, 1, 1),
            always_release=True,
        )
        btn_apply_pcb.bind(on_release=lambda *_: self.save_and_apply_circuit())
        foot.add_widget(btn_apply_pcb)

        btn_new_chip = Button(
            text="NEW CHIP",
            size_hint_x=0.24,
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.12, 0.34, 0.42, 1.0),
            color=(0.30, 0.98, 1.0, 1.0),
            always_release=True,
        )
        btn_new_chip.bind(on_release=lambda *_: self.prompt_save_as_chip())
        foot.add_widget(btn_new_chip)

        btn_code = Button(
            text="CODE",
            size_hint_x=0.16,
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.18, 0.24, 0.36, 1.0),
            color=ColorSystem.PRIMARY,
            always_release=True,
        )
        btn_code.bind(on_release=lambda *_: self.open_code_peek())
        foot.add_widget(btn_code)

        btn_studio = Button(
            text="STUDIO",
            size_hint_x=0.16,
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.20, 0.24, 0.36, 1.0),
            color=ColorSystem.PRIMARY,
            always_release=True,
        )
        btn_studio.bind(on_release=self._open_in_studio)
        foot.add_widget(btn_studio)
        box.add_widget(foot)
        return box

    def _build_nodes_subview(self):
        back = BoxLayout(orientation="vertical", spacing=dp(5))

        # 0. AI Prompt-to-Nodes Synthesizer Bar
        ai_bar = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(32), spacing=dp(5))
        self.txt_ai_prompt = TextInput(
            hint_text="AI wire: e.g. vibrate if slider > 70 or clock 2s compass...",
            multiline=False,
            font_size="11sp",
            size_hint_x=0.78,
            background_color=(0.10, 0.13, 0.20, 1.0),
            foreground_color=(0.95, 0.98, 1.0, 1.0),
        )
        self.txt_ai_prompt.bind(on_text_validate=lambda *_: self.prompt_add_nodes(self.txt_ai_prompt.text))
        ai_bar.add_widget(self.txt_ai_prompt)

        self.btn_ai_wire = Button(
            text="AI WIRE",
            size_hint_x=0.22,
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.38, 0.24, 0.68, 1.0),
            color=(1, 1, 1, 1),
            always_release=True,
        )
        self.btn_ai_wire.bind(on_release=lambda *_: self.prompt_add_nodes(self.txt_ai_prompt.text))
        ai_bar.add_widget(self.btn_ai_wire)
        back.add_widget(ai_bar)

        # 1. Node Palette Strip
        pal_scroll = ScrollView(size_hint_y=None, height=dp(36), do_scroll_y=False, do_scroll_x=True)
        pal_row = BoxLayout(orientation="horizontal", size_hint_x=None, spacing=dp(6), padding=[dp(2), dp(2)])
        pal_row.bind(minimum_width=pal_row.setter("width"))
        for preset in NODE_PALETTE:
            pal_row.add_widget(NodePaletteChip(preset=preset, card_overlay=self))
        pal_scroll.add_widget(pal_row)
        back.add_widget(pal_scroll)

        # 2. Scrollable 2D Visual Node Canvas (Zero Overlap!)
        self.graph_scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False, do_scroll_y=True)
        self.graph_canvas = NodeGraphCanvas(
            on_select_node=self._on_node_selected,
            on_status=self._set_back_status,
            on_open_modal=self._open_node_script_modal,
        )
        self.graph_scroll.bind(height=lambda _i, h: self.graph_canvas.set_viewport_height(h))
        self.graph_canvas.set_graph(self.nodes, self.wires)
        self.graph_scroll.add_widget(self.graph_canvas)
        back.add_widget(self.graph_scroll)

        # 3. Quick Node Inspector Row
        insp = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(34), spacing=dp(5))
        self.txt_node_label = TextInput(
            hint_text="Node label...",
            multiline=False,
            font_size="11sp",
            size_hint_x=0.30,
            background_color=(0.12, 0.15, 0.22, 1.0),
            foreground_color=(0.95, 0.98, 1.0, 1.0),
        )
        self.txt_node_label.bind(on_text_validate=self._apply_inspector_edit)
        insp.add_widget(self.txt_node_label)

        self.txt_node_script = TextInput(
            hint_text="Python action...",
            multiline=False,
            font_size="11sp",
            size_hint_x=0.40,
            background_color=(0.12, 0.15, 0.22, 1.0),
            foreground_color=(0.75, 0.96, 0.85, 1.0),
        )
        self.txt_node_script.bind(on_text_validate=self._apply_inspector_edit)
        insp.add_widget(self.txt_node_script)

        btn_set = Button(
            text="SET",
            size_hint_x=0.14,
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.24, 0.34, 0.56, 1.0),
            color=(1, 1, 1, 1),
            always_release=True,
        )
        btn_set.bind(on_release=self._apply_inspector_edit)
        insp.add_widget(btn_set)

        btn_modal = Button(
            text="EDIT PY",
            size_hint_x=0.16,
            font_size="10sp",
            bold=True,
            background_normal="",
            background_color=(0.30, 0.22, 0.48, 1.0),
            color=(0.92, 0.86, 1.0, 1.0),
            always_release=True,
        )
        btn_modal.bind(on_release=lambda *_: self._open_node_script_modal(self.graph_canvas.selected_node_id))
        insp.add_widget(btn_modal)
        back.add_widget(insp)

        self.lbl_back_status = Label(
            text="Drag 'OUT >' onto any node to wire  |  Tap 'E' for Python script",
            font_size="10sp",
            color=(0.70, 0.88, 0.96, 1.0),
            size_hint_y=None,
            height=dp(16),
            halign="left",
            valign="middle",
        )
        self.lbl_back_status.bind(size=self.lbl_back_status.setter("text_size"))
        back.add_widget(self.lbl_back_status)

        foot = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(40), spacing=dp(6))
        btn_save = Button(
            text="SAVE & APPLY",
            size_hint_x=0.43,
            font_size="12sp",
            bold=True,
            background_normal="",
            background_color=ColorSystem.SUCCESS,
            color=(1, 1, 1, 1),
            always_release=True,
        )
        btn_save.bind(on_release=lambda *_: self.save_and_apply_graph())
        foot.add_widget(btn_save)

        btn_tidy = Button(
            text="TIDY",
            size_hint_x=0.17,
            font_size="11sp",
            bold=True,
            background_normal="",
            background_color=(0.16, 0.22, 0.34, 1.0),
            color=(0.82, 0.92, 1.0, 1.0),
            always_release=True,
        )
        btn_tidy.bind(on_release=lambda *_: self.graph_canvas.tidy_layout())
        foot.add_widget(btn_tidy)

        btn_code = Button(
            text="CODE",
            size_hint_x=0.18,
            font_size="11sp",
            bold=True,
            background_normal="",
            background_color=(0.18, 0.24, 0.36, 1.0),
            color=ColorSystem.PRIMARY,
            always_release=True,
        )
        btn_code.bind(on_release=lambda *_: self.open_code_peek())
        foot.add_widget(btn_code)

        btn_studio = Button(
            text="STUDIO",
            size_hint_x=0.22,
            font_size="11sp",
            bold=True,
            background_normal="",
            background_color=(0.20, 0.24, 0.36, 1.0),
            color=ColorSystem.PRIMARY,
            always_release=True,
        )
        btn_studio.bind(on_release=self._open_in_studio)
        foot.add_widget(btn_studio)
        back.add_widget(foot)

        if self.nodes:
            self._on_node_selected(self.nodes[0]["id"])
        return back

    def set_back_mode(self, mode):
        target = "nodes" if mode == "nodes" else "pcb"
        self.back_mode = target
        self.back_mode_holder.clear_widgets()
        if target == "pcb":
            self.back_mode_holder.add_widget(self.pcb_subview)
            self.btn_mode_pcb.background_color = (0.10, 0.34, 0.28, 1.0)
            self.btn_mode_pcb.color = (0.20, 0.96, 0.80, 1.0)
            self.btn_mode_nodes.background_color = (0.14, 0.16, 0.24, 1.0)
            self.btn_mode_nodes.color = (0.75, 0.80, 0.90, 1.0)
            if self.is_flipped:
                self.graph_canvas.stop_pulse_animation()
                self._start_internal_ca()
                self.lbl_card_title.text = f"{self.descriptor.name} PCB"
                self._card_bdr_col.rgb = (0.15, 0.85, 0.65)
            self.pcb_panel.refresh()
        else:
            self.back_mode_holder.add_widget(self.nodes_subview)
            self.btn_mode_nodes.background_color = (0.28, 0.20, 0.52, 1.0)
            self.btn_mode_nodes.color = (0.90, 0.86, 1.0, 1.0)
            self.btn_mode_pcb.background_color = (0.14, 0.16, 0.24, 1.0)
            self.btn_mode_pcb.color = (0.75, 0.80, 0.90, 1.0)
            self._stop_internal_ca()
            if self.is_flipped:
                self.graph_canvas.set_viewport_height(self.graph_scroll.height or dp(300))
                self.graph_canvas.start_pulse_animation()
                Clock.schedule_once(lambda _dt: self.graph_canvas.reposition_nodes(), 0.05)
                self.lbl_card_title.text = f"{self.descriptor.name} Nodes"
                self._card_bdr_col.rgb = (0.54, 0.36, 0.96)

    def _on_internal_hz_change(self, hz):
        self.internal_engine.tick_hz = float(hz)
        if self._internal_ca_ev is not None:
            self._start_internal_ca()

    def _tick_internal_ca(self, _dt):
        if self.is_flipped and self.back_mode == "pcb" and self.internal_engine.running:
            self.internal_engine.step()
            self.pcb_panel.canvas_view.redraw()

    def _start_internal_ca(self):
        self._stop_internal_ca()
        interval = 1.0 / max(1.0, float(self.internal_engine.tick_hz))
        self._internal_ca_ev = Clock.schedule_interval(self._tick_internal_ca, interval)

    def _stop_internal_ca(self):
        if self._internal_ca_ev is not None:
            self._internal_ca_ev.cancel()
            self._internal_ca_ev = None

    def _set_back_status(self, msg):
        if hasattr(self, "lbl_back_status"):
            self.lbl_back_status.text = _clean_ascii(msg)

    def _on_node_selected(self, node_id):
        for n in self.nodes:
            if n["id"] == node_id:
                self.txt_node_label.text = str(n.get("label", ""))
                flat = (n.get("script") or "").replace("\n", " ; ")
                self._loaded_inspector_script = flat
                self.txt_node_script.text = flat
                break

    def _open_node_script_modal(self, node_id):
        for n in self.nodes:
            if n["id"] == node_id:
                def _on_saved(updated):
                    nw = self.graph_canvas.node_widgets.get(updated["id"])
                    if nw:
                        nw.refresh_text()
                    self._on_node_selected(updated["id"])
                    self._set_back_status(f"Saved script on '{updated['label']}'.")

                NodeScriptModal(n, on_save=_on_saved).open()
                break

    def _apply_inspector_edit(self, *_a):
        nid = self.graph_canvas.selected_node_id
        if not nid:
            return
        for n in self.nodes:
            if n["id"] == nid:
                new_label = self.txt_node_label.text.strip()
                if new_label:
                    n["label"] = _clean_ascii(new_label)
                raw_script = self.txt_node_script.text
                if raw_script != self._loaded_inspector_script and raw_script.strip():
                    parts = [part for part in raw_script.split(" ; ") if part.strip()]
                    n["script"] = "\n".join(parts)
                    self._loaded_inspector_script = raw_script
                nw = self.graph_canvas.node_widgets.get(nid)
                if nw:
                    nw.refresh_text()
                self._set_back_status(f"Updated '{n['label']}'.")
                break

    def prompt_add_nodes(self, prompt_text, use_llm=True):
        """Synthesize and wire a node chain from a short prompt (LLM + deterministic fallback)."""
        clean = (prompt_text or "").strip()
        if not clean:
            return

        def _apply_chain(presets):
            added_ids = []
            for preset in presets:
                spec = self.graph_canvas.add_node_from_preset(preset)
                added_ids.append(spec["id"])
            for i in range(len(added_ids) - 1):
                self.graph_canvas.toggle_wire(added_ids[i], added_ids[i + 1])
            self.graph_canvas.tidy_layout()
            if hasattr(self, "txt_ai_prompt"):
                self.txt_ai_prompt.text = ""
            self._set_back_status(f"AI added & wired {len(added_ids)} nodes.")

        if not use_llm:
            _apply_chain(synthesize_nodes_from_prompt(clean))
            return

        self.btn_ai_wire.disabled = True
        self._set_back_status("Synthesizing node chain...")
        sys_p = (
            'Convert the user request into a small JSON list of OpenHub node keys from '
            '["button","slider","toggle","input","ticker","condition","sensor","llm","vibrate","torch","world_step","gauge","label"]. '
            'Optionally include objects like {"ptype":"condition","condition":"float(value)>70","label":"If >70"}. Reply JSON only.'
        )

        def _worker():
            presets_by_type = {p["ptype"]: p for p in NODE_PALETTE}
            chosen = []
            text, _ = LLMRouter().generate(f"Request: {clean}", system_prompt=sys_p, fallback=True)
            if text:
                try:
                    m = re.search(r"\[.*\]", text, re.DOTALL)
                    if m:
                        arr = json.loads(m.group(0))
                        for item in arr[:5]:
                            if isinstance(item, str) and item in presets_by_type:
                                chosen.append(copy.deepcopy(presets_by_type[item]))
                            elif isinstance(item, dict) and item.get("ptype") in presets_by_type:
                                base = copy.deepcopy(presets_by_type[item["ptype"]])
                                base.update({k: v for k, v in item.items() if k in ("label", "condition", "interval", "script")})
                                chosen.append(base)
                except Exception:
                    chosen = []
            if len(chosen) < 2:
                chosen = synthesize_nodes_from_prompt(clean)

            def _done(_dt):
                self.btn_ai_wire.disabled = False
                _apply_chain(chosen)

            Clock.schedule_once(_done, 0)

        threading.Thread(target=_worker, daemon=True).start()

    def spawn_palette_preset(self, preset):
        node = self.graph_canvas.add_node_from_preset(preset)
        self._set_back_status(f"Added '{node['label']}' to canvas.")

    def drop_palette_preset(self, preset, window_pos):
        if not self.is_flipped:
            return
        gx, gy = self.graph_canvas.to_widget(*window_pos)
        if self.graph_canvas.collide_point(gx, gy):
            w = max(1.0, self.graph_canvas.width - dp(136))
            h = max(1.0, self.graph_canvas.height - dp(68))
            rx = (gx - self.graph_canvas.x - dp(68)) / w
            ry = (gy - self.graph_canvas.y - dp(34)) / h
            node = self.graph_canvas.add_node_from_preset(preset, rx=rx, ry=ry)
            self._set_back_status(f"Dropped '{node['label']}'.")
        else:
            self.spawn_palette_preset(preset)

    def open_code_peek(self):
        if self.back_mode == "pcb":
            code = compile_circuit_to_module_code(self.internal_engine, title=self.descriptor.name)
            stats = f"{len(self.internal_engine.tiles)} ICs, {self.internal_engine.count_wires()} copper cells"
        else:
            self._apply_inspector_edit()
            is_json = getattr(self.descriptor, "entrypoint", "").lower().endswith(".json")
            code, _ = compile_graph_to_code(
                self.nodes,
                self.wires,
                title=self.descriptor.name,
                prefer_json=is_json,
            )
            stats = f"{len(self.nodes)} nodes, {len(self.wires)} wires"
        CodePeekModal(
            self.descriptor.name,
            code,
            stats_text=stats,
        ).open()

    def flip(self, to_back=None, animate=True):
        """Flip between Front (Live Widget) and Back (Wireworld+ PCB / Node Graph)."""
        if self.is_flipping:
            return
        target_back = (not self.is_flipped) if to_back is None else bool(to_back)
        if target_back == self.is_flipped:
            return

        if self._open_anim is not None:
            Animation.cancel_all(self.card_frame)
            self._open_anim = None
            tx, ty, tw, th = self._target_card_geometry()
            self.card_frame.pos = (tx, ty)
            self.card_frame.size = (tw, th)

        cx = self.card_frame.center_x
        full_w, _full_h = self.card_frame.size

        def _apply_face_swap():
            self.face_holder.clear_widgets()
            self.is_flipped = target_back
            if self.is_flipped:
                self._pause_live_widget()
                self.face_holder.add_widget(self.back_face)
                self.btn_flip.text = "FRONT"
                if self.back_mode == "pcb":
                    self.lbl_card_title.text = f"{self.descriptor.name} PCB"
                    self._card_bdr_col.rgb = (0.15, 0.85, 0.65)
                    self.pcb_panel.refresh()
                    self._start_internal_ca()
                else:
                    self.lbl_card_title.text = f"{self.descriptor.name} Nodes"
                    self._card_bdr_col.rgb = (0.54, 0.36, 0.96)
                    self.graph_canvas.set_viewport_height(self.graph_scroll.height or dp(300))
                    self.graph_canvas.start_pulse_animation()
                    Clock.schedule_once(lambda _dt: self.graph_canvas.reposition_nodes(), 0.05)
            else:
                self._stop_internal_ca()
                self.graph_canvas.stop_pulse_animation()
                self.face_holder.add_widget(self.front_face)
                self.btn_flip.text = "FLIP PCB"
                self.lbl_card_title.text = f"{self.meta.get('badge', 'APP')}  {self.descriptor.name}"
                self._card_bdr_col.rgb = tuple(self.meta["border"][:3])
                if self.live_widget and hasattr(self.live_widget, "on_resume"):
                    try:
                        self.live_widget.on_resume()
                    except Exception:
                        pass

        if not animate:
            _apply_face_swap()
            return

        self.is_flipping = True
        anim_in = Animation(width=dp(16), x=cx - dp(8), duration=0.11, t="in_quad")

        def _swap(*_a):
            _apply_face_swap()
            anim_out = Animation(width=full_w, x=cx - full_w * 0.5, duration=0.13, t="out_quad")
            anim_out.bind(on_complete=lambda *__: setattr(self, "is_flipping", False))
            anim_out.start(self.card_frame)

        anim_in.bind(on_complete=_swap)
        anim_in.start(self.card_frame)

    def save_and_apply_circuit(self, animate=True):
        """Save native `.circuit.json` or compile internal Wireworld+ PCB into a verified module."""
        mod_mgr = self.app_manager.module_mgr
        if is_pcb_circuit_file(getattr(self.descriptor, "entrypoint", "")):
            mod_mgr.save_pcb_chip(self.descriptor, self.internal_engine)
            if getattr(self.launcher_screen, "deck_controller", None):
                self.launcher_screen.deck_controller.reload_module_tile_circuit(
                    self.descriptor.id, self.internal_engine
                )
            self.pcb_panel.rebuild_palette()
            Clock.schedule_once(lambda _dt: self.app_manager.refresh_modules(), 0)
            self._load_live_front_module()
            self.pcb_panel.set_status(f"Saved [{self.descriptor.name}] ({len(self.internal_engine.tiles)} ICs).")
            self.launcher_screen.show_toast(f"Saved PCB chip '{self.descriptor.name}'")
            self.flip(to_back=False, animate=animate)
            return True

        code = compile_circuit_to_module_code(self.internal_engine, title=self.descriptor.name)
        ok, msg = verify_module_code(code, dry_run=False)
        if not ok:
            self.pcb_panel.set_status(f"Verification failed: {msg}")
            return False

        if self.descriptor.is_scratch:
            mod_mgr.save_code(self.descriptor, code)
            target_desc = self.descriptor
        else:
            target_desc = mod_mgr.fork(self.descriptor)
            mod_mgr.save_code(target_desc, code)
            self.descriptor = target_desc
            self.launcher_screen.layout_mgr.pin_app(target_desc.id, index=0)
            Clock.schedule_once(lambda _dt: self.app_manager.refresh_modules(), 0)

        save_tile_circuit_sidecar(target_desc, self.internal_engine)
        self._load_live_front_module()
        self.pcb_panel.set_status(f"Applied {len(self.internal_engine.tiles)} ICs & {self.internal_engine.count_wires()} copper cells!")
        self.launcher_screen.show_toast(f"Saved Wireworld PCB to '{target_desc.name}'")
        self.flip(to_back=False, animate=animate)
        return True

    def save_as_new_chip(self, name, category="Basics", animate=True):
        """Save the current PCB circuit as a brand-new reusable `.circuit.json` module chip."""
        mod_mgr = self.app_manager.module_mgr
        clean_name = _clean_ascii(name) or f"{self.descriptor.name} Chip"
        new_desc = mod_mgr.create_pcb_chip(
            name=clean_name,
            engine=self.internal_engine,
            category=category,
            badge=_short_badge(clean_name, "CHIP"),
        )
        self.descriptor = new_desc
        self.meta = ColorSystem.get_icon_meta(new_desc.id, new_desc.category, new_desc.is_scratch)
        self.pcb_panel._root_label = new_desc.name
        self.pcb_panel.rebuild_palette()
        self.launcher_screen.layout_mgr.pin_app(new_desc.id, index=0)
        self.app_manager.refresh_modules()
        self._load_live_front_module()
        self.pcb_panel.set_status(f"Created new chip '{new_desc.name}'!")
        self.launcher_screen.show_toast(f"Created chip module '{new_desc.name}'")
        self.flip(to_back=False, animate=animate)
        return new_desc

    def prompt_save_as_chip(self, *_a):
        modal = ModalView(size_hint=(0.86, 0.34), auto_dismiss=True)
        box = BoxLayout(orientation="vertical", padding=dp(14), spacing=dp(10))
        with box.canvas.before:
            Color(0.08, 0.10, 0.15, 1.0)
            bg = RoundedRectangle(pos=box.pos, size=box.size, radius=[dp(14)])
            Color(0.18, 0.92, 0.76, 1.0)
            bdr = Line(rounded_rectangle=(box.x, box.y, box.width, box.height, dp(14)), width=1.4)
        box.bind(
            pos=lambda inst, _v: (setattr(bg, "pos", inst.pos), setattr(bdr, "rounded_rectangle", (inst.x, inst.y, inst.width, inst.height, dp(14)))),
            size=lambda inst, _v: (setattr(bg, "size", inst.size), setattr(bdr, "rounded_rectangle", (inst.x, inst.y, inst.width, inst.height, dp(14)))),
        )
        box.add_widget(Label(text="SAVE AS NEW PCB CHIP", font_size="14sp", bold=True, color=(0.24, 0.96, 0.84, 1.0), size_hint_y=None, height=dp(26)))
        txt_name = TextInput(text=f"{self.descriptor.name} 2", multiline=False, font_size="14sp", size_hint_y=None, height=dp(42))
        box.add_widget(txt_name)
        row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(40), spacing=dp(8))
        btn_cancel = Button(text="CANCEL", background_normal="", background_color=(0.22, 0.25, 0.32, 1.0), bold=True, always_release=True)
        btn_cancel.bind(on_release=lambda *_: modal.dismiss())
        btn_ok = Button(text="CREATE CHIP", background_normal="", background_color=ColorSystem.SUCCESS, bold=True, always_release=True)

        def _confirm(*_a2):
            modal.dismiss()
            self.save_as_new_chip(txt_name.text.strip() or f"{self.descriptor.name} 2")

        btn_ok.bind(on_release=_confirm)
        row.add_widget(btn_cancel)
        row.add_widget(btn_ok)
        box.add_widget(row)
        modal.add_widget(box)
        modal.open()

    def save_and_apply_graph(self, animate=True):
        """Compile node graph + wires into verified code, save to card, and flip back to live preview."""
        self._apply_inspector_edit()
        is_json = getattr(self.descriptor, "entrypoint", "").lower().endswith(".json")
        code, _ = compile_graph_to_code(
            self.nodes,
            self.wires,
            title=self.descriptor.name,
            prefer_json=is_json,
        )
        if not is_json:
            ok, msg = verify_module_code(code, dry_run=False)
            if not ok:
                self._set_back_status(f"Verification failed: {msg}")
                return False

        mod_mgr = self.app_manager.module_mgr
        if self.descriptor.is_scratch:
            mod_mgr.save_code(self.descriptor, code)
            target_desc = self.descriptor
        else:
            target_desc = mod_mgr.fork(self.descriptor)
            mod_mgr.save_code(target_desc, code)
            self.descriptor = target_desc
            self.launcher_screen.layout_mgr.pin_app(target_desc.id, index=0)
            Clock.schedule_once(lambda _dt: self.app_manager.refresh_modules(), 0)

        save_node_graph_sidecar(target_desc, self.nodes, self.wires)
        self._load_live_front_module()
        self._set_back_status(f"Applied {len(self.nodes)} nodes & {len(self.wires)} wires!")
        self.launcher_screen.show_toast(f"Saved node graph to '{target_desc.name}'")
        self.flip(to_back=False, animate=animate)
        return True

    def _open_fullscreen(self, *_a):
        desc = self.descriptor
        self.dismiss()
        self.app_manager.launch_module(desc)

    def _open_in_studio(self, *_a):
        desc = self.descriptor
        self.dismiss()
        self.launcher_screen.fork_to_builder(desc)

    def _pause_live_widget(self):
        if self.live_widget is not None:
            for hook in ("on_pause", "on_unload"):
                if hasattr(self.live_widget, hook):
                    try:
                        getattr(self.live_widget, hook)()
                    except Exception:
                        pass

    def _on_front_chip_mutated(self):
        if is_pcb_circuit_file(getattr(self.descriptor, "entrypoint", "")):
            try:
                self.app_manager.module_mgr.save_pcb_chip(self.descriptor, self.internal_engine)
            except Exception:
                pass
            if getattr(self.launcher_screen, "deck_controller", None):
                self.launcher_screen.deck_controller.reload_module_tile_circuit(
                    self.descriptor.id, self.internal_engine
                )

    def dismiss(self):
        Animation.cancel_all(self.card_frame)
        self._open_anim = None
        self._stop_internal_ca()
        if hasattr(self, "graph_canvas"):
            self.graph_canvas.stop_pulse_animation()
        self._pause_live_widget()
        if self.parent:
            self.parent.remove_widget(self)
        if getattr(self.launcher_screen, "active_widget_card", None) is self:
            self.launcher_screen.active_widget_card = None

    def on_touch_down(self, touch):
        if not self.card_frame.collide_point(*touch.pos):
            self.dismiss()
            return True
        super().on_touch_down(touch)
        return True
