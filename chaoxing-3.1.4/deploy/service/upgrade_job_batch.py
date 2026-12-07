"""Install batch task controls without resuming jobs or restarting the AI."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.request

from upgrade_database import (
    checked_target, digest, protected_files, replace_file, require_idle,
    service_pid, systemctl, wait_ready,
)
from upgrade_vision_review import BACKUPS, DATABASE, MARKER, PYTHON, backup_sqlite, job_snapshot


COMPONENT = "job-batch"
FILES = ("chaoxing/backend/service.py", "xingguang/xingguang")
CONSOLE_DATABASE = Path("/var/lib/xingguang-remote/console.sqlite3")


def target(name):
    if name not in FILES:
        raise ValueError("Unsupported deployment destination")
    return checked_target(Path("/opt") / name)


def paused_snapshot():
    if not MARKER.is_file():
        raise RuntimeError("The keep-paused marker is required")
    counts = require_idle()
    jobs = job_snapshot()
    for row in jobs:
        if row[1] == "paused" and row[2] == "pause":
            continue
        if row[1] in {"succeeded", "failed", "cancelled", "needs_attention"}:
            continue
        raise RuntimeError("Existing jobs must remain paused or finished")
    return {"counts": counts, "jobs": jobs, "protected": protected_files()}


def checked_release(directory, checksums):
    directory = Path(directory).resolve(strict=True)
    if set(checksums) != set(FILES):
        raise ValueError("Incomplete batch release")
    for name, expected in checksums.items():
        source = directory / name
        if source.is_symlink() or source.resolve() != source or not source.is_file() \
                or digest(source) != expected:
            raise ValueError("Release integrity check failed")
        target(name)
    with (directory / FILES[1]).open("rb") as stream:
        header = stream.read(20)
    if header[:5] != b"\x7fELF\x02" or header[18:20] != b"\x3e\x00":
        raise ValueError("The website must be a Linux amd64 ELF binary")
    with tempfile.TemporaryDirectory(prefix="job-batch-syntax-") as temporary:
        subprocess.run(
            [PYTHON, "-m", "py_compile", str(directory / FILES[0])],
            check=True, capture_output=True, timeout=30,
            env={**os.environ, "PYTHONPYCACHEPREFIX": temporary},
        )
    return directory


def verify_installed():
    with closing(sqlite3.connect(f"file:{DATABASE}?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("Backend database integrity check failed")
    for name, markers in (
        ("/", (b'id="open-job-batch"', b'id="job-batch-dialog"', b'id="select-visible-jobs"')),
        ("/backend.js", (b'backendFetch("/jobs/batch"', b'jobMutationVersion')),
        ("/app.css", (b".job-batch-dialog", b".job-batch-row")),
    ):
        with urllib.request.urlopen(f"http://127.0.0.1:3312{name}", timeout=10) as response:
            content = response.read()
        if not all(marker in content for marker in markers):
            raise RuntimeError("The deployed website is missing batch controls")


def check_store_compatibility():
    subprocess.run(
        [PYTHON, "-c", "import inspect; from backend.store import Store; "
         "assert 'allowed_statuses' in inspect.signature(Store.action).parameters"],
        cwd="/opt/chaoxing", check=True, capture_output=True, timeout=30,
    )


def upgrade(directory, checksums):
    directory = checked_release(directory, checksums)
    check_store_compatibility()
    before = paused_snapshot()
    if shutil.disk_usage(BACKUPS).free < 1024 ** 3:
        raise RuntimeError("At least 1 GiB of backup space is required")
    ai_pid = service_pid("webai-bridge")
    service_pid("chaoxing-backend")
    service_pid("xingguang-remote")
    backup = BACKUPS / (COMPONENT + "-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    backup.mkdir(mode=0o700)
    originals = {}
    for name in FILES:
        destination = target(name)
        saved = backup / "original" / name
        saved.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copy2(destination, saved)
        originals[name] = digest(destination)
    backup_sqlite(DATABASE, backup / "backend.sqlite3")
    backup_sqlite(CONSOLE_DATABASE, backup / "console.sqlite3")
    shutil.copytree(directory, backup / "staged")
    record = {"before": before, "originals": originals, "checksums": checksums}
    (backup / "before.json").write_text(json.dumps(record, indent=2), encoding="ascii")
    directory = checked_release(backup / "staged", checksums)
    if paused_snapshot() != before \
            or any(digest(target(name)) != expected for name, expected in originals.items()):
        raise RuntimeError("Production changed while preparing; installation was refused")
    stopped, installed = False, []
    try:
        systemctl("stop", "xingguang-remote")
        stopped = True
        systemctl("stop", "chaoxing-backend")
        if job_snapshot() != before["jobs"] or protected_files() != before["protected"]:
            raise RuntimeError("Production state changed before installation")
        for name in FILES:
            replace_file(directory / name, target(name), 0o755 if name == FILES[1] else 0o644)
            installed.append(name)
        systemctl("start", "chaoxing-backend")
        systemctl("start", "xingguang-remote")
        health = wait_ready()
        verify_installed()
        if paused_snapshot() != before:
            raise RuntimeError("Jobs or protected files changed across restart")
        if service_pid("webai-bridge") != ai_pid:
            raise RuntimeError("The independent AI restarted unexpectedly")
        if any(digest(target(name)) != expected for name, expected in checksums.items()):
            raise RuntimeError("Installed files differ from the checked release")
        result = {
            "upgraded": True, "backup": str(backup), "files": len(installed),
            "counts": before["counts"], "jobs_resumed": False,
            "protected_files_preserved": True, "sqlite_backup_created": True,
            "ai_service_restarted": False, "health": health,
        }
        (backup / "result.json").write_text(json.dumps(result, indent=2), encoding="ascii")
        print(json.dumps(result), flush=True)
    except BaseException:
        if installed:
            systemctl("stop", "xingguang-remote")
            systemctl("stop", "chaoxing-backend")
            for name in reversed(installed):
                original = backup / "original" / name
                replace_file(original, target(name), original.stat().st_mode & 0o777)
        if stopped:
            systemctl("start", "chaoxing-backend")
            systemctl("start", "xingguang-remote")
        print(json.dumps({
            "upgraded": False, "code_restored": bool(installed),
            "database_restored": False, "jobs_resumed": False, "backup": str(backup),
        }), flush=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True)
    parser.add_argument("--backend-sha256", required=True)
    parser.add_argument("--website-sha256", required=True)
    args = parser.parse_args()
    if sys.platform != "linux" or os.geteuid() != 0:
        raise PermissionError("Run deployment as root on Linux")
    upgrade(args.directory, dict(zip(FILES, (args.backend_sha256, args.website_sha256))))


if __name__ == "__main__":
    main()
