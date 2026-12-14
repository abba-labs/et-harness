"""Apply every precommitted selector to the same frozen catalog, then run readers per distinct packet."""
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
from random import Random
from time import perf_counter
import sys,secrets,json
import cycle_features as cf
import induce_blind as older
from utility_induce import TRAIN,spec as training
from utility_dsi import BASE,IP,CHIP,QUESTIONS,spec,SYMBOL
from utility_trial import (HOME,SD,save,sha,lock,locked,digest,elapsed,read_one,read_json,ids,execute,ROOT,
                            model_check,qs,discovery_readers)
from induce_blind import bind,cap
STAGE=BASE/"blind"
D=BASE/"authors"/IP
LIMIT=dict(cap=4000,items=48)

def programs():
    train=training()
    runs=locked(TRAIN/"done.json")["runs"]
    all_programs={"prior":(SD,"trace")}
    for pair in train["pairs"]:
        assert runs[pair]==locked(TRAIN/pair/"runs.json")
        for side,receipt in runs[pair].items():
            loc=TRAIN/pair/side
            assert receipt["input"]==sha(loc/"input.json")==train["inputs"][side]
            assert receipt["program"]==sha(loc/"program.json") and receipt["host"]==sha(loc/"host.jsonl")
            assert model_check(loc,None)==receipt["thread"]
            all_programs[pair+"-"+side]=(TRAIN/pair,side)
    assert sha(SD/"trace/program.json")==locked(SD/"programs.json")["trace"]["program"]
    return all_programs

def inputs():
    plan=spec()
    c=plan["cases"][IP]
    assert sha(Path(c["file"]))==c["sha"]
    a=read_json(D/"done.json")
    assert a["thread"]==model_check(D/"A","project_files") and a["submission"]==sha(D/"A/submission.json")
    assert a["shelf"]==sha(D/"shelf.json") and a["stock"][c["ref"]]==c["points"][0]["body_hash"]
    assert a["release"]==dict(id=c["uid"],removed=True,returncode=0) and not (ROOT/".local/r"/c["uid"]).exists()
    s=read_json(D/"shelf.json")
    active=locked(BASE/"oracle.json")
    assert active["index"]==sha(BASE/"definitions/index.json")
    assert active["digests"][0]==active["digests"][1] and active["source"]==sha(BASE/"probe-one/reference.c")
    return c,s,read_json(BASE/"definitions/index.json"),active

def index(table):
    names={"r"+str(i):k for i,k in enumerate(sorted(table,key=digest))}
    catalog=json.dumps([dict(id=i,symbol=k,file=table[k]["file"],text=table[k]["quote"]) for i,k in names.items()],ensure_ascii=False)
    return names,catalog

def propose(task,body,table,names,catalog):
    roots=set(cf.TOKEN.findall(cf.MASK.sub(" ",body))) & table.keys()
    closure=sorted(set().union(*(cf.deps([k],table) for k in roots)))
    selectors={"stock":[],"all_direct":closure}
    timings={}
    sys.path.insert(0,str(HOME/"v8"))
    for name,(folder,side) in programs().items():
        start=perf_counter()
        try:
            with patch.object(older,"HOME",folder):
                offered,info=older.js(side,task,body,catalog)
            if not all(k in names for k in offered):
                raise ValueError("Unknown id")
            selectors[name]=[names[k] for k in offered]
            timings[name]=info
        except Exception as exc:
            # No silent credit for invalid proposals or retries after looking at holdout.
            timings[name]=dict(invalid=type(exc).__name__,error=str(exc)[:250],ms=elapsed(start))
    return {name:cap(values,table,LIMIT) for name,values in selectors.items()},timings

def prepare():
    assert not STAGE.exists()
    c,s,table,oracle=inputs()
    programs()
    assert not ids(s)[SYMBOL].get("macro_definitions")
    body=ids(s)[SYMBOL]["proposal"]["quote"]
    names,catalog=index(table)
    a=read_json(D/"A.json")
    cfg={k:a[k] for k in ("peripherals","source","code_pins","project")}
    seed=secrets.token_hex(6)
    design=dict(seed=seed,training=sha(TRAIN/"done.json"),oracle=sha(BASE/"oracle.json"),
        script=sha(Path(__file__)),host=sha(Path(qs.__file__)),backend=sha(Path(discovery_readers.__file__)),
        tasks={},cfg=cfg,limit=LIMIT,jobs={},catalog_size=len(table))
    shelves={}
    todo=[]
    for key,task in QUESTIONS.items():
        opts,costs=propose(task,body,table,names,catalog)
        arms={}
        alias={}
        for name,(symbols,n) in opts.items():
            view=deepcopy(s)
            view["task"]=task
            card=ids(view)[SYMBOL]
            bind(card,table,symbols,cfg,c["node"])
            for item in card.get("macro_definitions",[]):
                item["build"]=CHIP+", USE_RTOS=0"
            fp=digest(view)
            alias.setdefault(fp,[]).append(name)
            shelves[fp]=view
            arms[name]=dict(fp=fp,chars=n,selected=symbols)
        todo.extend((key,j,v) for j,v in alias.items())
        design["tasks"][key]=dict(actions=arms,generation=costs)
    Random(seed).shuffle(todo)
    STAGE.mkdir()
    for key,fp,methods in todo+todo[::-1]:
        tag=secrets.token_hex(7)
        save(STAGE/(tag+".shelf"),shelves[fp])
        design["jobs"][tag]=dict(key=key,fp=fp,methods=methods)
    lock(STAGE/"plan.json",design)
    print("frozen",len(design["jobs"]),"readers",flush=True)
    for k,x in design["tasks"].items():
        print(k,{a:len(j["selected"]) for a,j in x["actions"].items()},
               {n:r for n,r in x["generation"].items() if "invalid" in r},flush=True)

def checked():
    g=locked(STAGE/"plan.json")
    assert g["script"]==sha(Path(__file__)) and g["host"]==sha(Path(qs.__file__)) and g["backend"]==sha(Path(discovery_readers.__file__))
    assert g["training"]==sha(TRAIN/"done.json") and g["oracle"]==sha(BASE/"oracle.json")
    return g

def run(tag):
    g=checked()
    j=g["jobs"][tag]
    f=STAGE/(tag+".shelf")
    assert digest(read_json(f))==j["fp"] and read_json(f)["task"]==QUESTIONS[j["key"]]
    folder=STAGE/tag
    row=read_one(folder,f,g["cfg"])
    lock(folder/"attempt.json",row)

if __name__=="__main__":
    if len(sys.argv)==1:
        prepare()
        execute(STAGE,Path(__file__).resolve(),checked()["jobs"])
    else:
        run(sys.argv[1])
