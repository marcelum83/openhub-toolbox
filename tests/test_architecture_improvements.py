import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ArchitectureImprovementsTests(unittest.TestCase):
    def test_config_manager_and_apk_secret_exclusion(self):
        from core.config import ConfigManager, DEFAULT_SERVER_HOST
        from core.security import HostAPI
        from core.updater import UpdateManager

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(tmp)
            self.assertEqual(cfg.get_server_host(), DEFAULT_SERVER_HOST)

            cfg.save({"server_host": "192.168.1.50:8080", "ollama_model": "qwen2.5-coder:7b"})
            host = HostAPI("test_mod", storage_root=tmp)
            self.assertEqual(host.get_server_host(), "192.168.1.50:8080")
            host.save_server_host("192.168.1.99:8080")

            um = UpdateManager(tmp)
            self.assertEqual(um.server_host, "192.168.1.99:8080")
            self.assertIn("192.168.1.99", cfg.get_ollama_host())

        with open(os.path.join(ROOT_DIR, "buildozer.spec"), "r", encoding="utf-8") as f:
            spec_text = f.read()
        self.assertIn("source.exclude_patterns", spec_text)
        self.assertIn("settings.json", spec_text)

    def test_llm_router_providers_and_fallback(self):
        from core.config import DEFAULT_OLLAMA_MODEL, ConfigManager
        from core.llm import LLMRouter

        self.assertEqual(DEFAULT_OLLAMA_MODEL, "qwen2.5-coder:7b")

        class _FakeResp:
            def __init__(self, obj):
                self.data = json.dumps(obj).encode("utf-8")

            def read(self):
                return self.data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class _FakeStreamResp:
            def __init__(self, lines):
                self._lines = [json.dumps(x).encode("utf-8") + b"\n" for x in lines]

            def __iter__(self):
                return iter(self._lines)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(tmp)
            cfg.save({"server_host": "127.0.0.1:8080", "gemini_api_key": "test-key", "ollama_model": "gemma4:e4b"})
            router = LLMRouter(config=cfg)

            seen_urls = []

            def fake_urlopen(req, timeout=10):
                url = req.full_url if hasattr(req, "full_url") else str(req)
                seen_urls.append(url)
                if "11434" in url:
                    raise OSError("Ollama offline")
                return _FakeResp({"candidates": [{"content": {"parts": [{"text": "fallback-ok"}]}}]})

            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                text, err = router.generate("hello", provider="ollama", fallback=True)
            self.assertEqual(err, "")
            self.assertEqual(text, "fallback-ok")
            self.assertTrue(any("11434/api/generate" in u for u in seen_urls))
            self.assertTrue(any("gemini-2.5-flash:generateContent" in u for u in seen_urls))

            # Verify streaming NDJSON, 120s timeout, keep_alive, think=False gating, and combined errors
            seen_payloads = []
            seen_timeouts = []
            chunks = []

            def fake_stream_urlopen(req, timeout=10):
                seen_timeouts.append(timeout)
                body = json.loads(req.data.decode("utf-8"))
                seen_payloads.append(body)
                return _FakeStreamResp([
                    {"message": {"content": "def "}, "done": False},
                    {"message": {"content": "calc(): pass"}, "done": True},
                ])

            with patch("urllib.request.urlopen", side_effect=fake_stream_urlopen):
                out_qwen, err_qwen = router.call_ollama_chat(
                    [{"role": "user", "content": "calc"}],
                    model="qwen2.5-coder:7b",
                    on_chunk=lambda p, n: chunks.append((p, n)),
                )
                out_gemma, err_gemma = router.call_ollama_chat(
                    [{"role": "user", "content": "calc"}],
                    model="gemma4:e4b",
                )

            self.assertEqual((err_qwen, err_gemma), ("", ""))
            self.assertEqual(out_qwen, "def calc(): pass")
            self.assertEqual(chunks, [("def ", 4), ("calc(): pass", 16)])
            self.assertEqual(seen_timeouts, [120, 120])
            self.assertTrue(seen_payloads[0]["stream"])
            self.assertEqual(seen_payloads[0]["keep_alive"], "15m")
            self.assertNotIn("think", seen_payloads[0])
            self.assertIs(seen_payloads[1]["think"], False)

            def fake_all_fail(_req, timeout=10):
                raise TimeoutError("timed out")

            with patch("urllib.request.urlopen", side_effect=fake_all_fail):
                bad_txt, bad_err = router.generate("hello", provider="ollama", fallback=True)
            self.assertEqual(bad_txt, "")
            self.assertIn("Ollama error", bad_err)
            self.assertIn("Gemini API error", bad_err)

    def test_verify_module_code_and_error_boundary(self):
        from core.runner import ModuleLoader, build_error_boundary_widget, verify_module_code
        from core.scanner import ModuleDescriptor
        from core.security import HostAPI
        from ui.module_runner import ModuleRunnerScreen

        bad_keyboard_code = """
from kivy.uix.boxlayout import BoxLayout
class OpenHubModule(BoxLayout):
    def update(self):
        return self._keyboard.keyspressed
"""
        ok, msg = verify_module_code(bad_keyboard_code, dry_run=False)
        self.assertFalse(ok)
        self.assertIn("keyspressed", msg)

        good_code = """
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
class OpenHubModule(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.paused = False
        self.add_widget(Label(text='OK'))
    def on_resume(self):
        self.resumed = True
    def on_pause(self):
        self.paused = True
"""
        ok2, _ = verify_module_code(good_code, dry_run=True)
        self.assertTrue(ok2)

        with tempfile.TemporaryDirectory() as tmp:
            broken_py = os.path.join(tmp, "broken.py")
            with open(broken_py, "w", encoding="utf-8") as f:
                f.write("def oops(: pass")
            desc = ModuleDescriptor(
                mod_id="broken_mod",
                name="Broken Mod",
                category="Tools",
                description="desc",
                entrypoint=broken_py,
                icon="!",
                path=tmp,
            )
            err_widget = ModuleLoader.load_module_widget(desc, HostAPI("broken_mod"), safe=True)
            self.assertIsNotNone(err_widget)
            texts = [getattr(c, "text", "") for c in err_widget.walk() if hasattr(c, "text")]
            self.assertTrue(any("Module Error" in t for t in texts))

        # Verify ModuleRunnerScreen cleans up previous widget on_pause before mounting next
        from kivy.uix.boxlayout import BoxLayout

        class _StatefulMod(BoxLayout):
            def __init__(self):
                super().__init__()
                self.pause_calls = 0

            def on_pause(self):
                self.pause_calls += 1

        screen = ModuleRunnerScreen(app_manager=None)
        m1 = _StatefulMod()
        m2 = _StatefulMod()
        d1 = ModuleDescriptor(mod_id="m1", name="M1", category="Tools", description="", entrypoint="")
        d2 = ModuleDescriptor(mod_id="m2", name="M2", category="Tools", description="", entrypoint="")
        screen.set_module(d1, m1)
        screen.set_module(d2, m2)
        self.assertEqual(m1.pause_calls, 1)
        self.assertIs(screen.active_module_widget, m2)

    def test_monolith_splits_preserve_exports(self):
        from ui.modals import AppContextModal, CommunityHubModal, ProgressBarWidget, SettingsModal, UpdateModal
        import ui.launcher as launcher_mod
        from core.codegen import (
            extract_nodes_from_python,
            extract_nodes_from_seed,
            generate_lsystem_seed_data,
            generate_python_module_code,
        )

        self.assertIs(launcher_mod.UpdateModal, UpdateModal)
        self.assertIs(launcher_mod.SettingsModal, SettingsModal)
        self.assertIs(launcher_mod.CommunityHubModal, CommunityHubModal)
        self.assertIs(launcher_mod.AppContextModal, AppContextModal)
        self.assertIs(launcher_mod.ProgressBarWidget, ProgressBarWidget)

        self.assertTrue(callable(generate_python_module_code))
        self.assertTrue(callable(generate_lsystem_seed_data))
        self.assertTrue(callable(extract_nodes_from_seed))
        self.assertTrue(callable(extract_nodes_from_python))

    def test_host_api_observation_action_bus_with_world_agent(self):
        from core.security import HostAPI

        state = {"pos": [0, 0], "steps": 0}
        host = HostAPI("world_agent", storage_root=ROOT_DIR)

        def _state():
            return {"kind": "world_agent", "agent": list(state["pos"]), "valid_moves": ["RIGHT", "UP"], "steps": state["steps"]}

        def _action(act):
            mv = act.get("move")
            if mv == "RIGHT":
                state["pos"][0] += 1
            elif mv == "UP":
                state["pos"][1] += 1
            state["steps"] += 1
            return {"ok": True, "agent": list(state["pos"]), "steps": state["steps"]}

        host.register_world_bridge(_state, _action)
        try:
            obs = HostAPI.get_world_observation("world_agent")
            self.assertIsNotNone(obs)
            self.assertEqual(obs["kind"], "world_agent")
            self.assertEqual(obs["agent"], [0, 0])
            self.assertIn("RIGHT", obs["valid_moves"])

            ok, res = HostAPI.dispatch_world_action({"move": "RIGHT"}, module_id="world_agent")
            self.assertTrue(ok)
            self.assertTrue(res["ok"])
            self.assertEqual(res["steps"], 1)
            self.assertEqual(res["agent"], [1, 0])
        finally:
            host.unregister_world_bridge()
        self.assertNotIn("world_agent", HostAPI.list_world_modules())


if __name__ == "__main__":
    unittest.main()
