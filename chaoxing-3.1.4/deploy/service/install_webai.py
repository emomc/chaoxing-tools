"""Install an independent browser bridge with fresh private Linux browser state."""

import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import tarfile
import zipfile


def run(*arguments, **kwargs):
    subprocess.run(arguments, check=True, **kwargs)


def extract_zip(archive, destination):
    destination = destination.resolve()
    with zipfile.ZipFile(archive) as package:
        for item in package.infolist():
            target = (destination / item.filename).resolve()
            target.relative_to(destination)
            if stat.S_ISLNK(item.external_attr >> 16):
                raise ValueError("Browser archive cannot contain symbolic links")
        package.extractall(destination)
        for item in package.infolist():
            mode = item.external_attr >> 16
            if stat.S_ISREG(mode) and mode & 0o111:
                (destination / item.filename).chmod(0o755)
    for name in ("camoufox", "camoufox-bin", "glxtest", "vaapitest", "plugin-container"):
        target = destination / name
        if target.is_file():
            target.chmod(0o755)


def private_file(path, content):
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(content)


def bridge_config(browser, token):
    return {
        "logLevel": "warn",
        "server": {
            "port": 3000, "auth": token,
            "keepalive": {"mode": "comment"}, "imageMarkdown": False,
        },
        "backend": {
            "pool": {
                "strategy": "least_busy", "failover": {"enabled": False, "maxRetries": 1},
                "waitTimeout": 180000,
                "instances": [{
                    "name": "server_study", "userDataMark": "server_study",
                    "workers": [{"name": "deepseek", "type": "deepseek_text"}],
                }],
            },
        },
        "queue": {"queueBuffer": 1, "imageLimit": 10},
        "browser": {
            "headless": False, "path": str(browser / "camoufox"),
            "geoip": False,
            "proxy": {"enable": False},
        },
    }


def install(options):
    import pwd

    if os.geteuid() != 0:
        raise PermissionError("Root is required for the initial installation")
    target = Path("/opt/webai")
    runtime = Path("/opt/webai-runtime")
    state = Path("/var/lib/webai-bridge")
    unit = Path("/etc/systemd/system/webai-bridge.service")
    for path in (target, runtime, state, unit):
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Refusing to overwrite {path}")
    source = options.source.resolve(strict=True)
    for name in ("node", "browser", "sqlite", "geodb", "unit"):
        artifact = getattr(options, name).resolve(strict=True)
        if not artifact.is_file():
            raise ValueError(f"Expected a regular file for {name}")
    if (source / "data").exists() or (source / "config.yaml").exists():
        raise ValueError("Source cannot contain existing configuration or browser state")
    for name in ("package.json", "package-lock.json", "supervisor.js"):
        if not (source / name).is_file():
            raise ValueError("Invalid WebAI source")
    if any(path.is_symlink() for path in source.rglob("*")):
        raise ValueError("Source cannot contain symbolic links")
    try:
        identity = pwd.getpwnam("webai")
    except KeyError:
        run(
            "useradd", "--system", "--user-group", "--home-dir", str(state),
            "--no-create-home", "--shell", "/usr/sbin/nologin", "webai",
        )
        identity = pwd.getpwnam("webai")
    runtime.mkdir(mode=0o755)
    with tarfile.open(options.node) as archive:
        archive.extractall(runtime, filter="data")
    candidates = list(runtime.glob("node-v22.*-linux-x64"))
    if len(candidates) != 1:
        raise ValueError("Expected one Node.js 22 runtime")
    (runtime / "node").symlink_to(candidates[0].name)
    node = runtime / "node/bin/node"
    npm = runtime / "node/lib/node_modules/npm/bin/npm-cli.js"
    run(str(node), "-e", "if(process.versions.modules!=='127')process.exit(1)")
    shutil.copytree(source, target)
    for path in target.rglob("*"):
        path.chmod(0o755 if path.is_dir() else 0o644)
    target.chmod(0o755)
    environment = os.environ.copy()
    environment["PATH"] = str(node.parent) + os.pathsep + environment["PATH"]
    environment["PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD"] = "1"
    run(
        str(node), str(npm), "ci", "--omit=dev", "--ignore-scripts",
        "--registry", options.registry, "--no-audit", "--no-fund",
        "--fetch-retries", "1", "--fetch-timeout", "45000",
        cwd=target, env=environment,
    )
    run(str(node), "scripts/postinstall.js", cwd=target, env=environment)
    sqlite = target / "node_modules/better-sqlite3"
    with tarfile.open(options.sqlite) as archive:
        archive.extractall(sqlite, filter="data")
    run(
        str(node), "--input-type=module", "-e",
        "import Database from 'better-sqlite3'; const db=new Database(':memory:');"
        "console.log('Native SQLite ready'); db.close();",
        cwd=target, env=environment,
    )
    browser = target / "camoufox"
    browser.mkdir(mode=0o755)
    extract_zip(options.browser, browser)
    if not (browser / "camoufox").is_file():
        raise ValueError("Browser archive does not contain the Linux executable")
    shutil.copyfile(options.geodb, browser / "GeoLite2-City.mmdb")
    (browser / "version.json").write_text(
        json.dumps({"version": "135.0", "release": "beta.24"}) + "\n", encoding="ascii"
    )
    state.mkdir(mode=0o700)
    os.chown(state, identity.pw_uid, identity.pw_gid)
    (target / "data").symlink_to(state)
    token = "sk-server-" + secrets.token_hex(32)
    config = bridge_config(browser, token)
    private_file(state / "config.yaml", json.dumps(config, indent=2) + "\n")
    private_file(state / "operator-token", token + "\n")
    for name in ("config.yaml", "operator-token"):
        os.chown(state / name, identity.pw_uid, identity.pw_gid)
    shutil.copyfile(options.unit, unit)
    unit.chmod(0o644)
    run("systemd-analyze", "verify", str(unit))
    print(json.dumps({
        "installed": True, "state": str(state), "listen": "127.0.0.1:3000",
        "browser_login": "manual_login_required", "backend_switched": False,
        "local_state_copied": False,
    }, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "node", "browser", "sqlite", "geodb", "unit"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--registry", default="https://registry.npmjs.org")
    install(parser.parse_args())


if __name__ == "__main__":
    main()
