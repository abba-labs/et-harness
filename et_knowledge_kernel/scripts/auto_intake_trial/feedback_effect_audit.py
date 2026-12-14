"""Replay archived first deliveries and remove training cases, without calling a model or a DB."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "adapters/project"))
import project_plugin as plugin
from query_search_tool import search
from retrieval_policy import learn, select_route

LOCAL = ROOT / ".local/tests"
EVIDENCE = ROOT / "docs/evidence"
FACT = EVIDENCE / "fact-policy-20261207"
FDCAN = EVIDENCE / "feedback-gap-holdout-20261207/run-42b0ec54"
RESULT = EVIDENCE / "feedback-effect/replay.json"


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


class Snapshot:
    """Only the archived single-node, unpaginated inventory. No live-source fallback."""
    channel = "validation"

    def __init__(self, folder, out):
        self.out = out
        self.stock = read(folder / "inventory.json")
        ip = read(folder / "taxonomy.json")[1]
        self.node = ip["id"]
        pins, svd = {}, set()
        check(0 < len(self.stock) < 64, "Expected one complete page")
        for entry in self.stock:
            check(entry["proposal"]["node"] == self.node, "Mixed nodes")
            for part in [entry, *entry.get("macro_definitions", [])]:
                source, locator = part["source_ref"].split("#", 1)
                if source.startswith("code:sha256:"):
                    name = locator.rpartition("/")[0]
                    pin = source.removeprefix("code:sha256:")
                    check(pins.setdefault(name, pin) == pin, "Conflicting source versions")
                else:
                    check(source.startswith("svd:sha256:"), "Unsupported snapshot source")
                    svd.add(source)
        check(len(svd) <= 1, "Mixed SVD versions")
        self.config = dict(peripherals={self.node: ip["label"]}, code_pins=pins, source=next(iter(svd), ""))

    def ask(self, op, **params):
        if op == "lookup":
            return []
        if op == "current" and params["node"] == self.node:
            return {"proposals": self.stock}
        if op == "svd_field" and params["source_ref"].partition("#")[0] == self.config["source"]:
            return {"active": True}
        raise ValueError(f"Request outside archived scope: {op}")

    def deliver(self, query, policy):
        reply = search(self.config, self, self.node, query, self.out, "explicit",
                       policy=policy if policy.get("schema") == 2 else None)
        route = select_route(self, {}, query, reply["records"], True, version=policy,
                             coverage=reply.get("coverage"))
        return reply, route["action"]


def signature(result):
    reply, action = result
    # Preserve the order delivered to the reader, even though object keys are canonicalized.
    return digest([list(reply["records"].items()), reply["source_scope"], action])


def verify_run(snapshot, folder, rows):
    seen = set()
    for row in rows:
        here = folder / row["id"]
        pair = row["case"], row["repeat"], row["arm"]
        check(row["valid"] and not row["outside"] and pair not in seen, f"Invalid sample {pair}")
        seen.add(pair)
        with (here / "search.jsonl").open(encoding="utf8") as log:
            event = json.loads(next(log))
        route = read(here / "route.json")
        policy = {k: route[k] for k in ("actions", "schema", "callee_slots", "target_features") if k in route}
        check(event["origin"] == "explicit" and event["node"] == snapshot.node, "Wrong query origin")
        actual = snapshot.deliver(event["query"], policy)
        check(signature(actual) == signature((event, row["action"])), f"Replay mismatch {here}")
        if policy.get("schema") == 2:
            check(actual[0]["coverage"]["prefetch"] == event["coverage"]["prefetch"], f"Prefetch mismatch {here}")
        if row["arm"] == "current":
            yield row, event, set(read(here / "result.json")["refs"].values())


def budget_probe(snapshot, question, policy, base, limit):
    """Override just the local prefetch cap for this isolated call, leaving ranking unchanged."""
    observed = []

    def cap(ceiling, actual):
        check(ceiling == 4000 and actual == size(base), "Unexpected budget calculation")
        observed.append(actual)
        return min(ceiling, limit)

    with patch.object(plugin, "min", cap, create=True):
        trial = snapshot.deliver(question, policy)[0]["records"]
    check(len(observed) == 1, "Budget probe did not isolate a single prefetch cap")
    return trial


def size(records):
    return sum(len(k) + len(v["text"]) for k, v in records.items())


def name(ref):
    return ref.partition("#")[2].rsplit("/", 1)[-1]


def delta(before, after, cited):
    old = {v["ref"] for v in before.values()}
    new = {v["ref"] for v in after.values()}
    return dict(chars=size(after), count=len(after), added=sorted(map(name, new-old)),
                removed=sorted(map(name, old-new)),
                evicted_citations=[sorted(map(name, (old-new) & refs)) for refs in cited])


def audit_case(snapshot, rows, policies):
    rows = sorted(rows, key=lambda x: x[0]["repeat"])
    case = rows[0][0]["case"]
    question = rows[0][1]["query"]
    check([row["repeat"] for row, _, _ in rows] == [1, 2], f"Missing repetition {case}")
    replies = {k: snapshot.deliver(question, p) for k, p in policies.items()}
    baseline = signature(replies["empty"])
    for row, event, _ in rows:
        check(event["query"] == question and signature((event, row["action"])) == baseline,
              f"Empty-history comparison differs from baseline {case}")
    before = replies["empty"][0]["records"]
    pre = replies["full"][0]["coverage"]["prefetch"]
    refs = [r for _, _, r in rows]
    result = dict(node=snapshot.node, case=case, query=question, inventory_sha256=digest(snapshot.stock),
                  reader_ids=[r["id"] for r, _, _ in rows], chars=size(before), count=len(before),
                  context=pre["context"], slots=pre["slots"], action=replies["full"][1],
                  delivery_sha256={k: signature(v) for k, v in replies.items()})
    if pre["slots"]:
        probes = {}
        for limit in sorted({min(size(before)+1, 4000), 4000}):
            trial = budget_probe(snapshot, question, policies["full"], before, limit)
            probes[str(limit)] = delta(before, trial, refs)
        result["budget_probes"] = probes
    return result


def headroom(trials):
    """Compare fixed policies with a hindsight selector per task, grouping repeated readers."""
    points = defaultdict(dict)
    for case, repeat, arm, marks in trials:
        check((case, repeat) not in points[arm] and marks and all(type(m) is bool for m in marks),
              f"Missing or duplicate scores {case}")
        points[arm][case, repeat] = marks
    first = next(iter(points.values()))
    check(all(p.keys() == first.keys() and all(len(p[k]) == len(first[k]) for k in first)
              for p in points.values()), "Unmatched arms")
    totals = {arm: sum(sum(m) for m in p.values()) for arm, p in points.items()}
    best_fixed = max(score for arm, score in totals.items() if arm != "learned")
    oracle = sum(max(sum(sum(m) for (c, _), m in p.items() if c == case) for p in points.values())
                 for case in {case for case, _ in first})
    return dict(facts=sum(map(len, first.values())), observed=totals, best_fixed=best_fixed,
                hindsight=oracle, room_above_best_fixed=oracle-best_fixed)


def intake_survey():
    """The local archive grows over time. Count raw signals separately from the frozen replay."""
    files = subprocess.run(["rg", "--no-ignore", "--hidden", "--files", "-g", "result.json", "."],
                           cwd=LOCAL, check=True, capture_output=True, encoding="utf8").stdout.splitlines()
    unknown, nodes, runs = Counter(), Counter(), Counter()
    handoffs = 0
    for file in sorted(files):
        result = read(LOCAL / file)
        if not isinstance(result, dict) or not isinstance(result.get("handoff"), list):
            continue
        handoffs += 1
        for item in result["handoff"]:
            if not isinstance(item, dict) or item.get("status") != "unknown_citation":
                continue
            key = item["key"]
            unknown[key] += 1
            match = re.fullmatch(r"code:sha256:[a-f0-9]{64}#([^/]+)/.+", key)
            if match:
                nodes[match[1]] += 1
                runs[Path(file).as_posix()] += 1
    return dict(scope="Raw logged events, including repeats and negative controls. Not error labels.",
                files=len(files), files_with_handoff=handoffs, unknown_events=sum(unknown.values()),
                distinct_keys=len(unknown), pinned_code_events=sum(nodes.values()), nodes=nodes, runs=runs)


def main():
    fsi = FACT / "confirmation/fsi"
    revision = FACT / "revision"
    core_rows = read(revision / "core/answers.json")
    fsi_rows = read(fsi / "audit.json")["readers"]
    board_rows = read(revision / "fsi/acceptance.json")["rows"]
    tx_rows = read(FDCAN / "confirmation.json")
    archived = read(fsi / "run-10b0239e/learned.json")
    samples = archived["samples"]
    full = learn(samples)
    check(digest(full) == read(FDCAN / "versions.json")["learned"], "Changed training or learner")
    policies = {"empty": learn([]), "full": full}
    for sample in samples:
        policies["omit_" + sample["case_id"]] = learn([s for s in samples if s != sample])
    policies["fixed_two"] = dict(full, callee_slots=dict.fromkeys(full["actions"], 2))
    policies["old_features"] = archived
    runs = [(revision / "core/run-60e8a899", core_rows, 12),
            (fsi / "run-10b0239e", fsi_rows, 30),
            (revision / "fsi/run-60e8a899", board_rows, 4),
            (FDCAN, tx_rows, 6)]
    cases, verified = {}, {}
    with TemporaryDirectory(dir=LOCAL, prefix="feedback-audit-") as tmp:
        for source, rows, expected in runs:
            rel = source.relative_to(EVIDENCE)
            folder = LOCAL / rel
            check(len(rows) == expected, f"Incomplete archive {rel}")
            snapshot = Snapshot(folder, Path(tmp))
            grouped = defaultdict(list)
            for item in verify_run(snapshot, folder, rows):
                grouped[item[0]["case"]].append(item)
            verified[rel.as_posix()] = len(rows)
            for case, pairs in grouped.items():
                key = snapshot.node, case
                record = audit_case(snapshot, pairs, policies)
                if key in cases:
                    old = cases[key]
                    check(all(record[k] == old[k] for k in ("query", "inventory_sha256", "delivery_sha256")),
                          "Inconsistent repeated case")
                cases[key] = record
    check(len(cases) == 7, "Unexpected number of distinct questions")
    effects = {}
    for label, policy in policies.items():
        changed = [key for key, v in cases.items()
                   if v["delivery_sha256"][label] != v["delivery_sha256"]["empty"]]
        effects[label] = dict(policy_sha256=digest(policy), slots=policy["callee_slots"],
                              changed=["/".join(k) for k in sorted(changed)])
    rtc = LOCAL / "feedback-location-20261204/attribution"
    keys = read(rtc / "delivery-key.json")
    scores = read(rtc / "delivery-scores.json")["scores"]
    check(len(scores) == len(keys) == 6, "Incomplete RTC archive")
    options = {"rtc_delivery": headroom((keys[s["id"]][0], 1, keys[s["id"]][1], s["points"]) for s in scores)}
    for label, rows, field in [("core_revision", core_rows, "marks"), ("fsi_first", fsi_rows, "marked"),
                               ("fsi_board_revision", board_rows, "marks"), ("fdcan_tx", tx_rows, "supported")]:
        options[label] = headroom((r["case"], r["repeat"], r["arm"], r[field]) for r in rows)
    return dict(scope="Archived first batches and search permission only. No new answers or timings.",
                verified=verified, effects=effects, questions=[cases[k] for k in sorted(cases)],
                historical_scores=options)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", action="store_true", help="Write the derived report under docs/evidence")
    parser.add_argument("--survey", action="store_true", help="Count current archive events (requires rg)")
    args = parser.parse_args()
    report = intake_survey() if args.survey else main()
    target = RESULT.with_name("intake.json") if args.survey else RESULT
    if args.save:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    elif not args.survey and target.exists():
        check(report == read(target), "Audit differs from saved evidence")
    summary = {k: v for k, v in report.items() if k != "runs"} if args.survey else dict(
        receipts=sum(report["verified"].values()), questions=len(report["questions"]),
        changed={k: v["changed"] for k, v in report["effects"].items()})
    print(json.dumps(summary, ensure_ascii=False))
