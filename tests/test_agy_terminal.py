"""Tests for AGY Terminal OpenHubModule and sync_server /api/agy helpers."""
import json
import os

from core.module_manager import ModuleManager
from core.runner import ModuleLoader, verify_module_code
from core.security import HostAPI
from core.sync_server import build_agy_command, parse_agy_json_output, run_pc_shell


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
