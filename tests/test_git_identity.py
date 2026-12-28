"""Exercise run_after_git-identity.sh with a stand-in for the plugin's command."""

from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "run_after_git-identity.sh"


class RestoreHelperTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="git-identity-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bin = self.root / "bin"
        self.write(self.bin / "npm", f'echo "{self.root}/npm"')
        self.command = self.root / "npm/lib/node_modules/@wyrd-company/kiroshi-plugin-git-identity/shim/kiroshi-git-identity"
        self.write(self.command, f'echo "$* $SHELL" >>"{self.root}/calls"; exit "${{FAIL:-0}}"')

    def write(self, path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def apply(self, **env):
        """The exit status is always 0: T3 Code does not start when the dotfiles fail to apply."""
        result = subprocess.run(["/bin/bash", str(SCRIPT)], text=True, capture_output=True, check=True, timeout=10,
                                env={"HOME": str(self.root), "PATH": f"{self.bin}:/usr/bin:/bin", **env})
        calls = self.root / "calls"
        return calls.read_text() if calls.exists() else "", result.stderr

    def install(self):
        marker = self.root / ".local/state/kiroshi-git-identity/helper/installed"
        marker.parent.mkdir(parents=True)
        marker.write_text("1\n")

    def test_a_workspace_that_never_installed_the_helper_is_left_alone(self):
        self.assertEqual(self.apply(), ("", ""))

    def test_an_installed_helper_is_put_back_in_front(self):
        self.install()
        calls, errors = self.apply()
        self.assertRegex(calls, r"^install /\S+\n$")  # with a shell, which the playbook does not name
        self.assertEqual(errors, "")

    def test_a_helper_that_cannot_be_put_back_is_reported(self):
        self.install()
        self.assertIn("not in front of git", self.apply(FAIL="1")[1])
        self.command.unlink()
        self.assertIn("not in the npm prefix", self.apply()[1])


if __name__ == "__main__":
    unittest.main()
