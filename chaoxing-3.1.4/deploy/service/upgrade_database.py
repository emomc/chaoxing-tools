"""Upgrade the existing, idle Linux services without importing any local state."""

import argparse
from contextlib import closing
import copy
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import stat
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request


SERVICES = ("chaoxing-backend", "xingguang-remote", "webai-bridge")
STOP_ORDER = ("xingguang-remote", "chaoxing-backend", "webai-bridge")
STATES = (
    Path("/var/lib/chaoxing-backend"),
    Path("/var/lib/xingguang-remote"),
    Path("/var/lib/webai-bridge"),
)
BANK_CODE_FILES = (
    "chaoxing/api/answer.py",
    "chaoxing/api/base.py",
    "chaoxing/api/webai_client.py",
    "chaoxing/backend/broker.py",
    "chaoxing/backend/client.py",
    "chaoxing/backend/store.py",
    "xingguang/xingguang",
)
INSIGHTS_CODE_FILES = (
    "chaoxing/backend/resources.py",
    "chaoxing/backend/question_bank.py",
    "chaoxing/backend/service.py",
    "xingguang/xingguang",
)
ACCOUNTS_CODE_FILES = (
    "chaoxing/backend/store.py",
    "chaoxing/backend/service.py",
    "xingguang/xingguang",
)
VISION_CODE_FILES = (
    "chaoxing/api/answer.py",
    "chaoxing/api/base.py",
    "chaoxing/api/decode.py",
    "chaoxing/api/question_images.py",
    "chaoxing/api/webai_client.py",
    "chaoxing/api/webai_errors.py",
    "chaoxing/backend/__main__.py",
    "chaoxing/backend/broker.py",
    "chaoxing/backend/client.py",
    "chaoxing/backend/courses.py",
    "chaoxing/backend/question_bank.py",
    "chaoxing/backend/scheduler.py",
    "chaoxing/backend/service.py",
    "chaoxing/backend/store.py",
    "webai/src/backend/adapter/chatgpt.js",
    "webai/src/backend/adapter/chatgpt_text.js",
    "webai/src/backend/adapter/doubao_text.js",
    "webai/src/backend/adapter/gemini.js",
    "webai/src/backend/adapter/gemini_text.js",
    "webai/src/backend/adapter/zai_is.js",
    "webai/src/backend/adapter/zai_is_text.js",
    "webai/src/backend/adapter/zenmux_ai_text.js",
    "webai/src/backend/engine/upload-confirmation.js",
    "webai/src/backend/engine/utils.js",
    "webai/src/backend/pool/PoolManager.js",
    "webai/src/server/api/openai/parse.js",
    "webai/src/server/api/openai/routes.js",
    "webai/src/server/errors.js",
    "webai/src/server/queue.js",
    "xingguang/xingguang",
)
CODE_FILES = (
    *BANK_CODE_FILES[:-1],
    "chaoxing/backend/service.py",
    *INSIGHTS_CODE_FILES[:2],
    "webai/src/config/index.js",
    "webai/src/config/manager.js",
    "webai/src/storage/state.js",
    "webai/src/utils/history.js",
    "webai/src/utils/stats.js",
    "webai/src/server/api/admin/routes.js",
    "webai/src/server/server.js",
    "xingguang/xingguang",
)
DROPINS = {
    Path("/etc/systemd/system/xingguang-remote.service.d/30-database.conf"):
        "[Service]\nEnvironment=XINGGUANG_STORAGE=sqlite\n",
    Path("/etc/systemd/system/webai-bridge.service.d/30-database.conf"):
        "[Service]\nEnvironment=WEBAI_STORAGE=sqlite\n",
}
PROTECTED = (
    Path("/etc/chaoxing/backend.env"),
    Path("/etc/chaoxing/server-ai.env"),
    Path("/etc/systemd/system/chaoxing-backend.service.d/40-server-ai.conf"),
    STATES[0] / "api-token",
    STATES[0] / "master.key",
    STATES[0] / "credentials.key",
    STATES[1] / "backend.json",
    STATES[1] / "items.json",
    STATES[2] / "config.yaml",
    STATES[2] / "operator-token",
)
RUNNING = ("queued", "starting", "running", "retry_wait", "stopping")


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def destination(name):
    path = PurePosixPath(name)
    if path.is_absolute() or path.as_posix() != name or any(p in {".", ".."} for p in path.parts):
        raise ValueError("Invalid release path")
    if name not in CODE_FILES and name not in VISION_CODE_FILES:
        if not name.startswith("webai/webui/dist/") or len(path.parts) < 4:
            raise ValueError("Release contains an unsupported destination")
        if path.suffix not in {".html", ".js", ".css", ".png", ".svg", ".ico", ".woff2"}:
            raise ValueError("Release contains an unsupported UI asset")
    return Path("/opt").joinpath(*path.parts)


def pack(workspace, output, component="database"):
    if component not in {"database", "question-bank", "insights", "accounts", "vision"}:
        raise ValueError("Unsupported release component")
    workspace = Path(workspace).resolve(strict=True)
    files = {}
    selected = {"database": CODE_FILES, "question-bank": BANK_CODE_FILES,
                "insights": INSIGHTS_CODE_FILES, "accounts": ACCOUNTS_CODE_FILES,
                "vision": VISION_CODE_FILES}[component]
    for name in selected:
        if name.startswith("chaoxing/"):
            source = workspace / "chaoxing-3.1.4" / name.removeprefix("chaoxing/")
        elif name.startswith("webai/"):
            source = workspace / "WebAI2API" / name.removeprefix("webai/")
        else:
            source = workspace / f".remote-deploy/xingguang-linux-{component}"
        files[name] = source
    if component == "database":
        ui = workspace / ".remote-deploy/webai-ui-database"
        for source in sorted(ui.rglob("*")):
            if source.is_file():
                files["webai/webui/dist/" + source.relative_to(ui).as_posix()] = source
        if "webai/webui/dist/index.html" not in files:
            raise ValueError("Build the isolated AI UI before packaging")
    for name, source in files.items():
        destination(name)
        if source.is_symlink() or not source.is_file():
            raise ValueError("Release sources must be regular files")
    manifest = {
        "version": 1, "component": component,
        "files": {name: digest(source) for name, source in files.items()},
    }
    raw = json.dumps(manifest, indent=2).encode("ascii")
    with tarfile.open(output, "x:gz") as archive:
        info = tarfile.TarInfo("manifest.json")
        info.mode, info.size = 0o600, len(raw)
        archive.addfile(info, io.BytesIO(raw))
        for name, source in files.items():
            archive.add(source, arcname=name, recursive=False)
    print(json.dumps({"release": str(output), "files": len(files), "sha256": digest(output)}))


def extract_release(release, target):
    with tarfile.open(release) as archive:
        members = archive.getmembers()
        names = [member.name for member in members]
        if len(names) != len(set(names)) or "manifest.json" not in names:
            raise ValueError("Invalid release manifest")
        if any(not member.isfile() or member.size > 64 * 1024 * 1024 for member in members):
            raise ValueError("Release must contain bounded regular files only")
        if sum(member.size for member in members) > 128 * 1024 * 1024:
            raise ValueError("Release is too large")
        manifest = json.load(archive.extractfile("manifest.json"))
        if manifest.get("version") != 1 or not isinstance(manifest.get("files"), dict):
            raise ValueError("Unsupported release format")
        expected = set(manifest["files"])
        component = manifest.get("component", "database")
        selected = {"database": CODE_FILES, "question-bank": BANK_CODE_FILES,
                    "insights": INSIGHTS_CODE_FILES, "accounts": ACCOUNTS_CODE_FILES,
                    "vision": VISION_CODE_FILES}
        required = set(selected.get(component, ()))
        if component not in selected \
                or set(names) != expected | {"manifest.json"} or not required.issubset(expected):
            raise ValueError("Incomplete release")
        if component != "database" and expected != required:
            raise ValueError("Scoped releases cannot change unrelated services")
        if component == "database" and "webai/webui/dist/index.html" not in expected:
            raise ValueError("Missing AI UI entry point")
        for name in expected:
            destination(name)
        archive.extractall(target, filter="data")
    for name, checksum in manifest["files"].items():
        if digest(target / name) != checksum:
            raise ValueError("Release checksum mismatch")
    return manifest


def request(port, endpoint, token=None):
    headers = {"Authorization": "Bearer " + token} if token else {}
    req = urllib.request.Request(f"http://127.0.0.1:{port}{endpoint}", headers=headers)
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.load(response)


def systemctl(action, *services):
    subprocess.run(["systemctl", action, *services], check=True, capture_output=True, timeout=100)


def backend_counts():
    with closing(sqlite3.connect(f"file:{STATES[0] / 'service.sqlite3'}?mode=ro", uri=True)) as db:
        jobs = dict(db.execute("SELECT status,count(*) FROM jobs GROUP BY status"))
        lookups = sum(db.execute(
            f"SELECT count(*) FROM {table} WHERE state IN ('queued','running')"
        ).fetchone()[0] for table in ("course_fetches", "course_details"))
        return {
            "accounts": db.execute("SELECT count(*) FROM accounts").fetchone()[0],
            "jobs": jobs, "active_lookups": lookups,
            "active_answers": db.execute(
                "SELECT count(*) FROM answers WHERE state IN ('queued','running')",
            ).fetchone()[0],
        }


def require_idle():
    counts = backend_counts()
    if counts["active_lookups"] or counts.get("active_answers", 0) \
            or any(counts["jobs"].get(status, 0) for status in RUNNING):
        raise RuntimeError("Remote course tasks or lookups are active; upgrade was refused")
    token = (STATES[2] / "operator-token").read_text().strip()
    queue = request(3000, "/admin/queue", token)
    if any(queue.get(key) != 0 for key in ("processing", "waiting", "total")):
        raise RuntimeError("Remote AI is busy; upgrade was refused")
    return counts


def protected_files():
    return {str(path): digest(path) for path in PROTECTED if path.is_file()}


def checked_target(path):
    if path.is_symlink() or path.resolve() != path:
        raise ValueError("Deployment targets must not traverse symbolic links")
    if path.exists() and not path.is_file():
        raise ValueError("Deployment target must be a regular file")
    return path


def replace_file(source, target, mode):
    checked_target(target)
    target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".database-upgrade")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(descriptor, "wb") as stream, source.open("rb") as original:
            shutil.copyfileobj(original, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def wait_ready():
    token = (STATES[0] / "api-token").read_text().strip()
    ai_token = (STATES[2] / "operator-token").read_text().strip()
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        try:
            backend = request(3100, "/v1/health", token)
            console = request(3312, "/api/health")
            ai = request(3000, "/admin/status", ai_token)
            stats = request(3000, "/admin/stats", ai_token)
            if backend.get("status") != "ok" or console.get("status") != "ok":
                raise ValueError("Services are still starting")
            if not all(service.get("storage", {}).get("engine") == "sqlite"
                       for service in (backend, console, ai)):
                raise ValueError("SQLite storage is not enabled")
            request(3000, "/v1/models", ai_token)
            return {
                "backend": backend["storage"], "console": console["storage"],
                "ai": ai["storage"], "statistics_available": isinstance(stats, dict),
            }
        except (OSError, urllib.error.URLError, ValueError, KeyError):
            time.sleep(2)
    raise RuntimeError("The upgraded services did not become healthy before the deadline")


def verify_databases():
    databases = (
        (STATES[0] / "service.sqlite3", 1, "chaoxing"),
        (STATES[1] / "console.sqlite3", 1, "chaoxing"),
        (STATES[2] / "state.sqlite3", 1, "webai"),
        (STATES[2] / "history/history.db", None, "webai"),
    )
    import pwd

    for path, version, owner in databases:
        info = path.stat()
        if stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != pwd.getpwnam(owner).pw_uid:
            raise RuntimeError("Unexpected database permissions")
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Database integrity check failed")
            if db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                raise RuntimeError("Database WAL mode was not enabled")
            if version is not None and db.execute("PRAGMA user_version").fetchone()[0] != version:
                raise RuntimeError("Unexpected database schema version")
            if path.name == "console.sqlite3":
                for name, filename in (("items", "items.json"), ("backend", "backend.json")):
                    legacy = path.parent / filename
                    if legacy.is_file():
                        row = db.execute("SELECT value FROM documents WHERE name=?", (name,)).fetchone()
                        if row is None or json.loads(row[0]) != json.loads(legacy.read_text()):
                            raise RuntimeError("Console legacy import did not match")
    script = """
import assert from 'node:assert/strict';
import fs from 'node:fs';
import yaml from 'yaml';
import Database from 'better-sqlite3';
const db = new Database('data/state.sqlite3', {readonly:true});
assert.deepEqual(JSON.parse(db.prepare('SELECT document FROM runtime_config WHERE id=1').get().document),
    yaml.parse(fs.readFileSync('data/config.yaml','utf8')));
assert.ok(db.prepare('SELECT 1 FROM legacy_imports WHERE name=?').get('daily-stats'));
for (const file of fs.readdirSync('data/logs')) {
    const match = /^stats_(\\d{4}-\\d{2}-\\d{2})\\.json$/.exec(file);
    if (!match) continue;
    const old = JSON.parse(fs.readFileSync('data/logs/'+file,'utf8'));
    const row = db.prepare('SELECT success,failed FROM daily_stats WHERE date=?').get(match[1]);
    assert.ok(row && row.success >= (old.success??0) && row.failed >= (old.failed??0));
}
db.close();
"""
    result = subprocess.run(
        ["/opt/webai-runtime/node/bin/node", "--input-type=module", "-e", script],
        cwd="/opt/webai", capture_output=True, timeout=30,
    )
    if result.returncode:
        raise RuntimeError("AI configuration or statistics import did not match")

def verify_question_bank():
    path = STATES[0] / "service.sqlite3"
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(answers)")}
        required = {"bank_key", "bank_index_version", "bank_hits", "shared_waits"}
        if not required.issubset(columns):
            raise RuntimeError("Question bank columns are missing")
        index = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name='answers_bank_key'",
        ).fetchone()
        if index is None or "UNIQUE" not in index[0].upper():
            raise RuntimeError("Question bank uniqueness index is missing")
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" \
                or db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise RuntimeError("Question bank database integrity check failed")
        if db.execute("SELECT 1 FROM answers WHERE bank_index_version=0 LIMIT 1").fetchone():
            raise RuntimeError("Question bank migration is incomplete")


def verify_insights():
    verify_question_bank()
    token = (STATES[0] / "api-token").read_text().strip()
    resource = request(3100, "/v1/resources", token)
    if resource.get("scope") != "backend_host" or resource.get("status") not in {"ok", "partial"} \
            or (resource.get("memory") or {}).get("total_bytes", 0) <= 0 \
            or (resource.get("disk") or {}).get("total_bytes", 0) <= 0:
        raise RuntimeError("Server resources are unavailable")
    stats = request(3100, "/v1/question-bank/stats", token)
    page = request(3100, "/v1/question-bank?page_size=1", token)
    if page.get("total") != stats.get("entries") \
            or stats.get("storage", {}).get("scope") != "shared_backend_database":
        raise RuntimeError("Question bank inspection did not match the database")
    if page.get("items"):
        detail = request(3100, "/v1/question-bank/" + page["items"][0]["id"], token)
        if not detail.get("answers") or detail.get("validation") != "format_checked":
            raise RuntimeError("Question details are unavailable")

def verify_accounts():
    verify_insights()
    token = (STATES[0] / "api-token").read_text().strip()
    accounts = request(3100, "/v1/accounts", token).get("accounts")
    if not isinstance(accounts, list):
        raise RuntimeError("Account summaries are unavailable")
    with closing(sqlite3.connect(
        f"file:{STATES[0] / 'service.sqlite3'}?mode=ro", uri=True,
    )) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(jobs)")}
        if not {"account_fingerprint", "completion_index_version"}.issubset(columns):
            raise RuntimeError("Account completion migration is missing")
        if db.execute("SELECT 1 FROM jobs WHERE completion_index_version=0 LIMIT 1").fetchone():
            raise RuntimeError("Account completion migration is incomplete")
        counts = dict(db.execute(
            "SELECT a.id,count(c.course_id) FROM accounts a LEFT JOIN course_completions c "
            "ON c.account_id=a.id AND c.account_fingerprint=a.fingerprint GROUP BY a.id"
        ))
        for account in accounts:
            if account.get("completed_courses") != counts.get(account.get("id")) \
                    or type(account.get("can_delete")) is not bool \
                    or type(account.get("is_studying")) is not bool:
                raise RuntimeError("Account summaries did not match durable course records")
            if any(name in account for name in ("credentials", "password", "username", "fingerprint")):
                raise RuntimeError("Account summary exposed private fields")

def vision_configuration(document):
    """Add a visual tab without moving existing workers or copying browser profiles."""
    config = copy.deepcopy(document)
    if not isinstance(config, dict):
        raise ValueError("The existing bridge configuration is invalid")
    pool = config.get("backend", {}).get("pool", {})
    instances = pool.get("instances")
    if not isinstance(instances, list) or not instances:
        raise ValueError("An existing browser instance is required for the visual worker")
    capable = {"doubao_text", "chatgpt_text", "gemini_text"}
    workers = [worker for instance in instances for worker in instance.get("workers", [])]
    has_vision = any(
        worker.get("type") in capable or (
            worker.get("type") == "merge" and capable.intersection(worker.get("mergeTypes", []))
        ) for worker in workers
    )
    added = False
    if not has_vision:
        if any(worker.get("name") == "vision_doubao" for worker in workers):
            raise ValueError("The visual worker name is already used by another adapter")
        instances[0].setdefault("workers", []).append({"name": "vision_doubao", "type": "doubao_text"})
        added = True
    config.setdefault("queue", {})["imageLimit"] = 10
    return config, added


def configure_vision_worker():
    path = STATES[2] / "state.sqlite3"
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT document FROM runtime_config WHERE id=1").fetchone()
        if row is None:
            raise RuntimeError("The existing bridge configuration is missing")
        config, added = vision_configuration(json.loads(row[0]))
        db.execute(
            "UPDATE runtime_config SET document=?,revision=revision+1,updated_at=? WHERE id=1",
            (json.dumps(config, ensure_ascii=False), int(time.time() * 1000)),
        )
    return {"worker_added": added, "image_limit": 10, "visual_login_verified": False}


def restore_vision_configuration(backup):
    source = backup / "state" / STATES[2].name / "state.sqlite3"
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT document,revision,updated_at FROM runtime_config WHERE id=1").fetchone()
    if row is None:
        raise RuntimeError("The bridge configuration backup is missing")
    with closing(sqlite3.connect(STATES[2] / "state.sqlite3", timeout=10)) as db, db:
        db.execute("UPDATE runtime_config SET document=?,revision=?,updated_at=? WHERE id=1", row)


def verify_vision():
    verify_accounts()
    with closing(sqlite3.connect(f"file:{STATES[0] / 'service.sqlite3'}?mode=ro", uri=True)) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(answer_images)")}
        if not {"sha256", "mime_type", "content", "byte_count"}.issubset(columns):
            raise RuntimeError("The question image table is missing")
    token = (STATES[0] / "api-token").read_text().strip()
    health = request(3100, "/v1/health", token)
    if not health.get("ai_vision_model"):
        raise RuntimeError("The backend vision configuration is unavailable")
    stats = request(3100, "/v1/question-bank/stats", token)
    if "image_count" not in stats.get("storage", {}):
        raise RuntimeError("Question image storage inspection is unavailable")
    ai_token = (STATES[2] / "operator-token").read_text().strip()
    models = request(3000, "/v1/models", ai_token).get("data", [])
    if not any(model.get("type") == "text" and model.get("image_policy") in {"optional", "required"}
               for model in models):
        raise RuntimeError("No visual worker initialized; existing services will be restored")
    for name, marker in (("backend.js", "vision_running"), ("insights.js", "image_count")):
        with urllib.request.urlopen(f"http://127.0.0.1:3312/{name}", timeout=10) as response:
            if marker not in response.read(2 * 1024 * 1024).decode("utf-8"):
                raise RuntimeError("The console did not serve the image-aware UI")


def service_pid(name):
    result = subprocess.run(
        ["systemctl", "show", "--property=MainPID", "--value", name],
        check=True, capture_output=True, text=True, timeout=10,
    )
    pid = int(result.stdout.strip())
    if pid <= 0:
        raise RuntimeError("The independent AI service is not running")
    return pid


def upgrade(release, backup):
    if os.name != "posix" or os.geteuid() != 0:
        raise PermissionError("Run the upgrade as root on the existing Linux server")
    release = Path(release).resolve(strict=True)
    backup = Path(backup).absolute()
    if not backup.is_relative_to(Path("/root/chaoxing-upgrades")) or backup == Path("/root/chaoxing-upgrades"):
        raise ValueError("Backups must be inside /root/chaoxing-upgrades")
    if backup.exists() or backup.is_symlink() or backup.resolve() != backup:
        raise ValueError("Choose a new private backup directory")
    if shutil.disk_usage("/").free < 1024 ** 3:
        raise RuntimeError("At least 1 GiB of free space is required")
    for service in SERVICES:
        systemctl("is-active", service)
    before = require_idle()
    protected = protected_files()
    profile = STATES[2] / "camoufoxUserData_server_study"
    profile_inode = profile.stat().st_ino
    backup.mkdir(mode=0o700, parents=True)
    os.chmod(backup.parent, 0o700)
    with tempfile.TemporaryDirectory(prefix="database-release-", dir=backup) as temporary:
        stage = Path(temporary)
        manifest = extract_release(release, stage)
        component = manifest.get("component", "database")
        bank_only = component in {"question-bank", "insights", "accounts"}
        services = SERVICES[:2] if bank_only else SERVICES
        stop_order = STOP_ORDER[:2] if bank_only else STOP_ORDER
        states = STATES[:2] if bank_only else STATES
        dropins = {} if bank_only or component == "vision" else DROPINS
        verify = verify_vision if component == "vision" else \
            verify_accounts if component == "accounts" else \
            verify_insights if component == "insights" else \
            verify_question_bank if bank_only else verify_databases
        ai_pid = service_pid("webai-bridge") if bank_only else None
        targets = {name: checked_target(destination(name)) for name in manifest["files"]}
        for path in dropins:
            checked_target(path)
        originals = {}
        for target in (*targets.values(), *dropins):
            saved = backup / "code" / target.relative_to("/")
            if target.exists():
                saved.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                shutil.copy2(target, saved)
                originals[str(target)] = str(saved)
            else:
                originals[str(target)] = None
        (backup / "originals.json").write_text(json.dumps(originals, indent=2))
        stopped = False
        modified = False
        vision = None
        try:
            print("Stopping idle remote services for a consistent private backup.", flush=True)
            stopped = True
            for service in stop_order:
                systemctl("stop", service)
            if backend_counts() != before:
                raise RuntimeError("Remote state changed after the idle check; upgrade was refused")
            for state in states:
                shutil.copytree(state, backup / "state" / state.name, symlinks=True)
            shutil.copytree("/etc/chaoxing", backup / "etc-chaoxing", symlinks=True)
            shutil.copytree("/etc/systemd/system", backup / "systemd", symlinks=True)
            modified = True
            for name, target in targets.items():
                replace_file(stage / name, target, 0o755 if name == "xingguang/xingguang" else 0o644)
            if component == "vision":
                vision = configure_vision_worker()
            for index, (target, content) in enumerate(dropins.items()):
                source = stage / f"dropin-{index}"
                source.write_text(content, encoding="ascii")
                replace_file(source, target, 0o644)
            if dropins:
                systemctl("daemon-reload")
            print("Starting upgraded services and checking database imports.", flush=True)
            systemctl("start", *services)
            wait_ready()
            verify()
            if protected_files() != protected or profile.stat().st_ino != profile_inode:
                raise RuntimeError("Protected configuration or browser profile changed")
            if backend_counts() != before:
                raise RuntimeError("Backend account or job counts changed unexpectedly")
            require_idle()
            print("Verifying persistence across another remote service restart.", flush=True)
            for service in stop_order:
                systemctl("stop", service)
            systemctl("start", *services)
            final = wait_ready()
            verify()
            if bank_only and service_pid("webai-bridge") != ai_pid:
                raise RuntimeError("The independent AI process changed during the upgrade")
            if protected_files() != protected or profile.stat().st_ino != profile_inode:
                raise RuntimeError("Protected files changed across restart")
            if backend_counts() != before:
                raise RuntimeError("Backend records did not persist")
            report = {
                "upgraded": True, "component": manifest.get("component", "database"),
                "backup": str(backup), "files": len(targets),
                "databases_checked": 1 if bank_only else 4, "restart_persistence_checked": True,
                "ai_service_restarted": not bank_only,
                "protected_files_unchanged": True, "browser_profile_preserved": True,
                "local_data_imported": False, "backend_ai_endpoint_changed": False,
                "counts": before, "storage": final,
            }
            if vision is not None:
                report["vision"] = vision
            (backup / "result.json").write_text(json.dumps(report, indent=2))
            print(json.dumps(report, indent=2), flush=True)
        except BaseException as error:
            if modified:
                print("Upgrade failed; restoring prior code and service settings. New databases are retained.", flush=True)
                for service in stop_order:
                    systemctl("stop", service)
                if component == "vision":
                    restore_vision_configuration(backup)
                for name, saved in originals.items():
                    target = Path(name)
                    if saved is None:
                        checked_target(target).unlink(missing_ok=True)
                    else:
                        replace_file(Path(saved), target, stat.S_IMODE(Path(saved).stat().st_mode))
                if dropins:
                    systemctl("daemon-reload")
            if stopped:
                systemctl("start", *services)
            print(json.dumps({"upgraded": False, "code_restored": modified,
                              "error_type": type(error).__name__, "backup": str(backup)}), flush=True)
            raise RuntimeError("Remote upgrade failed; inspect the private backup and service logs") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    package = commands.add_parser("pack")
    package.add_argument("--workspace", type=Path, required=True)
    package.add_argument("--output", type=Path, required=True)
    package.add_argument(
        "--component", choices=("database", "question-bank", "insights", "accounts", "vision"),
        default="database",
    )
    apply = commands.add_parser("apply")
    apply.add_argument("--release", type=Path, required=True)
    apply.add_argument("--backup", type=Path, required=True)
    options = parser.parse_args()
    if options.command == "pack":
        pack(options.workspace, options.output, options.component)
    else:
        upgrade(options.release, options.backup)


if __name__ == "__main__":
    main()
