#!/bin/bash
# Pair after npm-bins links t3c. The local T3 service can start after dotfile apply.
t3mcp_command="$HOME/.local/bin/t3mcp-local"
export PATH="$HOME/.local/bin:$PATH"
if [[ -x "$t3mcp_command" ]] && command -v t3 >/dev/null && command -v t3c >/dev/null; then
  "$t3mcp_command" --pair || true
fi
