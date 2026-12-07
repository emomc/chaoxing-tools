from contextlib import closing, ExitStack
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch


SPEC = importlib.util.spec_from_file_location(
    "database_upgrade", Path(__file__).resolve().parents[1] / "upgrade_database.py"
)
upgrade = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(upgrade)


class DatabaseUpgradeTests(unittest.TestCase):
    def test_state_secrets_profiles_and_unrelated_code_are_never_deployment_targets(self):
        for name in (
            "/etc/chaoxing/backend.env", "../webai/src/storage/state.js",
            "webai/src/../data/config.yaml", "webai/data/config.yaml",
            "webai/webui/dist/../../data/config.yaml", "webai/webui/dist/token.txt",
            "chaoxing/config.ini", "webai/supervisor.js",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                upgrade.destination(name)
        for name in (*upgrade.CODE_FILES, "webai/webui/dist/assets/index-test.js"):
            self.assertTrue(str(upgrade.destination(name)).startswith(str(Path("/opt"))))

    def test_busy_backend_is_rejected_before_requesting_or_stopping_ai(self):
        for status in upgrade.RUNNING:
            counts = {"jobs": {status: 1}, "active_lookups": 0}
            with self.subTest(status=status), patch.object(upgrade, "backend_counts", return_value=counts), \
                    patch.object(upgrade, "request") as request:
                with self.assertRaises(RuntimeError):
                    upgrade.require_idle()
                request.assert_not_called()

    def test_active_course_lookup_blocks_upgrade(self):
        with patch.object(upgrade, "backend_counts", return_value={"jobs": {}, "active_lookups": 1}), \
                patch.object(upgrade, "request") as request:
            with self.assertRaises(RuntimeError):
                upgrade.require_idle()
            request.assert_not_called()

    def test_inflight_answers_block_upgrade_even_if_no_course_job_remains(self):
        with patch.object(upgrade, "backend_counts", return_value={
            "jobs": {}, "active_lookups": 0, "active_answers": 1,
        }), patch.object(upgrade, "request") as request:
            with self.assertRaises(RuntimeError):
                upgrade.require_idle()
            request.assert_not_called()

    def test_busy_or_unknown_ai_queue_blocks_upgrade(self):
        with patch.object(upgrade, "backend_counts", return_value={"jobs": {}, "active_lookups": 0}), \
                patch.object(Path, "read_text", return_value="private-test-token"):
            for queue in ({"processing": 1, "waiting": 0, "total": 1}, {}, {"total": 0}):
                with self.subTest(queue=queue), patch.object(upgrade, "request", return_value=queue), \
                        self.assertRaises(RuntimeError):
                    upgrade.require_idle()

    def test_paused_backend_and_empty_ai_queue_are_safe(self):
        counts = {"jobs": {"paused": 2}, "active_lookups": 0}
        with patch.object(upgrade, "backend_counts", return_value=counts), \
                patch.object(Path, "read_text", return_value="private-test-token"), \
                patch.object(upgrade, "request", return_value={"processing": 0, "waiting": 0, "total": 0}):
            self.assertEqual(upgrade.require_idle(), counts)

    def release(self, path, extra=None, bad_checksum=False, symlink=False, component="database"):
        files = {name: b"offline-test" for name in {
            "question-bank": upgrade.BANK_CODE_FILES, "insights": upgrade.INSIGHTS_CODE_FILES,
            "accounts": upgrade.ACCOUNTS_CODE_FILES,
            "database": upgrade.CODE_FILES,
        }[component]}
        if component == "database":
            files["webai/webui/dist/index.html"] = b"<html></html>"
        if extra:
            files.update(extra)
        manifest = {"version": 1, "component": component, "files": {
            name: hashlib.sha256(content).hexdigest() for name, content in files.items()
        }}
        if bad_checksum:
            manifest["files"]["webai/src/storage/state.js"] = "0" * 64
        with tarfile.open(path, "w:gz") as archive:
            for name, content in {"manifest.json": json.dumps(manifest).encode(), **files}.items():
                info = tarfile.TarInfo(name)
                info.size = len(content)
                if symlink and name == "webai/src/storage/state.js":
                    info.type = tarfile.SYMTYPE
                    info.linkname = "/etc/chaoxing/backend.env"
                archive.addfile(info, io.BytesIO(content))

    def test_valid_release_extracts_and_verifies_every_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.release(root / "release.tgz")
            result = upgrade.extract_release(root / "release.tgz", root / "stage")
            self.assertEqual(len(result["files"]), len(upgrade.CODE_FILES) + 1)

    def test_question_bank_release_contains_no_ai_or_configuration_targets(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.release(root / "release.tgz", component="question-bank")
            manifest = upgrade.extract_release(root / "release.tgz", root / "stage")
            self.assertEqual(set(manifest["files"]), set(upgrade.BANK_CODE_FILES))
            self.assertFalse(any(name.startswith("webai/") for name in manifest["files"]))
            self.assertTrue(set(upgrade.BANK_CODE_FILES).issubset(upgrade.CODE_FILES))

    def test_question_bank_release_rejects_unrelated_ai_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.release(root / "release.tgz", component="question-bank", extra={
                "webai/src/storage/state.js": b"not-part-of-this-upgrade",
            })
            with self.assertRaises(ValueError):
                upgrade.extract_release(root / "release.tgz", root / "stage")

    def test_insights_release_is_limited_to_inspection_modules_and_console(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.release(root / "release.tgz", component="insights")
            manifest = upgrade.extract_release(root / "release.tgz", root / "stage")
            self.assertEqual(set(manifest["files"]), set(upgrade.INSIGHTS_CODE_FILES))
            self.assertFalse(any(name.startswith("webai/") for name in manifest["files"]))
            self.release(root / "bad.tgz", component="insights", extra={
                "chaoxing/backend/store.py": b"unrelated-learning-or-storage-change",
            })
            with self.assertRaises(ValueError):
                upgrade.extract_release(root / "bad.tgz", root / "bad")

    def test_release_rejects_traversal_symlinks_and_changed_bytes(self):
        for options in (
            {"extra": {"../outside.js": b"bad"}},
            {"symlink": True},
            {"bad_checksum": True},
            {"extra": {"webai/data/config.yaml": b"bad"}},
        ):
            with self.subTest(options=options), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.release(root / "release.tgz", **options)
                with self.assertRaises(ValueError):
                    upgrade.extract_release(root / "release.tgz", root / "stage")
                self.assertFalse((root / "outside.js").exists())

    def test_accounts_release_is_limited_to_store_api_and_console(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.release(root / "release.tgz", component="accounts")
            manifest = upgrade.extract_release(root / "release.tgz", root / "stage")
            self.assertEqual(set(manifest["files"]), set(upgrade.ACCOUNTS_CODE_FILES))
            self.assertTrue(set(upgrade.ACCOUNTS_CODE_FILES).issubset(upgrade.CODE_FILES))
            for index, unrelated in enumerate((
                "chaoxing/api/base.py", "chaoxing/backend/resources.py", "webai/src/storage/state.js",
            )):
                self.release(root / f"bad-{index}.tgz", component="accounts", extra={
                    unrelated: b"not-part-of-accounts",
                })
                with self.assertRaises(ValueError):
                    upgrade.extract_release(root / f"bad-{index}.tgz", root / f"bad-{index}")

    def test_atomic_replacement_preserves_existing_permissions_and_content(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source, target = root / "source", root / "target"
            source.write_bytes(b"replacement")
            target.write_bytes(b"old")
            upgrade.replace_file(source, target, 0o600)
            self.assertEqual(target.read_bytes(), b"replacement")
            self.assertFalse((root / "target.database-upgrade").exists())

    def test_account_verification_checks_real_counts_migration_and_private_fields(self):
        for problem in (None, "count", "private", "migration"):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "api-token").write_text("private-offline-token")
                with closing(sqlite3.connect(root / "service.sqlite3")) as db:
                    db.executescript("""
                        CREATE TABLE accounts(id TEXT PRIMARY KEY,fingerprint TEXT);
                        CREATE TABLE course_completions(
                            account_id TEXT,account_fingerprint TEXT,course_id TEXT
                        );
                        CREATE TABLE jobs(
                            account_fingerprint TEXT,completion_index_version INTEGER
                        );
                        INSERT INTO accounts VALUES ('offline','identity');
                        INSERT INTO course_completions VALUES ('offline','identity','1');
                        INSERT INTO course_completions VALUES ('offline','old-identity','2');
                    """)
                    db.execute(
                        "INSERT INTO jobs VALUES ('identity',?)",
                        (0 if problem == "migration" else 1,),
                    )
                    db.commit()
                account = {
                    "id": "offline", "completed_courses": 2 if problem == "count" else 1,
                    "can_delete": True, "is_studying": False,
                }
                if problem == "private":
                    account["password"] = "must-never-be-returned"
                with patch.object(upgrade, "STATES", (root,)), \
                        patch.object(upgrade, "verify_insights"), \
                        patch.object(upgrade, "request", return_value={"accounts": [account]}):
                    if problem is None:
                        upgrade.verify_accounts()
                    else:
                        with self.assertRaises(RuntimeError):
                            upgrade.verify_accounts()

    def test_question_bank_database_verification_requires_a_complete_index(self):
        for problem in (None, "columns", "index", "migration", "foreign-key"):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                with closing(sqlite3.connect(root / "service.sqlite3")) as db:
                    if problem == "columns":
                        db.execute("CREATE TABLE answers(id TEXT)")
                    else:
                        db.execute(
                            "CREATE TABLE answers(id TEXT,bank_key TEXT,bank_index_version INTEGER,"
                            "bank_hits INTEGER,shared_waits INTEGER)"
                        )
                        if problem != "index":
                            db.execute(
                                "CREATE UNIQUE INDEX answers_bank_key ON answers(bank_key) "
                                "WHERE bank_key IS NOT NULL"
                            )
                        if problem == "migration":
                            db.execute("INSERT INTO answers(bank_index_version) VALUES (0)")
                        if problem == "foreign-key":
                            db.executescript("""
                                CREATE TABLE parent(id INTEGER PRIMARY KEY);
                                CREATE TABLE child(id INTEGER REFERENCES parent(id));
                                INSERT INTO child VALUES (42);
                            """)
                        db.commit()
                with patch.object(upgrade, "STATES", (root,)):
                    if problem is None:
                        upgrade.verify_question_bank()
                    else:
                        with self.assertRaises(RuntimeError):
                            upgrade.verify_question_bank()


@unittest.skipUnless(os.name == "posix", "The deployment flow is Linux-only")
class QuestionBankUpgradeFlowTests(unittest.TestCase):
    def run_upgrade(self, fail_verification=False, component="question-bank"):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        backup_root = root / "backups"
        backup = backup_root / "question-bank"
        release = root / "release.tgz"
        release.write_bytes(b"offline-release")
        states = tuple(root / name for name in ("backend", "console", "ai"))
        for state in states:
            state.mkdir()
        (states[2] / "camoufoxUserData_server_study").mkdir()
        selected = {
            "insights": upgrade.INSIGHTS_CODE_FILES, "accounts": upgrade.ACCOUNTS_CODE_FILES,
            "question-bank": upgrade.BANK_CODE_FILES,
            "vision": upgrade.VISION_CODE_FILES,
        }[component]
        targets = {name: root / "opt" / name for name in selected}
        for target in targets.values():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"old-code")
        manifest = {
            "component": component,
            "files": dict.fromkeys(selected, "offline-digest"),
        }

        def extract(_release, stage):
            for name in manifest["files"]:
                path = stage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"new-code")
            return manifest

        def local_path(value):
            return backup_root if str(value) == "/root/chaoxing-upgrades" else Path(value)

        counts = {"accounts": 0, "jobs": {}, "active_lookups": 0, "active_answers": 0}
        with ExitStack() as stack:
            stack.enter_context(patch.object(upgrade.os, "geteuid", return_value=0))
            stack.enter_context(patch.object(upgrade, "Path", side_effect=local_path))
            stack.enter_context(patch.object(upgrade, "STATES", states))
            stack.enter_context(patch.object(upgrade, "destination", side_effect=targets.__getitem__))
            stack.enter_context(patch.object(upgrade, "extract_release", side_effect=extract))
            stack.enter_context(patch.object(upgrade.shutil, "disk_usage", return_value=SimpleNamespace(free=2**31)))
            copied = stack.enter_context(patch.object(upgrade.shutil, "copytree"))
            control = stack.enter_context(patch.object(upgrade, "systemctl"))
            stack.enter_context(patch.object(upgrade, "require_idle", return_value=counts))
            stack.enter_context(patch.object(upgrade, "backend_counts", return_value=counts))
            stack.enter_context(patch.object(upgrade, "protected_files", return_value={"private": "unchanged"}))
            stack.enter_context(patch.object(upgrade, "wait_ready", return_value={}))
            pid = stack.enter_context(patch.object(upgrade, "service_pid", return_value=123))
            verification = stack.enter_context(patch.object(
                upgrade, {"insights": "verify_insights", "accounts": "verify_accounts",
                          "vision": "verify_vision",
                          "question-bank": "verify_question_bank"}[component],
                side_effect=RuntimeError("offline failure") if fail_verification else None,
            ))
            unrelated = stack.enter_context(patch.object(upgrade, "verify_databases"))
            configure_vision = stack.enter_context(patch.object(upgrade, "configure_vision_worker", return_value={
                "worker_added": True, "image_limit": 10, "visual_login_verified": False,
            }))
            restore_vision = stack.enter_context(patch.object(upgrade, "restore_vision_configuration"))
            stack.enter_context(patch("builtins.print"))
            if fail_verification:
                with self.assertRaisesRegex(RuntimeError, "Remote upgrade failed"):
                    upgrade.upgrade(release, backup)
            else:
                upgrade.upgrade(release, backup)
        if component == "vision":
            self.assertIn(call("stop", "webai-bridge"), control.call_args_list)
            configure_vision.assert_called_once()
            if fail_verification:
                restore_vision.assert_called_once_with(backup)
            else:
                restore_vision.assert_not_called()
        else:
            self.assertNotIn(call("stop", "webai-bridge"), control.call_args_list)
            configure_vision.assert_not_called()
            restore_vision.assert_not_called()
        self.assertNotIn(call("daemon-reload"), control.call_args_list)
        starts = [entry.args for entry in control.call_args_list if entry.args[0] == "start"]
        self.assertTrue(starts)
        expected_start = ("start", *upgrade.SERVICES) if component == "vision" else \
            ("start", "chaoxing-backend", "xingguang-remote")
        self.assertTrue(all(entry == expected_start for entry in starts))
        if component == "vision":
            self.assertIn(states[2], [entry.args[0] for entry in copied.call_args_list])
        else:
            self.assertNotIn(states[2], [entry.args[0] for entry in copied.call_args_list])
        unrelated.assert_not_called()
        return backup, targets, verification, pid

    def test_scoped_upgrade_restarts_only_backend_and_console_and_checks_persistence(self):
        backup, targets, verification, pid = self.run_upgrade()
        self.assertEqual(verification.call_count, 2)
        self.assertEqual(pid.call_count, 2)
        self.assertTrue(all(target.read_bytes() == b"new-code" for target in targets.values()))
        report = json.loads((backup / "result.json").read_text())
        self.assertEqual(report["component"], "question-bank")
        self.assertFalse(report["ai_service_restarted"])
        self.assertFalse(report["local_data_imported"])

    def test_failed_verification_restores_original_code_without_restarting_ai(self):
        backup, targets, verification, _pid = self.run_upgrade(fail_verification=True)
        self.assertEqual(verification.call_count, 1)
        self.assertTrue(all(target.read_bytes() == b"old-code" for target in targets.values()))
        self.assertTrue((backup / "originals.json").is_file())
        self.assertFalse((backup / "result.json").exists())

    def test_insights_upgrade_preserves_ai_and_only_changes_its_four_files(self):
        backup, targets, verification, pid = self.run_upgrade(component="insights")
        self.assertEqual(verification.call_count, 2)
        self.assertEqual(pid.call_count, 2)
        self.assertEqual(set(targets), set(upgrade.INSIGHTS_CODE_FILES))
        report = json.loads((backup / "result.json").read_text())
        self.assertEqual(report["component"], "insights")
        self.assertFalse(report["ai_service_restarted"])

    def test_failed_insights_verification_rolls_back_without_modifying_ai(self):
        backup, targets, verification, _pid = self.run_upgrade(
            fail_verification=True, component="insights",
        )
        self.assertEqual(verification.call_count, 1)
        self.assertTrue(all(target.read_bytes() == b"old-code" for target in targets.values()))
        self.assertTrue((backup / "originals.json").is_file())
        self.assertFalse((backup / "result.json").exists())

    def test_accounts_upgrade_keeps_ai_alive_and_checks_durable_counts(self):
        backup, targets, verification, pid = self.run_upgrade(component="accounts")
        self.assertEqual(verification.call_count, 2)
        self.assertEqual(pid.call_count, 2)
        self.assertEqual(set(targets), set(upgrade.ACCOUNTS_CODE_FILES))
        self.assertFalse(json.loads((backup / "result.json").read_text())["ai_service_restarted"])

    def test_failed_accounts_verification_restores_only_scoped_code(self):
        backup, targets, verification, _pid = self.run_upgrade(
            fail_verification=True, component="accounts",
        )
        self.assertEqual(verification.call_count, 1)
        self.assertTrue(all(target.read_bytes() == b"old-code" for target in targets.values()))
        self.assertTrue((backup / "originals.json").is_file())

    def test_vision_upgrade_backs_up_all_services_and_configures_one_visual_worker(self):
        backup, targets, verification, _pid = self.run_upgrade(component="vision")
        self.assertEqual(verification.call_count, 2)
        self.assertEqual(set(targets), set(upgrade.VISION_CODE_FILES))
        report = json.loads((backup / "result.json").read_text())
        self.assertTrue(report["ai_service_restarted"])
        self.assertTrue(report["vision"]["worker_added"])
        self.assertFalse(report["vision"]["visual_login_verified"])

    def test_failed_vision_upgrade_restores_code_and_previous_worker_configuration(self):
        backup, targets, verification, _pid = self.run_upgrade(
            fail_verification=True, component="vision",
        )
        self.assertEqual(verification.call_count, 1)
        self.assertTrue(all(target.read_bytes() == b"old-code" for target in targets.values()))
        self.assertFalse((backup / "result.json").exists())


if __name__ == "__main__":
    unittest.main()
