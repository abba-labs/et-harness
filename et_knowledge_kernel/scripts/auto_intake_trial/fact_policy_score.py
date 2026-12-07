"""Score anonymous delivered answers; keep the old CORE_SC rescue separate from its rerun."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random
from statistics import median
import sys

from fact_policy_trial import OLD, OUT, SENTINEL, FSI_REQUIRED, cases_for, fact_from_receipts, host
from manual_prose_replay import load, save
from project_plugin import linked_callees
from retrieval_policy import observe_context


def grades(root, run, rows):
    host.OUT=root
    (root/"grading/empty").mkdir(parents=True,exist_ok=True)
    order=[r for r in rows if r["valid"]]
    Random(104729).shuffle(order)
    def get(row):
        p=root/"grading"/row["id"]
        score=load(p/"score.json") if (p/"score.json").is_file() else host.judge(run,row)
        events=host.read_lines(p/"host.jsonl")
        assert all(e["item"]["type"] in ("error","reasoning","agent_message") for e in events if e["type"]=="item.completed")
        return score
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(zip((r["id"] for r in order),pool.map(get,order)))


def past():
    root=OUT/"historical-sentinel"
    root.mkdir(exist_ok=True)
    (root/"pair.txt").write_bytes((OLD.parent/"pair.txt").read_bytes())
    save(root/"rubric.json",{"pair":[SENTINEL]})
    runrows=[r for r in load(OLD/"runs.json") if r["case"]=="pair" and not r["narrow"] and r["arm"] in ("current","learned")]
    scores=grades(root,OLD,runrows)
    inventory=[r["source_ref"] for r in load(OLD/"inventory.json")]
    ref,=[r for r in inventory if r.endswith("/CORESC_SMC_MemIFConfig")]
    pairs=[]
    for rep in (1,2):
        data={}
        for row in runrows:
            if row["repeat"]!=rep:
                continue
            s=scores[row["id"]]
            d=OLD/row["id"]
            searches=host.read_lines(d/"search.jsonl")
            first=searches[0]["records"]
            seen={k:v for event in searches for k,v in event["records"].items()}
            later={r["ref"] for event in searches[1:] for r in event["records"].values()}
            final=load(d/"result.json")
            known=load(OLD/"inventory.json")
            coverage=dict(ip="CORE_SC",has_more=bool(set(inventory)-{r["ref"] for r in first.values()}))
            ctx=observe_context((root/"pair.txt").read_text(encoding="utf8"),first,coverage)["context"]
            assert set(seen[k]["ref"] for k in final["evidence"])==set(final["refs"].values())
            attr=fact_from_receipts("case6-failure-return",ref,inventory,[r["ref"] for r in first.values()],later,
                final["refs"].values(),"supported" if s["f1"]["ok"] else "absent")
            edges=linked_callees(first,list(seen.items()))
            arm="search" if row["arm"]=="current" else "direct"
            data[arm]=attr
            data[arm+"_hard"]=bool(s["hard_errors"])
            if arm=="search":
                data["relation"]="direct_callee" if any(seen[t]["ref"]==ref for ts in edges.values() for t in ts) else None
                data["context"]=ctx
        pairs.append(data)
    # Repeats of one question count once; disagreements do not become positive feedback.
    consistent=all(p==pairs[0] for p in pairs)
    save(root/"repeats.json",pairs)
    p=pairs[0]
    result=[dict(case_id="historic-coresc-case6",context=p["context"],direct_hard=p["direct_hard"],
                 search_hard=p["search_hard"],evidence=[str(root/"grading"/r["id"]/"score.json") for r in runrows],
                 facts=[dict(id="case6-failure-return",direct=p["direct"],search=p["search"],relation=p["relation"])]
                       if consistent else [])]
    save(OUT/"core/callee-training.json",result)


def evaluate(stage):
    d=OUT/stage
    run,=[p for p in d.glob("run-*") if (p/"integrity.json").exists()]
    rows=load(run/"runs.json")
    scores=grades(d,run,rows)
    inventory=load(run/"inventory.json")
    symbols={r.get("verification",{}).get("symbol") for r in inventory}
    scorecard={}
    for arm in load(d/"protocol.json")["arms"]:
        group=[r for r in rows if r["arm"]==arm]
        stats=dict(valid=0,full=0,facts=0,possible=0,stock_facts=0,stock_possible=0,hard=0,unsupported=0,
                   searches=0,sentinel=0,rounds=[0,0],stock_rounds=[0,0])
        times=[]
        for r in group:
            if not r["valid"]:
                continue
            s=scores[r["id"]]
            marks=[s[f"f{i+1}"]["ok"] for i in range(len(cases_for(stage)[r["case"]][1]))]
            if stage=="core" and r["case"]=="pair":
                sentinel=marks.pop()
                stats["sentinel"]+=int(sentinel)
                r["sentinel"]=sentinel
            eligible=([all(sym in symbols for sym in need) for need in FSI_REQUIRED[r["case"]]]
                      if stage=="fsi" else [False]*len(marks))
            r.update(marks=marks,eligible=eligible,hard=s["hard_errors"],unsupported=s["unsupported"])
            stats["valid"]+=1
            stats["facts"]+=sum(marks)
            stats["possible"]+=len(marks)
            in_stock=sum(m for m,e in zip(marks,eligible) if e)
            stats["stock_facts"]+=in_stock
            stats["stock_possible"]+=sum(eligible)
            stats["hard"]+=bool(r["hard"])
            stats["unsupported"]+=bool(r["unsupported"])
            stats["full"]+=all(marks) and not r["hard"] and not r["unsupported"]
            stats["searches"]+=r["searches"]
            stats["rounds"][r["repeat"]-1]+=sum(marks)
            stats["stock_rounds"][r["repeat"]-1]+=in_stock
            times.append(r["ms"])
        stats["median_ms"]=median(times) if times else None
        scorecard[arm]=stats
    def no_loss(arm):
        paired={(r["case"],r["repeat"],r["arm"]):r for r in rows if r["valid"]}
        for case in cases_for(stage):
            for rep in (1,2):
                old=paired.get((case,rep,"current"));new=paired.get((case,rep,arm))
                if not old or not new or any(a and not b for a,b in zip(old["marks"],new["marks"])):
                    return False
        return True
    current=scorecard["current"]
    if stage=="core":
        s=scorecard["safe"]
        checks=dict(valid=s["valid"]==current["valid"]==6,score=s["facts"]>=max(6,current["facts"]),
                    sentinel=s["sentinel"]==2,hard=s["hard"]==0,no_loss=no_loss("safe"))
    else:
        s=scorecard["learned"]
        checks=dict(valid=all(v["valid"]==6 for v in scorecard.values()),hard=s["hard"]==0,no_loss=no_loss("learned"),
                    better_than_free=all(a>b for a,b in zip(s["stock_rounds"],current["stock_rounds"])),
                    better_than_fixed=all(a>b for a,b in zip(s["stock_rounds"],scorecard["fixed"]["stock_rounds"])))
    save(d/"answers.json",rows)
    save(d/"acceptance.json",dict(groups=scorecard,checks=checks,passed=all(checks.values())))
    print(stage,scorecard,checks)


if __name__=="__main__":
    if sys.argv[1]=="past":
        past()
    else:
        evaluate(sys.argv[1])
