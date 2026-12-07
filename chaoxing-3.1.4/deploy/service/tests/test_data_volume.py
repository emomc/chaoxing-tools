from contextlib import ExitStack
import importlib.util
from pathlib import Path, PurePosixPath
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SPEC = importlib.util.spec_from_file_location("data_volume", ROOT / "migrate_data_volume.py")
volume = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(volume)
UUID = "f3a5878c-fbad-4b0e-a690-2430e48e7dbd"


class DataVolumeTests(unittest.TestCase):
    def test_uuid_rejects_options_paths_and_noncanonical_values(self):
        self.assertEqual(volume.checked_uuid(UUID), UUID)
        for value in ("--bind", "../disk", UUID.upper(), UUID.replace("-", ""), "invalid"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                volume.checked_uuid(value)

    def test_fstab_preserves_original_entries_and_adds_uuid_and_ordered_binds(self):
        states = tuple(PurePosixPath("/var/lib") / name for name in
                       ("chaoxing-backend", "xingguang-remote", "webai-bridge"))
        original = "LABEL=root / ext4 defaults 0 1\n# Existing administrator setting\n"
        with patch.object(volume, "DATA", PurePosixPath("/data")), \
                patch.object(volume, "STATES", states):
            result = volume.fstab_content(original, UUID)
            self.assertTrue(result.startswith(original))
            self.assertIn(f"UUID={UUID} /data ext4 ", result)
            self.assertIn("nofail,x-systemd.device-timeout=15s", result)
            self.assertIn("/data/chaoxing/backend /var/lib/chaoxing-backend none bind", result)
            self.assertIn("/data/chaoxing/console /var/lib/xingguang-remote none bind", result)
            self.assertIn("/data/chaoxing/webai /var/lib/webai-bridge none bind", result)
            self.assertEqual(result.count("x-systemd.requires-mounts-for=/data"), 3)
            with self.assertRaises(ValueError):
                volume.fstab_content(result, UUID)

    def test_fstab_never_overwrites_an_existing_mount_configuration(self):
        with patch.object(volume, "DATA", PurePosixPath("/data")):
            for original in ("/dev/existing /data ext4 defaults 0 2\n", volume.MARKER + "\n"):
                with self.subTest(original=original), self.assertRaises(ValueError):
                    volume.fstab_content(original, UUID)

    def test_service_guards_require_both_the_data_volume_and_the_state_bind(self):
        with patch.object(volume, "DATA", PurePosixPath("/data")), \
                patch.object(volume, "STATES", (PurePosixPath("/var/lib/chaoxing-backend"),)):
            content = volume.dropin_content(0)
        self.assertIn("RequiresMountsFor=/data/chaoxing/backend /var/lib/chaoxing-backend", content)
        self.assertIn("ExecStartPre=/usr/bin/mountpoint --quiet /data\n", content)
        self.assertIn("ExecStartPre=/usr/bin/mountpoint --quiet /var/lib/chaoxing-backend", content)

    def test_copy_verifies_content_and_refuses_existing_destinations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source, target = root / "source", root / "target"
            source.mkdir()
            (source / "state.sqlite3").write_bytes(b"offline-database-and-private-key")
            with patch.object(volume, "run", side_effect=lambda *_: shutil.copytree(source, target)):
                volume.copy_state(source, target)
            self.assertEqual(volume.tree_snapshot(source), volume.tree_snapshot(target))
            with self.assertRaises(FileExistsError):
                volume.copy_state(source, target)
            (target / "state.sqlite3").write_bytes(b"changed")
            self.assertNotEqual(volume.tree_snapshot(source), volume.tree_snapshot(target))

    def test_copy_rejects_mismatched_content(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source, target = root / "source", root / "target"
            source.mkdir()
            (source / "file").write_bytes(b"correct")

            def broken_copy(*_):
                shutil.copytree(source, target)
                (target / "file").write_bytes(b"corrupt")

            with patch.object(volume, "run", side_effect=broken_copy), self.assertRaises(RuntimeError):
                volume.copy_state(source, target)

    def test_tree_snapshot_preserves_links_without_following_them(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "source").mkdir()
            (root / "outside").write_bytes(b"must-not-be-followed")
            link = root / "source" / "profile-lock"
            try:
                link.symlink_to(root / "outside")
            except OSError:
                self.skipTest("Creating symbolic links is unavailable")
            snapshot = volume.tree_snapshot(root / "source")
            self.assertEqual(snapshot["profile-lock"][0], "link")
            self.assertNotIn("outside", snapshot)
            with self.assertRaises(ValueError):
                volume.regular_target(link)

    def test_atomic_settings_replace_does_not_leave_temporary_files(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / "fstab"
            volume.write_atomic(path, b"first\n")
            volume.write_atomic(path, b"second\n")
            self.assertEqual(path.read_bytes(), b"second\n")
            self.assertEqual([item.name for item in path.parent.iterdir()], ["fstab"])

    def orchestration(self, *, failure=None, finished=False, release=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        states = (root / "backend", root / "console", root / "ai")
        states[0].mkdir()
        (states[0] / "api-token").write_text("private-offline-token")
        jobs = [
            {"id": "running", "status": "running"}, {"id": "queued", "status": "queued"},
            {"id": "paused", "status": "paused"}, {"id": "failed", "status": "needs_attention"},
        ]
        calls = []

        def fetch(_port, path, _token):
            if path.endswith("?limit=1000"):
                return {"jobs": jobs}
            return {"status": "succeeded" if finished and path.endswith("/running") else "running"}

        def switch(_uuid, _device, _backup, record):
            calls.append("switch")
            if failure == "switch":
                raise RuntimeError("offline-copy-failure")
            record["storage_committed"] = True

        with ExitStack() as stack:
            stack.enter_context(patch.object(volume, "STATES", states))
            preflight = stack.enter_context(patch.object(volume, "preflight", return_value=10))
            stack.enter_context(patch.object(volume, "request", side_effect=fetch))
            actions = stack.enter_context(patch.object(volume, "action"))
            idle = stack.enter_context(patch.object(volume, "require_idle"))
            if failure == "idle":
                idle.side_effect = RuntimeError("busy")
                stack.enter_context(patch.object(volume.time, "monotonic", side_effect=[0, 361]))
            stack.enter_context(patch.object(volume, "switch_storage", side_effect=switch))
            upgrade = stack.enter_context(patch.object(volume, "upgrade"))
            if failure == "upgrade":
                upgrade.side_effect = RuntimeError("offline-upgrade-failure")
            restore = stack.enter_context(patch.object(
                volume, "restore_jobs", side_effect=lambda ids, _token: (list(ids), []),
            ))
            stack.enter_context(patch("builtins.print"))
            if failure:
                with self.assertRaises(RuntimeError):
                    volume.apply(UUID, root / "backup", release)
                record = __import__("json").loads((root / "backup/migration.json").read_text())
            else:
                record = volume.apply(UUID, root / "backup", release)
        return record, actions, restore, upgrade, calls, preflight

    def test_migration_restores_only_the_jobs_it_temporarily_paused(self):
        record, actions, restore, _, calls, _ = self.orchestration()
        self.assertTrue(record["storage_committed"])
        self.assertEqual([call.args[0] for call in actions.call_args_list], ["running", "queued"])
        self.assertEqual(restore.call_args.args[0], ["running", "queued"])
        self.assertEqual(calls, ["switch"])

    def test_job_that_finishes_before_pausing_is_not_restarted(self):
        record, actions, restore, *_ = self.orchestration(finished=True)
        self.assertEqual(record["pause_attempted"], ["queued"])
        self.assertEqual(actions.call_count, 1)
        self.assertEqual(restore.call_args.args[0], ["queued"])

    def test_idle_timeout_never_touches_storage_and_restores_original_job_intent(self):
        record, _, restore, _, calls, _ = self.orchestration(failure="idle")
        self.assertFalse(record["storage_committed"])
        self.assertEqual(calls, [])
        self.assertEqual(restore.call_args.args[0], ["running", "queued"])

    def test_copy_failure_still_restores_original_job_intent(self):
        record, _, restore, *_ = self.orchestration(failure="switch")
        self.assertFalse(record["storage_committed"])
        self.assertEqual(restore.call_args.args[0], ["running", "queued"])

    def test_ui_release_is_applied_only_after_storage_has_committed(self):
        record, _, _, upgrade, calls, preflight = self.orchestration(release="offline-release")
        self.assertTrue(record["ui_upgraded"])
        self.assertEqual(calls, ["switch"])
        self.assertEqual(upgrade.call_args.args[0], "offline-release")
        self.assertEqual(upgrade.call_args.args[1].name, "resource-ui-release")
        self.assertEqual(preflight.call_args.args[2], "offline-release")

    def test_failed_ui_upgrade_keeps_the_migrated_data_and_restores_paused_jobs(self):
        record, _, restore, *_ = self.orchestration(failure="upgrade", release="offline-release")
        self.assertTrue(record["storage_committed"])
        self.assertFalse(record["ui_upgraded"])
        self.assertEqual(restore.call_args.args[0], ["running", "queued"])

    def test_preflight_failure_never_pauses_jobs_or_creates_a_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            backup = Path(directory) / "not-created"
            with patch.object(volume, "preflight", side_effect=ValueError("unsafe-disk")), \
                    patch.object(volume, "request") as request, self.assertRaises(ValueError):
                volume.apply(UUID, backup)
            request.assert_not_called()
            self.assertFalse(backup.exists())

    def switch_fixture(self, failure):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        data, backup, fstab = root / "data", root / "backup", root / "fstab"
        data.mkdir()
        backup.mkdir()
        original = b"LABEL=root / ext4 defaults 0 1\n"
        fstab.write_bytes(original)
        states = tuple(root / name for name in ("backend", "console", "ai"))
        for state in states:
            state.mkdir()
        dropins = {service: root / service / "60-data-volume.conf" for service in volume.SERVICES}
        record = {"storage_committed": False}
        mounted = []
        system_calls = []

        def run(*args):
            mounted.append(args)
            return "1\tstate\n" if args[0] == "du" else "offline-state.mount\n" if args[0] == "systemd-escape" else ""

        def systemctl(*args):
            system_calls.append(args)
            if failure == "after_commit" and args == ("start", "xingguang-remote"):
                raise RuntimeError("offline-ui-start-failure")

        with ExitStack() as stack:
            stack.enter_context(patch.object(volume, "DATA", data))
            stack.enter_context(patch.object(volume, "FSTAB", fstab))
            stack.enter_context(patch.object(volume, "STATES", states))
            stack.enter_context(patch.object(volume, "DROPINS", dropins))
            stack.enter_context(patch.object(volume, "run", side_effect=run))
            stack.enter_context(patch.object(volume, "systemctl", side_effect=systemctl))
            stack.enter_context(patch.object(volume, "protected_files", return_value={}))
            stack.enter_context(patch.object(volume, "digest", return_value="private-file-digest"))
            stack.enter_context(patch.object(volume, "copy_state"))
            stack.enter_context(patch.object(volume.shutil, "copytree"))
            stack.enter_context(patch.object(volume.os, "sync", create=True))
            stack.enter_context(patch.object(volume.os.path, "ismount", return_value=False))
            stack.enter_context(patch.object(volume, "wait_ready"))
            stack.enter_context(patch.object(volume, "wait_private_services"))
            checks = stack.enter_context(patch.object(volume, "check_databases"))
            verification = stack.enter_context(patch.object(volume, "verify_mounts"))
            if failure == "copy":
                checks.side_effect = RuntimeError("offline-database-error")
            elif failure == "mount":
                verification.side_effect = RuntimeError("offline-bind-mismatch")
            if failure:
                with self.assertRaises(RuntimeError):
                    volume.switch_storage(UUID, data.stat().st_dev, backup, record)
            else:
                volume.switch_storage(UUID, data.stat().st_dev, backup, record)
        return record, fstab.read_bytes(), original, dropins, mounted, system_calls

    def test_failure_before_switch_leaves_original_fstab_and_restarts_original_services(self):
        record, content, original, _, commands, services = self.switch_fixture("copy")
        self.assertEqual(content, original)
        self.assertEqual(record["rollback"], "original_system_storage_restored")
        self.assertTrue(any(command[0] == "umount" for command in commands))
        self.assertIn(("start", "webai-bridge", "chaoxing-backend", "xingguang-remote"), services)

    def test_failed_bind_verification_restores_fstab_and_removes_only_new_dropins(self):
        record, content, original, dropins, commands, services = self.switch_fixture("mount")
        self.assertEqual(content, original)
        self.assertTrue(all(not path.exists() for path in dropins.values()))
        self.assertFalse(record["storage_committed"])
        self.assertEqual(record["rollback"], "original_system_storage_restored")
        self.assertTrue(any(command[0] == "umount" for command in commands))
        self.assertIn(("daemon-reload",), services)

    def test_post_commit_failure_never_reverts_potentially_new_user_data(self):
        record, content, original, dropins, commands, _ = self.switch_fixture("after_commit")
        self.assertNotEqual(content, original)
        self.assertTrue(record["storage_committed"])
        self.assertEqual(record["rollback"], "not_attempted_after_commit")
        self.assertTrue(all(path.exists() for path in dropins.values()))
        self.assertFalse(any(command[0] == "umount" for command in commands))

    def test_success_verifies_four_databases_and_keeps_the_data_volume_mounted(self):
        record, content, original, dropins, commands, _ = self.switch_fixture(None)
        self.assertTrue(record["storage_committed"])
        self.assertEqual(record["databases_checked"], 4)
        self.assertTrue(record["protected_files_unchanged"])
        self.assertNotEqual(content, original)
        self.assertTrue(all(path.exists() for path in dropins.values()))
        self.assertFalse(any(command[0] == "umount" for command in commands))


if __name__ == "__main__":
    unittest.main()
