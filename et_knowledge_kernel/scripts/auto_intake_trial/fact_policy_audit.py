"""Audit the paired evidence delivered, weak usage signals and actual retrieval costs."""
from pathlib import Path
from statistics import median
import sys

from fact_policy_trial import OUT, OLD, host
from manual_prose_replay import load, save
from query_feedback import read_receipt


def audit(d):
    rows=load(d/"answers.json")
    run,=[p for p in d.glob("run-*") if (p/"integrity.json").is_file()]
    refs={r["proposal"]["id"]:r["source_ref"] for r in load(run/"inventory.json")}
    details=[]
    for row in rows:
        data={k:row.get(k) for k in ("id","arm","case","repeat","valid","error","outside","ms","search_ms","searches")}
        if row["valid"]:
            folder=run/row["id"]
            recs=load(folder/"context.json")["records"]
            route=load(folder/"route.json")
            pre=(route.get("coverage") or {}).get("prefetch") or {}
            result=load(folder/"result.json")
            trace=host.read_lines(folder/"search.jsonl")
            retrieved={k:r["ref"] for e in trace for k,r in e["records"].items()}
            assert result["refs"]=={k:retrieved[k] for k in result["evidence"]}
            assert all(r in refs.values() for r in result["refs"].values())
            to_refs=lambda keys:[refs[k] for k in keys]
            data.update(initial=[r["ref"] for r in recs.values()],initial_hash=host.sha(folder/"context.json"),
                        initial_count=len(recs),text_budget_used=sum(len(k)+len(v["text"]) for k,v in recs.items()),
                        action=route["action"],context=route["context"],slots=pre.get("slots"),
                        prefetch_context=pre.get("context"),targets=route.get("missing_targets"),final=result["answer"],
                        added=to_refs(k for k in pre.get("after",[]) if k not in pre["before"]),
                        removed=to_refs(k for k in pre.get("before",[]) if k not in pre["after"]),
                        marked=row["marks"],sentinel=row.get("sentinel"),**read_receipt(folder))
        details.append(data)
    paired={}
    groups={}
    for arm in load(d/"protocol.json")["arms"]:
        group=[r for r in details if r["arm"]==arm and r["valid"]]
        groups[arm]=dict(with_additions=sum(bool(r["added"]) for r in group),later_cited=sum(len(r["later_cited"]) for r in group),
                         search_ms_median=median(r["search_ms"] for r in group) if group else None)
        stats=[]
        for r in group:
            old=next((v for v in details if v["valid"] and v["repeat"]==r["repeat"] and v["case"]==r["case"] and v["arm"]=="current"),None)
            if old:
                assert r["initial_count"]<=old["initial_count"] and r["text_budget_used"]<=old["text_budget_used"]
                stats.append(dict(case=r["case"],repeat=r["repeat"],same_first=r["initial_hash"]==old["initial_hash"],
                                  diff_ms=r["ms"]-old["ms"],fact_delta=sum(r["marked"])-sum(old["marked"])))
        paired[arm]=stats
    save(d/"audit.json",dict(groups=groups,pairs=paired,readers=details))


if __name__=="__main__":
    audit(OUT/"core")
    audit(OUT/"fsi")
    if (OUT/"confirmation/fsi/answers.json").exists():
        audit(OUT/"confirmation/fsi")
