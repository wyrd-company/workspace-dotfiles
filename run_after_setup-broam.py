#!/usr/bin/env python3
"""Join the workspace to Broam, or take Broam out again. See docs/broam.md.

workspace-ansible installs the package and /etc/broam/hook.yml where the workspace has Broam's address. Without them this
does nothing. `broam-hook setup` needs the T3 Code server, which starts after the dotfiles are applied, and Broam. So a
process in the background runs it until it succeeds, and an apply neither waits for it nor fails with it.
"""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time


PACKAGE = Path("/usr/local/share/broam-hook/current/dist")
MACHINE_SETTINGS = Path("/etc/broam/hook.yml")
CLAUDE_HOOKS = Path("/etc/claude-code/managed-settings.d/broam.json")
KEY_COMMAND = ["/usr/local/bin/xolotl-api-key"]
FIRST_WAIT, LONGEST_WAIT = 5, 300
UNCONFIRMED_TRIES = 5
DONE_IN_PART = 3  # what `setup` and `remove` end with from 0.1.3 on when all is done but T3 Code's list of tools


def t3_state():
    return Path.home() / ".t3/userdata"


def t3_settings():
    """T3 Code's settings. Raises ValueError when the file cannot be read as such, for example while it is being written."""
    try:
        return mapping(json.loads((t3_state() / "settings.json").read_text()))
    except FileNotFoundError:
        return {}


def mapping(value):
    return value if isinstance(value, dict) else {}


def state_folder():
    return Path.home() / ".local/state/broam"


def leaving_command():
    """The copy of the package's command that run_before_keep-broam-command.sh keeps where the dotfiles joined the workspace."""
    return t3_state() / "broam-hook/cli.mjs"


def wanted(package=None):
    """Broam's address and the installed version of the hook, or None where there is nothing to join."""
    try:
        address = re.search(r'^broam-url: (".*")$', MACHINE_SETTINGS.read_text(), re.M)
        hook = ((package or PACKAGE) / "hook.mjs").read_bytes()
    except OSError:
        return None
    return {"address": json.loads(address[1]), "hook": hashlib.sha256(hook).hexdigest()} if address else None


def not_ready(want, package):
    """Why `setup` must not run yet, or None. Each apply after the playbook has run puts both right."""
    try:
        keeps_this_version = leaving_command().read_bytes() == (package / "cli.mjs").read_bytes()
    except OSError:
        keeps_this_version = False
    if not keeps_this_version:  # an earlier version does not recognize what a later one wrote
        return f"{leaving_command()} is missing or is not that of the installed version, and without it Broam could not be taken out again. Apply the dotfiles again."
    try:
        claude = CLAUDE_HOOKS.read_text()
    except OSError:
        claude = ""
    if f"node /usr/local/lib/broam/{hook_name(want)} begin claude-code" not in claude:
        return f"{CLAUDE_HOOKS} does not run the installed version of the hook, and `setup` would add a second one in the user's own settings. Run ansible-sync."
    return None


def hook_name(want):
    return f"broam-hook-{want['hook'][:16]}.mjs"


def has_joined(want):
    # A rebuild keeps neither file, so the workspace joins again after one.
    try:
        joined = json.loads((state_folder() / "joined.json").read_text())
    except (OSError, ValueError):
        return False
    return joined == want and (Path.home() / ".config/broam/hook.yml").exists()


def settled():
    """Whether this workspace is as its address says."""
    if not MACHINE_SETTINGS.exists():
        return not leaving_command().exists()
    want = wanted()
    return not want or has_joined(want)


def confirmed(right):
    """Whether Broam's tools in T3 Code's settings are as they should be. `setup` and `remove` end well also when they are not."""
    for _ in range(10):
        try:
            if right(mapping(t3_settings().get("mcpServers")).get("broam")):
                return True
        except ValueError:
            pass
        time.sleep(0.2)
    return False


def hook_of(tools):
    """The hook file that an entry of `setup` runs, by its name, or None for no entry and for one that somebody else wrote.

    0.1.0 names the hook file in the entry. From 0.1.3 on the entry names a launcher, which names the hook file. A rebuild
    deletes the launcher and not the entry. The launcher's own name is the answer then.
    """
    transport = mapping(mapping(tools).get("transport"))
    given = None if transport.get("env") else transport.get("args")
    own = Path.home() / ".local/share/broam"
    if transport.get("command") == "/bin/sh" and given == [str(own / "broam-tools.sh")]:
        try:
            return re.search(r"/(broam-hook-[0-9a-f]{16}\.mjs)", (own / "broam-tools.sh").read_text())[1]
        except (OSError, TypeError):
            return "broam-tools.sh"
    hook = Path(given[0]) if isinstance(given, list) and len(given) == 2 and given[1] == "mcp" else Path()
    folders = Path("/usr/local/lib/broam"), own  # the second when there is none for the whole machine
    return hook.name if hook.parent in folders and hook.name.startswith("broam-hook-") else None


def link_antigravity_hooks():
    """Link the hooks of the profiles that T3 Code has not filled yet, as run_after_link-antigravity-t3-profile.sh does later.

    An agent in such a profile would run without our hooks until an apply after its first start. `setup` would write a file of
    its own there, which that script then leaves alone.
    """
    shared = Path.home() / ".gemini/config/hooks.json"
    settings = t3_settings()
    for name, one in {**mapping(settings.get("providers")), **mapping(settings.get("providerInstances"))}.items():
        one = mapping(one)
        if one.get("driver", name) != "antigravity" or not one.get("enabled", mapping(one.get("config")).get("enabled")):
            continue
        hooks = t3_state() / "providers/antigravity" / hashlib.sha256(name.encode()).hexdigest() / "config/hooks.json"
        if shared.exists() and not hooks.is_symlink() and not (hooks.exists() and hooks.stat().st_size):
            before = os.umask(0o077)  # T3 Code keeps its profiles to the user
            hooks.parent.mkdir(parents=True, exist_ok=True)
            os.umask(before)
            hooks.unlink(missing_ok=True)
            hooks.symlink_to(shared)


def broam_setup(package, address, *given, **options):
    return subprocess.run(["node", str(package / "cli.mjs"), "setup", address, "--no-color", *given],
                          stdin=subprocess.DEVNULL, timeout=300, **options)


def agents(package, address):
    """The coding agents in T3 Code that Broam counts. All use the workspace's Xolotl key.

    `setup` refuses a key for any other, and joins none then. It names those it counts when it refuses one, and has changed
    nothing by then. https://github.com/wyrd-company/broam/issues/118 would do without the question.
    """
    nobody = os.urandom(8).hex()
    answer = broam_setup(package, address, f"--key-file={nobody}=/dev/null", capture_output=True, text=True).stderr
    counted = re.search(rf'Unknown provider instance "{nobody}" for --key-file\. Installed: (.+)\. Nothing was changed\.', answer)
    if not counted:
        raise ValueError(answer.strip())
    return counted[1].split(", ")


def all_done(ended):
    """Whether a command that ran did all, or all but T3 Code's list of tools. Raises when it failed."""
    if ended.returncode != DONE_IN_PART:
        ended.check_returncode()
    return ended.returncode == 0


def setup(package, want, log):
    """Run `broam-hook setup` once, and return whether all is done. It gets the key as a file that exists in memory alone."""
    link_antigravity_hooks()
    names = agents(package, want["address"])
    key = subprocess.run(KEY_COMMAND, stdout=subprocess.PIPE, stderr=log, check=True, timeout=30).stdout.strip()
    with open(os.memfd_create("xolotl-key"), "wb", buffering=0) as file:
        os.fchmod(file.fileno(), 0o600)
        file.write(key)
        given = [f"--key-file={name}=/proc/self/fd/{file.fileno()}" for name in names]
        reason = not_ready(want, package)  # at the last moment, because the playbook can be at work
        if reason:
            raise ValueError(reason)
        (state_folder() / "joined.json").unlink(missing_ok=True)  # what it says does not hold from here on, also when this fails
        return all_done(broam_setup(package, want["address"], *given, stdout=log, stderr=log, pass_fds=[file.fileno()]))


def request():
    """What the machine asks for now: None to take Broam out, or the package's folder and what to join with it.

    The folder is that of one version. When the playbook puts another in its place during a try, `setup` can take Claude Code's
    file for a wrong one and add a second hook. The next try, with the other version, takes that hook out.
    """
    if not MACHINE_SETTINGS.exists():
        return None
    package = PACKAGE.resolve()
    return package, wanted(package)


def attempt(asked, log):
    """Do once what was asked for, and return how it ended. Raise when a command failed."""
    if asked is None:
        ended = subprocess.run(["node", str(leaving_command()), "remove", "--no-color"],
                               stdin=subprocess.DEVNULL, stdout=log, stderr=log, timeout=120)
        if not all_done(ended):
            return "refused"
        if not confirmed(lambda tools: not hook_of(tools)):
            return "unseen"
        (state_folder() / "joined.json").unlink(missing_ok=True)
        if not MACHINE_SETTINGS.exists():  # still, or joining again needs it
            shutil.rmtree(leaving_command().parent)
        return "done"
    package, want = asked
    if want:
        took_tools = setup(package, want, log)
        # An entry of somebody else is theirs, and `setup` leaves it alone. From 0.1.3 on it ends with 3 then, and trying again changes nothing.
        right = (None, hook_name(want)) if took_tools else (None,)
        if not confirmed(lambda tools: tools and hook_of(tools) in right):
            return "unseen" if took_tools else "refused"
        (state_folder() / "joined.json").write_text(json.dumps(want))
    return "done"


def logged_attempt(asked, keep=0):
    """Return how it ended: "done", "failed", "refused" when T3 Code did not do its part, or "unseen" when its settings do not show it.

    The log holds the last try, after its first `keep` bytes.
    """
    with open(state_folder() / "broam.log", "a") as log:
        log.truncate(keep)
        try:
            ended = attempt(asked, log)
            if ended != "done":
                print("T3 Code's settings do not have this change of Broam's tools yet.", file=log)
            return ended
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print(error if isinstance(error, ValueError) else f"{type(error).__name__}: could not run broam-hook.", file=log)
            return "failed"


@contextmanager
def only_one():
    """Yield whether no other process of this script is at work."""
    state_folder().mkdir(parents=True, exist_ok=True)
    with open(state_folder() / "lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def settle():
    """Try until the workspace is as its address says, also when that changes meanwhile."""
    keep = 0
    log = state_folder() / "broam.log"
    # Asked again after the lock is free: an apply that found it taken leaves its change to this process.
    while not settled():
        asked = False  # nothing yet
        with only_one() as mine:
            if not mine:
                return
            while not settled():
                now = request()
                if asked != now:  # the tries so far, if any, were for something else
                    asked, wait, unconfirmed = now, FIRST_WAIT, 0
                ended = logged_attempt(asked, keep)
                counts = ended == "refused" or ended == "unseen" and asked is not None
                if ended == "done" or counts:
                    keep = log.stat().st_size  # `setup` names the threads that it holds up once, when it changes T3 Code's list
                if ended == "done":
                    asked = False
                    continue
                unconfirmed += counts
                if unconfirmed == UNCONFIRMED_TRIES:  # Each `setup` leaves a session in T3 Code.
                    with open(log, "a") as file:
                        print(f"Gave up after {UNCONFIRMED_TRIES} tries. The next `chezmoi apply` tries again.", file=file)
                    break
                time.sleep(wait)
                wait = min(wait * 2, LONGEST_WAIT)
        if asked is not False and asked == request():  # looked at after the lock is free, for the same reason
            return


def ready():
    """Say whether the hook's version can be replaced now, so that no `setup` runs while the playbook does that. See docs/broam.md."""
    with only_one() as mine:
        good = bool(mine and wanted() and settled())
    print("ready" if good else f"not ready: {'this workspace has not joined what it asks for' if mine else 'a process is at work'}. See {state_folder() / 'broam.log'}")
    return good


def in_background(work):
    if os.fork():
        return
    os.setsid()
    null = os.open(os.devnull, os.O_RDWR)
    for stream in (0, 1, 2):
        os.dup2(null, stream)
    try:
        work()
    finally:
        os._exit(0)


def main():
    if wanted():
        try:
            link_antigravity_hooks()  # at each apply, for a profile that came after the workspace joined
        except ValueError:
            pass
    if settled():
        return
    if not MACHINE_SETTINGS.exists():
        # At once, because after a rebuild T3 Code does not run yet, and `remove` then changes its settings file itself.
        with only_one() as mine:
            if mine:
                logged_attempt(None)
    if not settled():
        print(f"{'Joining' if MACHINE_SETTINGS.exists() else 'Leaving'} Broam in the background: {state_folder() / 'broam.log'}")
        sys.stdout.flush()
        in_background(settle)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--ready"]:
            sys.exit(not ready())
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"broam: {error}", file=sys.stderr)
