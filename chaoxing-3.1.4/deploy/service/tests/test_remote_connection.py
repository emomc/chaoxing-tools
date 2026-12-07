from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import socket
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


SPEC = importlib.util.spec_from_file_location(
    "remote_connection", Path(__file__).resolve().parents[1] / "remote_connection.py"
)
remote = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(remote)


class ConnectionTests(unittest.TestCase):
    def options(self, state):
        return SimpleNamespace(
            host="example.invalid", port=10042, username="root", state=Path(state),
            local_port=13100, backend_port=3100, ai_local_port=3001,
            ai_remote_port=13001, ui_local_port=3313, ui_remote_port=3312,
        )

    def test_ssh_requires_known_host_and_disables_agent_and_key_fallback(self):
        client = Mock()
        with patch.object(remote.paramiko, "SSHClient", return_value=client):
            remote.connect(self.options("."), "test-password")
        self.assertIsInstance(
            client.set_missing_host_key_policy.call_args.args[0], remote.paramiko.RejectPolicy
        )
        self.assertFalse(client.connect.call_args.kwargs["allow_agent"])
        self.assertFalse(client.connect.call_args.kwargs["look_for_keys"])
        client.get_transport.return_value.set_keepalive.assert_called_once_with(20)

    def test_socket_copy_is_bidirectional_and_closes_after_eof(self):
        left, first = socket.socketpair()
        second, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        left.settimeout(2)
        right.settimeout(2)
        worker = threading.Thread(target=remote.copy_stream, args=(first, second), daemon=True)
        worker.start()
        left.sendall(b"request")
        self.assertEqual(right.recv(7), b"request")
        right.sendall(b"response")
        self.assertEqual(left.recv(8), b"response")
        left.shutdown(socket.SHUT_WR)
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(right.recv(1), b"")

    def test_background_password_is_only_sent_through_stdin(self):
        with tempfile.TemporaryDirectory() as folder:
            child = Mock(pid=12345)
            probe = Mock()
            probe.__enter__ = Mock(return_value=probe)
            probe.__exit__ = Mock(return_value=False)
            probe.connect_ex.return_value = 1
            output = io.StringIO()
            with patch.object(remote.socket, "socket", return_value=probe), \
                    patch.object(remote.subprocess, "Popen", return_value=child) as spawn, \
                    redirect_stdout(output):
                remote.background_tunnel(self.options(folder), "private-test-password")
            arguments = spawn.call_args.args[0]
            self.assertNotIn("private-test-password", " ".join(arguments))
            self.assertNotIn("private-test-password", output.getvalue())
            self.assertIn("--ui-local-port", arguments)
            bootstrap = child.stdin.write.call_args.args[0]
            self.assertEqual(json.loads(bootstrap)["password"], "private-test-password")
            self.assertEqual((Path(folder) / "tunnel.pid").read_text().strip(), "12345")
            self.assertEqual((Path(folder) / "tunnel.log").read_bytes(), b"")

    def test_busy_local_port_never_starts_or_stops_a_process(self):
        with tempfile.TemporaryDirectory() as folder:
            probe = Mock()
            probe.__enter__ = Mock(return_value=probe)
            probe.__exit__ = Mock(return_value=False)
            probe.connect_ex.return_value = 0
            with patch.object(remote.socket, "socket", return_value=probe), \
                    patch.object(remote.subprocess, "Popen") as spawn:
                with self.assertRaises(RuntimeError):
                    remote.background_tunnel(self.options(folder), "private-test-password")
            spawn.assert_not_called()

    def test_invalid_password_does_not_retry_forever(self):
        with tempfile.TemporaryDirectory() as folder:
            server = Mock()
            server.__enter__ = Mock(return_value=server)
            server.__exit__ = Mock(return_value=False)
            output = io.StringIO()
            with patch.object(remote, "ForwardServer", return_value=server), \
                    patch.object(remote, "connect", side_effect=remote.paramiko.AuthenticationException), \
                    patch.object(remote.time, "sleep") as sleep, redirect_stdout(output):
                remote.run_tunnel(self.options(folder), "private-test-password")
            sleep.assert_not_called()
            self.assertNotIn("private-test-password", output.getvalue())
            self.assertEqual(server.shutdown.call_count, 2)


if __name__ == "__main__":
    unittest.main()
