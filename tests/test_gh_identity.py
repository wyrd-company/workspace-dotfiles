"""Each harness's "Your `gh` identity" instruction comes from the GitHub App map workspace-ansible renders.

The map is the entry for the workspace's organisation in workspace-ansible's `github_apps`, rendered to
/etc/gh-vault-agent-app-token/config.yml. These tests point `gh_app_token` at scratch files instead, render
each harness's instructions with `chezmoi execute-template`, and never touch the running home directory.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
# Harness name in the map, and its instructions template
HARNESSES = {
    "antigravity": "dot_gemini/AGENTS.md.tmpl",
    "claude": "dot_claude/CLAUDE.md.tmpl",
    "codex": "dot_codex/AGENTS.md.tmpl",
    "grok": "dot_grok/AGENTS.md.tmpl",
    "pi": "dot_pi/agent/AGENTS.md.tmpl",
}
LINK = REPO / "dot_config/gh-vault-agent-app-token/symlink_config.yml.tmpl"


def identity(login):
    return (
        f"- Your `gh` identity is `{login}`: the `gh` shim mints a GitHub App installation token for it on every"
        " call. If `gh` fails to authenticate, report it; do not log in another way."
    )


@unittest.skipUnless(shutil.which("chezmoi"), "chezmoi is not installed")
class GhIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="gh-identity-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / "gh-app-token.yml"
        self.workspace = self.root / "workspace.yml"
        self.workspace.write_text("org: forkorg\nupstream_org: wyrd-company\n")
        self.home = self.root / "home"
        self.home.mkdir()

    def render(self, template):
        data = {"gh_app_token": {"config": str(self.config), "workspace_config": str(self.workspace)}}
        result = subprocess.run(
            ["chezmoi", "--source", str(REPO), "--override-data", json.dumps(data), "execute-template"],
            input=(REPO / template).read_text(), env={**os.environ, "HOME": str(self.home)},
            text=True, capture_output=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_each_harness_gets_its_login_from_the_map(self):
        self.config.write_text(
            "harnesses:\n" + "".join(f"  {h}: forkorg-{h}[bot]  # marker\n" for h in HARNESSES) + "apps: {}\n"
        )
        for harness, template in HARNESSES.items():
            with self.subTest(harness=harness):
                output = self.render(template)
                self.assertIn(identity(f"forkorg-{harness}[bot]") + "\n", output)
                self.assertEqual(output.count("`gh` identity"), 1)
                self.assertNotIn("wyrd-", output.replace("wyrd-company/", ""))

    def test_a_harness_without_an_app_is_told_so_and_given_no_other_login(self):
        self.config.write_text("harnesses:\n  claude: forkorg-claude[bot]\napps: {}\n")
        output = self.render(HARNESSES["grok"])
        self.assertIn(
            "- You have no `gh` identity: the GitHub App map has no App for the `grok` harness in the `forkorg`"
            " organisation, so `gh` stops with an error instead of acting as another App.",
            output,
        )
        self.assertNotIn("[bot]`", output)

    def test_without_the_map_the_harness_is_told_it_is_missing(self):
        output = self.render(HARNESSES["codex"])
        self.assertIn(f"- You have no `gh` identity yet: `{self.config}`, which workspace-ansible renders", output)

    def test_the_extension_config_links_to_the_map(self):
        result = subprocess.run(
            ["chezmoi", "--source", str(REPO), "execute-template"], input=LINK.read_text(),
            env={**os.environ, "HOME": str(self.home)}, text=True, capture_output=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "/etc/gh-vault-agent-app-token/config.yml")


if __name__ == "__main__":
    unittest.main()
