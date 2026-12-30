"""Chart-only regression cases. No network, real processes or wall-clock sleeps."""
import ast
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

validator = Path(__file__).resolve().parents[1] / "openclaw/migration/validate.py"
tree = ast.parse(validator.read_text(encoding="utf-8"))
functions = [n for n in tree.body if isinstance(n, ast.FunctionDef)
             and n.name in {"ready", "await_discord"}]


class GatewayTest(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.live = Path("/qa/live")
        self.proc = Mock()
        self.proc.poll.return_value = None
        self.proc.wait.side_effect = self.wait
        self.http = MagicMock()
        self.http.return_value.__enter__.return_value.status = 200
        self.adapter = Mock(return_value=True)
        self.scope = dict(
            live=self.live, os=SimpleNamespace(environ={}),
            time=SimpleNamespace(monotonic=lambda: self.now, sleep=self.advance),
            subprocess=SimpleNamespace(Popen=Mock(return_value=self.proc), DEVNULL=-3,
                                       TimeoutExpired=subprocess.TimeoutExpired),
            urllib=SimpleNamespace(request=SimpleNamespace(urlopen=self.http)),
            discord_available=self.adapter,
            read_json=lambda p: {"channels": {"discord": {"enabled": True}}, "items": []},
        )
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(validator), "exec"), self.scope)
        self.ready = self.scope["ready"]

    def advance(self, seconds):
        self.now += seconds

    def wait(self, timeout=None):
        if timeout is not None and timeout < 15:
            raise subprocess.TimeoutExpired("gateway", timeout)
        self.advance(15)

    def test_slow_attachment_copy_and_hint_update(self):
        self.ready(Path("/qa/temporary"))
        self.advance(300 + 90)
        self.http.reset_mock()
        self.assertTrue(self.ready(self.live))
        self.http.assert_called_once()

    def test_slow_graceful_exit(self):
        self.assertTrue(self.ready(self.live))
        self.proc.kill.assert_not_called()
        self.assertEqual(self.now, 15)

    def test_discord_has_its_own_wait(self):
        self.http.side_effect = [OSError()] * 230 + [self.http.return_value]
        self.adapter.side_effect = lambda home: self.now >= 195
        self.assertTrue(self.ready(self.live))

    def test_unhealthy_gateway_still_times_out(self):
        self.http.side_effect = OSError()
        with self.assertRaises(TimeoutError):
            self.ready(self.live)
        self.assertEqual(self.now, 240 + 15)
        self.adapter.assert_not_called()

    def test_bootstrap_has_shorter_timeout(self):
        self.http.side_effect = OSError()
        with self.assertRaises(TimeoutError):
            self.ready(Path("/qa/temporary"))
        self.assertEqual(self.now, 120 + 15)
        self.adapter.assert_not_called()


if __name__ == "__main__":
    unittest.main()
