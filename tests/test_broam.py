"""Broam: Antigravity's hook group in ~/.gemini/config/hooks.json, and the script that joins the workspace (docs/broam.md)."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


REPO = Path(__file__).resolve().parents[1]
TEMPLATE = REPO / "dot_gemini/config/modify_hooks.json"
KEEP = REPO / "run_before_keep-broam-command.sh"
SETTINGS_TEMPLATE = REPO / "dot_t3/private_userdata/modify_private_settings.json"
SPEC = importlib.util.spec_from_file_location("setup_broam", REPO / "run_after_setup-broam.py")
script = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(script)

ADDRESS = "https://broam.example.com"
# Stands in for the package's CLI: notes how it was called and what the key files held, changes T3 Code's settings as the real
# one does, and ends as the test wants. With `.silent` it leaves T3 Code's settings alone and ends well all the same. From
# 0.1.3 on (LATER) T3 Code's settings name a launcher, and with `.refuses` T3 Code does not do its part, which ends with 3.
CLI = """
const fs = require("node:fs"), crypto = require("node:crypto");
const [command, ...given] = process.argv.slice(2);
const counted = ["claudeAgent", "work"], unknown = given.map((one) => one.match(/^--key-file=([^=]+)=/)?.[1]).find((name) => name && !counted.includes(name));
if (unknown) {
  console.error(process.env.REFUSAL ?? `\u2717 Unknown provider instance "${unknown}" for --key-file. Installed: ${counted.join(", ")}. Nothing was changed.`);
  process.exit(2);
}
const keys = given.filter((one) => one.startsWith("--key-file=")).map((one) => one.split("="));
fs.appendFileSync(process.env.CALLS, JSON.stringify({ command, given: given.filter((one) => !one.startsWith("--key-file=")),
  keys: Object.fromEntries(keys.map(([, name, file]) => [name, fs.readFileSync(file, "utf8")])),
  private: keys.every(([, , file]) => (fs.statSync(file).mode & 0o077) === 0 && fs.statSync(file).isFile()) }) + "\\n");
if (fs.existsSync(process.env.CALLS + ".fails")) process.exit(1);
if (command === "setup") { fs.mkdirSync(process.env.HOME + "/.config/broam", { recursive: true }); fs.writeFileSync(process.env.HOME + "/.config/broam/hook.yml", "token: x"); }
const file = process.env.HOME + "/.t3/userdata/settings.json";
const settings = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, "utf8")) : {}, servers = settings.mcpServers ??= {};
if (fs.existsSync(process.env.CALLS + ".during")) { fs.renameSync(process.env.CALLS + ".during", process.env.CALLS + ".ran"); require("node:child_process").execFileSync("sh", [process.env.CALLS + ".ran"]); }
const own = process.env.HOME + "/.local/share/broam", launcher = own + "/broam-tools.sh";
const ours = (one) => one?.transport && (one.transport.args[0].startsWith("/usr/local/lib/broam/") || (LATER && one.transport.args[0] === launcher));
if (LATER && (fs.existsSync(process.env.CALLS + ".refuses") || (command === "setup" && servers.broam && !ours(servers.broam)))) process.exit(3);
if (LATER && command === "setup" && !fs.existsSync(process.env.CALLS + ".silent")) {
  const hook = crypto.createHash("sha256").update(HOOK).digest("hex").slice(0, 16);
  fs.mkdirSync(own, { recursive: true });
  fs.writeFileSync(launcher, `#!/bin/sh\\nexec /opt/node/bin/node /usr/local/lib/broam/broam-hook-${hook}.mjs mcp\\n`);
}
if (LATER && command === "setup" && servers.broam?.transport.args[0] !== launcher) console.log("! Claude has work in the background in this thread:\\n    A busy thread");
if (!fs.existsSync(process.env.CALLS + ".silent")) {
  if (command === "remove") { if (ours(servers.broam)) delete servers.broam; }
  else if (LATER) servers.broam = { enabled: servers.broam?.enabled ?? true, transport: { type: "stdio", command: "/bin/sh", args: [launcher], env: [] } };
  else if (!servers.broam || servers.broam.transport) {
    const hook = crypto.createHash("sha256").update(HOOK).digest("hex").slice(0, 16);
    servers.broam = { enabled: servers.broam?.enabled ?? true, transport: { type: "stdio", command: "node", args: [`/usr/local/lib/broam/broam-hook-${hook}.mjs`, "mcp"], env: [] } };
  }
  fs.mkdirSync(require("node:path").dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(settings));
}
"""


def no_waiting(sleep):
    """Call this where the script waits. Not time.sleep itself, which subprocess also uses in some versions of Python."""
    return patch.object(script, "time", SimpleNamespace(sleep=sleep))


class Installed(unittest.TestCase):
    """What workspace-ansible installs, in a temporary folder."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="broam-test-")))
        self.home = self.root / "home"
        self.package = self.root / "usr/local/share/broam-hook/current/dist"
        self.settings = self.root / "etc/broam/hook.yml"
        self.hooks = self.root / "usr/local/lib/broam"
        self.claude = self.root / "etc/claude-code/managed-settings.d/broam.json"
        self.home.mkdir()

    def install(self, content="hook", later=False):
        """`later` is for what 0.1.3 and every version after it does."""
        for folder in (self.package, self.settings.parent, self.hooks, self.claude.parent):
            folder.mkdir(parents=True, exist_ok=True)
        (self.package / "cli.mjs").write_text('import { createRequire } from "node:module"; const require = createRequire(import.meta.url);' + f"const HOOK = {json.dumps(content)}, LATER = {json.dumps(later)};" + CLI)
        (self.package / "hook.mjs").write_text(content)
        self.settings.write_text(f'broam-url: "{ADDRESS}"\n')
        hook = self.hooks / f"broam-hook-{hashlib.sha256(content.encode()).hexdigest()[:16]}.mjs"
        hook.write_text(content)
        self.claude.write_text(json.dumps({"command": f"node /usr/local/lib/broam/{hook.name} begin claude-code"}))
        return hook

    def keep(self):
        """What chezmoi runs before it writes any file."""
        script = KEEP.read_text()
        for path in ("/usr/local/", "/etc/broam/"):
            self.assertIn(path, script)
            script = script.replace(path, f"{self.root}{path}")
        result = subprocess.run(["sh", "-c", script], env={**os.environ, "HOME": str(self.home)}, capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout + result.stderr, "")


@unittest.skipUnless(shutil.which("chezmoi"), "chezmoi is not installed")
class AntigravityGroupTests(Installed):
    def render(self, text):
        template = self.root / "template"
        source = TEMPLATE.read_text().replace("joinPath .chezmoi.homeDir", f'joinPath "{self.home}"')
        for path in ("/usr/local/", "/etc/broam/"):
            self.assertIn(path, source)
            source = source.replace(path, f"{self.root}{path}")
        template.write_text(source)
        return subprocess.run(["chezmoi", "execute-template", "--with-stdin", "--file", str(template)],
                              input=text, capture_output=True, text=True, check=True).stdout

    def group(self, hook):
        entry = lambda moment: [{"type": "command", "command": f"node {hook} {moment} antigravity", "timeout": 10}]
        return {"enabled": True, "PreInvocation": entry("begin"), "PostInvocation": entry("end")}

    def test_without_broam_only_the_operator_hook_is_there(self):
        first = self.render("")
        self.assertEqual(list(json.loads(first)), ["wyrd"])
        self.assertEqual(self.render(first), first)

    def test_adds_the_entries_of_setup_once_and_keeps_every_other_group(self):
        hook = self.install()
        first = self.render('{"mine": {"enabled": true}}')
        self.assertEqual(json.loads(first)["broam-hook"], self.group(hook))
        self.assertEqual(set(json.loads(first)), {"mine", "wyrd", "broam-hook"})
        self.assertEqual(self.render(first), first)

    def test_an_upgrade_names_the_new_file_and_stays_switched_off(self):
        before = json.loads(self.render(json.dumps({"broam-hook": self.group(self.install("one"))})))
        before["broam-hook"]["enabled"] = False
        after = json.loads(self.render(json.dumps(before)))["broam-hook"]
        self.assertEqual(after, {**self.group(self.install("one")), "enabled": False})
        self.assertEqual(json.loads(self.render(json.dumps(before)))["broam-hook"]["enabled"], False)
        hook = self.install("two")
        self.assertEqual(json.loads(self.render(json.dumps(before)))["broam-hook"], {**self.group(hook), "enabled": False})

    def install(self, content="hook"):
        hook = super().install(content)
        self.keep()
        return hook

    def joined_before(self):
        command = self.home / ".t3/userdata/broam-hook/cli.mjs"
        command.parent.mkdir(parents=True, exist_ok=True)
        command.touch()

    def test_no_group_without_the_command_that_takes_it_out(self):
        self.install()
        shutil.rmtree(self.home / ".t3")
        self.assertEqual(list(json.loads(self.render(""))), ["wyrd"])

    def test_a_first_apply_that_stops_after_the_group_can_still_be_taken_back(self):
        self.install()
        first = self.render("")
        self.assertIn("broam-hook", json.loads(first))
        for folder in ("usr", "etc"):
            shutil.rmtree(self.root / folder)
        self.assertEqual(list(json.loads(self.render(first))), ["wyrd"])

    def test_takes_the_group_out_when_the_hook_is_gone(self):
        self.joined_before()
        hook = self.install()
        first = self.render("")
        for gone in (hook, self.settings):
            with self.subTest(gone=gone.name):
                kept = gone.read_text()
                gone.unlink()
                self.assertEqual(list(json.loads(self.render(first))), ["wyrd"])
                gone.write_text(kept)

    def test_a_group_that_is_switched_off_stays_while_only_the_package_is_missing(self):
        self.joined_before()
        off = {"broam-hook": {**self.group(self.install()), "enabled": False}}
        shutil.rmtree(self.package)
        self.assertEqual(json.loads(self.render(json.dumps(off)))["broam-hook"], off["broam-hook"])
        self.settings.unlink()
        self.assertEqual(list(json.loads(self.render(json.dumps(off)))), ["wyrd"])

    def test_points_a_group_that_setup_moved_to_its_own_copy_back_to_the_machines_hook(self):
        self.joined_before()
        hook = self.install()
        for enabled in (False, True):
            moved = {**self.group(f"{self.home}/.local/share/broam/broam-hook-0123456789abcdef.mjs"), "enabled": enabled}
            moved = json.loads(json.dumps(moved).replace("node ", "/opt/node/bin/node "))
            with self.subTest(enabled=enabled):
                self.assertEqual(json.loads(self.render(json.dumps({"broam-hook": moved})))["broam-hook"], {**self.group(hook), "enabled": enabled})

    def test_leaves_the_group_of_a_setup_by_hand_where_there_was_never_an_address(self):
        for folder in ("/usr/local/lib/broam", f"{self.home}/.local/share/broam"):
            by_hand = {"broam-hook": self.group(f"{folder}/broam-hook-0123456789abcdef.mjs")}
            self.assertEqual(json.loads(self.render(json.dumps(by_hand)))["broam-hook"], by_hand["broam-hook"])

    def test_leaves_a_group_that_somebody_else_wrote(self):
        by_hand = {"enabled": True, "PreInvocation": [{"type": "command", "timeout": 10,
                   "command": "/usr/bin/node /home/me/.local/share/broam/broam-hook-0123456789abcdef.mjs begin antigravity"}]}
        for installed in (False, True):
            with self.subTest(installed=installed):
                hook = self.install() if installed else self.joined_before() or "/x"
                for theirs in (by_hand, {**self.group(hook), "Stop": []}, "text"):
                    self.assertEqual(json.loads(self.render(json.dumps({"broam-hook": theirs})))["broam-hook"], theirs)

    def test_t3_settings_keep_broams_tools_as_a_person_left_them(self):
        tools = {"enabled": False, "transport": {"type": "stdio", "command": "node", "args": ["/x", "mcp"], "env": []}}
        rendered = subprocess.run(["chezmoi", "execute-template", "--with-stdin", "--file", str(SETTINGS_TEMPLATE)],
                                  input=json.dumps({"mcpServers": {"broam": tools}}), capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(rendered)["mcpServers"]["broam"], tools)
        self.assertNotIn("broam", SETTINGS_TEMPLATE.read_text().lower())


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class SetupTests(Installed):
    def setUp(self):
        super().setUp()
        self.calls = self.root / "calls"
        programs = self.root / "bin"
        programs.mkdir()
        for name in ("claude", "codex", "agy", "key"):
            (programs / name).write_text("#!/bin/sh\nprintf dummy-key\n")
            (programs / name).chmod(0o755)
        self.enterContext(patch.multiple(script, PACKAGE=self.package, MACHINE_SETTINGS=self.settings, CLAUDE_HOOKS=self.claude,
                                         KEY_COMMAND=[str(programs / "key")], FIRST_WAIT=0.05, LONGEST_WAIT=0.05))
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "CALLS": str(self.calls),
                                                  "PATH": f"{programs}:{os.environ['PATH']}"}))

    def made(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()] if self.calls.exists() else []

    def apply(self):
        self.keep()
        with contextlib.redirect_stdout(io.StringIO()), patch.object(script, "in_background", lambda work: work()):
            script.main()

    def t3_settings(self, settings):
        path = self.home / ".t3/userdata/settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings))

    def tools(self):
        return json.loads((self.home / ".t3/userdata/settings.json").read_text())["mcpServers"].get("broam")

    def during(self, command):
        """Something that happens while `broam-hook` runs."""
        Path(f"{self.calls}.during").write_text(command)

    def gone(self):
        """The address is taken away and the workspace is rebuilt: only what is mounted from outside is left."""
        for folder in (self.root / "usr", self.root / "etc", self.home / ".config", self.home / ".local"):
            shutil.rmtree(folder, ignore_errors=True)

    def test_does_nothing_without_the_package(self):
        self.apply()
        self.assertEqual(self.made(), [])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_joins_once_with_a_key_that_only_exists_in_memory(self):
        self.install()
        self.apply()
        self.apply()
        self.assertEqual(self.made(), [{"command": "setup", "given": [ADDRESS, "--no-color"], "private": True,
                                        "keys": {"claudeAgent": "dummy-key", "work": "dummy-key"}}])
        for path in self.root.rglob("*"):
            if path.is_file() and path.parent.name != "bin" and path != self.calls:
                self.assertNotIn(b"dummy-key", path.read_bytes(), path)

    def test_joins_again_after_an_upgrade_another_address_or_a_rebuild(self):
        self.install()
        self.apply()
        self.install("a later hook")
        self.apply()
        self.assertEqual(len(self.made()), 2)
        self.settings.write_text('broam-url: "https://other.example.com"\n')
        self.apply()
        self.assertEqual(self.made()[-1]["given"][0], "https://other.example.com")
        (self.home / ".config/broam/hook.yml").unlink()
        self.apply()
        self.assertEqual(len(self.made()), 4)

    def test_says_why_when_broam_does_not_tell_which_agents_it_counts(self):
        self.install()
        with patch.dict(os.environ, {"REFUSAL": "https://broam.example.com does not answer. Nothing was changed."}), \
                no_waiting(Mock(side_effect=InterruptedError)), self.assertRaises(InterruptedError):
            self.apply()
        self.assertEqual(self.made(), [])
        self.assertIn("does not answer", (script.state_folder() / "broam.log").read_text())

    def test_a_new_antigravity_profile_gets_our_hooks_before_setup_writes_its_own(self):
        self.install()
        shared = self.home / ".gemini/config/hooks.json"
        shared.parent.mkdir(parents=True)
        shared.write_text('{"wyrd": {}}')
        profiles = self.home / ".t3/userdata/providers/antigravity"
        file = lambda name: profiles / hashlib.sha256(name.encode()).hexdigest() / "config/hooks.json"
        on = {"driver": "antigravity", "enabled": True}
        self.t3_settings({"providers": {"antigravity": {"enabled": True}, "codex": {"enabled": True}}, "providerInstances": {
            "empty": on, "theirs": on, "nested": {"driver": "antigravity", "config": {"enabled": True}},
            "off": {**on, "enabled": False}, "unset": {"driver": "antigravity"}, "other": {"driver": "codex", "enabled": True}}})
        for name, content in (("empty", ""), ("theirs", "{}")):
            file(name).parent.mkdir(parents=True)
            file(name).write_text(content)
        self.apply()
        for name in ("antigravity", "empty", "nested"):
            self.assertEqual(file(name).readlink(), shared, name)
        self.assertEqual(file("theirs").read_text(), "{}")
        self.assertFalse(file("theirs").is_symlink())
        self.assertEqual(len(list(profiles.iterdir())), 4)
        self.assertEqual(shared.read_text(), '{"wyrd": {}}')
        # one that comes after the workspace has joined
        self.t3_settings({"mcpServers": {"broam": self.tools()}, "providerInstances": {"later": on}})
        self.apply()
        self.assertEqual(len(self.made()), 1)
        self.assertEqual(file("later").readlink(), shared)

    def test_does_not_join_without_the_command_that_takes_broam_out(self):
        self.install()
        with patch.object(self, "keep"), no_waiting(Mock(side_effect=InterruptedError)), self.assertRaises(InterruptedError):
            self.apply()
        self.assertEqual(self.made(), [])
        self.assertIn("is missing", (script.state_folder() / "broam.log").read_text())

    def test_tries_until_broam_answers_and_stops_when_the_address_goes(self):
        self.install()
        fails = Path(f"{self.calls}.fails")
        fails.touch()
        tries = []
        with no_waiting(lambda _: tries.append(1) or (len(tries) == 3 and fails.unlink())):
            self.apply()
        self.assertEqual(len(self.made()), 4)
        fails.touch()
        self.install("a later hook")
        with no_waiting(lambda _: (self.settings.unlink(), fails.unlink())):
            self.apply()
        self.assertEqual([call["command"] for call in self.made()[4:]], ["setup", "remove"])
        self.assertTrue(script.settled())

    def test_an_apply_does_not_wait_and_a_second_one_starts_no_other(self):
        self.install()
        self.keep()
        fails = Path(f"{self.calls}.fails")
        fails.touch()
        with contextlib.redirect_stdout(io.StringIO()):
            started = time.monotonic()
            script.main()
            script.main()
        self.assertLess(time.monotonic() - started, 5)
        fails.unlink()
        joined = self.home / ".local/state/broam/joined.json"
        while not joined.exists() and time.monotonic() - started < 20:
            time.sleep(0.05)
        self.assertTrue(joined.exists())
        self.assertEqual((self.home / ".local/state/broam/broam.log").read_text(), "")

    def test_tries_again_when_t3_code_did_not_get_the_tools(self):
        self.install()
        silent = Path(f"{self.calls}.silent")
        silent.touch()
        with no_waiting(lambda _: None):
            self.apply()
        self.assertEqual(len(self.made()), script.UNCONFIRMED_TRIES)  # and not for ever
        silent.unlink()
        self.apply()
        self.assertTrue(script.settled())
        self.assertTrue(self.tools()["enabled"])

    def test_a_server_of_somebody_else_under_broams_name_is_no_reason_to_try_again(self):
        self.install()
        theirs = {"url": "https://example.com/mcp"}
        self.t3_settings({"mcpServers": {"broam": theirs}})
        self.apply()
        self.assertEqual(len(self.made()), 1)
        self.assertEqual(self.tools(), theirs)

    def test_knows_the_entries_of_setup(self):
        name = "broam-hook-0123456789abcdef.mjs"
        launcher = self.home / ".local/share/broam/broam-tools.sh"
        entry = {"transport": {"command": "/bin/sh", "args": [str(launcher)], "env": []}}
        self.assertEqual(script.hook_of(entry), "broam-tools.sh")  # after a rebuild, which deletes the launcher
        launcher.parent.mkdir(parents=True)
        launcher.write_text(f"#!/bin/sh\nexec /opt/node /usr/local/lib/broam/{name} mcp\n")
        self.assertEqual(script.hook_of(entry), name)
        for changed in ({"command": "/bin/bash"}, {"args": [str(launcher), "more"]}, {"args": ["/opt/theirs/broam-tools.sh"]}, {"env": [{"name": "A", "value": "b"}]}):
            with self.subTest(changed=changed):
                self.assertIsNone(script.hook_of({"transport": {**entry["transport"], **changed}}))
        for args, expected in (([f"/usr/local/lib/broam/{name}", "mcp"], name), ([f"{self.home}/.local/share/broam/{name}", "mcp"], name),
                               ([f"/opt/theirs/{name}", "mcp"], None), ([f"/usr/local/lib/broam/{name}", "mcp", "more"], None), ("text", None)):
            with self.subTest(args=args):
                self.assertEqual(script.hook_of({"transport": {"command": "node", "args": args}}), expected)
        self.assertIsNone(script.hook_of({"transport": {"command": "node", "args": [f"/usr/local/lib/broam/{name}", "mcp"], "env": [{"name": "A", "value": "b"}]}}))
        self.assertIsNone(script.hook_of(None))
        self.assertIsNone(script.hook_of({"url": "https://example.com/mcp"}))

    def test_an_upgrade_while_setup_runs_is_joined_too(self):
        self.install("a later hook")
        kept = script.leaving_command()
        later = [(path, path.read_bytes()) for path in (*self.package.iterdir(), self.claude)]
        self.install()
        for path, content in later:
            Path(f"{path}.later").write_bytes(content)
        self.during("".join(f"mv '{path}.later' '{path}'\n" for path, _ in later) + f"cp '{self.package}/cli.mjs' '{kept}'")
        self.apply()
        self.assertEqual(len(self.made()), 2)
        self.assertEqual(json.loads((script.state_folder() / "joined.json").read_text()), script.wanted())
        self.assertEqual(script.wanted()["hook"], hashlib.sha256(b"a later hook").hexdigest())

    def test_an_address_that_goes_while_setup_runs_is_left_by_the_same_process(self):
        self.install()
        self.during(f"rm '{self.settings}'")
        with script.only_one() as mine:  # an apply meanwhile finds the lock taken and does nothing itself
            self.assertTrue(mine)
            script.settle()
            self.assertEqual(self.made(), [])
        self.apply()
        self.assertEqual([call["command"] for call in self.made()], ["setup", "remove"])
        self.assertIsNone(self.tools())
        self.assertTrue(script.settled())

    def test_an_address_that_comes_back_while_broam_is_taken_out_is_joined_by_the_same_process(self):
        self.install()
        self.apply()
        self.settings.rename(f"{self.settings}.away")
        self.during(f"mv '{self.settings}.away' '{self.settings}'")
        self.apply()
        self.assertEqual([call["command"] for call in self.made()], ["setup", "remove", "setup"])
        self.assertTrue(script.settled())
        self.assertTrue(script.leaving_command().exists())
        self.assertIsNotNone(self.tools())

    def test_takes_broam_out_after_a_rebuild_without_the_package(self):
        self.install()
        self.t3_settings({"mcpServers": {"mine": {"enabled": True}}})
        self.apply()
        self.assertIsNotNone(self.tools())
        self.gone()
        self.apply()
        self.apply()
        self.assertEqual([call["command"] for call in self.made()], ["setup", "remove"])
        self.assertIsNone(self.tools())
        self.assertFalse((self.home / ".t3/userdata/broam-hook").exists())
        self.assertFalse((self.home / ".local/state/broam/joined.json").exists())

    def test_tries_again_to_take_broam_out(self):
        self.install()
        self.apply()
        self.gone()
        silent = Path(f"{self.calls}.silent")
        silent.touch()
        waits = []
        def sleep(seconds):
            waits.append(seconds)
            if len(self.made()) == 12:  # T3 Code takes changes again, after more tries than joining would get
                silent.unlink(missing_ok=True)
        with no_waiting(sleep):
            self.apply()
        self.assertGreater(len(self.made()), 12)
        self.assertIsNone(self.tools())
        self.assertTrue(script.settled())

    def log(self):
        return (script.state_folder() / "broam.log").read_text()

    def test_joins_updates_and_leaves_with_the_later_version(self):
        self.install()
        self.apply()
        self.install("the later hook", later=True)
        self.apply()
        self.apply()
        self.assertEqual(self.tools()["transport"]["args"], [f"{self.home}/.local/share/broam/broam-tools.sh"])
        self.assertIn("A busy thread", self.log())
        self.install("one after it", later=True)
        self.apply()
        self.assertEqual(len(self.made()), 3)
        self.assertEqual(script.leaving_command().read_bytes(), (self.package / "cli.mjs").read_bytes())
        self.assertEqual(script.hook_of(self.tools()), script.hook_name(script.wanted()))
        self.gone()
        self.apply()
        self.assertEqual([call["command"] for call in self.made()], ["setup"] * 3 + ["remove"])
        self.assertIsNone(self.tools())
        self.assertFalse(script.leaving_command().exists())

    def test_gives_up_when_t3_code_refuses_until_the_next_apply(self):
        refuses = Path(f"{self.calls}.refuses")
        self.install(later=True)
        refuses.touch()
        with no_waiting(lambda _: None):
            self.apply()
            self.assertEqual(len(self.made()), script.UNCONFIRMED_TRIES)
            self.assertIn("Gave up after 5 tries", self.log())
            self.assertFalse(script.settled())
        refuses.unlink()
        self.apply()
        self.assertTrue(script.settled())
        (script.state_folder() / "joined.json").unlink()
        refuses.touch()
        with no_waiting(lambda _: None):
            self.apply()
        self.assertFalse(script.settled())  # although T3 Code's settings have the right entry from before
        self.gone()
        before = len(self.made())
        with no_waiting(lambda _: None):
            self.apply()
        self.assertEqual(len(self.made()) - before, script.UNCONFIRMED_TRIES + 1)  # the first does not wait for the background
        self.assertIn("Gave up after 5 tries", self.log())
        self.assertTrue(script.leaving_command().exists())
        refuses.unlink()
        self.apply()
        self.assertTrue(script.settled())
        self.assertIsNone(self.tools())

    def test_the_log_keeps_the_threads_that_setup_named_while_it_tries_again(self):
        self.install(later=True)
        silent = Path(f"{self.calls}.silent")
        silent.touch()
        fails = Path(f"{self.calls}.fails")
        tries = []
        def sleep(_):
            tries.append(1)
            if len(tries) == 1:  # the next one fails, and the one after it has nothing to name
                fails.touch()
                self.t3_settings({"mcpServers": {"broam": {"enabled": True, "transport": {"type": "stdio", "command": "/bin/sh", "env": [],
                                 "args": [f"{self.home}/.local/share/broam/broam-tools.sh"]}}}})
            else:
                fails.unlink(missing_ok=True)
                silent.unlink(missing_ok=True)
        with no_waiting(lambda seconds: None if seconds == 0.2 else sleep(seconds)):
            self.apply()
        self.assertEqual(len(self.made()), 3)
        self.assertTrue(script.settled())
        self.assertEqual(self.log().count("A busy thread"), 1)
        self.assertNotIn("could not run", self.log())

    def test_a_server_of_somebody_else_is_no_reason_to_try_again_with_the_later_version_either(self):
        self.install(later=True)
        theirs = {"enabled": True, "transport": {"type": "stdio", "command": "theirs", "args": ["x"], "env": []}}
        self.t3_settings({"mcpServers": {"broam": theirs}})
        self.apply()
        self.assertEqual(len(self.made()), 1)
        self.assertTrue(script.settled())
        self.assertEqual(self.tools(), theirs)

    def test_waits_until_the_kept_command_and_claudes_hook_are_those_of_the_installed_version(self):
        self.install()
        self.apply()
        self.install("the later hook", later=True)
        kept, claude = script.leaving_command(), self.claude.read_text()
        for file, other, reason in ((kept, "another version", "is not that of the installed version"),
                                    (self.claude, claude.replace("broam-hook-", "broam-hook-0"), "would add a second one"), (self.claude, None, "would add a second one")):
            with self.subTest(file=file.name, other=other):
                shutil.copy(self.package / "cli.mjs", kept)
                self.claude.write_text(claude)
                file.write_text(other) if other else file.unlink()
                with patch.object(self, "keep"), no_waiting(Mock(side_effect=InterruptedError)), self.assertRaises(InterruptedError):
                    self.apply()
                self.assertIn(reason, self.log())
                self.assertEqual(len(self.made()), 1)
        self.claude.write_text(claude)
        self.apply()
        self.assertEqual(len(self.made()), 2)

    def test_a_try_stays_with_one_version_when_the_playbook_switches_to_another(self):
        self.install("the later hook", later=True)
        claude = self.claude.read_text()
        current = self.package.parent
        current.rename(current.parent / "later")
        self.install()
        current.rename(current.parent / "first")
        current.symlink_to("first")
        ran, run = [], subprocess.run

        def switching(command, *given, **options):
            if command == script.KEY_COMMAND and not ran:  # after the question which agents there are, and before `setup`
                current.unlink()
                current.symlink_to("later")
            if "setup" in command and "/dev/null" not in command[-1]:
                ran.append((Path(command[1]).parts[-3], script.hook_name(script.wanted(Path(command[1]).parent)) in self.claude.read_text()))
            return run(command, *given, **options)

        def playbook_goes_on(_):
            self.assertIn("is not that of the installed version", self.log())
            self.claude.write_text(claude)
            self.keep()

        with patch.object(script.subprocess, "run", switching), no_waiting(playbook_goes_on):
            self.apply()
        self.assertEqual(ran, [("first", True), ("later", True)])
        self.assertTrue(script.settled())

    def test_a_change_during_the_last_try_is_not_given_up(self):
        self.install(later=True)
        refuses = Path(f"{self.calls}.refuses")
        refuses.touch()
        tries = []

        def sleep(_):
            tries.append(1)
            if len(tries) == script.UNCONFIRMED_TRIES - 1:
                self.during(f"rm '{self.settings}' '{refuses}'; exit 0")

        with no_waiting(lambda seconds: None if seconds == 0.2 else sleep(seconds)):
            self.apply()
        self.assertEqual([call["command"] for call in self.made()], ["setup"] * script.UNCONFIRMED_TRIES + ["remove"])
        self.assertTrue(script.settled())
        self.assertFalse(script.leaving_command().exists())
        self.assertNotIn("Gave up", self.log())

    def test_a_change_between_the_tries_starts_to_count_anew(self):
        self.install(later=True)
        Path(f"{self.calls}.refuses").touch()
        self.during(f"""echo 'broam-url: "https://other.example.com"' > '{self.settings}'""")
        with no_waiting(lambda _: None):
            self.apply()
        self.assertEqual([call["given"][0] for call in self.made()], [ADDRESS] + ["https://other.example.com"] * 5)

    def test_a_change_during_the_wait_starts_to_count_anew(self):
        self.install(later=True)
        Path(f"{self.calls}.refuses").touch()

        def sleep(_):
            if len(self.made()) == script.UNCONFIRMED_TRIES - 1:
                self.settings.write_text('broam-url: "https://other.example.com"\n')

        with no_waiting(lambda seconds: None if seconds == 0.2 else sleep(seconds)):
            self.apply()
        self.assertEqual([call["given"][0] for call in self.made()], [ADDRESS] * 4 + ["https://other.example.com"] * 5)

    def test_each_try_counts_for_what_it_did(self):
        self.install(later=True)
        Path(f"{self.calls}.refuses").touch()
        attempt = script.attempt

        def changed_before_the_fifth(*given):
            if len(self.made()) == script.UNCONFIRMED_TRIES - 1:
                self.settings.write_text('broam-url: "https://other.example.com"\n')
            return attempt(*given)

        with patch.object(script, "attempt", changed_before_the_fifth), no_waiting(lambda _: None):
            self.apply()
        self.assertEqual([call["given"][0] for call in self.made()], [ADDRESS] * 5 + ["https://other.example.com"] * 5)

    def test_says_when_the_version_can_be_replaced(self):
        def says():
            with contextlib.redirect_stdout(io.StringIO()) as said:
                good = script.ready()
            self.assertEqual(said.getvalue().startswith("ready"), good)
            return good

        self.assertFalse(says())
        self.install()
        self.assertFalse(says())
        self.apply()
        self.assertTrue(says())
        with script.only_one():
            self.assertFalse(says())
        self.settings.write_text('broam-url: "https://other.example.com"\n')
        self.assertFalse(says())
        self.apply()
        self.assertTrue(says())
        self.install("the later hook", later=True)
        self.assertFalse(says())
        self.apply()
        shutil.rmtree(self.home / ".config")
        self.assertFalse(says())
        self.settings.unlink()
        self.assertFalse(says())
        self.assertEqual(len(self.made()), 3)

    def test_going_back_to_the_address_before_joins_again_when_the_other_was_refused(self):
        self.install(later=True)
        self.apply()
        self.settings.write_text('broam-url: "https://other.example.com"\n')
        refuses = Path(f"{self.calls}.refuses")
        refuses.touch()
        with no_waiting(lambda _: None):
            self.apply()
        refuses.unlink()
        self.settings.write_text(f'broam-url: "{ADDRESS}"\n')
        self.apply()
        self.assertEqual([call["given"][0] for call in self.made()], [ADDRESS] + ["https://other.example.com"] * 5 + [ADDRESS])
        self.assertTrue(script.settled())

    def test_a_change_right_after_giving_up_gets_all_its_tries_and_no_more(self):
        self.install(later=True)
        Path(f"{self.calls}.refuses").touch()
        free, only_one = [], script.only_one

        @contextlib.contextmanager
        def changed_before_it_is_free():
            with only_one() as mine:
                yield mine
                if not free:
                    self.settings.write_text('broam-url: "https://other.example.com"\n')
                free.append(mine)

        with patch.object(script, "only_one", changed_before_it_is_free), no_waiting(lambda _: None):
            self.apply()
        self.assertEqual([call["given"][0] for call in self.made()], [ADDRESS] * 5 + ["https://other.example.com"] * 5)

    def test_settings_that_cannot_be_read_do_not_show_that_broam_is_out(self):
        self.install()
        self.apply()
        self.gone()
        Path(f"{self.calls}.silent").touch()
        settings = self.home / ".t3/userdata/settings.json"
        whole = settings.read_text()
        with patch.object(script, "in_background", lambda work: None), no_waiting(lambda _: settings.write_text(whole[:-5])), \
                contextlib.redirect_stdout(io.StringIO()):
            script.main()
        self.assertFalse(script.settled())
        self.assertTrue(script.leaving_command().exists())

    def test_leaves_a_setup_by_hand_alone_where_there_was_never_an_address(self):
        by_hand = {"mcpServers": {"broam": {"enabled": True, "transport": {"type": "stdio", "command": "node", "env": [],
                   "args": ["/usr/local/lib/broam/broam-hook-0123456789abcdef.mjs", "mcp"]}}}}
        self.t3_settings(by_hand)
        self.apply()
        self.assertEqual(self.made(), [])
        self.assertEqual(self.tools(), by_hand["mcpServers"]["broam"])

    def test_keeps_everything_while_only_the_package_is_missing(self):
        self.install()
        self.apply()
        before = self.tools()
        self.gone()
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text(f'broam-url: "{ADDRESS}"\n')
        self.apply()
        self.assertEqual(len(self.made()), 1)
        self.assertEqual(self.tools(), before)

if __name__ == "__main__":
    unittest.main()
