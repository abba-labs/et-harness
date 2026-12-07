"""Summarize saved A/B traces without re-running an agent or touching its database."""
from pathlib import Path
import sys
from statistics import median
from run import load,save
import json


def lines(path):
    return [json.loads(s) for s in path.read_text(encoding="utf8").splitlines() if s.strip()]


def agent(folder):
    r=load(folder/"result.json")
    phases={p["phase"]:p["elapsed_ms"] for p in lines(folder/"phases.jsonl")}
    calls=lines(folder/"kernel.jsonl")
    writes=[c for c in calls if c["request"]["op"]=="contribute"]
    completed=[e.get("item",{}) for e in lines(folder/"host.jsonl") if e["type"]=="item.completed"]
    usage=[e["usage"] for e in lines(folder/"host.jsonl") if e["type"]=="turn.completed" and "usage" in e]
    return dict(
        model=load(folder/"model.json"),read_status=r["named_file_status"],
        material_reads={Path(k).name:len(v) for k,v in r["file_reads"].items()},directory_scopes=r["directory_scopes"],
        lookup_before_dispatch=calls[0]["request"]["op"]=="lookup" and (folder/"project-context.txt").exists(),
        model_tools=[(e["server"]+"."+e["tool"] if e["type"]=="mcp_tool_call" else e["type"])
                     for e in completed if e["type"] in ("mcp_tool_call","command_execution","web_search")],
        duration_s=round(phases["finished"]/1000,2),
        host_before_model_ms=round(phases["dispatch"],2),
        model_session_s=round((phases["agent_returned"]-phases["dispatch"])/1000,2),
        host_after_model_ms=round(phases["finished"]-phases["agent_returned"],2),
        input_usage=usage, db_ms=sum(c["response"].get("timing",{}).get("db_us",0) for c in calls)/1000,
        submissions=len(writes),submit_ms=[round(c["ms"],2) for c in writes],
        referenced=[x.get("ref",x["key"]) for x in r["handoff"] if x["status"]=="reused"],
        warnings=r["warnings"])


def report(root):
    cases={}
    for source in sorted(root.glob("*/*/after-B.json")):
        d=source.parent
        before=load(d/"before.json")["proposals"]
        after=load(d/"after-A.json")["proposals"]
        b=load(source)["proposals"]
        keys=lambda cs:[r["source_ref"] for r in cs]
        counts={}
        for c in after:
            kind=c.get("verification",{}).get("kind",c.get("verification_scope","unknown"))
            counts[kind]=counts.get(kind,0)+1
        item=dict(before=len(before),after=len(after),by_kind=counts,duplicate_refs=len(after)-len(set(keys(after))),
                  unchanged_after_b=after==b,records=keys(after),A=agent(d/"A"),B=agent(d/"B"))
        if (d/"B-retrieval-retest/after.json").exists():
            item["B_retest"]=agent(d/"B-retrieval-retest")
            item["unchanged_after_b_retest"]=load(d/"B-retrieval-retest/after.json")["proposals"]==after
        cases[d.relative_to(root).as_posix()]=item
    primary=[v for k,v in cases.items() if k.endswith("/final")]
    costs=[t for v in primary for t in v["A"]["submit_ms"]]
    save(root/"measurements.json",dict(cases=cases,
        final_groups=len(primary),submission_calls=len(costs),median_submit_ms=median(costs) if costs else None))


if __name__=="__main__":
    for arg in sys.argv[1:]:
        report(Path(arg))
