"""Exercise the real Git shim in isolated homes and local repositories; no network or keys."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
# Resolve before placing the shim on the test PATH.
REAL_GIT = subprocess.check_output(["git", "--exec-path"], text=True).strip() + "/git"
T3_SNAPSHOT_IDENTITY = {
    "GIT_AUTHOR_NAME": "T3 Code",
    "GIT_AUTHOR_EMAIL": "t3code@users.noreply.github.com",
    "GIT_COMMITTER_NAME": "T3 Code",
    "GIT_COMMITTER_EMAIL": "t3code@users.noreply.github.com",
}
# The contract of the helper of Kiroshi's Git Identity: it calls KIROSHI_REAL_GIT or the next git on PATH, marks its calls with
# KIROSHI_GIT_SHIM_DEPTH, stops commits and pushes of a thread without a record, and names the identity with `-c`.
HELPER = r"""#!/usr/bin/env bash
self=$(cd -P -- "$(dirname -- "$0")" && pwd)
export KIROSHI_GIT_SHIM_DEPTH=$((${KIROSHI_GIT_SHIM_DEPTH:-0} + 1))
IFS=: read -r -a dirs <<<"$PATH"
next=$KIROSHI_REAL_GIT
for dir in "${dirs[@]}"; do [ -n "$next" ] || [ "$dir" = "$self" ] || [ ! -x "$dir/git" ] || next=$dir/git; done
[ -n "${T3CODE_THREAD_ID:-}" ] || exec "$next" "$@"
prefix=() alias=
while [ "$1" = -c ]; do prefix+=(-c "$2"); case "$2" in alias.save=*) alias=${2#alias.save=} ;; esac; shift 2; done
case "$1:$alias" in
  save:!*) PATH="$self:$PATH" exec sh -c "${alias#!}" ;;
  save:*) eval "set -- $alias" ;;
esac
case "$1" in commit | push | rebase) ;; *) exec "$next" "${prefix[@]}" "$@" ;; esac
record=$HOME/.local/state/kiroshi-git-identity/threads/$T3CODE_THREAD_ID.json
[ -r "$record" ] || { echo "git: '$1' needs a Git identity" >&2; exit 1; }
name=$(sed -n 's/^  "name": "\(.*\)",$/\1/p' "$record") email=$(sed -n 's/^  "defaultEmail": "\([^"]*\)",*$/\1/p' "$record")
export GIT_COMMITTER_NAME=$name GIT_COMMITTER_EMAIL=$email
exec "$next" "${prefix[@]}" -c user.name="$name" -c user.email="$email" "$@"
"""


class GitOperatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="git-operator-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name in ("git", "git-as", "git-operator", "git-ssh-guard"):
            target = self.bin / name
            shutil.copyfile(ROOT / "dot_local/bin" / ("executable_" + name), target)
            target.chmod(0o755)
        (self.bin / "git-person").symlink_to("git-as")
        ssh = self.bin / "ssh"
        ssh.write_text("#!/bin/sh\nexit 1\n")
        ssh.chmod(0o755)
        # Like workspace-ansible's git-automation, set bot identity and run Git by name.
        automation = self.bin / "git-automation"
        automation.write_text(
            "#!/bin/sh\n"
            'if [ "${EXPECT_CLEARED_SELECTORS:-}" = yes ]; then\n'
            '  test -z "${OPERATOR+x}${GIT_OPERATOR+x}" || exit 74\n'
            'fi\n'
            "export GIT_AUTHOR_NAME=bot GIT_AUTHOR_EMAIL=bot@example.test\n"
            "export GIT_COMMITTER_NAME=bot GIT_COMMITTER_EMAIL=bot@example.test\n"
            'exec git "$@"\n'
        )
        automation.chmod(0o755)
        # A token is any text here: "good" is valid and grants wyrd-company, "other" is valid without the grant, "cut" is
        # the start of a token and any other text is a token that expired.
        # It answers only a check that a client set to work offline cannot turn into one without the revocations.
        kynes = self.bin / "kynes"
        kynes.write_text(
            '#!/bin/sh\n'
            'case "$KYNES_TOKEN${REVOKED:-}" in\n'
            '  good|other) ;;\n'
            '  *)\n'
            '    [ "$KYNES_TOKEN" = cut ] && reason=malformed || reason=expired\n'
            '    case "$*" in *--json*) echo "{\\"reason\\":\\"$reason\\"}" ;; esac\n'
            '    echo "error: the token is not valid: $reason" >&2; exit 1 ;;\n'
            'esac\n'
            'case "$KYNES_TOKEN $*" in\n'
            '  "good attenuate --no-offline --as t3-thread:test-thread --to t3-thread:child-thread --keep commit-as-bot=wyrd-company")\n'
            '    [ -z "${SEALED:-}" ] || { echo "error: refused: grant-not-delegable" >&2; exit 1; }; echo good ;;\n'
            '  "good verify --no-offline --as t3-thread:test-thread --json") echo \'{"grants":[{"name":"commit-as-bot","value":"wyrd-company"}]}\' ;;\n'
            '  "good verify --no-offline --json") echo \'{"operator":"\'${SIGNER-person}\'","grants":[{"name":"merge","value":"a"},{"name":"commit-as-bot","value":"\'${GRANT-wyrd-company}\'"}]}\' ;;\n'
            '  "other verify --no-offline --json") echo \'{"operator":"person","grants":[{"name":"merge","value":"a"}]}\' ;;\n'
            '  *" verify --no-offline") echo "Directive: open a pull request" ;;\n'
            '  *) echo "error: the grant is not held" >&2; exit 4 ;;\n'
            'esac\n'
        )
        kynes.chmod(0o755)
        gh = self.bin / "gh"
        gh.write_text('#!/bin/sh\n[ "$GH_OWNER" = "${GRANT-wyrd-company}" ] && echo "${GH_VIEWER:-agent[bot]} 42"\n')
        gh.chmod(0o755)
        self.home = self.root / "home"
        home_bin = self.home / ".local/bin"
        home_bin.mkdir(parents=True)
        (home_bin / "git").symlink_to(self.bin / "git")
        apps = self.home / ".config/gh-vault-agent-app-token/config.yml"
        apps.parent.mkdir(parents=True)
        apps.write_text("# Apps\nharnesses:\n  claude: agent[bot]   # CLAUDECODE\n  codex: other-agent[bot]\n\napps:\n  agent[bot]:\n    app_id: 1\n  automation[bot]:\n    app_id: 2\n")
        self.workspace = self.root / "workspace.yml"
        self.workspace.write_text('name: Example\norg: wyrd-company\nupstream_org: ""\n')
        operators = self.home / ".config/git/operators"
        operators.mkdir(parents=True)
        (operators / "person").write_text(
            'OP_NAME="Selected Person"\nOP_EMAIL_DEFAULT="selected@example.test"\n'
            'OP_EMAIL_WYRD_COMPANY="company@example.test"\n'
            'OP_PUBKEY="$HOME/.ssh/person.pub"\n'
        )
        # Reproduce the bug: a global identity exists, but nobody selected its owner.
        (self.home / ".gitconfig").write_text(
            '[user]\nname = Stale Person\nemail = stale@example.test\nuseConfigOnly = true\n'
            f'[core]\nsshCommand = {self.bin / "git-ssh-guard"}\n'
        )
        self.env = {
            key: value for key, value in os.environ.items()
            if not key.startswith(("GIT_", "KIROSHI_", "T3CODE_", "WYRD_", "XDG_"))
            and key not in {"OPERATOR", "SSH_AUTH_SOCK"}
        }
        self.env.update(
            HOME=str(self.home),
            PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
            WYRD_REAL_GIT=REAL_GIT,
            WYRD_KIROSHI_STATE=str(self.root / "kiroshi"),
            WYRD_WORKSPACE_CONFIG=str(self.workspace),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_ALLOW_PROTOCOL="file:ssh",  # SSH resolves to the fixture above
            GIT_TERMINAL_PROMPT="0",
            GIT_EDITOR="true",
            GIT_SEQUENCE_EDITOR="true",
        )
        self.package = self.root / "kiroshi/agent-packages/wyrd.git-identity/0.3.0"
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.run_git("init", "-q", "-b", "main", check=True)
        self.run_git("commit", "--allow-empty", "-qm", "initial", operator=True, check=True)
        self.remote = self.root / "remote.git"
        self.run_git("clone", "--bare", str(self.repo), str(self.remote), check=True)
        self.run_git("remote", "add", "origin", str(self.remote), check=True)

    def run_git(self, *args, operator=False, thread=False, settings=None, check=False):
        env = {**self.env, **(settings or {})}
        if thread:
            env["T3CODE_THREAD_ID"] = "test-thread"
        if operator:
            env["OPERATOR"] = "person"
        return subprocess.run(
            [str(self.bin / "git"), *args], cwd=self.repo, env=env,
            text=True, capture_output=True, check=check, timeout=10,
        )

    def assert_requires_operator(self, *args, **kwargs):
        result = self.run_git(*args, **kwargs)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("operator", result.stderr.lower())
        return result

    def run_with_reentering_git(self, *args, reenter_on, max_reentries=1, operator=False):
        wrapper = self.root / "wrapper" / "git"
        wrapper.parent.mkdir(exist_ok=True)
        wrapper.write_text(
            '#!/usr/bin/env bash\n'
            'if [ "$1" != "$REENTER_ON" ]; then exec "$REAL_GIT" "$@"; fi\n'
            '# Bound this fixture independently so it is safe even with an unguarded shim.\n'
            'if [ "$TEST_WRAPPER_CALLS" -ge "$MAX_REENTRIES" ]; then exit 99; fi\n'
            'export TEST_WRAPPER_CALLS=$((TEST_WRAPPER_CALLS + 1))\n'
            'exec "$TEST_SHIM" "$@"\n'
        )
        wrapper.chmod(0o755)
        # The kernel also counts processes outside the workspace when they share its UID.
        capped_exec = (
            'limit=$(ulimit -Su)\n'
            'if [[ "$limit" == unlimited || "$limit" -gt 8192 ]]; then ulimit -Su 8192 || exit; fi\n'
            'exec "$@"'
        )
        env = dict(
            self.env,
            PATH=os.pathsep.join((str(self.bin), str(wrapper.parent), os.environ["PATH"])),
            WYRD_REAL_GIT="",
            REAL_GIT=REAL_GIT,
            TEST_SHIM=str(self.bin / "git"),
            TEST_WRAPPER_CALLS="0",
            REENTER_ON=reenter_on,
            MAX_REENTRIES=str(max_reentries),
        )
        if operator:
            env["OPERATOR"] = "person"
        return subprocess.run(
            ["bash", "-c", capped_exec, "bash", str(self.bin / "git"), *args],
            cwd=self.repo, env=env, text=True, capture_output=True, timeout=10,
        )

    def test_git_wrapper_reentry_is_bounded(self):
        for reenter_on, max_reentries, expected, diagnostic in (
            ("--list-cmds=builtins", 1, 125, "recursive lookup through"),
            ("status", 24, 1, "nesting limit reached (20)"),
        ):
            with self.subTest(reenter_on=reenter_on):
                result = self.run_with_reentering_git(
                    "status", "--short", reenter_on=reenter_on, max_reentries=max_reentries,
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertIn(diagnostic, result.stderr)

    def test_git_query_reentry_prevents_commit(self):
        self.run_git("config", "alias.ci", "commit", check=True)
        self.run_git("remote", "set-url", "origin", "git@github.com:wyrd-company/example.git", check=True)
        # If a lookup error reaches Git, record the attempted identity and abort before it writes.
        hook = self.repo / ".git/hooks/pre-commit"
        hook.write_text(
            '#!/bin/sh\n'
            f'{shlex.quote(REAL_GIT)} var GIT_COMMITTER_IDENT > .git/commit-attempt\n'
            'exit 74\n'
        )
        hook.chmod(0o755)
        attempt = self.repo / ".git/commit-attempt"

        for reenter_on, command, operator in (("config", "ci", False), ("remote", "commit", True)):
            with self.subTest(reenter_on=reenter_on):
                attempt.unlink(missing_ok=True)
                result = self.run_with_reentering_git(
                    command, "--allow-empty", "-qm", "blocked", reenter_on=reenter_on, operator=operator,
                )
                if attempt.exists():
                    self.fail(f"Commit reached Git with committer {attempt.read_text().strip()}")
                self.assertEqual(result.returncode, 125, result.stderr)
                self.assertIn("recursive lookup through", result.stderr)

    def test_terminal_and_thread_commits_cannot_use_global_or_environment_identity(self):
        before = self.run_git("rev-parse", "HEAD", check=True).stdout
        for thread in (False, True):
            with self.subTest(thread=thread):
                self.assert_requires_operator(
                    "-c", "user.name=Override", "commit", "--allow-empty", "-m", "blocked",
                    thread=thread,
                    settings={"GIT_COMMITTER_NAME": "Override", "GIT_COMMITTER_EMAIL": "override@example.test"},
                )
        self.assertEqual(self.run_git("rev-parse", "HEAD").stdout, before)

    def test_indirect_commit_creation_requires_operator(self):
        commands = (
            ("commit-tree", "HEAD^{tree}"), ("merge", "main"), ("pull",), ("rebase", "main"),
            ("cherry-pick", "HEAD"), ("revert", "HEAD"), ("am",), ("am", "--skip"),
            ("stash",), ("stash", "push"), ("stash", "create"), ("stash", "export", "--print"),
            ("notes", "add", "-m", "note"), ("notes", "remove", "HEAD"),
            ("fast-import",), ("filter-branch",), ("replay",),
            ("replace", "--graft", "HEAD"), ("submodule", "update", "--merge"),
            ("hash-object", "-w", "-t", "commit", "--stdin"),
            ("pull", "--no-commit"),
        )
        for command in commands:
            with self.subTest(command=command):
                self.assert_requires_operator(*command)

    def test_t3_snapshot_identity_alone_does_not_authorize_commit_tree(self):
        for thread in (False, True):
            with self.subTest(thread=thread):
                self.assert_requires_operator(
                    "commit-tree", "HEAD^{tree}", "-m", "blocked",
                    thread=thread, settings=T3_SNAPSHOT_IDENTITY,
                )

    @unittest.skipUnless(sys.platform == "linux", "T3 parent detection uses Linux /proc")
    def test_t3_server_can_only_write_snapshots_with_its_synthetic_identity(self):
        # Use a native parent so /proc sees its actual executable and the mode as argv[1].
        bash = shutil.which("bash")
        runtime = self.home / ".t3/runtime/versions/test/t3"
        runtime.parent.mkdir(parents=True)
        shutil.copy2(bash, runtime)
        other_t3 = self.bin / "t3"
        shutil.copy2(bash, other_t3)
        for mode in ("serve", "__process-launcher", "other"):
            (self.root / mode).write_text('"$@"\nexit $?\n')

        def invoke(parent, mode, *args, shell=False, **settings):
            command = [str(self.bin / "git"), "-C", str(self.repo), *args]
            if shell:
                # Keep a shell between the runtime and Git until Git exits.
                command = [bash, "-c", '"$@"\nexit $?', "bash", *command]
            return subprocess.run(
                [str(parent), mode, *command],
                cwd=self.root, env={**self.env, **T3_SNAPSHOT_IDENTITY, **settings},
                text=True, capture_output=True, timeout=10,
            )

        objects = self.root / "snapshot-objects"
        objects.mkdir()
        object_env = {
            "GIT_OBJECT_DIRECTORY": str(objects),
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(self.repo / ".git/objects"),
        }
        head = self.run_git("rev-parse", "HEAD", check=True).stdout.strip()
        snapshot = ("commit-tree", "HEAD^{tree}", "-m", "snapshot")
        for mode in ("serve", "__process-launcher"):
            with self.subTest(mode=mode):
                result = invoke(runtime, mode, *snapshot, **object_env)
                self.assertEqual(result.returncode, 0, result.stderr)
                oid = result.stdout.strip()
                self.assertNotEqual(self.run_git("cat-file", "-e", oid).returncode, 0)
                commit = self.run_git("cat-file", "commit", oid, settings=object_env, check=True).stdout
                self.assertIn("\nauthor T3 Code <t3code@users.noreply.github.com> ", commit)
                self.assertIn("\ncommitter T3 Code <t3code@users.noreply.github.com> ", commit)
                self.assertTrue(commit.endswith("\n\nsnapshot\n"))

        blocked = (
            invoke(other_t3, "serve", *snapshot),
            invoke(runtime, "other", *snapshot),
            invoke(runtime, "serve", *snapshot, shell=True),
            invoke(runtime, "serve", "commit", "--allow-empty", "-m", "blocked"),
            invoke(runtime, "serve", "push", "--dry-run", "origin", "HEAD"),
            invoke(runtime, "serve", *snapshot, T3CODE_THREAD_ID=""),
            invoke(runtime, "serve", *snapshot, T3CODE_THREAD_ID="test-thread"),
            invoke(runtime, "serve", *snapshot, OPERATOR=""),
        )
        for result in blocked:
            with self.subTest(command=result.args):
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("operator", result.stderr)
        for key in T3_SNAPSHOT_IDENTITY:
            with self.subTest(identity=key):
                result = invoke(runtime, "serve", *snapshot, **{key: "other"})
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("operator", result.stderr)
        self.assertEqual(self.run_git("rev-parse", "HEAD", check=True).stdout.strip(), head)

    def test_pushes_require_operator_for_every_transport_and_plumbing(self):
        for command in ("push", "send-pack"):
            for destination in (str(self.remote), "https://example.test/repo", "git@example.test:repo"):
                with self.subTest(command=command, destination=destination):
                    self.assert_requires_operator(command, "--dry-run", destination, "HEAD")

    def test_reads_and_workspace_operations_need_no_operator(self):
        commands = (
            ("status", "--short"), ("log", "-1", "--oneline"), ("diff",),
            ("fetch", "origin"), ("ls-remote", "origin"), ("remote", "update"),
            ("branch", "other"), ("switch", "other"), ("tag", "lightweight"),
            ("tag", "-a", "annotated", "-m", "tag"), ("stash", "list"),
            ("stash", "clear"), ("notes", "list"), ("notes", "get-ref"),
            ("notes", "--ref", "other-notes", "list"),
            ("submodule", "update", "--init"), ("merge", "--ff-only", "main"),
            ("pull", "--ff-only", "origin", "main"),
            ("clone", str(self.remote), str(self.root / "clone")),
        )
        for command in commands:
            with self.subTest(command=command):
                result = self.run_git(*command, thread=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_recovery_and_inspection_modes_do_not_require_operator(self):
        for command in (
            ("merge", "--abort"), ("rebase", "--abort"), ("rebase", "--quit"),
            ("cherry-pick", "--abort"), ("revert", "--abort"), ("am", "--abort"),
            ("rebase", "--edit-todo"), ("am", "--show-current-patch"),
            ("commit", "--dry-run"), ("commit", "-h"),
        ):
            with self.subTest(command=command):
                result = self.run_git(*command, thread=True)
                self.assertNotIn("operator", result.stderr)

    def test_no_commit_modes_preserve_head(self):
        (self.repo / "file").write_text("change\n")
        self.run_git("add", "file", check=True)
        self.run_git("commit", "-qm", "change", operator=True, check=True)
        before = self.run_git("rev-parse", "HEAD").stdout
        result = self.run_git("revert", "--no-commit", "HEAD", thread=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.run_git("rev-parse", "HEAD").stdout, before)

    def test_aliases_cannot_hide_commit_creation_or_pushes(self):
        for alias in (
            "commit --allow-empty -m 'quoted message'", "push --dry-run origin HEAD",
            "-c color.ui=false commit --allow-empty -m blocked", "stash push",
            "-c alias.inner=commit inner --allow-empty -m blocked",
        ):
            with self.subTest(alias=alias):
                self.assert_requires_operator("-c", "alias.test=" + alias, "test")
        self.run_git("config", "alias.first", "second", check=True)
        self.run_git("config", "alias.second", "commit --allow-empty -m blocked", check=True)
        self.assert_requires_operator("first")
        self.assert_requires_operator("-c", "alias.new.command=commit --allow-empty -m blocked", "new")
        # New and legacy spellings use config order, rather than one always taking precedence.
        self.assert_requires_operator(
            "-c", "alias.new=status", "-c", "alias.new.command=commit --allow-empty -m blocked", "new",
        )
        self.assert_requires_operator(
            "-c", "alias.new.command=status", "-c", "alias.new=commit --allow-empty -m blocked", "new",
        )

    def test_alias_quoting_and_read_aliases_keep_git_semantics(self):
        self.run_git("config", "alias.make", "commit --allow-empty -m 'quoted message'", check=True)
        result = self.run_git("make", operator=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.run_git("log", "-1", "--format=%s").stdout.strip(), "quoted message")
        result = self.run_git("-c", "alias.read=-c color.ui=false status --short", "read", thread=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_shell_aliases_reenter_the_shim(self):
        for body in (
            "!git commit --allow-empty -m blocked",
            "!f() { git push --dry-run origin HEAD; }; f",
        ):
            with self.subTest(body=body):
                self.assert_requires_operator("-c", "alias.test=" + body, "test")
        self.assert_requires_operator(
            "-c", 'alias.outer=-c "alias.inner=!git commit --allow-empty -m blocked" inner', "outer",
        )
        result = self.run_git("-c", "alias.read=!git status --short", "read", thread=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.run_git("operator", "set", "person", thread=True, check=True)
        self.run_git(
            "-c", "alias.make=!git commit --allow-empty -qm 'from alias'", "make", thread=True, check=True,
        )
        result = self.run_git("log", "-1", "--format=%s|%ce", check=True)
        self.assertEqual(result.stdout.strip(), "from alias|selected@example.test")

    def test_reference_transaction_hook_reenters_the_shim(self):
        hook = self.repo / ".git/hooks/reference-transaction"
        # Git prepends its own exec path for this hook. Call the workspace entry point directly.
        shim = shlex.quote(str(self.bin / "git"))
        hook.write_text(
            '#!/bin/sh\n'
            'if [ "$1" = prepared ]; then\n'
            '  printf "%s\\n" "$OPERATOR" "${GIT_OPERATOR-unset}" > .git/hook-operator\n'
            f'  {shim} commit-tree "HEAD^{{tree}}" -m "from hook" > .git/hook-commit\n'
            'fi\n'
        )
        hook.chmod(0o755)
        command = ("update-ref", "refs/heads/from-hook", "HEAD")
        self.assert_requires_operator(*command, thread=True)
        ref = self.run_git("show-ref", "--verify", "--quiet", command[1])
        self.assertEqual(ref.returncode, 1, ref.stderr)

        self.run_git("operator", "set", "person", thread=True, check=True)
        self.run_git(*command, thread=True, settings={"GIT_OPERATOR": "person"}, check=True)
        self.assertEqual((self.repo / ".git/hook-operator").read_text().splitlines(), ["person", "unset"])
        hook_commit = (self.repo / ".git/hook-commit").read_text().strip()
        self.assertTrue(hook_commit)
        result = self.run_git("show", "-s", "--format=%s|%ce", hook_commit, check=True)
        self.assertEqual(result.stdout.strip(), "from hook|selected@example.test")

    def test_option_values_and_overrides_cannot_hide_commit_creation(self):
        commands = (
            ("commit", "--allow-empty", "-m", "--dry-run"),
            ("commit", "--allow-empty", "-m", "--help"),
            ("commit", "--allow-empty", "--mess", "--dry-run"),
            ("commit", "--allow-empty", "--dry-run", "--no-dry-run", "-m", "blocked"),
            ("commit", "--allow-empty", "--dry-run=false", "-m", "blocked"),
            ("merge", "--no-commit", "--squash", "--commit", "main"),
            ("merge", "--no-commit", "--comm", "main"),
            ("merge", "--no-commit=false", "main"),
            ("merge", "--ff-only", "--no-ff", "main"),
            ("merge", "--ff-only", "--no-ff-only", "main"),
            ("merge", "--abort", "--no-abort", "main"),
            ("pull", "--ff-only", "--rebase=true"),
            ("hash-object", "-tcommit", "-w", "--stdin"),
            ("hash-object", "-wtcommit", "--stdin"),
            ("commit-tree", "HEAD^{tree}", "-m", "--help"),
            ("commit-tree", "HEAD^{tree}", "-F", "--help"),
            ("am", "--resolvemsg", "--help"),
        )
        for command in commands:
            with self.subTest(command=command):
                self.assert_requires_operator(*command)

    def test_for_each_repo_cannot_commit_with_inherited_global_identity(self):
        self.run_git("config", "test.repos", str(self.repo), check=True)
        before = self.run_git("rev-parse", "HEAD").stdout
        result = self.run_git(
            "for-each-repo", "--config=test.repos", "commit", "--allow-empty", "-m", "blocked",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("operator", result.stderr)
        self.assertEqual(self.run_git("rev-parse", "HEAD").stdout, before)
        self.run_git("for-each-repo", "--config=test.repos", "status", "--short", check=True)
        for command in (("fast-import",), ("send-pack", str(self.remote), "HEAD")):
            self.assert_requires_operator("for-each-repo", "--config=test.repos", *command)
        self.run_git(
            "for-each-repo", "--config=test.repos", "commit", "--allow-empty", "-qm", "selected",
            operator=True, check=True,
        )

    def test_submodule_foreach_checks_nested_git_and_preserves_shell_arguments(self):
        self.run_git("-c", "protocol.file.allow=always", "submodule", "add", str(self.remote), "child", check=True)
        self.run_git("commit", "-qm", "add child", operator=True, check=True)
        for command in (
            ("git commit --allow-empty -m blocked",),
            ("git", "commit", "--allow-empty", "-m", "blocked"),
            ("git fast-import",),
            ("git push --dry-run origin HEAD",),
        ):
            with self.subTest(command=command):
                self.assert_requires_operator("submodule", "foreach", *command)
        self.run_git("submodule", "foreach", "--recursive", "git", "status", "--short", check=True)
        self.run_git("submodule", "foreach", "git tag -a allowed -m 'tag message'", check=True)
        self.run_git("submodule", "--quiet", "foreach", "git tag -a also-allowed -m 'tag message'", check=True)
        self.run_git(
            "submodule", "foreach", "git", "commit", "--allow-empty", "-qm", "selected",
            operator=True, check=True,
        )

    def test_global_options_and_config_env_do_not_hide_commits(self):
        for prefix, settings in (
            (["-C", str(self.repo)], {}), (["-C" + str(self.repo)], {}),
            (["-cuser.name=Override"], {}),
            (["--config-env", "user.name=TEST_NAME"], {"TEST_NAME": "Override"}),
        ):
            with self.subTest(prefix=prefix):
                self.assert_requires_operator(*prefix, "commit", "--allow-empty", "-m", "blocked", settings=settings)

    def test_registered_thread_and_terminal_wrapper_apply_selected_identity(self):
        self.run_git("operator", "set", "person", thread=True, check=True)
        stale_env = {
            "GIT_COMMITTER_NAME": "Wrong", "GIT_COMMITTER_EMAIL": "wrong@example.test",
            "GIT_AUTHOR_NAME": "Wrong", "GIT_AUTHOR_EMAIL": "wrong@example.test",
        }
        result = self.run_git(
            "-c", "user.name=Wrong", "-c", "user.email=wrong@example.test",
            "commit", "--allow-empty", "-qm", "registered", thread=True, settings=stale_env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_git("log", "-1", "--format=%an|%ae|%cn|%ce")
        self.assertEqual(result.stdout.strip(), "Selected Person|selected@example.test|Selected Person|selected@example.test")
        self.run_git("person", "commit", "--allow-empty", "-qm", "terminal", check=True)

    def test_git_as_exports_operator(self):
        result = subprocess.run(
            [str(self.bin / "git-person"), "var", "GIT_COMMITTER_IDENT"],
            cwd=self.repo, env={**self.env, "OPERATOR": "someone-else"},
            text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("Selected Person <selected@example.test> "))

    def test_operator_takes_precedence_over_legacy_selector(self):
        for settings in (
            {"GIT_OPERATOR": "person"},
            {"OPERATOR": "", "GIT_OPERATOR": "person"},
            {"OPERATOR": "person", "GIT_OPERATOR": "someone-else"},
        ):
            with self.subTest(settings=settings):
                result = self.run_git("var", "GIT_COMMITTER_IDENT", settings=settings, check=True)
                self.assertTrue(result.stdout.startswith("Selected Person <selected@example.test> "))

    def test_original_author_is_preserved_but_committer_is_selected(self):
        self.run_git(
            "commit", "--allow-empty", "--author=Original Author <original@example.test>",
            "-qm", "authored", operator=True, check=True,
        )
        result = self.run_git("log", "-1", "--format=%an|%ae|%cn|%ce")
        self.assertEqual(result.stdout.strip(), "Original Author|original@example.test|Selected Person|selected@example.test")

    def test_operator_push_and_owner_email(self):
        self.run_git("push", "origin", "HEAD", operator=True, check=True)
        self.run_git("remote", "set-url", "origin", "git@github.com:wyrd-company/example.git", check=True)
        self.run_git("commit", "--allow-empty", "-qm", "owner", operator=True, check=True)
        self.assertEqual(self.run_git("log", "-1", "--format=%ce").stdout.strip(), "company@example.test")

    def test_selected_ssh_key_overrides_stale_environment_and_config(self):
        ssh = self.bin / "ssh"
        ssh.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$SSH_TEST_LOG"\nexit 1\n')
        ssh.chmod(0o755)
        log = self.root / "ssh-arguments"
        result = self.run_git(
            "-c", "core.sshCommand=false", "ls-remote", "git@example.test:repo",
            operator=True, settings={"GIT_SSH_COMMAND": "false", "SSH_TEST_LOG": str(log)},
        )
        self.assertNotEqual(result.returncode, 0)  # fake SSH never connects
        arguments = log.read_text().splitlines()
        self.assertIn(str(self.home / ".ssh/person.pub"), arguments)
        self.assertIn("IdentitiesOnly=yes", arguments)

    def test_explicit_operator_must_match_thread_registration(self):
        self.assert_requires_operator("commit", "--allow-empty", "-m", "blocked", operator=True, thread=True)
        self.run_git("operator", "set", "person", thread=True, check=True)
        result = self.assert_requires_operator("commit", thread=True, settings={"OPERATOR": "someone-else"})
        self.assertIn("not 'someone-else'", result.stderr)
        self.run_git("commit", "--allow-empty", "-qm", "matching", operator=True, thread=True, check=True)

    def set_token(self, token="good", settings=None, check=True):
        self.run_git("remote", "set-url", "origin", "git@github.com:wyrd-company/example.git", check=True)
        return self.run_git("operator", "set", "--token", thread=True, check=check,
                            settings={"KYNES_TOKEN": token, **(settings or {})})

    def test_kynes_token_lets_a_thread_commit_as_its_bot(self):
        result = self.set_token()
        self.assertIn("Directive: open a pull request", result.stdout)
        self.assertIn("commits as agent[bot] in wyrd-company repositories", result.stdout)
        told = self.run_git("operator", "bot", thread=True, check=True).stdout
        self.assertIn("commits as agent[bot]", told)
        self.assertIn("Directive: open a pull request", told)
        kept = self.home / ".local/state/git-operators/bots/test-thread"
        self.assertEqual(kept.stat().st_mode & 0o777, 0o600)
        self.run_git(
            "-c", "user.name=Wrong", "commit", "--allow-empty", "-qm", "by the bot", thread=True, check=True,
            settings={"GIT_AUTHOR_NAME": "Wrong", "GIT_COMMITTER_EMAIL": "wrong@example.test"},
        )
        identity = "agent[bot]|42+agent[bot]@users.noreply.github.com"
        self.assertEqual(self.run_git("log", "-1", "--format=%an|%ae|%cn|%ce").stdout.strip(), f"{identity}|{identity}")
        self.assert_requires_operator("commit", "--allow-empty", "-m", "a terminal holds no token")
        self.assert_requires_operator(
            "commit", "--allow-empty", "-m", "nor does another thread", settings={"T3CODE_THREAD_ID": "other-thread"},
        )

    def test_kynes_token_is_checked_on_every_commit_and_push(self):
        self.set_token()
        before = self.run_git("rev-parse", "HEAD", check=True).stdout
        commit = ("commit", "--allow-empty", "-m", "blocked")
        for command in (commit, ("push", str(self.remote), "HEAD")):
            result = self.assert_requires_operator(*command, thread=True, settings={"REVOKED": "yes"})
            self.assertIn("the token is not valid", result.stderr)
        for origin, why in (
            ("git@github.com:another-owner/example.git", "is of 'another-owner'"),
            (str(self.remote), "'origin' is not one"),
        ):
            with self.subTest(origin=origin):
                self.run_git("remote", "set-url", "origin", origin, check=True)
                self.assertIn(why, self.assert_requires_operator(*commit, thread=True).stderr)
        self.assertEqual(self.run_git("rev-parse", "HEAD").stdout, before)

    def test_a_bot_stops_when_its_signer_is_no_operator_of_the_workspace(self):
        self.set_token()
        for command in (("commit", "--allow-empty", "-m", "blocked"), ("push", str(self.remote), "HEAD")):
            result = self.assert_requires_operator(*command, thread=True, settings={"SIGNER": "fork-operator"})
            self.assertIn("signed by 'fork-operator'", result.stderr)

    def test_a_workspace_of_a_fork_has_its_own_bots_for_its_own_organisation(self):
        """Whatever a token says and wherever an App is installed, a workspace's bots are for its `org` only."""
        self.set_token()  # registered while the workspace was upstream's
        commit = ("commit", "--allow-empty", "-m", "by a bot")
        self.workspace.write_text("org: fork-org  # as the fork's App map spells it\n")
        for run in (self.run_git, self.behind_helper):
            with self.subTest(run=run.__name__):
                refused = run(*commit, settings={"T3CODE_THREAD_ID": "test-thread"})
                self.assertEqual(refused.returncode, 1)
                self.assertIn("only in repositories of 'fork-org'", refused.stderr)
        thread = {"T3CODE_THREAD_ID": "fork-thread", "KYNES_TOKEN": "good"}
        upstreams = self.run_git("operator", "set", "--token", settings=thread)
        self.assertEqual(upstreams.returncode, 1)
        self.assertIn("no commit-as-bot grant for 'fork-org'", upstreams.stderr)
        # GitHub shows an owner's name in another case than the App map or an address may have
        thread["GRANT"] = "Fork-Org"
        self.run_git("remote", "set-url", "origin", "git@github.com:FORK-org/example.git", check=True)
        self.run_git("operator", "set", "--token", settings=thread, check=True)
        self.run_git(*commit, settings=thread, check=True)
        self.assertIn("agent[bot]", self.last_commit())
        self.run_git("remote", "set-url", "origin", "git@github.com:wyrd-company/example.git", check=True)
        self.assertEqual(self.run_git(*commit, settings=thread).returncode, 1)

    def test_a_bot_needs_the_organisation_of_its_workspace(self):
        self.set_token()
        self.workspace.write_text("name: Example\n")
        self.assertEqual(self.run_git("commit", "--allow-empty", "-m", "blocked", thread=True).returncode, 1)
        self.assertNotEqual(self.set_token(check=False).returncode, 0)

    def test_bot_pushes_over_https_to_the_granted_owner_only(self):
        self.set_token()
        for remote in ("origin", "ssh://git@github.com/wyrd-company/example.git"):
            with self.subTest(remote=remote):  # the test environment allows no HTTPS, and Git names it
                self.assertIn("transport 'https' not allowed", self.run_git("push", remote, "HEAD", thread=True).stderr)
        for settings in ({}, {"GIT_SSH_COMMAND": "true"}):
            result = self.run_git("push", "git@github.com:another-owner/example.git", "HEAD", thread=True, settings=settings)
            self.assertIn("SSH push requires an operator", result.stderr)
        self.run_git("push", "-q", str(self.remote), "HEAD:refs/heads/by-bot", thread=True, check=True)

    def test_bot_credentials_follow_the_address_pushed_to(self):
        """Git asks for credentials for the address it pushes to, not for `origin`; a hook under the push asks as it does."""
        helper = self.bin / "git-credential-automation"
        helper.write_text('#!/bin/sh\necho username=x\necho "password=for $GH_LOGIN"\n')
        hook = self.repo / ".git/hooks/pre-push"
        hook.write_text('#!/bin/sh\nprintf "url=%s\\n\\n" "$ASK" | git credential fill >"$ANSWER"\nexit 0\n')
        for script in (helper, hook):
            script.chmod(0o755)
        self.set_token()
        answer = self.root / "answer"
        for address, served in (
            ("https://github.com/wyrd-company/example.git", True),
            ("https://github.com/another-owner/example.git", False),
            ("https://github.com/wyrd-company-2/example.git", False),
            ("https://github.com/wyrd-company/../another-owner/example.git", False),
            ("https://example.test/wyrd-company/example.git", False),
        ):
            with self.subTest(address=address):
                self.run_git("push", str(self.remote), "HEAD:refs/heads/by-bot", thread=True, check=True,
                             settings={"ASK": address, "ANSWER": str(answer)})
                self.assertEqual("password=for agent[bot]" in answer.read_text(), served)

    def test_a_bot_is_no_operator(self):
        """Callers of `git operator show` take what it prints for an operator to copy or compare."""
        self.set_token()
        result = self.run_git("operator", "show", thread=True)
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("git operator bot", result.stderr)
        revoked = self.run_git("operator", "bot", thread=True, settings={"REVOKED": "yes"})
        self.assertEqual((revoked.returncode, revoked.stdout), (1, ""))
        self.run_git("operator", "set", "person", thread=True, check=True)
        self.assertEqual(self.run_git("operator", "bot", thread=True).returncode, 1)

    def test_a_token_that_gives_no_bot_is_not_kept(self):
        for token, settings, why in (
            ("", {}, "put the token in KYNES_TOKEN"),
            ("invalid", {}, "the token is not valid"),
            ("other", {}, "no commit-as-bot grant"),
            ("good", {"GH_VIEWER": "a-person"}, "not a bot"),
            ("good", {"GH_VIEWER": "automation[bot]"}, "not the bot of an agent"),
            ("good", {"SIGNER": "fork-operator"}, "signed by 'fork-operator'"),
            ("good", {"SIGNER": ""}, "no operator of this workspace"),
        ):
            with self.subTest(token=token, settings=settings):
                result = self.set_token(token, settings, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(why, result.stderr)
                self.assertNotEqual(self.run_git("operator", "bot", thread=True).returncode, 0)
                self.assert_requires_operator("commit", "--allow-empty", "-m", "blocked", thread=True)

    def test_a_token_cut_short_says_how_to_read_it_whole(self):
        # T3 shortens a message read without maxCharsPerItem, and an agent passed on the part it got
        cut = self.set_token("cut", check=False)
        self.assertEqual(cut.returncode, 1)
        self.assertIn("KYNES_TOKEN holds 3 characters", cut.stderr)
        self.assertIn("maxCharsPerItem 20000", cut.stderr)
        self.assertNotIn("cut short", self.set_token("expired", check=False).stderr)

    def test_registered_operator_takes_the_place_of_the_bot(self):
        self.set_token()
        self.run_git("operator", "set", "person", thread=True, check=True)
        self.assertEqual(self.run_git("operator", thread=True, check=True).stdout.strip(), "person")
        self.run_git("commit", "--allow-empty", "-qm", "by the person", thread=True, check=True)
        self.assertEqual(self.run_git("log", "-1", "--format=%cn").stdout.strip(), "Selected Person")
        self.assertIn("already commits as person", self.set_token().stdout)

    def behind_helper(self, *args, thread="test-thread", settings=None, check=False, front=False):
        """Run git where Kiroshi runs its Git Identity plugin: the Agent has unpacked the package, without file modes.

        The stand-in keeps the parts of the helper's contract that the shim relies on. To run the real one instead, set
        KIROSHI_GIT_IDENTITY_SHIM to the `shim` folder of the plugin's package. `front` puts it in front of the shim on
        PATH, as the plugin's own installer does.
        """
        helper = self.package / "shim"
        if not helper.exists():
            real = os.environ.get("KIROSHI_GIT_IDENTITY_SHIM")
            helper.mkdir(parents=True)
            for name, stand_in in (("git", HELPER), ("kiroshi-git-identity", '#!/bin/sh\necho "copied: $*"\n')):
                (helper / name).write_text((Path(real) / name).read_text() if real else stand_in)
                (helper / name).chmod(0o600)
        # The shim has to find the real git behind itself, and not the shim of the workspace that runs the tests
        path = [str(self.bin), str(Path(REAL_GIT).parent), *(
            folder for folder in os.environ["PATH"].split(os.pathsep) if folder != os.path.expanduser("~/.local/bin"))]
        env = {**self.env, "PATH": os.pathsep.join([str(helper)] * front + path), **(settings or {})}
        del env["WYRD_REAL_GIT"]
        if thread:
            env.setdefault("T3CODE_THREAD_ID", thread)
        return subprocess.run([str((helper if front else self.bin) / "git"), *args], cwd=self.repo, env=env, text=True,
                              capture_output=True, check=check, timeout=10)

    def give_identity(self, thread="test-thread"):
        records = self.home / ".local/state/kiroshi-git-identity/threads"
        records.mkdir(parents=True, exist_ok=True)
        (records / f"{thread}.json").write_text(
            '{\n  "version": 2,\n  "name": "Kiroshi Person",\n  "defaultEmail": "kiroshi@example.test"\n}\n')

    def last_commit(self):
        return self.run_git("log", "-1", "--format=%an <%ae>|%cn <%ce>", check=True).stdout.strip()

    def test_behind_git_identity_the_person_it_names_commits(self):
        person = "Kiroshi Person <kiroshi@example.test>"
        self.run_git("operator", "set", "person", thread=True, check=True)
        commit = ("commit", "--allow-empty", "-qm", "by the person")
        result = self.behind_helper(*commit)
        self.assertNotEqual(result.returncode, 0)  # a registered operator does not stand in for an identity
        self.give_identity()
        for command in (commit, ("-c", "alias.save=commit --allow-empty -qm aliased", "save"),
                        ("-c", "alias.save=!git commit --allow-empty -qm shell", "save")):
            with self.subTest(command=command):
                self.behind_helper(*command, check=True)
                self.assertEqual(self.last_commit(), f"{person}|{person}")
        self.behind_helper("status", check=True)
        self.behind_helper("status", thread="other-thread", check=True)

    @unittest.skipUnless(shutil.which("chezmoi"), "needs chezmoi")
    def test_the_plugins_page_finds_its_helper_in_use_before_the_plugin_runs(self):
        """Its check runs as soon as the plugin does, and would ask an owner to install the helper by hand."""
        state = self.home / ".local/state/kiroshi-git-identity"
        state.mkdir(parents=True)  # mounted by the workspace template
        for _ in range(2):  # the second apply, over a folder in use, changes nothing
            subprocess.run(["chezmoi", "--source", str(ROOT), "--destination", str(self.home), "--config", os.devnull,
                            "--config-format", "yaml", "--persistent-state", str(self.root / "state.boltdb"), "--no-tty",
                            "apply", str(state)], check=True, capture_output=True, text=True, timeout=30, env=self.env)
            self.give_identity()
        self.assertEqual((state / "helper/running").read_text(), "")
        self.assertEqual((state / "helper/installed").read_text(), "0\n")
        self.assertTrue((state / "threads/test-thread.json").exists())
        self.assertEqual({path.stat().st_mode & 0o777 for path in (state, state / "helper")}, {0o700})

    def test_git_identity_is_turned_on_and_off_in_kiroshi_alone(self):
        self.run_git("operator", "set", "person", thread=True, check=True)
        self.give_identity()
        commit = ("commit", "--allow-empty", "-qm", "who")
        self.behind_helper(*commit, check=True)
        self.assertIn("Kiroshi Person", self.last_commit())
        old = shutil.copytree(self.package, self.package.with_name("0.2.0"))  # left over from before an update
        (old / "shim/git").write_text("#!/bin/sh\nexit 9\n")
        os.utime(old / "shim", (1, 1))
        self.behind_helper(*commit, check=True)
        shutil.rmtree(old)
        unpacking = self.package.rename(self.package.with_name("0.4.0.sync-1"))
        self.run_git(*commit, thread=True, check=True)
        self.assertIn("Selected Person", self.last_commit())
        shutil.rmtree(unpacking)
        self.run_git(*commit, thread=True, check=True)
        self.assertIn("Selected Person", self.last_commit())

    def test_the_helper_in_front_of_the_shim_works_too(self):
        self.behind_helper("status", check=True)  # makes the helper executable
        self.give_identity()
        self.behind_helper("commit", "--allow-empty", "-qm", "in front", front=True, check=True)
        self.assertIn("Kiroshi Person", self.last_commit())
        blocked = self.behind_helper("commit", "--allow-empty", "-m", "blocked", thread=None, front=True)
        self.assertIn("requires an operator", blocked.stderr)

    def test_a_bots_rebase_keeps_the_bot_and_stops_without_its_token(self):
        self.run_git("remote", "set-url", "origin", "git@github.com:wyrd-company/example.git", check=True)
        git = lambda *args, **options: self.behind_helper(*args, **{"check": True, **options})
        git("operator", "set", "--token", settings={"KYNES_TOKEN": "good"})
        git("switch", "-qc", "side")
        git("commit", "--allow-empty", "-qm", "on the side")
        git("switch", "-q", "main")
        for number in ("1", "2"):
            git("commit", "--allow-empty", "-qm", number)
            git("switch", "-q", "side")
            before = git("rev-parse", "HEAD").stdout
            refused = git("rebase", "main", settings={"REVOKED": "yes"}, check=False)
            self.assertNotEqual(refused.returncode, 0)
            self.assertEqual(git("rev-parse", "HEAD").stdout, before)
            git("rebase", "main")
            self.assertEqual(self.last_commit().count("agent[bot] <"), 2)
            git("switch", "-q", "main")

    def test_behind_git_identity_a_token_still_makes_the_bot_commit_and_is_checked(self):
        self.run_git("remote", "set-url", "origin", "git@github.com:wyrd-company/example.git", check=True)
        self.behind_helper("operator", "set", "--token", settings={"KYNES_TOKEN": "good"}, check=True)
        bot = "agent[bot] <42+agent[bot]@users.noreply.github.com>"
        commit = ("commit", "--allow-empty", "-qm", "by the bot")
        self.behind_helper(*commit, check=True)
        self.assertEqual(self.last_commit(), f"{bot}|{bot}")
        self.assertIn("commits as agent[bot]", self.behind_helper("operator", "bot", check=True).stdout)
        self.assertEqual(self.behind_helper("operator", "show").returncode, 1)
        self.assertIn("transport 'https' not allowed", self.behind_helper("push", "origin", "HEAD").stderr)
        before = self.run_git("rev-parse", "HEAD").stdout
        for command in (commit, ("push", str(self.remote), "HEAD")):
            result = self.behind_helper(*command, settings={"REVOKED": "yes"})
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("the token is not valid", result.stderr)
        self.assertEqual(self.run_git("rev-parse", "HEAD").stdout, before)
        self.behind_helper("status", settings={"REVOKED": "yes"}, check=True)
        # Somebody who takes the thread over with "Use my identity" replaces the record
        self.give_identity()
        self.behind_helper(*commit, settings={"REVOKED": "yes"}, check=True)
        self.assertIn("Kiroshi Person", self.last_commit())
        self.assertNotEqual(self.behind_helper("operator", "bot").returncode, 0)
        again = self.behind_helper("operator", "set", "--token", settings={"KYNES_TOKEN": "good"}, check=True)
        self.assertIn("has taken this thread over", again.stdout)
        self.behind_helper(*commit, check=True)
        self.assertIn("Kiroshi Person", self.last_commit())

    def test_behind_git_identity_a_first_token_takes_the_place_of_an_identity(self):
        self.run_git("remote", "set-url", "origin", "git@github.com:wyrd-company/example.git", check=True)
        self.give_identity()  # as opening the thread in T3 Code does
        self.behind_helper("operator", "set", "--token", settings={"KYNES_TOKEN": "good"}, check=True)
        self.behind_helper("commit", "--allow-empty", "-qm", "by the bot", check=True)
        self.assertIn("agent[bot]", self.last_commit())

    def test_behind_git_identity_a_bots_record_is_worth_nothing_without_its_token(self):
        self.run_git("remote", "set-url", "origin", "git@github.com:wyrd-company/example.git", check=True)
        self.behind_helper("operator", "set", "--token", settings={"KYNES_TOKEN": "good"}, check=True)
        records = self.home / ".local/state/kiroshi-git-identity/threads"
        shutil.copy(records / "test-thread.json", records / "child-thread.json")  # with the plugin's own command
        for command in (("commit", "--allow-empty", "-m", "blocked"), ("push", str(self.remote), "HEAD")):
            result = self.behind_helper(*command, thread="child-thread")
            self.assertEqual(result.returncode, 1)
            self.assertIn("holds no Kynes token", result.stderr)
        passed_on = self.behind_helper("operator", "set", "--from", "child-thread", thread="grandchild-thread")
        self.assertIn("no Kynes token to pass on", passed_on.stderr)

    def test_a_persons_thread_stays_theirs_when_a_bots_thread_sends_it_a_message(self):
        self.set_token()
        child = {"T3CODE_THREAD_ID": "child-thread"}
        self.run_git("operator", "set", "person", settings=child, check=True)
        for run, name in ((self.run_git, "Selected Person"), (self.behind_helper, "Kiroshi Person")):
            with self.subTest(run=run.__name__):
                self.give_identity("child-thread")
                kept = run("operator", "set", "--from", "test-thread", settings=child, check=True)
                self.assertIn("already commits as", kept.stdout)
                run("commit", "--allow-empty", "-qm", "by the person", settings=child, check=True)
                self.assertEqual(self.last_commit().split("|")[1].split(" <")[0], name)

    def test_a_thread_gets_its_own_copy_of_the_token_of_the_bot_that_started_it(self):
        self.set_token()
        for run in (self.run_git, self.behind_helper):
            with self.subTest(run=run.__name__):
                # The child is another agent's, so its bot is another one
                child = {"T3CODE_THREAD_ID": "child-thread", "GH_VIEWER": "other-agent[bot]"}
                refused = run("operator", "set", "--from", "test-thread", settings={**child, "SEALED": "yes"})
                self.assertEqual(refused.returncode, 1)
                self.assertIn("could not be passed on", refused.stderr)
                run("operator", "set", "--from", "test-thread", settings=child, check=True)
                run("commit", "--allow-empty", "-qm", "by the child", settings=child, check=True)
                self.assertEqual(self.last_commit().count("other-agent[bot] <"), 2)
                shutil.rmtree(self.home / ".local/state/kiroshi-git-identity", ignore_errors=True)
                (self.home / ".local/state/git-operators/bots/child-thread").unlink()
                self.behind_helper("operator", "set", "--token", settings={"KYNES_TOKEN": "good"}, check=True)

    def test_behind_git_identity_git_operator_leaves_people_to_it(self):
        self.assertEqual(self.behind_helper("operator", "show").returncode, 1)
        self.give_identity()
        self.assertEqual(self.behind_helper("operator", "show", check=True).stdout.strip(),
                         "Kiroshi Person <kiroshi@example.test>")
        refused = self.behind_helper("operator", "set", "person")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("Use my identity", refused.stderr)
        self.behind_helper("operator", "set", "--from", "test-thread", thread="other-thread", check=True)

    def test_behind_git_identity_terminals_and_automation_keep_the_shims_rules(self):
        blocked = self.behind_helper("commit", "--allow-empty", "-m", "blocked", thread=None)
        self.assertIn("requires an operator", blocked.stderr)
        self.behind_helper("person", "commit", "--allow-empty", "-qm", "named", thread=None, check=True)
        self.assertIn("Selected Person", self.last_commit())
        self.behind_helper("commit", "--allow-empty", "-qm", "unattended", thread=None,
                           settings={"OPERATOR": "automation"}, check=True)
        self.assertIn("bot <bot@example.test>", self.last_commit())

    def test_automation_commits_and_pulls_outside_threads(self):
        settings = {"OPERATOR": "automation", "EXPECT_CLEARED_SELECTORS": "yes"}
        self.run_git("commit", "--allow-empty", "-qm", "by automation", settings=settings, check=True)
        self.assertEqual(
            self.run_git("log", "-1", "--format=%an %cn", check=True).stdout.strip(), "bot bot",
        )
        self.run_git("push", "-q", "origin", "main", settings=settings, check=True)
        self.run_git("reset", "-q", "--hard", "HEAD~1", check=True)
        legacy = {"GIT_OPERATOR": "automation", "EXPECT_CLEARED_SELECTORS": "yes"}
        result = self.run_git("pull", "-q", "--rebase", "origin", "main", settings=legacy)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.run_git("log", "-1", "--format=%s", check=True).stdout.strip(), "by automation",
        )

    def test_automation_is_refused_in_unregistered_and_registered_threads(self):
        for registered in (False, True):
            if registered:
                self.run_git("operator", "set", "person", thread=True, check=True)
            for selector in ("OPERATOR", "GIT_OPERATOR"):
                with self.subTest(registered=registered, selector=selector):
                    result = self.run_git("status", thread=True, settings={selector: "automation"})
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn("is refused inside a T3 thread", result.stderr)

    def test_automation_subcommand_runs_template_commands(self):
        # toha's repo and project hooks call the App explicitly, including from T3.
        for context in ("terminal", "unregistered", "registered"):
            with self.subTest(context=context):
                thread = context != "terminal"
                if context == "registered":
                    self.run_git("operator", "set", "person", thread=True, check=True)
                bare = self.root / f"{context}.git"
                checkout = self.root / f"checkout-{context}"
                branch = f"fixture/{context}"
                commands = (
                    ("automation", "clone", "-q", "--bare", str(self.remote), str(bare)),
                    ("-C", str(bare), "automation", "fetch", "-q", "origin"),
                    ("-C", str(bare), "worktree", "add", "-q", "--orphan", "-b", branch, str(checkout)),
                    ("-C", str(checkout), "automation", "commit", "--allow-empty", "-qm", f"Initialize {branch}"),
                    ("-C", str(checkout), "automation", "push", "-q", "--set-upstream", "origin", branch),
                )
                for args in commands:
                    result = self.run_git(*args, thread=thread)
                    self.assertEqual(result.returncode, 0, f"{args}: {result.stderr}")
                result = self.run_git(
                    "-C", str(self.remote), "log", "-1", "--format=%an|%ae|%cn|%ce", branch, check=True,
                )
                self.assertEqual(result.stdout.strip(), "bot|bot@example.test|bot|bot@example.test")

    def test_ssh_guard_allows_reads_and_blocks_publication(self):
        ssh = self.bin / "ssh"
        ssh.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        ssh.chmod(0o755)
        for remote_command in ("git-upload-pack 'repo'", "git-upload-archive 'repo'", None):
            args = ["git@example.test"] if remote_command else ["-G", "git@example.test"]
            if remote_command:
                args.append(remote_command)
            result = subprocess.run(
                [str(self.bin / "git-ssh-guard"), *args], env=self.env, text=True, capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        for remote_command in ("git-receive-pack 'repo'", "/usr/bin/git-receive-pack 'repo'", "git receive-pack 'repo'"):
            result = subprocess.run(
                [str(self.bin / "git-ssh-guard"), "git@example.test", remote_command],
                env=self.env, text=True, capture_output=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("operator", result.stderr)
            self.assertEqual(result.stdout, "")
        for settings in (
            {"OPERATOR": "person"},
            {"GIT_OPERATOR": "person"},
            {"OPERATOR": "", "GIT_OPERATOR": "person"},
        ):
            with self.subTest(settings=settings):
                result = subprocess.run(
                    [str(self.bin / "git-ssh-guard"), "git@example.test", "git-receive-pack 'repo'"],
                    env={**self.env, **settings}, text=True, capture_output=True, timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("git-receive-pack 'repo'", result.stdout)


if __name__ == "__main__":
    unittest.main()
