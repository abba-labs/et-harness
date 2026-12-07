"""Versioned routing of database-only queries in an opt-in disposable PostgreSQL trial."""

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


ROOT = Path(__file__).resolve().parents[2]
BASE = "baseline"
CONTEXTS = ("source_gap", "ordinary")
ROLE_WORDS = {
    "driver": r"驱动|\bdriver\b",
    "test": r"用例|测试代码|功能测试|\btests?\b",
    "manual": r"手册|指南|\bmanual\b|\bguide\b|\bpdf\b",
    "svd": r"\bsvd\b",
}


def observe_context(task, records):
    requested = {role for role, pattern in ROLE_WORDS.items() if re.search(pattern, task, re.I)}
    present = set()
    for row in records.values():
        ref = row.get("ref", "")
        source, _, location = ref.partition("#")
        if source.startswith(("manual:sha256:", "svd:sha256:")):
            present.add(source.split(":")[0])
        if source.startswith("code:sha256:"):
            parts = location.split("/")
            if len(parts) >= 3 and parts[1] in ("driver", "test"):
                present.add(parts[1])
    return dict(
        context="source_gap" if requested - present else "ordinary",
        requested=sorted(requested),
        present=sorted(present),
    )


def learn(rows):
    """Use only independent, paired and adjudicated outcomes; keep unknowns in the receipt."""
    seen = set()
    summary = {name: dict(pairs=0, unknown=0, wins=0, losses=0, search_hard=0) for name in CONTEXTS}
    for row in rows:
        case = row["case_id"]
        if not isinstance(case, str) or not case or case in seen or not row.get("evidence"):
            raise ValueError("Training requires distinct cases with linked evidence")
        seen.add(case)
        stats = summary[row["context"]]
        direct, search = row["direct_ok"], row["search_ok"]
        if any(val is not None and type(val) is not bool for val in (direct, search)):
            raise ValueError("Invalid outcome")
        hard = row["search_hard"]
        if hard is not None and type(hard) is not bool:
            raise ValueError("Invalid hard-error outcome")
        stats["search_hard"] += int(hard is True)
        if direct is None or search is None or hard is None:
            stats["unknown"] += 1
            continue
        stats["pairs"] += 1
        stats["wins"] += int(search and not direct)
        stats["losses"] += int(direct and not search)
    actions = {
        ctx: (
            "search"
            if s["pairs"] >= 2 and s["wins"] >= 1 and not s["losses"] and not s["search_hard"]
            else "direct"
        )
        for ctx, s in summary.items()
    }
    return dict(parent=BASE, actions=actions, comparison=summary, samples=rows)


def json_sql(value):
    binary = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    return (
        "convert_from(decode('" + base64.b64encode(binary).decode("ascii") + "','base64'),'UTF8')::jsonb"
    )


class PolicyStore:
    def __init__(self, channel="validation"):
        if channel not in ("validation", "rehearsal"):
            raise ValueError("Unknown trial deployment channel")
        self.channel = channel
        trial = os.environ.get("ET_KERNEL_MANAGED_TRIAL", "")
        if not re.fullmatch("[a-f0-9]{8}", trial) or os.environ.get("ET_KERNEL_TRIAL_ID") != trial:
            raise ValueError("Retrieval policy pilot requires its managed test volume")
        self.history_directory = ROOT / ".local" / "r" / trial / "retrieval-sessions"
        # Pin the socket and database. This feature never writes to the chip knowledge schema.
        self.command = [
            "wsl",
            "-d",
            "Ubuntu",
            "--",
            "env",
            "ET_KERNEL_MANAGED_TRIAL=" + trial,
            "ET_KERNEL_TRIAL_ID=" + trial,
            "ET_KERNEL_PG_INSTANCE=stage1",
            "bash",
            "scripts/postgres-local.sh",
            "psql",
            "-XqAt",
            "-d",
            "et_kernel",
            "-f",
            "-",
        ]

    def sql(self, sql):
        result = subprocess.run(
            self.command, cwd=ROOT, input=sql, capture_output=True, encoding="utf8", timeout=20
        )
        if result.returncode:
            raise RuntimeError(result.stderr.strip())
        return result.stdout.strip()

    def initialize(self):
        self.sql("""
BEGIN;
CREATE SCHEMA IF NOT EXISTS retrieval_trial;
CREATE TABLE IF NOT EXISTS retrieval_trial.versions (id text PRIMARY KEY, policy jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS retrieval_trial.deployment (
  channel text NOT NULL, generation bigint NOT NULL, version text NOT NULL REFERENCES retrieval_trial.versions,
  reason jsonb NOT NULL, PRIMARY KEY(channel,generation));
INSERT INTO retrieval_trial.versions VALUES ('baseline','{"actions":{},"parent":null}') ON CONFLICT DO NOTHING;
INSERT INTO retrieval_trial.deployment VALUES ('validation',0,'baseline','"initial"'),('rehearsal',0,'baseline','"initial"') ON CONFLICT DO NOTHING;
COMMIT;
""")

    def register(self, rows):
        policy = learn(rows)
        raw = json.dumps(policy, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        key = hashlib.sha256(raw).hexdigest()
        self.sql(
            "INSERT INTO retrieval_trial.versions VALUES ('"
            + key
            + "',"
            + json_sql(policy)
            + ") ON CONFLICT DO NOTHING;"
        )
        return key, policy

    def read(self, preview=None):
        if preview is not None and preview != BASE and not re.fullmatch("[a-f0-9]{64}", preview):
            raise ValueError("Invalid trial candidate")
        version = "d.version" if preview is None else "'" + preview + "'"
        data = self.sql(
            """
SELECT json_build_object('generation',d.generation,'active',d.version,
                         'version',v.id,'actions',v.policy->'actions')
FROM (SELECT * FROM retrieval_trial.deployment WHERE channel='"""
            + self.channel
            + """' ORDER BY generation DESC LIMIT 1) d
JOIN retrieval_trial.versions v ON v.id="""
            + version
            + ";"
        )
        if not data:
            raise ValueError("Unknown retrieval policy")
        return json.loads(data)

    def transition(self, generation, version, reason, *, rollback=False):
        """Append a single compare-and-swap transition. A rollback restores the prior version."""
        if type(generation) is not int or generation < 0:
            raise ValueError("Invalid deployment generation")
        if version != BASE and not re.fullmatch("[a-f0-9]{64}", version):
            raise ValueError("Invalid policy version")
        if not isinstance(reason, dict) or not reason.get("receipt"):
            raise ValueError("Missing evaluation receipt")
        if not rollback and self.channel == "validation" and reason.get("passed") is not True:
            raise ValueError("Candidate did not pass the independent evaluation")
        eligible = (
            "v.id=(SELECT version FROM retrieval_trial.deployment WHERE channel=d.channel AND generation=d.generation-1)"
            if rollback
            else "v.policy->>'parent'=d.version"
        )
        changed = self.sql(
            """
WITH d AS (SELECT * FROM retrieval_trial.deployment WHERE channel='"""
            + self.channel
            + """' ORDER BY generation DESC LIMIT 1)
INSERT INTO retrieval_trial.deployment
SELECT d.channel,d.generation+1,v.id,"""
            + json_sql(reason)
            + """ FROM d
JOIN retrieval_trial.versions v ON v.id='"""
            + version
            + """'
WHERE d.version<>v.id AND d.generation="""
            + str(generation)
            + " AND "
            + eligible
            + """
ON CONFLICT DO NOTHING RETURNING generation;
"""
        )
        if not changed:
            raise ValueError("Stale or incompatible retrieval policy transition")
        return int(changed)


def select_route(store, options, task, entries, prefetched):
    version = store.read(options.get("preview"))
    observed = observe_context(task, entries)
    action = version["actions"].get(observed["context"], "direct") if prefetched else "search"
    return dict(
        **version,
        **observed,
        action=action,
        channel=store.channel,
        shadow=options.get("preview") is not None or store.channel == "rehearsal",
        initial_refs=[row.get("ref") for row in entries.values()],
    )
