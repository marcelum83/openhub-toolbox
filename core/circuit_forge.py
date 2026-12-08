"""
OpenHub AI PCB Circuit Forge.

Converts natural-language prompts or LLM JSON netlists into verified, self-contained
Wireworld+ `circuit.json` boards using topological stage placement, obstacle-avoiding
`route_copper_trace()` wiring, and automated dry-run signal verification.
Pure Python stdlib only — Android APK safe.
"""
import json
import re
from collections import deque

from core.hardware import HardwareBridge
from core.wireworld import COPPER, WireworldEngine, _clean_ascii, _short_badge


def compile_netlist_to_engine(spec, chip_library=None):
    """
    Compile a declarative JSON netlist:
      {
        "name": str, "badge": str, "category": str, "archetype": str, "color": [...],
        "tiles": [{"id": str, "kind": str, "label": str, "params": {...}}, ...],
        "nets": [{"from": id, "to": id, "from_pin": "OUT", "to_pin": "IN"}, ...]
      }
    into a laid-out, copper-routed `WireworldEngine`.
    """
    raw_tiles = list((spec or {}).get("tiles") or [])
    raw_nets = list((spec or {}).get("nets") or [])

    name = _clean_ascii((spec or {}).get("name"), "Forged Chip")[:24]
    badge = _short_badge((spec or {}).get("badge") or name, "FRG")
    category = _clean_ascii((spec or {}).get("category"), "Basics")
    archetype = (spec or {}).get("archetype") if (spec or {}).get("archetype") in ("switch", "meter", "pad") else "pad"
    color = list((spec or {}).get("color") or [0.18, 0.92, 0.76, 1.0])[:4]
    if len(color) < 4:
        color = [0.18, 0.92, 0.76, 1.0]
    description = _clean_ascii((spec or {}).get("description"), f"AI forged PCB chip: {name}")

    meta = {
        "name": name,
        "badge": badge,
        "category": category,
        "archetype": archetype,
        "color": [float(c) for c in color],
        "description": description,
    }

    if not raw_tiles:
        eng = WireworldEngine(cols=14, rows=9, tick_hz=8.0)
        p_in = eng.add_tile_from_preset("pin_in", col=1, row=4, tile_id="pin_in")
        p_out = eng.add_tile_from_preset("pin_out", col=10, row=4, tile_id="pin_out")
        if p_in and p_out:
            eng.draw_copper_line(p_in.col + p_in.w, 4, p_out.col - 1, 4)
        return eng, meta

    by_id = {str(t.get("id")): t for t in raw_tiles if t.get("id")}
    indeg = {tid: 0 for tid in by_id}
    adj = {tid: [] for tid in by_id}
    for net in raw_nets:
        src = str(net.get("from", ""))
        dst = str(net.get("to", ""))
        if src in by_id and dst in by_id and src != dst:
            adj[src].append(dst)
            indeg[dst] += 1

    # Kahn topological longest-path layering into horizontal stages
    stage = {tid: 0 for tid in by_id}
    q = deque([tid for tid, d in indeg.items() if d == 0])
    seen_cnt = 0
    while q:
        u = q.popleft()
        seen_cnt += 1
        for v in adj[u]:
            if stage[v] < stage[u] + 1:
                stage[v] = stage[u] + 1
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)

    if seen_cnt < len(by_id):
        for idx, tid in enumerate(by_id):
            if tid not in stage or (stage[tid] == 0 and any(n.get("to") == tid for n in raw_nets)):
                stage[tid] = max(stage.get(tid, 0), min(3, idx % 4))

    stages = {}
    for tid in by_id:
        stages.setdefault(stage[tid], []).append(tid)

    num_stages = max(stages.keys()) + 1 if stages else 1
    max_per_stage = max((len(v) for v in stages.values()), default=1)
    cols = max(15, num_stages * 5 + 3)
    rows = max(11, max_per_stage * 4 + 3)
    eng = WireworldEngine(cols=cols, rows=rows, tick_hz=8.0)

    chips_by_id = {ch["id"]: ch for ch in (chip_library or []) if isinstance(ch, dict) and ch.get("id")}

    placed = {}
    for st_idx in sorted(stages.keys()):
        col = min(cols - 3, 2 + st_idx * 5)
        group = stages[st_idx]
        for row_idx, tid in enumerate(group):
            tspec = by_id[tid]
            kind = str(tspec.get("kind", "button"))
            t_label = _clean_ascii(tspec.get("label"), tid)[:16]
            params = dict(tspec.get("params") or {})
            row = max(1, min(rows - 4, rows - 4 - row_idx * 4))

            tile = None
            if kind.startswith("chip:"):
                sub_mod_id = kind.split(":", 1)[1]
                sub_dict = None
                if sub_mod_id in chips_by_id and chips_by_id[sub_mod_id].get("circuit_path"):
                    try:
                        with open(chips_by_id[sub_mod_id]["circuit_path"], "r", encoding="utf-8") as f:
                            sub_dict = json.load(f)
                    except Exception:
                        sub_dict = None
                if sub_dict is None:
                    from core.fundamental_chips import FUNDAMENTAL_SPECS
                    match = next((s for s in FUNDAMENTAL_SPECS if s["id"] == sub_mod_id), None)
                    if match is not None:
                        sub_dict = match["builder"]().to_dict()
                if sub_dict is not None:
                    tile = eng.create_tile_from_circuit_dict(
                        sub_dict,
                        col=col,
                        row=row,
                        tile_id=tid,
                        label=t_label,
                        module_id=sub_mod_id,
                    )

            if tile is None:
                tile = eng.add_tile_from_preset(kind, col=col, row=row, tile_id=tid, params=params, label=t_label)
            if tile is not None:
                placed[tid] = tile

    # Route nets cleanly while keeping branch fan-outs from overcrowding (>2 heads)
    src_fanout = {}
    for net in raw_nets:
        src_t = placed.get(str(net.get("from", "")))
        dst_t = placed.get(str(net.get("to", "")))
        if not src_t or not dst_t or src_t is dst_t:
            continue
        sp = src_t.find_pin(net.get("from_pin", "OUT")) or next((p for p in src_t.pins if p.get("dir") in ("out", "io")), None)
        dp = dst_t.find_pin(net.get("to_pin", "IN")) or next((p for p in dst_t.pins if p.get("dir") in ("in", "io")), None)
        if not sp or not dp:
            continue

        sc, sr = src_t.get_pin_terminal(sp)
        dc, dr = dst_t.get_pin_terminal(dp)

        fan_idx = src_fanout.get((src_t.tile_id, sp["name"]), 0)
        src_fanout[(src_t.tile_id, sp["name"])] = fan_idx + 1

        if fan_idx == 0:
            path = eng.route_copper_trace(sc, sr, dc, dr, avoid_existing=True)
            if not path:
                eng.draw_orthogonal_trace(sc, sr, dc, dr, horiz_first=True)
        else:
            # Offset fan-out slightly along trunk so Moore neighbors stay <= 2
            step_c = sc + fan_idx
            alt_r = sr + (1 if dr >= sr else -1)
            eng.cells[sr][sc] = COPPER
            if eng.in_bounds(step_c, sr) and eng.cells[sr][step_c] != 4:
                eng.cells[sr][step_c] = COPPER
            branch_start = (step_c, alt_r) if eng.in_bounds(step_c, alt_r) and eng.cells[alt_r][step_c] != 4 else (sc, sr)
            if eng.in_bounds(*branch_start) and eng.cells[branch_start[1]][branch_start[0]] != 4:
                eng.cells[branch_start[1]][branch_start[0]] = COPPER
            path = eng.route_copper_trace(branch_start[0], branch_start[1], dc, dr, avoid_existing=True)
            if not path:
                eng.draw_orthogonal_trace(branch_start[0], branch_start[1], dc, dr, horiz_first=False)

    return eng, meta


def verify_forged_circuit(engine):
    """Validate structure, JSON round-trip, and dry-run signal execution of a forged PCB."""
    if not isinstance(engine, WireworldEngine):
        return False, "Invalid engine object."
    if len(engine.tiles) == 0:
        return False, "Forged circuit contains no tiles."
    if len(engine.tiles) >= 2 and engine.count_wires() == 0:
        return False, "Forged circuit contains no copper traces."

    try:
        hw = HardwareBridge()
        hw.set_simulated_lux(30.0)
        hw.set_simulated_mic_level(78.0)
        hw.set_simulated_accel(0.0, -5.0, 9.81)
        clone = WireworldEngine.from_dict(engine.to_dict(), hardware_getter=lambda: hw, async_ai=False)
    except Exception as exc:
        return False, f"Serialization error: {exc}"

    fired_total = 0
    for t in list(clone.tiles.values()):
        if t.kind in ("button", "switch", "pin_in"):
            clone.trigger_tile(t.tile_id, payload={"value": 6})
        elif t.kind == "sub_pcb" and t.sub_engine is not None and t.sub_engine.count_heads() == 0:
            clone.trigger_tile(t.tile_id, payload={"value": 6})
    for _ in range(36):
        fired_total += len(clone.step())

    if len(clone.tiles) >= 2 and fired_total == 0 and hw._tone_count == 0:
        return False, "No signal propagated between forged tiles during dry run."
    return True, f"Verified {len(clone.tiles)} ICs, {clone.count_wires()} copper cells, {fired_total} events."


def synthesize_netlist_from_prompt(prompt):
    """Offline smart netlist architect turning natural-language prompts into PCB circuits."""
    raw_p = _clean_ascii(prompt, "Custom Chip")
    low = raw_p.lower()
    short_title = " ".join(raw_p.split()[:4]).title()[:22] or "Custom Chip"

    # 1. Clap / Mic activated strobe / torch / tone
    if any(k in low for k in ("clap", "mic", "noise", "sound", "decibel", "db")):
        tiles = [
            {"id": "p_in", "kind": "pin_in", "label": "Poll IN"},
            {"id": "mic", "kind": "sensor_mic", "label": "Mic Peak", "params": {"period": 8}},
            {"id": "thr", "kind": "threshold", "label": "Clap>55", "params": {"op": ">", "threshold": 55.0}},
        ]
        nets = [
            {"from": "p_in", "to": "mic"},
            {"from": "mic", "to": "thr"},
        ]
        if any(k in low for k in ("strobe", "blink", "flash")):
            tiles.append({"id": "lat", "kind": "switch", "label": "Strobe SW"})
            tiles.append({"id": "act", "kind": "act_torch", "label": "LED Torch"})
            nets.extend([{"from": "thr", "to": "lat"}, {"from": "lat", "to": "act"}])
            out_src = "act"
        elif any(k in low for k in ("tone", "beep", "synth", "note", "chime")):
            tiles.append({"id": "act", "kind": "act_tone", "label": "Clap Tone", "params": {"freq_hz": 523.25, "ms": 110}})
            nets.append({"from": "thr", "to": "act"})
            out_src = "act"
        else:
            tiles.append({"id": "lat", "kind": "latch", "label": "Clap Latch"})
            tiles.append({"id": "act", "kind": "act_torch", "label": "LED Torch"})
            nets.extend([{"from": "thr", "to": "lat"}, {"from": "lat", "to": "act"}])
            out_src = "act"
        tiles.append({"id": "p_out", "kind": "pin_out", "label": "Clap OUT"})
        nets.append({"from": out_src, "to": "p_out"})
        return {
            "name": short_title,
            "badge": "CLAP",
            "category": "I/O",
            "archetype": "switch",
            "color": [0.96, 0.38, 0.32, 1.0],
            "description": f"Forged clap-triggered circuit: {raw_p}",
            "tiles": tiles,
            "nets": nets,
        }, f"Synthesized Mic Clap->Threshold->Actuator PCB for '{raw_p}'."

    # 2. Dark / Lux sensor alarm / light
    if any(k in low for k in ("dark", "lux", "night", "shadow")):
        tiles = [
            {"id": "p_in", "kind": "pin_in", "label": "Poll IN"},
            {"id": "lux", "kind": "sensor_lux", "label": "Lux Sensor", "params": {"period": 8}},
            {"id": "thr", "kind": "threshold", "label": "Dark<100", "params": {"op": "<", "threshold": 100.0}},
            {"id": "act", "kind": "act_torch", "label": "Night Torch"},
            {"id": "p_out", "kind": "pin_out", "label": "Dark OUT"},
        ]
        nets = [
            {"from": "p_in", "to": "lux"},
            {"from": "lux", "to": "thr"},
            {"from": "thr", "to": "act"},
            {"from": "act", "to": "p_out"},
        ]
        return {
            "name": short_title,
            "badge": "LUXA",
            "category": "I/O",
            "archetype": "switch",
            "color": [0.98, 0.64, 0.18, 1.0],
            "description": f"Forged dark-activated torch circuit: {raw_p}",
            "tiles": tiles,
            "nets": nets,
        }, f"Synthesized Lux<100 Night-Light PCB for '{raw_p}'."

    # 3. Tilt / Level IMU trigger
    if any(k in low for k in ("tilt", "imu", "angle", "slope", "level")):
        act_kind = "act_tone" if any(k in low for k in ("tone", "beep", "alarm", "sound")) else "act_haptic"
        tiles = [
            {"id": "p_in", "kind": "pin_in", "label": "Poll IN"},
            {"id": "imu", "kind": "sensor_tilt", "label": "Tilt IMU", "params": {"period": 8}},
            {"id": "thr", "kind": "threshold", "label": "Tilt>15", "params": {"op": ">", "threshold": 15.0}},
            {"id": "act", "kind": act_kind, "label": "Tilt Alert", "params": {"ms": 40}},
            {"id": "p_out", "kind": "pin_out", "label": "Tilt OUT"},
        ]
        nets = [
            {"from": "p_in", "to": "imu"},
            {"from": "imu", "to": "thr"},
            {"from": "thr", "to": "act"},
            {"from": "act", "to": "p_out"},
        ]
        return {
            "name": short_title,
            "badge": "IMUA",
            "category": "I/O",
            "archetype": "meter",
            "color": [0.18, 0.88, 0.58, 1.0],
            "description": f"Forged tilt alert circuit: {raw_p}",
            "tiles": tiles,
            "nets": nets,
        }, f"Synthesized Tilt>15 Alert PCB for '{raw_p}'."

    # 4. Polyhedral Dice (with optional periodic clock & comparator gate -> action)
    m_die = re.search(r"\bd(4|6|8|10|12|20|100)\b", low)
    if m_die or any(k in low for k in ("dice", "die", "roll")):
        sides = int(m_die.group(1)) if m_die else 6
        is_periodic = any(k in low for k in ("periodic", "auto", "every", "loop", "clock", "repeat", "continuous"))

        tiles = []
        nets = []
        if is_periodic:
            m_per = re.search(r"every\s*(\d+)\s*t", low)
            period = max(2, min(40, int(m_per.group(1)))) if m_per else 8
            tiles.append({"id": "clk", "kind": "clock", "label": f"Clk {period}t", "params": {"period": period}})
            tiles.append({"id": "rng", "kind": "rng", "label": f"D{sides} RNG", "params": {"min": 1, "sides": sides}})
            nets.append({"from": "clk", "to": "rng"})
        else:
            tiles.append({"id": "btn", "kind": "button", "label": f"Roll D{sides}"})
            tiles.append({"id": "rng", "kind": "rng", "label": f"D{sides} RNG", "params": {"min": 1, "sides": sides}})
            nets.append({"from": "btn", "to": "rng"})

        tiles.append({"id": "dsp", "kind": "display", "label": "Roll", "params": {"prefix": f"d{sides}:"}})
        nets.append({"from": "rng", "to": "dsp"})

        # Detect comparator condition (<, <=, >, >=, ==, != or prose)
        thr_op = None
        thr_val = None
        m_cmp = re.search(r"(<=|>=|!=|==|<|>)\s*(\d+)", low)
        if m_cmp:
            thr_op = m_cmp.group(1)
            thr_val = float(int(m_cmp.group(2)))
        elif re.search(r"(less\s+than|under|below)\s*(?:than\s*)?(\d+)", low):
            m_ph = re.search(r"(less\s+than|under|below)\s*(?:than\s*)?(\d+)", low)
            thr_op = "<"
            thr_val = float(int(m_ph.group(2)))
        elif re.search(r"(greater\s+than|over|above)\s*(?:than\s*)?(\d+)", low):
            m_ph = re.search(r"(greater\s+than|over|above)\s*(?:than\s*)?(\d+)", low)
            thr_op = ">"
            thr_val = float(int(m_ph.group(2)))
        elif re.search(r"at\s+most\s*(\d+)", low):
            thr_op = "<="
            thr_val = float(int(re.search(r"at\s+most\s*(\d+)", low).group(1)))
        elif re.search(r"at\s+least\s*(\d+)", low):
            thr_op = ">="
            thr_val = float(int(re.search(r"at\s+least\s*(\d+)", low).group(1)))

        has_action_word = any(
            k in low for k in ("tone", "sound", "beep", "note", "chime", "buzz", "haptic", "vibrat", "torch", "flash", "light", "count", "counter", "something", "alert", "led")
        )
        if thr_op is None and has_action_word:
            m_eq = re.search(r"(?:on|when|==|=)\s*(\d+)", low)
            if m_eq or "if" in low or "when" in low or "on " in low:
                thr_op = "=="
                thr_val = float(int(m_eq.group(1)) if m_eq else sides)

        wants_pitch_ctrl = (
            thr_op is None
            and any(k in low for k in ("freq", "pitch", "hz", "tone", "synth", "note", "melody", "scale"))
        )
        if wants_pitch_ctrl:
            if tiles and tiles[0]["kind"] == "button" and not any(k in low for k in ("tap", "button", "manual")):
                tiles[0] = {"id": "clk", "kind": "clock", "label": "Clk 8t", "params": {"period": 8}}
                nets[0] = {"from": "clk", "to": "rng"}
                nets[1] = {"from": "rng", "to": "dsp"}

            if any(k in low for k in ("chrom", "note", "melody")):
                scale_mode = "chromatic"
            elif "pentatonic" in low:
                scale_mode = "pentatonic"
            elif any(k in low for k in ("scale", "hz", "multiply", "math")):
                scale_mode = "raw"
            else:
                scale_mode = "linear"

            if scale_mode == "raw":
                tiles.append({"id": "math", "kind": "math_op", "label": "Scale *40", "params": {"op": "*", "operand": 40.0}})
                tiles.append({"id": "tone", "kind": "act_tone", "label": "Pitch Synth", "params": {"freq_hz": 440.0, "ms": 110, "scale": "raw"}})
                tiles.append({"id": "p_out", "kind": "pin_out", "label": "Tone OUT"})
                nets.extend([
                    {"from": "rng", "to": "math"},
                    {"from": "math", "to": "tone"},
                    {"from": "tone", "to": "p_out"},
                ])
            else:
                tiles.append({"id": "tone", "kind": "act_tone", "label": "Pitch Synth", "params": {"freq_hz": 440.0, "ms": 110, "scale": scale_mode}})
                tiles.append({"id": "p_out", "kind": "pin_out", "label": "Tone OUT"})
                nets.extend([
                    {"from": "rng", "to": "tone"},
                    {"from": "tone", "to": "p_out"},
                ])
        elif thr_op is not None and thr_val is not None:
            if any(k in low for k in ("tone", "sound", "beep", "note", "chime")):
                act_kind, act_lbl = "act_tone", "Gate Tone"
            elif any(k in low for k in ("buzz", "haptic", "vibrat")):
                act_kind, act_lbl = "act_haptic", "Gate Buzz"
            elif any(k in low for k in ("torch", "flash", "light")):
                act_kind, act_lbl = "act_torch", "Gate Torch"
            elif any(k in low for k in ("count", "counter")):
                act_kind, act_lbl = "counter", "Gate Count"
            else:
                act_kind, act_lbl = "act_led", "Gate LED"

            t_lbl = f"If {thr_op}{int(thr_val)}"[:12]
            tiles.append({"id": "thr", "kind": "threshold", "label": t_lbl, "params": {"op": thr_op, "threshold": thr_val}})
            tiles.append({"id": "act", "kind": act_kind, "label": act_lbl})
            tiles.append({"id": "p_out", "kind": "pin_out", "label": "Match OUT"})
            nets.extend([
                {"from": "rng", "to": "thr"},
                {"from": "thr", "to": "act"},
                {"from": "act", "to": "p_out"},
            ])
        else:
            tiles.append({"id": "p_out", "kind": "pin_out", "label": "Roll OUT"})
            nets.append({"from": "rng", "to": "p_out"})

        return {
            "name": short_title,
            "badge": f"D{sides}"[:4],
            "category": "Machines",
            "archetype": "pad",
            "color": [0.84, 0.36, 0.98, 1.0],
            "description": f"Forged D{sides} dice circuit: {raw_p}",
            "tiles": tiles,
            "nets": nets,
        }, f"Synthesized D{sides} Dice RNG PCB for '{raw_p}'."

    # 5. Pentatonic melody / synth / sequencer / beat
    if any(k in low for k in ("melody", "synth", "music", "step", "seq", "beat", "pentatonic", "tone")):
        m_steps = re.search(r"(\d+)\s*-?\s*step", low)
        mod_v = max(2, min(8, int(m_steps.group(1)))) if m_steps else 4
        tiles = [
            {"id": "clk", "kind": "chip:copper_loop", "label": "Loop Clk"},
            {"id": "cnt", "kind": "counter", "label": f"{mod_v}-Step", "params": {"step": 1, "mod": mod_v}},
            {"id": "tone", "kind": "act_tone", "label": "Pent Synth", "params": {"freq_hz": 440.0, "ms": 110, "scale": "pentatonic"}},
            {"id": "dsp", "kind": "display", "label": "Note", "params": {"prefix": "N"}},
            {"id": "p_out", "kind": "pin_out", "label": "Note OUT"},
        ]
        nets = [
            {"from": "clk", "to": "cnt"},
            {"from": "cnt", "to": "tone"},
            {"from": "cnt", "to": "dsp"},
            {"from": "tone", "to": "p_out"},
        ]
        return {
            "name": short_title,
            "badge": "SYNT",
            "category": "Machines",
            "archetype": "meter",
            "color": [0.22, 0.88, 1.0, 1.0],
            "description": f"Forged {mod_v}-step pentatonic synth circuit: {raw_p}",
            "tiles": tiles,
            "nets": nets,
        }, f"Synthesized {mod_v}-Step Pentatonic Synth PCB for '{raw_p}'."

    # 6. General interactive Counter + Readout + Tone/LED chip
    tiles = [
        {"id": "btn", "kind": "button", "label": "Trigger"},
        {"id": "p_in", "kind": "pin_in", "label": "Bus IN"},
        {"id": "cnt", "kind": "counter", "label": "Pulse Cnt", "params": {"step": 1, "mod": 0}},
        {"id": "dsp", "kind": "display", "label": "Readout", "params": {"prefix": ""}},
        {"id": "led", "kind": "act_led", "label": "Status LED"},
        {"id": "p_out", "kind": "pin_out", "label": "Bus OUT"},
    ]
    nets = [
        {"from": "btn", "to": "cnt"},
        {"from": "p_in", "to": "cnt"},
        {"from": "cnt", "to": "dsp"},
        {"from": "cnt", "to": "led"},
        {"from": "cnt", "to": "p_out"},
    ]
    return {
        "name": short_title,
        "badge": _short_badge(short_title, "CHIP"),
        "category": "Basics",
        "archetype": "pad",
        "color": [0.18, 0.92, 0.76, 1.0],
        "description": f"Forged interactive PCB chip: {raw_p}",
        "tiles": tiles,
        "nets": nets,
    }, f"Synthesized Counter & Readout PCB for '{raw_p}'."


def _try_llm_netlist(prompt, llm_router, config):
    """Try generating a strict JSON PCB netlist via configured LLM (Gemini/Ollama); return None if unavailable."""
    if llm_router is None or config is None:
        return None
    has_gemini = bool(config.get_gemini_api_key())
    prov = config.get_agent_provider()
    if prov == "gemini" and not has_gemini:
        return None
    if prov != "gemini" and not config.get_ollama_host():
        return None

    sys_prompt = (
        "You design Wireworld+ PCB netlists as strict JSON with keys: "
        "name, badge (max 4 chars), category, archetype (switch|meter|pad), "
        "tiles ([{id, kind, label, params}]), nets ([{from, to}]). "
        "Allowed kinds: pin_in, pin_out, button, switch, clock, counter, rng, latch, delay, "
        "threshold, display, sensor_lux, sensor_tilt, sensor_mic, act_led, act_torch, act_haptic, "
        "act_tone, chip:copper_loop. Return ONLY valid JSON inside ```json ... ```."
    )
    resp, _err = llm_router.generate(
        f"Build a clean PCB chip for: {prompt}",
        provider="gemini" if (prov == "gemini" and has_gemini) else "ollama",
        system_prompt=sys_prompt,
        ollama_model=config.get_ollama_model(),
        ollama_url=f"{config.get_ollama_host()}/api/generate",
        gemini_api_key=config.get_gemini_api_key(),
        fallback=False,
    )
    if not resp:
        return None
    m = re.search(r"```json\s*(.*?)\s*```", resp, re.DOTALL)
    raw = m.group(1).strip() if m else resp.strip()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and isinstance(parsed.get("tiles"), list):
            return parsed
    except Exception:
        pass
    return None


def forge_pcb_circuit(prompt, llm_router=None, config=None, chip_library=None, use_llm=True):
    """
    Generate, copper-route, and verify a native Wireworld+ PCB circuit from `prompt`.
    Returns `(engine, meta, explanation)`.
    """
    spec = None
    explanation = ""
    if use_llm and llm_router is not None:
        spec = _try_llm_netlist(prompt, llm_router, config)
        if spec is not None:
            eng, meta = compile_netlist_to_engine(spec, chip_library=chip_library)
            ok, report = verify_forged_circuit(eng)
            if ok:
                return eng, meta, f"AI Forged [{meta['badge']}] {meta['name']} ({report})"
            spec = None

    spec, expl = synthesize_netlist_from_prompt(prompt)
    eng, meta = compile_netlist_to_engine(spec, chip_library=chip_library)
    ok, report = verify_forged_circuit(eng)
    if not ok:
        raise RuntimeError(f"Forged circuit verification failed: {report}")
    explanation = f"{expl} ({report})"
    return eng, meta, explanation
