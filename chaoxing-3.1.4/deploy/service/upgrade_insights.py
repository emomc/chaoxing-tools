"""Pause active jobs for scoped releases and restore only their prior run intent."""

import argparse
import json
import os
from pathlib import Path
import tempfile
import time
import urllib.request

from upgrade_database import extract_release, request, require_idle, upgrade


TOKEN = Path("/var/lib/chaoxing-backend/api-token")
ELIGIBLE = {"queued", "starting", "running", "retry_wait"}
HOLD_JOBS = Path("/root/chaoxing-upgrades/KEEP_JOBS_PAUSED")


def action(job_id, name, token):
    req = urllib.request.Request(
        f"http://127.0.0.1:3100/v1/jobs/{job_id}/{name}", data=b"{}", method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.load(response)


def journal_write(path, value, *, create=False):
    if create and (path.exists() or path.is_symlink()):
        raise FileExistsError("Maintenance journal already exists")
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".insights-", delete=False) as stream:
        temporary = Path(stream.name)
        os.chmod(temporary, 0o600)
        stream.write(json.dumps(value, indent=2).encode("ascii"))
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def restore_jobs(job_ids, token):
    restored, failed = [], []
    for job_id in job_ids:
        if HOLD_JOBS.exists():
            break
        try:
            job = request(3100, "/v1/jobs/" + job_id, token)
            if job["status"] == "paused":
                action(job_id, "resume", token)
                restored.append(job_id)
            elif job["status"] == "stopping":
                failed.append(job_id)
        except (OSError, ValueError, KeyError):
            failed.append(job_id)
    return restored, failed


def apply(release, backup):
    if os.name != "posix" or os.geteuid() != 0:
        raise PermissionError("Run on the existing Linux server as root")
    backup = Path(backup).absolute()
    root = Path("/root/chaoxing-upgrades")
    if backup == root or not backup.is_relative_to(root) or backup.resolve() != backup \
            or backup.exists():
        raise ValueError("Choose a new private backup inside /root/chaoxing-upgrades")
    with tempfile.TemporaryDirectory(prefix="insights-check-") as directory:
        manifest = extract_release(release, Path(directory))
        if manifest.get("component") not in {"insights", "accounts", "vision"}:
            raise ValueError("This command only accepts an insights, accounts, or vision release")
    root.mkdir(mode=0o700, exist_ok=True)
    token = TOKEN.read_text().strip()
    jobs = request(3100, "/v1/jobs?limit=1000", token)["jobs"]
    active = [job["id"] for job in jobs if job["status"] in ELIGIBLE]
    journal = Path(str(backup) + ".resume.json")
    record = {"original_active": active, "pause_attempted": [], "upgraded": False}
    journal_write(journal, record, create=True)
    error = None
    try:
        for job_id in active:
            current = request(3100, "/v1/jobs/" + job_id, token)
            if current["status"] in ELIGIBLE:
                record["pause_attempted"].append(job_id)
                journal_write(journal, record)
                action(job_id, "pause", token)
        print(json.dumps({"maintenance": "waiting_for_idle",
                          "temporarily_paused": len(record["pause_attempted"])}), flush=True)
        deadline = time.monotonic() + 360
        while True:
            try:
                require_idle()
                break
            except RuntimeError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("The server did not become idle; no code was changed") from None
                time.sleep(2)
        upgrade(release, backup)
        record["upgraded"] = True
    except Exception as exc:
        error = type(exc).__name__
    finally:
        restored, failed = restore_jobs(record["pause_attempted"], token)
        record.update(restored=restored, restore_failed=failed, error_type=error)
        journal_write(journal, record)
        print(json.dumps({"upgraded": record["upgraded"], "restored_jobs": len(restored),
                          "restore_failed": len(failed), "journal": str(journal),
                          "error_type": error}), flush=True)
    if error or record["restore_failed"]:
        raise RuntimeError("Maintenance did not finish cleanly; check its private journal")
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--backup", type=Path, required=True)
    options = parser.parse_args()
    apply(options.release, options.backup)


if __name__ == "__main__":
    main()
