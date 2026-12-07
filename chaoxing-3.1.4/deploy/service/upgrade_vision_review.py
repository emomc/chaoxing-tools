"""Deploy the bounded image review pipeline without resuming course jobs."""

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
import urllib.error
import urllib.request

from upgrade_database import (
    STOP_ORDER, checked_target, digest, protected_files, replace_file, require_idle,
    service_pid, systemctl, wait_ready,
)


BACKUPS = Path("/root/chaoxing-upgrades")
MARKER = BACKUPS / "KEEP_JOBS_PAUSED"
DATABASE = Path("/var/lib/chaoxing-backend/service.sqlite3")
PYTHON = "/opt/chaoxing/.venv/bin/python"
NODE = "/opt/webai-runtime/node/bin/node"
FILES = (
    "chaoxing/api/answer.py",
    "chaoxing/api/webai_client.py",
    "chaoxing/api/webai_errors.py",
    "chaoxing/api/vision_pipeline.py",
    "chaoxing/backend/__main__.py",
    "chaoxing/backend/broker.py",
    "chaoxing/backend/client.py",
    "chaoxing/backend/image_review.py",
    "chaoxing/backend/question_bank.py",
    "chaoxing/backend/service.py",
    "chaoxing/backend/store.py",
    "chaoxing/backend/worker.py",
    "webai/src/backend/adapter/doubao_text.js",
    "xingguang/xingguang",
)
AI_STREAM_FILES = (
    "chaoxing/api/webai_errors.py",
    "chaoxing/api/webai_client.py",
    "chaoxing/api/vision_pipeline.py",
    "chaoxing/backend/broker.py",
    "chaoxing/backend/client.py",
    "webai/src/backend/adapter/doubao_text.js",
    "webai/src/server/queue.js",
    "xingguang/xingguang",
)
COMPONENT = "vision-review"


def target(name):
    if name not in FILES:
        raise ValueError("Unsupported deployment destination")
    return checked_target(Path("/opt") / name)


def job_snapshot(database=DATABASE):
    with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as db:
        return [list(row) for row in db.execute(
            "SELECT id,status,desired,spec,progress FROM jobs ORDER BY id",
        )]


def idle_snapshot():
    if not MARKER.is_file():
        raise RuntimeError("The keep-paused marker is required")
    counts = require_idle()
    jobs = job_snapshot()
    if any(row[1] != "paused" or row[2] != "pause" for row in jobs):
        raise RuntimeError("All existing jobs must remain explicitly paused")
    return {"counts": counts, "jobs": jobs, "protected": protected_files()}


def pack(workspace, output):
    workspace = Path(workspace).resolve(strict=True)
    output = Path(output).absolute()
    if output.exists():
        raise ValueError("Choose a new staging directory")
    output.mkdir()
    checksums = {}
    for name in FILES:
        if name.startswith("chaoxing/"):
            source = workspace / "chaoxing-3.1.4" / name.removeprefix("chaoxing/")
        elif name.startswith("webai/"):
            source = workspace / "WebAI2API" / name.removeprefix("webai/")
        else:
            source = workspace / f".remote-deploy/xingguang-linux-{COMPONENT}"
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
    if manifest.get("version") != 1 or manifest.get("component", "vision-review") != COMPONENT \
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
    files = [str(directory / name) for name in FILES if name.endswith(".py")]
    with tempfile.TemporaryDirectory(prefix="vision-syntax-") as temporary:
        subprocess.run(
            [PYTHON, "-m", "py_compile", *files], check=True, capture_output=True,
            env={**os.environ, "PYTHONPYCACHEPREFIX": temporary}, timeout=30,
        )
    for name in FILES:
        if name.endswith(".js"):
            subprocess.run(
                [NODE, "--check", str(directory / name)], check=True, capture_output=True, timeout=20,
            )
    with (directory / "xingguang/xingguang").open("rb") as stream:
        header = stream.read(20)
    if header[:5] != b"\x7fELF\x02" or header[18:20] != b"\x3e\x00":
        raise ValueError("The web console must be a Linux amd64 ELF binary")


def backup_sqlite(source, destination):
    with closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as db:
        with closing(sqlite3.connect(destination)) as backup:
            db.backup(backup)
    os.chmod(destination, 0o600)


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
        if destination.exists():
            saved = backup / "original" / name
            saved.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copy2(destination, saved)
            originals[name] = digest(destination)
        else:
            originals[name] = None
    for name, source in (
        ("backend.sqlite3", DATABASE),
        ("bridge.sqlite3", Path("/var/lib/webai-bridge/state.sqlite3")),
        ("console.sqlite3", Path("/var/lib/xingguang-remote/console.sqlite3")),
    ):
        backup_sqlite(source, backup / name)
    shutil.copytree(directory, backup / "staged")
    record = {"before": before, "originals": originals, "release": manifest}
    (backup / "before.json").write_text(json.dumps(record, indent=2), encoding="ascii")
    if idle_snapshot() != before:
        raise RuntimeError("State changed while preparing; activation was not performed")
    print(json.dumps({
        "backup": str(backup), "files": len(FILES), "counts": before["counts"],
        "jobs_resumed": False, "protected_files_preserved": True,
    }), flush=True)


def checked_backup(path):
    path = Path(path).resolve(strict=True)
    if path.parent != BACKUPS or not path.name.startswith(COMPONENT + "-"):
        raise ValueError("Invalid private backup directory")
    return path


def read_ui(name):
    with urllib.request.urlopen(f"http://127.0.0.1:3312/{name}", timeout=15) as response:
        return response.read(4 * 1024 * 1024).decode("utf-8")


def verify_image_review_api(token):
    def get(path):
        request = urllib.request.Request(
            "http://127.0.0.1:3100/v1/image-questions" + path,
            headers={"Authorization": "Bearer " + token},
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            if response.headers.get("Cache-Control") != "no-store":
                raise RuntimeError("Image review responses must not be cached")
            return json.load(response)
    result = get("?page_size=1")
    if not isinstance(result.get("items"), list) or not isinstance(result.get("counts"), dict):
        raise RuntimeError("Image review list is unavailable")
    if result["items"]:
        detail = get("/" + result["items"][0]["id"])
        if not all(key in detail for key in ("diagnostics", "answers", "images", "state")):
            raise RuntimeError("Image review detail is incomplete")
        for image in detail["images"][:1]:
            data = get("/" + detail["id"] + "/images/" + image["id"])
            if data.get("sha256") != image["sha256"] or not data.get("data_url", "").startswith("data:image/"):
                raise RuntimeError("Image review original image is unavailable")
    proxy = json.loads(read_ui("api/backend/image-questions?page_size=1"))
    if proxy.get("total") != result["total"] or proxy.get("counts") != result["counts"]:
        raise RuntimeError("The website image review proxy is unavailable")


def verify_ui_and_schema():
    with closing(sqlite3.connect(f"file:{DATABASE}?mode=ro", uri=True)) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(answers)")}
        if not {"answer_quality", "diagnostics"}.issubset(columns):
            raise RuntimeError("Image review schema migration is missing")
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" \
                or db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise RuntimeError("Backend database integrity check failed")
    for filename, markers in (
        ("backend.js", ("vision_recognizing", "vision_solving", "vision_verifying", "vision_review")),
        ("insights.js", ("vision_cross_checked", "bank-detail-validation")),
        ("image-review.js", ("loadImageReview", "openImageOriginal", "verifier_answers")),
        ("image-review.css", (".image-review-layout", ".image-original-dialog")),
        ("", ('id="bank-detail-validation"', 'id="job-dialog"', 'id="images-tab"', 'id="images-view"')),
    ):
        content = read_ui(filename)
        if not all(marker in content for marker in markers):
            raise RuntimeError("The expected image review UI was not served")
    token = Path("/var/lib/chaoxing-backend/api-token").read_text().strip()
    verify_image_review_api(token)
    request = urllib.request.Request(
        "http://127.0.0.1:3100/v1/jobs/batch", data=b"{}",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    try:
        urllib.request.urlopen(request, timeout=10).close()
    except urllib.error.HTTPError as exc:
        if exc.code != 400:
            raise RuntimeError("The batch-control endpoint is unavailable") from None
    else:
        raise RuntimeError("The batch-control endpoint accepted an invalid request")


def verify_ai_stream():
    python_check = """
from types import SimpleNamespace
from api.webai_client import WebAIClient
from api.webai_errors import RateLimitedError
from api.vision_pipeline import PIPELINE_VERSION
assert PIPELINE_VERSION == 2
for check in (
    lambda: WebAIClient._check_status(SimpleNamespace(status_code=429)),
    lambda: WebAIClient._check_error({"error": {"code": "RATE_LIMITED"}}),
):
    try:
        check()
    except RateLimitedError:
        pass
    else:
        raise AssertionError("Upstream rate limiting was not preserved")
"""
    subprocess.run(
        [PYTHON, "-c", python_check], cwd="/opt/chaoxing",
        check=True, capture_output=True, timeout=30,
    )
    node_check = """
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { createDoubaoReplyWaiter, parseSSEResponse }
    from '/opt/webai/src/backend/adapter/doubao_text.js';
const body = 'event: STREAM_ERROR\\ndata: {"error_code":710022004}\\n\\n'
    + 'event: SSE_REPLY_END\\ndata: {"end_type":3}\\n\\n';
assert.equal(parseSSEResponse(body, false).code, 'RATE_LIMITED');
const page = new EventEmitter();
const waiter = createDoubaoReplyWaiter(page, { waitTimeout: 1000 });
page.emit('response', {
    url: () => 'https://offline.invalid/chat/completion', status: () => 200,
    headers: () => ({ 'content-type': 'text/event-stream' }), text: async () => body,
});
assert.equal((await waiter.promise).code, 'RATE_LIMITED');
assert.equal(page.listenerCount('response'), 0);
assert.equal(page.listenerCount('close'), 0);
"""
    subprocess.run(
        [NODE, "--input-type=module", "-e", node_check], cwd="/opt/webai",
        check=True, capture_output=True, timeout=30,
    )
    for filename in ("image-review.js", "backend.js"):
        if "AI_RATE_LIMITED" not in read_ui(filename):
            raise RuntimeError("The website rate-limit explanation is unavailable")


def activate(path):
    backup = checked_backup(path)
    if (backup / "result.json").exists():
        raise RuntimeError("This release was already activated")
    record = json.loads((backup / "before.json").read_text())
    directory, manifest = checked_release(backup / "staged")
    if manifest != record["release"] or idle_snapshot() != record["before"]:
        raise RuntimeError("State changed since preparation")
    for name, expected in record["originals"].items():
        destination = target(name)
        if (digest(destination) if destination.exists() else None) != expected:
            raise RuntimeError("Production code changed since preparation")
    check_syntax(directory)
    for name in ("chaoxing-backend", "webai-bridge", "xingguang-remote"):
        service_pid(name)
    stopped, installed = [], []
    try:
        for name in STOP_ORDER:
            systemctl("stop", name)
            stopped.append(name)
        if job_snapshot() != record["before"]["jobs"] \
                or protected_files() != record["before"]["protected"]:
            raise RuntimeError("Jobs or protected files changed before installation")
        # Recheck source checksums after stopping, then replace only approved code files.
        checked_release(directory)
        for name in FILES:
            replace_file(directory / name, target(name), 0o755 if name.endswith("/xingguang") else 0o644)
            installed.append(name)
        systemctl("start", "webai-bridge", "chaoxing-backend", "xingguang-remote")
        health = wait_ready()
        verify_ui_and_schema()
        if COMPONENT == "ai-stream":
            verify_ai_stream()
        if idle_snapshot() != record["before"]:
            raise RuntimeError("Jobs or protected files changed across restart")
        if any(digest(target(name)) != expected for name, expected in manifest["files"].items()):
            raise RuntimeError("Installed files differ from the release")
        result = {
            "upgraded": True, "component": COMPONENT, "backup": str(backup), "files": len(installed),
            "counts": record["before"]["counts"], "jobs_resumed": False,
            "protected_files_preserved": True, "sqlite_backup_created": True, "health": health,
        }
        (backup / "result.json").write_text(json.dumps(result, indent=2), encoding="ascii")
        print(json.dumps(result), flush=True)
    except BaseException:
        if installed:
            for name in STOP_ORDER:
                systemctl("stop", name)
            for name in reversed(installed):
                destination = target(name)
                original = backup / "original" / name
                if record["originals"][name] is None:
                    destination.unlink(missing_ok=True)
                else:
                    replace_file(original, destination, original.stat().st_mode & 0o777)
        if stopped:
            systemctl("start", "webai-bridge", "chaoxing-backend", "xingguang-remote")
        print(json.dumps({
            "upgraded": False, "code_restored": bool(installed),
            "database_restored": False, "jobs_resumed": False, "backup": str(backup),
        }), flush=True)
        raise


def main():
    global COMPONENT, FILES
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--component", choices=("vision-review", "ai-stream"), default="vision-review")
    commands = parser.add_subparsers(dest="command", required=True)
    package = commands.add_parser("pack")
    package.add_argument("--workspace", required=True)
    package.add_argument("--output", required=True)
    preparation = commands.add_parser("prepare")
    preparation.add_argument("--directory", required=True)
    activation = commands.add_parser("activate")
    activation.add_argument("--backup", required=True)
    commands.add_parser("status")
    args = parser.parse_args()
    COMPONENT = args.component
    if COMPONENT == "ai-stream":
        FILES = AI_STREAM_FILES
    if args.command == "pack":
        pack(args.workspace, args.output)
    else:
        if sys.platform != "linux" or os.geteuid() != 0:
            raise PermissionError("Run remote actions as root on Linux")
        if args.command == "prepare":
            prepare(args.directory)
        elif args.command == "activate":
            activate(args.backup)
        else:
            status = idle_snapshot()
            print(json.dumps({
                "counts": status["counts"], "all_jobs_paused": True,
                "protected_file_count": len(status["protected"]),
            }), flush=True)


if __name__ == "__main__":
    main()
