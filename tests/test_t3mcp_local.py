"""Exercise t3mcp-local pairing and stdio launch behavior in an isolated home."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
REQUIRED_SCOPES = [
    "orchestration:read",
    "orchestration:operate",
    "diagnostics:read",
    "terminal:read",
    "terminal:operate",
]


@unittest.skipUnless(shutil.which("chezmoi"), "chezmoi is not installed")
class T3McpLocalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="t3mcp-local-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.config = self.root / "chezmoi.yaml"
        self.config.write_text("safe: false\n")
        self.command = self.home / ".local/bin/t3mcp-local"
        self.log = self.root / "calls.jsonl"
        self.state = self.root / "t3c-state.json"
        self.env = {
            "HOME": str(self.home),
            "PATH": os.environ["PATH"],
            "T3CODE_PORT": "3773",
            "T3MCP_TEST_LOG": str(self.log),
            "T3MCP_TEST_STATE": str(self.state),
        }
        subprocess.run(
            [
                "chezmoi", "--source", str(REPO), "--destination", str(self.home),
                "--config", str(self.config),
                "--persistent-state", str(self.root / "state.boltdb"),
                "--cache", str(self.root / "cache"),
                "apply", "--parent-dirs", str(self.command),
            ],
            check=True,
            env=self.env,
            capture_output=True,
            timeout=10,
        )
        self.bin = self.home / ".local/bin"
        self._install_stubs()

    def _install_stubs(self):
        t3 = self.bin / "t3"
        t3.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "with open(os.environ['T3MCP_TEST_LOG'], 'a') as log:\n"
            "    print(json.dumps(['t3', *sys.argv[1:]]), file=log)\n"
            "print(json.dumps({'credential': 'pair-secret-token'}))\n"
        )
        t3.chmod(0o755)

        t3c = self.bin / "t3c"
        t3c.write_text(
            f"#!{sys.executable}\n"
            "import json, os, pathlib, sys\n"
            "args = sys.argv[1:]\n"
            "stdin_text = sys.stdin.read() if not sys.stdin.isatty() else ''\n"
            "cfg_dir = pathlib.Path(os.environ.get('T3C_CONFIG_HOME') or (pathlib.Path(os.environ['HOME']) / '.config/t3c'))\n"
            "cfg_path = cfg_dir / 'config.json'\n"
            "cfg_servers = sorted(json.loads(cfg_path.read_text()).get('servers', {}).keys()) if cfg_path.exists() else []\n"
            "creds_dir = cfg_dir / 'credentials'\n"
            "creds_ok = creds_dir.is_dir()\n"
            "with open(os.environ['T3MCP_TEST_LOG'], 'a') as log:\n"
            "    print(json.dumps(['t3c', *args, {'stdin': stdin_text, 'servers': cfg_servers, 'creds_ok': creds_ok, 't3_server_url': os.environ.get('T3_SERVER_URL'), 't3_token': os.environ.get('T3_TOKEN')}]), file=log)\n"
            "state_path = pathlib.Path(os.environ['T3MCP_TEST_STATE'])\n"
            "state = json.loads(state_path.read_text()) if state_path.exists() else {'profiles': []}\n"
            "if args == ['--credential-store', 'file', '--json', 'auth', 'status']:\n"
            "    exit_code = state.get('status_exit_code', 0)\n"
            "    profiles = [p for p in state['profiles'] if creds_ok and p['name'] in cfg_servers]\n"
            "    print(json.dumps({'data': {'profiles': profiles}, 'exitCode': exit_code}))\n"
            "    sys.exit(exit_code)\n"
            "if 'pair' in args:\n"
            "    name = args[args.index('--name') + 1]\n"
            "    server = args[args.index('--server') + 1]\n"
            "    cfg_dir.mkdir(parents=True, exist_ok=True)\n"
            "    (cfg_dir / 'credentials').mkdir(parents=True, exist_ok=True)\n"
            "    data = json.loads(cfg_path.read_text()) if cfg_path.exists() else {'servers': {}}\n"
            "    data.setdefault('servers', {})[name] = {'url': server}\n"
            "    cfg_path.write_text(json.dumps(data))\n"
            "    profiles = [p for p in state['profiles'] if p['name'] != name]\n"
            f"    profiles.append({{'name': name, 'url': server, 'authenticated': True, 'scopes': {REQUIRED_SCOPES!r}}})\n"
            "    state['profiles'] = profiles\n"
            "    state_path.write_text(json.dumps(state))\n"
            "    print(f'Paired {name} ({server}).')\n"
            "    sys.exit(0)\n"
            "sys.exit(1)\n"
        )
        t3c.chmod(0o755)

        server = self.bin / "t3code-mcp"
        server.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            "print(json.dumps({'server_argv': sys.argv[1:]}))\n"
        )
        server.chmod(0o755)

    def run_cmd(self, *args, cwd=None, **extra_env):
        # Simulate t3 serve's PATH without ~/.local/bin.
        env = dict(self.env, **extra_env)
        return subprocess.run(
            [str(self.command), *args],
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
            cwd=cwd,
        )

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_help(self):
        result = self.run_cmd("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Usage: t3mcp-local", result.stdout)

    def test_pair_creates_renewable_profile_with_all_scopes_and_is_idempotent(self):
        result = self.run_cmd("--pair")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        self.assertEqual(
            calls[0],
            [
                "t3", "auth", "pairing", "create",
                "--scope", "orchestration:read",
                "--scope", "orchestration:operate",
                "--scope", "diagnostics:read",
                "--scope", "terminal:read",
                "--scope", "terminal:operate",
                "--ttl", "5m",
                "--label", "t3mcp-local-3773",
                "--json",
            ],
        )
        self.assertEqual(
            calls[1][:11],
            [
                "t3c", "--credential-store", "file", "--server", "http://127.0.0.1:3773",
                "auth", "pair", "--name", "t3mcp-local-3773", "--pairing-token-stdin", "--renewable",
            ],
        )
        self.assertEqual(calls[1][11]["stdin"], "pair-secret-token\n")
        self.assertEqual(calls[2][:6], ["t3c", "--credential-store", "file", "--json", "auth", "status"])
        self.assertEqual(calls[2][6]["servers"], ["t3mcp-local-3773"])

        # Second --pair sees the profile is already ready and does not re-pair.
        self.log.unlink()
        again = self.run_cmd("--pair")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.calls()[0][:6], ["t3c", "--credential-store", "file", "--json", "auth", "status"])
        self.assertEqual(self.calls()[0][6]["servers"], ["t3mcp-local-3773"])

    def test_pair_repairs_when_scopes_are_incomplete(self):
        cfg = self.home / ".config/t3c/config.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        (cfg.parent / "credentials").mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"servers": {"t3mcp-local-3773": {"url": "http://127.0.0.1:3773"}}}))
        self.state.write_text(json.dumps({
            "profiles": [{
                "name": "t3mcp-local-3773",
                "url": "http://127.0.0.1:3773",
                "authenticated": True,
                "scopes": ["orchestration:read"],
            }],
        }))
        result = self.run_cmd("--pair")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any(call[0] == "t3" for call in self.calls()))

    def test_pair_probes_only_dedicated_profile_on_file_store(self):
        cfg = self.home / ".config/t3c/config.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        (cfg.parent / "credentials").mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({
            "current": "unrelated-slow",
            "servers": {
                "unrelated-slow": {"url": "https://slow.example"},
                "t3mcp-local-3773": {"url": "http://127.0.0.1:3773"},
            },
        }))
        self.state.write_text(json.dumps({
            "profiles": [
                {
                    "name": "unrelated-slow",
                    "url": "https://slow.example",
                    "current": True,
                    "authenticated": False,
                    "scopes": [],
                },
                {
                    "name": "t3mcp-local-3773",
                    "url": "http://127.0.0.1:3773",
                    "authenticated": True,
                    "scopes": REQUIRED_SCOPES,
                },
            ],
        }))
        result = self.run_cmd(
            "--pair",
            T3_SERVER_URL="https://slow.example",
            T3_TOKEN="unrelated-token",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.calls()[0][:6], ["t3c", "--credential-store", "file", "--json", "auth", "status"])
        meta = self.calls()[0][6]
        self.assertEqual(meta["servers"], ["t3mcp-local-3773"])
        self.assertTrue(meta["creds_ok"])
        self.assertIsNone(meta["t3_server_url"])
        self.assertIsNone(meta["t3_token"])

    def test_pair_supports_relative_t3c_config_home(self):
        rel_dir = self.root / "client"
        (rel_dir / "credentials").mkdir(parents=True)
        (rel_dir / "config.json").write_text(
            json.dumps({"servers": {"t3mcp-local-3773": {"url": "http://127.0.0.1:3773"}}})
        )
        self.state.write_text(json.dumps({
            "profiles": [{
                "name": "t3mcp-local-3773",
                "url": "http://127.0.0.1:3773",
                "authenticated": True,
                "scopes": REQUIRED_SCOPES,
            }],
        }))
        result = self.run_cmd("--pair", cwd=self.root, T3C_CONFIG_HOME="client")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.calls()), 1)
        self.assertTrue(self.calls()[0][6]["creds_ok"])

    def test_launch_pairs_lazily_without_polluting_stdout_and_skips_repair_when_ready(self):
        result = self.run_cmd()
        self.assertEqual(result.returncode, 0, result.stderr)
        # Stdout must contain only t3code-mcp output, never t3c pairing text.
        self.assertEqual(json.loads(result.stdout), {"server_argv": ["--profile", "t3mcp-local-3773"]})
        self.assertTrue(any(call[0] == "t3" for call in self.calls()))

        # Second launch checks status and skips re-pairing when already authenticated.
        self.log.unlink()
        second = self.run_cmd("tools")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(json.loads(second.stdout), {"server_argv": ["--profile", "t3mcp-local-3773", "tools"]})
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.calls()[0][:6], ["t3c", "--credential-store", "file", "--json", "auth", "status"])
        self.assertEqual(self.calls()[0][6]["servers"], ["t3mcp-local-3773"])

    def test_launch_repairs_unauthenticated_profile_even_when_url_is_saved(self):
        cfg = self.home / ".config/t3c/config.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        (cfg.parent / "credentials").mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"servers": {"t3mcp-local-3773": {"url": "http://127.0.0.1:3773"}}}))
        self.state.write_text(json.dumps({
            "status_exit_code": 9,
            "profiles": [{
                "name": "t3mcp-local-3773",
                "url": "http://127.0.0.1:3773",
                "authenticated": False,
                "scopes": [],
            }],
        }))
        result = self.run_cmd()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"server_argv": ["--profile", "t3mcp-local-3773"]})
        self.assertTrue(any(call[0] == "t3" for call in self.calls()))

    def test_refuses_to_overwrite_non_local_profile_with_same_name(self):
        cfg = self.home / ".config/t3c/config.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"servers": {"t3mcp-local-3773": {"url": "https://remote.example"}}}))
        result = self.run_cmd("--pair")
        self.assertEqual(result.returncode, 1)
        self.assertIn("already in use for another server", result.stderr)

    def test_invalid_port_fails(self):
        result = self.run_cmd("--pair", T3CODE_PORT="99999")
        self.assertEqual(result.returncode, 1)
        self.assertIn("invalid T3CODE_PORT", result.stderr)


if __name__ == "__main__":
    unittest.main()
