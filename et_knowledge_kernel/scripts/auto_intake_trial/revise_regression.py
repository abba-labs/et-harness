"""Post-selection verification of the two actual training regressions, not held-out success."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter
from copy import deepcopy
import sys,subprocess,secrets
from revise_trial import ROOT,LAB,OUT,locked,lock,read_json,save,sha,digest,elapsed
from revise_cycle import ROUND
from revise_transfer import selection
from revise_select import old_cases,cap
from induce_blind import bind,model_check,answer,discovery_readers
from induce_recheck import score
from verified_reward_rescue import EXP,isolated,validate as original,HOME as ARCHIVE
from verified_reward_score import delivered

REG=ROUND/"regression"
def seal():
    p,old=original()
    second=selection()
    start=locked(ROUND/"plan.json")["start"]
    first=locked(LAB/"selected.json")["records"][start]
    picked=second["records"][second["choices"]["trace"]]
    broken=[k for k,t in first["tasks"].items() if t.get("missing")]
    data=dict(locked_at=sha(ROUND/"selected.json"),source=start,runner=sha(Path(__file__)),
              coverage={},groups={},note="Supplementary follow-up only. Prior subjects remain non-blind training examples. Reuse previous stock iff byte-identical. Do not train on these answers.")
    for key,q,body,table,idx,need in old_cases():
        best=picked["tasks"][key]
        parent=second["records"]["parent"]["tasks"][key]
        cut,n=cap(parent["ordered"],table,dict(items=48,cap=best["chars"]))
        data["coverage"][key]=dict(used=n,cap=best["chars"],selected=cut,missing=sorted(set(need)-set(cut)))
        if key not in broken:
            continue
        assert not first["tasks"][key]["selected"]
        d=REG/key
        (d/"empty").mkdir(parents=True)
        cfg=deepcopy(old["groups"][key]["config"])
        x=EXP/key
        base=read_json(ARCHIVE/"authors"/key/"shelf.json")
        assert digest(base)==old["groups"][key]["budget"]["stock"]["shelf"]
        assert base["task"]==p["cases"][key]["question"]==q
        assert base["current"]["proposals"][0]["proposal"]["quote"]==body
        reuse=[tag for tag in locked(x/"variants.json") if digest(read_json(x/(tag+".shelf")))==digest(base)]
        assert len(reuse)==2
        variants={}
        for side,selected in (("feedback",best["selected"]),("trim",cut)):
            view=deepcopy(base)
            card,=view["current"]["proposals"]
            bind(card,table,selected,cfg,p["cases"][key]["node"])
            variants[side]=view
        arms={}
        order=["feedback","trim"] if len(data["groups"])%2==0 else ["trim","feedback"]
        for name in order+order[::-1]:
            tag=secrets.token_hex(7)
            arms[tag]=name
            save(d/(tag+".shelf"),variants[name])
        data["groups"][key]=dict(config=cfg,task=q,reused=reuse,arms=arms,views={side:digest(v) for side,v in variants.items()})
    lock(REG/"assignment.json",data)
    print("regressions",broken,flush=True)

def get():
    d=locked(REG/"assignment.json")
    assert d["runner"]==sha(Path(__file__)) and d["locked_at"]==sha(ROUND/"selected.json")
    return d

def worker(ip):
    group=get()["groups"][ip]
    t=perf_counter()
    rows={}
    d=REG/ip
    for tag,side in group["arms"].items():
        shelf=d/(tag+".shelf")
        assert digest(read_json(shelf))==group["views"][side]
        cfg=dict(group["config"],workspace=str(d/"empty"),kernel=[sys.executable,"-B",str(Path(discovery_readers.__file__).resolve()),"--serve",str(shelf)])
        with isolated():
            row=answer(d,cfg,group["task"],tag)
        rows[tag]=dict(thread=model_check(d/tag,"project_knowledge"),**row)
        save(d/"answers.json",rows)
    lock(d/"done.json",dict(ms=elapsed(t),answers=sha(d/"answers.json")))

def audit():
    samples=read_json(ARCHIVE/"oracle.json")["rows"]
    more=locked(ARCHIVE/"extra.json")["rows"]
    current=read_json(OUT/"answers.json")
    threads={r["thread"] for rows in current.values() for r in rows}
    data=get()
    out=dict(coverage=data["coverage"],source=data["source"],note=data["note"],tasks={})
    for ip,group in data["groups"].items():
        results=[]
        for tag,side in {**dict.fromkeys(group["reused"],"lost"),**group["arms"]}.items():
            d=(EXP if side=="lost" else REG)/ip
            assert locked(d/"done.json")["answers"]==sha(d/"answers.json")
            row=read_json(d/"answers.json")[tag]
            assert model_check(d/tag,"project_knowledge")==row["thread"] and row["thread"] not in threads
            threads.add(row["thread"])
            assert read_json(d/tag/"result.json")["answer"]==row["answer"]
            card,=read_json(d/(tag+".shelf"))["current"]["proposals"]
            evidence=delivered(d/tag,card)
            check=score(row["answer"],ip+"_ccr",samples[ip]+more[ip])
            results.append(dict(tag=tag,arm=side,score=check,evidence=evidence,cited=card["source_ref"] in row["refs"],**row))
        out["tasks"][ip]=results
        print(ip,[(r["arm"],r["score"]["label"],r["evidence"]["seen"],r["cited"]) for r in results],flush=True)
    save(OUT/"regression.json",out)

def main():
    seal()
    def launch(key):
        with (REG/key/"worker.log").open("wb") as f:
            result=subprocess.run([sys.executable,"-B","-X","utf8",__file__,key],cwd=ROOT,stdout=f,stderr=subprocess.STDOUT)
        return result.returncode
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=list(pool.map(launch,get()["groups"]))
    assert not any(codes)
    audit()

if __name__=="__main__":
    if len(sys.argv)==1:
        main()
    else:
        worker(sys.argv[1])
