"""Password-authenticated deployment console and private SSH port forwards."""

import argparse
from contextlib import ExitStack
from getpass import getpass
import json
import logging
import os
from pathlib import Path
import select
import socket
import socketserver
import subprocess
import sys
import threading
import time

import paramiko


def connect(options, password):
    client = paramiko.SSHClient()
    client.load_host_keys(str(Path.home() / ".ssh" / "known_hosts"))
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    client.connect(
        options.host, port=options.port, username=options.username, password=password,
        allow_agent=False, look_for_keys=False, timeout=15, auth_timeout=20,
        banner_timeout=15, compress=True,
    )
    client.get_transport().set_keepalive(20)
    return client


def copy_stream(channel, connection):
    try:
        while True:
            readable, _, _ = select.select([channel, connection], [], [], 15)
            for source in readable:
                data = source.recv(65536)
                if not data:
                    return
                target = connection if source is channel else channel
                target.sendall(data)
    except (OSError, EOFError, paramiko.SSHException):
        pass
    finally:
        channel.close()
        connection.close()


class ForwardServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, remote_port):
        self.transport = None
        self.remote_port = remote_port
        super().__init__(address, ForwardHandler)


class ForwardHandler(socketserver.BaseRequestHandler):
    def handle(self):
        transport = self.server.transport
        if transport is None or not transport.is_active():
            return
        try:
            channel = transport.open_channel(
                "direct-tcpip", ("127.0.0.1", self.server.remote_port),
                self.request.getpeername(), timeout=10,
            )
            if channel is not None:
                copy_stream(channel, self.request)
        except (OSError, EOFError, paramiko.SSHException):
            return


def run_tunnel(options, password):
    def reverse(channel, _origin, _server):
        try:
            connection = socket.create_connection(("127.0.0.1", options.ai_local_port), timeout=10)
        except OSError:
            channel.close()
            return
        connection.settimeout(None)
        threading.Thread(target=copy_stream, args=(channel, connection), daemon=True).start()

    state = Path(options.state)
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with ExitStack() as stack:
        servers = [
            stack.enter_context(ForwardServer(("127.0.0.1", local), remote))
            for local, remote in (
                (options.local_port, options.backend_port),
                (options.ui_local_port, options.ui_remote_port),
            )
        ]
        for server in servers:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            while True:
                client = None
                try:
                    client = connect(options, password)
                    transport = client.get_transport()
                    transport.request_port_forward("127.0.0.1", options.ai_remote_port, reverse)
                    for server in servers:
                        server.transport = transport
                    print(
                        f"SSH tunnel ready: API 127.0.0.1:{options.local_port}; "
                        f"UI 127.0.0.1:{options.ui_local_port}; AI reverse forward enabled.",
                        flush=True,
                    )
                    while transport.is_active():
                        time.sleep(1)
                except KeyboardInterrupt:
                    return
                except (paramiko.AuthenticationException, paramiko.BadHostKeyException):
                    print("SSH authentication or host verification failed; reconnect was stopped.", flush=True)
                    return
                except Exception as exc:
                    # Never log exception payloads: they can include connection details.
                    print(f"SSH connection unavailable ({type(exc).__name__}); retrying in 5s.", flush=True)
                finally:
                    for server in servers:
                        server.transport = None
                    if client is not None:
                        client.close()
                time.sleep(5)
        finally:
            for server in servers:
                server.shutdown()


def background_tunnel(options, password):
    state = Path(options.state)
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    for port in (options.local_port, options.ui_local_port):
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                raise RuntimeError("A local tunnel port is already in use; no process was stopped")
    arguments = [
        sys.executable, str(Path(__file__).resolve()), "--worker",
        "--host", options.host, "--port", str(options.port), "--username", options.username,
        "--state", str(state), "--local-port", str(options.local_port),
        "--backend-port", str(options.backend_port), "--ai-local-port", str(options.ai_local_port),
        "--ai-remote-port", str(options.ai_remote_port),
        "--ui-local-port", str(options.ui_local_port), "--ui-remote-port", str(options.ui_remote_port),
    ]
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with (state / "tunnel.log").open("ab") as log:
        child = subprocess.Popen(
            arguments, stdin=subprocess.PIPE, stdout=log, stderr=log,
            creationflags=flags, start_new_session=os.name != "nt",
        )
        child.stdin.write((json.dumps({"password": password}) + "\n").encode("utf-8"))
        child.stdin.close()
    (state / "tunnel.pid").write_text(str(child.pid) + "\n", encoding="ascii")
    print(json.dumps({"tunnel_pid": child.pid, "local_api_port": options.local_port}), flush=True)


def run_remote(client, command):
    _, stdout, stderr = client.exec_command(command, get_pty=False)
    channel = stdout.channel
    while not channel.exit_status_ready() or channel.recv_ready() or channel.recv_stderr_ready():
        if channel.recv_ready():
            sys.stdout.write(channel.recv(65536).decode("utf-8", errors="replace"))
            sys.stdout.flush()
        if channel.recv_stderr_ready():
            sys.stderr.write(channel.recv_stderr(65536).decode("utf-8", errors="replace"))
            sys.stderr.flush()
        time.sleep(0.05)
    print(f"\nREMOTE_EXIT={channel.recv_exit_status()}", flush=True)


def console(options, password):
    client = connect(options, password)
    print("SSH authenticated. JSON actions: run, upload, download, configure_ai, tunnel, exit.", flush=True)
    try:
        while True:
            try:
                request = json.loads(input("remote> "))
                action = request["action"]
                if action == "exit":
                    return
                if action == "run":
                    run_remote(client, request["command"])
                elif action in {"upload", "download"}:
                    with client.open_sftp() as sftp:
                        if action == "upload":
                            sftp.put(request["local"], request["remote"])
                        else:
                            sftp.get(request["remote"], request["local"])
                    print(f"{action} complete; file contents not displayed.", flush=True)
                elif action == "configure_ai":
                    import yaml
                    bridge = yaml.safe_load(Path(request["config"]).read_text(encoding="utf-8"))
                    token = bridge["server"]["auth"]
                    if not isinstance(token, str) or not token.isascii() or not 10 <= len(token) <= 512 \
                            or any(not 33 <= ord(char) <= 126 for char in token):
                        raise ValueError("Invalid bridge token")
                    with client.open_sftp() as sftp:
                        path = "/etc/chaoxing/backend.env"
                        content = (
                            f"WEBAI_API_KEY={json.dumps(token)}\n"
                            f"CHAOXING_AI_ENDPOINT=http://127.0.0.1:{options.ai_remote_port}/v1\n"
                            "CHAOXING_MAX_WORKERS=30\nCHAOXING_AI_WORKERS=1\n"
                            "CHAOXING_AI_WAIT_TIMEOUT=3600\n"
                        )
                        with sftp.file(path, "wx") as stream:
                            sftp.chmod(path, 0o600)
                            stream.write(content.encode("ascii"))
                    print("AI environment created privately; no operator accounts were copied.", flush=True)
                elif action == "tunnel":
                    background_tunnel(options, password)
                else:
                    raise ValueError("Unknown action")
            except EOFError:
                return
            except Exception as exc:
                print(f"ACTION_FAILED={type(exc).__name__}", flush=True)
    finally:
        client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, default=22)
    parser.add_argument("--username", default="root")
    parser.add_argument("--state", type=Path, default=Path(__file__).resolve().parents[3] / ".remote-deploy")
    parser.add_argument("--local-port", type=int, default=13100)
    parser.add_argument("--backend-port", type=int, default=3100)
    parser.add_argument("--ai-local-port", type=int, default=3001)
    parser.add_argument("--ai-remote-port", type=int, default=13001)
    parser.add_argument("--ui-local-port", type=int, default=3313)
    parser.add_argument("--ui-remote-port", type=int, default=3312)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--console", action="store_true")
    modes.add_argument("--background", action="store_true")
    modes.add_argument("--worker", action="store_true")
    options = parser.parse_args()
    logging.getLogger("paramiko").setLevel(logging.CRITICAL)
    password = json.loads(sys.stdin.buffer.readline(4097))["password"] if options.worker else getpass("SSH password: ")
    if options.console:
        console(options, password)
    elif options.background:
        background_tunnel(options, password)
    else:
        run_tunnel(options, password)


if __name__ == "__main__":
    main()
