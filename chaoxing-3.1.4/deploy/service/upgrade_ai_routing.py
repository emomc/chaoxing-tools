"""Scoped AI routing upgrade with synthetic checks, rollback, and paused jobs."""

import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time


FILES = (
    "chaoxing/api/webai_client.py",
    "chaoxing/api/webai_errors.py",
    "chaoxing/backend/__main__.py",
    "chaoxing/backend/broker.py",
    "chaoxing/backend/service.py",
    "webai/src/server/queue.js",
    "webai/src/backend/pool/PoolManager.js",
)
TEXT_MODEL = "deepseek_text/deepseek-search"
VISION_MODEL = "doubao_text/seed-pro"
VISION_FALLBACKS = ["doubao_text/seed-thinking"]
ROUTING = Path("/etc/chaoxing/dual-ai.env")
PROFILE = Path("/var/lib/webai-bridge/camoufoxUserData_server_study")
HOLD_JOBS = Path("/root/chaoxing-upgrades/KEEP_JOBS_PAUSED")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def local_source(workspace, name):
    component, relative = name.split("/", 1)
    return workspace / ("chaoxing-3.1.4" if component == "chaoxing" else "WebAI2API") / relative


def pack(source, output):
    source = Path(source).resolve(strict=True)
    content = {}
    for name in FILES:
        path = local_source(source, name)
        if path.is_symlink() or not path.is_file():
            raise ValueError("Release sources must be regular Python files")
        raw = path.read_bytes()
        if name.endswith(".py"):
            compile(raw, name, "exec")
        content[name] = raw
    manifest = json.dumps({
        "version": 1, "component": "ai-routing",
        "files": {name: digest(raw) for name, raw in content.items()},
    }).encode("ascii")
    with tarfile.open(output, "x:gz") as archive:
        for name, raw in {"manifest.json": manifest, **content}.items():
            info = tarfile.TarInfo(name)
            info.mode, info.size = 0o600, len(raw)
            archive.addfile(info, io.BytesIO(raw))


def unpack(release, destination):
    with tarfile.open(release, "r:gz") as archive:
        members = archive.getmembers()
        if len(members) != len(FILES) + 1 or {member.name for member in members} != {
            "manifest.json", *FILES,
        } or any(not member.isfile() or not 0 < member.size < 1_000_000 for member in members):
            raise ValueError("Invalid or unexpected AI release files")
        manifest = json.load(archive.extractfile("manifest.json"))
        if manifest.get("version") != 1 or manifest.get("component") != "ai-routing" \
                or set(manifest.get("files", {})) != set(FILES):
            raise ValueError("Invalid AI release manifest")
        for name in FILES:
            raw = archive.extractfile(name).read()
            if digest(raw) != manifest["files"][name]:
                raise ValueError("AI release integrity check failed")
            if name.endswith(".py"):
                compile(raw, name, "exec")
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)


def synthetic_check():
    sys.path.insert(0, "/opt/chaoxing")
    from api.question_images import prepare_question_images
    from api.webai_client import WebAIClient, parse_answers
    from PIL import Image, ImageDraw, ImageFont

    ai_token = Path("/var/lib/webai-bridge/operator-token").read_text().strip()
    client = WebAIClient({
        "webai_endpoint": "http://127.0.0.1:3000/v1", "webai_key": ai_token,
        "webai_key_env": "UNUSED_OWN_AI_CHECK_KEY", "webai_model": TEXT_MODEL,
        "webai_vision_model": VISION_MODEL, "webai_vision_model_fallbacks": VISION_FALLBACKS,
        "webai_timeout": 180, "webai_stream": True, "min_interval_seconds": 3,
    })
    images = []
    for index, formula in enumerate(("2 + 3 = ?", "4 + 5 = ?"), 1):
        picture = Image.new("RGB", (480, 140), "white")
        ImageDraw.Draw(picture).text(
            (30, 35), formula, fill="black", font=ImageFont.load_default(size=48),
        )
        buffer = io.BytesIO()
        picture.save(buffer, format="PNG")
        images.append({
            "id": f"image_{index}",
            "source": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii"),
        })
    fixtures = [
        ("text", {
            "type": "single", "title": "Synthetic test: 7 * 6 = ?",
            "options": "A. 41\nB. 42\nC. 43",
        }, ["B. 42"]),
        ("one_image", {
            "type": "single", "title": "Calculate the pictured expression. [image_1]",
            "options": "A. 4\nB. 5\nC. 6", "images": images[:1], "has_images": True,
        }, ["B. 5"]),
        ("two_image_sum", {
            "type": "single",
            "title": "Calculate each expression, then choose the sum of their results. [image_1] [image_2]",
            "options": "A. 13\nB. 14\nC. 15", "images": images, "has_images": True,
        }, ["B. 14"]),
        ("option_images", {
            "type": "single", "title": "Which pictured expression has the result 9?",
            "options": "A. [image_2]\nB. [image_1]", "has_images": True,
            "images": [
                images[1] | {"id": "image_1"},
                images[0] | {"id": "image_2"},
            ],
        }, ["B. [image_1]"]),
    ]
    results = []
    try:
        for name, question, expected in fixtures:
            question = prepare_question_images(question)
            started = time.monotonic()
            result = {"test": name, "course_changed": False}
            try:
                answers = parse_answers(client.complete(question), question)
                result.update(passed=answers == expected, answer=answers, model=client.selected_model)
            except Exception as exc:
                result.update(passed=False, error_type=type(exc).__name__)
            result["seconds"] = round(time.monotonic() - started, 1)
            results.append(result)
            print(json.dumps(result), flush=True)
    finally:
        client.close()
    if not all(result["passed"] for result in results):
        raise RuntimeError("Synthetic AI checks failed")
    return results


def finish_jobs(record, token, restore, *, resume_jobs=False):
    held = HOLD_JOBS.exists()
    if resume_jobs and record["upgraded"] and not held:
        restored, failed = restore(record["pause_attempted"], token)
    else:
        restored, failed = [], []
    record.update(restored=restored, restore_failed=failed,
                  jobs_kept_paused=not resume_jobs or held or not record["upgraded"])
    return restored, failed


def apply(release, backup, *, resume_jobs=False):
    from upgrade_database import (
        backend_counts, checked_target, protected_files, replace_file, request,
        RUNNING, require_idle, systemctl, wait_ready,
    )
    from upgrade_insights import ELIGIBLE, TOKEN, action, journal_write, restore_jobs

    if os.name != "posix" or os.geteuid() != 0:
        raise PermissionError("Run on the existing Linux server as root")
    backup = Path(backup).absolute()
    root = Path("/root/chaoxing-upgrades")
    if backup == root or not backup.is_relative_to(root) or backup.resolve() != backup or backup.exists():
        raise ValueError("Choose a new backup directory inside /root/chaoxing-upgrades")
    root.mkdir(mode=0o700, exist_ok=True)
    backup.mkdir(mode=0o700)
    token = TOKEN.read_text().strip()
    record = {"pause_attempted": [], "restored": [], "upgraded": False}
    journal = backup / "resume.json"
    journal_write(journal, record, create=True)
    targets = {}
    changed = False
    error = None
    try:
        with tempfile.TemporaryDirectory(prefix="own-ai-") as directory:
            staged = Path(directory)
            unpack(release, staged)
            for name in FILES:
                if name.endswith(".js"):
                    subprocess.run(
                        ["/opt/webai-runtime/node/bin/node", "--check", str(staged / name)],
                        check=True, capture_output=True, timeout=20,
                    )
            jobs = request(3100, "/v1/jobs?limit=1000", token)["jobs"]
            record["original_active"] = [job["id"] for job in jobs if job["status"] in ELIGIBLE]
            journal_write(journal, record)
            for job_id in record["original_active"]:
                current = request(3100, "/v1/jobs/" + job_id, token)
                if current["status"] in ELIGIBLE:
                    record["pause_attempted"].append(job_id)
                    journal_write(journal, record)
                    action(job_id, "pause", token)
            print(json.dumps({"maintenance": "waiting_for_idle",
                              "temporarily_paused": len(record["pause_attempted"])}), flush=True)
            deadline = time.monotonic() + 360
            while True:
                before = backend_counts()
                if not before["active_lookups"] and not any(
                    before["jobs"].get(status, 0) for status in RUNNING
                ):
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError("Server course workers did not become idle")
                time.sleep(2)
            queue = request(
                3000, "/admin/queue", Path("/var/lib/webai-bridge/operator-token").read_text().strip(),
            )
            record["orphan_queue_before_restart"] = {
                key: queue.get(key) for key in ("processing", "waiting", "total")
            }
            record["ai_requests_before_restart"] = before["active_answers"]
            journal_write(journal, record)
            protected, profile_inode = protected_files(), PROFILE.stat().st_ino
            for name in FILES:
                target = checked_target(Path("/opt") / name)
                saved = backup / name
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, saved)
                saved.chmod(0o600)
                targets[target] = (saved, staged / name, target.stat().st_mode & 0o777)
            checked_target(ROUTING)
            saved = backup / "dual-ai.env"
            shutil.copy2(ROUTING, saved)
            saved.chmod(0o600)
            route = staged / "dual-ai.env"
            route.write_text(
                f"CHAOXING_AI_MODEL={TEXT_MODEL}\n"
                "CHAOXING_AI_MODEL_FALLBACKS=[]\n"
                f"CHAOXING_AI_VISION_MODEL={VISION_MODEL}\n"
                f"CHAOXING_AI_VISION_MODEL_FALLBACKS='{json.dumps(VISION_FALLBACKS)}'\n",
                encoding="ascii",
            )
            targets[ROUTING] = (saved, route, 0o600)
            changed = True
            print(json.dumps({"maintenance": "restarting_idle_ai_stack",
                              "old_queue": record["orphan_queue_before_restart"]}), flush=True)
            systemctl("stop", "chaoxing-backend", "webai-bridge")
            for target, (_, source, mode) in targets.items():
                replace_file(source, target, mode)
            record["files_replaced"] = True
            journal_write(journal, record)
            systemctl("start", "webai-bridge", "chaoxing-backend")
            wait_ready()
            health = request(3100, "/v1/health", token)
            if health.get("ai_model") != TEXT_MODEL or health.get("ai_vision_model") != VISION_MODEL \
                    or health.get("ai_vision_model_fallbacks") != VISION_FALLBACKS:
                raise RuntimeError("Effective model routing does not match the release")
            checks = synthetic_check()
            after = backend_counts()
            if any(after[key] != before[key] for key in ("accounts", "jobs", "active_lookups")) \
                    or protected_files() != protected \
                    or PROFILE.stat().st_ino != profile_inode:
                raise RuntimeError("Protected state changed")
            require_idle()
            record.update(upgraded=True, checks=checks, protected_state_preserved=True)
    except BaseException as exc:
        error = type(exc).__name__
        if changed:
            systemctl("stop", "chaoxing-backend", "webai-bridge")
            for target, (saved, _, mode) in targets.items():
                replace_file(saved, target, mode)
            systemctl("start", "webai-bridge", "chaoxing-backend")
            wait_ready()
            record["rolled_back"] = True
    finally:
        restored, failed = finish_jobs(record, token, restore_jobs, resume_jobs=resume_jobs)
        record["error_type"] = error
        journal_write(journal, record)
        print(json.dumps({
            "upgraded": record["upgraded"], "restored_jobs": len(restored),
            "jobs_kept_paused": record["jobs_kept_paused"],
            "restore_failed": len(failed), "error_type": error, "backup": str(backup),
        }), flush=True)
    if error or failed:
        raise RuntimeError("AI upgrade did not finish cleanly; inspect the private journal")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("pack")
    build.add_argument("--source", type=Path, required=True)
    build.add_argument("--output", type=Path, required=True)
    deploy = commands.add_parser("apply")
    deploy.add_argument("--release", type=Path, required=True)
    deploy.add_argument("--backup", type=Path, required=True)
    deploy.add_argument("--resume-jobs", action="store_true",
                        help="Explicitly resume after successful checks, unless a pause hold exists")
    commands.add_parser("check")
    args = parser.parse_args()
    if args.command == "pack":
        pack(args.source, args.output)
    elif args.command == "apply":
        apply(args.release, args.backup, resume_jobs=args.resume_jobs)
    else:
        synthetic_check()


if __name__ == "__main__":
    main()
