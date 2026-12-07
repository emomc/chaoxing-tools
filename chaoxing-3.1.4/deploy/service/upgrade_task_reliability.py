"""Deploy a backend fix, preserving paused jobs and the independent AI."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from upgrade_database import checked_target, digest, replace_file, service_pid, systemctl, wait_ready
from upgrade_vision_review import BACKUPS, DATABASE, PYTHON, backup_sqlite, idle_snapshot, job_snapshot


FILES = (
    "api/base.py",
    "api/decode.py",
    "api/vision_pipeline.py",
    "main.py",
)
COMPONENT = "task-reliability"


def target(name):
    if name not in FILES:
        raise ValueError("Unsupported deployment destination")
    return checked_target(Path("/opt/chaoxing") / name)


def pack(workspace, output):
    source_root = Path(workspace).resolve(strict=True) / "chaoxing-3.1.4"
    output = Path(output).absolute()
    if output.exists():
        raise ValueError("Choose a new staging directory")
    output.mkdir()
    checksums = {}
    for name in FILES:
        source = source_root / name
        if source.is_symlink() or not source.is_file():
            raise ValueError("Only regular release files are supported")
        destination = output / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        checksums[name] = digest(destination)
    manifest = {"version": 1, "component": COMPONENT, "files": checksums}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="ascii")
    print(json.dumps({"staged": str(output), "files": len(checksums)}), flush=True)


def checked_release(directory):
    directory = Path(directory).resolve(strict=True)
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest.get("version") != 1 or manifest.get("component") != COMPONENT \
            or set(manifest.get("files", {})) != set(FILES):
        raise ValueError("Incomplete or unsupported release")
    for name, expected in manifest["files"].items():
        source = directory / name
        if source.is_symlink() or source.resolve() != source or not source.is_file() \
                or digest(source) != expected:
            raise ValueError("Release integrity check failed")
        target(name)
    return directory, manifest


def check_syntax(directory):
    with tempfile.TemporaryDirectory(prefix="task-reliability-syntax-") as temporary:
        subprocess.run(
            [PYTHON, "-m", "py_compile", *(str(directory / name) for name in FILES)],
            check=True, capture_output=True, timeout=30,
            env={**os.environ, "PYTHONPYCACHEPREFIX": temporary},
        )


def prepare(directory):
    directory, manifest = checked_release(directory)
    check_syntax(directory)
    before = idle_snapshot()
    if shutil.disk_usage(BACKUPS).free < 1024 ** 3:
        raise RuntimeError("At least 1 GiB of backup space is required")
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
    shutil.copytree(directory, backup / "staged")
    record = {"before": before, "originals": originals, "release": manifest}
    (backup / "before.json").write_text(json.dumps(record, indent=2), encoding="ascii")
    if idle_snapshot() != before:
        raise RuntimeError("State changed while preparing; activation was not performed")
    print(json.dumps({
        "backup": str(backup), "files": len(FILES), "counts": before["counts"],
        "jobs_resumed": False, "sqlite_backup_created": True,
    }), flush=True)


def checked_backup(path):
    path = Path(path).resolve(strict=True)
    if path.parent != BACKUPS or not path.name.startswith(COMPONENT + "-"):
        raise ValueError("Invalid private backup directory")
    return path


def verify_backend():
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(f"file:{DATABASE}?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" \
                or db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise RuntimeError("Backend database integrity check failed")
    script = """
import json
from api.base import StudyResult
from api.decode import decode_course_card, decode_course_card_count
from api.vision_pipeline import PIPELINE_VERSION
assert StudyResult.MANUAL.is_failure()
assert PIPELINE_VERSION == 2
assert decode_course_card_count('<input id="cardcount" value="9">') == 9
data = {"defaults": {}, "attachments": [
    {"type": "hyperlink", "job": True, "jobid": "synthetic", "property": {"title": "Fixture"}}
]}
jobs, info = decode_course_card("mArg=" + json.dumps(data))
assert not jobs and len(info["unresolved_tasks"]) == 1
"""
    subprocess.run(
        [PYTHON, "-c", script], cwd="/opt/chaoxing",
        check=True, capture_output=True, timeout=30,
    )


def activate(path):
    backup = checked_backup(path)
    if (backup / "result.json").exists():
        raise RuntimeError("This release was already activated")
    record = json.loads((backup / "before.json").read_text())
    directory, manifest = checked_release(backup / "staged")
    if manifest != record["release"] or idle_snapshot() != record["before"]:
        raise RuntimeError("State changed since preparation")
    if any(digest(target(name)) != expected for name, expected in record["originals"].items()):
        raise RuntimeError("Production code changed since preparation")
    check_syntax(directory)
    ai_pid = service_pid("webai-bridge")
    service_pid("xingguang-remote")
    service_pid("chaoxing-backend")
    stopped, installed = False, []
    try:
        # The website Requires the backend, so stopping the backend also stops it.
        systemctl("stop", "xingguang-remote")
        stopped = True
        systemctl("stop", "chaoxing-backend")
        if job_snapshot() != record["before"]["jobs"]:
            raise RuntimeError("Jobs changed before installation")
        checked_release(directory)
        for name in FILES:
            replace_file(directory / name, target(name), 0o644)
            installed.append(name)
        systemctl("start", "chaoxing-backend")
        systemctl("start", "xingguang-remote")
        health = wait_ready()
        verify_backend()
        if idle_snapshot() != record["before"]:
            raise RuntimeError("Jobs or protected files changed across restart")
        if service_pid("webai-bridge") != ai_pid:
            raise RuntimeError("An independent service restarted unexpectedly")
        if any(digest(target(name)) != expected for name, expected in manifest["files"].items()):
            raise RuntimeError("Installed files differ from the release")
        result = {
            "upgraded": True, "backup": str(backup), "files": len(installed),
            "counts": record["before"]["counts"], "jobs_resumed": False,
            "protected_files_preserved": True, "sqlite_backup_created": True,
            "ai_service_restarted": False, "website_restarted": True, "health": health,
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
    commands = parser.add_subparsers(dest="command", required=True)
    package = commands.add_parser("pack")
    package.add_argument("--workspace", required=True)
    package.add_argument("--output", required=True)
    preparation = commands.add_parser("prepare")
    preparation.add_argument("--directory", required=True)
    activation = commands.add_parser("activate")
    activation.add_argument("--backup", required=True)
    args = parser.parse_args()
    if args.command == "pack":
        pack(args.workspace, args.output)
    else:
        if sys.platform != "linux" or os.geteuid() != 0:
            raise PermissionError("Run remote actions as root on Linux")
        if args.command == "prepare":
            prepare(args.directory)
        else:
            activate(args.backup)


if __name__ == "__main__":
    main()
