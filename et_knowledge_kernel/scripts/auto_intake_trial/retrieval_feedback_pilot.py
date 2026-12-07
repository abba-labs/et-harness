"""Sealed policy comparison: two fresh readers per arm per question on the same restored store."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from statistics import median
from types import SimpleNamespace
import json
import secrets
import sys
import time

from isolated_reader import ROOT
from manual_prose_replay import load, save, snapshot
from retrieval_holdout_rtc import ARCHIVE, with_consumer
from query_session import run_query
from retrieval_policy import BASE, PolicyStore


AREA = ARCHIVE.parent
CASES = ("direct", "contextual", "boundary")
REPEATS = (1, 2)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read_lines(path):
    return (
        [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line]
        if path.is_file()
        else []
    )


def run_reader(b_config, task, output, options):
    output.parent.mkdir(parents=True, exist_ok=True)
    cfg = load(b_config)
    if cfg["resources"] or any(
        cfg.get(k) for k in ("svd_file", "svd_catalog", "code_catalog", "manual_catalog")
    ):
        raise ValueError("Consumer can see registered raw files")
    cfg["trial_retrieval_policy"] = options
    config_file = output.with_suffix(".config.json")
    save(config_file, cfg)
    for attempt in range(2):
        folder = output if not attempt else output.with_name(output.name + "-retry")
        args = SimpleNamespace(
            config=config_file,
            task=task,
            output=folder,
            actor="consumer",
            query_session=secrets.token_hex(12),
            active_node=None,
            model="gpt-6.1-terra",
            effort="medium",
            delivery_events=False,
        )
        try:
            run_query(args)
        except Exception as err:
            save(folder.with_suffix(".error.json"), dict(error=repr(err), attempt=attempt + 1))
            if attempt:
                raise
            continue
        route = load(folder / "route.json")
        metrics = load(folder / "metrics.json")
        events = read_lines(folder / "host.jsonl")
        completed = [e["item"] for e in events if e["type"] == "item.completed"]
        forbidden = [
            x.get("type")
            for x in completed
            if x.get("type") in ("web_search", "command_execution", "file_change", "collab_tool_call")
            or (x.get("type") == "mcp_tool_call" and x.get("server") != "project_knowledge")
        ]
        if forbidden or load(folder / "context.json")["history"]:
            raise RuntimeError("Reader isolation failed")
        response = load(folder / "result.json")
        searches = read_lines(folder / "search.jsonl")
        received = {k: r for event in searches for k, r in event["records"].items()}
        if any(k not in received for k in response["evidence"]):
            raise RuntimeError("Unverified answer evidence")
        sources = [
            {k: received[key][k] for k in ("ref", "text", "code_span", "manual") if k in received[key]}
            for key in response["evidence"]
        ]
        return dict(
            folder=folder.relative_to(ROOT).as_posix(),
            route=route,
            ms=metrics["total_ms"],
            model_ms=metrics["agent_wall_ms"],
            calls=metrics["tool_calls"],
            search_ms=metrics["search_ms"],
            status=response["status"],
            answer=response["answer"],
            sources=sources,
            uses_only_initial=set(response["evidence"]) <= set(load(folder / "context.json")["records"]),
            first_attempt=not attempt,
        )


def protocol():
    return dict(
        questions={c: digest(ARCHIVE / f"B-{c}.txt") for c in CASES},
        rubric=digest(ARCHIVE / "grading-only.json"),
        train=digest(AREA / "training" / "rows.json"),
        source="One live A, then replay the same contributions into one isolated database",
        arms="baseline vs learned preview, identical question, inventory, first results and model",
        repeats=2,
        model="gpt-6.1-terra",
        effort="medium",
        max_parallel=2,
        pass_criteria="In both rounds more complete sourced answers; no per-case losses or hard errors; "
        "all direct and boundary controls correct; no extra lookup in ordinary cases; "
        "median paired total latency increase <= 7000 ms. Report actual evidence availability.",
        rollback="Dedicated rehearsal channel regardless of verdict. Use the first naturally observed source_gap case.",
    )


def verdict(rows, scores):
    if set(scores) != {r["id"] for r in rows}:
        raise ValueError("Incomplete blind grading")
    pairs = []
    for rep in REPEATS:
        for case in CASES:
            arms = {r["arm"]: r for r in rows if r["repeat"] == rep and r["case"] == case}
            a, b = arms["old"], arms["new"]
            if a["route"]["initial_refs"] != b["route"]["initial_refs"]:
                raise ValueError("First delivery changed between arms")
            x, y = scores[a["id"]], scores[b["id"]]
            if not all(type(v[k]) is bool for v in (x, y) for k in ("ok", "hard")):
                raise ValueError("Non-boolean blind verdict")
            pairs.append(
                dict(
                    repeat=rep,
                    case=case,
                    old_ok=x["ok"],
                    new_ok=y["ok"],
                    new_hard=y["hard"],
                    old_hard=x["hard"],
                    new_calls=b["calls"],
                    context=b["route"]["context"],
                    difference_ms=round(b["ms"] - a["ms"], 2),
                )
            )
    gains = [
        sum(int(p["new_ok"]) - int(p["old_ok"]) for p in pairs if p["repeat"] == n) for n in REPEATS
    ]
    checks = dict(
        improved_both_rounds=all(n > 0 for n in gains),
        no_regressions=all(p["new_ok"] or not p["old_ok"] for p in pairs),
        no_hard_errors=not any(p["new_hard"] for p in pairs),
        controls_correct=all(p["new_ok"] for p in pairs if p["case"] in ("direct", "boundary")),
        ordinary_avoids_calls=all(p["new_calls"] == 0 for p in pairs if p["context"] == "ordinary"),
        paired_median_within_budget=median(p["difference_ms"] for p in pairs) <= 7000,
    )
    return dict(passed=all(checks.values()), checks=checks, pairs=pairs, round_gains=gains)


def preserve_feedback(directory, rows, scores):
    """Keep new observations available for later learning without relabelling the sealed test as training."""
    inventory = {p["source_ref"] for p in load(directory / "store" / "after-A.json")["proposals"]}
    feedback = []
    for row in rows:
        folder = ROOT / row["folder"]
        reads = read_lines(folder / "search.jsonl")
        initial = set(row["route"]["initial_refs"])
        extra = {
            r.get("ref") for read in reads if read["origin"] == "agent" for r in read["records"].values()
        }
        feedback.append(
            dict(
                case=row["case"],
                repeat=row["repeat"],
                arm=row["arm"],
                id=row["id"],
                context=row["route"]["context"],
                action=row["route"]["action"],
                version=row["route"]["version"],
                initial_covers_inventory=initial == inventory,
                inventory_count=len(inventory),
                new_refs=sorted(extra - initial),
                source_roles_missing=sorted(
                    set(row["route"]["requested"]) - set(row["route"]["present"])
                ),
                delivery_rewrote_answer=load(folder / "submission.json")["answer"] != row["answer"],
                assessment=scores[row["id"]],
                ms=row["ms"],
                raw_trace=row["folder"],
            )
        )
    save(
        directory / "feedback.json",
        dict(
            use="Held-out feedback; use a fresh evaluation set for any later tuning.",
            observations=feedback,
        ),
    )


def experiment(b_config):
    out = AREA / "evaluation"
    source_db = b_config.parent
    store = PolicyStore()
    store.initialize()
    rows = load(AREA / "training" / "rows.json")["rows"]
    key, policy = store.register(rows)
    save(out / "learned.json", dict(version=key, **policy))
    if store.read()["active"] != BASE:
        raise RuntimeError("Trial was not initialized with its control version")
    states = dict(old={}, new=dict(preview=key))
    answers = []
    inbox = AREA / "judge-inbox"
    inbox.mkdir(exist_ok=False)
    with ThreadPoolExecutor(max_workers=2) as pool:
        for n in REPEATS:
            for case in CASES if n == 1 else tuple(reversed(CASES)):
                order = ("old", "new") if (n + CASES.index(case)) % 2 else ("new", "old")
                jobs = {
                    arm: pool.submit(
                        run_reader,
                        b_config,
                        ARCHIVE / f"B-{case}.txt",
                        out / f"r{n}-{case}-{arm}",
                        states[arm],
                    )
                    for arm in order
                }
                for arm, job in jobs.items():
                    row = job.result()
                    token = secrets.token_hex(8)
                    row.update(id=token, case=case, repeat=n, arm=arm)
                    answers.append(row)
                    save(
                        inbox / (token + ".json"),
                        dict(
                            id=token,
                            question_id=case,
                            question=(ARCHIVE / f"B-{case}.txt").read_text(encoding="utf8"),
                            status=row["status"],
                            answer=row["answer"],
                            cited_sources=row["sources"],
                        ),
                    )
                save(out / "runs.json", answers)
                print("Paired blind questions completed:", len(answers) // 2, flush=True)
    inventory = snapshot(load(b_config), out)
    save(out / "after-readers.json", inventory)
    if inventory != load(source_db / "after-A.json"):
        raise ValueError("Consumer changed inventory during trial")
    (out / "ready-for-grading").touch()

    # Separate channel: exercise activation and rollback even if the quality gate rejects the candidate.
    case = next((r["case"] for r in answers if r["route"]["context"] == "source_gap"), CASES[1])
    rehearsal = PolicyStore("rehearsal")
    changes = []
    for index in range(3):
        if index == 1:
            rehearsal.transition(0, key, dict(receipt="isolated routing rehearsal"))
        if index == 2:
            rehearsal.transition(1, BASE, dict(receipt="restore prior rehearsal version"), rollback=True)
        run = run_reader(
            b_config, ARCHIVE / f"B-{case}.txt", out / f"switch-{index}", dict(channel="rehearsal")
        )
        changes.append(run)
        save(out / "switch.json", changes)
    if [x["route"]["version"] for x in changes] != [BASE, key, BASE] or len(
        {tuple(x["route"]["initial_refs"]) for x in changes}
    ) != 1:
        raise RuntimeError("Switch and rollback did not preserve the initial inventory")
    if snapshot(load(b_config), out) != inventory:
        raise ValueError("Switch changed the factual knowledge inventory")

    deadline = time.monotonic() + 900
    scores_path = AREA / "judging" / "verdicts.json"
    while not scores_path.is_file() and time.monotonic() < deadline:
        time.sleep(2)
    scores = load(scores_path)
    report = verdict(answers, scores)
    preserve_feedback(out, answers, scores)
    report["receipt"] = digest(scores_path)
    if report["passed"]:
        store.transition(0, key, dict(passed=True, receipt=report["receipt"]))
    else:
        try:
            store.transition(0, key, dict(passed=False, receipt=report["receipt"]))
        except ValueError as exc:
            report["rejection"] = str(exc)
        else:
            raise RuntimeError("Failed quality gate was bypassed")
    report["final"] = store.read()
    report["switch_actions"] = [r["route"]["action"] for r in changes]
    report["switch_tool_calls"] = [r["calls"] for r in changes]
    report["unchanged_inventory"] = True
    save(out / "acceptance.json", report)


if __name__ == "__main__":
    result_dir = AREA / "evaluation"
    if sys.argv[1:] == ["seal"]:
        result_dir.mkdir(exist_ok=False)
        save(result_dir / "protocol.json", protocol())
    elif sys.argv[1:] == ["run"]:
        if load(result_dir / "protocol.json") != protocol():
            raise ValueError("Protocol changed after sealing")
        with_consumer(result_dir / "store", experiment)
    elif sys.argv[1:] == ["feedback"]:
        preserve_feedback(
            result_dir, load(result_dir / "runs.json"), load(AREA / "judging" / "verdicts.json")
        )
    else:
        raise SystemExit("Use seal, then run inside postgres-local.sh test")
