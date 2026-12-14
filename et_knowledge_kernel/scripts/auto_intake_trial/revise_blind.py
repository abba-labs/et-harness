"""Build a held-out driver shelf only after selection. Preserve the unmodified reader."""
from pathlib import Path
from time import perf_counter
from random import Random
from copy import deepcopy
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
import secrets,subprocess,sys
from revise_trial import LAB,IP,ROOT,lock,locked,read_json,save,sha,digest,elapsed,programs,TASKS,FN
from revise_reference import definitions
from revise_select import execute,pack,decide,cap,source
import induce_blind as old
import revise_select
from cycle_audit import verify_source

BLIND=LAB/"blind"
def chosen():
    p=programs()
    sel=locked(LAB/"selected.json")
    assert sel["plan"]==sha(LAB/"plan.json") and sel["generated"]==sha(LAB/"generated.json")
    assert sel["code"]==sha(Path(revise_select.__file__)) and decide(sel["records"])==sel["choices"]
    assert all(digest(source(n))==r["code"] for n,r in sel["records"].items())
    return p,sel

def seal():
    p,sel=chosen()
    assert not BLIND.exists()
    case=p["cases"][IP]
    folder=LAB/"authors"/IP
    done=read_json(folder/"done.json")
    assert done["shelf"]==sha(folder/"shelf.json") and done["stock"][case["ref"]]==case["points"][0]["body_hash"]
    assert done["release"]==dict(id=case["uid"],returncode=0,removed=True)
    assert not (ROOT/".local/r"/case["uid"]).exists()
    base=read_json(folder/"shelf.json")
    target,=[c for c in base["current"]["proposals"] if c["source_ref"]==case["ref"]]
    assert not target.get("macro_definitions")
    given=target["proposal"]["quote"]
    assert digest(given)==case["points"][0]["body_hash"]
    raw=read_json(folder/"A.json")
    cfg={k:raw[k] for k in ("source","code_pins","project","peripherals")}
    clock=perf_counter()
    table=definitions(LAB,p["target"])
    index=pack(table)
    index_ms=elapsed(clock)
    save(LAB/"definitions/index.json",table)
    assert all(k in table for k in ("CEC_OWN_ADDRESS_NONE","CEC_CFGR_OAR","CEC_CFGR_OAR_Msk","CEC_CFGR_OAR_Pos"))
    assert table["CEC_CFGR_OAR"]["file"]=="stm32f446xx.h"
    seed=secrets.token_hex(10)
    rng=Random(seed)
    a=dict(cfg=cfg,stock=done["shelf"],selection=sha(LAB/"selected.json"),runner=sha(Path(__file__)),
           oracle=sha(LAB/"oracle.json"),index=sha(LAB/"definitions/index.json"),index_ms=index_ms,seed=seed,count=len(table),groups={})
    for key,q in TASKS.items():
        assert FN in q
        roles={"parent":"parent",**sel["choices"]}
        computed={n:execute(n,q,given,table,index,p) for n in dict.fromkeys(roles.values())}
        actions={role:dict(computed[n],code=n) for role,n in roles.items()}
        budget=actions["trace"]["chars"]
        selected,size=cap(actions["parent"]["ordered"],table,dict(p,cap=budget))
        actions.update(trim=dict(selected=selected,chars=size,limit=budget),stock=dict(selected=[],chars=0))
        outputs={}
        for label,action in actions.items():
            view=deepcopy(base)
            view["task"]=q
            card,=[c for c in view["current"]["proposals"] if c["source_ref"]==case["ref"]]
            old.bind(card,table,action["selected"],cfg,case["node"])
            for m in card.get("macro_definitions",[]):
                m["build"]="STM32F446xx, USE_RTOS=0"
            fp=digest(view)
            outputs[fp]=view
            action["shelf"]=fp
        order=list(outputs)
        rng.shuffle(order)
        d=BLIND/key
        (d/"empty").mkdir(parents=True)
        arms={}
        for fp in order+order[::-1]:
            tag=secrets.token_hex(7)
            save(d/(tag+".shelf"),outputs[fp])
            arms[tag]=fp
        a["groups"][key]=dict(actions=actions,arms=arms)
        print(key,len(outputs),[(k,len(v["selected"]),v["chars"],v["shelf"][:5]) for k,v in actions.items()],flush=True)
    lock(BLIND/"assignment.json",a)

def verify():
    p,sel=chosen()
    a=locked(BLIND/"assignment.json")
    assert a["selection"]==sha(LAB/"selected.json") and a["runner"]==sha(Path(__file__))
    assert a["oracle"]==sha(LAB/"oracle.json") and locked(LAB/"oracle.json")["body"]==p["cases"][IP]["points"][0]["body_hash"]
    return p,a

def run():
    seal()
    def spawn(key):
        with (BLIND/key/"worker.log").open("wb") as log:
            ret=subprocess.run([sys.executable,"-B","-X","utf8",__file__,key],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
        return ret.returncode
    t=perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=dict(zip(TASKS,pool.map(spawn,TASKS)))
    lock(BLIND/"status.json",dict(codes=codes,ms=elapsed(t)))
    print(codes)
    assert not any(codes.values())

if __name__=="__main__":
    if len(sys.argv)==1:
        run()
    else:
        with patch.multiple(old,BLIND=BLIND,verify=verify):
            old.worker(sys.argv[1])
