# Ledger

`ledger` (`dot_local/bin/executable_ledger`) records what a thread or task acquires, such as Boat sandboxes, worktrees, branches and preview deployments, together with how to remove each one. Whoever closes the work later, whether the same agent, another agent or a person, reads the ledger instead of searching a transcript.

The `ledger` skill (wyrd-company/skills) covers when agents use it. This page covers how it works.

## Store

Each ledger is a [Skate](https://github.com/charmbracelet/skate) database in the default store, `~/.local/share/charm/kv` (or `SKATE_STORE`). workspace-template binds `state/charm` there, so ledgers survive a container rebuild. Skate v1 is local only: a ledger is visible to this workspace's container, not to Boat sandboxes or other machines. To move a ledger to another machine, use [`export` and `import`](#moving-a-ledger-between-machines).

- **Ledger name.** `--db`, else `LEDGER_DB`, else `T3CODE_THREAD_ID`. A task's ledger is `task-<id>`. Skate lowercases database names and cuts them at a `/`, and thread ids can hold both (a delegated task's is `thread:delegated-task:command%3Amcp...`). So `ledger` lowercases every name and percent-encodes, in lowercase hex, each character outside `a-z 0-9 . _ : % -`. `Task-7` and `task-7` are one ledger. When a release or handoff empties a ledger, the ledger is deleted.
- **Key.** `kind:name`, naming the resource itself, so the same resource always has the same key: `boat:sandbox/<id>`, `worktree:<path>`, `gh:branch/<owner>/<repo>/<branch>`. Skate lowercases keys. The record keeps the original case for display, and `Foo:x` and `foo:x` are the same resource.
- **Value.** A one-line JSON record:

  ```json
  {"key": "boat:sandbox/sbx_1", "kind": "boat", "acquired_at": "2026-11-15T22:50:15Z",
   "acquired_by": "<thread>", "acquired_in": "<ledger>", "cleanup": "boat delete --yes sbx_1",
   "instructions": "...", "verify": "...", "handoffs": [{"at": "...", "from": "...", "to": "...", "by": "..."}]}
  ```

  - `cleanup` is a shell command that removes the resource. It must be safe to run twice.
  - `instructions` is for resources that someone has to remove by hand.
  - `verify` is optional. It exits 0 while the resource exists, 1 once it is gone, and anything else for unknown.

## Commands

```sh
ledger acquire worktree:/workspace/r/worktrees/x --cleanup "git -C /workspace/r worktree remove x" \
  --verify "test -d /workspace/r/worktrees/x || exit 1"
ledger acquire gh:branch/o/r/feat-x --instructions "Delete branch feat-x once PR #12 merges"
ledger list                      # this thread's ledger; --all for every ledger, --json for records
ledger show KEY
ledger handoff --to task-42 KEY  # another ledger is now responsible for it
ledger release KEY               # it is gone (removed some other way); does not run the cleanup
ledger clean [--dry-run] [KEY]   # verify, run cleanups, release what succeeded; exit 1 if anything is left
ledger dbs                       # ledgers and their entry counts
ledger export [KEY...]           # the ledger, or the KEYs given, as JSON on stdout
ledger import [--replace] [FILE] # an export, from stdin or FILE, into this ledger
```

`handoff` writes the target before it deletes the source. If it stops halfway, the resource is in both ledgers, never in neither, and a cleanup that is safe to run twice makes that harmless. `acquire` warns when another ledger already holds the key.

## Moving a ledger between machines

`handoff` moves entries between ledgers in one store. To move them to another machine, such as when a project moves to another workspace, pipe an export into an import, then release the source:

```sh
ssh source-host ledger --db service-x export | ledger --db service-x import
# check the entries here, then run the release command the import printed, on the source:
ssh source-host ledger --db service-x release KEY...
```

- **Export** prints one JSON object: `{"ledger_export": 1, "db", "host", "workspace", "store", "exported_at", "exported_by", "entries": [...]}`. `entries` are the stored records unchanged, with every field and their `handoffs`. `store` is a random id kept in `<store>.id`, which tells an import whether its export came from the same store. Name KEYs to export only those. A KEY that is not in the ledger is an error.
- **Import** reads an export from stdin, or from FILE. It also reads the bare list that `list --json` prints, taking each record's source ledger from its `db` field, with no source machine. Each record is stored as it was exported, with one handoff appended: `{"at", "from", "to", "by", "from_host", "from_workspace", "to_host", "to_workspace", "via": "import"}`. `from` is the source ledger, `to` is this one and `by` is the thread (`T3CODE_THREAD_ID`, else the user). Empty fields are left out. `acquired_at`, `acquired_by` and `acquired_in` are not changed.
- **Overwriting.** If any key is already in the ledger, import writes nothing, lists the keys and exits 2. `--replace` overwrites them with the imported records, discarding the local ones. The whole import runs under one hold of the lock, so the keys are checked and written without another writer between.
- **The source.** Import never touches the source. It reads each written record back and only then prints, on stderr, the `ledger --db SRC release KEY...` that removes the moved keys from the source, naming the source host and workspace. Run it on the source once you have checked the import, for example with `ledger list`. Until then the entries are in both ledgers, so a cleanup that is safe to run twice keeps them harmless, as with `handoff`. When an import reads an export of the same ledger in the same store, there is nothing to release and no command is printed.

Import exits 0 when every entry was written and read back, and 2 on bad input, a conflict without `--replace`, or a failed write. On a failed write, the entries written before it stay, and running the import again with `--replace` completes it.

## Locking

Skate's store (Badger) allows one writer per database at a time. A second concurrent `skate set` on the same database fails rather than waiting. `ledger` holds an `flock` on `<store>.lock` around every store access and retries briefly. Use `ledger` rather than calling `skate` directly on these databases. `clean` runs cleanup commands without holding the lock, because a cleanup may itself call `ledger`, as `boat delete` does.

## Automatic entries

- **Boat.** The `boat` wrapper acquires `boat:sandbox/<id>` after `boat new` and `boat fork`, with `boat delete --yes [--org ...] <id>` as the cleanup. After a successful `boat delete`, it releases the sandbox from whichever ledger holds it. See [boat.md](boat.md).

Tests: `python3 -m unittest tests.test_ledger tests.test_boat`. The ledger tests use the real `skate` in temporary stores; the export and import tests use two stores to stand in for two machines.
