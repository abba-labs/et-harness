"""Retrospective opportunity count; does not change selection or write any knowledge."""
from pathlib import Path
import sys
from run import load,save

def review(folder):
    scores=load(folder/"score.json")
    groups={}
    for name in ("development","holdout"):
        rows=[]
        for r in scores[name]["rows"]:
            decisions=r["candidate_decisions"]
            candidates=[d["field"] for d in decisions if d.get("via")]
            known=any(d["action"] in ("knowledge","conflict") for d in decisions)
            equivalent=(len(candidates)==1 and not known and r["baseline"]["refs"]==candidates)
            rows.append(dict(case=r["case"],repeat=r["repeat"],eligible=candidates,known_cited=known,
                             existing_result=r["baseline"]["refs"],singleton_matches_existing=equivalent,
                             measured_extra_ms=r["incremental_ms"]))
        groups[name]=rows
    save(folder/"cost-review.json",groups)
    return {n:sum(r["singleton_matches_existing"] for r in rows) for n,rows in groups.items()}

if __name__=="__main__":print(review(Path(sys.argv[1]).resolve()))
