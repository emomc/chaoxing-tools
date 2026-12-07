from contextlib import closing, redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("vision_review_upgrade", ROOT / "upgrade_vision_review.py")
upgrade = importlib.util.module_from_spec(SPEC)
with patch.object(sys, "path", [str(ROOT), *sys.path]):
    SPEC.loader.exec_module(upgrade)


class VisionReviewUpgradeTests(unittest.TestCase):
    def test_stream_release_updates_only_scoped_ai_code_and_linux_console(self):
        self.assertEqual(set(upgrade.AI_STREAM_FILES), {
            "chaoxing/api/webai_errors.py", "chaoxing/api/webai_client.py",
            "chaoxing/api/vision_pipeline.py", "chaoxing/backend/broker.py",
            "chaoxing/backend/client.py", "webai/src/backend/adapter/doubao_text.js",
            "webai/src/server/queue.js", "xingguang/xingguang",
        })
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            workspace, release = root / "workspace", root / "release"
            for name in upgrade.AI_STREAM_FILES:
                source = workspace / (
                    "chaoxing-3.1.4/" + name.removeprefix("chaoxing/")
                    if name.startswith("chaoxing/") else
                    "WebAI2API/" + name.removeprefix("webai/")
                    if name.startswith("webai/") else ".remote-deploy/xingguang-linux-ai-stream"
                )
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(b"offline-code")
            with patch.object(upgrade, "FILES", upgrade.AI_STREAM_FILES), \
                    patch.object(upgrade, "COMPONENT", "ai-stream"), \
                    patch.object(upgrade, "target"), redirect_stdout(io.StringIO()):
                upgrade.pack(workspace, release)
                _, manifest = upgrade.checked_release(release)
                self.assertEqual(manifest["component"], "ai-stream")
                self.assertEqual(set(manifest["files"]), set(upgrade.AI_STREAM_FILES))
                (release / "webai/src/server/queue.js").write_bytes(b"tampered")
                with self.assertRaises(ValueError):
                    upgrade.checked_release(release)
            with self.assertRaises(ValueError):
                upgrade.checked_release(release)

    def test_stream_acceptance_does_not_send_questions_or_resume_jobs(self):
        with patch.object(upgrade.subprocess, "run") as run, \
                patch.object(upgrade, "read_ui", return_value="AI_RATE_LIMITED"):
            upgrade.verify_ai_stream()
        self.assertEqual(run.call_count, 2)
        python_command, node_command = [call.args[0] for call in run.call_args_list]
        self.assertIn("_check_error", python_command[-1])
        self.assertIn("EventEmitter", node_command[-1])
        self.assertNotIn("manifest.generate", node_command[-1])
        self.assertNotIn("fetch(", node_command[-1])

    def test_only_scoped_code_is_accepted(self):
        for name in ("../chaoxing/config.ini", "webai/data/state.sqlite3", "/etc/backend.env"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                upgrade.target(name)
        self.assertNotIn("chaoxing/api/base.py", upgrade.FILES)
        self.assertNotIn("chaoxing/backend/scheduler.py", upgrade.FILES)
        self.assertIn("chaoxing/backend/worker.py", upgrade.FILES)
        self.assertIn("chaoxing/backend/image_review.py", upgrade.FILES)

    def test_image_review_acceptance_only_reads_list_detail_and_originals(self):
        class Response(io.StringIO):
            headers = {"Cache-Control": "no-store"}
        calls = []
        def response(request, **_):
            calls.append(request)
            if "?" in request.full_url:
                return Response(json.dumps({"items": [{"id": "a" * 32}], "total": 1, "counts": {"total": 1}}))
            if "/images/" in request.full_url:
                return Response('{"sha256":"hash","data_url":"data:image/png;base64,eA=="}')
            return Response(json.dumps({
                "id": "a" * 32, "diagnostics": {}, "answers": [], "state": "error",
                "images": [{"id": "image_1", "sha256": "hash"}],
            }))
        with patch.object(upgrade.urllib.request, "urlopen", side_effect=response), \
                patch.object(upgrade, "read_ui", return_value='{"total":1,"counts":{"total":1}}'):
            upgrade.verify_image_review_api("private-fixture")
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(call.get_method() == "GET" for call in calls))

    def test_marker_and_explicit_pause_are_required(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "KEEP_JOBS_PAUSED"
            with patch.object(upgrade, "MARKER", marker), patch.object(upgrade, "require_idle") as idle:
                with self.assertRaises(RuntimeError):
                    upgrade.idle_snapshot()
                idle.assert_not_called()
                marker.touch()
                for status, desired in (("running", "run"), ("paused", "run"), ("queued", "pause")):
                    with self.subTest(status=status, desired=desired), \
                            patch.object(upgrade, "job_snapshot", return_value=[["id", status, desired]]):
                        with self.assertRaises(RuntimeError):
                            upgrade.idle_snapshot()
                with patch.object(upgrade, "job_snapshot", return_value=[["id", "paused", "pause"]]), \
                        patch.object(upgrade, "protected_files", return_value={"private": "hash"}):
                    self.assertEqual(upgrade.idle_snapshot()["jobs"], [["id", "paused", "pause"]])

    def test_sqlite_backup_preserves_a_snapshot_without_restoring_live_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source, backup = root / "live.db", root / "saved.db"
            with closing(sqlite3.connect(source)) as db, db:
                db.execute("CREATE TABLE sample(value TEXT)")
                db.execute("INSERT INTO sample VALUES ('before')")
            upgrade.backup_sqlite(source, backup)
            with closing(sqlite3.connect(source)) as db, db:
                db.execute("UPDATE sample SET value='after'")
            with closing(sqlite3.connect(backup)) as db:
                self.assertEqual(db.execute("SELECT value FROM sample").fetchone()[0], "before")
            with closing(sqlite3.connect(source)) as db:
                self.assertEqual(db.execute("SELECT value FROM sample").fetchone()[0], "after")

    def test_changed_jobs_block_activation_before_any_service_is_stopped(self):
        with tempfile.TemporaryDirectory() as directory:
            backup = Path(directory)
            (backup / "before.json").write_text(json.dumps({
                "before": {"jobs": [["id", "paused", "pause"]]}, "release": {"version": 1},
            }))
            with patch.object(upgrade, "checked_backup", return_value=backup), \
                    patch.object(upgrade, "checked_release", return_value=(backup, {"version": 1})), \
                    patch.object(upgrade, "idle_snapshot", return_value={"jobs": [["id", "queued", "run"]]}), \
                    patch.object(upgrade, "systemctl") as systemctl:
                with self.assertRaises(RuntimeError):
                    upgrade.activate(backup)
                systemctl.assert_not_called()

    def test_failed_verification_rolls_back_only_code_and_never_resumes_jobs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            backup, installed = root / "backup", root / "installed"
            stage = backup / "staged"
            originals, checksums = {}, {}
            new_name = "chaoxing/api/vision_pipeline.py"
            for name in upgrade.FILES:
                destination, source = installed / name, stage / name
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(b"new-code")
                checksums[name] = upgrade.digest(source)
                if name == new_name:
                    originals[name] = None
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(b"old-code")
                saved = backup / "original" / name
                saved.parent.mkdir(parents=True, exist_ok=True)
                saved.write_bytes(b"old-code")
                originals[name] = upgrade.digest(destination)
            manifest = {"version": 1, "files": checksums}
            (stage / "manifest.json").write_text(json.dumps(manifest))
            before = {"jobs": [["id", "paused", "pause"]], "protected": {}, "counts": {"jobs": {"paused": 1}}}
            (backup / "before.json").write_text(json.dumps({
                "before": before, "release": manifest, "originals": originals,
            }))
            live_database = root / "live.db"
            live_database.write_bytes(b"live-data-must-not-be-overwritten")
            with patch.object(upgrade, "checked_backup", return_value=backup), \
                    patch.object(upgrade, "target", side_effect=lambda name: installed / name), \
                    patch.object(upgrade, "idle_snapshot", return_value=before), \
                    patch.object(upgrade, "job_snapshot", return_value=before["jobs"]), \
                    patch.object(upgrade, "protected_files", return_value={}), \
                    patch.object(upgrade, "check_syntax"), \
                    patch.object(upgrade, "service_pid", return_value=123), \
                    patch.object(upgrade, "systemctl") as systemctl, \
                    patch.object(upgrade, "wait_ready"), \
                    patch.object(upgrade, "verify_ui_and_schema", side_effect=RuntimeError("offline failure")), \
                    redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, "offline failure"):
                upgrade.activate(backup)
            self.assertFalse((installed / new_name).exists())
            for name in upgrade.FILES:
                if name != new_name:
                    self.assertEqual((installed / name).read_bytes(), b"old-code")
            self.assertEqual(live_database.read_bytes(), b"live-data-must-not-be-overwritten")
            self.assertTrue(all(call.args[0] in {"stop", "start"} for call in systemctl.call_args_list))
            self.assertFalse((backup / "result.json").exists())


if __name__ == "__main__":
    unittest.main()
