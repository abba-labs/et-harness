"""Rebuild traceable, offline-reviewed training rows from two archived real runs."""

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "adapters/project"))
from retrieval_policy import observe_context

OUTPUT = ROOT / ".local/tests/retrieval-feedback-20261204/training/rows.json"
CASES = {
    "emif1_command": ROOT / ".local/tests/stage2-purpose-20261201/consumer-route",
    "mau_sincos": OUTPUT.parent / "mau_sincos",
}


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def read_events(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]


def ref_list(records):
    return sorted(row["ref"] for row in records.values())


def cited_refs(result):
    # The two host entry points use different result schemas.
    if "refs" in result:
        return list(result["refs"].values())
    return [row["ref"] for row in result["handoff"] if row.get("ref")]


def source_roles(refs):
    records = {str(index): {"ref": ref} for index, ref in enumerate(refs)}
    return observe_context("", records)["present"]


def grade(case, result):
    """Mechanical gates based on the archived grading-only paper; not a semantic judge.

    Expert review remains necessary for semantic correctness and hard errors.
    A missing named manual without an explicit missing-source statement fails.
    """
    text = result["answer"].lower()
    roles = source_roles(cited_refs(result))
    manual_missing_disclosed = bool(re.search(r"(?:缺少|没有|未提供|不足|未找到).{0,12}手册", text))
    gates = {
        "manual_or_disclosure": "manual" in roles or manual_missing_disclosed,
        "test_cited": "test" in roles,
    }
    if case == "emif1_command":
        gates.update(
            driver_cited="driver" in roles,
            register_order=bool(re.search(r"set_cycles[\s\S]*set_opmode[\s\S]*direct_cmd", text)),
            command="updateregs" in text and "modereg" in text,
            no_hardware_proof=bool(re.search(r"(?:不能|无法).{0,20}(?:证明|确认)", text)),
        )
    else:
        gates.update(
            polling="polling" in text or "轮询" in text,
            double_result="num2" in text or "两个结果" in text,
            threshold="0.0001" in text,
            no_hardware_proof=bool(re.search(r"(?:不能|无法).{0,20}(?:判定|证明|确认)", text)),
        )
    return all(gates.values()), gates


def build_row(case, base):
    rebuild, query = base / "rebuild", base / "query-session"
    direct = rebuild / "B"
    task_path = rebuild / "B.txt"
    initial = load(direct / "entries.json")
    searches = read_events(query / "search.jsonl")
    metrics = load(query / "metrics.json")
    direct_model = load(direct / "model.json")
    assert direct_model["model"] == metrics["model"] == "gpt-6.1-terra"
    assert direct_model["effort"] == metrics["effort"] == "medium"
    assert (
        task_path.read_text(encoding="utf8").strip()
        == (query / "user.txt").read_text(encoding="utf8").strip()
    )
    assert ref_list(initial) == ref_list(searches[0]["records"])
    assert load(rebuild / "after-A.json") == load(rebuild / "after-B.json")
    context = observe_context(task_path.read_text(encoding="utf8"), initial)
    assert context["context"] == "source_gap"
    direct_result, search_result = load(direct / "result.json"), load(query / "result.json")
    direct_ok, direct_gates = grade(case, direct_result)
    search_ok, search_gates = grade(case, search_result)
    phases = {event["phase"]: event["elapsed_ms"] for event in read_events(direct / "phases.jsonl")}
    paths = [rebuild / name for name in ("after-A.json", "after-B.json", "B.txt", "grading-only.json")]
    paths += [
        direct / name
        for name in ("entries.json", "result.json", "submission.json", "model.json", "phases.jsonl")
    ]
    paths += [
        query / name
        for name in ("user.txt", "search.jsonl", "submission.json", "result.json", "metrics.json")
    ]
    return {
        "case_id": case,
        "context": context["context"],
        "direct_ok": direct_ok,
        "search_ok": search_ok,
        # Retrospective human judgment; no online hard-error detector is claimed.
        "direct_hard": False,
        "search_hard": False,
        "direct_ms": phases["finished"],
        "search_ms": metrics["total_ms"],
        "evidence": {
            "scope": "end_to_end_answer",
            "context_observation": context,
            "grading": "offline mechanical gates based on the archived grading paper; semantic and hard-error assessment is expert review, not online feedback",
            "direct_gates": direct_gates,
            "search_gates": search_gates,
            "hard_review": "Expert retrospective review found no asserted hardware pass or other hard error in either final answer.",
            "initial_refs": ref_list(initial),
            "direct_cited_refs": cited_refs(direct_result),
            "search_cited_refs": cited_refs(search_result),
            "search_origins": [event["origin"] for event in searches],
            "agent_search_calls": metrics["tool_calls"],
            "models": {
                "direct": direct_model,
                "search": {"model": metrics["model"], "effort": metrics["effort"]},
            },
            "files": {
                str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in paths
            },
        },
    }


def main():
    rows = [build_row(case, base) for case, base in CASES.items()]
    data = {
        "schema_version": 1,
        "scoring": "Offline mechanical gates and explicit expert hard-error review; not online feedback or retrieval-only success.",
        "limitations": "Two selected old tasks, single real runs, distinct host entry points. MAU permitted search but made no agent search; not generalizable.",
        "rows": rows,
    }
    OUTPUT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print([(row["case_id"], row["context"], row["direct_ok"], row["search_ok"]) for row in rows])


if __name__ == "__main__":
    main()
