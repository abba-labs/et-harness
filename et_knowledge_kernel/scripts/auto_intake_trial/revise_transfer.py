"""After the second selection lock, blind-test only distinct new deliveries. Reuse identical receipts."""
from copy import deepcopy
from pathlib import Path
from random import Random
from time import perf_counter
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
import sys,secrets,subprocess
from revise_trial import ROOT,LAB,IP,TASKS,locked,lock,digest,sha,read_json,save,elapsed
from revise_cycle import ROUND,code,programs
import revise_select as gate
import revise_blind as first
import induce_blind as engine

PAIR=ROUND/"blind"

def selection():
    programs()
    s=locked(ROUND/"selected.json")
    assert s["plan"]==sha(ROUND/"plan.json") and s["generated"]==sha(ROUND/"generated.json")
    assert gate.decide(s["records"])==s["choices"]
    assert all(digest(code(k))==v["code"] for k,v in s["records"].items())
    return s

def seal():
    s=selection()
    p,old=first.verify()
    assert not PAIR.exists()
    table=read_json(LAB/"definitions/index.json")
    assert old["index"]==sha(LAB/"definitions/index.json")
    catalog=gate.pack(table)
    auth=LAB/"authors"/IP
    base=read_json(auth/"shelf.json")
    assert old["stock"]==sha(auth/"shelf.json")
    case=p["cases"][IP]
    card,=[c for c in base["current"]["proposals"] if c["source_ref"]==case["ref"]]
    body=card["proposal"]["quote"]
    cfg=deepcopy(old["cfg"])
    seed=secrets.token_hex(10)
    rng=Random(seed)
    data=dict(code=sha(Path(__file__)),stock=old["stock"],index=old["index"],seed=seed,groups={},cfg=cfg,
              previous=sha(first.BLIND/"assignment.json"),selection=sha(ROUND/"selected.json"),oracle=old["oracle"])
    for key,q in TASKS.items():
        frozen=old["groups"][key]
        prior=frozen["actions"]["parent"]
        selected={}
        with patch.object(gate,"source",code):
            for label in dict.fromkeys(s["choices"].values()):
                selected[label]=gate.execute(label,q,body,table,catalog,p)
        actions={role:dict(selected[n],code=n) for role,n in s["choices"].items()}
        actions.update(parent=deepcopy(prior),stock=deepcopy(frozen["actions"]["stock"]))
        # Whole-record control with the same maximum allowed characters as the feedback winner.
        limit=actions["trace"]["chars"]
        short,count=gate.cap(prior["ordered"],table,dict(p,cap=limit))
        actions["trim"]=dict(selected=short,chars=count,limit=limit)
        views={}
        for role,action in actions.items():
            view=deepcopy(base)
            view["task"]=q
            target,=[c for c in view["current"]["proposals"] if c["source_ref"]==case["ref"]]
            engine.bind(target,table,action["selected"],cfg,case["node"])
            for m in target.get("macro_definitions",[]):
                m["build"]="STM32F446xx, USE_RTOS=0"
            fp=digest(view)
            assert action.get("shelf",fp)==fp
            views[fp]=view
            action["shelf"]=fp
        reused={k:v for k,v in frozen["arms"].items() if v in views}
        order=[v for v in views if v not in reused.values()]
        rng.shuffle(order)
        d=PAIR/key
        (d/"empty").mkdir(parents=True)
        arms={}
        for fp in order+order[::-1]:
            tag=secrets.token_hex(7)
            save(d/(tag+".shelf"),views[fp])
            arms[tag]=fp
        data["groups"][key]=dict(actions=actions,arms=arms,reused=reused)
        print(key,len(arms),[(k,len(v["selected"]),v["chars"],v["shelf"][:5]) for k,v in actions.items()],flush=True)
    lock(PAIR/"assignment.json",data)

def verify():
    p,old=first.verify()
    selection()
    a=locked(PAIR/"assignment.json")
    assert a["code"]==sha(Path(__file__)) and a["previous"]==sha(first.BLIND/"assignment.json")
    assert a["selection"]==sha(ROUND/"selected.json") and old["oracle"]==a["oracle"]
    return p,a

def run():
    seal()
    _,a=verify()
    keys=[k for k in TASKS if a["groups"][k]["arms"]]
    def spawn(key):
        with (PAIR/key/"worker.log").open("wb") as f:
            proc=subprocess.run([sys.executable,"-B","-X","utf8",__file__,key],cwd=ROOT,stdout=f,stderr=subprocess.STDOUT)
        return proc.returncode
    t=perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses=dict(zip(keys,pool.map(spawn,keys)))
    lock(PAIR/"status.json",dict(codes=statuses,ms=elapsed(t)))
    print(statuses)
    assert not any(statuses.values())

if __name__=="__main__":
    if len(sys.argv)==1:
        run()
    else:
        with patch.multiple(engine,BLIND=PAIR,verify=verify):
            engine.worker(sys.argv[1])
