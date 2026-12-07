import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch


SPEC = importlib.util.spec_from_file_location(
    "own_ai_upgrade", Path(__file__).resolve().parents[1] / "upgrade_ai_routing.py",
)
upgrade = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(upgrade)


class AIRoutingReleaseTests(unittest.TestCase):
    def test_upgrade_keeps_jobs_paused_by_default_even_after_success(self):
        record = {"pause_attempted": ["offline-job"], "upgraded": True}
        restore = Mock()
        upgrade.finish_jobs(record, "offline-token", restore)
        restore.assert_not_called()
        self.assertTrue(record["jobs_kept_paused"])

    def test_failed_checks_never_restore_jobs_even_with_resume_requested(self):
        record = {"pause_attempted": ["offline-job"], "upgraded": False}
        restore = Mock()
        upgrade.finish_jobs(record, "offline-token", restore, resume_jobs=True)
        restore.assert_not_called()

    def test_user_pause_hold_overrides_explicit_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            hold = Path(directory) / "hold"
            hold.touch()
            record = {"pause_attempted": ["offline-job"], "upgraded": True}
            restore = Mock()
            with patch.object(upgrade, "HOLD_JOBS", hold):
                upgrade.finish_jobs(record, "offline-token", restore, resume_jobs=True)
            restore.assert_not_called()
            self.assertTrue(record["jobs_kept_paused"])

    def source_tree(self, root):
        for name in upgrade.FILES:
            source = upgrade.local_source(root, name)
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text("VALUE = 1\n", encoding="ascii")

    def test_package_only_contains_ai_code_and_round_trips_without_private_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.source_tree(root)
            (root / "api-token").write_text("offline-secret-not-for-packaging")
            release = root / "release.tgz"
            upgrade.pack(root, release)
            destination = root / "stage"
            upgrade.unpack(release, destination)
            self.assertEqual(
                {path.relative_to(destination).as_posix() for path in destination.rglob("*") if path.is_file()},
                set(upgrade.FILES),
            )
            self.assertTrue(all((destination / name).read_text() == "VALUE = 1\n" for name in upgrade.FILES))
            with self.assertRaises(FileExistsError):
                upgrade.pack(root, release)

    def test_invalid_python_is_rejected_before_any_release_is_created(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.source_tree(root)
            upgrade.local_source(root, upgrade.FILES[0]).write_text("def incomplete(")
            release = root / "invalid.tgz"
            with self.assertRaises(SyntaxError):
                upgrade.pack(root, release)
            self.assertFalse(release.exists())

    def test_tampering_duplicate_paths_and_extra_files_are_rejected(self):
        for change in ("tamper", "duplicate", "extra"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.source_tree(root)
                release = root / "original.tgz"
                upgrade.pack(root, release)
                with tarfile.open(release) as archive:
                    entries = [(member.name, archive.extractfile(member).read()) for member in archive.getmembers()]
                if change == "tamper":
                    entries[-1] = entries[-1][0], b"VALUE = 99\n"
                elif change == "duplicate":
                    entries[-1] = entries[1]
                else:
                    entries.append(("../unexpected.py", b"VALUE = 1\n"))
                changed = root / "changed.tgz"
                with tarfile.open(changed, "w:gz") as archive:
                    for name, raw in entries:
                        member = tarfile.TarInfo(name)
                        member.size = len(raw)
                        archive.addfile(member, io.BytesIO(raw))
                with self.assertRaises(ValueError):
                    upgrade.unpack(changed, root / "stage")

    def test_wrong_component_and_manifest_file_lists_are_rejected(self):
        for manifest in (
            {"version": 1, "component": "database", "files": dict.fromkeys(upgrade.FILES, "unused")},
            {"version": 1, "component": "ai-routing", "files": {}},
        ):
            with self.subTest(manifest=manifest), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                release = root / "invalid.tgz"
                entries = {"manifest.json": json.dumps(manifest).encode(), **dict.fromkeys(upgrade.FILES, b"VALUE = 1\n")}
                with tarfile.open(release, "w:gz") as archive:
                    for name, raw in entries.items():
                        member = tarfile.TarInfo(name)
                        member.size = len(raw)
                        archive.addfile(member, io.BytesIO(raw))
                with self.assertRaises(ValueError):
                    upgrade.unpack(release, root / "stage")


if __name__ == "__main__":
    unittest.main()
