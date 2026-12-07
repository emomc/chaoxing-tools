"""Move existing private service state to an existing ext4 data volume; never format it."""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time
import uuid

from upgrade_database import (
    SERVICES, STATES, STOP_ORDER, digest, extract_release, protected_files,
    request, require_idle, systemctl, upgrade, wait_ready,
)
from upgrade_insights import ELIGIBLE, action, journal_write, restore_jobs


DATA = Path("/data")
FSTAB = Path("/etc/fstab")
BACKUPS = Path("/root/chaoxing-upgrades")
NAMES = ("backend", "console", "webai")
MARKER = "# Chaoxing private data volume"
DROPINS = {
    service: Path(f"/etc/systemd/system/{service}.service.d/60-data-volume.conf")
    for service in SERVICES
}
DATABASES = ((0, "service.sqlite3"), (1, "console.sqlite3"),
             (2, "state.sqlite3"), (2, "history/history.db"))


def run(*arguments):
    return subprocess.run(
        arguments, check=True, capture_output=True, text=True, timeout=180,
    ).stdout


def data_path(index):
    return DATA / "chaoxing" / NAMES[index]


def mount_unit(path):
    return run("systemd-escape", "--path", "--suffix=mount", str(path)).strip()


def checked_uuid(value):
    normalized = str(uuid.UUID(value))
    if value != normalized:
        raise ValueError("Use the exact lowercase filesystem UUID")
    return normalized


def fstab_content(original, volume_uuid):
    checked_uuid(volume_uuid)
    destinations = {str(DATA), *(str(state) for state in STATES)}
    for line in original.splitlines():
        fields = line.split()
        if fields and not fields[0].startswith("#") and len(fields) > 1 \
                and fields[1] in destinations:
            raise ValueError("A data or state mount is already configured")
    if MARKER in original:
        raise ValueError("A previous data migration is already configured")
    lines = [
        MARKER,
        f"UUID={volume_uuid} {DATA} ext4 "
        "defaults,noatime,nodev,nosuid,nofail,x-systemd.device-timeout=15s 0 2",
    ]
    for index, state in enumerate(STATES):
        lines.append(
            f"{data_path(index)} {state} none "
            f"bind,nofail,x-systemd.requires-mounts-for={DATA} 0 0"
        )
    return original.rstrip("\n") + "\n\n" + "\n".join(lines) + "\n"


def dropin_content(index):
    return (
        "[Unit]\n"
        f"RequiresMountsFor={data_path(index)} {STATES[index]}\n"
        "[Service]\n"
        f"ExecStartPre=/usr/bin/mountpoint --quiet {DATA}\n"
        f"ExecStartPre=/usr/bin/mountpoint --quiet {STATES[index]}\n"
    )


def regular_target(path):
    if path.is_symlink() or path.absolute() != path.resolve():
        raise ValueError("A migration path traverses a symbolic link")
    return path


def write_atomic(path, content, mode=0o644):
    regular_target(path)
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".data-volume-", delete=False) as stream:
        temporary = Path(stream.name)
        os.chmod(temporary, mode)
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def tree_snapshot(root):
    regular_target(root)
    records = {}
    pending = [root]
    while pending:
        path = pending.pop()
        info = path.lstat()
        metadata = [stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid]
        if stat.S_ISLNK(info.st_mode):
            value = ["link", os.readlink(path), *metadata]
        elif stat.S_ISREG(info.st_mode):
            value = ["file", info.st_size, digest(path), *metadata]
        elif stat.S_ISDIR(info.st_mode):
            value = ["directory", *metadata]
            pending.extend(path.iterdir())
        else:
            raise ValueError("Stop all services before copying special state files")
        records[path.relative_to(root).as_posix()] = value
    return records


def copy_state(source, target):
    regular_target(source)
    regular_target(target)
    if target.exists():
        raise FileExistsError("A migration destination already exists")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    run("cp", "-a", "--", str(source), str(target))
    if tree_snapshot(source) != tree_snapshot(target):
        raise RuntimeError("Copied state content, permissions, or ownership did not match")


def check_databases(paths):
    for index, filename in DATABASES:
        path = paths[index] / filename
        regular_target(path)
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
            raise RuntimeError("A private database has unexpected permissions")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise RuntimeError("A database integrity check failed")
            if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise RuntimeError("A database foreign key check failed")
        # A read-only WAL inspection can recreate shared-memory files after shutdown.
        for suffix in ("-shm", "-wal"):
            sidecar = Path(str(path) + suffix)
            if sidecar.exists():
                regular_target(sidecar)
                os.chown(sidecar, info.st_uid, info.st_gid)
                os.chmod(sidecar, 0o600)


def preflight(volume_uuid, backup, release=None):
    if os.name != "posix" or os.geteuid() != 0:
        raise PermissionError("Run on the existing Linux server as root")
    checked_uuid(volume_uuid)
    regular_target(backup)
    if backup == BACKUPS or not backup.is_relative_to(BACKUPS) or backup.exists():
        raise ValueError("Choose a new private backup inside /root/chaoxing-upgrades")
    for path in (DATA, *STATES, *DROPINS.values(), FSTAB):
        regular_target(path)
    if os.path.ismount(DATA) or any(os.path.ismount(state) for state in STATES):
        raise ValueError("This operation only accepts an unmounted data volume")
    if DATA.exists() and (not DATA.is_dir() or any(DATA.iterdir())):
        raise ValueError("The new data mountpoint must be empty")
    if any(path.exists() for path in DROPINS.values()):
        raise FileExistsError("Data volume service settings already exist")
    device = Path("/dev/disk/by-uuid") / volume_uuid
    info = device.stat()
    if not stat.S_ISBLK(info.st_mode) or info.st_rdev == Path("/").stat().st_dev:
        raise ValueError("Refusing to mount the system disk or a non-block device")
    filesystem = run("blkid", "-o", "value", "-s", "TYPE", str(device)).strip()
    if filesystem != "ext4":
        raise ValueError("An existing ext4 filesystem is required; no formatting is supported")
    mounts = json.loads(run("findmnt", "--json", "--output", "TARGET,SOURCE,UUID"))
    pending = list(mounts.get("filesystems", []))
    while pending:
        mount = pending.pop()
        pending.extend(mount.get("children", []))
        if mount.get("uuid") == volume_uuid:
            raise ValueError("The data filesystem is already mounted elsewhere")
    fstab_content(FSTAB.read_text(encoding="utf-8"), volume_uuid)
    for service in SERVICES:
        systemctl("is-active", service)
    if release is not None:
        with tempfile.TemporaryDirectory(prefix="data-release-check-") as directory:
            manifest = extract_release(release, Path(directory))
            if manifest.get("component") != "insights":
                raise ValueError("Only the scoped resource/UI release can accompany a migration")
    return info.st_rdev


def wait_private_services():
    token = (STATES[0] / "api-token").read_text().strip()
    ai_token = (STATES[2] / "operator-token").read_text().strip()
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        try:
            backend = request(3100, "/v1/health", token)
            ai = request(3000, "/admin/status", ai_token)
            request(3000, "/v1/models", ai_token)
            if backend.get("status") == "ok" and backend.get("ai_workers_alive", 0) > 0 \
                    and all(item.get("storage", {}).get("engine") == "sqlite" for item in (backend, ai)):
                return
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(2)
    raise RuntimeError("Backend or independent AI did not recover before the deadline")


def verify_mounts(device):
    if DATA.stat().st_dev != device or not os.path.ismount(DATA):
        raise RuntimeError("The data mount does not use the expected filesystem")
    for index, state in enumerate(STATES):
        if state.is_symlink() or not os.path.ismount(state) or state.stat().st_dev != device \
                or state.stat().st_ino != data_path(index).stat().st_ino:
            raise RuntimeError("A service state bind mount does not match the data volume")


def phase(backup, record, name):
    record["phase"] = name
    journal_write(backup / "migration.json", record)
    print(json.dumps({"maintenance": name}), flush=True)


def switch_storage(volume_uuid, device, backup, record):
    original_fstab = FSTAB.read_bytes()
    protected = protected_files()
    key = STATES[0] / "credentials.key"
    credential_digest = digest(key)
    mounted = committed = configured = stopped = False
    try:
        phase(backup, record, "mounting_existing_data_volume")
        DATA.mkdir(mode=0o755, exist_ok=True)
        run("mount", "-o", "rw,noatime,nodev,nosuid", "-U", volume_uuid, str(DATA))
        mounted = True
        if DATA.stat().st_dev != device:
            raise RuntimeError("The mounted filesystem did not match the selected data disk")
        if (DATA / "chaoxing").exists() or (DATA / "chaoxing").is_symlink():
            raise FileExistsError("The data disk already contains a chaoxing directory")
        needed = sum(int(run("du", "-sx", "--block-size=1", str(state)).split()[0]) for state in STATES)
        if shutil.disk_usage(DATA).free < needed + 1024 ** 3 \
                or shutil.disk_usage("/").free < needed + 1024 ** 3:
            raise RuntimeError("At least 1 GiB of spare space is required on both volumes")
        stopped = True
        phase(backup, record, "stopping_idle_services")
        for service in STOP_ORDER:
            systemctl("stop", service)
        check_databases(STATES)
        phase(backup, record, "backing_up_and_verifying_state_copies")
        (backup / "fstab.before").write_bytes(original_fstab)
        shutil.copytree("/etc/chaoxing", backup / "etc-chaoxing", symlinks=True)
        for index, state in enumerate(STATES):
            copy_state(state, backup / "state" / state.name)
            copy_state(state, data_path(index))
        os.sync()
        check_databases(tuple(data_path(index) for index in range(3)))
        if FSTAB.read_bytes() != original_fstab:
            raise RuntimeError("Mount configuration changed during maintenance; no settings were overwritten")
        phase(backup, record, "configuring_persistent_mounts")
        configured = True
        write_atomic(FSTAB, fstab_content(original_fstab.decode("utf-8"), volume_uuid).encode("utf-8"))
        for index, service in enumerate(SERVICES):
            write_atomic(DROPINS[service], dropin_content(index).encode("ascii"))
        systemctl("daemon-reload")
        run("findmnt", "--verify", "--tab-file", str(FSTAB))
        for state in STATES:
            systemctl("start", mount_unit(state))
        verify_mounts(device)
        if protected_files() != protected or digest(key) != credential_digest:
            raise RuntimeError("Private credentials or service configuration changed during copying")
        phase(backup, record, "verifying_backend_and_independent_ai")
        systemctl("start", "webai-bridge", "chaoxing-backend")
        wait_private_services()
        committed = True
        record["storage_committed"] = True
        journal_write(backup / "migration.json", record)
        systemctl("start", "xingguang-remote")
        wait_ready()
        record["data_root"] = str(DATA)
        record["state_paths"] = [str(data_path(index)) for index in range(3)]
        record["databases_checked"] = 4
        record["protected_files_unchanged"] = True
        phase(backup, record, "data_volume_committed")
    except BaseException:
        if committed:
            # Once the UI can accept writes, the data volume remains authoritative.
            record["rollback"] = "not_attempted_after_commit"
            raise
        phase(backup, record, "restoring_original_mounts")
        if stopped:
            for service in STOP_ORDER:
                systemctl("stop", service)
        for state in reversed(STATES):
            if os.path.ismount(state):
                systemctl("stop", mount_unit(state))
        if configured:
            write_atomic(FSTAB, original_fstab)
            for path in DROPINS.values():
                path.unlink(missing_ok=True)
            systemctl("daemon-reload")
        if mounted:
            run("umount", str(DATA))
        if stopped:
            systemctl("start", "webai-bridge", "chaoxing-backend", "xingguang-remote")
            wait_ready()
        record["rollback"] = "original_system_storage_restored"
        raise


def apply(volume_uuid, backup, release=None):
    backup = Path(backup).absolute()
    device = preflight(volume_uuid, backup, release)
    backup.mkdir(mode=0o700, parents=True)
    os.chmod(backup.parent, 0o700)
    token = (STATES[0] / "api-token").read_text().strip()
    jobs = request(3100, "/v1/jobs?limit=1000", token)["jobs"]
    record = {
        "version": 1, "volume_uuid": volume_uuid,
        "original_active": [job["id"] for job in jobs if job["status"] in ELIGIBLE],
        "pause_attempted": [], "storage_committed": False, "ui_upgraded": False,
    }
    journal = backup / "migration.json"
    journal_write(journal, record, create=True)
    error = None
    try:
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
            try:
                require_idle()
                break
            except RuntimeError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Services did not become idle; storage was not changed") from None
                time.sleep(2)
        switch_storage(volume_uuid, device, backup, record)
        if release is not None:
            upgrade(release, backup / "resource-ui-release")
            record["ui_upgraded"] = True
    except Exception as exc:
        error = type(exc).__name__
    finally:
        restored, failed = restore_jobs(record["pause_attempted"], token)
        record.update(restored=restored, restore_failed=failed, error_type=error)
        journal_write(journal, record)
        print(json.dumps({
            key: record.get(key) for key in (
                "storage_committed", "ui_upgraded", "data_root", "state_paths",
                "databases_checked", "protected_files_unchanged", "rollback", "error_type",
            )
        } | {"restored_jobs": len(restored), "restore_failed": len(failed),
             "backup": str(backup)}), flush=True)
    if error or failed:
        raise RuntimeError("Maintenance did not finish cleanly; inspect the private migration journal")
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uuid", required=True)
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--release", type=Path)
    options = parser.parse_args()
    if os.name != "posix":
        raise PermissionError("This command only runs on Linux")
    import fcntl

    with open("/run/lock/chaoxing-storage-migration.lock", "a+b") as lock:
        os.chmod(lock.name, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        apply(options.uuid, options.backup, options.release)


if __name__ == "__main__":
    main()
