"""Regenerate without selecting winners, then measure target delivery on disjoint recorded tasks."""
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from random import Random
from pathlib import Path
from time import perf_counter
from copy import deepcopy
import sys,secrets
from transfer_learn import synth, PROMPT, EXP, MODEL
from transfer_route import verified,simulate,TEST,LAB,OUT,locked,lock,sha,digest,read_json,elapsed,save
import transfer_route as route

ARCHIVE=LAB.parent/"feedback-cycle"
ROOT=EXP/"replications"
MODES=("control","feedback")

def make_cases():
    book=locked(ARCHIVE/"plan.json")["cases"]
    groups=locked(ARCHIVE/"readers/assignment.json")["cases"]
    for ip,c in book.items():
        g=groups[ip]
        tag=next(t for t,v in g["jobs"].items() if "unchanged" in v["arms"])
        shelf=read_json(ARCHIVE/"readers"/ip/(tag+".shelf"))
        assert digest(shelf)==g["jobs"][tag]["shelf"] and shelf["task"]==c["question"]
        assert sha(Path(c["file"]))==c["sha"] and shelf["node"]==c["node"]
        cards=shelf["current"]["proposals"]
        if len(cards)<2:
            continue
        distractor=max((p for p in cards if p["source_ref"]!=c["ref"]),key=lambda p:len(p["proposal"]["quote"]))
        assert any(x["source_ref"]==c["ref"] for x in cards)
        text=distractor["proposal"]["quote"]
        for fenced in (True,False):
            for tail in (True,False):
                block="同一版 "+g["base"]["peripherals"][c["node"]]+" 驱动的背景代码\n"
                fence=chr(96)*3
                block+=fence+"c\n"+text+"\n"+fence if fenced else text
                parts=[block,c["question"]]
                task="\n\n".join(parts if tail else parts[::-1])
                assert len(task)>500
                key=ip+("-tail" if tail else "-head")+("-fenced" if fenced else "-plain")
                data=dict(target=c["ref"].rsplit("/",1)[1],distractor=distractor["source_ref"].rsplit("/",1)[1],
                          task=digest(task),chars=len(task),cfg=digest(g["base"]),shelf=digest(shelf))
                yield key,data,dict(shelf,task=task),g["base"]

def spec():
    v=locked(ROOT/"plan.json")
    assert v["script"]==sha(Path(__file__)) and v["prompt"]==digest(PROMPT)
    return v

def prepare():
    verified()
    targets={k:v for k,v,_,_ in make_cases()}
    assert len(targets)==12 and not ROOT.exists()
    labels=["pair"+str(i) for i in range(1,5)]
    seed=secrets.token_hex(6)
    rng=Random(seed)
    schedule=[]
    for label in labels:
        sides=list(MODES)
        rng.shuffle(sides)
        for side in sides:
            d=ROOT/label/side
            (d/"empty").mkdir(parents=True)
            (d/"input.json").write_bytes((EXP/side/"input.json").read_bytes())
        schedule.append([label,sides])
    lock(ROOT/"plan.json",dict(seed=seed,schedule=schedule,script=sha(Path(__file__)),prompt=digest(PROMPT),targets=targets,
         inputs={s:sha(EXP/s/"input.json") for s in MODES},model=MODEL,effort="medium",
         metric="Whether the exact archived target card was in the first packet. Keep every attempt. 4 fresh pairs. Pair0 exploratory only. No grading of new answers in this screen."))

def generate():
    p=spec()
    for label,sides in p["schedule"]:
        root=ROOT/label
        with patch.multiple(synth,HOME=root,PROMPT=PROMPT),patch.object(synth,"spec",spec):
            with ThreadPoolExecutor(max_workers=2) as pool:
                runs=dict(zip(sides,pool.map(synth.generate,sides)))
        lock(root/"programs.json",runs)

def audit():
    p=spec()
    verified()
    cases=list(make_cases())
    assert {k:v for k,v,_,_ in cases}==p["targets"]
    programs={}
    results={}
    for label in ["fixed","pair0",*[x[0] for x in p["schedule"]]]:
        root=EXP if label in ("fixed","pair0") else ROOT/label
        for method in (("original","prefix") if label=="fixed" else MODES):
            name=label+"-"+method
            if label!="fixed":
                meta=locked(root/"programs.json")[method]
                d=root/method
                assert sha(d/"input.json")==p["inputs"][method]==meta["input"]
                assert sha(d/"program.json")==meta["program"] and sha(d/"host.jsonl")==meta["host"]
                programs[name]=dict(meta,generated=read_json(d/"program.json"))
            results[name]={}
            with patch.object(route,"EXP",root):
                for k,v,s,cfg in cases:
                    try:
                        ret=simulate(method,s["task"],s,cfg)
                    except (RuntimeError,AssertionError,ValueError) as exc:
                        ret=dict(error=type(exc).__name__,ids=[])
                    results[name][k]=dict(ret,hit=v["target"] in ret["ids"])
            print(name,sum(x["hit"] for x in results[name].values()),flush=True)
    assert len({r["thread"] for r in programs.values()})==len(programs)==10
    totals={s:[sum(r["hit"] for r in results[label+"-"+s].values()) for label,_ in p["schedule"]] for s in MODES}
    save(OUT/"repeat.json",dict(protocol=p,programs=programs,results=results,new_pairs=totals))
    print(totals)

if __name__=="__main__":
    if len(sys.argv)==1:
        prepare()
        generate()
    audit()
