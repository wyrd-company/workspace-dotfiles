#!/bin/bash
# Runs on every apply: puts the helper of Kiroshi's Git Identity back in front of git after a rebuild, which loses the
# shell profile. Only where somebody installed it: `kiroshi-git-identity install` leaves the file checked here in a
# folder that the workspace keeps. The npm prefix is shared by the workspaces of a host, so the package being there
# says nothing about this one.
set -uo pipefail

state=${KIROSHI_GIT_IDENTITY_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/kiroshi-git-identity}
[ -e "$state/helper/installed" ] || exit 0
command=$(npm prefix -g)/lib/node_modules/@wyrd-company/kiroshi-plugin-git-identity/shim/kiroshi-git-identity
if [ ! -x "$command" ]; then
  echo "git-identity: the helper is not in the npm prefix any more. Run the command that the plugin's page in Kiroshi shows." >&2
  exit 0
fi
# The command reads the profile of $SHELL, which the playbook does not set. A failure must not fail the apply, which T3
# Code waits for: threads then go on with the operators of `git operator`.
SHELL=${SHELL:-$(getent passwd "$(id -u)" | cut -d: -f7)} "$command" install >/dev/null \
  || echo "git-identity: the helper is not in front of git." >&2
exit 0
