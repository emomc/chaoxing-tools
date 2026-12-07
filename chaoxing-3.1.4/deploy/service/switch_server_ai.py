"""Switch an idle backend to the existing independent server AI, with rollback."""

import argparse
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

from upgrade_database import (
    backend_counts, checked_target, replace_file, request, require_idle, service_pid, systemctl,
)

ENV = Path("/etc/chaoxing/server-ai.env")
DROPIN = Path("/etc/systemd/system/chaoxing-backend.service.d/40-server-ai.conf")
ENDPOINT = "http://127.0.0.1:3000/v1"
MODEL = "deepseek-search"
AI_TOKEN = Path("/var/lib/webai-bridge/operator-token")
BACKEND_TOKEN = Path("/var/lib/chaoxing-backend/api-token")


def environment_text(token):
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,512}", token):
        raise ValueError("Invalid independent AI token")
    return (
        f"CHAOXING_AI_ENDPOINT={ENDPOINT}\n"
        f"CHAOXING_AI_MODEL={MODEL}\n"
        f"WEBAI_API_KEY={token}\n"
    )


def backend_health():
    return request(3100, "/v1/health", BACKEND_TOKEN.read_text().strip())


def wait_backend():
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        try:
            health = backend_health()
            if health.get("status") == "ok":
                return health
        except (OSError, ValueError):
            pass
        time.sleep(1)
    raise RuntimeError("Backend did not become healthy")


def effective_environment():
    pid = service_pid("chaoxing-backend")
    raw = Path(f"/proc/{pid}/environ").read_bytes()
    return dict(item.decode("utf-8").split("=", 1) for item in raw.split(b"\0") if item)


def verify_service_pids(ai_pid, console_pid):
    if service_pid("webai-bridge") != ai_pid:
        raise RuntimeError("Independent AI restarted during the switch")
    systemctl("is-active", "xingguang-remote")
    # The console requires the backend, so systemd may restart it with its dependency.
    return service_pid("xingguang-remote") != console_pid


def test_reply(environment, token):
    if environment.get("CHAOXING_AI_ENDPOINT") != ENDPOINT \
            or environment.get("CHAOXING_AI_MODEL") != MODEL \
            or not hmac.compare_digest(environment.get("WEBAI_API_KEY", ""), token):
        raise RuntimeError("Running backend did not load the independent AI connection")
    sys.path.insert(0, "/opt/chaoxing")
    from api.webai_client import WebAIClient, validated_completion

    name = "CHAOXING_AI_SWITCH_TEST_KEY"
    previous = os.environ.get(name)
    os.environ[name] = environment["WEBAI_API_KEY"]
    client = None
    started = time.monotonic()
    try:
        client = WebAIClient({
            "webai_endpoint": environment["CHAOXING_AI_ENDPOINT"],
            "webai_model": environment["CHAOXING_AI_MODEL"],
            "webai_key_env": name, "webai_timeout": "120", "webai_stream": "true",
        })
        answer = validated_completion(client, {
            "title": "Connection self-test: 1 + 1 = ?", "type": "single",
            "options": ["A. 1", "B. 2", "C. 3"], "has_images": False,
        }, attempts=1)
        if answer != ["B. 2"]:
            raise RuntimeError("AI self-test answer did not match")
        return {"answer": answer, "seconds": round(time.monotonic() - started, 1),
                "course_changed": False}
    finally:
        if client is not None:
            client.close()
        if previous is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = previous


def switch(backup):
    if os.name != "posix" or os.geteuid() != 0:
        raise PermissionError("Run as root on the existing Linux server")
    backup = Path(backup).absolute()
    parent = Path("/root/chaoxing-upgrades")
    if backup == parent or not backup.is_relative_to(parent) or backup.resolve() != backup:
        raise ValueError("Choose a new backup inside /root/chaoxing-upgrades")
    if backup.exists() or backup.is_symlink():
        raise FileExistsError("Backup directory already exists")
    for target in (ENV, DROPIN):
        checked_target(target)
    before = require_idle()
    ai_pid = service_pid("webai-bridge")
    console_pid = service_pid("xingguang-remote")
    token = AI_TOKEN.read_text().strip()
    content = environment_text(token)
    ai_status = request(3000, "/admin/status", token)
    if ai_status.get("safeMode", {}).get("enabled"):
        raise RuntimeError("Independent AI is in safe mode")
    models = request(3000, "/v1/models", token)
    if MODEL not in {item.get("id") for item in models.get("data", [])}:
        raise RuntimeError("Independent AI does not provide the configured model")

    backup.mkdir(mode=0o700)
    originals = {}
    for name, target in (("server-ai.env.previous", ENV), ("40-server-ai.conf.previous", DROPIN)):
        originals[target] = backup / name if target.exists() else None
        if originals[target]:
            shutil.copy2(target, originals[target])
            originals[target].chmod(0o600)
    shutil.copy2("/etc/chaoxing/backend.env", backup / "backend.env.previous")
    (backup / "backend.env.previous").chmod(0o600)
    require_idle()
    changed = False
    try:
        with tempfile.TemporaryDirectory(prefix="server-ai-switch-") as folder:
            source = Path(folder) / "config"
            source.write_text(content, encoding="ascii")
            changed = True
            replace_file(source, ENV, 0o600)
            source.write_text(f"[Service]\nEnvironmentFile={ENV}\n", encoding="ascii")
            replace_file(source, DROPIN, 0o644)
        systemctl("daemon-reload")
        systemctl("restart", "chaoxing-backend")
        health = wait_backend()
        if backend_counts() != before:
            raise RuntimeError("Account or task counts changed during the switch")
        reply = test_reply(effective_environment(), token)
        console_restarted = verify_service_pids(ai_pid, console_pid)
        result = {
            "switched": True, "endpoint": ENDPOINT, "model": MODEL, "self_test": reply,
            "backend_status": health["status"], "counts": before, "backup": str(backup),
            "independent_ai_restarted": False, "console_restarted": console_restarted,
        }
        result_path = backup / "result.json"
        with result_path.open("x", encoding="ascii") as stream:
            result_path.chmod(0o600)
            json.dump(result, stream, indent=2)
        return result
    except Exception:
        if changed:
            for target, original in originals.items():
                if original is None:
                    checked_target(target).unlink(missing_ok=True)
                else:
                    replace_file(original, target, 0o600 if target == ENV else 0o644)
            systemctl("daemon-reload")
            systemctl("restart", "chaoxing-backend")
            wait_backend()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", required=True)
    parser.add_argument("--backup", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(switch(args.backup), indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"switched": False, "error_type": type(exc).__name__,
                          "message": str(exc)[:240] if type(exc) in (RuntimeError, ValueError) else
                          "Switch failed; check the private backup and service status."}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
