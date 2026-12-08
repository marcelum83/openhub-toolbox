"""Tests for AGY Terminal OpenHubModule and sync_server /api/agy helpers."""
import json
import os

from core.module_manager import ModuleManager
from core.runner import ModuleLoader, verify_module_code
from core.security import HostAPI
from core.sync_server import (
    build_agy_command,
    parse_agy_json_output,
    parse_agy_stream_event,
    run_pc_shell,
)


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_build_agy_command_formats_flags():
    cmd_auto = build_agy_command("hello", agy_bin="/usr/local/bin/agy")
    assert "--dangerously-skip-permissions" in cmd_auto
    assert "--mode" not in cmd_auto

    cmd = build_agy_command(
        "list modules",
        conversation_id="conv-123",
        mode="plan",
        timeout_s=90,
        agy_bin="/usr/local/bin/agy",
    )
    assert cmd[:4] == ["/usr/local/bin/agy", "-p", "list modules", "--output-format"]
    assert "json" in cmd
    assert "--mode" in cmd and "plan" in cmd
    assert "--conversation" in cmd and "conv-123" in cmd
    assert "--print-timeout" in cmd and "90s" in cmd


def test_parse_agy_json_output_extracts_response_and_conversation_id():
    raw = json.dumps({
        "result": "Created solar_tilt module.",
        "conversation_id": "abc-456",
    })
    parsed = parse_agy_json_output(raw, returncode=0)
    assert parsed["ok"] is True
    assert parsed["output"] == "Created solar_tilt module."
    assert parsed["conversation_id"] == "abc-456"

    # Graceful fallback for plain text output
    plain = parse_agy_json_output("plain text reply", returncode=0)
    assert plain["ok"] is True
    assert plain["output"] == "plain text reply"
    assert plain["conversation_id"] is None


def test_run_pc_shell_executes_command():
    res = run_pc_shell("echo openhub_ok", cwd=REPO_ROOT, timeout_s=10)
    assert res["ok"] is True
    assert "openhub_ok" in res["output"]


def test_agy_terminal_module_scans_and_loads_cleanly():
    mgr = ModuleManager(REPO_ROOT)
    perm, _ = mgr.scan()
    found = [d for d in perm if d.id == "agy_terminal"]
    assert len(found) == 1
    desc = found[0]
    assert desc.entrypoint.endswith("main.py")

    code = mgr.read_code(desc)
    ok, msg = verify_module_code(code, dry_run=True)
    assert ok, msg

    widget = ModuleLoader.load_module_widget(desc, HostAPI(desc.id, storage_root=REPO_ROOT), safe=False)
    assert type(widget).__name__ == "OpenHubModule"
    assert widget.mode == "agy"
    widget.toggle_mode()
    assert widget.mode == "shell"
    widget.on_pause()


def test_agy_terminal_pulls_new_modules_from_pc_catalog():
    import tempfile

    mgr = ModuleManager(REPO_ROOT)
    perm, _ = mgr.scan()
    desc = next(d for d in perm if d.id == "agy_terminal")

    with tempfile.TemporaryDirectory() as tmp:
        widget = ModuleLoader.load_module_widget(desc, HostAPI(desc.id, storage_root=tmp), safe=False)
        sample_code = (
            "from kivy.uix.boxlayout import BoxLayout\n"
            "class OpenHubModule(BoxLayout):\n"
            "    pass\n"
        )
        fake_manifest = {
            "id": "wind_chill_calc",
            "name": "Wind Chill Calc",
            "category": "Tools",
            "entrypoint": "main.py",
        }

        def _fake_fetch(url):
            if url.endswith("/api/modules/catalog"):
                return [{**fake_manifest, "dir_name": "wind_chill_calc", "mtime": 9999999999.0}]
            if url.endswith("/api/modules/download/wind_chill_calc"):
                return {"manifest": fake_manifest, "entrypoint": "main.py", "code": sample_code}
            raise AssertionError(f"Unexpected URL: {url}")

        pulled = widget._pull_modules_from_pc_sync("10.0.0.2:8080", tmp, fetch_json=_fake_fetch)
        assert pulled == ["wind_chill_calc"]

        phone_mgr = ModuleManager(tmp)
        phone_perm, _ = phone_mgr.scan()
        assert any(d.id == "wind_chill_calc" for d in phone_perm)
        assert os.path.isfile(os.path.join(tmp, "modules", "wind_chill_calc", "main.py.txt"))
        widget.on_pause()


def test_parse_agy_stream_event_handles_init_delta_tool_and_result():
    ev_init = parse_agy_stream_event(json.dumps({"event": "init", "conversation_id": "c-1"}))
    assert ev_init == {"type": "init", "conversation_id": "c-1"}

    ev_delta = parse_agy_stream_event(json.dumps({
        "event": "step_update",
        "step_update": {
            "conversation_id": "c-1",
            "state": "ACTIVE",
            "step_type": "agent_response",
            "text_delta": "Hello ",
        },
    }))
    assert ev_delta == {"type": "delta", "text": "Hello ", "conversation_id": "c-1"}

    ev_tool = parse_agy_stream_event(json.dumps({
        "event": "step_update",
        "step_update": {
            "conversation_id": "c-1",
            "state": "ACTIVE",
            "step_type": "tool_call",
            "tool_name": "write_to_file",
        },
    }))
    assert ev_tool == {"type": "tool", "text": "[write_to_file]", "conversation_id": "c-1"}

    ev_res = parse_agy_stream_event(json.dumps({
        "event": "result",
        "result": {"conversation_id": "c-1", "status": "SUCCESS", "response": "Hello world"},
    }))
    assert ev_res["type"] == "result" and ev_res["ok"] is True and ev_res["output"] == "Hello world"
