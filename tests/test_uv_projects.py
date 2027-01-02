"""Exercise the install of tools that are a Python project in a GitHub repository, with a local repository and a fake uv."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
FAKE_UV = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
arguments = sys.argv[1:]
project = Path(arguments[arguments.index("--project") + 1])
with open(os.environ["LOG"], "a") as log:
    print(json.dumps([*arguments[:-1], (project / "marker").read_text(), os.environ["UV_PROJECT_ENVIRONMENT"]]), file=log)
if os.environ.get("UV_FAILS"):
    sys.exit(2)
command = Path(os.environ["UV_PROJECT_ENVIRONMENT"], "bin/probe")
command.parent.mkdir(parents=True, exist_ok=True)
command.write_text("#!/bin/sh\\necho probe " + (project / "marker").read_text())
command.chmod(0o755)
"""


class UvProjectsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="uv-projects-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home, self.log = self.root / "home", self.root / "log"
        self.link = self.home / ".local/bin/probe"
        tools = self.root / "bin"
        for folder in (self.home, tools):
            folder.mkdir()
        (tools / "uv").write_text(FAKE_UV)
        (tools / "uv").chmod(0o755)
        (self.root / "chezmoi.yaml").write_text("safe: false\n")
        self.env = {
            "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "HOME": str(self.home), "LOG": str(self.log),
            # The repository at its GitHub address is the one below, and nothing else is reached.
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": f"url.file://{self.root}/github/.insteadOf", "GIT_CONFIG_VALUE_0": "https://github.com/",
        }
        self.source = self.root / "github/example/garden"
        (self.source / "tools/probe").mkdir(parents=True)
        self.git("init", "--quiet")
        self.first, self.second = self.commit("first"), self.commit("second")

    def git(self, *arguments):
        identity = {f"GIT_{role}_{field}": "probe@example.test" for role in ("AUTHOR", "COMMITTER") for field in ("NAME", "EMAIL")}
        real = "/usr/local/bin/git" if Path("/usr/local/bin/git").exists() else "git"     # not the operators' shim
        return subprocess.run([real, "-C", str(self.source), *arguments], check=True, capture_output=True, text=True, env={**self.env, **identity}).stdout.strip()

    def commit(self, marker):
        (self.source / "tools/probe/marker").write_text(marker)
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", marker)
        return self.git("rev-parse", "HEAD")

    def apply(self, commit, repository="example/garden", **env):
        manifest = {"brew_taps": [], "tools": [{"name": "probe", "description": "Test a project", "install": {
            "uv_project": {"repository": repository, "commit": commit, "project": "tools/probe"}}}]}
        script = self.chezmoi("execute-template", "--file", str(REPO / "run_after_uv-projects.sh.tmpl"), manifest=manifest)
        result = subprocess.run(["bash", "-c", script], text=True, capture_output=True, timeout=30, env={**self.env, **env})
        self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)
        return result.stderr

    def chezmoi(self, *arguments, manifest):
        return subprocess.run(
            ["chezmoi", "--source", str(REPO), "--destination", str(self.home), "--config", str(self.root / "chezmoi.yaml"),
             "--persistent-state", str(self.root / "state.boltdb"), "--cache", str(self.root / "cache"),
             "--override-data", json.dumps(manifest), *arguments],
            check=True, text=True, capture_output=True, timeout=30, env=self.env).stdout

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def answer(self):
        return subprocess.run([str(self.link)], check=True, capture_output=True, text=True).stdout.strip()

    def test_the_named_commit_is_installed_once_from_its_lockfile(self):
        self.assertEqual(self.apply(self.first), "")
        self.assertEqual(self.answer(), "probe first")
        target = self.home / ".local/share/uv-projects/probe" / self.first
        self.assertEqual(self.calls(), [["sync", "--quiet", "--frozen", "--no-dev", "--no-editable", "--project", "first", str(target)]])
        self.assertEqual(self.apply(self.first), "")
        self.assertEqual(len(self.calls()), 1, "an installed tool must not be installed again")

        self.assertEqual(self.apply(self.second), "")
        self.assertEqual(self.answer(), "probe second")
        self.assertEqual([path.name for path in target.parent.iterdir()], [self.second], "the earlier version must be removed")

    def test_a_tool_that_no_longer_starts_is_installed_again(self):
        self.apply(self.first)
        self.link.resolve().write_text("#!/no/such/python\n")
        self.assertEqual(self.apply(self.first), "")
        self.assertEqual(self.answer(), "probe first")

    def test_a_failure_is_reported_and_keeps_what_is_installed(self):
        said = self.apply(self.first, repository="example/out-of-reach")
        self.assertIn("uv-projects: probe: cannot read example/out-of-reach at ", said)
        self.assertIn("it is not installed", said)
        self.assertFalse(self.link.exists())

        self.apply(self.first)
        for said in (self.apply("0" * 40), self.apply(self.second, UV_FAILS="1")):
            self.assertIn("keeping the installed version", said)
            self.assertEqual(self.answer(), "probe first")

    def test_a_manifest_without_such_tools_runs_nothing(self):
        self.assertEqual(self.chezmoi("execute-template", "--file", str(REPO / "run_after_uv-projects.sh.tmpl"), manifest={"brew_taps": [], "tools": []}).strip(), "")


if __name__ == "__main__":
    unittest.main()
