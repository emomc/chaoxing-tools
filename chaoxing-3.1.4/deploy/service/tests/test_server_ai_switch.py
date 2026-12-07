import importlib.util
import os
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import Mock, patch


DIRECTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DIRECTORY))
SPEC = importlib.util.spec_from_file_location("switch_server_ai", DIRECTORY / "switch_server_ai.py")
switch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(switch)


class ServerAISwitchTests(unittest.TestCase):
    def setUp(self):
        self.webai = ModuleType("api.webai_client")
        self.webai.WebAIClient = Mock()
        self.webai.validated_completion = Mock()
        modules = patch.dict(sys.modules, {"api.webai_client": self.webai})
        modules.start()
        self.addCleanup(modules.stop)

    def test_environment_uses_only_server_ai_and_expected_model(self):
        token = "sk-server-" + "a" * 64
        text = switch.environment_text(token)
        self.assertEqual(text, (
            "CHAOXING_AI_ENDPOINT=http://127.0.0.1:3000/v1\n"
            "CHAOXING_AI_MODEL=deepseek-search\n"
            f"WEBAI_API_KEY={token}\n"
        ))
        self.assertNotIn("13001", text)

    def test_rejects_unsafe_token_without_exposing_it(self):
        for token in (None, "", "short", "a" * 513, "x" * 32 + "\nNEXT=1", "x" * 32 + '"'):
            with self.subTest(token_type=type(token).__name__):
                with self.assertRaisesRegex(ValueError, "^Invalid independent AI token$"):
                    switch.environment_text(token)

    def test_self_test_rejects_old_address_or_wrong_token_before_request(self):
        for endpoint, token in (("http://127.0.0.1:13001/v1", "expected"), (switch.ENDPOINT, "wrong")):
            with self.subTest(endpoint=endpoint), patch.object(self.webai, "WebAIClient") as client:
                with self.assertRaises(RuntimeError):
                    switch.test_reply({
                        "CHAOXING_AI_ENDPOINT": endpoint, "CHAOXING_AI_MODEL": switch.MODEL,
                        "WEBAI_API_KEY": token,
                    }, "expected")
                client.assert_not_called()

    def test_self_test_never_creates_course_tasks_and_restores_probe_key(self):
        environment = {"CHAOXING_AI_ENDPOINT": switch.ENDPOINT,
                       "CHAOXING_AI_MODEL": switch.MODEL, "WEBAI_API_KEY": "test-secret"}
        client = Mock()
        with patch.dict(os.environ, {"CHAOXING_AI_SWITCH_TEST_KEY": "previous"}), \
                patch.object(self.webai, "WebAIClient", return_value=client) as factory, \
                patch.object(self.webai, "validated_completion", return_value=["B. 2"]) as complete:
            result = switch.test_reply(environment, "test-secret")
            self.assertFalse(result["course_changed"])
            self.assertEqual(os.environ["CHAOXING_AI_SWITCH_TEST_KEY"], "previous")
        self.assertEqual(factory.call_args.args[0]["webai_endpoint"], switch.ENDPOINT)
        self.assertNotIn("course_id", complete.call_args.args[1])
        client.close.assert_called_once()

    def test_failed_self_test_closes_client_and_removes_temporary_key(self):
        environment = {"CHAOXING_AI_ENDPOINT": switch.ENDPOINT,
                       "CHAOXING_AI_MODEL": switch.MODEL, "WEBAI_API_KEY": "test-secret"}
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(self.webai, "WebAIClient") as factory, \
                patch.object(self.webai, "validated_completion", side_effect=RuntimeError("offline")):
            with self.assertRaises(RuntimeError):
                switch.test_reply(environment, "test-secret")
            self.assertNotIn("CHAOXING_AI_SWITCH_TEST_KEY", os.environ)
            factory.return_value.close.assert_called_once()

    def test_console_restart_with_backend_dependency_is_accepted(self):
        with patch.object(switch, "service_pid", side_effect=[794, 6503]), \
                patch.object(switch, "systemctl") as control:
            self.assertTrue(switch.verify_service_pids(794, 2640))
        control.assert_called_once_with("is-active", "xingguang-remote")

    def test_independent_ai_restart_is_still_rejected(self):
        with patch.object(switch, "service_pid", return_value=795), \
                patch.object(switch, "systemctl") as control:
            with self.assertRaisesRegex(RuntimeError, "Independent AI restarted"):
                switch.verify_service_pids(794, 2640)
        control.assert_not_called()


if __name__ == "__main__":
    unittest.main()
