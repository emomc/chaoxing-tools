from contextlib import closing, redirect_stdout
import copy
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location(
    "vision_database_upgrade", Path(__file__).resolve().parents[1] / "upgrade_database.py"
)
upgrade = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(upgrade)


def bridge_config():
    return {
        "server": {"auth": "offline-private-token", "port": 3000},
        "queue": {"imageLimit": 1, "queueBuffer": 2},
        "backend": {"pool": {"instances": [{
            "name": "server_study", "userDataMark": "server_study",
            "proxy": {"enable": True, "host": "offline.invalid", "passwd": "offline-only"},
            "workers": [{"name": "deepseek", "type": "deepseek_text"}],
        }]}},
    }


class VisionReleaseTests(unittest.TestCase):
    def test_release_contains_all_image_modules_but_no_accounts_secrets_or_browser_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            for name in upgrade.VISION_CODE_FILES:
                if name.startswith("chaoxing/"):
                    source = root / "chaoxing-3.1.4" / name.removeprefix("chaoxing/")
                elif name.startswith("webai/"):
                    source = root / "WebAI2API" / name.removeprefix("webai/")
                else:
                    source = root / ".remote-deploy/xingguang-linux-vision"
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(b"offline-release-file")
            release = root / "vision.tgz"
            with redirect_stdout(io.StringIO()):
                upgrade.pack(root, release, "vision")
            manifest = upgrade.extract_release(release, root / "stage")
            self.assertEqual(set(manifest["files"]), set(upgrade.VISION_CODE_FILES))
            self.assertIn("chaoxing/api/question_images.py", manifest["files"])
            self.assertIn("webai/src/backend/engine/upload-confirmation.js", manifest["files"])
            for path in manifest["files"]:
                self.assertFalse(any(part in path for part in (
                    "/data/", "config.yaml", "master.key", "api-token", "userData", ".env",
                )))
            for path in ("webai/data/state.sqlite3", "chaoxing/cookies.txt", "webai/supervisor.js"):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    upgrade.destination(path)

    def test_visual_worker_reuses_the_existing_instance_without_touching_text_credentials(self):
        config = bridge_config()
        original = copy.deepcopy(config)
        updated, added = upgrade.vision_configuration(config)
        self.assertTrue(added)
        self.assertEqual(config, original)
        self.assertEqual(updated["server"], original["server"])
        instance = updated["backend"]["pool"]["instances"][0]
        old_instance = original["backend"]["pool"]["instances"][0]
        for key in ("name", "userDataMark", "proxy"):
            self.assertEqual(instance[key], old_instance[key])
        self.assertEqual(instance["workers"], [
            {"name": "deepseek", "type": "deepseek_text"},
            {"name": "vision_doubao", "type": "doubao_text"},
        ])
        self.assertEqual(updated["queue"], {"imageLimit": 10, "queueBuffer": 2})
        repeated, added = upgrade.vision_configuration(updated)
        self.assertFalse(added)
        self.assertEqual(repeated, updated)

    def test_existing_visual_workers_are_not_duplicated_or_switched_to_another_provider(self):
        for worker in (
            {"name": "gpt", "type": "chatgpt_text"},
            {"name": "gemini", "type": "gemini_text"},
            {"name": "merged", "type": "merge", "mergeTypes": ["deepseek_text", "doubao_text"]},
        ):
            with self.subTest(worker=worker):
                config = bridge_config()
                workers = config["backend"]["pool"]["instances"][0]["workers"]
                workers.append(worker)
                updated, added = upgrade.vision_configuration(config)
                self.assertFalse(added)
                self.assertEqual(updated["backend"], config["backend"])

    def test_unknown_layouts_and_conflicting_worker_names_fail_before_configuration_is_changed(self):
        configs = [None, [], {}, {"backend": {"pool": {"instances": []}}}]
        conflict = bridge_config()
        conflict["backend"]["pool"]["instances"][0]["workers"].append({
            "name": "vision_doubao", "type": "deepseek_text",
        })
        configs.append(conflict)
        for config in configs:
            with self.subTest(config=config):
                original = copy.deepcopy(config)
                with self.assertRaises(ValueError):
                    upgrade.vision_configuration(config)
                self.assertEqual(config, original)

    def test_runtime_config_migration_is_transactional_and_rollback_restores_only_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            state = root / "webai-bridge"
            state.mkdir()
            path = state / "state.sqlite3"
            original = json.dumps(bridge_config())
            with closing(sqlite3.connect(path)) as db, db:
                db.executescript("""
                    CREATE TABLE runtime_config(id INTEGER PRIMARY KEY,document TEXT,revision INTEGER,updated_at INTEGER);
                    CREATE TABLE daily_stats(date TEXT PRIMARY KEY,success INTEGER,failed INTEGER);
                    INSERT INTO daily_stats VALUES ('2026-10-18',12,2);
                """)
                db.execute("INSERT INTO runtime_config VALUES (1,?,7,123)", (original,))
            backup = root / "backup"
            saved = backup / "state" / state.name / "state.sqlite3"
            saved.parent.mkdir(parents=True)
            with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(saved)) as target:
                source.backup(target)
            with patch.object(upgrade, "STATES", (root, root, state)):
                result = upgrade.configure_vision_worker()
                self.assertFalse(result["visual_login_verified"])
                self.assertTrue(result["worker_added"])
                with closing(sqlite3.connect(path)) as db, db:
                    document, revision = db.execute(
                        "SELECT document,revision FROM runtime_config WHERE id=1"
                    ).fetchone()
                    self.assertEqual(revision, 8)
                    self.assertEqual(json.loads(document)["queue"]["imageLimit"], 10)
                    db.execute("UPDATE daily_stats SET success=13")
                upgrade.restore_vision_configuration(backup)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT document,revision,updated_at FROM runtime_config").fetchone(),
                                 (original, 7, 123))
                self.assertEqual(db.execute("SELECT success,failed FROM daily_stats").fetchone(), (13, 2))


if __name__ == "__main__":
    unittest.main()
