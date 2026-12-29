from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "dot_local/bin/executable_repo-registry"

FAKE_NATS = r"""#!/usr/bin/env python3
import fnmatch
import json
import os
import sys
import time
from pathlib import Path

state_path = Path(os.environ["FAKE_NATS_STATE"])
log_path = Path(os.environ["FAKE_NATS_LOG"])

args = sys.argv[1:]
server = None
creds = None
i = 0
mode = None
while i < len(args):
    if args[i] in ("-s", "--server"):
        server = args[i + 1]
        i += 2
    elif args[i] == "--creds":
        creds = args[i + 1]
        i += 2
    elif args[i] in ("kv", "pub", "publish"):
        mode = args[i]
        i += 1
        break
    else:
        i += 1

sub_args = args[i:]
creds_mode = None
creds_text = None
if creds and os.path.exists(creds):
    creds_mode = oct(os.stat(creds).st_mode & 0o777)
    creds_text = Path(creds).read_text(encoding="utf-8")

with log_path.open("a", encoding="utf-8") as lf:
    lf.write(json.dumps({"server": server, "creds": creds, "creds_mode": creds_mode, "mode": mode, "args": sub_args}) + "\n")

if os.environ.get("FAKE_NATS_SLEEP"):
    marker = os.environ.get("FAKE_NATS_READY_FILE")
    if marker:
        Path(marker).write_text(creds or "", encoding="utf-8")
    time.sleep(float(os.environ["FAKE_NATS_SLEEP"]))

if creds_text is not None and creds_text.strip() != os.environ.get("EXPECTED_CREDS", "FAKE-NATS-CREDS"):
    print("nats: error: authorization violation", file=sys.stderr)
    sys.exit(1)

if state_path.exists():
    db = json.loads(state_path.read_text(encoding="utf-8"))
else:
    db = {"seq": 0, "buckets": {}}

def save():
    state_path.write_text(json.dumps(db), encoding="utf-8")

if mode in ("pub", "publish"):
    headers = {}
    pos = []
    j = 0
    while j < len(sub_args):
        a = sub_args[j]
        if a in ("-H", "--header"):
            k, v = sub_args[j + 1].split(":", 1)
            headers[k.strip()] = v.strip()
            j += 2
        elif a.startswith("-"):
            j += 1
        else:
            pos.append(a)
            j += 1
    subject = pos[0]
    if not subject.startswith("$KV."):
        print(f"unexpected pub subject: {subject}", file=sys.stderr)
        sys.exit(1)
    _, bucket, key = subject.split(".", 2)
    b = db["buckets"].setdefault(bucket, {})
    if os.environ.get("FAKE_NATS_RACE_BUMP") == "1" and key in b:
        db["seq"] += 1
        b[key]["rev"] = db["seq"]
        save()
    if headers.get("KV-Operation") == "DEL":
        exp = headers.get("Nats-Expected-Last-Subject-Sequence")
        cur = b[key]["rev"] if key in b else 0
        if exp is not None and int(exp) != cur:
            print(f"nats: error: nats: wrong last sequence: {cur}", file=sys.stderr)
            sys.exit(1)
        if key in b:
            del b[key]
            save()
        sys.exit(0)
    print(f"unsupported pub headers: {headers}", file=sys.stderr)
    sys.exit(1)

sub = sub_args[0] if sub_args else ""
rest = sub_args[1:]

if sub == "get":
    raw = False
    want_rev = None
    pos = []
    j = 0
    while j < len(rest):
        a = rest[j]
        if a == "--raw":
            raw = True
            j += 1
        elif a == "--revision":
            want_rev = int(rest[j + 1])
            j += 2
        else:
            pos.append(a)
            j += 1
    bucket, key = pos[0], pos[1]
    entry = db["buckets"].get(bucket, {}).get(key)
    if not entry:
        print("nats: error: nats: key not found", file=sys.stderr)
        sys.exit(1)
    if want_rev is not None and entry["rev"] != want_rev:
        print("nats: error: nats: key not found", file=sys.stderr)
        sys.exit(1)
    if raw:
        sys.stdout.write(entry["value"])
    else:
        print(f"{bucket} > {key} revision: {entry['rev']} created @ 2026-12-29 00:00:00")
        print()
        val = entry["value"]
        if len(val) > 120:
            print(f"Showing first 120 bytes of {len(val)}, use --raw for full data")
            print()
            print(val[:120])
        else:
            print(val)
        handoff_mode = os.environ.get("FAKE_NATS_HANDOFF_AFTER_GET", "")
        if handoff_mode == "every" or (handoff_mode == "1" and not db.get("handoff_done")):
            updated = json.loads(entry["value"])
            updated["workspace"] = "toolchain"
            updated["project_id"] = "proj-other-skills"
            db["seq"] += 1
            db["buckets"][bucket][key] = {"value": json.dumps(updated), "rev": db["seq"]}
            if handoff_mode == "1":
                db["handoff_done"] = True
            save()
    sys.exit(0)

if sub == "create":
    bucket, key, value = rest[0], rest[1], rest[2]
    b = db["buckets"].setdefault(bucket, {})
    if key in b:
        print(f"nats: error: nats: wrong last sequence: {b[key]['rev']}", file=sys.stderr)
        sys.exit(1)
    db["seq"] += 1
    b[key] = {"value": value, "rev": db["seq"]}
    save()
    print(value)
    sys.exit(0)

if sub == "update":
    bucket, key, value, rev = rest[0], rest[1], rest[2], int(rest[3])
    b = db["buckets"].setdefault(bucket, {})
    if key not in b or b[key]["rev"] != rev:
        cur = b[key]["rev"] if key in b else 0
        print(f"nats: error: nats: wrong last sequence: {cur}", file=sys.stderr)
        sys.exit(1)
    db["seq"] += 1
    b[key] = {"value": value, "rev": db["seq"]}
    save()
    print(value)
    sys.exit(0)

if sub == "del":
    pos = [a for a in rest if a not in ("-f", "--force")]
    if len(pos) < 2 or not pos[1]:
        print("BUCKET_DELETE_FORBIDDEN", file=sys.stderr)
        sys.exit(99)
    bucket, key = pos[0], pos[1]
    b = db["buckets"].setdefault(bucket, {})
    if key not in b:
        print("nats: error: nats: key not found", file=sys.stderr)
        sys.exit(1)
    del b[key]
    save()
    sys.exit(0)

if sub == "ls":
    bucket = rest[0]
    filt = rest[1] if len(rest) > 1 else None
    b = db["buckets"].get(bucket, {})
    keys = sorted(b.keys())
    if filt:
        keys = [k for k in keys if fnmatch.fnmatchcase(k, filt)]
    if not keys:
        print("No keys found in bucket")
    else:
        for k in keys:
            print(k)
    sys.exit(0)

print(f"unsupported kv subcommand: {sub}", file=sys.stderr)
sys.exit(2)
"""

FAKE_BAO = r"""#!/usr/bin/env python3
import os
import sys

if os.environ.get("FAKE_BAO_FAIL") == "1":
    print("Error reading kv/data/homelab/nats/workspace: permission denied", file=sys.stderr)
    sys.exit(1)

if sys.argv[1:] == ["kv", "get", "-field=creds", os.environ.get("EXPECTED_VAULT_PATH", "kv/homelab/nats/workspace")]:
    sys.stdout.write(os.environ.get("EXPECTED_CREDS", "FAKE-NATS-CREDS") + "\n")
    sys.exit(0)

print(f"unexpected bao args: {sys.argv[1:]}", file=sys.stderr)
sys.exit(1)
"""

FAKE_T3C = r"""#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

fixture = json.loads(Path(os.environ["FAKE_T3C_DATA"]).read_text(encoding="utf-8"))
args = [a for a in sys.argv[1:] if a != "--json"]
if args == ["server", "info"]:
    print(json.dumps({"data": {"environment": fixture["environment"]}, "exitCode": 0}))
    sys.exit(0)
if args == ["project", "list"]:
    print(json.dumps({"data": fixture["projects"], "exitCode": 0}))
    sys.exit(0)
print(f"unexpected t3c args: {sys.argv[1:]}", file=sys.stderr)
sys.exit(1)
"""


def write_exec(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


class RepoRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.fake_nats = self.bin_dir / "nats"
        self.fake_bao = self.bin_dir / "bao"
        self.fake_t3c = self.bin_dir / "t3c"
        write_exec(self.fake_nats, FAKE_NATS)
        write_exec(self.fake_bao, FAKE_BAO)
        write_exec(self.fake_t3c, FAKE_T3C)

        self.nats_state = self.root / "nats-state.json"
        self.nats_log = self.root / "nats-log.jsonl"
        self.t3c_data = self.root / "t3c-data.json"
        self.ws_config = self.root / "config.yml"

        self.ws_config.write_text(
            "workspace: kaizen\ndomain_name: kaizen.wyrd.internal\nnats_url: nats://nats.internal:4222\norg: wyrd-company\n",
            encoding="utf-8",
        )
        self.t3c_data.write_text(
            json.dumps(
                {
                    "environment": {
                        "environmentId": "env-kaizen-1",
                        "label": "kaizen.wyrd.internal",
                    },
                    "projects": [
                        {
                            "id": "proj-skills",
                            "title": "skills",
                            "workspaceRoot": str(self.root / "workspace/workspaces/skills"),
                            "archivedAt": None,
                        },
                        {
                            "id": "proj-rig",
                            "title": "rig.wyrd.team",
                            "workspaceRoot": str(self.root / "workspace/workspaces/rig.wyrd.team"),
                            "archivedAt": None,
                        },
                        {
                            "id": "proj-dotgithub",
                            "title": ".github",
                            "workspaceRoot": str(self.root / "workspace/infra/.github"),
                            "archivedAt": None,
                        },
                        {
                            "id": "proj-archived",
                            "title": "skills",
                            "workspaceRoot": str(self.root / "workspace/workspaces/skills"),
                            "archivedAt": "2026-12-01T00:00:00Z",
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_cli(
        self,
        args: list[str],
        extra_env: dict[str, str] | None = None,
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.update(
            {
                "WYRD_WORKSPACE_CONFIG": str(self.ws_config),
                "REPO_REGISTRY_NATS_BIN": str(self.fake_nats),
                "REPO_REGISTRY_BAO_BIN": str(self.fake_bao),
                "REPO_REGISTRY_T3C_BIN": str(self.fake_t3c),
                "FAKE_NATS_STATE": str(self.nats_state),
                "FAKE_NATS_LOG": str(self.nats_log),
                "FAKE_T3C_DATA": str(self.t3c_data),
                "EXPECTED_CREDS": "FAKE-NATS-CREDS",
            }
        )
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["python3", str(SCRIPT), *args],
            env=env,
            cwd=str(cwd or self.root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_register_lookup_check_and_creds_permissions(self) -> None:
        repo_path = self.root / "workspace/workspaces/skills"
        repo_path.mkdir(parents=True)

        p = self.run_cli(["check", "wyrd-company/skills", "--path", str(repo_path), "--allow-tmp", "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["status"], "available")

        p = self.run_cli(["register", "git@github.com:Wyrd-Company/Skills.git", "--path", str(repo_path), "--allow-tmp", "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        reg = json.loads(p.stdout)
        self.assertEqual(reg["status"], "created")
        self.assertEqual(reg["key"], "github=com.wyrd-company.skills")
        self.assertEqual(reg["record"]["project_id"], "proj-skills")
        self.assertEqual(reg["record"]["environment_id"], "env-kaizen-1")
        self.assertEqual(reg["record"]["workspace"], "kaizen")

        # Ephemeral creds file must have been 0600 and deleted after exit.
        log_entries = [json.loads(line) for line in self.nats_log.read_text(encoding="utf-8").splitlines()]
        self.assertTrue(log_entries)
        for entry in log_entries:
            self.assertEqual(entry["creds_mode"], "0o600")
            self.assertFalse(os.path.exists(entry["creds"]))

        # Lookup works with HTTPS URL, owner/repo, and host/owner/repo.
        for spec in ("wyrd-company/skills", "github.com/wyrd-company/skills", "https://github.com/wyrd-company/skills.git"):
            lp = self.run_cli(["lookup", spec, "--json"])
            self.assertEqual(lp.returncode, 0, lp.stderr)
            data = json.loads(lp.stdout)
            self.assertEqual(data["repo"], "github.com/wyrd-company/skills")
            self.assertEqual(data["project_id"], "proj-skills")
            self.assertEqual(data["revision"], 1)

        # Idempotent check and re-register at the same path succeed via CAS update.
        cp = self.run_cli(["check", "wyrd-company/skills", "--path", str(repo_path), "--allow-tmp", "--json"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(json.loads(cp.stdout)["status"], "owned_here")

        rp = self.run_cli(["register", "wyrd-company/skills", "--path", str(repo_path), "--allow-tmp", "--json"])
        self.assertEqual(rp.returncode, 0, rp.stderr)
        self.assertEqual(json.loads(rp.stdout)["status"], "updated")

    def test_dotted_repo_names_and_owner_filter(self) -> None:
        rig_path = self.root / "workspace/workspaces/rig.wyrd.team"
        dotgh_path = self.root / "workspace/infra/.github"
        rig_path.mkdir(parents=True)
        dotgh_path.mkdir(parents=True)

        p1 = self.run_cli(["register", "wyrd-company/rig.wyrd.team", "--path", str(rig_path), "--allow-tmp", "--json"])
        self.assertEqual(p1.returncode, 0, p1.stderr)
        self.assertEqual(json.loads(p1.stdout)["key"], "github=com.wyrd-company.rig=wyrd=team")

        p2 = self.run_cli(["register", "wyrd-company/.github", "--path", str(dotgh_path), "--allow-tmp", "--json"])
        self.assertEqual(p2.returncode, 0, p2.stderr)
        self.assertEqual(json.loads(p2.stdout)["key"], "github=com.wyrd-company.=github")

        lp = self.run_cli(["list", "--owner", "wyrd-company", "--json"])
        self.assertEqual(lp.returncode, 0, lp.stderr)
        repos = [item["repo"] for item in json.loads(lp.stdout)]
        self.assertEqual(repos, ["github.com/wyrd-company/.github", "github.com/wyrd-company/rig.wyrd.team"])

    def test_conflict_detection_and_migration_replace(self) -> None:
        repo_path = self.root / "workspace/workspaces/skills"
        repo_path.mkdir(parents=True)
        self.assertEqual(
            self.run_cli(["register", "wyrd-company/skills", "--path", str(repo_path), "--allow-tmp"]).returncode,
            0,
        )

        # Another workspace sees exit code 4 on both check and register without --replace.
        other_cfg = self.root / "other-config.yml"
        other_cfg.write_text(
            "workspace: toolchain\ndomain_name: toolchain.wyrd.internal\nnats_url: nats://nats.internal:4222\n",
            encoding="utf-8",
        )
        other_t3c = self.root / "other-t3c.json"
        other_path = self.root / "other/skills"
        other_path.mkdir(parents=True)
        other_t3c.write_text(
            json.dumps(
                {
                    "environment": {"environmentId": "env-toolchain-2", "label": "toolchain.wyrd.internal"},
                    "projects": [{"id": "proj-other-skills", "title": "skills", "workspaceRoot": str(other_path), "archivedAt": None}],
                }
            ),
            encoding="utf-8",
        )
        other_env = {"WYRD_WORKSPACE_CONFIG": str(other_cfg), "FAKE_T3C_DATA": str(other_t3c)}

        c_other = self.run_cli(["check", "wyrd-company/skills", "--path", str(other_path), "--allow-tmp"], extra_env=other_env)
        self.assertEqual(c_other.returncode, 4)
        self.assertIn("kaizen", c_other.stderr)

        r_other = self.run_cli(["register", "wyrd-company/skills", "--path", str(other_path), "--allow-tmp"], extra_env=other_env)
        self.assertEqual(r_other.returncode, 4)
        self.assertIn("--replace", r_other.stderr)

        # Migration with --replace succeeds via CAS update.
        r_replace = self.run_cli(
            ["register", "wyrd-company/skills", "--path", str(other_path), "--replace", "--allow-tmp", "--json"],
            extra_env=other_env,
        )
        self.assertEqual(r_replace.returncode, 0, r_replace.stderr)
        data = json.loads(r_replace.stdout)
        self.assertEqual(data["status"], "replaced")
        self.assertEqual(data["record"]["workspace"], "toolchain")
        self.assertEqual(data["record"]["project_id"], "proj-other-skills")

    def test_remove_guards_and_not_found(self) -> None:
        p_missing = self.run_cli(["lookup", "wyrd-company/nonexistent"])
        self.assertEqual(p_missing.returncode, 3)

        repo_path = self.root / "workspace/workspaces/skills"
        repo_path.mkdir(parents=True)
        self.assertEqual(
            self.run_cli(["register", "wyrd-company/skills", "--path", str(repo_path), "--allow-tmp"]).returncode,
            0,
        )

        # Non-interactive remove requires --yes.
        p_noyes = self.run_cli(["remove", "wyrd-company/skills"])
        self.assertEqual(p_noyes.returncode, 2)

        # Empty and whitespace-only --expected-workspace must be rejected (exit 2)
        # before OpenBao/NATS credential acquisition and without deleting.
        for bad_ws in ("", "   "):
            p_empty_ws = self.run_cli(
                ["remove", "wyrd-company/skills", "--expected-workspace", bad_ws, "--yes"],
                extra_env={"FAKE_BAO_FAIL": "1"},
            )
            self.assertEqual(p_empty_ws.returncode, 2, f"bad_ws={bad_ws!r}: {p_empty_ws.stderr}")
        self.assertEqual(self.run_cli(["lookup", "wyrd-company/skills"]).returncode, 0)

        # --expected-workspace mismatch refuses removal with exit 4.
        p_mismatch = self.run_cli(["remove", "wyrd-company/skills", "--expected-workspace", "toolchain", "--yes"])
        self.assertEqual(p_mismatch.returncode, 4)

        # Concurrent revision change immediately before conditional publication fails with exit 4 and preserves the entry.
        p_race = self.run_cli(
            ["remove", "wyrd-company/skills", "--expected-workspace", "kaizen", "--yes"],
            extra_env={"FAKE_NATS_RACE_BUMP": "1"},
        )
        self.assertEqual(p_race.returncode, 4)
        self.assertEqual(self.run_cli(["lookup", "wyrd-company/skills"]).returncode, 0)

        # Matching --expected-workspace with --yes removes the entry.
        p_ok = self.run_cli(["remove", "wyrd-company/skills", "--expected-workspace", "kaizen", "--yes", "--json"])
        self.assertEqual(p_ok.returncode, 0, p_ok.stderr)
        self.assertEqual(json.loads(p_ok.stdout)["status"], "removed")

        self.assertEqual(self.run_cli(["lookup", "wyrd-company/skills"]).returncode, 3)

    def test_remove_handoff_eviction_after_get_reports_conflict_and_preserves_owner(self) -> None:
        repo_path = self.root / "workspace/workspaces/skills"
        repo_path.mkdir(parents=True)
        self.assertEqual(
            self.run_cli(["register", "wyrd-company/skills", "--path", str(repo_path), "--allow-tmp"]).returncode,
            0,
        )
        self.nats_log.unlink()

        # Simulate JetStream history=1 handoff right after the initial kv get returns:
        # source revision is evicted and replaced by destination workspace "toolchain".
        # Retry must fetch the new revision via --raw and return exit 4 (conflict), not exit 3.
        p_handoff = self.run_cli(
            ["remove", "wyrd-company/skills", "--expected-workspace", "kaizen", "--yes"],
            extra_env={"FAKE_NATS_HANDOFF_AFTER_GET": "1"},
        )
        self.assertEqual(p_handoff.returncode, 4, p_handoff.stderr)

        # Destination workspace registration (>120 bytes) must remain intact and readable.
        p_lookup = self.run_cli(["lookup", "wyrd-company/skills", "--json"])
        self.assertEqual(p_lookup.returncode, 0, p_lookup.stderr)
        self.assertGreater(len(p_lookup.stdout), 120)
        self.assertEqual(json.loads(p_lookup.stdout)["workspace"], "toolchain")

        # Even if concurrent overwrites evict every retry attempt, remove must report exit 4 (conflict), not exit 3.
        p_every = self.run_cli(
            ["remove", "wyrd-company/skills", "--expected-workspace", "toolchain", "--yes"],
            extra_env={"FAKE_NATS_HANDOFF_AFTER_GET": "every"},
        )
        self.assertEqual(p_every.returncode, 4, p_every.stderr)
        p_lookup2 = self.run_cli(["lookup", "wyrd-company/skills", "--json"])
        self.assertEqual(p_lookup2.returncode, 0, p_lookup2.stderr)
        self.assertEqual(json.loads(p_lookup2.stdout)["workspace"], "toolchain")

    def test_skips_temporary_checkout_paths_before_bao(self) -> None:
        # Without --allow-tmp, paths under TMPDIR skip BEFORE reading OpenBao credentials,
        # both with --path and when cwd itself is under TMPDIR.
        for cmd in (
            ["check", "wyrd-company/skills", "--path", str(self.root / "workspace/workspaces/skills"), "--json"],
            ["check", "wyrd-company/skills", "--json"],
            ["register", "wyrd-company/skills", "--path", str(self.root / "workspace/workspaces/skills"), "--json"],
            ["register", "wyrd-company/skills", "--json"],
        ):
            p = self.run_cli(cmd, extra_env={"FAKE_BAO_FAIL": "1"}, cwd=self.root)
            self.assertEqual(p.returncode, 0, f"{cmd}: {p.stderr}")
            self.assertEqual(json.loads(p.stdout)["status"], "skipped_tmp")

        # REPO_REGISTRY_SKIP=1 skips check and register before even calling bao/nats (for migration prep).
        p_skip_check = self.run_cli(
            ["check", "wyrd-company/skills", "--allow-tmp", "--json"],
            extra_env={"REPO_REGISTRY_SKIP": "1", "FAKE_BAO_FAIL": "1"},
        )
        self.assertEqual(p_skip_check.returncode, 0, p_skip_check.stderr)
        self.assertEqual(json.loads(p_skip_check.stdout)["status"], "skipped_env")

        p_skip_reg = self.run_cli(
            ["register", "wyrd-company/skills", "--allow-tmp", "--json"],
            extra_env={"REPO_REGISTRY_SKIP": "1", "FAKE_BAO_FAIL": "1"},
        )
        self.assertEqual(p_skip_reg.returncode, 0, p_skip_reg.stderr)
        self.assertEqual(json.loads(p_skip_reg.stdout)["status"], "skipped_env")

    def test_sync_scans_bare_repo_folders_including_dot_repos(self) -> None:
        ws_dir = self.root / "workspace"
        skills_dir = ws_dir / "workspaces/skills"
        bare = skills_dir / "skills.git"
        bare.mkdir(parents=True)
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(bare), "remote", "add", "origin", "git@github.com:wyrd-company/skills.git"], check=True)

        dotgh_dir = ws_dir / "infra/.github"
        dotgh_bare = dotgh_dir / ".github.git"
        dotgh_bare.mkdir(parents=True)
        subprocess.run(["git", "init", "--bare", str(dotgh_bare)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(dotgh_bare), "remote", "add", "origin", "git@github.com:wyrd-company/.github.git"], check=True)

        # Non-repo dotdirs such as .skills must still be ignored.
        (ws_dir / "workspaces/.skills").mkdir(parents=True)

        p_dry = self.run_cli(["sync", "--workspace-dir", str(ws_dir), "--dry-run", "--json"])
        self.assertEqual(p_dry.returncode, 0, p_dry.stderr)
        dry_items = json.loads(p_dry.stdout)
        self.assertEqual([item["repo"] for item in dry_items], ["github.com/wyrd-company/.github", "github.com/wyrd-company/skills"])

        p_sync = self.run_cli(["sync", "--workspace-dir", str(ws_dir), "--json"])
        self.assertEqual(p_sync.returncode, 0, p_sync.stderr)
        sync_items = json.loads(p_sync.stdout)
        self.assertEqual(len(sync_items), 2)
        self.assertTrue(all(item["status"] == "created" for item in sync_items))

        p_lookup = self.run_cli(["lookup", "wyrd-company/.github", "--json"])
        self.assertEqual(p_lookup.returncode, 0, p_lookup.stderr)
        self.assertEqual(json.loads(p_lookup.stdout)["project_id"], "proj-dotgithub")

    def test_sigterm_cleans_up_ephemeral_creds_file(self) -> None:
        ready = self.root / "nats-ready.txt"
        env = os.environ.copy()
        env.update(
            {
                "WYRD_WORKSPACE_CONFIG": str(self.ws_config),
                "REPO_REGISTRY_NATS_BIN": str(self.fake_nats),
                "REPO_REGISTRY_BAO_BIN": str(self.fake_bao),
                "REPO_REGISTRY_T3C_BIN": str(self.fake_t3c),
                "FAKE_NATS_STATE": str(self.nats_state),
                "FAKE_NATS_LOG": str(self.nats_log),
                "FAKE_T3C_DATA": str(self.t3c_data),
                "EXPECTED_CREDS": "FAKE-NATS-CREDS",
                "FAKE_NATS_SLEEP": "10",
                "FAKE_NATS_READY_FILE": str(ready),
            }
        )
        proc = subprocess.Popen(
            ["python3", str(SCRIPT), "lookup", "wyrd-company/skills"],
            env=env,
            cwd=str(self.root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + 5.0
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(ready.exists(), "fake nats did not start in time")
        creds_path = Path(ready.read_text(encoding="utf-8").strip())
        self.assertTrue(creds_path.exists())
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, 128 + signal.SIGTERM)
        self.assertFalse(creds_path.exists(), f"ephemeral creds file survived SIGTERM: {creds_path}")
        self.assertFalse(creds_path.parent.exists(), f"ephemeral creds dir survived SIGTERM: {creds_path.parent}")

    def test_rejects_invalid_specifiers_and_bao_errors_do_not_leak_creds(self) -> None:
        for bad in ("", "just-one-segment", "a/b/c/d", "wyrd-company/bad repo", "wyrd-company/..", "wyrd-company/a..b"):
            p = self.run_cli(["lookup", bad])
            self.assertEqual(p.returncode, 2, f"expected usage error for {bad!r}, got {p.returncode}")

        p_bao = self.run_cli(["lookup", "wyrd-company/skills"], extra_env={"FAKE_BAO_FAIL": "1"})
        self.assertEqual(p_bao.returncode, 1)
        self.assertNotIn("FAKE-NATS-CREDS", p_bao.stderr)
        self.assertNotIn("FAKE-NATS-CREDS", p_bao.stdout)


if __name__ == "__main__":
    unittest.main()
