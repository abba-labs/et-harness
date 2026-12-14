"""Re-check all fresh sessions before exposing their outcomes. No model scores its own response."""
from pathlib import Path
from statistics import median
from time import perf_counter
from collections import Counter
from transfer_route import TEST,verified,EXP,SD,LAB,OUT,IPS,locked,sha,digest,read_json,save,elapsed,model_check
from transfer_failure import ROOT
from transfer_audit import split,collect,stats,delivery,score
from transfer_learn import PROMPT
from transfer_repeat import spec as replication

def regrade():
    p,grid,tasks,hint,authors,first=collect()
    assert stats(first)==read_json(OUT/"summary.json")
    assert [{k:v for k,v in row.items() if k!="scoring_ms"} for row in first]==[
        {k:v for k,v in row.items() if k!="scoring_ms"} for row in read_json(OUT/"readers.json")]
    assert p==read_json(OUT/"protocol.json") and locked(LAB/"oracle.json")==read_json(OUT/"oracle.json")
    audit=verified()
    status=locked(TEST/"status.json")
    assert status["codes"]=={k:0 for k in audit["groups"]}
    table=read_json(LAB/"definitions/index.json")
    sd_table=read_json(SD/"definitions/index.json")
    sd_ref=locked(SD/"oracle.json")
    assert sd_ref["runs"][0]["digest"]==sd_ref["runs"][1]["digest"]
    sd_tests=sd_ref["rows"]["raw"]
    _,holdout,_=split(grid)
    threads=[r["thread"] for r in first]+[g["author"]["thread"] for g in authors.values()]
    fresh=[]
    for key,g in audit["groups"].items():
        d=TEST/key
        receipt=locked(d/"done.json")
        assert receipt["answers"]==sha(d/"answers.json")
        answers=read_json(d/"answers.json")
        assert set(answers)==set(g["arms"])
        shelf=read_json(d/"stock.json")
        assert digest(shelf)==g["shelf"] and shelf["task"]==g["task"]
        ref,=[c["source_ref"] for c in shelf["current"]["proposals"] if c["source_ref"].endswith("/"+g["symbol"])]
        sd=key in ("head","tail")
        if sd:
            assert ref.startswith("code:sha256:"+sd_ref["source"]+"#")
        else:
            assert ref==p["cases"][IPS[1]]["ref"] and tasks[key]==g["task"]
        for tag,r in answers.items():
            folder=d/tag/"reader"
            assert r["thread"]==model_check(folder,"project_knowledge")
            threads.append(r["thread"])
            result=read_json(folder/"result.json")
            assert r["answer"]==result["answer"] and list(result["refs"].values())==r["refs"]
            assert r["status"]==result["status"]
            m=read_json(folder/"metrics.json")
            assert m["model"]==p["model"] and m["effort"]=="medium" and not m["tool_failures"]
            assert r["ms"]==m["total_ms"] and r["search_ms"]==m["search_ms"]
            start=read_json(folder/"context.json")
            payload=digest([start["records"],start["source_scope"],start["records_selected_by"]])
            aliases=g["arms"][tag]
            assert all(payload==g["methods"][method]["payload"] for method in aliases)
            sent=delivery(folder,shelf,ref,sd_table if sd else table)
            assert sent["calls"]==r["calls"] and sent["first"]==g["methods"][aliases[0]]["ids"]
            t=perf_counter()
            name="sd_blocks" if sd else IPS[1]+"_cr2"
            quality=score(r["answer"],name,sd_tests if sd else grid[IPS[1]])
            hidden=None if sd else score(r["answer"],name,holdout)
            cited=ref in r["refs"]
            fresh.append(dict(**r,tag=tag,case=key,invoked=aliases[0],equivalent=aliases,sent=sent,
                target_first=g["symbol"] in sent["first"],cited=cited,score=quality,withheld=hidden,scoring_ms=elapsed(t),
                supported=cited and sent["target_seen"] and quality["label"]=="pass",prefetch_ms=m["prefetch_ms"],
                proofs={f:sha(folder/f) for f in ["result.json","host.jsonl","context.json","submission.json","metrics.json","search.jsonl"] if (folder/f).is_file()}))
    assert len(fresh)==16
    rows=fresh+[dict(r,case=r["arm"],equivalent=["original"],target_first=audit["groups"][r["arm"]]["symbol"] in r["sent"]["first"])
                for r in first if r["arm"] in ("prior","observed")]
    by_case={}
    for key,g in audit["groups"].items():
        by_case[key]={}
        for name,opt in g["methods"].items():
            sub=[r for r in rows if r["case"]==key and name in r["equivalent"]]
            assert len(sub)==(3 if key in ("prior","observed") and name=="original" else 2)
            assert all(r["sent"]["first"]==opt["ids"] for r in sub)
            by_case[key][name]=dict(tags=[r["tag"] for r in sub],n=len(sub),first=sum(r["target_first"] for r in sub),
                 supported=sum(r["supported"] for r in sub),calls=sum(r["calls"] for r in sub),
                 median_ms=round(median(r["ms"] for r in sub),3),median_search_ms=round(median(r["search_ms"] for r in sub),3))
    generators={}
    for side,v in locked(EXP/"programs.json").items():
        d=EXP/side
        assert sha(d/"input.json")==v["input"] and sha(d/"program.json")==v["program"] and sha(d/"host.jsonl")==v["host"]
        assert model_check(d,None)==v["thread"]
        generators[side]=dict(v,generated=read_json(d/"program.json"),data=read_json(d/"input.json"))
    assert {k:v for k,v in generators["feedback"]["data"].items() if k!="observations"}==generators["control"]["data"]
    rpt=read_json(OUT/"repeat.json")
    assert rpt["protocol"]==replication()
    threads.extend(x["thread"] for x in rpt["programs"].values())
    assert len(threads)==len(set(threads))==39
    save(OUT/"validation.json",dict(status=status,protocol_sha=sha(TEST/"plan.json"),prompt=PROMPT,
         generators=generators,checks=audit["checks"],tasks={k:{s:v for s,v in g.items() if s!="cfg"} for k,g in audit["groups"].items()},
         fresh=fresh,sd_oracle=dict(file=sha(SD/"oracle.json"),runs=sd_ref["runs"],vectors=len(sd_tests),sha=digest(sd_tests)),
         by_case=by_case,unique_sessions=dict(author=2,answer=27,generation=10),
         note="Only one pair per identical packet, identified by tag. Reuse baseline FMPSMBUS at original timing. No sums over aliases."))
    print("unique readers",len(first)+len(fresh),"supported",sum(r["supported"] for r in fresh+first))
    for k,ms in by_case.items():
        print(k,[(m,v["first"],v["calls"],v["median_ms"]) for m,v in ms.items()])

if __name__=="__main__":
    regrade()
