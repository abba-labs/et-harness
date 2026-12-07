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
CONTEXTS = ("source_gap", "ordinary", "target_gap", "inventory_exhausted")
ROLE_WORDS = {
    "driver": r"驱动|\bdriver\b",
    "test": r"用例|测试代码|功能测试|\btests?\b",
    "manual": r"手册|指南|\bmanual\b|\bguide\b|\bpdf\b",
    "svd": r"\bsvd\b",
}


def definition_names(records):
    definitions = set()
    for row in records:
        location = row.get("ref","").partition("#")[2]
        if row.get("code_span"):
            definitions.add(row["code_span"]["symbol"].casefold())
        if location and row.get("ref","").startswith("svd:"):
            parts = location.casefold().split(".")
            definitions.update(".".join(parts[i:]) for i in range(len(parts)))
        definitions.update(m["source_ref"].rsplit("/",1)[-1].casefold()
                           for m in row.get("macro_definitions",[]) if m.get("source_ref"))
    return definitions


def observe_context(task, records, coverage=None):
    requested = {role for role, pattern in ROLE_WORDS.items() if re.search(pattern, task, re.I)}
    present = set()
    for row in records.values():
        source, _, location = row.get("ref","").partition("#")
        if source.startswith(("manual:sha256:", "svd:sha256:")):
            present.add(source.split(":")[0])
        if source.startswith("code:sha256:"):
            parts = location.split("/")
            if len(parts) >= 3 and parts[1] in ("driver", "test"):
                present.add(parts[1])
    context = "source_gap" if requested - present else "ordinary"
    words = re.findall(r"\b[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*\b",task,re.ASCII)
    definitions = definition_names(records.values())
    known = definitions.union((coverage or {}).get("known_names",()))
    targets = {w.casefold() for w in words if "_" in w or "." in w or w.casefold() in known}
    targets.update(w.casefold() for w in re.findall(r"\b([A-Za-z_]\w*)\s*\(",task,re.ASCII))
    if coverage and coverage.get("target_features")==1:
        targets = {w.casefold() for w in words if "_" in w or "." in w or
                   (w.isupper() and len(w)>2 and w.lower() not in ROLE_WORDS)}
    if coverage:
        targets.discard(coverage.get("ip","").casefold())
        targets.discard(coverage.get("chip","").casefold())
    numbered = re.findall(r"(?:用例|test\s*case)\s*#?\s*(\d+)\b",task,re.I|re.ASCII)
    for number in numbered:
        matches = {name for name in definitions if re.search(r"(?:test_?)?case_?"+number+r"$",name)}
        if len(matches)!=1:
            targets.add("case:"+number)
    missing = sorted(targets - definitions)
    if coverage and coverage.get("has_more") is False:
        context = "inventory_exhausted"
    elif missing and coverage and coverage.get("has_more") is True:
        context = "target_gap"
    return dict(
        context=context, missing_targets=missing,
        requested=sorted(requested),
        present=sorted(present),
    )


def learn(rows):
    """Learn from paired, independently checked facts. Missing labels never close search."""
    seen = set()
    summary = {name: dict(pairs=0, unknown=0, excluded=0, fact_wins=0, fact_losses=0,
                          callee_winning_cases=0, hard=0) for name in CONTEXTS}
    for row in rows:
        case = row["case_id"]
        if not isinstance(case, str) or not case or case in seen or not row.get("evidence"):
            raise ValueError("Training requires distinct cases with linked evidence")
        seen.add(case)
        stats = summary[row["context"]]
        if "facts" not in row or any(type(row.get(k)) is not bool for k in ("direct_hard","search_hard")):
            stats["unknown"] += 1
            continue
        stats["hard"] += int(row["direct_hard"] or row["search_hard"])
        usable = callee_win = False
        ids = set()
        for fact in row["facts"]:
            d,s = fact["direct"],fact["search"]
            if not fact.get("id") or fact["id"] in ids or d["id"]!=s["id"] or d["id"]!=fact["id"]:
                raise ValueError("Expected one paired attribution per fact")
            ids.add(fact["id"])
            if any(set(a["causes"]) & {"authoring","storage","source_absence"} or
                   a.get("inventory") is False for a in (d,s)):
                stats["excluded"] += 1
                continue
            if any(a.get("inventory") is not True or a["final"] not in ("supported","absent","opposite")
                   or (a["final"]=="supported" and a.get("cited") is not True) for a in (d,s)):
                stats["unknown"] += 1
                continue
            usable = True
            win = (d["final"]!="supported" and s["final"]=="supported" and
                   d["first"] is False and s["first"] is False and s["later"] is True)
            stats["fact_wins"] += int(win)
            stats["fact_losses"] += int(d["final"]=="supported" and s["final"]!="supported")
            callee_win |= win and fact.get("relation")=="direct_callee"
        stats["pairs"] += int(usable)
        stats["callee_winning_cases"] += int(callee_win)
    actions = {ctx: "direct" if ctx=="inventory_exhausted" else "search" for ctx in summary}
    quotas = {ctx: 2 if s["callee_winning_cases"] and not s["hard"] and not s["fact_losses"] else 0
              for ctx,s in summary.items()}
    return dict(parent=BASE, schema=2, target_features=2, actions=actions, callee_slots=quotas, comparison=summary,samples=rows)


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
                         'version',v.id,'actions',v.policy->'actions','schema',v.policy->'schema',
                         'callee_slots',v.policy->'callee_slots','target_features',v.policy->'target_features')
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


def select_route(store, options, task, entries, prefetched, *, version=None, coverage=None):
    if version is None:
        version = store.read(options.get("preview"))
    observed = observe_context(task, entries, coverage if version.get("schema")==2 else None)
    action = version["actions"].get(observed["context"], "search" if version.get("schema")==2 else "direct") if prefetched else "search"
    return dict(
        **version,
        **observed,
        action=action,
        channel=store.channel,
        shadow=options.get("preview") is not None or store.channel == "rehearsal",
        initial_refs=[row.get("ref") for row in entries.values()],
    )
