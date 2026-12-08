"""Unit and integration tests for OpenHub's L-system generative UI engine."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer

# Ensure project root is on sys.path and prevent Kivy from parsing unittest CLI args
os.environ.setdefault("KIVY_NO_ARGS", "1")
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from kivy.clock import Clock

from core.discovery import discover_edge_nodes
from core.forge_agent import ForgeEngine
from core.lsystem_ui import (
    LSystemContext,
    LSystemRootWidget,
    evaluate_hysteresis,
    expand_seed,
    grow_ui_from_seed,
    register_rule,
)
from core.module_manager import ModuleManager
from core.runner import ModuleLoader
from core.scanner import ModuleScanner
from core.security import HostAPI
from tools.pi_node_server import EdgeNodeState, make_handler


class _MockDeviceState:
    def __init__(self):
        self.battery_v = 12.95
        self.received_posts = []


def _start_mock_server():
    state = _MockDeviceState()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/batt":
                body = json.dumps({"value": state.battery_v}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            state.received_posts.append((self.path, json.loads(raw)))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok": true}')

        def log_message(self, format, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port, state


class TestLSystemUI(unittest.TestCase):
    def test_scanner_and_loader_support_json_seed_module(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = os.path.join(tmp, "van_microgrid")
            os.makedirs(mod_dir, exist_ok=True)
            with open(os.path.join(mod_dir, "manifest.json"), "w", encoding="utf-8") as f:
                json.dump({"id": "van_microgrid", "name": "Van Micro-Grid", "category": "Field", "entrypoint": "seed.json"}, f)
            with open(os.path.join(mod_dir, "seed.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "node_type": "module_container",
                    "title": "Van Micro-Grid",
                    "force_sim": True,
                    "children": [
                        {"node_type": "sensor_readout", "label": "House Batt", "data_endpoint": "/batt", "unit": "V", "sim_value": 12.8},
                        {"node_type": "actuator_toggle", "label": "Pump", "control_endpoint": "/pump"},
                    ],
                }, f)

            scanner = ModuleScanner(tmp)
            permanent, _ = scanner.scan_all()
            van_desc = next((m for m in permanent if m.id == "van_microgrid"), None)
            self.assertIsNotNone(van_desc, "van_microgrid should be discovered by ModuleScanner")
            self.assertTrue(van_desc.entrypoint.endswith("seed.json"))

            host_api = HostAPI(module_id=van_desc.id, storage_root=ROOT_DIR)
            widget = ModuleLoader.load_module_widget(van_desc, host_api)
            self.assertIsInstance(widget, LSystemRootWidget)
            self.assertIs(widget.host_api, host_api)
            self.assertGreater(len(widget.tree_host.children), 0)

            # Lifecycle start/stop must clean up scheduled events
            widget.on_resume()
            self.assertGreater(len(widget.ctx._scheduled_events), 0)
            widget.on_pause()
            self.assertEqual(len(widget.ctx._scheduled_events), 0)
            self.assertFalse(widget.ctx._alive)

    def test_unknown_node_type_and_max_depth_guards(self):
        ctx = LSystemContext(force_sim=True)
        unknown_w = grow_ui_from_seed({"node_type": "quantum_flux"}, ctx=ctx)
        self.assertIn("Unknown node_type", unknown_w.text)

        deep_w = grow_ui_from_seed({"node_type": "module_container", "children": []}, ctx=ctx, depth=17, max_depth=16)
        self.assertIn("Max L-system recursion depth", deep_w.text)

    def test_custom_rule_registration(self):
        from kivy.uix.label import Label

        register_rule(
            "custom_test_badge",
            lambda data, ctx: Label(text=f"CUSTOM:{data.get('tag', '')}"),
            is_container=False,
        )
        ctx = LSystemContext(force_sim=True)
        w = grow_ui_from_seed({"node_type": "custom_test_badge", "tag": "SOLAR"}, ctx=ctx)
        self.assertEqual(w.text, "CUSTOM:SOLAR")

    def test_live_http_sensor_and_actuator_roundtrip(self):
        server, port, state = _start_mock_server()
        try:
            seed = {
                "node_type": "module_container",
                "title": "Live Test Node",
                "base_url": f"http://127.0.0.1:{port}",
                "simulate_offline": False,
                "children": [
                    {
                        "node_type": "sensor_readout",
                        "label": "Batt",
                        "data_endpoint": "/batt",
                        "unit": "V",
                        "precision": 2,
                    },
                    {
                        "node_type": "actuator_toggle",
                        "label": "Pump",
                        "control_endpoint": "/pump",
                        "initial": False,
                    },
                ],
            }
            root = LSystemRootWidget(seed_data=seed)
            root.on_resume()

            # Pump Kivy Clock briefly for initial async HTTP GET
            deadline = time.time() + 2.0
            container = root.tree_host.children[0]
            # container children are added top-to-bottom so Kivy stores reversed order
            sensor_card = container.children[1]
            toggle_row = container.children[0]
            sensor_val_lbl = sensor_card.children[0]
            toggle_btn = toggle_row.children[0]

            while time.time() < deadline and sensor_val_lbl.text == "--":
                Clock.tick()
                time.sleep(0.03)

            self.assertEqual(sensor_val_lbl.text, "12.95 V")

            # Trigger toggle button press and pump Clock for async HTTP POST
            toggle_btn.dispatch("on_release")
            deadline = time.time() + 2.0
            while time.time() < deadline and not state.received_posts:
                Clock.tick()
                time.sleep(0.03)

            self.assertEqual(state.received_posts, [("/pump", {"state": True})])
            root.on_pause()
        finally:
            server.shutdown()
            server.server_close()

    def test_gauge_bar_and_sparkline_rules(self):
        seed = {
            "node_type": "module_container",
            "title": "Visual Nodes",
            "force_sim": True,
            "children": [
                {
                    "node_type": "gauge_bar",
                    "label": "Water Tank",
                    "range": [0, 100],
                    "unit": "%",
                    "sim_value": 75,
                },
                {
                    "node_type": "sparkline_chart",
                    "label": "Solar Trend",
                    "unit": "W",
                    "sim_value": 240,
                    "sim_range": [100, 400],
                },
            ],
        }
        root = LSystemRootWidget(seed_data=seed)
        root.on_resume()
        for _ in range(3):
            Clock.tick()
            time.sleep(0.02)

        container = root.tree_host.children[0]
        gauge_card = container.children[1]
        spark_card = container.children[0]
        gauge_val_lbl = gauge_card.children[1].children[0]
        spark_val_lbl = spark_card.children[1].children[0]
        self.assertIn("%", gauge_val_lbl.text)
        self.assertIn("W", spark_val_lbl.text)
        root.on_pause()

    def test_json_fork_scan_and_promote_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = ModuleManager(tmpdir)
            seed_obj = {"node_type": "module_container", "title": "Temp Node", "children": []}
            scratch_desc = mgr.create_scratch(json.dumps(seed_obj), prompt="van_seed", extension=".json")
            self.assertTrue(scratch_desc.entrypoint.endswith(".json"))

            _, scratch_list = mgr.scan()
            self.assertEqual(len(scratch_list), 1)
            self.assertTrue(scratch_list[0].entrypoint.endswith(".json"))

            perm_desc = mgr.promote_to_permanent(scratch_desc, "Van Seed Tool", category="Field")
            self.assertTrue(perm_desc.entrypoint.endswith("seed.json"))

            fork_desc = mgr.fork(perm_desc)
            self.assertTrue(fork_desc.entrypoint.endswith(".json"))

    def test_forge_json_seed_fallback_mutator(self):
        forge = ForgeEngine()
        base_seed = json.dumps({"node_type": "module_container", "title": "Van", "children": []})
        self.assertTrue(forge._looks_like_json_seed(base_seed))

        out = forge._fallback_json_mutator("Add heater toggle", base_seed)
        extracted = forge._extract_json(out)
        self.assertTrue(forge._is_valid_json_seed(extracted))
        parsed = json.loads(extracted)
        self.assertEqual(parsed["children"][0]["node_type"], "actuator_toggle")
        self.assertEqual(parsed["children"][0]["label"], "Heater Toggle")

    def test_pi_node_server_serves_seed_and_handles_actuators(self):
        state = EdgeNodeState()
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/seed.json", timeout=2) as resp:
                seed = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(seed["node_type"], "module_container")
            self.assertEqual(seed["base_url"], f"http://127.0.0.1:{port}")

            root = LSystemRootWidget(seed_data=seed)
            root.on_resume()
            deadline = time.time() + 2.0
            while time.time() < deadline and root.ctx._last_mode != "LIVE":
                Clock.tick()
                time.sleep(0.03)
            self.assertEqual(root.ctx._last_mode, "LIVE")
            root.on_pause()
        finally:
            server.shutdown()
            server.server_close()

    def test_hysteresis_and_homeostasis_rule_trigger_and_restore(self):
        # Verify hysteresis bands prevent relay chatter
        self.assertTrue(evaluate_hysteresis(11.8, False, "<", 11.9, hysteresis=0.3))
        self.assertTrue(evaluate_hysteresis(12.0, True, "<", 11.9, hysteresis=0.3))
        self.assertFalse(evaluate_hysteresis(12.2, True, "<", 11.9, hysteresis=0.3))

        server, port, state = _start_mock_server()
        try:
            state.battery_v = 11.7  # Below 11.9V threshold -> triggers shed
            seed = {
                "node_type": "module_container",
                "title": "Homeostasis Test",
                "base_url": f"http://127.0.0.1:{port}",
                "simulate_offline": False,
                "poll_interval": 0.4,
                "children": [
                    {
                        "node_type": "homeostasis_rule",
                        "id": "low_batt",
                        "label": "Load Shed",
                        "sensor_endpoint": "/batt",
                        "operator": "<",
                        "threshold": 11.9,
                        "hysteresis": 0.3,
                        "unit": "V",
                        "target_endpoint": "/lights/dim",
                        "target_payload": {"value": 0},
                        "restore_payload": {"value": 40},
                    }
                ],
            }
            root = LSystemRootWidget(seed_data=seed)
            root.on_resume()

            deadline = time.time() + 2.0
            while time.time() < deadline and not state.received_posts:
                Clock.tick()
                time.sleep(0.03)
            self.assertEqual(state.received_posts, [("/lights/dim", {"value": 0})])

            # Recover above threshold + hysteresis (12.2V) -> dispatches restore_payload
            state.battery_v = 12.3
            deadline = time.time() + 2.0
            while time.time() < deadline and len(state.received_posts) < 2:
                Clock.tick()
                time.sleep(0.05)
            self.assertEqual(state.received_posts[1], ("/lights/dim", {"value": 40}))
            root.on_pause()
        finally:
            server.shutdown()
            server.server_close()

    def test_edge_node_autonomous_homeostasis_loop(self):
        edge = EdgeNodeState()
        edge.read_battery_v = lambda: 11.7
        edge.read_cabin_temp = lambda: 28.0
        edge.step_homeostasis()
        self.assertTrue(edge.rules["low_batt_shed"]["triggered"])
        self.assertEqual(edge.lights_dim, 0)
        self.assertTrue(edge.rules["thermal_vent"]["triggered"])
        self.assertTrue(edge.fan_power)

        # Within hysteresis deadband (12.0V < 12.2V), load shed stays active
        edge.read_battery_v = lambda: 12.0
        edge.step_homeostasis()
        self.assertTrue(edge.rules["low_batt_shed"]["triggered"])

        # Above 12.2V clears load shed and restores lights
        edge.read_battery_v = lambda: 12.4
        edge.step_homeostasis()
        self.assertFalse(edge.rules["low_batt_shed"]["triggered"])
        self.assertEqual(edge.lights_dim, 40)

    def test_node_graft_docks_remote_seed_and_handles_cycles_and_fallback(self):
        state = EdgeNodeState()
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            seed = {
                "node_type": "module_container",
                "title": "Composite Organism",
                "simulate_offline": False,
                "children": [
                    {
                        "node_type": "node_graft",
                        "title": "Van Pi Bus",
                        "seed_url": f"http://127.0.0.1:{port}/seed.json",
                    },
                    {
                        "node_type": "node_graft",
                        "title": "Offline Shed",
                        "seed_url": "http://127.0.0.1:9/seed.json",
                        "fallback_seed": {
                            "node_type": "status_banner",
                            "text": "Detached Fallback Banner",
                        },
                    },
                ],
            }
            root = LSystemRootWidget(seed_data=seed)
            root.on_resume()

            container = root.tree_host.children[0]
            # container children are reversed: [1]=Van Pi Bus, [0]=Offline Shed
            graft_live = container.children[1]
            graft_fallback = container.children[0]

            deadline = time.time() + 2.5
            while time.time() < deadline:
                Clock.tick()
                if len(graft_live.children[0].children) > 0 and len(graft_fallback.children[0].children) > 0:
                    # Wait until child context actually docked
                    status_lbl = graft_live.children[1].children[1]
                    if status_lbl.text == "DOCKED":
                        break
                time.sleep(0.03)

            self.assertEqual(graft_live.children[1].children[1].text, "DOCKED")
            self.assertEqual(graft_fallback.children[1].children[1].text, "FALLBACK")
            self.assertGreater(len(root.ctx._child_contexts), 0)
            root.on_pause()
            self.assertFalse(all(c._alive for c in root.ctx._child_contexts))
        finally:
            server.shutdown()
            server.server_close()

    def test_greenhouse_loop_seed_module_loads(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = os.path.join(tmp, "greenhouse_loop")
            os.makedirs(mod_dir, exist_ok=True)
            with open(os.path.join(mod_dir, "manifest.json"), "w", encoding="utf-8") as f:
                json.dump({"id": "greenhouse_loop", "name": "Greenhouse Loop", "category": "Field", "entrypoint": "seed.json"}, f)
            with open(os.path.join(mod_dir, "seed.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "node_type": "module_container",
                    "title": "Greenhouse Loop",
                    "force_sim": True,
                    "children": [
                        {"node_type": "homeostasis_rule", "id": "vent", "label": "Vent", "sensor_endpoint": "/temp", "operator": ">", "threshold": 28.0, "target_endpoint": "/fan"}
                    ],
                }, f)

            scanner = ModuleScanner(tmp)
            permanent, _ = scanner.scan_all()
            gh_desc = next((m for m in permanent if m.id == "greenhouse_loop"), None)
            self.assertIsNotNone(gh_desc)
            host_api = HostAPI(module_id=gh_desc.id, storage_root=ROOT_DIR)
            widget = ModuleLoader.load_module_widget(gh_desc, host_api)
            self.assertIsInstance(widget, LSystemRootWidget)
            widget.on_pause()

    def test_parametric_lsystem_expand_seed_rules_and_repeat(self):
        seed = {
            "node_type": "module_container",
            "title": "4-Relay Board",
            "rules": {
                "relay_btn": {
                    "node_type": "actuator_toggle",
                    "label": "Relay $i",
                    "control_endpoint": "/relay/$i",
                }
            },
            "children": [
                {
                    "node_type": "grid_container",
                    "cols": 2,
                    "repeat": 4,
                    "start": 1,
                    "template": {"symbol": "relay_btn", "params": {"i": "$i"}},
                },
                {
                    "node_type": "row_container",
                    "items": ["Pump", "Fan"],
                    "template": {
                        "node_type": "action_button",
                        "label": "$item",
                        "control_endpoint": "/act/$idx",
                    },
                },
            ],
        }
        expanded = expand_seed(seed)
        grid = expanded["children"][0]
        self.assertEqual(len(grid["children"]), 4)
        self.assertEqual(grid["children"][0]["label"], "Relay 1")
        self.assertEqual(grid["children"][3]["control_endpoint"], "/relay/4")

        row = expanded["children"][1]
        self.assertEqual([c["label"] for c in row["children"]], ["Pump", "Fan"])
        self.assertEqual(row["children"][1]["control_endpoint"], "/act/1")

        # Grows cleanly into Kivy widgets
        widget = grow_ui_from_seed(seed)
        self.assertIsNotNone(widget)

    def test_discover_edge_nodes_and_edge_dock_module(self):
        state = EdgeNodeState()
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            found = []
            discover_edge_nodes(
                timeout=0.3,
                ports=(port,),
                extra_hosts=["127.0.0.1"],
                callback=lambda nodes: found.append(nodes),
            )
            deadline = time.time() + 3.0
            while time.time() < deadline and not found:
                Clock.tick()
                time.sleep(0.03)
            self.assertEqual(len(found), 1)
            self.assertTrue(any(n["seed_url"] == f"http://127.0.0.1:{port}/seed.json" for n in found[0]))

            with tempfile.TemporaryDirectory() as tmp:
                mod_dir = os.path.join(tmp, "edge_dock")
                os.makedirs(mod_dir, exist_ok=True)
                with open(os.path.join(mod_dir, "manifest.json"), "w", encoding="utf-8") as f:
                    json.dump({"id": "edge_dock", "name": "Edge Dock", "category": "Field", "entrypoint": "seed.json"}, f)
                with open(os.path.join(mod_dir, "seed.json"), "w", encoding="utf-8") as f:
                    json.dump({
                        "node_type": "module_container",
                        "title": "Edge Dock",
                        "force_sim": True,
                        "children": [{"node_type": "edge_dock", "title": "LAN Nodes"}],
                    }, f)

                scanner = ModuleScanner(tmp)
                permanent, _ = scanner.scan_all()
                dock_desc = next((m for m in permanent if m.id == "edge_dock"), None)
                self.assertIsNotNone(dock_desc)
                host_api = HostAPI(module_id=dock_desc.id, storage_root=ROOT_DIR)
                widget = ModuleLoader.load_module_widget(dock_desc, host_api)
                self.assertIsInstance(widget, LSystemRootWidget)
                widget.on_pause()
        finally:
            server.shutdown()
            server.server_close()

    def test_module_embed_loads_real_python_module_and_guards_cycles(self):
        seed = {
            "node_type": "module_container",
            "title": "Composite Deck",
            "children": [
                {
                    "node_type": "module_embed",
                    "module_id": "copper_loop",
                    "title": "Embedded Copper Loop",
                    "height": 220,
                }
            ],
        }
        root = LSystemRootWidget(seed_data=seed)
        root.on_resume()
        self.assertEqual(len(root.ctx._embedded_widgets), 1)
        root.on_pause()

        # Cycle guard prevents self-embedding loop
        ctx = LSystemContext(visited_module_ids={"copper_loop"})
        cycled = grow_ui_from_seed({"node_type": "module_embed", "module_id": "copper_loop"}, ctx=ctx)
        self.assertIn("Cycle prevented", cycled.children[0].text)


if __name__ == "__main__":
    unittest.main()

