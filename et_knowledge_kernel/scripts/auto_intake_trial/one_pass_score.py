"""Score the frozen paired trial from host receipts and independently queried cards."""
import sys
import hashlib
import json
from collections import Counter
from pathlib import Path

from run import load, save
from score import logs, reader_result, stats, usage
from one_pass import choose


def exact_replay(root, rows):
    cache={}
    outcomes=[]
    for row in rows:
        name=f"{row['case']}-{row['repeat']}-{row['arm']}"
        folder=root/name/"control"
        if not (folder/"selector-input.json").is_file():continue
        cfg=load(folder/"config.json")
        payload=dict(input=load(folder/"selector-input.json"),schema=load(folder/"selector-schema.json"),
                     source=cfg["source"],bindings=cfg["svd_bindings"],peripherals=cfg["peripherals"],
                     current=load(folder/"before.json"),model="gpt-6.1-terra",effort="medium")
        # Cache is scoped to this run's frozen selection implementation and source set.
        signature=hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        selected=sorted(row["decision"]["control"])
        hit=signature in cache
        cached=cache.setdefault(signature,selected)
        expect=sorted(load(root/"freeze.json")["cases"][row["case"]]["core"])
        outcomes.append(dict(case=name,hash=signature,hit=hit,selected=cached,same=cached==selected,
                             exact=cached==expect,avoided_s=row["decision"]["selector_s"] if hit else 0))
    return outcomes


def result(folder, case):
    cards = load(folder / "after.json")["proposals"]
    b = reader_result(folder)
    verified = all(
        card["verification_scope"] == "svd_field"
        and card["source_ref"] == card["verification"]["source_ref"]
        and card["proposal"]["quote"] == card["verification"]["evidence"]
        and card["proposal"]["claim"] == " | ".join((card["verification"]["field"], "字段说明", card["proposal"]["quote"]))
        and card["version"] == 1 and not card["version_conflict"]
        for card in cards
    )
    facts = sorted(card["verification"]["field"] for card in cards)
    return dict(facts=facts, exact=facts == sorted(case["core"]), verified=verified,
                b_exact=sorted(set(b["refs"])) == sorted(case["core"]), b=b)


def assess(root):
    freeze = load(root / "freeze.json")
    rows = []
    for name, repeat, arm in freeze["jobs"]:
        case = freeze["cases"][name]
        folder = root / f"{name}-{repeat}-{arm}"
        a = folder / "A"
        phases = {p["phase"]: p["elapsed_ms"] for p in logs(a / "phases.jsonl")}
        events = logs(a / "host.jsonl")
        tools = [e["item"] for e in events if e["type"] == "item.completed" and e["item"]["type"] in
                 {"command_execution", "mcp_tool_call", "web_search"}]
        reads = [Path(t["arguments"]["path"]).suffix for t in tools if t.get("server") == "project_files" and t.get("status") == "completed"]
        first_read_order = list(dict.fromkeys(reads))
        a_result = load(a / "result.json")
        row = dict(case=name, repeat=repeat, arm=arm, author=usage(a / "host.jsonl"), model=load(a / "model.json"),
                   a_s=phases["finished"]/1000, a_answer=load(a / "submission.json")["answer"],
                   a_files=a_result["named_file_status"], first_op=logs(a / "kernel.jsonl")[0]["request"]["op"],
                   reads=first_read_order, outside=[t for t in tools if t.get("server") != "project_files"],
                   decision=load(folder / "pair.json"), control=result(folder / "control", case))
        if arm == "signal":
            row["hybrid"] = result(folder / "hybrid", case)
        rows.append(row)
    summary = {}
    for arm, side in (("plain","control"), ("signal","control"), ("signal","hybrid")):
        group = [r for r in rows if r["arm"] == arm]
        summary[f"{arm}-{side}"] = dict(
            exact=sum(r[side]["exact"] for r in group), b_exact=sum(r[side]["b_exact"] for r in group),
            verified=sum(r[side]["verified"] for r in group), routes=dict(Counter(r["decision"]["route"] for r in group)),
            calls=sum(r["decision"]["called"] and (side=="control" or r["decision"]["route"]=="review") for r in group),
            author=stats(r["a_s"] for r in group), post=stats(r["decision"][side+"_s"] for r in group),
            end=stats(r["a_s"]+r["decision"][side+"_s"] for r in group))
    # Deliberately corrupt the author's signal while keeping real, verified candidate evidence.
    # The original WAG handoff already contained both required facts.
    wag=root.parent/"auto-intake-20261129-105311/recovery/history/wag"
    fixture=load(wag/"candidate/selector-input.json")["fields"]
    allowed=set(load(wag/"oracle.json")["core"]+load(wag/"oracle.json")["allowed"])
    wrong={f["field"]:f for f in fixture}
    assert len(wrong)==1 and not set(wrong)&allowed
    challenges={label:choose(focus,wrong,{},held)[0] for label,focus,held in
                (("no_signal",None,False),("empty_focus",[],False),("wrong_but_real_field",list(wrong),False),
                 ("conflicting_receipt",list(wrong),True))}
    save(root/"score.json", dict(summary=summary, rows=rows, exact_replay=exact_replay(root,rows), wag_injected_focus=dict(
        source=str(wag),fields=list(wrong),routes=challenges)))
    return summary


if __name__ == "__main__":
    print(assess(Path(sys.argv[1])))
