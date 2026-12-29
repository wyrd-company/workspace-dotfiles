# Repo registry

`repo-registry` maps each canonical Git repository to the workspace, T3 Code environment, and T3 project that owns its repository folder, stored in the shared NATS JetStream KV bucket `repo-registry`.

## Configuration and credentials

- **NATS server:** `--server`, then `REPO_REGISTRY_NATS_URL`, then `nats_url` in `/etc/workspace/config.yml` (overridable with `WYRD_WORKSPACE_CONFIG`), defaulting to `nats://nats.internal:4222`.
- **Bucket:** `--bucket`, then `REPO_REGISTRY_BUCKET`, defaulting to `repo-registry`.
- **Credentials:** read at runtime from OpenBao through Wyrwood at `kv/homelab/nats/workspace`, field `creds` (overridable with `REPO_REGISTRY_VAULT_PATH`, `REPO_REGISTRY_VAULT_FIELD`, or `REPO_REGISTRY_NATS_CREDS` for testing), written to an ephemeral `0600` file inside a `0700` temporary directory and deleted on exit.

## Keys and record schema

Repository specifiers (`owner/repo`, `host/owner/repo`, SSH, or HTTPS Git remote URLs) normalize to lowercase `<host>/<owner>/<repo>`. Because NATS KV keys use `.` as a token delimiter and disallow leading `.` or `..`, dots inside each segment are encoded as `=` (for example, `github.com/wyrd-company/rig.wyrd.team` becomes `github=com.wyrd-company.rig=wyrd=team`, and `github.com/wyrd-company/.github` becomes `github=com.wyrd-company.=github`).

Each key holds a JSON object:

```json
{
  "version": 1,
  "repo": "github.com/wyrd-company/skills",
  "workspace": "kaizen",
  "environment_domain": "kaizen.wyrd.internal",
  "environment_id": "f7de2f16-05f1-4ff9-9b34-509702467274",
  "project_id": "5e743e56-8bde-411f-b4f7-55c4a8ee3af2",
  "project_title": "skills",
  "workspace_root": "/workspace/workspaces/skills",
  "updated_at": "2026-12-29T03:50:00Z"
}
```

## Commands and exit codes

- `repo-registry lookup <repo> [--json]` — Look up the owning workspace, environment, and T3 project.
- `repo-registry check <repo> [--path <dir>] [--json]` — Fail with exit code `4` if another workspace or path already owns `<repo>`; exits `0` when unclaimed or already owned at the same path. Skips temporary checkouts under `$TMPDIR` unless `--allow-tmp` is passed, and skips cleanly when `REPO_REGISTRY_SKIP=1` is set (used during workspace migration preparation before cutover).
- `repo-registry register <repo> [--path <dir>] [--replace] [--json]` — Auto-discovers workspace metadata from `/etc/workspace/config.yml`, `t3c server info --json`, and `t3c project list --json`, creates atomically via `nats kv create`, updates idempotently via compare-and-swap when already owned at the same path, and refuses cross-workspace overwrites unless `--replace` is passed (for migrations). Skips cleanly when `REPO_REGISTRY_SKIP=1` is set.
- `repo-registry remove <repo> [--expected-workspace <slug>] [--yes] [--json]` — Remove a registration when a repository folder is deleted without replacement. Refuses to remove an entry owned by a different workspace when `--expected-workspace` is set.
- `repo-registry list [--owner <owner>] [--workspace <slug>] [--json]` — List registered repositories.
- `repo-registry sync [--workspace-dir /workspace] [--dry-run] [--replace] [--json]` — Scan `/workspace/*/*` for Toha bare-clone repository folders and register each active one.

Exit codes: `0` success, `1` operational error, `2` usage or invalid input, `3` not found, `4` ownership conflict.

## Rollout order

Roll out the backing store and initial records before enabling mandatory lookup instructions across workspaces:

1. Provision the `repo-registry` JetStream KV bucket and grant the `workspace` NATS user read/write permissions in `homelab` (`nats` role).
2. Install `repo-registry` and run `repo-registry sync` in each workspace, then compare the synced entries against that workspace's owning repository folders (excluding shared local checkouts intentionally kept per-workspace or per-project on separate branches, such as `/workflows/local`, per-project `tasks/` and `memory/` checkouts, and `/skills` or `.skills` overlays) and run explicit `repo-registry register` calls for any owning repository folder that `sync` skipped (for example, one outside `/workspace/<project>/<repo>` or an ordinary Git checkout that does not use the bare `<repo>.git` layout).
3. Verify with `repo-registry list` and representative `repo-registry lookup <owner>/<repo>` calls against the live bucket that every seeded workspace's owning repository folders are present and that shared local checkouts (`tasks/`, `memory/`, `/workflows/local`) were not registered over their owning repositories.
4. Roll out the updated instructions and `toha/repo` hooks (`skills`, `workspace-dotfiles`, `workspace-ansible`, `workflows`).

## Verification

Run the isolated unit suite (no live NATS or OpenBao access needed):

```bash
python3 -m unittest tests/test_repo_registry.py -v
```
