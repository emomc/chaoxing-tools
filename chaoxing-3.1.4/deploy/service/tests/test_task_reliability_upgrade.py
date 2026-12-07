from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("task_reliability_upgrade", ROOT / "upgrade_task_reliability.py")
upgrade = importlib.util.module_from_spec(SPEC)
with patch.object(sys, "path", [str(ROOT), *sys.path]):
    SPEC.loader.exec_module(upgrade)


class TaskReliabilityUpgradeTests(unittest.TestCase):
    def test_only_four_backend_files_are_accepted(self):
        self.assertEqual(set(upgrade.FILES), {
            "api/base.py", "api/decode.py", "api/vision_pipeline.py", "main.py",
        })
        for name in ("../config.ini", "config.ini", "backend/store.py", "/etc/backend.env"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                upgrade.target(name)

    def test_package_checksums_reject_modified_or_unrelated_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            workspace, release = root / "workspace", root / "release"
            for name in upgrade.FILES:
                source = workspace / "chaoxing-3.1.4" / name
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_text("pass\n")
            with redirect_stdout(io.StringIO()):
                upgrade.pack(workspace, release)
            with patch.object(upgrade, "target"):
                _, manifest = upgrade.checked_release(release)
                self.assertEqual(set(manifest["files"]), set(upgrade.FILES))
                (release / "main.py").write_text("changed\n")
                with self.assertRaises(ValueError):
                    upgrade.checked_release(release)
                manifest["files"]["config.ini"] = "not-code"
                (release / "manifest.json").write_text(json.dumps(manifest))
                with self.assertRaises(ValueError):
                    upgrade.checked_release(release)

    def test_changed_jobs_block_activation_before_stopping_any_service(self):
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

    def test_activation_and_rollback_restore_dependent_website_without_restarting_ai(self):
        for failed in (False, True):
            with self.subTest(failed=failed), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                backup, installed = root / "backup", root / "installed"
                stage = backup / "staged"
                originals, checksums = {}, {}
                for name in upgrade.FILES:
                    destination, source = installed / name, stage / name
                    source.parent.mkdir(parents=True, exist_ok=True)
                    source.write_bytes(b"new-code")
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(b"old-code")
                    saved = backup / "original" / name
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    saved.write_bytes(b"old-code")
                    originals[name], checksums[name] = upgrade.digest(destination), upgrade.digest(source)
                manifest = {"version": 1, "component": upgrade.COMPONENT, "files": checksums}
                (stage / "manifest.json").write_text(json.dumps(manifest))
                before = {"jobs": [["id", "paused", "pause"]], "protected": {}, "counts": {"jobs": {"paused": 1}}}
                (backup / "before.json").write_text(json.dumps({
                    "before": before, "release": manifest, "originals": originals,
                }))
                database = root / "live.sqlite3"
                database.write_bytes(b"live-data")
                with patch.object(upgrade, "checked_backup", return_value=backup), \
                        patch.object(upgrade, "target", side_effect=lambda name: installed / name), \
                        patch.object(upgrade, "idle_snapshot", return_value=before), \
                        patch.object(upgrade, "job_snapshot", return_value=before["jobs"]), \
                        patch.object(upgrade, "check_syntax"), \
                        patch.object(upgrade, "service_pid", return_value=123), \
                        patch.object(upgrade, "systemctl") as systemctl, \
                        patch.object(upgrade, "wait_ready", return_value={}), \
                        patch.object(upgrade, "verify_backend") as verify, \
                        redirect_stdout(io.StringIO()):
                    if failed:
                        verify.side_effect = RuntimeError("offline failure")
                        with self.assertRaisesRegex(RuntimeError, "offline failure"):
                            upgrade.activate(backup)
                    else:
                        upgrade.activate(backup)
                for name in upgrade.FILES:
                    self.assertEqual((installed / name).read_bytes(), b"old-code" if failed else b"new-code")
                self.assertEqual(database.read_bytes(), b"live-data")
                restart = [
                    ("stop", "xingguang-remote"), ("stop", "chaoxing-backend"),
                    ("start", "chaoxing-backend"), ("start", "xingguang-remote"),
                ]
                self.assertEqual(
                    [call.args for call in systemctl.call_args_list],
                    restart + restart if failed else restart,
                )
                self.assertEqual((backup / "result.json").exists(), not failed)
                if not failed:
                    result = json.loads((backup / "result.json").read_text())
                    self.assertTrue(result["website_restarted"])
                    self.assertFalse(result["ai_service_restarted"])

    def test_backend_stop_failure_restores_the_dependent_website(self):
        with tempfile.TemporaryDirectory() as directory:
            backup = Path(directory)
            before = {"jobs": [["id", "paused", "pause"]]}
            manifest = {"version": 1}
            (backup / "before.json").write_text(json.dumps({
                "before": before, "release": manifest, "originals": {},
            }))
            def control(action, service):
                if (action, service) == ("stop", "chaoxing-backend"):
                    raise RuntimeError("backend stop failed")
            with patch.object(upgrade, "checked_backup", return_value=backup), \
                    patch.object(upgrade, "checked_release", return_value=(backup, manifest)), \
                    patch.object(upgrade, "idle_snapshot", return_value=before), \
                    patch.object(upgrade, "check_syntax"), \
                    patch.object(upgrade, "service_pid", return_value=123), \
                    patch.object(upgrade, "systemctl", side_effect=control) as systemctl, \
                    patch.object(upgrade, "replace_file") as replace, \
                    redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, "backend stop failed"):
                    upgrade.activate(backup)
            replace.assert_not_called()
            self.assertEqual([call.args for call in systemctl.call_args_list], [
                ("stop", "xingguang-remote"), ("stop", "chaoxing-backend"),
                ("start", "chaoxing-backend"), ("start", "xingguang-remote"),
            ])


if __name__ == "__main__":
    unittest.main()
