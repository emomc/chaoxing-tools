import importlib.util
import os
from pathlib import Path
import stat
import tempfile
import unittest
import zipfile


SPEC = importlib.util.spec_from_file_location(
    "install_webai", Path(__file__).resolve().parents[1] / "install_webai.py"
)
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class BrowserArchiveTests(unittest.TestCase):
    def test_regular_archive_extracts_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / "browser.zip"
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr("camoufox", b"test executable")
                package.writestr("resources/settings.json", b"{}")
            destination = root / "browser"
            destination.mkdir()
            installer.extract_zip(archive, destination)
            self.assertEqual((destination / "camoufox").read_bytes(), b"test executable")
            self.assertEqual((destination / "resources/settings.json").read_bytes(), b"{}")
            if os.name != "nt":
                self.assertTrue((destination / "camoufox").stat().st_mode & stat.S_IXUSR)

    def test_path_escape_is_rejected_before_any_file_is_written(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / "browser.zip"
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr("camoufox", b"valid")
                package.writestr("../escaped", b"invalid")
            destination = root / "browser"
            destination.mkdir()
            with self.assertRaises(ValueError):
                installer.extract_zip(archive, destination)
            self.assertEqual(list(destination.iterdir()), [])
            self.assertFalse((root / "escaped").exists())

    def test_symlink_entry_is_rejected_before_extraction(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / "browser.zip"
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr("camoufox", b"valid")
                link = zipfile.ZipInfo("browser-link")
                link.create_system = 3
                link.external_attr = (stat.S_IFLNK | 0o777) << 16
                package.writestr(link, "/etc/passwd")
            destination = root / "browser"
            destination.mkdir()
            with self.assertRaisesRegex(ValueError, "symbolic links"):
                installer.extract_zip(archive, destination)
            self.assertEqual(list(destination.iterdir()), [])

    def test_private_file_never_overwrites_existing_content(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "private"
            installer.private_file(path, "first")
            with self.assertRaises(FileExistsError):
                installer.private_file(path, "replacement")
            self.assertEqual(path.read_text(encoding="utf-8"), "first")
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)


class BridgeServiceTests(unittest.TestCase):
    def test_server_config_does_not_require_external_ip_detection(self):
        config = installer.bridge_config(Path("/opt/webai/camoufox"), "private-test-token")
        self.assertIs(config["browser"]["geoip"], False)
        self.assertIs(config["browser"]["proxy"]["enable"], False)
        self.assertEqual(config["server"]["auth"], "private-test-token")
        self.assertEqual(config["server"]["port"], 3000)
        self.assertEqual(config["queue"]["imageLimit"], 10)

    def test_server_config_uses_one_fresh_browser_instance(self):
        config = installer.bridge_config(Path("/opt/webai/camoufox"), "private-test-token")
        pool = config["backend"]["pool"]
        self.assertEqual(len(pool["instances"]), 1)
        self.assertEqual(pool["instances"][0]["userDataMark"], "server_study")
        self.assertEqual(pool["instances"][0]["workers"], [
            {"name": "deepseek", "type": "deepseek_text"},
        ])
        self.assertIs(pool["failover"]["enabled"], False)

    def test_service_keeps_state_private_and_has_resource_limits(self):
        unit = (Path(__file__).resolve().parents[1] / "webai-bridge.service").read_text()
        for setting in (
            "User=webai", "StateDirectoryMode=0700", "RuntimeDirectoryMode=0700",
            "UMask=0077", "NoNewPrivileges=true", "ProtectSystem=strict",
            "ProtectHome=true", "MemoryMax=4G", "CPUQuota=200%",
        ):
            self.assertIn(setting, unit)
        self.assertNotIn("sk-server-", unit)


if __name__ == "__main__":
    unittest.main()
