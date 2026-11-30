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
TARGET = ".config/gh-vault-agent-app-token/config.yml"
# The token extension, if installed: `--list` shows whether it can read its config
EXTENSION = Path.home() / ".local/share/gh/extensions/gh-vault-agent-app-token/gh-vault-agent-app-token"
# A config as the dotfiles wrote it before the link: a plain file in the home directory
OLD_CONFIG = "harnesses:\n  claude: old-claude[bot]\napps:\n  old-claude[bot]:\n    app_id: 1\n    transit_key: k\n"
MAP = "harnesses:\n  claude: map-claude[bot]\napps:\n  map-claude[bot]:\n    app_id: 2\n    transit_key: k2\n"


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

    def data(self):
        return json.dumps({"gh_app_token": {"config": str(self.config), "workspace_config": str(self.workspace)}})

    def render(self, template):
        result = subprocess.run(
            ["chezmoi", "--source", str(REPO), "--override-data", self.data(), "execute-template"],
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


    def apply(self, dest):
        """Apply the extension config and Claude's instructions to dest, as a dotfiles update would."""
        result = subprocess.run(
            ["chezmoi", "--source", str(REPO), "--destination", str(dest), "--override-data", self.data(),
             "apply", "--parent-dirs", str((dest / TARGET).parent), str(dest / ".claude/CLAUDE.md")],
            env={**os.environ, "HOME": str(self.home)}, text=True, capture_output=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return (dest / ".claude/CLAUDE.md").read_text()

    def extension_lists(self, dest):
        """Whether the installed extension can read its config in dest; None without the extension."""
        if not EXTENSION.exists():
            return None
        env = {k: v for k, v in os.environ.items() if k not in ("GH_VAULT_APP_TOKEN_CONFIG", "XDG_CONFIG_HOME")}
        result = subprocess.run([str(EXTENSION), "--list"], env={**env, "HOME": str(dest)},
                                text=True, capture_output=True, timeout=60)
        return result.returncode == 0

    def test_an_update_before_ansible_keeps_the_working_config_then_links_the_map(self):
        dest = self.root / "dest"
        (dest / TARGET).parent.mkdir(parents=True)
        (dest / TARGET).write_text(OLD_CONFIG)

        # workspace-ansible has not rendered the map yet: the old file stays, and so does its identity
        output = self.apply(dest)
        self.assertFalse((dest / TARGET).is_symlink())
        self.assertEqual((dest / TARGET).read_text(), OLD_CONFIG)
        self.assertIn(identity("old-claude[bot]") + "\n", output)
        self.assertIn(self.extension_lists(dest), (True, None))

        # Once it has, the next update links the map
        self.config.write_text(MAP)
        output = self.apply(dest)
        self.assertTrue((dest / TARGET).is_symlink())
        self.assertEqual(os.readlink(dest / TARGET), str(self.config))
        self.assertIn(identity("map-claude[bot]") + "\n", output)
        self.assertIn(self.extension_lists(dest), (True, None))

    def test_a_fresh_home_without_the_map_gets_no_config_and_is_told_why(self):
        dest = self.root / "dest"
        dest.mkdir()
        output = self.apply(dest)
        self.assertFalse((dest / TARGET).exists() or (dest / TARGET).is_symlink())
        self.assertIn("- You have no `gh` identity yet:", output)


if __name__ == "__main__":
    unittest.main()
