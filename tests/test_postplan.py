"""Write the Postplan credentials file without OpenBao or the Postplan service."""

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
SCRIPT = REPO / "run_after_postplan-credentials.sh"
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
    """Answers GET /api/me for the bearer token the test planted."""

    def do_GET(self):
        self.server.requests.append({"path": self.path, "authorization": self.headers.get("Authorization")})
        expected = getattr(self.server, "expected", None)
        if self.path == "/api/me" and self.headers.get("Authorization") == f"Bearer {expected}":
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
        self.home = self.root / "home"
        self.home.mkdir()
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("BAO_", "VAULT_", "POSTPLAN_"))}
        self.env.update(
            PATH=str(self.root) + os.pathsep + os.environ["PATH"],
            POSTPLAN_TEST_CALLS=str(self.log),
            HOME=str(self.home),
        )

    def run_script(self, fields=None, deny=False):
        self.log.write_text("")
        settings = {}
        if fields is not None:
            settings["POSTPLAN_TEST_FIELDS"] = json.dumps(fields)
        if deny:
            settings["POSTPLAN_TEST_DENY"] = "1"
        return subprocess.run(
            ["bash", str(SCRIPT)],
            env={**self.env, **settings},
            text=True,
            capture_output=True,
            timeout=30,
        )

    def credentials(self):
        return self.home / ".postplan/credentials.json"

    def test_writes_the_api_key_and_leaves_drafts_alone(self):
        drafts = self.home / ".postplan/drafts"
        drafts.mkdir(parents=True)
        os.chmod(drafts.parent, 0o755)
        sentinel = drafts / "keep.txt"
        sentinel.write_text("keep\n")
        result = self.run_script({"api_key": SYNTHETIC_KEY, "other": "ignored"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        target = self.credentials()
        self.assertEqual(json.loads(target.read_text()), {"apiKey": SYNTHETIC_KEY})
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(target.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(sentinel.read_text(), "keep\n")
        self.assertEqual(
            [json.loads(line) for line in self.log.read_text().splitlines()],
            [["kv", "get", "-format=json", "kv/workspace/postplan"]],
        )
        again = self.run_script({"api_key": SYNTHETIC_KEY})
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(target.read_text()), {"apiKey": SYNTHETIC_KEY})

    def test_a_matching_file_is_forced_back_to_mode_0600(self):
        first = self.run_script({"api_key": "synthetic-key"})
        self.assertEqual(first.returncode, 0, first.stderr)
        target = self.credentials()
        os.chmod(target, 0o644)
        os.chmod(target.parent, 0o755)
        again = self.run_script({"api_key": "synthetic-key"})
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(again.stdout, "")
        self.assertNotIn("synthetic-key", again.stderr)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(target.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(json.loads(target.read_text()), {"apiKey": "synthetic-key"})

    def test_replaces_a_key_postplan_wrote_without_a_prompt(self):
        target = self.credentials()
        target.parent.mkdir()
        target.write_text('{"apiKey":"from-auth-set","updatedAt":"then"}\n')
        result = self.run_script({"api_key": "from-vault"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(json.loads(target.read_text()), {"apiKey": "from-vault"})

    def test_a_failed_read_does_not_replace_an_existing_credentials_file(self):
        target = self.credentials()
        target.parent.mkdir()
        original = '{"apiKey":"leave-me"}\n'
        target.write_text(original)
        cases = (
            {"fields": {}},
            {"fields": {"api_key": ""}},
            {"fields": {"api_key": 12345}},
            {"fields": {"api_key": None}},
            {"deny": True},
        )
        for case in cases:
            with self.subTest(case=case):
                result = self.run_script(fields=case.get("fields"), deny=case.get("deny", False))
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertEqual(target.read_text(), original)
                self.assertIn("kv/workspace/postplan", result.stderr)
                self.assertIn("docs/postplan.md", result.stderr)
                self.assertNotIn("12345", result.stderr)
                self.assertNotIn("leave-me", result.stderr)

    def chezmoi(self, *args, fields=None):
        source = self.root / "source"
        source.mkdir(exist_ok=True)
        script = source / "run_after_postplan-credentials.sh"
        if not script.exists():
            shutil.copy(SCRIPT, script)
            script.chmod(0o755)
        config = self.root / "chezmoi.yaml"
        config.write_text("umask: 0o022\n")
        if fields is not None:
            self.env["POSTPLAN_TEST_FIELDS"] = json.dumps(fields)
        return subprocess.run(
            [
                "chezmoi",
                "--config", str(config),
                "--source", str(source),
                "--destination", str(self.home),
                "--persistent-state", str(self.root / "state.boltdb"),
                "--cache", str(self.root / "cache"),
                "--no-tty",
                "--no-pager",
                *args,
            ],
            env=self.env,
            text=True,
            capture_output=True,
            timeout=30,
        )

    @unittest.skipUnless(shutil.which("chezmoi"), "chezmoi is not installed")
    def test_unattended_apply_replaces_the_file_and_previews_omit_the_key(self):
        target = self.credentials()
        target.parent.mkdir()
        target.write_text('{"apiKey":"from-auth-set"}\n')
        preview = self.chezmoi("apply", "--dry-run", "--verbose", fields={"api_key": SYNTHETIC_KEY})
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertNotIn(SYNTHETIC_KEY, preview.stdout)
        self.assertNotIn(SYNTHETIC_KEY, preview.stderr)
        self.assertEqual(target.read_text(), '{"apiKey":"from-auth-set"}\n')
        self.assertEqual(self.log.read_text(), "")
        diff = self.chezmoi("diff", fields={"api_key": SYNTHETIC_KEY})
        self.assertEqual(diff.returncode, 0, diff.stderr)
        self.assertNotIn(SYNTHETIC_KEY, diff.stdout)
        self.assertNotIn(SYNTHETIC_KEY, diff.stderr)
        self.assertEqual(self.log.read_text(), "")
        apply = self.chezmoi(
            "apply",
            "--source-path",
            str(self.root / "source/run_after_postplan-credentials.sh"),
            fields={"api_key": SYNTHETIC_KEY},
        )
        self.assertEqual(apply.returncode, 0, apply.stderr)
        self.assertNotIn(SYNTHETIC_KEY, apply.stdout)
        self.assertNotIn(SYNTHETIC_KEY, apply.stderr)
        self.assertEqual(json.loads(target.read_text()), {"apiKey": SYNTHETIC_KEY})

    @unittest.skipUnless(shutil.which("postplan"), "postplan is not installed")
    def test_whoami_uses_the_file_unless_the_environment_overrides_it(self):
        result = self.run_script({"api_key": "synthetic-key"})
        self.assertEqual(result.returncode, 0, result.stderr)
        server = ThreadingHTTPServer(("127.0.0.1", 0), MeHandler)
        server.requests = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop_server():
            server.shutdown()
            server.server_close()

        self.addCleanup(stop_server)
        port = server.server_address[1]
        url = f"http://127.0.0.1:{port}"

        def whoami(extra):
            server.requests.clear()
            return subprocess.run(
                ["postplan", "whoami"],
                env={**self.env, "HOME": str(self.home), "POSTPLAN_API_URL": url, **extra},
                text=True,
                capture_output=True,
                timeout=30,
            )

        server.expected = "synthetic-key"
        from_file = whoami({})
        self.assertEqual(from_file.returncode, 0, from_file.stderr)
        self.assertIn("Account: Workspace (acc_test)", from_file.stdout)
        self.assertNotIn("synthetic-key", from_file.stdout)
        self.assertEqual(server.requests, [{"path": "/api/me", "authorization": "Bearer synthetic-key"}])

        server.expected = "from-environment"
        from_env = whoami({"POSTPLAN_API_KEY": "from-environment"})
        self.assertEqual(from_env.returncode, 0, from_env.stderr)
        self.assertNotIn("from-environment", from_env.stdout)
        self.assertEqual(server.requests, [{"path": "/api/me", "authorization": "Bearer from-environment"}])


if __name__ == "__main__":
    unittest.main()
