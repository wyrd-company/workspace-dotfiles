"""Render the Postplan credentials file without OpenBao or the Postplan service."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


REPO = Path(__file__).resolve().parents[1]
TEMPLATE = REPO / "private_dot_postplan/private_credentials.json.tmpl"
SYNTHETIC_KEY = 'syn"thetic\\key\n<postplan>'

MOCK_BAO = r'''#!/usr/bin/env python3
import json
import os
import sys

with open(os.environ["POSTPLAN_TEST_CALLS"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\n")
if os.environ.get("POSTPLAN_TEST_DENY"):
    print("permission denied", file=sys.stderr)
    sys.exit(2)
if len(sys.argv) < 2 or sys.argv[-1] != "kv/workspace/postplan":
    print("unexpected path", file=sys.stderr)
    sys.exit(2)
raw = os.environ.get("POSTPLAN_TEST_FIELDS", '{"api_key": "synthetic-key"}')
print(json.dumps({"data": {"data": json.loads(raw)}}))
'''


class MeHandler(BaseHTTPRequestHandler):
    """Answers GET /api/me when the bearer token is the synthetic key."""

    def do_GET(self):
        self.server.requests.append({"path": self.path, "authorization": self.headers.get("Authorization")})
        if self.path == "/api/me" and self.headers.get("Authorization") == "Bearer synthetic-key":
            body = json.dumps({
                "accountName": "Workspace",
                "accountId": "acc_test",
                "apiKeyName": "workspace",
                "apiKeyId": "key_test",
                "flags": [],
            }).encode()
            self.send_response(200)
        else:
            body = b'{"error":"no"}'
            self.send_response(401)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@unittest.skipUnless(shutil.which("chezmoi"), "chezmoi is not installed")
class PostplanCredentialsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="postplan-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        bao = self.root / "bao"
        bao.write_text(MOCK_BAO)
        bao.chmod(0o755)
        self.log = self.root / "calls"
        self.log.write_text("")
        config = self.root / "chezmoi.yaml"
        config.write_text("umask: 0o022\nvault:\n  command: bao\n")
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("BAO_", "VAULT_", "POSTPLAN_"))}
        self.env.update(PATH=str(self.root) + os.pathsep + os.environ["PATH"], POSTPLAN_TEST_CALLS=str(self.log), HOME=str(self.root))

    def render(self, fields=None, deny=False):
        self.log.write_text("")
        settings = {}
        if fields is not None:
            settings["POSTPLAN_TEST_FIELDS"] = json.dumps(fields)
        if deny:
            settings["POSTPLAN_TEST_DENY"] = "1"
        return subprocess.run(
            ["chezmoi", "--config", str(self.root / "chezmoi.yaml"), "--source", str(REPO), "execute-template"],
            input=TEMPLATE.read_text(),
            env={**self.env, **settings},
            text=True,
            capture_output=True,
            timeout=30,
        )

    def test_writes_the_api_key_as_postplan_credentials_json(self):
        result = self.render({"api_key": SYNTHETIC_KEY, "other": "ignored"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"apiKey": SYNTHETIC_KEY})
        self.assertTrue(result.stdout.endswith("\n"))
        self.assertEqual(
            [json.loads(line) for line in self.log.read_text().splitlines()],
            [["kv", "get", "-format=json", "kv/workspace/postplan"]],
        )

    def test_empty_or_non_string_key_fails_without_writing_a_value(self):
        for fields in ({}, {"api_key": ""}, {"api_key": 12345}, {"api_key": None}):
            with self.subTest(fields=fields):
                result = self.render(fields)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn("kv/workspace/postplan", result.stderr)
                self.assertIn("docs/postplan.md", result.stderr)
                self.assertNotIn("12345", result.stderr)

    def test_denied_read_fails_before_a_file_is_written(self):
        result = self.render(deny=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("permission denied", result.stderr)

    def test_apply_sets_private_modes_and_leaves_drafts_alone(self):
        self.env["POSTPLAN_TEST_FIELDS"] = json.dumps({"api_key": SYNTHETIC_KEY})
        destination = self.root / "home"
        drafts = destination / ".postplan/drafts"
        drafts.mkdir(parents=True)
        os.chmod(drafts.parent, 0o755)
        sentinel = drafts / "keep.txt"
        sentinel.write_text("keep\n")
        command = [
            "chezmoi",
            "--config", str(self.root / "chezmoi.yaml"),
            "--source", str(REPO),
            "--destination", str(destination),
            "--no-tty",
            "apply",
            "--force",
            str(destination / ".postplan"),
        ]
        target = destination / ".postplan/credentials.json"
        first = subprocess.run(command, env=self.env, text=True, capture_output=True, timeout=30)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(json.loads(target.read_text()), {"apiKey": SYNTHETIC_KEY})
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(target.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(sentinel.read_text(), "keep\n")
        second = subprocess.run(command, env=self.env, text=True, capture_output=True, timeout=30)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(json.loads(target.read_text()), {"apiKey": SYNTHETIC_KEY})

    def test_a_failed_read_does_not_replace_an_existing_credentials_file(self):
        destination = self.root / "home"
        target = destination / ".postplan/credentials.json"
        target.parent.mkdir(parents=True)
        original = '{"apiKey":"leave-me"}\n'
        target.write_text(original)
        command = [
            "chezmoi",
            "--config", str(self.root / "chezmoi.yaml"),
            "--source", str(REPO),
            "--destination", str(destination),
            "--no-tty",
            "apply",
            "--force",
            str(destination / ".postplan"),
        ]
        for settings in ({"POSTPLAN_TEST_FIELDS": json.dumps({"api_key": ""})}, {"POSTPLAN_TEST_DENY": "1"}):
            with self.subTest(settings=settings):
                result = subprocess.run(command, env={**self.env, **settings}, text=True, capture_output=True, timeout=30)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(target.read_text(), original)
                self.assertNotIn("leave-me", result.stdout)
                self.assertNotIn("leave-me", result.stderr)

    @unittest.skipUnless(shutil.which("postplan"), "postplan is not installed")
    def test_postplan_whoami_reads_the_rendered_file(self):
        result = self.render({"api_key": "synthetic-key"})
        self.assertEqual(result.returncode, 0, result.stderr)
        home = self.root / "home"
        path = home / ".postplan/credentials.json"
        path.parent.mkdir(parents=True, mode=0o700)
        path.write_text(result.stdout)
        path.chmod(0o600)
        server = ThreadingHTTPServer(("127.0.0.1", 0), MeHandler)
        server.requests = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop_server():
            server.shutdown()
            server.server_close()

        self.addCleanup(stop_server)
        port = server.server_address[1]
        whoami = subprocess.run(
            ["postplan", "whoami"],
            env={**self.env, "HOME": str(home), "POSTPLAN_API_URL": f"http://127.0.0.1:{port}"},
            text=True,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(whoami.returncode, 0, whoami.stderr)
        self.assertIn("Account: Workspace (acc_test)", whoami.stdout)
        self.assertEqual(server.requests, [{"path": "/api/me", "authorization": "Bearer synthetic-key"}])
        self.assertNotIn("synthetic-key", whoami.stdout)
        self.assertNotIn("synthetic-key", whoami.stderr)


if __name__ == "__main__":
    unittest.main()
