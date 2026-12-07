from pathlib import Path
import sys

from run import load, save
from score import logs, stats, usage


def score(root):
    cases=load(root/"freeze.json")["cases"]
    rows=[]
    for folder in sorted(root.glob("*/B/result.json")):
        b=folder.parent
        case,_,mode=b.parent.name.rpartition("-")
        standard=case in cases
        if not standard:case="unlock" if b.parent.name=="unrelated-after" else "halt"
        target=set(cases[case]["fields"])
        entries=load(b/"entries.json")
        cited=load(b/"submission.json")["evidence"]
        result=load(folder)
        phases={p["phase"]:p["elapsed_ms"] for p in logs(b/"phases.jsonl")}
        raw=load(b/"retrieved.json") if (b/"retrieved.json").exists() else {}
        timing=load(b/"timing.json") if (b/"timing.json").exists() else {}
        rows.append(dict(run=b.parent.name,case=case,arm=mode if standard else "correction",
            expected=sorted(target),given=list(entries),retrieved=list(raw),cited=cited,
            context_extra=sorted(set(entries)-target),exact_context=set(entries)==target,
            exact_evidence=set(cited)==target and all(k in entries for k in cited),
            answer=load(b/"submission.json")["answer"],handoff=result["handoff"],warnings=result["warnings"],
            tools=load(b/"isolation.json")["tool_events"],calls=[r["request"]["op"] for r in logs(b/"kernel.jsonl")],
            model=load(b/"model.json"),session=usage(b/"host.jsonl")["session"],timing=timing,
            end_s=phases["finished"]/1000,prepare_s=phases["dispatch"]/1000))
    metrics={}
    for arm in ("empty","direct","filtered"):
        subset=[r for r in rows if r["arm"]==arm]
        metrics[arm]=dict(n=len(subset),exact_evidence=sum(r["exact_evidence"] for r in subset),
            exact_context=sum(r["exact_context"] for r in subset),extra_rows=sum(len(r["context_extra"]) for r in subset),
            total_s=stats(r["end_s"] for r in subset),before_b_s=stats(r["prepare_s"] for r in subset),
            selector_s=stats(r["timing"].get("selector_s",0) for r in subset))
    assert all(len(r["tools"])==0 and set(r["calls"])<={"lookup","current","svd_field","source_history"} for r in rows)
    assert len({r["session"] for r in rows})==len(rows)
    save(root/"score.json",dict(metrics=metrics,rows=rows))
    return metrics


def retry_score(root):
    cases=load(root/"freeze.json")["cases"]
    rows=[]
    for path in sorted(root.glob("*/B/result.json")):
        b=path.parent
        name,mode=b.parent.name.rsplit("-",1)
        target=set(cases[name]["fields"])
        pre=load(b/"entries.json")
        avail=load(b/"available-after-tools.json") if (b/"available-after-tools.json").exists() else pre
        queries=logs(b.parent/"tool-reads.jsonl")
        answer=load(b/"submission.json")
        phases={r["phase"]:r["elapsed_ms"] for r in logs(b/"phases.jsonl")}
        result=load(path)
        citations=answer["evidence"]
        rows.append(dict(case=name,mode=mode,expected=sorted(target),prefill=list(pre),
                         queries=[r["query"] for r in queries],available=list(avail),cited=citations,
                         complete=set(citations)==target and all(k in avail for k in citations),
                         source_receipts=result["handoff"],answer=answer["answer"],seconds=phases["finished"]/1000,
                         session=usage(b/"host.jsonl")["session"]))
        assert all(op["request"]["op"] in ("lookup","current","svd_field","source_history")
                   for f in [b/"kernel.jsonl",b.parent/"kernel.jsonl"] for op in logs(f))
    save(root/"score.json",rows)
    return [(r["case"],r["mode"],r["complete"]) for r in rows]


if __name__=="__main__":
    root=Path(sys.argv[1])
    print(retry_score(root) if "--retry" in sys.argv[2:] else score(root))
