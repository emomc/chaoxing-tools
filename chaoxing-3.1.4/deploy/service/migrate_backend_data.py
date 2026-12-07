"""Prepare and apply a private backend-state migration between Windows and Linux."""

from contextlib import closing
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request


BUNDLE_VERSION = 1
STATE_FILES = ("service.sqlite3", "credentials.key")
REMOTE_STATE = Path("/var/lib/chaoxing-backend")
BACKEND_SERVICE = "chaoxing-backend"
CONSOLE_SERVICE = "xingguang-remote"
AI_SERVICE = "webai-bridge"
ACTIVE_JOBS = ("queued", "starting", "running", "retry_wait", "stopping", "paused", "needs_attention")
ALLOWED_WORKER_FILES = {"answers.json", "cookies.txt", "worker.log"}


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def file_size(path):
    return Path(path).stat().st_size


def safe_relative(name):
    path = PurePosixPath(name)
    if path.is_absolute() or path.as_posix() != name or any(part in {".", ".."} for part in path.parts):
        raise ValueError("Invalid migration path")
    return path


def copy_regular(source, target, mode=None):
    source = Path(source)
    target = Path(target)
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"Migration source is not a regular file: {source}")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    shutil.copy2(source, target)
    if mode is not None:
        os.chmod(target, mode)


def sqlite_counts(path):
    with closing(__import__("sqlite3").connect(path)) as db:
        db.row_factory = __import__("sqlite3").Row
        tables = ("accounts", "jobs", "events", "answers", "answer_waiters", "course_fetches", "course_details")
        counts = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in tables}
        jobs = dict(db.execute("SELECT status,count(*) FROM jobs GROUP BY status"))
        answers = dict(db.execute("SELECT state,count(*) FROM answers GROUP BY state"))
        return {
            "counts": counts,
            "jobs": jobs,
            "answers": answers,
            "schema_version": db.execute("PRAGMA user_version").fetchone()[0],
            "integrity": db.execute("PRAGMA integrity_check").fetchone()[0],
            "foreign_keys": db.execute("PRAGMA foreign_key_check").fetchone(),
        }


def copy_sqlite(source, target):
    import sqlite3

    source = Path(source)
    target = Path(target)
    if target.exists():
        target.unlink()
    with closing(sqlite3.connect(source)) as source_db, closing(sqlite3.connect(target)) as target_db:
        source_db.backup(target_db)
        target_db.commit()
    with closing(sqlite3.connect(target)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.commit()
    os.chmod(target, 0o600)


def normalize_state(stage):
    """Run the current Store migration and make imported work non-running."""
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from backend.security import Secrets
    from backend.store import Store

    # Supplying a temporary token lets Secrets open the copied key without exporting
    # the local operator token. The token is never packaged.
    store = Store(stage, Secrets(stage, token="migration-only-token-" + "x" * 32))
    try:
        with store.transaction() as db:
            changed_jobs = db.execute(
                "SELECT count(*) FROM jobs WHERE status IN "
                "('queued','starting','running','retry_wait','stopping','needs_attention','paused')"
            ).fetchone()[0]
            db.execute(
                "UPDATE jobs SET status='paused',desired='pause',worker_pid=NULL,heartbeat=NULL,"
                "error_code=CASE WHEN status='paused' THEN error_code ELSE 'MIGRATED_PAUSED' END,"
                "message=CASE WHEN status='paused' THEN message ELSE "
                "'Imported from local state; review before resume' END "
                "WHERE status IN ('queued','starting','running','retry_wait','stopping','needs_attention','paused')"
            )
            changed_answers = db.execute(
                "SELECT count(*) FROM answers WHERE state IN ('queued','running')"
            ).fetchone()[0]
            db.execute(
                "UPDATE answers SET state='error',answer=NULL,error='MIGRATED_PAUSED',updated_at=? "
                "WHERE state IN ('queued','running')",
                (time.time(),),
            )
            changed_fetches = db.execute(
                "SELECT count(*) FROM course_fetches WHERE state IN ('queued','running')"
            ).fetchone()[0]
            db.execute(
                "UPDATE course_fetches SET state='error',error_code='MIGRATED_PAUSED',worker_pid=NULL,"
                "updated_at=? WHERE state IN ('queued','running')",
                (time.time(),),
            )
            changed_details = db.execute(
                "SELECT count(*) FROM course_details WHERE state IN ('queued','running')"
            ).fetchone()[0]
            db.execute(
                "UPDATE course_details SET state='error',error_code='MIGRATED_PAUSED',worker_pid=NULL,"
                "updated_at=? WHERE state IN ('queued','running')",
                (time.time(),),
            )
        summary = {
            **sqlite_counts(Path(stage) / "service.sqlite3"),
            "normalized": {
                "jobs_paused": changed_jobs,
                "answers_stopped": changed_answers,
                "course_fetches_stopped": changed_fetches,
                "course_details_stopped": changed_details,
            },
        }
    finally:
        store.close()
    with closing(__import__("sqlite3").connect(stage / "service.sqlite3")) as db:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.commit()
    return summary


def collect_workers(source, stage):
    source = Path(source) / "workers"
    if not source.is_dir():
        return 0
    target = Path(stage) / "workers"
    copied = 0
    for worker in source.iterdir():
        if worker.is_symlink() or not worker.is_dir() or not worker.name.isalnum():
            raise ValueError("Worker directories must be private regular directories")
        for item in worker.iterdir():
            if item.is_symlink() or not item.is_file() or item.name not in ALLOWED_WORKER_FILES:
                raise ValueError(f"Unsupported worker file: {item.name}")
            copy_regular(item, target / worker.name / item.name, 0o600)
            copied += 1
    return copied


def package_manifest(stage, normalized):
    files = {}
    for name in STATE_FILES:
        path = Path(stage) / name
        files[name] = {"sha256": digest(path), "bytes": file_size(path)}
    for item in sorted((Path(stage) / "workers").rglob("*")):
        if item.is_file():
            name = item.relative_to(stage).as_posix()
            safe_relative(name)
            files[name] = {"sha256": digest(item), "bytes": file_size(item)}
    return {
        "version": BUNDLE_VERSION,
        "component": "backend-state",
        "source": "local",
        "files": files,
        "summary": normalized,
    }


def prepare(source, output):
    source = Path(source).resolve(strict=True)
    output = Path(output).resolve()
    if not (source / "service.sqlite3").is_file() or not (source / "credentials.key").is_file():
        raise ValueError("Local backend state must contain service.sqlite3 and credentials.key")
    if output.exists():
        raise ValueError("Migration output already exists")
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="backend-migration-", dir=output.parent) as temporary:
        stage = Path(temporary)
        copy_sqlite(source / "service.sqlite3", stage / "service.sqlite3")
        copy_regular(source / "credentials.key", stage / "credentials.key", 0o600)
        workers = collect_workers(source, stage)
        normalized = normalize_state(stage)
        normalized["workers_files"] = workers
        manifest = package_manifest(stage, normalized)
        raw = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
        with tarfile.open(output, "x:gz") as archive:
            info = tarfile.TarInfo("manifest.json")
            info.mode, info.size = 0o600, len(raw)
            archive.addfile(info, __import__("io").BytesIO(raw))
            for name in manifest["files"]:
                item = stage / name
                archive.add(item, arcname=name, recursive=False)
    os.chmod(output, 0o600)
    print(json.dumps({
        "bundle": str(output), "sha256": digest(output),
        "accounts": normalized["counts"]["accounts"],
        "jobs": normalized["counts"]["jobs"],
        "answers": normalized["counts"]["answers"],
        "course_fetches": normalized["counts"]["course_fetches"],
        "course_details": normalized["counts"]["course_details"],
        "question_bank": normalized["counts"]["answers"],
        "jobs_paused": normalized["normalized"]["jobs_paused"],
    }, ensure_ascii=False))


def verify_bundle(bundle, target):
    import sqlite3

    with tarfile.open(bundle) as archive:
        members = archive.getmembers()
        names = [member.name for member in members]
        if len(names) != len(set(names)) or "manifest.json" not in names:
            raise ValueError("Invalid migration manifest")
        if any(not member.isfile() or member.size > 64 * 1024 * 1024 for member in members):
            raise ValueError("Migration contains unsupported or oversized files")
        manifest = json.load(archive.extractfile("manifest.json"))
        if manifest.get("version") != BUNDLE_VERSION or manifest.get("component") != "backend-state":
            raise ValueError("Unsupported migration bundle")
        files = manifest.get("files")
        if not isinstance(files, dict) or set(names) != set(files) | {"manifest.json"}:
            raise ValueError("Migration manifest does not match archive")
        for name in files:
            path = safe_relative(name)
            if not (name in STATE_FILES or (
                len(path.parts) == 3 and path.parts[0] == "workers"
                and path.parts[2] in ALLOWED_WORKER_FILES
            )):
                raise ValueError("Migration contains an unsupported destination")
        archive.extractall(target, filter="data")
    for name, metadata in files.items():
        path = Path(target) / name
        if not path.is_file() or digest(path) != metadata["sha256"] or file_size(path) != metadata["bytes"]:
            raise ValueError("Migration checksum mismatch")
    database = Path(target) / "service.sqlite3"
    summary = sqlite_counts(database)
    if summary["integrity"] != "ok" or summary["foreign_keys"] is not None:
        raise ValueError("Migrated database integrity check failed")
    if any(status != "paused" for status in summary["jobs"] if status in ACTIVE_JOBS):
        raise ValueError("Migration contains an active job")
    if summary["schema_version"] != 1:
        raise ValueError("Migration database schema is not current")
    with closing(sqlite3.connect(database)) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(answers)")}
        if not {"bank_key", "bank_index_version", "bank_hits", "shared_waits"}.issubset(columns):
            raise ValueError("Migration question bank columns are missing")
    return manifest, summary


def systemctl(action, *services):
    subprocess.run(["systemctl", action, *services], check=True, capture_output=True, timeout=100)


def service_pid(name):
    result = subprocess.run(
        ["systemctl", "show", "--property=MainPID", "--value", name],
        check=True, capture_output=True, text=True, timeout=10,
    )
    pid = int(result.stdout.strip())
    if pid <= 0:
        raise RuntimeError(f"{name} is not running")
    return pid


def request(port, endpoint, token=None):
    headers = {"Authorization": "Bearer " + token} if token else {}
    req = urllib.request.Request(f"http://127.0.0.1:{port}{endpoint}", headers=headers)
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.load(response)


def wait_ready(token, include_console=False):
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        try:
            backend = request(3100, "/v1/health", token)
            console = None
            if include_console:
                console = request(3312, "/api/health")
            if backend.get("status") == "ok" and (
                not include_console or console.get("status") == "ok"
            ):
                return backend, console
        except (OSError, urllib.error.URLError, ValueError):
            pass
        time.sleep(2)
    raise RuntimeError("Imported backend did not become healthy")


def remote_counts(path):
    summary = sqlite_counts(path)
    counts = summary["counts"]
    if any(counts.get(name, 0) for name in ("accounts", "jobs", "answers", "course_fetches", "course_details")):
        raise RuntimeError("Remote backend already contains data; import refused")
    return summary


def apply(bundle, state, backup):
    if os.name != "posix" or os.geteuid() != 0:
        raise PermissionError("Run backend-state import as root on the Linux server")
    state = Path(state).absolute()
    backup = Path(backup).absolute()
    if state != REMOTE_STATE:
        raise ValueError("The remote state path is fixed for this deployment")
    if not backup.is_relative_to(Path("/root/chaoxing-upgrades")) \
            or backup == Path("/root/chaoxing-upgrades") or backup.exists():
        raise ValueError("Choose a new private backup directory")
    if not state.is_dir():
        raise ValueError("Remote backend state directory is missing")
    manifest = None
    before_pid = service_pid(AI_SERVICE)
    remote_counts(state / "service.sqlite3")
    backup.mkdir(mode=0o700, parents=True)
    with tempfile.TemporaryDirectory(prefix="backend-import-", dir=backup) as temporary:
        stage = Path(temporary)
        manifest, imported = verify_bundle(bundle, stage)
        api_token = (state / "api-token").read_bytes()
        if not (32 <= len(api_token.strip()) <= 512):
            raise ValueError("Remote API token is missing or invalid")
        stopped = False
        imported_state = backup / "state-imported"
        original_state = backup / "state-original"
        try:
            systemctl("stop", CONSOLE_SERVICE, BACKEND_SERVICE)
            stopped = True
            shutil.copytree(state, original_state, symlinks=True)
            shutil.move(str(state), str(imported_state))
            state.mkdir(mode=0o700, parents=True)
            for name in STATE_FILES:
                copy_regular(stage / name, state / name, 0o600)
            shutil.copytree(stage / "workers", state / "workers", symlinks=False)
            (state / "course-requests").mkdir(mode=0o700)
            (state / "api-token").write_bytes(api_token)
            os.chmod(state / "api-token", 0o600)
            subprocess.run(["chown", "-R", "chaoxing:chaoxing", str(state)], check=True, timeout=30)
            systemctl("start", BACKEND_SERVICE)
            backend, _ = wait_ready(api_token.decode("ascii").strip(), include_console=False)
            systemctl("start", CONSOLE_SERVICE)
            _, console = wait_ready(api_token.decode("ascii").strip(), include_console=True)
            if backend.get("jobs", {}) and any(
                status != "paused" and count for status, count in backend["jobs"].items()
            ):
                raise RuntimeError("Imported jobs are not paused")
            if service_pid(AI_SERVICE) != before_pid:
                raise RuntimeError("Independent AI process changed")
            report = {
                "imported": True, "bundle": str(bundle), "backup": str(backup),
                "accounts": imported["counts"]["accounts"], "jobs": imported["counts"]["jobs"],
                "answers": imported["counts"]["answers"],
                "course_fetches": imported["counts"]["course_fetches"],
                "course_details": imported["counts"]["course_details"],
                "jobs_paused": imported["jobs"].get("paused", 0),
                "independent_ai_restarted": False,
                "api_token_preserved": True,
                "storage": backend.get("storage", {}),
            }
            (backup / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(report, ensure_ascii=False, indent=2))
        except BaseException:
            if stopped:
                for service in (CONSOLE_SERVICE, BACKEND_SERVICE):
                    try:
                        systemctl("stop", service)
                    except Exception:
                        pass
            if state.exists():
                shutil.rmtree(state)
            if original_state.exists():
                shutil.move(str(original_state), str(state))
            if stopped:
                systemctl("start", BACKEND_SERVICE)
                systemctl("start", CONSOLE_SERVICE)
            print(json.dumps({"imported": False, "backup": str(backup)}, ensure_ascii=False))
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare_command = commands.add_parser("prepare")
    prepare_command.add_argument("--state", type=Path, required=True)
    prepare_command.add_argument("--output", type=Path, required=True)
    apply_command = commands.add_parser("apply")
    apply_command.add_argument("--bundle", type=Path, required=True)
    apply_command.add_argument("--state", type=Path, default=REMOTE_STATE)
    apply_command.add_argument("--backup", type=Path, required=True)
    options = parser.parse_args()
    if options.command == "prepare":
        prepare(options.state, options.output)
    else:
        apply(options.bundle.resolve(strict=True), options.state, options.backup)


if __name__ == "__main__":
    main()
