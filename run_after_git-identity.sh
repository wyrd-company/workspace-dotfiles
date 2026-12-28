#!/bin/bash
# Runs on every apply: puts the helper of Kiroshi's Git Identity in front of git in a workspace where the plugin runs.
# Kiroshi decides that: the plugin's check, which its Agent runs here, makes the folder this looks for. The helper itself
# is an npm package in .chezmoidata/tools.yml, in a prefix that all workspaces of a host share. T3 Code finds it when it
# starts next; until then its threads go on with `git operator`.
set -uo pipefail

state=${KIROSHI_GIT_IDENTITY_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/kiroshi-git-identity}
[ -d "$state/helper" ] || exit 0
command=$(npm prefix -g)/lib/node_modules/@wyrd-company/kiroshi-plugin-git-identity/shim/kiroshi-git-identity
# The command reads the profile of $SHELL, which the playbook does not set. A failure must not fail the apply, which T3
# Code waits for.
SHELL=${SHELL:-$(getent passwd "$(id -u)" | cut -d: -f7)} "$command" install >/dev/null \
  || echo "git-identity: the helper is not in front of git." >&2
exit 0
