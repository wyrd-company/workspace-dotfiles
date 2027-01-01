# Broam

[Broam](https://github.com/wyrd-company/broam) divides the weekly limits of our coding-agent subscriptions into budgets. A workspace takes part when it has Broam's address, which its template asks for. [workspace-ansible's guide](https://github.com/wyrd-company/workspace-ansible/blob/main/docs/broam.md) says what each repository does, how the hook is upgraded, and how a workspace is taken out.

The dotfiles act only on what workspace-ansible installed: the package in `/usr/local/share/broam-hook/current` and the address in `/etc/broam/hook.yml`. In a workspace that never had an address they do nothing, and leave Broam alone that somebody set up there by hand.

## What the dotfiles do

**Antigravity's hook.** `dot_gemini/config/modify_hooks.json` keeps a `broam-hook` group in `~/.gemini/config/hooks.json`. T3 Code's Antigravity profile links to that file ([Antigravity](antigravity.md)). The group is what `broam-hook setup` would write, except that it runs the hook file that workspace-ansible installed, which every rebuild puts back. A group that a person switched off stays off, also through a rebuild that cannot fetch the package, and one that somebody else wrote is left alone. While the group is switched off, `setup` has it run a copy in `~/.local/share/broam`, which a rebuild deletes, so each apply points it back to the installed hook. T3 Code makes a profile at the first start of an agent, so the script below links the hooks of each Antigravity instance that is on before that, at each apply. Otherwise its first turns would run without our hooks, and `setup` would write a file of its own there.

**Joining.** `run_after_setup-broam.py` runs `broam-hook setup`, which joins the workspace, stores its token in `~/.config/broam/hook.yml`, and has T3 Code add Broam's tools for agents. This needs T3 Code, which starts after the dotfiles are applied, and Broam. So the script leaves a process in the background that tries until it succeeds, first after 5 seconds and then up to 5 minutes apart. An apply never waits for it or fails with it. One process does this at a time. It looks again before it ends, so an apply that changes the address or the version meanwhile needs no process of its own.

The workspace can join without T3 Code taking the tools. From 0.1.3 on `setup` ends with exit code 3 then; 0.1.0 and 0.1.1 end as if all were done. So the script counts it as done only when T3 Code's settings show the tools of the installed version, and gives up after five tries that do not, because each one makes a session in T3 Code. The log says so, and the next apply tries again. A change of the address or the version meanwhile starts the count anew. When somebody else has a server called `broam` there, the tools stay out and the script does not try again: give that server another name, delete `~/.local/state/broam/joined.json` and apply.

0.1.0 and 0.1.1 write the path of the hook file into T3 Code's settings. From 0.1.3 on they name `~/.local/share/broam/broam-tools.sh`, which starts the hook file, so that a later update leaves open threads alone. The first update to it does not: Claude threads with work in the background take no messages until that work has ended. `setup` names these threads once, and the log keeps that through the tries that follow. [Broam's guide](https://github.com/wyrd-company/broam/blob/main/docs/user/setup.md#threads-that-are-open-when-you-join) says what to do.

`setup` runs only when the copy of its command that the next section describes, and the hook of Claude Code in `/etc`, are those of the installed version. Until then, for example while the playbook still runs, the script waits and the log says for what.

It joins again when the address or the version of the hook changes, and after a rebuild, which keeps no token. That is safe: it stays the same workspace, with its budgets. Each time leaves an older `Broam` session in `t3 auth session list`, which ends by itself. While the workspace has an address and the package cannot be fetched, everything stays as it was.

**Leaving.** Before an apply writes anything of Broam, `run_before_keep-broam-command.sh` copies the package's command to `~/.t3/userdata/broam-hook/cli.mjs`, beside the T3 Code settings that `setup` changes. That folder outlives a rebuild. When the address is gone and the copy is there, `run_after_setup-broam.py` runs its `remove` command until T3 Code's settings no longer name the hook, and then deletes the copy. When `remove` ends with exit code 3, because T3 Code did not let go of the tools, the script gives up after five more tries, as for joining, and the copy stays for the next apply. So leaving needs no download, and it happens only where the dotfiles did the joining. Without the copy, for example because the folder cannot be written, the dotfiles install no hook and do not join.

Each apply replaces the copy when the package is another version, because an earlier version does not recognize what a later one wrote. For the same reason, take Broam out before you go back from 0.1.3 or later to an earlier version: empty the address, run `ansible-sync`, check that the log ends with the removal, then set the earlier version and the address. Otherwise the earlier `setup` takes the entry in T3 Code's settings for somebody else's, and the script gives up.

## One hook for each agent

The playbook installs the hooks of Claude Code and Codex in `/etc`, and `setup` must not add a second one in the user's own settings. It does that when it takes Claude Code's file in `/etc` for an outdated one and may not change it ([the issue](https://github.com/wyrd-company/broam/issues/156)). Two things keep it from that here:

- **The file is that of the installed version.** The script looks right before it runs `setup`, and does not run it before it is. Each try stays with one version of the package. Only when the playbook writes that file while `setup` runs can a second hook appear, until the next try takes it out. The check before an update, below, rules that out.
- **The Node.js that runs `setup` belongs to `vscode`.** It is the first on the container's `PATH`: Homebrew's, or nvm's while that is missing. `setup` then expects the word `node` in the file, as the playbook writes it. For a Node.js in folders that only root can write, it would expect that one's full path. So do not put such a one first on the `PATH`. `setup` runs as `vscode`, which has no `sudo`.

Codex's hooks are in `/etc/codex/config.toml`, and `setup` leaves Codex alone when it finds any of Broam's there.

## Before the hook is updated

Replace the hook's version in a workspace only when this says `ready`, which it does when the workspace has joined with the address and the version that it has now, and no process of the script is at work:

```bash
python3 ~/.local/share/chezmoi/run_after_setup-broam.py --ready
```

Then `setup` and the playbook cannot overlap: nothing starts `setup` until the version is another, and then the script waits until the playbook has written Claude Code's file. So change nothing else between this check and the update. In dotfiles from before this option, the command joins the workspace instead, so update them first.

When it is not ready, the log says what the process waits for or why it gave up. To stop a process that waits for something that does not come, restart the container. For the update from 0.1.0 there is a second reason for the check: a process that an apply started before the dotfiles knew exit code 3 runs whatever version is installed, without looking at Claude Code's file, and tries without a limit.

## The key

`setup` identifies the workspace by the SHA-256 of its Xolotl key. Of our agents it finds Claude Code's key by itself. It does not find Codex's, which is configured in `/etc/codex/requirements.toml`, or Antigravity's, which goes through the proxy in T3 Code's managed policy. So the script passes `--key-file` for every coding agent that Broam counts. `--key-file '*=<path>'` would do that at once, but 0.1.0 does not have it. `setup` refuses a key for any other and then names those that it counts, so the script asks it that first, with a name that no agent has. The file exists in memory alone, is readable only by the process and what it starts, and is gone when they end. No key is on a command line, on a disk or in a log.

## The tools are not in our settings

`setup` adds the `broam` server through T3 Code itself. A person can have it switched off there, and it then stays off. Do not add it to `dot_t3/private_userdata/modify_private_settings.json`, which would switch it on again. That template keeps every server that it does not name.

## Checking

```bash
cat ~/.local/state/broam/broam.log   # the last try of `broam-hook setup` or `remove`, and those before it that T3 Code did not take
cat ~/.local/state/broam/joined.json # the address and hook that the workspace joined with
```

To try at once instead of waiting, run `chezmoi apply` after the background process has ended, or `ansible-sync`. Broam's **Budget** page shows for each coding agent whether its hook asks.

Tests: `python3 -m unittest tests.test_broam`.
