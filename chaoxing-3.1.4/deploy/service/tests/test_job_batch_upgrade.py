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
SPEC = importlib.util.spec_from_file_location("job_batch_upgrade", ROOT / "upgrade_job_batch.py")
upgrade = importlib.util.module_from_spec(SPEC)
with patch.object(sys, "path", [str(ROOT), *sys.path]):
    SPEC.loader.exec_module(upgrade)


class JobBatchUpgradeTests(unittest.TestCase):
    def test_only_server_backend_and_linux_website_are_targets(self):
        self.assertEqual(upgrade.FILES, ("chaoxing/backend/service.py", "xingguang/xingguang"))
        for name in ("../config.ini", "webai/config.yaml", "chaoxing/backend/store.py"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                upgrade.target(name)

    def test_snapshot_allows_paused_and_finished_but_refuses_active_jobs(self):
        for status, desired in (("paused", "pause"), ("cancelled", "cancel"), ("failed", "run")):
            with self.subTest(status=status), patch.object(upgrade, "MARKER") as marker, \
                    patch.object(upgrade, "require_idle", return_value={}), \
                    patch.object(upgrade, "job_snapshot", return_value=[["id", status, desired]]), \
                    patch.object(upgrade, "protected_files", return_value={}):
                marker.is_file.return_value = True
                self.assertEqual(upgrade.paused_snapshot()["jobs"], [["id", status, desired]])
        for status, desired in (("queued", "run"), ("running", "run"), ("paused", "run")):
            with self.subTest(status=status), patch.object(upgrade, "MARKER") as marker, \
                    patch.object(upgrade, "require_idle", return_value={}), \
                    patch.object(upgrade, "job_snapshot", return_value=[["id", status, desired]]):
                marker.is_file.return_value = True
                with self.assertRaises(RuntimeError):
                    upgrade.paused_snapshot()

    def test_release_requires_matching_checksums_and_linux_binary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            for name in upgrade.FILES:
                source = root / name
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(b"pass\n")
            checksums = {name: upgrade.digest(root / name) for name in upgrade.FILES}
            with patch.object(upgrade, "target"), patch.object(upgrade.subprocess, "run") as run:
                with self.assertRaisesRegex(ValueError, "Linux amd64"):
                    upgrade.checked_release(root, checksums)
                (root / upgrade.FILES[1]).write_bytes(b"\x7fELF\x02" + b"\x00" * 13 + b"\x3e\x00")
                checksums[upgrade.FILES[1]] = upgrade.digest(root / upgrade.FILES[1])
                self.assertEqual(upgrade.checked_release(root, checksums), root)
                run.assert_called_once()
                (root / upgrade.FILES[0]).write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "integrity"):
                    upgrade.checked_release(root, checksums)

    def test_upgrade_or_rollback_never_restarts_ai_or_restores_live_database(self):
        for failed in (False, True):
            with self.subTest(failed=failed), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                release, production, backups = root / "release", root / "production", root / "backups"
                backups.mkdir()
                for name in upgrade.FILES:
                    for base, content in ((release, b"new-code"), (production, b"old-code")):
                        path = base / name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(content)
                checksums = {name: upgrade.digest(release / name) for name in upgrade.FILES}
                before = {
                    "jobs": [["id", "paused", "pause"]],
                    "counts": {"jobs": {"paused": 1}}, "protected": {},
                }
                with patch.object(upgrade, "BACKUPS", backups), \
                        patch.object(upgrade, "checked_release", side_effect=lambda path, _: Path(path)), \
                        patch.object(upgrade, "check_store_compatibility"), \
                        patch.object(upgrade, "target", side_effect=lambda name: production / name), \
                        patch.object(upgrade, "paused_snapshot", return_value=before), \
                        patch.object(upgrade, "job_snapshot", return_value=before["jobs"]), \
                        patch.object(upgrade, "protected_files", return_value={}), \
                        patch.object(upgrade, "backup_sqlite") as backup_sqlite, \
                        patch.object(upgrade.shutil, "disk_usage") as disk_usage, \
                        patch.object(upgrade, "service_pid", return_value=123), \
                        patch.object(upgrade, "systemctl") as systemctl, \
                        patch.object(upgrade, "wait_ready", return_value={}), \
                        patch.object(upgrade, "verify_installed") as verify, \
                        redirect_stdout(io.StringIO()):
                    disk_usage.return_value.free = 2 * 1024 ** 3
                    if failed:
                        verify.side_effect = RuntimeError("offline failure")
                        with self.assertRaisesRegex(RuntimeError, "offline failure"):
                            upgrade.upgrade(release, checksums)
                    else:
                        upgrade.upgrade(release, checksums)
                for name in upgrade.FILES:
                    self.assertEqual((production / name).read_bytes(), b"old-code" if failed else b"new-code")
                restart = [
                    ("stop", "xingguang-remote"), ("stop", "chaoxing-backend"),
                    ("start", "chaoxing-backend"), ("start", "xingguang-remote"),
                ]
                self.assertEqual([call.args for call in systemctl.call_args_list],
                                 restart + restart if failed else restart)
                self.assertEqual(backup_sqlite.call_count, 2)
                backup = next(backups.iterdir())
                self.assertEqual((backup / "result.json").exists(), not failed)
                if not failed:
                    result = json.loads((backup / "result.json").read_text())
                    self.assertFalse(result["jobs_resumed"])
                    self.assertFalse(result["ai_service_restarted"])


if __name__ == "__main__":
    unittest.main()
