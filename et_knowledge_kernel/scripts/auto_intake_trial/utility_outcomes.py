"""Score execution before looking at citations, and keep declines separate from incorrect code."""
from pathlib import Path
from statistics import median
from collections import Counter
from time import perf_counter
from utility_trial import (source,altered,ids,check,STUDY,OUT,HOME,SD,ROOT,read_json,save,lock,locked,digest,sha,
                             score,model_check,MODEL,elapsed,lines)
from induce_audit import delivery

def grade(study,tag,shelf,ref,table,fn,vectors):
    base=study/tag
    box=base/"reader"
    attempt=locked(base/"attempt.json")
    assert model_check(box,"project_knowledge")==attempt["thread"]
    m=read_json(box/"metrics.json")
    assert m["model"]==MODEL and m["effort"]=="medium" and not m["tool_failures"]
    assert m["total_ms"]==attempt["ms"] and m["search_ms"]==attempt["search_ms"]
    result=read_json(box/"result.json")
    assert attempt["answer"]==result["answer"] and attempt["status"]==result["status"]
    assert (base/"question.txt").read_text(encoding="utf8")==shelf["task"]
    start=perf_counter()
    actual=score(attempt["answer"],fn,vectors)
    ms=elapsed(start)
    sent=delivery(box,shelf,ref,table)
    assert sent["calls"]==attempt["calls"] and list(result["refs"].values())==attempt["refs"]
    records=[z["records"] for z in lines(box/"search.jsonl")]
    allowed={item["source_ref"] for item in ids(shelf).values()}
    assert set(attempt["refs"]) <= {r["ref"] for packet in records for r in packet.values()} <= allowed
    assert sent["target_seen"]==(ref in {r["ref"] for packet in records for r in packet.values()})
    return dict(**attempt,tag=tag,score=actual,grading_ms=ms,sent=sent,correct=actual["label"]=="pass",
          cited=ref in attempt["refs"],returned=[[r["ref"].split("/")[-1] for r in packet.values()] for packet in records],
          proof={f:sha(box/f) for f in ["result.json","host.jsonl","context.json","submission.json","metrics.json","search.jsonl"] if (box/f).is_file()})

def summary(rows):
    return dict(n=len(rows),correct=sum(x["correct"] for x in rows),status=dict(Counter(x["status"] for x in rows)),
          results=dict(Counter(x["score"]["label"] for x in rows)),cited=sum(x["cited"] for x in rows),
          assisted=sum(x["cited"] and x["correct"] for x in rows),calls=sum(x["calls"] for x in rows),
          median_ms=round(median(x["ms"] for x in rows),2),median_search_ms=round(median(x["search_ms"] for x in rows),2))

def audit():
    p=check()
    cfg,s,q,t,b,n,v=source()
    table=read_json(SD/"definitions/index.json")
    assert digest(v)==p["oracle"] and s["task"]==p["tasks"]["tail"] and digest(s)==p["stock"]
    assert p["target"]==t and p["background"]==b and p["placebo"]==n and q==p["tasks"]["short"]
    done=locked(STUDY/"status.json")
    assert set(done["codes"])==set(p["order"]) and not any(done["codes"].values())
    rows=[]
    for tag,key in p["order"].items():
        group=p["assignments"][key]
        view=read_json(STUDY/(key+".shelf"))
        expected=altered(s,group["drop"])
        expected["task"]=p["tasks"][group["prompt"]]
        assert view==expected and digest(view)==group["shelf"]
        row=grade(STUDY,tag,view,ids(s)[t]["source_ref"],table,p["fn"],v)
        assert not row["sent"]["first"]
        rows.append(dict(row,key=key,background_cited=ids(s)[b]["source_ref"] in row["refs"]))
    assert len({r["thread"] for r in rows})==len(rows)==20
    result={}
    for key in p["assignments"]:
        sub=[r for r in rows if r["key"]==key]
        assert len(sub)==2
        result[key]=dict(summary(sub),background_cited=sum(x["background_cited"] for x in sub))
    # For each card: mean change in execution pass rate with vs without it across both states of the other card.
    effects={}
    for variant in ("tail","short"):
        def rate(case):
            a=result[variant+"-"+case]
            return a["correct"]/a["n"]
        x,y,z,e=map(rate,("all","without_background","without_target","without_both"))
        effects[variant]=dict(target=((x-z)+(y-e))/2,background=((x-y)+(z-e))/2,
            interaction=x-y-z+e,placebo_drop=x-rate("placebo"))
    return dict(protocol={k:v for k,v in p.items() if k!="cfg"},status=done,rows=rows,summary=result,effects=effects)

if __name__=="__main__":
    d=audit()
    OUT.mkdir(exist_ok=True,parents=True)
    lock(STUDY/"verified.json",d)
    save(OUT/"ablation.json",d)
    print(d["effects"])
    print([(k,v["correct"],v["calls"],v["background_cited"]) for k,v in d["summary"].items()])
