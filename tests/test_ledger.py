"""Exercise ledger against the real skate, in a temporary store."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


LEDGER = Path(__file__).resolve().parents[1] / "dot_local/bin/executable_ledger"


@unittest.skipUnless(shutil.which("skate") and shutil.which("jq") and shutil.which("flock"),
                     "needs skate, jq and flock")
class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ledger-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("LEDGER_", "T3CODE_"))}
        self.env.update(SKATE_STORE=str(self.root / "kv"), T3CODE_THREAD_ID="thr-1")

    def ledger(self, *args, check=True, input=None, **settings):
        result = subprocess.run(["bash", str(LEDGER), *args], env={**self.env, **settings}, input=input,
                                text=True, capture_output=True, timeout=60)
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def records(self, *args):
        return json.loads(self.ledger("list", "--json", *args).stdout)

    def test_acquire_records_the_resource_in_the_thread_ledger(self):
        self.ledger("acquire", "worktree:/w/Repo", "--cleanup", "git worktree remove /w/Repo", "--verify", "test -d /w")
        [record] = self.records()
        self.assertEqual(record["db"], "thr-1")
        self.assertEqual(record["key"], "worktree:/w/Repo")  # Skate lowercases keys; the record keeps the case
        self.assertEqual(record["kind"], "worktree")
        self.assertEqual(record["acquired_by"], "thr-1")
        self.assertEqual(record["cleanup"], "git worktree remove /w/Repo")
        self.assertNotIn("instructions", record)

    def test_acquire_refuses_bad_input_and_duplicates(self):
        for args, message in (
            (["acquire", "nokind", "--cleanup", "x"], "bad key"),
            (["acquire", "a:b c", "--cleanup", "x"], "bad key"),
            (["acquire", "a:b@c", "--cleanup", "x"], "bad key"),
            (["acquire", "a:b"], "needs --cleanup or --instructions"),
        ):
            with self.subTest(args=args):
                result = self.ledger(*args, check=False)
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)
        self.ledger("acquire", "a:b", "--instructions", "one")
        result = self.ledger("acquire", "a:b", "--instructions", "two", check=False)
        self.assertIn("already in ledger thr-1", result.stderr)
        self.ledger("acquire", "a:b", "--instructions", "two", "--replace")
        self.assertEqual(self.records()[0]["instructions"], "two")

    def test_no_ledger_without_a_thread(self):
        result = self.ledger("list", check=False, T3CODE_THREAD_ID="")
        self.assertEqual(result.returncode, 2)
        self.assertIn("no ledger", result.stderr)
        self.ledger("list", T3CODE_THREAD_ID="", LEDGER_DB="task-1")

    def test_handoff_moves_the_resource_and_keeps_its_history(self):
        self.ledger("acquire", "boat:sandbox/sbx_1", "--cleanup", "boat delete --yes sbx_1")
        self.assertEqual(self.ledger("handoff", "--to", "task-7", "boat:sandbox/sbx_1").stdout,
                         "boat:sandbox/sbx_1 -> task-7\n")
        self.assertEqual(self.records(), [])
        [record] = self.records("--all")
        self.assertEqual(record["db"], "task-7")
        self.assertEqual(record["acquired_in"], "thr-1")
        self.assertEqual([(h["from"], h["to"], h["by"]) for h in record["handoffs"]], [("thr-1", "task-7", "thr-1")])
        result = self.ledger("handoff", "--to", "task-8", "boat:sandbox/sbx_1", check=False)
        self.assertIn("not in ledger thr-1", result.stderr)

    def test_acquire_warns_when_another_ledger_holds_the_key(self):
        self.ledger("acquire", "a:b", "--instructions", "x", LEDGER_DB="other")
        self.assertIn("also in ledger other", self.ledger("acquire", "a:b", "--instructions", "x").stderr)

    def test_release(self):
        self.ledger("acquire", "a:b", "--instructions", "x")
        self.ledger("acquire", "a:c", "--instructions", "x", LEDGER_DB="other")
        self.ledger("release", "a:b")
        result = self.ledger("release", "a:b", check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("not in ledger thr-1", result.stderr)
        self.ledger("release", "--missing-ok", "a:b")
        self.ledger("release", "--all-dbs", "a:c")
        self.assertEqual(self.records("--all"), [])

    def test_clean_runs_cleanups_honours_verify_and_keeps_what_is_left(self):
        present = self.root / "present"
        present.mkdir()
        self.ledger("acquire", "dir:present", "--cleanup", f"rm -r '{present}'", "--verify", f"test -d '{present}'")
        self.ledger("acquire", "dir:gone", "--cleanup", "false", "--verify", "test -d /nonexistent-ledger-test")
        self.ledger("acquire", "dir:unknown", "--cleanup", "true", "--verify", "exit 7")  # unknown: clean up
        self.ledger("acquire", "dir:broken", "--cleanup", "false")
        self.ledger("acquire", "gh:branch/x", "--instructions", "delete branch x")
        dry = self.ledger("clean", "--dry-run")
        self.assertIn("gh:branch/x\tBY HAND: delete branch x", dry.stdout)
        self.assertTrue(present.exists())
        result = self.ledger("clean", check=False)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(present.exists())
        self.assertIn("dir:gone: already gone, released", result.stdout)
        self.assertIn("dir:present: cleaned up, released", result.stdout)
        self.assertIn("dir:unknown: cleaned up, released", result.stdout)
        self.assertIn("dir:broken: cleanup failed, kept", result.stderr)
        self.assertIn("gh:branch/x: by hand, kept: delete branch x", result.stdout)
        self.assertEqual(sorted(r["key"] for r in self.records()), ["dir:broken", "gh:branch/x"])

    def test_clean_named_keys_only(self):
        self.ledger("acquire", "a:one", "--cleanup", "true")
        self.ledger("acquire", "a:two", "--cleanup", "true")
        self.ledger("clean", "A:One")
        self.assertEqual([r["key"] for r in self.records()], ["a:two"])
        self.assertIn("not in ledger", self.ledger("clean", "a:none", check=False).stderr)

    def test_a_cleanup_that_calls_ledger_does_not_deadlock(self):
        self.ledger("acquire", "a:self", "--cleanup", f"bash '{LEDGER}' release --missing-ok --all-dbs a:self")
        self.assertIn("a:self: cleaned up, released", self.ledger("clean").stdout)

    def test_parallel_writers_to_one_ledger_all_land(self):
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(lambda i: self.ledger("acquire", f"k:{i}", "--cleanup", "true", check=False),
                                    range(8)))
        self.assertEqual([r.returncode for r in results], [0] * 8, [r.stderr for r in results])
        self.assertEqual(len(self.records()), 8)

    def test_ledger_names_are_canonical(self):
        # A delegated task's thread id holds `%` and may hold `/`; skate lowercases names and cuts them at `/`.
        thread = "thread:delegated-task:command%3Amcp/X y"
        self.ledger("acquire", "a:b", "--instructions", "x", T3CODE_THREAD_ID=thread)
        self.assertEqual(self.ledger("dbs").stdout, "thread:delegated-task:command%3amcp%2fx%20y\t1\n")
        self.assertEqual(json.loads(self.ledger("list", "--json", T3CODE_THREAD_ID=thread).stdout)[0]["key"], "a:b")
        self.ledger("handoff", "--to", "Task-9", "a:b", T3CODE_THREAD_ID=thread)
        self.ledger("--db", "TASK-9", "show", "a:b")
        self.ledger("--db", "task-9", "release", "a:b")
        self.ledger("--db", "x@y", "acquire", "a:c", "--instructions", "x")
        self.assertEqual(self.ledger("dbs").stdout, "x%40y\t1\n")

    def test_an_emptied_ledger_is_deleted(self):
        self.ledger("acquire", "a:1", "--instructions", "x")
        self.ledger("acquire", "a:2", "--instructions", "x", LEDGER_DB="task-3")
        self.ledger("handoff", "--to", "task-4", "a:1")
        self.ledger("release", "--all-dbs", "a:2")
        self.assertEqual(self.ledger("dbs").stdout, "task-4\t1\n")

    def test_dbs_counts_entries(self):
        self.ledger("acquire", "a:1", "--instructions", "x")
        self.ledger("acquire", "a:2", "--instructions", "x")
        self.ledger("acquire", "a:1", "--instructions", "x", LEDGER_DB="task-2")
        self.assertEqual(self.ledger("dbs").stdout, "task-2\t1\nthr-1\t2\n")

    # --- export and import: two stores stand in for two machines ---

    def other(self, *args, check=True, **settings):
        return self.ledger(*args, check=check, SKATE_STORE=str(self.root / "kv-other"), **settings)

    def seed(self):
        self.ledger("--db", "svc", "acquire", "a:One", "--cleanup", "rm -r /x", "--verify", "test -d /x || exit 1")
        self.ledger("--db", "svc", "acquire", "gh:repo/o/r", "--instructions", "Delete o/r when retired",
                    T3CODE_THREAD_ID="thr-0")
        self.ledger("--db", "svc", "handoff", "--to", "task-1", "gh:repo/o/r", T3CODE_THREAD_ID="thr-0")
        self.ledger("--db", "task-1", "handoff", "--to", "svc", "gh:repo/o/r")

    def test_export_import_round_trip_keeps_every_field(self):
        self.seed()
        before = json.loads(self.ledger("--db", "svc", "export").stdout)
        self.assertEqual((before["ledger_export"], before["db"], before["exported_by"]), (1, "svc", "thr-1"))
        self.assertIn("host", before)
        result = self.other("--db", "svc", "import", input=json.dumps(before), T3CODE_THREAD_ID="thr-2")
        self.assertEqual(result.stdout, "a:One -> svc\ngh:repo/o/r -> svc\n")
        # The source is never released by an import; the command to do it is printed.
        self.assertIn("ledger --db svc release a:One gh:repo/o/r\n", result.stderr)
        self.assertEqual(len(self.records("--all")), 2)
        after = json.loads(self.other("--db", "svc", "export").stdout)["entries"]
        for record in after:
            move = record["handoffs"].pop()
            self.assertEqual((move["from"], move["to"], move["by"], move["via"]), ("svc", "svc", "thr-2", "import"))
            self.assertEqual(move["from_host"], before["host"])
            self.assertIn("at", move)
        self.assertEqual(after, before["entries"])
        self.assertEqual(len(before["entries"][1]["handoffs"]), 2)  # the existing history came along

        # Running the printed command on the source finishes the move.
        release = result.stderr.strip().splitlines()[-1].split()[1:]
        self.ledger(*release)
        self.assertEqual(self.records("--all"), [])

    def test_export_chosen_keys(self):
        self.seed()
        exported = json.loads(self.ledger("--db", "svc", "export", "GH:repo/o/r").stdout)
        self.assertEqual([r["key"] for r in exported["entries"]], ["gh:repo/o/r"])
        self.assertIn("not in ledger svc", self.ledger("--db", "svc", "export", "a:none", check=False).stderr)

    def test_import_refuses_to_overwrite_unless_told(self):
        self.seed()
        exported = self.ledger("--db", "svc", "export").stdout
        self.other("--db", "svc", "acquire", "a:one", "--instructions", "local copy")
        result = self.other("--db", "svc", "import", input=exported, check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("nothing imported", result.stderr)
        self.assertIn("a:One", result.stderr)
        records = json.loads(self.other("list", "--json", "--all").stdout)
        self.assertEqual([(r["key"], r.get("instructions")) for r in records], [("a:one", "local copy")])
        self.other("--db", "svc", "import", "--replace", input=exported)
        records = json.loads(self.other("list", "--json", "--all").stdout)
        self.assertEqual(sorted(r["key"] for r in records), ["a:One", "gh:repo/o/r"])
        self.assertEqual(records[0]["cleanup"], "rm -r /x")

    def test_import_from_a_file_and_from_list_json(self):
        self.seed()
        path = self.root / "svc.json"
        path.write_text(self.ledger("--db", "svc", "list", "--json").stdout)  # a bare list: db per record, no host
        result = self.other("--db", "new", "import", str(path))
        self.assertIn("ledger --db svc release", result.stderr)
        [record, _] = json.loads(self.other("--db", "new", "export").stdout)["entries"]
        self.assertNotIn("db", record)
        self.assertEqual({k: record["handoffs"][-1][k] for k in ("from", "to")}, {"from": "svc", "to": "new"})
        self.assertNotIn("from_host", record["handoffs"][-1])

    def test_import_into_its_own_ledger_has_nothing_to_release(self):
        self.seed()
        exported = self.ledger("--db", "svc", "export").stdout
        result = self.ledger("--db", "svc", "import", "--replace", input=exported)
        self.assertIn("nothing to release", result.stderr)
        self.assertNotIn(" release ", result.stderr)

    def test_import_rejects_what_is_not_an_export(self):
        for text, message in (("nope", "parse error"), ('{"x": 1}', "not a ledger export"),
                              ('[{"kind": "a"}]', "has no key"), ('[{"key": "bad key"}]', "bad key"),
                              ('[{"key": "a:b"}, {"key": "A:B"}]', "holds a key twice")):
            with self.subTest(text=text):
                result = self.other("--db", "svc", "import", input=text, check=False)
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)
        self.assertEqual(self.other("dbs").stdout, "")


if __name__ == "__main__":
    unittest.main()
