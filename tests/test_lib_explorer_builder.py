"""Tests for OpenHub's codegen, AST extraction, and L-system seed generation."""
import ast
import json
import os
import sys
import unittest

os.environ.setdefault("KIVY_NO_ARGS", "1")
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from core.codegen import (
    WIDGET_CATALOG,
    extract_nodes_from_python,
    extract_nodes_from_seed,
    generate_lsystem_seed_data,
    generate_python_module_code,
)
from core.lsystem_ui import grow_ui_from_seed


class TestLibExplorerBuilder(unittest.TestCase):
    def test_generate_python_module_code_is_valid_and_runnable(self):
        nodes = [
            {
                "kind": "button",
                "label": "Ping",
                "script": 'state["pinged"] = True\nlog("PONG")',
            },
            {
                "kind": "toggle",
                "label": "Pump",
                "script": 'state["pump"] = value\nlog(f"pump={value}")',
            },
            {
                "kind": "slider",
                "label": "Dimmer",
                "script": 'state["dim"] = int(value)',
            },
        ]
        code = generate_python_module_code(nodes, title="Test Deck")
        ast.parse(code)

        ns = {}
        exec(compile(code, "<generated_test>", "exec"), ns)
        inst = ns["OpenHubModule"]()
        inst._on_node_0(None, True)
        inst._on_node_1(None, True)
        inst._on_node_2(None, 75)
        self.assertTrue(inst.state["pinged"])
        self.assertTrue(inst.state["pump"])
        self.assertEqual(inst.state["dim"], 75)
        self.assertEqual(inst.lbl_log.text, "pump=True")
        self.assertGreaterEqual(len(WIDGET_CATALOG), 8)

    def test_generate_lsystem_seed_grows_cleanly(self):
        nodes = [
            {"kind": "button", "label": "Reset", "endpoint": "/reset"},
            {"kind": "toggle", "label": "Fan", "endpoint": "/fan"},
            {"kind": "slider", "label": "Lights", "endpoint": "/lights"},
            {"kind": "gauge", "label": "Tank", "endpoint": "/tank"},
        ]
        seed = generate_lsystem_seed_data(nodes, title="Studio Seed")
        encoded = json.dumps(seed)
        parsed = json.loads(encoded)
        widget = grow_ui_from_seed(parsed)
        self.assertIsNotNone(widget)
        self.assertGreaterEqual(len(widget.children), 4)

    def test_extract_nodes_from_existing_seed(self):
        seed_data = {
            "node_type": "module_container",
            "title": "Van Micro-Grid",
            "children": [
                {"node_type": "sensor_readout", "label": "House Batt", "data_endpoint": "/batt"},
                {
                    "node_type": "row_container",
                    "label": "Relays",
                    "children": [
                        {"node_type": "actuator_toggle", "label": "Heater", "control_endpoint": "/heater"},
                        {"node_type": "sparkline_chart", "label": "Solar", "data_endpoint": "/solar"},
                    ],
                },
                {
                    "node_type": "grid_container",
                    "label": "Telemetry",
                    "children": [
                        {"node_type": "gauge_bar", "label": "Water", "range": [0, 100]},
                        {"node_type": "homeostasis_rule", "label": "Load Shed", "sensor_endpoint": "/batt"},
                    ],
                },
                {"node_type": "action_button", "label": "Sync All", "control_endpoint": "/sync"},
            ],
        }
        extracted = extract_nodes_from_seed(seed_data)
        self.assertGreaterEqual(len(extracted), 4)
        kinds = {n["kind"] for n in extracted}
        self.assertIn("row", kinds)
        self.assertIn("grid", kinds)
        nested_kinds = {ch["kind"] for n in extracted for ch in n.get("children", [])}
        self.assertIn("sparkline", nested_kinds)
        self.assertIn("homeostasis", nested_kinds)

    def test_nested_container_codegen_and_seed_roundtrip(self):
        nodes = [
            {
                "kind": "grid",
                "is_container": True,
                "label": "Sensors",
                "color": (0.7, 0.5, 0.9, 1.0),
                "children": [
                    {"kind": "button", "label": "Ping", "endpoint": "/ping", "script": 'state["p"] = True'},
                    {"kind": "toggle", "label": "Pump", "endpoint": "/pump", "script": 'state["q"] = value'},
                ],
            },
            {
                "kind": "row",
                "is_container": True,
                "label": "Row",
                "color": (0.4, 0.7, 0.9, 1.0),
                "children": [
                    {"kind": "slider", "label": "Dim", "endpoint": "/dim", "script": "pass"},
                ],
            },
        ]
        py_code = generate_python_module_code(nodes, title="Nested Studio")
        ast.parse(py_code)
        ns = {}
        exec(compile(py_code, "<nested_gen>", "exec"), ns)
        inst = ns["OpenHubModule"]()
        self.assertIsNotNone(inst)

        seed = generate_lsystem_seed_data(nodes, title="Nested Seed")
        self.assertEqual(seed["children"][0]["node_type"], "grid_container")
        self.assertEqual(len(seed["children"][0]["children"]), 2)
        self.assertEqual(seed["children"][1]["node_type"], "row_container")
        widget = grow_ui_from_seed(seed)
        self.assertIsNotNone(widget)

    def test_fork_python_module_extract_and_embed(self):
        sample_py = """
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.slider import Slider

class OpenHubModule(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.add_widget(Button(text="Pulse Relay"))
        self.add_widget(Slider(min=0, max=100))
"""
        extracted = extract_nodes_from_python(sample_py, source_name="PumpTool")
        self.assertEqual([n["kind"] for n in extracted], ["button", "slider"])
        self.assertEqual(extracted[0]["label"], "Pulse Relay")

        embed_node = {"kind": "module", "module_id": "copper_loop", "label": "Copper Loop"}
        seed = generate_lsystem_seed_data([embed_node], title="Embedded Copper Loop")
        self.assertEqual(seed["children"][0]["node_type"], "module_embed")
        grown = grow_ui_from_seed(seed)
        self.assertIsNotNone(grown)


if __name__ == "__main__":
    unittest.main()
