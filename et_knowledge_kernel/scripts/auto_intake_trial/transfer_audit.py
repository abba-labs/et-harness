"""Audit the script-transfer trial. No reader sees the held-out rows or an answer key."""
from pathlib import Path
from collections import Counter
from statistics import median
from time import perf_counter
from copy import deepcopy
import json
from induce_audit import delivery
from induce_recheck import score
from cycle_audit import verify_source
from transfer_readers import RUN,checked,anchor,model_check
from transfer_failure import LAB,ROOT,HAL,OUT,IPS,sha,save,read_json,locked,digest,elapsed

def inputs():
    p,plan,grid=checked()
    oracle=locked(LAB/"oracle.json")
    assert sha(LAB/"probe-one/reference.c")==oracle["source"] and oracle["runs"][0]==oracle["runs"][1]
    assert sha(LAB/"definitions/index.json")==plan["index"]
    table=read_json(LAB/"definitions/index.json")
    verify_source({k:table[k] for g in plan["groups"].values() for k in g["selected"]})
    assert all(table[k]["sha"]==oracle["headers"]["stm32f446xx.h"] for k in ("FMPI2C_CR2_RD_WRN_Pos","FMPI2C_CR2_PECBYTE"))
    for ip in IPS:
        assert sha(HAL.parent/"Inc"/("stm32f4xx_hal_"+ip+".h"))==oracle["headers"]["stm32f4xx_hal_"+ip+".h"]
    return p,plan,grid,table

def split(grid):
    src,dst=IPS
    tests=grid[src]
    admission={tuple(k) for k,v in tests[:len(tests)//2]}
    shared={tuple(k) for k,v in tests}
    exposed=sorted([x,y] for x,y in grid[dst] if tuple(x) in admission)
    withheld=[[x,y] for x,y in grid[dst] if tuple(x) not in admission]
    common=[[x,y] for x,y in grid[dst] if tuple(x) in shared]
    assert len(exposed)+len(withheld)==len(grid[dst]) and len(common)==len(tests)
    return exposed,withheld,common

def collect():
    p,plan,grid,table=inputs()
    src,dst=IPS
    hint=anchor()
    discovery,holdout,common=split(grid)
    assert digest(holdout)==hint["holdout"] and hint==locked(RUN/dst/"jobs.json")["anchor"]
    threads=set()
    data=[]
    meta={}
    tasks={}
    for ip in IPS:
        g=plan["groups"][ip]
        d=LAB/"authors"/ip
        info=read_json(d/"done.json")
        c=p["cases"][ip]
        assert info["submission"]==sha(d/"A/submission.json") and info["shelf"]==sha(d/"shelf.json")==g["stock"]
        assert sha(Path(c["file"]))==c["sha"] and info["stock"][c["ref"]]==c["points"][0]["body_hash"]
        assert info["release"]==read_json(d/"release.json")==dict(id=c["uid"],removed=True,returncode=0)
        assert not (ROOT/".local/r"/c["uid"]).exists()
        assert read_json(d/"A/model.json")==dict(model=p["model"],effort="medium",actor="author")
        assert info["thread"]==model_check(d/"A","project_files") and info["thread"] not in threads
        threads.add(info["thread"])
        meta[ip]=dict(author=info,symbols=g["selected"],chars=g["chars"],preparation_ms=g["ms"])
        assert not any(locked(RUN/ip/"status.json")["codes"].values())
        base=read_json(RUN/ip/"base.shelf")
        assert digest(base)==g["base"]
        stripped=deepcopy(base)
        card,=[a for a in stripped["current"]["proposals"] if a["source_ref"]==c["ref"]]
        defs=card.pop("macro_definitions")
        assert all(m["build"]=="STM32F446xx, USE_RTOS=0" for m in defs)
        assert [m["symbol"] for m in defs]==g["selected"] and stripped==read_json(d/"shelf.json")
        for tag,j in locked(RUN/ip/"jobs.json")["jobs"].items():
            job=RUN/ip/tag
            box=job/"reader"
            r=locked(job/"done.json")
            assert r["thread"]==model_check(box,"project_knowledge") and r["thread"] not in threads
            threads.add(r["thread"])
            assert (job/"question.txt").read_text(encoding="utf8")==j["task"]
            assert tasks.setdefault(j["arm"],j["task"])==j["task"]
            shelf=read_json(RUN/ip/(tag+".shelf"))
            assert digest(shelf)==j["shelf"] and shelf==dict(base,task=j["task"])
            metrics=read_json(box/"metrics.json")
            assert metrics["model"]==p["model"] and metrics["effort"]=="medium" and not metrics["tool_failures"]
            assert metrics["total_ms"]==r["ms"] and metrics["search_ms"]==r["search_ms"]
            result=read_json(box/"result.json")
            assert result["answer"]==r["answer"] and list(result["refs"].values())==r["refs"]
            sent=delivery(box,shelf,c["ref"],table)
            assert sent["calls"]==r["calls"]
            t=perf_counter()
            verdict=score(r["answer"],ip+"_cr2",grid[ip])
            assert verdict==r["score"]
            unseen=score(r["answer"],ip+"_cr2",holdout) if ip==dst else None
            duration=elapsed(t)
            cited=c["ref"] in r["refs"]
            data.append(dict(**r,tag=tag,arm=j["arm"],ip=ip,sent=sent,cited=cited,withheld=unseen,scoring_ms=duration,
                 supported=cited and sent["target_seen"] and verdict["label"]=="pass",
                 proofs={f:sha(box/f) for f in ["result.json","host.jsonl","context.json","submission.json","metrics.json","search.jsonl"] if (box/f).is_file()}))
    assert len(threads)==13 and Counter(r["arm"] for r in data)==dict(source=2,clean=3,prior=3,observed=3)
    assert tasks["prior"].startswith(tasks["clean"]) and tasks["observed"].startswith(tasks["prior"])
    assert tasks["prior"].endswith(hint["snippet"])
    return p,grid,tasks,hint,meta,data

def stats(data):
    out={}
    for name in ("source","clean","prior","observed"):
        group=[r for r in data if r["arm"]==name]
        out[name]=dict(n=len(group),pass_with_source=sum(r["supported"] for r in group),
                results=dict(Counter(r["score"]["label"] for r in group)),
                withheld=dict(Counter(r["withheld"]["label"] for r in group if r["withheld"])),
                seen=sum(r["sent"]["target_seen"] for r in group),cited=sum(r["cited"] for r in group),
                median_ms=round(median(r["ms"] for r in group),3),calls=sum(r["calls"] for r in group),
                median_search_ms=round(median(r["search_ms"] for r in group),3),
                first=sorted(set(r["sent"]["body_first"] for r in group)),
                returned_bytes=sum(r["sent"]["bytes"] for r in group))
    return out

def run():
    p,grid,tasks,hint,meta,data=collect()
    results=stats(data)
    OUT.mkdir(exist_ok=True,parents=True)
    for n,obj in (("protocol",p),("batches",dict(tasks=tasks,anchor=hint,metadata=meta)),("readers",data),
                  ("oracle",locked(LAB/"oracle.json")),("summary",results)):
        save(OUT/(n+".json"),obj)
    print([(k,v["results"],v["pass_with_source"],v["median_ms"]) for k,v in results.items()])
if __name__=="__main__":
    run()
