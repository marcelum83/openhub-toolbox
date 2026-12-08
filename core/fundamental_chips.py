"""
OpenHub Bottom-Up Wireworld+ Fundamental PCB Chip Library.

Constructs OpenHub's clean-slate foundational modules purely from Wireworld+
basics (copper loops, keys, latches, diodes, delay coils, XOR/AND gates,
counters, nested sub-chips, and hardware I/O) serialized as native `circuit.json`
modules.
"""
import json
import os

from core.wireworld import COPPER, WireworldEngine, _clean_ascii, _short_badge


def build_copper_loop_circuit():
    """Pure 4-state Wireworld 12-tick copper clock loop feeding PIN_OUT."""
    eng = WireworldEngine(cols=14, rows=11, tick_hz=8.0)
    eng.stamp_copper_clock(2, 4)
    p_out = eng.add_tile_from_preset("pin_out", col=11, row=5, tile_id="pin_out", label="Loop OUT")
    if p_out:
        eng.draw_copper_line(10, 5, p_out.col - 1, 5)
    return eng


def build_pulse_key_circuit():
    """Momentary tactile button pulsing copper -> TX LED + PIN_OUT."""
    eng = WireworldEngine(cols=13, rows=9, tick_hz=8.0)
    btn = eng.add_tile_from_preset("button", col=2, row=5, tile_id="btn_key", label="Pulse Key")
    p_out = eng.add_tile_from_preset("pin_out", col=9, row=5, tile_id="pin_out", label="Key OUT")
    led = eng.add_tile_from_preset("act_led", col=9, row=2, tile_id="tx_led", label="TX LED")
    if btn and p_out:
        eng.draw_copper_line(btn.col + btn.w, 5, p_out.col - 1, 5)
    if led:
        eng.draw_copper_line(6, 4, 6, 2)
        eng.draw_copper_line(6, 2, led.col - 1, 2)
    return eng


def build_toggle_latch_circuit():
    """1-bit flip-flop latch toggling ON/OFF on each incoming electron pulse."""
    eng = WireworldEngine(cols=13, rows=9, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=5, tile_id="pin_in", label="Toggle IN")
    lat = eng.add_tile_from_preset("latch", col=5, row=5, tile_id="lat_bit", label="1-Bit Latch")
    p_out = eng.add_tile_from_preset("pin_out", col=10, row=5, tile_id="pin_out", label="State OUT")
    led = eng.add_tile_from_preset("act_led", col=10, row=2, tile_id="q_led", label="Q LED")
    if p_in and lat:
        eng.draw_copper_line(p_in.col + p_in.w, 5, lat.col - 1, 5)
    if lat and p_out:
        eng.draw_copper_line(lat.col + lat.w, 5, p_out.col - 1, 5)
    if led:
        eng.draw_copper_line(8, 4, 8, 2)
        eng.draw_copper_line(8, 2, led.col - 1, 2)
    return eng


def build_copper_diode_circuit():
    """Pure 7-cell Wireworld 1-way copper diode passing W->E and blocking reverse."""
    eng = WireworldEngine(cols=13, rows=9, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=4, tile_id="pin_in", label="Anode IN")
    eng.stamp_copper_diode(5, 3, direction="E")
    p_out = eng.add_tile_from_preset("pin_out", col=10, row=4, tile_id="pin_out", label="Cathode OUT")
    if p_in:
        eng.draw_copper_line(p_in.col + p_in.w, 4, 5, 4)
    if p_out:
        eng.draw_copper_line(8, 4, p_out.col - 1, 4)
    return eng


def build_delay_loop_circuit():
    """Chamfered 26-cell pure copper serpentine delay coil."""
    eng = WireworldEngine(cols=14, rows=11, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=8, tile_id="pin_in", label="Coil IN")
    p_out = eng.add_tile_from_preset("pin_out", col=11, row=2, tile_id="pin_out", label="Coil OUT")
    coil_pts = [
        (3, 8), (4, 8), (5, 8), (6, 8), (7, 8), (8, 8), (9, 8), (10, 8),
        (11, 7), (11, 6),
        (10, 5), (9, 5), (8, 5), (7, 5), (6, 5), (5, 5), (4, 5),
        (3, 4), (3, 3),
        (4, 2), (5, 2), (6, 2), (7, 2), (8, 2), (9, 2), (10, 2),
    ]
    from core.wireworld import COPPER
    for c, r in coil_pts:
        if eng.in_bounds(c, r):
            eng.cells[r][c] = COPPER
    _ = (p_in, p_out)
    return eng


def build_xor_gate_circuit():
    """Pure 4-state Wireworld XOR gate (IN_A ^ IN_B -> OUT)."""
    eng = WireworldEngine(cols=16, rows=11, tick_hz=8.0)
    p_a = eng.add_tile_from_preset("pin_in", col=1, row=8, tile_id="pin_a", params={"pin_name": "IN_A"}, label="Input A")
    p_b = eng.add_tile_from_preset("pin_in", col=1, row=2, tile_id="pin_b", params={"pin_name": "IN_B"}, label="Input B")
    eng.stamp_copper_xor(4, 2)
    p_out = eng.add_tile_from_preset("pin_out", col=14, row=5, tile_id="pin_out", label="XOR OUT")
    if p_a:
        eng.draw_copper_line(p_a.col + p_a.w, 8, 4, 8)
    if p_b:
        eng.draw_copper_line(p_b.col + p_b.w, 2, 4, 2)
    if p_out:
        eng.draw_copper_line(12, 5, p_out.col - 1, 5)
    return eng


def build_and_gate_circuit():
    """2-input coincidence AND gate chip (IN_A & IN_B -> OUT)."""
    eng = WireworldEngine(cols=14, rows=10, tick_hz=8.0)
    p_a = eng.add_tile_from_preset("pin_in", col=1, row=6, tile_id="pin_a", params={"pin_name": "IN_A"}, label="Input A")
    p_b = eng.add_tile_from_preset("pin_in", col=1, row=4, tile_id="pin_b", params={"pin_name": "IN_B"}, label="Input B")
    gate = eng.add_tile_from_preset("and_gate", col=6, row=4, tile_id="gate_and", label="AND Coincide")
    p_out = eng.add_tile_from_preset("pin_out", col=11, row=5, tile_id="pin_out", label="AND OUT")
    if p_a and gate:
        eng.draw_copper_line(p_a.col + p_a.w, 6, gate.col - 1, 6)
    if p_b and gate:
        eng.draw_copper_line(p_b.col + p_b.w, 4, gate.col - 1, 4)
    if gate and p_out:
        eng.draw_copper_line(gate.col + gate.w, 5, p_out.col - 1, 5)
    return eng


def build_pulse_counter_circuit():
    """Incrementing pulse counter with RST input, Reset key, Readout, and OUT carry."""
    eng = WireworldEngine(cols=15, rows=11, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=5, tile_id="pin_in", params={"pin_name": "IN"}, label="Count IN")
    p_rst = eng.add_tile_from_preset("pin_in", col=1, row=9, tile_id="pin_rst", params={"pin_name": "RST"}, label="Reset IN")
    btn_rst = eng.add_tile_from_preset("button", col=1, row=7, tile_id="btn_rst", label="Reset")
    cnt = eng.add_tile_from_preset("counter", col=6, row=5, tile_id="cnt_main", params={"step": 1, "mod": 0}, label="Pulse Count")
    p_out = eng.add_tile_from_preset("pin_out", col=12, row=5, tile_id="pin_out", label="Count OUT")
    dsp = eng.add_tile_from_preset("display", col=11, row=1, tile_id="dsp_cnt", params={"prefix": ""}, label="Count")
    if dsp:
        dsp.state["value"] = "0"

    if p_in and cnt:
        eng.draw_copper_line(p_in.col + p_in.w, 5, cnt.col - 1, 5)
    if cnt and p_out:
        eng.draw_copper_line(cnt.col + cnt.w, 5, p_out.col - 1, 5)
    if dsp:
        eng.draw_copper_line(9, 4, 9, 1)
        eng.draw_copper_line(9, 1, dsp.col - 1, 1)

    # Combine Reset button (row 7) and RST pin (row 9) cleanly onto Counter.RST (7, 7)
    if p_rst and cnt:
        eng.draw_copper_line(p_rst.col + p_rst.w, 9, 5, 9)
        eng.draw_copper_line(5, 9, 5, 8)
    if btn_rst:
        eng.draw_copper_line(btn_rst.col + btn_rst.w, 7, 4, 7)
        eng.draw_copper_line(4, 7, 5, 8)
    if cnt:
        rst_pin = cnt.find_pin("RST")
        rc, rr = cnt.get_pin_terminal(rst_pin)
        eng.draw_copper_line(6, 8, rc, 8)
        eng.draw_copper_line(rc, 8, rc, rr)
    return eng


def build_loop_counter_circuit():
    """Nested composite chip: Copper Loop sub-chip -> Pulse Counter sub-chip -> Readout + OUT."""
    eng = WireworldEngine(cols=15, rows=11, tick_hz=8.0)
    loop_sub = build_copper_loop_circuit()
    cnt_sub = build_pulse_counter_circuit()

    loop_chip = eng.create_tile_from_circuit_dict(
        loop_sub.to_dict(),
        col=1,
        row=5,
        tile_id="chip_loop",
        label="Copper Loop",
        badge="LOOP",
        color=(0.10, 0.90, 0.96, 1.0),
    )
    cnt_chip = eng.create_tile_from_circuit_dict(
        cnt_sub.to_dict(),
        col=5,
        row=5,
        tile_id="chip_cnt",
        label="Pulse Counter",
        badge="CNT",
        color=(0.20, 0.76, 1.0, 1.0),
    )
    p_out = eng.add_tile_from_preset("pin_out", col=11, row=5, tile_id="pin_out", label="Auto OUT")
    dsp = eng.add_tile_from_preset("display", col=11, row=1, tile_id="dsp_auto", params={"prefix": "Cnt: "}, label="Auto Count")
    if dsp:
        dsp.state["value"] = "0"

    if loop_chip and cnt_chip:
        eng.draw_copper_line(loop_chip.col + loop_chip.w, 5, cnt_chip.col - 1, 5)
    if cnt_chip and p_out:
        eng.draw_copper_line(cnt_chip.col + cnt_chip.w, 5, p_out.col - 1, 5)
    if dsp:
        eng.draw_copper_line(9, 4, 9, 1)
        eng.draw_copper_line(9, 1, dsp.col - 1, 1)
    return eng


def build_div2_sub_circuit():
    """Single 1-bit frequency divider / ripple-carry stage (T flip-flop + falling-edge carry)."""
    sub = WireworldEngine(cols=13, rows=7, tick_hz=8.0)
    p_in = sub.add_tile_from_preset("pin_in", col=1, row=3, tile_id="pin_in", label="Clk IN")
    lat = sub.add_tile_from_preset("latch", col=4, row=3, tile_id="lat", label="Bit Q")
    carry = sub.add_tile_from_preset(
        "threshold",
        col=7,
        row=3,
        tile_id="carry",
        params={"op": "==", "threshold": 0.0},
        label="Carry==0",
    )
    p_out = sub.add_tile_from_preset("pin_out", col=10, row=3, tile_id="pin_out", label="Carry OUT")
    if p_in and lat:
        sub.draw_copper_line(p_in.col + p_in.w, 3, lat.col - 1, 3)
    if lat and carry:
        sub.draw_copper_line(lat.col + lat.w, 3, carry.col - 1, 3)
    if carry and p_out:
        sub.draw_copper_line(carry.col + carry.w, 3, p_out.col - 1, 3)
    return sub


def build_binary_counter_circuit():
    """4-bit cascading binary ripple counter built from 4 nested DIV2 sub-PCB chips."""
    eng = WireworldEngine(cols=22, rows=9, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=4, tile_id="pin_in", label="Clock IN")
    bits = []
    for idx in range(4):
        bit_eng = build_div2_sub_circuit()
        b = eng.add_tile_from_preset(
            "sub_pcb",
            col=4 + idx * 4,
            row=4,
            tile_id=f"bit_{idx}",
            params={"bit_index": idx},
            label=f"Bit {idx}",
            sub_engine=bit_eng,
        )
        if b:
            b.badge = f"B{idx}"
            b.state["value"] = "OFF"
            bits.append(b)
    p_out = eng.add_tile_from_preset("pin_out", col=20, row=4, tile_id="pin_out", label="Overflow OUT")
    if p_in and bits:
        eng.draw_copper_line(p_in.col + p_in.w, 4, bits[0].col - 1, 4)
    for idx in range(len(bits) - 1):
        eng.draw_copper_line(bits[idx].col + bits[idx].w, 4, bits[idx + 1].col - 1, 4)
    if bits and p_out:
        eng.draw_copper_line(bits[-1].col + bits[-1].w, 4, p_out.col - 1, 4)
    return eng


def build_signal_display_circuit():
    """Bus signal readout display + RX activity LED."""
    eng = WireworldEngine(cols=14, rows=9, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=4, tile_id="pin_in", label="Signal IN")
    dsp = eng.add_tile_from_preset("display", col=6, row=4, tile_id="dsp_rx", params={"prefix": ""}, label="Signal")
    led = eng.add_tile_from_preset("act_led", col=6, row=1, tile_id="led_rx", label="RX LED")
    if p_in and dsp:
        eng.draw_copper_line(p_in.col + p_in.w, 4, dsp.col - 1, 4)
    if led:
        eng.draw_copper_line(4, 3, 4, 1)
        eng.draw_copper_line(4, 1, led.col - 1, 1)
    return eng


def build_haptic_led_circuit():
    """Physical hardware output bridge: LED Torch toggle + 25ms Haptic buzz + pass-through OUT."""
    eng = WireworldEngine(cols=14, rows=9, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=5, tile_id="pin_in", label="Trig IN")
    torch = eng.add_tile_from_preset("act_torch", col=6, row=5, tile_id="hw_torch", label="LED Torch")
    p_out = eng.add_tile_from_preset("pin_out", col=11, row=5, tile_id="pin_out", label="Thru OUT")
    hap = eng.add_tile_from_preset("act_haptic", col=6, row=1, tile_id="hw_buzz", params={"ms": 25}, label="Buzz 25ms")
    if p_in and torch:
        eng.draw_copper_line(p_in.col + p_in.w, 5, torch.col - 1, 5)
    if torch and p_out:
        eng.draw_copper_line(torch.col + torch.w, 5, p_out.col - 1, 5)
    if hap:
        eng.draw_copper_line(4, 4, 4, 1)
        eng.draw_copper_line(4, 1, hap.col - 1, 1)
    return eng


# ------------------------------------------------------------------
# Track 3: Physical Sensor & Synth Audio I/O Modules
# ------------------------------------------------------------------

def build_tone_synth_circuit():
    """Multi-mode PCM synthesizer IC (Penta/Chrom/Linear/Raw/Fixed) with Trig IN & Freq CV pins."""
    eng = WireworldEngine(cols=14, rows=10, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=5, tile_id="pin_in", params={"pin_name": "IN"}, label="Trig IN")
    btn = eng.add_tile_from_preset("button", col=1, row=2, tile_id="btn_play", label="Play Note")
    p_freq = eng.add_tile_from_preset("pin_in", col=1, row=8, tile_id="pin_freq", params={"pin_name": "FREQ"}, label="Freq CV")
    tone = eng.add_tile_from_preset(
        "act_tone",
        col=6,
        row=4,
        tile_id="hw_tone",
        params={"freq_hz": 440.0, "ms": 110, "scale": "pentatonic"},
        label="Tone Synth",
    )
    p_out = eng.add_tile_from_preset("pin_out", col=11, row=4, tile_id="pin_out", label="Thru OUT")

    if p_in and tone:
        eng.draw_copper_line(p_in.col + p_in.w, 5, 4, 5)
        eng.cells[4][5] = COPPER
    if btn and tone:
        eng.draw_copper_line(btn.col + btn.w, 2, 4, 2)
        eng.draw_copper_line(4, 2, 4, 3)
        eng.cells[4][5] = COPPER
    if p_freq and tone:
        eng.draw_copper_line(p_freq.col + p_freq.w, 8, 7, 8)
        eng.draw_copper_line(7, 8, 7, 6)
    if tone and p_out:
        eng.draw_copper_line(tone.col + tone.w, 4, p_out.col - 1, 4)
    return eng


def build_lux_sensor_circuit():
    """Ambient Lux sensor + dark threshold (<100 lx) alert LED + live readout."""
    eng = WireworldEngine(cols=16, rows=10, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=5, tile_id="pin_in", label="Poll IN")
    sns = eng.add_tile_from_preset("sensor_lux", col=4, row=5, tile_id="sns_lux", params={"period": 10}, label="Lux Meter")
    p_out = eng.add_tile_from_preset("pin_out", col=13, row=5, tile_id="pin_out", label="Lux OUT")
    thr = eng.add_tile_from_preset(
        "threshold",
        col=10,
        row=8,
        tile_id="if_dark",
        params={"op": "<", "threshold": 100.0},
        label="Dark<100",
    )
    led = eng.add_tile_from_preset("act_led", col=13, row=8, tile_id="led_dark", label="Dark LED")
    dsp = eng.add_tile_from_preset("display", col=11, row=1, tile_id="dsp_lux", params={"prefix": ""}, label="Lux")
    if dsp:
        dsp.state["value"] = "350"

    if p_in and sns:
        eng.draw_copper_line(p_in.col + p_in.w, 5, sns.col - 1, 5)
    if sns and p_out:
        eng.draw_copper_line(sns.col + sns.w, 5, p_out.col - 1, 5)
    if thr and led:
        eng.draw_copper_line(9, 6, 9, 8)
        eng.draw_copper_line(thr.col + thr.w, 8, led.col - 1, 8)
    if dsp:
        eng.draw_copper_line(7, 4, 7, 1)
        eng.draw_copper_line(7, 1, dsp.col - 1, 1)
    return eng


def build_tilt_imu_circuit():
    """Accelerometer Tilt IMU sensor + tilt alert (>15 deg) LED + live pitch readout."""
    eng = WireworldEngine(cols=16, rows=10, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=5, tile_id="pin_in", label="Poll IN")
    sns = eng.add_tile_from_preset("sensor_tilt", col=4, row=5, tile_id="sns_imu", params={"period": 10}, label="Tilt IMU")
    p_out = eng.add_tile_from_preset("pin_out", col=13, row=5, tile_id="pin_out", label="Tilt OUT")
    thr = eng.add_tile_from_preset(
        "threshold",
        col=10,
        row=8,
        tile_id="if_tilt",
        params={"op": ">", "threshold": 15.0},
        label="Tilt>15",
    )
    led = eng.add_tile_from_preset("act_led", col=13, row=8, tile_id="led_tilt", label="Tilt LED")
    dsp = eng.add_tile_from_preset("display", col=11, row=1, tile_id="dsp_imu", params={"prefix": ""}, label="Pitch")
    if dsp:
        dsp.state["value"] = "0"

    if p_in and sns:
        eng.draw_copper_line(p_in.col + p_in.w, 5, sns.col - 1, 5)
    if sns and p_out:
        eng.draw_copper_line(sns.col + sns.w, 5, p_out.col - 1, 5)
    if thr and led:
        eng.draw_copper_line(9, 6, 9, 8)
        eng.draw_copper_line(thr.col + thr.w, 8, led.col - 1, 8)
    if dsp:
        eng.draw_copper_line(7, 4, 7, 1)
        eng.draw_copper_line(7, 1, dsp.col - 1, 1)
    return eng


def build_mic_peak_circuit():
    """Audio dB peak detector + Clap>55 threshold gate -> Clap OUT & Clap LED."""
    eng = WireworldEngine(cols=16, rows=10, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=5, tile_id="pin_in", label="Poll IN")
    sns = eng.add_tile_from_preset("sensor_mic", col=4, row=5, tile_id="sns_mic", params={"period": 10}, label="Mic Peak")
    thr = eng.add_tile_from_preset(
        "threshold",
        col=8,
        row=5,
        tile_id="if_clap",
        params={"op": ">", "threshold": 55.0},
        label="Clap>55",
    )
    p_out = eng.add_tile_from_preset("pin_out", col=13, row=5, tile_id="pin_out", label="Clap OUT")
    led = eng.add_tile_from_preset("act_led", col=12, row=8, tile_id="led_clap", label="Clap LED")
    dsp = eng.add_tile_from_preset("display", col=12, row=1, tile_id="dsp_mic", params={"prefix": ""}, label="dB")
    if dsp:
        dsp.state["value"] = "35"

    if p_in and sns:
        eng.draw_copper_line(p_in.col + p_in.w, 5, sns.col - 1, 5)
    if sns and thr:
        eng.draw_copper_line(sns.col + sns.w, 5, thr.col - 1, 5)
    if thr and p_out:
        eng.draw_copper_line(thr.col + thr.w, 5, p_out.col - 1, 5)
    if led:
        eng.draw_copper_line(11, 6, 11, 8)
    if dsp:
        eng.draw_copper_line(6, 4, 6, 1)
        eng.draw_copper_line(6, 1, dsp.col - 1, 1)
    return eng


# ------------------------------------------------------------------
# Track 2: Tier-2 Composed Machines (Nested Fundamental Chips)
# ------------------------------------------------------------------

def build_half_adder_circuit():
    """Binary Half Adder nesting Copper XOR + AND Gate with equalized 9-tick signal paths."""
    eng = WireworldEngine(cols=18, rows=13, tick_hz=8.0)
    eng.add_tile_from_preset("pin_in", col=1, row=9, tile_id="pin_a", params={"pin_name": "IN_A"}, label="Bit A")
    eng.add_tile_from_preset("pin_in", col=1, row=3, tile_id="pin_b", params={"pin_name": "IN_B"}, label="Bit B")
    eng.add_tile_from_preset("crossover", col=6, row=6, tile_id="xo_ab", label="Bridge")
    xor_chip = eng.create_tile_from_circuit_dict(
        build_xor_gate_circuit().to_dict(),
        col=10,
        row=8,
        tile_id="chip_xor",
        label="Copper XOR",
        badge="XOR",
        color=(0.64, 0.42, 0.98, 1.0),
    )
    and_chip = eng.create_tile_from_circuit_dict(
        build_and_gate_circuit().to_dict(),
        col=10,
        row=2,
        tile_id="chip_and",
        label="AND Gate",
        badge="AND",
        color=(0.86, 0.36, 0.94, 1.0),
    )
    p_sum = eng.add_tile_from_preset("pin_out", col=15, row=9, tile_id="pin_sum", params={"pin_name": "SUM"}, label="Sum OUT")
    p_car = eng.add_tile_from_preset("pin_out", col=15, row=3, tile_id="pin_carry", params={"pin_name": "CARRY"}, label="Carry OUT")

    # Equalized 9-tick arrival at XOR.IN_A and XOR.IN_B (plus 7-tick arrival at AND)
    net_a = [
        (3, 9), (4, 9),
        (4, 10), (4, 11), (5, 12), (6, 12), (7, 12), (8, 12), (9, 11), (9, 10),
        (4, 8), (4, 7), (5, 6),
        (7, 6), (8, 5), (9, 4),
    ]
    net_b = [
        (3, 3), (4, 3),
        (5, 3), (6, 4), (6, 5),
        (6, 7), (7, 8), (8, 8), (9, 8),
        (4, 2), (5, 1), (6, 1), (7, 1), (8, 2), (9, 2),
    ]
    for c, r in net_a + net_b:
        if eng.in_bounds(c, r) and eng.cells[r][c] != 4:
            eng.cells[r][c] = COPPER
    if xor_chip and p_sum:
        eng.draw_copper_line(xor_chip.col + xor_chip.w, 9, p_sum.col - 1, 9)
    if and_chip and p_car:
        eng.draw_copper_line(and_chip.col + and_chip.w, 3, p_car.col - 1, 3)
    return eng


def build_poly_die_circuit():
    """True-random D20 polyhedral roller with Roll IN/Button -> D20 RNG -> Roll OUT, readout, and haptic."""
    eng = WireworldEngine(cols=16, rows=12, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=2, tile_id="pin_in", label="Roll IN")
    btn = eng.add_tile_from_preset("button", col=1, row=5, tile_id="btn_roll", label="Roll D20")
    rng = eng.add_tile_from_preset(
        "rng",
        col=7,
        row=5,
        tile_id="rng_d20",
        params={"min": 1, "sides": 20},
        label="D20 RNG",
    )
    p_out = eng.add_tile_from_preset("pin_out", col=13, row=5, tile_id="pin_out", label="Roll OUT")
    dsp = eng.add_tile_from_preset(
        "display",
        col=13,
        row=9,
        tile_id="dsp_die",
        params={"prefix": "d20:"},
        label="Die Roll",
    )
    if dsp:
        dsp.state["value"] = "--"
    hap = eng.add_tile_from_preset(
        "act_haptic",
        col=13,
        row=1,
        tile_id="hap_roll",
        params={"ms": 25},
        label="Buzz 25ms",
    )

    if btn and rng:
        eng.draw_copper_line(btn.col + btn.w, 5, rng.col - 1, 5)
    if p_in:
        eng.draw_copper_line(p_in.col + p_in.w, 2, 4, 2)
        eng.draw_copper_line(4, 2, 4, 4)
    if rng and p_out:
        eng.draw_copper_line(rng.col + rng.w, 5, p_out.col - 1, 5)
    # Keep upper (x=10) and lower (x=11) branches staggered so 3-head junctions never block conduction.
    if dsp:
        eng.draw_copper_line(10, 6, 10, 9)
        eng.draw_copper_line(10, 9, dsp.col - 1, 9)
    if hap:
        eng.draw_copper_line(11, 4, 11, 1)
        eng.draw_copper_line(11, 1, hap.col - 1, 1)
    return eng


def build_gated_stopwatch_circuit():
    """Start/Stop gated stopwatch nesting Pulse Counter with Reset key & carry OUT."""
    eng = WireworldEngine(cols=17, rows=12, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=2, tile_id="pin_in", label="Gate IN")
    sw = eng.add_tile_from_preset("switch", col=1, row=5, tile_id="sw_run", label="Run/Stop")
    clk = eng.add_tile_from_preset("clock", col=5, row=5, tile_id="clk_tim", params={"period": 4}, label="Tick 4t")
    if clk:
        clk.state["active"] = False
        clk.state["value"] = "STOP"
    cnt_chip = eng.create_tile_from_circuit_dict(
        build_pulse_counter_circuit().to_dict(),
        col=8,
        row=5,
        tile_id="chip_cnt",
        label="Pulse Counter",
        badge="CNT",
        color=(0.20, 0.76, 1.0, 1.0),
    )
    btn_rst = eng.add_tile_from_preset("button", col=1, row=9, tile_id="btn_reset", params={"value": 0}, label="Reset")
    dio_rst = eng.add_tile_from_preset("diode", col=11, row=9, tile_id="dio_rst", label="Rst Dio")
    dsp = eng.add_tile_from_preset("display", col=14, row=8, tile_id="dsp_tim", params={"prefix": "t="}, label="Elapsed")
    if dsp:
        dsp.state["value"] = "0"
    p_out = eng.add_tile_from_preset("pin_out", col=14, row=5, tile_id="pin_out", label="Tick OUT")

    if sw and clk:
        eng.draw_copper_line(sw.col + sw.w, 5, clk.col - 1, 5)
    if p_in:
        eng.draw_copper_line(p_in.col + p_in.w, 2, 4, 2)
        eng.draw_copper_line(4, 2, 4, 4)
    if clk and cnt_chip:
        eng.cells[5][7] = COPPER
    if btn_rst and dio_rst:
        eng.draw_copper_line(btn_rst.col + btn_rst.w, 9, dio_rst.col - 1, 9)
    if cnt_chip:
        rst_pin = cnt_chip.find_pin("RST")
        if rst_pin:
            rc, rr = cnt_chip.get_pin_terminal(rst_pin)
            eng.draw_copper_line(rc, 9, rc, rr)
    if dio_rst and dsp:
        eng.draw_copper_line(dio_rst.col + dio_rst.w, 9, 13, 9)
        eng.cells[8][13] = COPPER
    if cnt_chip and p_out:
        eng.draw_copper_line(cnt_chip.col + cnt_chip.w, 5, p_out.col - 1, 5)
    if dsp:
        eng.draw_copper_line(12, 6, 12, 7)
    return eng


def build_step_sequencer_circuit():
    """4-step chasing sequencer nesting Copper Loop -> Counter(mod=4) -> Step OUT."""
    eng = WireworldEngine(cols=16, rows=11, tick_hz=8.0)
    loop_chip = eng.create_tile_from_circuit_dict(
        build_copper_loop_circuit().to_dict(),
        col=1,
        row=6,
        tile_id="chip_loop",
        label="Seq Loop",
        badge="LOOP",
        color=(0.10, 0.90, 0.96, 1.0),
    )
    btn = eng.add_tile_from_preset("button", col=1, row=3, tile_id="btn_step", label="Step")
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=1, tile_id="pin_in", label="Ext Clk")
    cnt = eng.add_tile_from_preset("counter", col=7, row=6, tile_id="cnt_seq", params={"step": 1, "mod": 4}, label="4-Step")
    dsp = eng.add_tile_from_preset("display", col=12, row=8, tile_id="dsp_seq", params={"prefix": "S"}, label="Step")
    if dsp:
        dsp.state["value"] = "1"
    p_out = eng.add_tile_from_preset("pin_out", col=12, row=6, tile_id="pin_out", label="Step OUT")

    if loop_chip and cnt:
        eng.draw_copper_line(loop_chip.col + loop_chip.w, 6, cnt.col - 1, 6)
    if btn:
        eng.draw_copper_line(btn.col + btn.w, 3, 5, 3)
    if p_in:
        eng.draw_copper_line(p_in.col + p_in.w, 1, 5, 1)
        eng.draw_copper_line(5, 1, 5, 5)
    if cnt and p_out:
        eng.draw_copper_line(cnt.col + cnt.w, 6, p_out.col - 1, 6)
    if dsp:
        eng.draw_copper_line(10, 7, 10, 8)
        eng.draw_copper_line(10, 8, dsp.col - 1, 8)
    return eng


# ------------------------------------------------------------------
# Track 1 & 2: Tier-3 Fractal Computing & Signal Scope Chips
# ------------------------------------------------------------------

def build_full_adder_circuit():
    """3-level fractal Full Adder nesting two Half Adders + Cin delay alignment."""
    eng = WireworldEngine(cols=20, rows=13, tick_hz=8.0)
    eng.add_tile_from_preset("pin_in", col=1, row=11, tile_id="pin_a", params={"pin_name": "IN_A"}, label="Bit A")
    eng.add_tile_from_preset("pin_in", col=1, row=9, tile_id="pin_b", params={"pin_name": "IN_B"}, label="Bit B")
    eng.add_tile_from_preset("pin_in", col=1, row=5, tile_id="pin_cin", params={"pin_name": "C_IN"}, label="Carry IN")

    eng.create_tile_from_circuit_dict(
        build_half_adder_circuit().to_dict(),
        col=5,
        row=9,
        tile_id="ha_1",
        label="Half Add 1",
        badge="HA1",
        color=(0.46, 0.72, 1.0, 1.0),
    )
    eng.add_tile_from_preset("delay", col=4, row=5, tile_id="dly_cin", params={"delay": 23}, label="Sync Cin")
    eng.add_tile_from_preset("crossover", col=8, row=5, tile_id="xo_c", label="Bridge")
    eng.create_tile_from_circuit_dict(
        build_half_adder_circuit().to_dict(),
        col=11,
        row=8,
        tile_id="ha_2",
        label="Half Add 2",
        badge="HA2",
        color=(0.58, 0.64, 1.0, 1.0),
    )
    eng.add_tile_from_preset("diode", col=10, row=2, tile_id="dio_c1", label="C1 OR")
    eng.add_tile_from_preset("diode", col=14, row=5, tile_id="dio_c2", label="C2 OR")
    eng.add_tile_from_preset("pin_out", col=17, row=9, tile_id="pin_sum", params={"pin_name": "SUM"}, label="Sum OUT")
    eng.add_tile_from_preset("pin_out", col=17, row=2, tile_id="pin_carry", params={"pin_name": "CARRY"}, label="Carry OUT")

    eng.draw_copper_line(3, 11, 4, 11)
    eng.draw_copper_line(3, 9, 4, 9)
    eng.draw_copper_line(7, 10, 10, 10)
    eng.cells[5][3] = COPPER
    eng.draw_copper_line(6, 5, 7, 5)
    for c, r in ((9, 5), (10, 6), (10, 7), (10, 8)):
        eng.cells[r][c] = COPPER
    eng.draw_copper_line(13, 9, 16, 9)
    for c, r in ((6, 8), (7, 8), (8, 7), (8, 6), (8, 4), (8, 3), (8, 2), (9, 2)):
        eng.cells[r][c] = COPPER
    eng.draw_copper_line(11, 2, 16, 2)
    for c, r in ((12, 7), (12, 6), (13, 5), (15, 5), (15, 4), (15, 3)):
        eng.cells[r][c] = COPPER
    return eng


def build_adder_2bit_circuit():
    """4-level fractal 2-Bit Ripple-Carry Adder (Half Adder + Full Adder)."""
    eng = WireworldEngine(cols=18, rows=15, tick_hz=8.0)
    eng.add_tile_from_preset("pin_in", col=1, row=13, tile_id="pin_a0", params={"pin_name": "A0"}, label="A0")
    eng.add_tile_from_preset("pin_in", col=1, row=11, tile_id="pin_b0", params={"pin_name": "B0"}, label="B0")
    eng.add_tile_from_preset("pin_in", col=1, row=6, tile_id="pin_a1", params={"pin_name": "A1"}, label="A1")
    eng.add_tile_from_preset("pin_in", col=1, row=4, tile_id="pin_b1", params={"pin_name": "B1"}, label="B1")

    eng.create_tile_from_circuit_dict(
        build_half_adder_circuit().to_dict(),
        col=5,
        row=11,
        tile_id="ha_b0",
        label="Bit0 HA",
        badge="HA0",
        color=(0.46, 0.72, 1.0, 1.0),
    )
    eng.add_tile_from_preset("delay", col=5, row=6, tile_id="dly_a1", params={"delay": 21}, label="Sync A1")
    eng.add_tile_from_preset("delay", col=5, row=4, tile_id="dly_b1", params={"delay": 21}, label="Sync B1")
    eng.create_tile_from_circuit_dict(
        build_full_adder_circuit().to_dict(),
        col=10,
        row=4,
        tile_id="fa_b1",
        label="Bit1 FA",
        badge="FA1",
        color=(0.56, 0.50, 1.0, 1.0),
    )
    eng.add_tile_from_preset("pin_out", col=15, row=12, tile_id="pin_s0", params={"pin_name": "S0"}, label="Sum 0")
    eng.add_tile_from_preset("pin_out", col=15, row=5, tile_id="pin_s1", params={"pin_name": "S1"}, label="Sum 1")
    eng.add_tile_from_preset("pin_out", col=15, row=2, tile_id="pin_cout", params={"pin_name": "COUT"}, label="Carry 2")

    eng.draw_copper_line(3, 13, 4, 13)
    eng.draw_copper_line(3, 11, 4, 11)
    eng.draw_copper_line(7, 12, 14, 12)
    eng.draw_copper_line(6, 10, 6, 9)
    eng.draw_copper_line(6, 9, 11, 9)
    eng.draw_copper_line(11, 9, 11, 7)
    eng.draw_copper_line(3, 6, 4, 6)
    eng.draw_copper_line(7, 6, 9, 6)
    eng.draw_copper_line(3, 4, 4, 4)
    eng.draw_copper_line(7, 4, 9, 4)
    eng.draw_copper_line(12, 5, 14, 5)
    eng.draw_copper_line(11, 3, 11, 2)
    eng.draw_copper_line(11, 2, 14, 2)
    return eng


def build_shift_register_circuit():
    """4-Bit Serial-In Shift Register using reverse-rippled Sample Hold stages."""
    eng = WireworldEngine(cols=25, rows=12, tick_hz=8.0)
    eng.add_tile_from_preset("pin_in", col=1, row=0, tile_id="pin_in", params={"pin_name": "IN"}, label="Data IN")
    eng.add_tile_from_preset("button", col=1, row=2, tile_id="btn_push1", params={"value": 1}, label="Push 1")
    eng.add_tile_from_preset("button", col=5, row=0, tile_id="btn_push0", params={"value": 0}, label="Push 0")
    eng.add_tile_from_preset("delay", col=1, row=9, tile_id="dly_val", params={"delay": 2}, label="Load Dly")

    for idx in range(4):
        scol = 4 + idx * 5
        st = eng.add_tile_from_preset(
            "sample",
            col=scol,
            row=7,
            tile_id=f"reg_{idx}",
            params={"bit_index": 3 - idx},
            label=f"Bit {3 - idx}",
        )
        if st:
            st.badge = f"B{3 - idx}"
            st.state["held"] = 0
            st.state["value"] = "0"
            st.state["active"] = False
    eng.add_tile_from_preset("pin_out", col=22, row=8, tile_id="pin_out", label="Shift OUT")

    for idx in range(3):
        oc = 6 + idx * 5
        eng.cells[8][oc] = COPPER
        eng.cells[9][oc + 1] = COPPER
        eng.cells[9][oc + 2] = COPPER
    eng.cells[8][21] = COPPER

    eng.draw_copper_line(3, 2, 20, 2)
    eng.draw_copper_line(3, 0, 3, 1)
    eng.draw_copper_line(7, 0, 7, 1)
    eng.cells[3][21] = COPPER
    eng.cells[4][21] = COPPER
    eng.draw_copper_line(20, 5, 3, 5)
    for tc in (18, 13, 8, 3):
        eng.draw_copper_line(tc, 6, tc, 7)
    eng.draw_copper_line(2, 5, 1, 5)
    eng.draw_copper_line(0, 6, 0, 9)
    eng.cells[9][3] = COPPER
    return eng


def build_signal_scope_circuit():
    """Pass-through oscilloscope bus monitor with live payload readout and pulse LED."""
    eng = WireworldEngine(cols=14, rows=9, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=5, tile_id="pin_in", label="Probe IN")
    p_out = eng.add_tile_from_preset("pin_out", col=11, row=5, tile_id="pin_out", label="Thru OUT")
    dsp = eng.add_tile_from_preset("display", col=8, row=1, tile_id="dsp_scope", params={"prefix": ""}, label="Scope Val")
    if dsp:
        dsp.state["value"] = "0"
    led = eng.add_tile_from_preset("act_led", col=9, row=8, tile_id="led_pulse", label="Pulse LED")

    if p_in and p_out:
        eng.draw_copper_line(p_in.col + p_in.w, 5, p_out.col - 1, 5)
    if dsp:
        eng.draw_copper_line(5, 4, 5, 1)
        eng.draw_copper_line(5, 1, dsp.col - 1, 1)
    if led:
        eng.draw_copper_line(8, 6, 8, 8)
    return eng


def build_if_gate_circuit():
    """Programmable threshold comparator gate (IN -> If <10 -> Pass OUT & LED)."""
    eng = WireworldEngine(cols=16, rows=10, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=5, tile_id="pin_in", label="Val IN")
    thr = eng.add_tile_from_preset(
        "threshold",
        col=5,
        row=5,
        tile_id="thr_if",
        params={"op": "<", "threshold": 10.0},
        label="If <10",
    )
    p_out = eng.add_tile_from_preset("pin_out", col=12, row=5, tile_id="pin_out", label="Pass OUT")
    led = eng.add_tile_from_preset("act_led", col=11, row=8, tile_id="led_pass", label="Pass LED")

    if p_in and thr:
        eng.draw_copper_line(p_in.col + p_in.w, 5, thr.col - 1, 5)
    if thr and p_out:
        eng.draw_copper_line(thr.col + thr.w, 5, p_out.col - 1, 5)
    if led:
        eng.draw_copper_line(9, 6, 9, 8)
        eng.cells[8][10] = COPPER
    return eng


def build_math_scale_circuit():
    """Arithmetic signal scaler (+, -, *, /, %) for mapping rolls or sensors to Hz/thresholds."""
    eng = WireworldEngine(cols=16, rows=10, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=5, tile_id="pin_in", label="Val IN")
    m_op = eng.add_tile_from_preset(
        "math_op",
        col=5,
        row=5,
        tile_id="math_main",
        params={"op": "*", "operand": 40.0},
        label="Scale *40",
    )
    p_out = eng.add_tile_from_preset("pin_out", col=12, row=5, tile_id="pin_out", label="Val OUT")
    dsp = eng.add_tile_from_preset("display", col=11, row=8, tile_id="dsp_out", params={"prefix": ""}, label="Result")
    if dsp:
        dsp.state["value"] = "--"

    if p_in and m_op:
        eng.draw_copper_line(p_in.col + p_in.w, 5, m_op.col - 1, 5)
    if m_op and p_out:
        eng.draw_copper_line(m_op.col + m_op.w, 5, p_out.col - 1, 5)
    if dsp:
        eng.draw_copper_line(9, 6, 9, 8)
        eng.draw_copper_line(9, 8, dsp.col - 1, 8)
    return eng


def build_pulse_clock_circuit():
    """Controllable non-12t periodic clock source (Run/Stop toggle + Clock OUT)."""
    eng = WireworldEngine(cols=16, rows=9, tick_hz=8.0)
    p_in = eng.add_tile_from_preset("pin_in", col=1, row=4, tile_id="pin_in", params={"pin_name": "EN"}, label="Enable IN")
    sw = eng.add_tile_from_preset("switch", col=5, row=4, tile_id="sw_en", label="Run/Stop")
    if sw:
        sw.state["active"] = True
        sw.state["value"] = "ON"
    clk = eng.add_tile_from_preset("clock", col=9, row=4, tile_id="clk_main", params={"period": 11}, label="Clock 11t")
    if clk:
        clk.state["active"] = True
        clk.state["value"] = "11t"
    p_out = eng.add_tile_from_preset("pin_out", col=13, row=4, tile_id="pin_out", label="Clk OUT")

    if p_in and sw:
        eng.draw_copper_line(p_in.col + p_in.w, 4, sw.col - 1, 4)
    if sw and clk:
        eng.draw_copper_line(sw.col + sw.w, 4, clk.col - 1, 4)
    if clk and p_out:
        eng.draw_copper_line(clk.col + clk.w, 4, p_out.col - 1, 4)
    return eng


FUNDAMENTAL_SPECS = [
    {
        "id": "copper_loop",
        "name": "Copper Loop",
        "badge": "LOOP",
        "category": "Basics",
        "archetype": "switch",
        "color": [0.10, 0.90, 0.96, 1.0],
        "description": "Pure 4-state Wireworld 12-tick copper ring oscillator.",
        "builder": build_copper_loop_circuit,
    },
    {
        "id": "pulse_key",
        "name": "Pulse Key",
        "badge": "KEY",
        "category": "Basics",
        "archetype": "pad",
        "color": [0.16, 0.78, 1.0, 1.0],
        "description": "Tactile momentary button emitting an electron head onto copper.",
        "builder": build_pulse_key_circuit,
    },
    {
        "id": "toggle_latch",
        "name": "Toggle Latch",
        "badge": "LAT",
        "category": "Basics",
        "archetype": "switch",
        "color": [0.15, 0.82, 0.48, 1.0],
        "description": "1-bit toggle latch flipping ON/OFF on incoming pulses.",
        "builder": build_toggle_latch_circuit,
    },
    {
        "id": "copper_diode",
        "name": "Copper Diode",
        "badge": "DIO",
        "category": "Basics",
        "archetype": "pad",
        "color": [0.94, 0.60, 0.18, 1.0],
        "description": "Pure 7-cell Wireworld 1-way diode passing W->E and blocking reverse.",
        "builder": build_copper_diode_circuit,
    },
    {
        "id": "delay_loop",
        "name": "Delay Coil",
        "badge": "DLY",
        "category": "Logic",
        "archetype": "meter",
        "color": [0.26, 0.64, 0.98, 1.0],
        "description": "Pure copper serpentine delay line (26-tick propagation).",
        "builder": build_delay_loop_circuit,
    },
    {
        "id": "xor_gate",
        "name": "Copper XOR",
        "badge": "XOR",
        "category": "Logic",
        "archetype": "pad",
        "color": [0.64, 0.42, 0.98, 1.0],
        "description": "Pure 4-state Wireworld XOR gate (IN_A ^ IN_B -> OUT).",
        "builder": build_xor_gate_circuit,
    },
    {
        "id": "and_gate",
        "name": "AND Gate",
        "badge": "AND",
        "category": "Logic",
        "archetype": "pad",
        "color": [0.86, 0.36, 0.94, 1.0],
        "description": "2-input coincidence gate emitting only when IN_A and IN_B coincide.",
        "builder": build_and_gate_circuit,
    },
    {
        "id": "pulse_counter",
        "name": "Pulse Counter",
        "badge": "CNT",
        "category": "Counters",
        "archetype": "meter",
        "color": [0.20, 0.76, 1.0, 1.0],
        "description": "Pulse counter with RST input, Reset button, and live readout.",
        "builder": build_pulse_counter_circuit,
    },
    {
        "id": "loop_counter",
        "name": "Auto Counter",
        "badge": "AUTO",
        "category": "Counters",
        "archetype": "meter",
        "color": [0.12, 0.92, 0.74, 1.0],
        "description": "Nested chip: Copper Loop wired into Pulse Counter and Display.",
        "builder": build_loop_counter_circuit,
    },
    {
        "id": "binary_counter",
        "name": "4-Bit Ripple",
        "badge": "BIN4",
        "category": "Counters",
        "archetype": "meter",
        "color": [0.98, 0.74, 0.18, 1.0],
        "description": "4-stage binary ripple counter composed of nested DIV2 bit chips.",
        "builder": build_binary_counter_circuit,
    },
    {
        "id": "signal_display",
        "name": "Signal Readout",
        "badge": "DSP",
        "category": "I/O",
        "archetype": "meter",
        "color": [1.0, 0.78, 0.20, 1.0],
        "description": "Digital bus readout display and RX activity LED.",
        "builder": build_signal_display_circuit,
    },
    {
        "id": "haptic_led",
        "name": "Torch & Buzz",
        "badge": "OUT",
        "category": "I/O",
        "archetype": "switch",
        "color": [0.96, 0.44, 0.24, 1.0],
        "description": "Hardware actuator chip driving the LED torch and haptic buzzer.",
        "builder": build_haptic_led_circuit,
    },
    {
        "id": "tone_synth",
        "name": "Tone Synth",
        "badge": "SND",
        "category": "I/O",
        "archetype": "pad",
        "color": [0.24, 0.86, 1.0, 1.0],
        "description": "Multi-mode synth (Penta/Chrom/Linear/Raw Hz) with separate Trig IN and Freq CV pins.",
        "builder": build_tone_synth_circuit,
    },
    {
        "id": "lux_sensor",
        "name": "Lux Sensor",
        "badge": "LUX",
        "category": "I/O",
        "archetype": "meter",
        "color": [0.98, 0.62, 0.16, 1.0],
        "description": "Ambient light sensor chip with Dark<100 threshold LED and readout.",
        "builder": build_lux_sensor_circuit,
    },
    {
        "id": "tilt_imu",
        "name": "Tilt IMU",
        "badge": "IMU",
        "category": "I/O",
        "archetype": "meter",
        "color": [0.18, 0.86, 0.56, 1.0],
        "description": "Accelerometer pitch sensor chip with Tilt>15 threshold LED.",
        "builder": build_tilt_imu_circuit,
    },
    {
        "id": "mic_peak",
        "name": "Mic Peak",
        "badge": "MIC",
        "category": "I/O",
        "archetype": "meter",
        "color": [0.96, 0.34, 0.32, 1.0],
        "description": "Sound dB sensor with Clap>55 trigger gate and live dB display.",
        "builder": build_mic_peak_circuit,
    },
    {
        "id": "half_adder",
        "name": "Half Adder",
        "badge": "ADD",
        "category": "Machines",
        "archetype": "pad",
        "color": [0.46, 0.72, 1.0, 1.0],
        "description": "Composed machine nesting Copper XOR + AND Gate + crossover bridge.",
        "builder": build_half_adder_circuit,
    },
    {
        "id": "poly_die",
        "name": "Poly Die D20",
        "badge": "D20",
        "category": "Machines",
        "archetype": "pad",
        "color": [0.84, 0.34, 0.98, 1.0],
        "description": "True-random D20 polyhedral roller with Roll IN, d20 display, and haptic buzz.",
        "builder": build_poly_die_circuit,
    },
    {
        "id": "gated_stopwatch",
        "name": "Stopwatch",
        "badge": "TIM",
        "category": "Machines",
        "archetype": "switch",
        "color": [0.16, 0.68, 0.98, 1.0],
        "description": "Gated Run/Stop clock feeding nested Pulse Counter with Reset key.",
        "builder": build_gated_stopwatch_circuit,
    },
    {
        "id": "step_sequencer",
        "name": "4-Step Seq",
        "badge": "SEQ",
        "category": "Machines",
        "archetype": "meter",
        "color": [0.12, 0.94, 0.62, 1.0],
        "description": "4-step chasing sequencer nesting Copper Loop -> Mod-4 Counter.",
        "builder": build_step_sequencer_circuit,
    },
    {
        "id": "full_adder",
        "name": "Full Adder",
        "badge": "FADD",
        "category": "Machines",
        "archetype": "pad",
        "color": [0.56, 0.50, 1.0, 1.0],
        "description": "3-level fractal Full Adder nesting two Half Adders and Cin sync.",
        "builder": build_full_adder_circuit,
    },
    {
        "id": "adder_2bit",
        "name": "2-Bit Adder",
        "badge": "ADD2",
        "category": "Machines",
        "archetype": "meter",
        "color": [0.42, 0.60, 1.0, 1.0],
        "description": "4-level fractal 2-bit ripple-carry adder (Half Adder + Full Adder).",
        "builder": build_adder_2bit_circuit,
    },
    {
        "id": "shift_register",
        "name": "4-Bit Shift",
        "badge": "SHF4",
        "category": "Machines",
        "archetype": "meter",
        "color": [0.96, 0.56, 0.22, 1.0],
        "description": "4-bit serial shift register with Push 1 / Push 0 keys and carry OUT.",
        "builder": build_shift_register_circuit,
    },
    {
        "id": "signal_scope",
        "name": "Signal Scope",
        "badge": "OSC",
        "category": "I/O",
        "archetype": "meter",
        "color": [0.12, 0.96, 0.68, 1.0],
        "description": "Pass-through waveform scope tile plotting live incoming signal pulses.",
        "builder": build_signal_scope_circuit,
    },
    {
        "id": "if_gate",
        "name": "If Gate",
        "badge": "<10",
        "category": "Logic",
        "archetype": "switch",
        "color": [0.94, 0.45, 0.95, 1.0],
        "description": "Programmable comparator gate (<, <=, ==, >=, >, !=) with fine front-panel tuning.",
        "builder": build_if_gate_circuit,
    },
    {
        "id": "pulse_clock",
        "name": "Pulse Clock",
        "badge": "CLK",
        "category": "Basics",
        "archetype": "switch",
        "color": [0.98, 0.72, 0.20, 1.0],
        "description": "Configurable periodic pulse clock (11t default) with Run/Stop and speed controls.",
        "builder": build_pulse_clock_circuit,
    },
    {
        "id": "math_scale",
        "name": "Math Scale",
        "badge": "*40",
        "category": "Logic",
        "archetype": "meter",
        "color": [0.12, 0.88, 0.78, 1.0],
        "description": "Arithmetic signal scaler (+, -, *, /, %) for mapping rolls or sensors to Hz and thresholds.",
        "builder": build_math_scale_circuit,
    },
]


def install_fundamental_modules(modules_dir):
    """Write all 24 foundational and composed Wireworld+ `circuit.json` modules into `modules_dir`."""
    os.makedirs(modules_dir, exist_ok=True)
    os.makedirs(os.path.join(modules_dir, "scratch"), exist_ok=True)
    created = []
    for spec in FUNDAMENTAL_SPECS:
        mod_id = spec["id"]
        mod_dir = os.path.join(modules_dir, mod_id)
        os.makedirs(mod_dir, exist_ok=True)

        eng = spec["builder"]()
        circuit_data = eng.to_dict()
        circuit_data["format"] = "wireworld_pcb"
        circuit_data["name"] = _clean_ascii(spec["name"], mod_id)
        circuit_data["badge"] = _short_badge(spec["badge"], mod_id)
        circuit_data["color"] = list(spec["color"])

        with open(os.path.join(mod_dir, "circuit.json"), "w", encoding="utf-8") as f:
            json.dump(circuit_data, f, indent=2)

        manifest = {
            "id": mod_id,
            "name": spec["name"],
            "version": "1.0.0",
            "author": "openhub",
            "category": spec["category"],
            "archetype": spec["archetype"],
            "badge": spec["badge"],
            "color": spec["color"],
            "description": spec["description"],
            "entrypoint": "circuit.json",
            "trust_level": "trusted",
        }
        with open(os.path.join(mod_dir, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)
        created.append(mod_id)
    return created
