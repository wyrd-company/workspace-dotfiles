# Workspace dotfiles

This is the dotfiles I use for each devcontainer workspace account, targeting the `vscode` user.

Secrets come from OpenBao through the Wyrwood vault socket; the container holds no token. The one secret file chezmoi writes is Postplan's `~/.postplan/credentials.json`. See `docs/vault.md`.

The AWS CLI is configured for Cloudflare R2, one profile per bucket, with keys read from OpenBao on each call. See `docs/aws-cli.md`.

Declare workspace tools in `.chezmoidata/tools.yml`. See [Tool manifest](docs/tools.md) for the schema and how to add a tool or installer.

`models` asks Xolotl which models are trusted with a type of work at a level, which is how agents choose the model for a dispatch. See `docs/models.md`.

Deck, the Discord conversation CLI, is configured from `.chezmoidata/deck.yml`. See `docs/deck.md`.

The `seek` CLI sends searches to the Seek server in `.chezmoidata/seek.yml`, with a client token read from OpenBao through the Wyrwood socket. See `docs/seek.md`.

vault-keyring is the workspace's keyring: `gh` and other programs keep their logins in OpenBao through it, and an operator signs in to `gh` once for all the workspaces they work in. See `docs/keyring.md`.

The `kynes` CLI gets its service and the SSH certificate it signs requests with from `.chezmoidata/kynes.yml`, once the installed version accepts them. See `docs/kynes.md`.

In a workspace that has Broam's address, the dotfiles add Broam's hook to Antigravity and join the workspace to Broam with the package that workspace-ansible installs. See `docs/broam.md`.

Postplan reads its API key from `~/.postplan/credentials.json`. On every apply, `run_after_postplan-credentials.sh` reads that key from OpenBao at `kv/workspace/postplan`, field `api_key`, and writes the file. See `docs/postplan.md`.

`ledger` records the resources a thread or task acquires and how to clean them up, in Skate databases; the boat wrapper records sandboxes itself. See `docs/ledger.md`.

`repo-registry` maps canonical Git repositories to their owning workspace, T3 environment, and T3 project in the shared NATS JetStream KV bucket `repo-registry`. See `docs/repo-registry.md`.

chezmoi keeps one block in `~/.bashrc` and `~/.zshrc` that sources `~/.config/shell/rc.d/*.sh`; shell integration for a tool goes there. The rest of those files is left alone. See `docs/shell.md`.

Forks add data in `.chezmoidata/zz-fork/*.yml` and operator notes in `.includes/fork/*.md`; upstream never commits there. See `docs/fork-overlay.md`.

The GitHub Apps agents act as come from workspace-ansible's map keyed by organisation, rendered to `/etc/gh-vault-agent-app-token/config.yml`. `~/.config/gh-vault-agent-app-token/config.yml` links to it, and each harness's "Your `gh` identity" instruction is rendered from it. See `docs/vault.md`.

## Dependency updates release cooldown

Update what we maintain as soon as a release is published; the [dependency security standard](https://github.com/wyrd-company/skills/blob/main/standards/references/dependency-security.md) exempts it from the 3-day release cooldown:

- npm packages under `@wyrd-company`
- [mnemonic](https://github.com/danielmarbach/mnemonic) (`@danielmarbach/mnemonic-mcp`), where one of us is a maintainer
- Homebrew formulas for our own tools in the `wyrd-company/tools` tap, but not `envconsul`, which is HashiCorp's
- Releases taken directly from GitHub repositories owned by `wyrd-company`, `boblangley` or `TheLangleys`

Go by the name a package is published under, not the source repository it claims. Every other dependency still waits.

## Git identity (operators)

Devcontainers are shared by several humans. Agent commits and pushes name the operator who asked for the work, so that operators get credit for it. Work that no person started may carry the agent's bot instead, when an operator's Kynes token grants it. Operators are declared in `.chezmoidata/operators.yml` (a fork overrides them in `.chezmoidata/zz-fork/`); `run_onchange_after_git-operators.sh.tmpl` renders a `git-<handle>` wrapper, an operator env file and the GitHub .pub for each.

`~/.local/bin/git` is a shim in front of the real git. It is the one place that applies an identity (name, email chosen by the GitHub owner of `origin`, and the SSH key in the forwarded ssh-agent), and it picks the operator from:

1. `OPERATOR`: set it to a human handle, directly or through `git <handle> ...` (`git-as`). Set it to `automation` to run as the organisation's automation App outside T3. The shim accepts `GIT_OPERATOR` when `OPERATOR` is empty or unset while launchers migrate.
2. The T3 thread's registration: agent threads run `git operator set <handle>` once, with the handle the user gave, and plain `git` (including scripts and hooks) then runs as that operator. The registry is keyed by `T3CODE_THREAD_ID` under `~/.local/state/git-operators/`, with an append-only `log`. A thread started by another agent in the same workspace copies the starting thread's registration: `git operator set --from <thread-id>` (registrations are local to each workspace, so threads started across environments cannot copy with `--from`). An agent with a Kynes token that grants `operator=<handle>`, signed by that operator, registers its own thread with `git operator set --token`, and no person has to touch it. The registry then holds the token beside the handle, and the shim runs `kynes verify` on every command that needs an operator, so the registration ends with the token. An external command such as `git subtree` starts Git without the shim, so it gets the operator's name and key only when Kynes confirms the token first; every other command runs as in a thread without an operator. It replaces whoever the thread was registered to. `--from` does not copy it, because a token is made out to one thread: the holder passes on a narrower one with `kynes attenuate`. `git operator show --in-person` fails for such an operator, so that `gh --as-user` does not use their GitHub account. A token that also grants `commit-as-bot` registers the operator, as an operator always takes the bot's place.
3. The T3 thread's Kynes token for its bot, when no operator is registered: `git operator set --token` keeps a token whose `commit-as-bot=<GitHub owner>` grant the thread holds, with the name of the GitHub App its agent's `gh` acts as. The shim then runs `kynes verify` on every commit and push, so a revoked or expired token stops the next one, and gives Git that App's credentials for that owner's repositories only, whichever remote or push URL the push names. Every workspace, a fork's too, has its own bots, for its own organisation: `org` in `/etc/workspace/config.yml`, and the entry for it in the workspace-ansible App map. So on every commit and push the shim also requires that `origin` and the grant are of that organisation, compared without regard to case, wherever else its Apps happen to be installed, and, since forks share the Kynes service, that the signer is an operator of this workspace, and `set --token` that the bot is one the workspace-ansible App map gives an agent, so never automation's. The token's directives, such as which branches to push, bind the agent; the shim does not check them. `git operator set --from <thread-id>` of a bot's thread on the same server gives the thread its own copy of that token, with the `commit-as-bot` grant alone, when the grant may be passed on; no agent has to handle the token, and the copy makes the bot of the thread's own agent. `git operator show` names an operator only, as its callers copy or compare what it prints; `git operator bot` prints the bot and what its token says.
4. None of these: commit creation and pushes stop in both terminals and T3 threads, even if a tool has added a global Git identity. A thread asks the user to register; a terminal asks for `git <handle> <command>`. T3 Code's server can use `commit-tree` to write snapshot objects for handoffs and checkpoints. The shim requires an unset `OPERATOR` and `T3CODE_THREAD_ID`, T3 Code's fixed author and committer identity, and a direct parent running `serve` or `__process-launcher` from `~/.t3/runtime/versions/<version>/t3`.

Where Kiroshi runs its [Git Identity](https://github.com/wyrd-company/kiroshi-plugins/tree/main/packages/git-identity) plugin, the plugin decides who a T3 thread is instead of 2. The Kiroshi Agent keeps the plugin's package in `/var/lib/kiroshi/agent-packages/wyrd.git-identity` for as long as it runs there, and the shim starts the `git` helper in it, which calls the shim back. So the plugin is turned on and off in Kiroshi alone: nothing is installed here. The two files in `dot_local/state/private_kiroshi-git-identity` tell the plugin's page that its helper is in use, so that it asks nobody to install one. Without the package the shim decides by itself again. Behind the helper the shim leaves people to it and keeps the bots: it gives a bot its credentials and checks its Kynes token as in 3; `git operator set --token` also writes the thread a record with the bot's name, because the helper stops a thread without one, and Kiroshi knows no bots. Outside threads nothing changes. `git operator show` prints the plugin's identity there, `set --from` copies it, and `set <handle>` refuses. A token that grants `operator` always works, whatever the plugin can do and whoever claimed the thread: the operator of a token that counts goes first, then the identity chosen with "Use my identity", and without either the agent cannot commit or push. So `set --token` keeps the token in the registry as in 2, and for a thread that has one the shim passes the helper by and asks Kynes itself. When the token has ended, the shim says so and runs the helper, which takes the claimed identity or stops; when Kynes does not answer, it stops rather than change who commits. The plugin's own `kiroshi-git-identity register`, in versions after 0.3.0, is not used, as it refuses a thread that a person claimed. The thread details in T3 Code therefore do not show the operator of a token. This needs the shim in front of the helper on PATH, as in our workspaces; where the helper comes first, `set --token` refuses such a token and says so. `show --in-person` succeeds while a token counts only when its operator also claimed the thread.

Inside a T3 thread, the shim refuses `OPERATOR=automation` and requires an explicit human handle to match the thread registration. The requirement includes indirect commit creation (`merge`, `pull`, `rebase`, `cherry-pick`, `revert`, `am`, stash creation, notes writes, history rewriting and commit-writing plumbing), and pushes over SSH, HTTPS and local transports. Aliases are expanded before classification, and shell aliases and repository iterators route nested Git calls through the shim. Selected operators supply the committer and SSH key even if stale environment variables or command-line config name someone else; original authors can still be preserved.

Everything else needs no operator: fetch, clone, ls-remote, tags, branches, worktree management, inspection, stash application/removal and explicit recovery modes. `merge --ff-only`, `pull --ff-only`, `merge --no-commit`, `cherry-pick/revert --no-commit` and `commit --dry-run` are also allowed when no option reenables commit creation. `pull --no-commit` still needs an operator because configuration may select a rebase. `core.sshCommand = ~/.local/bin/git-ssh-guard` permits SSH reads through the forwarded agent and rejects anonymous receive-pack calls. Private repository access still depends on the available credentials. No git hooks are involved, so repo hooks (lefthook) keep working. The private keys come from the forwarded ssh-agent (wyrwood), which holds every operator's key. Automation (workspace-ansible, Dagu, project-template hooks) commits as the organisation's automation App through `git automation`; it is not for interactive use.

This is a policy for the workspace's Git entry points, not a security sandbox against arbitrary executable code or explicitly invoking a different Git binary. Test it with `python3 -m unittest discover -s tests`; the Git tests use isolated homes, local repositories and fake SSH, without real credentials or network access. They stand in for the plugin's helper; set `KIROSHI_GIT_IDENTITY_SHIM` to the `shim` folder of its package to run them with the real one.

## Harness config the harness also writes

Root-owned configuration belongs to workspace-ansible; user-owned configuration belongs here. Prefer `/etc` for common settings when the application supports it; otherwise use dotfiles.

Codex rewrites `~/.codex/config.toml` itself (hook trust, plugins, the model, `/statusline`), so chezmoi never owns it. `dot_codex/modify_private_config.toml` is a modify template: it sets only its listed keys (`notice`, `tui`), only when one is missing or differs, and otherwise passes the file through unchanged. The model is the user's. System-wide Codex and Claude Code settings (the Xolotl provider, the plugin marketplace, the git-operator hook) are in `/etc`, rendered by workspace-ansible.

Claude Code's `~/.claude.json` is also written by the client. `modify_private_dot_claude.json` sets only the required Xolotl MCP connection keys, preserving other settings and passing an unchanged file through byte for byte. It reads the URL from `/etc/workspace/config.yml`; the shared header helper is installed by workspace-ansible.

T3 Code writes `~/.t3/userdata/settings.json` itself. `dot_t3/private_userdata/modify_private_settings.json` merges the workspace favorites, model preferences (`providerModelPreferences`), default and fallback model selections, runtime, snooze, workflow, sidebar, idle and project-list preferences, the Antigravity provider instance, and the local `t3mcp` MCP server entry (`mcpServers.t3mcp`, pointing at `~/.local/bin/t3mcp-local`). The `private_userdata` source directory matches the owner-only permissions T3 Code sets on `~/.t3/userdata`. Top-level managed keys (including `favorites`, `providerModelPreferences`, `snoozePresets`, `defaultModelSelection` and `fallbackModelSelection`) are replaced as a whole, including explicit `null` values such as `sidebarAutoSettleAfterDays`. Each provider instance sets only `driver`, `displayName` and `enabled`, so other instances and any extra keys stay; the merge removes the retired Grok instance (`grok` with driver `grok`). It sets an explicit disabled `cursor` instance when that entry is absent or is the retired Grok Build instance (`cursor` driver with display name `Grok Build`), since T3 Code enables the default provider when the entry is absent. Each managed `mcpServers` entry sets only `enabled` and `transport`, so other MCP servers stay. Other settings, such as `projectSettingsOverrides` and `theme`, are preserved, and an unchanged file passes through byte for byte.

## Skills

`skills sync` manages the clean main clone at `~/.local/share/skills/base`, calls its build with workspace and project overlays, and publishes a real copy for Codex and Pi, with Claude Code links into that view. Chezmoi's post-apply hook runs the same command and reports failures without failing apply. See [Skills](docs/skills.md), including the safe migration of the old `~/.agents/skills` clone and its linked worktrees.
