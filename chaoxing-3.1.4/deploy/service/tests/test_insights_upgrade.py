import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SPEC = importlib.util.spec_from_file_location("insights_upgrade", ROOT / "upgrade_insights.py")
maintenance = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(maintenance)


class InsightsMaintenanceTests(unittest.TestCase):
    def test_restore_only_the_originally_active_jobs_that_are_now_paused(self):
        states = {
            "original-running": "paused", "finished-while-pausing": "succeeded",
            "original-failed": "needs_attention",
        }
        with patch.object(maintenance, "request", side_effect=lambda _port, path, _token: {
            "status": states[path.rsplit("/", 1)[-1]],
        }), patch.object(maintenance, "action") as action:
            restored, failed = maintenance.restore_jobs(list(states), "offline-token")
        self.assertEqual(restored, ["original-running"])
        self.assertEqual(failed, [])
        action.assert_called_once_with("original-running", "resume", "offline-token")

    def test_restore_reports_unavailable_or_still_stopping_jobs(self):
        with patch.object(maintenance, "request", side_effect=[
            {"status": "stopping"}, OSError("offline"),
        ]), patch.object(maintenance, "action") as action:
            restored, failed = maintenance.restore_jobs(["stopping", "unavailable"], "offline-token")
        self.assertEqual(restored, [])
        self.assertEqual(failed, ["stopping", "unavailable"])
        action.assert_not_called()

    def test_journal_is_private_exclusive_and_atomically_updated(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "resume.json"
            maintenance.journal_write(path, {"original_active": ["offline-job"]}, create=True)
            self.assertEqual(json.loads(path.read_text())["original_active"], ["offline-job"])
            with self.assertRaises(FileExistsError):
                maintenance.journal_write(path, {"overwrite": True}, create=True)
            maintenance.journal_write(path, {"restored": ["offline-job"]})
            self.assertEqual(json.loads(path.read_text()), {"restored": ["offline-job"]})
            self.assertEqual(len(list(path.parent.iterdir())), 1)

    def test_pause_requests_use_post_and_do_not_put_token_in_url(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with patch.object(maintenance.urllib.request, "urlopen", return_value=Response()) as opened, \
                patch.object(maintenance.json, "load", return_value={"status": "paused"}):
            self.assertEqual(maintenance.action("a" * 32, "pause", "private-token"), {"status": "paused"})
        req = opened.call_args.args[0]
        self.assertEqual(req.method, "POST")
        self.assertEqual(req.data, b"{}")
        self.assertEqual(req.get_header("Authorization"), "Bearer private-token")
        self.assertNotIn("private-token", req.full_url)


if __name__ == "__main__":
    unittest.main()
