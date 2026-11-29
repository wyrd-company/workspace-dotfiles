#!/bin/bash
# Writes ~/.postplan/credentials.json from OpenBao on every apply. See docs/postplan.md.
# The key is read here, not rendered by a chezmoi template. A template puts the key in
# `chezmoi diff` and `chezmoi apply --dry-run --verbose`. A chezmoi-managed file that
# Postplan rewrites makes `chezmoi update --init` stop at the overwrite prompt.
set -euo pipefail
umask 077

dir="${HOME}/.postplan"
dest="${dir}/credentials.json"
mkdir -p "$dir"
chmod 700 "$dir"

raw=$(mktemp "${dir}/.credentials.raw.XXXXXXXX")
tmp=$(mktemp "${dir}/.credentials.json.XXXXXXXX")
chmod 600 "$raw" "$tmp"
cleanup() { rm -f "$raw" "$tmp"; }
trap cleanup EXIT

if ! bao kv get -format=json kv/workspace/postplan >"$raw"; then
  echo "kv/workspace/postplan: read failed. See docs/postplan.md." >&2
  exit 1
fi

if ! python3 -c '
import json, sys
raw_path, dest = sys.argv[1], sys.argv[2]
with open(raw_path, encoding="utf-8") as fh:
    try:
        body = json.load(fh)
    except json.JSONDecodeError:
        body = None
data = {}
if isinstance(body, dict):
    outer = body.get("data")
    if isinstance(outer, dict):
        inner = outer.get("data")
        if isinstance(inner, dict):
            data = inner
key = data.get("api_key")
if not isinstance(key, str) or key == "":
    sys.stderr.write("kv/workspace/postplan must contain a non-empty string field api_key. See docs/postplan.md.\n")
    sys.exit(1)
text = json.dumps({"apiKey": key}, indent=2) + "\n"
with open(dest, "w", encoding="utf-8") as out:
    out.write(text)
' "$raw" "$tmp"; then
  exit 1
fi
rm -f "$raw"

if [ -f "$dest" ] && cmp -s "$tmp" "$dest"; then
  chmod 600 "$dest"
  rm -f "$tmp"
  trap - EXIT
  exit 0
fi

mv -f "$tmp" "$dest"
chmod 600 "$dest"
trap - EXIT
