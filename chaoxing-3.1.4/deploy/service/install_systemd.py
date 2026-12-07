"""Install an initial service into dedicated paths; never replace an existing state."""

import argparse
import os
from pathlib import Path
import pwd
import shutil
import subprocess


def run(*args):
    subprocess.run(args, check=True)


def install(source, python, index):
    if os.geteuid() != 0:
        raise PermissionError("The initial systemd installation requires root")
    source = source.resolve(strict=True)
    python = python.resolve(strict=True)
    target = Path("/opt/chaoxing")
    unit = Path("/etc/systemd/system/chaoxing-backend.service")
    state = Path("/var/lib/chaoxing-backend")
    config = Path("/etc/chaoxing")
    if any(path.exists() or path.is_symlink() for path in (target, unit, state)):
        raise FileExistsError("An installation or state already exists; it was not overwritten")
    if not all((source / name).is_file() for name in ("main.py", "requirements-service.txt")):
        raise ValueError("Invalid release directory")
    if any(path.is_symlink() for path in source.rglob("*")):
        raise ValueError("Release source cannot contain symbolic links")
    run(str(python), "-c", "import sys; assert sys.version_info >= (3,13), 'Python 3.13+ required'")
    try:
        pwd.getpwnam("chaoxing")
    except KeyError:
        run(
            "useradd", "--system", "--user-group", "--home-dir", str(state),
            "--no-create-home", "--shell", "/usr/sbin/nologin", "chaoxing",
        )
    identity = pwd.getpwnam("chaoxing")
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.log"))
    for path in target.rglob("*"):
        path.chmod(0o755 if path.is_dir() else 0o644)
    target.chmod(0o755)
    state.mkdir(mode=0o700)
    os.chown(state, identity.pw_uid, identity.pw_gid)
    config.mkdir(mode=0o700, exist_ok=True)
    config.chmod(0o700)
    run(str(python), "-m", "venv", str(target / ".venv"))
    run(
        str(target / ".venv/bin/python"), "-m", "pip", "install",
        "--disable-pip-version-check", "--index-url", index, "--timeout", "30", "--retries", "2",
        "-r", str(target / "requirements-service.txt"),
    )
    with (target / "installed-requirements.txt").open("x", encoding="utf-8") as stream:
        subprocess.run([str(target / ".venv/bin/python"), "-m", "pip", "freeze"], stdout=stream, check=True)
    shutil.copyfile(target / "deploy/service/chaoxing-backend.service", unit)
    unit.chmod(0o644)
    run("systemd-analyze", "verify", str(unit))
    print("Installation complete. Configure /etc/chaoxing/backend.env before enabling the service.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--index", default="https://pypi.org/simple")
    options = parser.parse_args()
    install(options.source, options.python, options.index)


if __name__ == "__main__":
    main()
