"""Run the frozen programs on a fresh index. No model-written text can become evidence."""
from pathlib import Path
from copy import deepcopy
from time import perf_counter
from concurrent.futures import ThreadPoolExecutor
from random import Random
import sys, json, subprocess, secrets, re
from induce_program import HOME, ROOT, TASKS, validate, lock, locked, digest, sha, save, read_json, elapsed, model_check
from verified_reward_run import write_symbols, answer, discovery_readers
import cycle_features as f
from cycle_audit import verify_source

BLIND=HOME/"blind"
def programs():
    p=validate()
    zero=locked(HOME/"zero/done.json")
    assert zero["program"]==sha(HOME/"zero/program.json") and zero["input"]==sha(HOME/"zero/input.json")
    z=locked(HOME/"zero/control.json")
    assert z["generated"]==sha(HOME/"programs.json") and z["prompt"]==p["prompt"]
    return p

def js(side,task,body,catalog,blank=False):
    sys.path.insert(0,str(HOME/"v8"))
    from py_mini_racer import MiniRacer
    t=perf_counter()
    src=read_json(HOME/side/"program.json")["source"]
    cases=[] if blank else read_json(HOME/side/"input.json")["cases"]
    # Fresh engine with no Python callbacks, I/O, module loader, or shared state.
    assert len(src)<25000 and not re.search(r"\b(?:Function|require|eval|import|globalThis|Date|random|prototype|constructor)\b",src)
    args=json.dumps([cases,task,body],ensure_ascii=False)
    ctx=MiniRacer()
    try:
        ctx.set_hard_memory_limit(192*1024*1024)
        ctx.eval('"use strict";\n'+src,timeout_sec=2)
        ctx.eval("const args=JSON.parse("+json.dumps(args)+"), catalog=JSON.parse("+json.dumps(catalog)+");",timeout_sec=3)
        start=perf_counter()
        s=ctx.eval("JSON.stringify(select(args[0],args[1],args[2],catalog))",timeout_sec=10)
        execution=elapsed(start)
    finally:
        ctx.close()
    assert isinstance(s,str) and len(s)<128000
    ids=json.loads(s)
    assert isinstance(ids,list) and all(isinstance(x,str) for x in ids)
    return ids,dict(ms=elapsed(t),execution_ms=execution,source=sha(HOME/side/"program.json"),history=digest(cases))

def cap(ids,table,p):
    accepted=[]
    size=0
    for name in ids:
        assert name in table
        n=len(table[name]["quote"])
        if name in accepted or size+n>p["cap"]:
            continue
        accepted.append(name)
        size+=n
        if len(accepted)==p["items"]:
            break
    return sorted(accepted),size

def bind(card,table,selected,cfg,node):
    defs={k:table[k] for k in selected}
    verify_source(defs)
    for k,m in defs.items():
        owner=node+"/driver/"+m["file"]
        cfg["code_pins"][owner]=m["sha"]
        row={x:m[x] for x in ("symbol","file","quote","start","end")}
        row.update(source_ref="code:sha256:"+m["sha"]+"#"+owner+"/"+k,build="STM32F407xx, USE_RTOS=0")
        card.setdefault("macro_definitions",[]).append(row)

def seal():
    p=programs()
    case=p["cases"]["sd"]
    auth=HOME/"authors/sd"
    rec=read_json(auth/"done.json")
    assert rec["shelf"]==sha(auth/"shelf.json") and rec["stock"][case["ref"]]==case["points"][0]["body_hash"]
    assert rec["release"]==dict(removed=True,id=case["uid"],returncode=0)
    assert not (ROOT/".local/r"/case["uid"]).exists()
    base=read_json(auth/"shelf.json")
    card,=[c for c in base["current"]["proposals"] if c["source_ref"]==case["ref"]]
    assert not card.get("macro_definitions")
    body=card["proposal"]["quote"]
    assert digest(body)==case["points"][0]["body_hash"]
    # Explicit access to a single named driver is shared. Do not trim the four-card database.
    config=read_json(auth/"A.json")
    cfg={k:config[k] for k in ("peripherals","source","code_pins","project")}
    index=locked(HOME/"index.json")
    assert sha(HOME/"definitions/index.json")==index["defs"]
    table=read_json(HOME/"definitions/index.json")
    keys=sorted(table,key=digest)
    ids={"r"+str(i):k for i,k in enumerate(keys)}
    catalog=json.dumps([dict(id=j,symbol=k,file=table[k]["file"],text=table[k]["quote"]) for j,k in ids.items()],ensure_ascii=False)
    routine=set(f.TOKEN.findall(f.MASK.sub(" ",body))) & table.keys()
    all_direct=sorted(set().union(*(f.deps([k],table) for k in routine)))
    plan=dict(programs=sha(HOME/"programs.json"),zero=sha(HOME/"zero/done.json"),oracle=sha(HOME/"oracle.json"),
              runner=sha(Path(__file__)),stock=rec["shelf"],catalog=digest(catalog),count=len(table),groups={})
    seed=secrets.token_hex(10)
    plan["seed"]=seed
    rng=Random(seed)
    for key,q in TASKS.items():
        assert case["ref"].split("/")[-1] in q
        sides={"stock":[],"previous_write":write_symbols(body,q,table),"all_direct":all_direct}
        measurements={}
        for label in ["trace","masked","zero","trace_without_history"]:
            out,info=js(label.split("_")[0],q,body,catalog,label=="trace_without_history")
            assert all(j in ids for j in out)
            sides[label]=[ids[j] for j in out]
            measurements[label]=dict(info,ids=out)
        group=dict(runs=measurements,actions={},arms={})
        outputs={}
        for side,names in sides.items():
            selected,n=cap(names,table,p)
            view=deepcopy(base)
            view["task"]=q
            card,=[c for c in view["current"]["proposals"] if c["source_ref"]==case["ref"]]
            bind(card,table,selected,cfg,case["node"])
            fingerprint=digest(view)
            outputs[fingerprint]=view
            group["actions"][side]=dict(shelf=fingerprint,selected=selected,chars=n)
        order=list(outputs)
        rng.shuffle(order)
        folder=BLIND/key
        (folder/"empty").mkdir(parents=True)
        for fp in order+order[::-1]:
            tag=secrets.token_hex(7)
            save(folder/(tag+".shelf"),outputs[fp])
            group["arms"][tag]=fp
        plan["groups"][key]=group
        print(key,len(outputs),[(s,len(e["selected"]),e["chars"],e["shelf"][:5]) for s,e in group["actions"].items()],flush=True)
    plan["cfg"]=cfg
    lock(BLIND/"assignment.json",plan)

def verify():
    p=programs()
    a=locked(BLIND/"assignment.json")
    assert a["runner"]==sha(Path(__file__)) and a["programs"]==sha(HOME/"programs.json") and a["zero"]==sha(HOME/"zero/done.json")
    assert a["oracle"]==sha(HOME/"oracle.json") and locked(HOME/"oracle.json")["source"]==p["cases"]["sd"]["sha"]
    return p,a

def worker(key):
    p,a=verify()
    folder=BLIND/key
    t=perf_counter()
    results={}
    for tag,seal in a["groups"][key]["arms"].items():
        shelf=folder/(tag+".shelf")
        assert digest(read_json(shelf))==seal
        cfg=dict(a["cfg"],workspace=str(folder/"empty"),kernel=[sys.executable,"-B",str(Path(discovery_readers.__file__).resolve()),"--serve",str(shelf)])
        r=answer(folder,cfg,p["questions"][key],tag)
        assert digest(read_json(shelf))==seal
        results[tag]=dict(thread=model_check(folder/tag,"project_knowledge"),**r)
        save(folder/"answers.json",results)
    lock(folder/"done.json",dict(ms=elapsed(t),answers=sha(folder/"answers.json")))

def run():
    seal()
    def spawn(key):
        with (BLIND/key/"worker.log").open("wb") as log:
            ret=subprocess.run([sys.executable,"-B","-X","utf8",__file__,key],stdout=log,stderr=subprocess.STDOUT,cwd=ROOT)
        print(key,ret.returncode,flush=True)
        return ret.returncode
    t=perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=dict(zip(TASKS,pool.map(spawn,TASKS)))
    lock(BLIND/"status.json",dict(ms=elapsed(t),codes=codes))
    assert not any(codes.values())

if __name__=="__main__":
    if len(sys.argv)==1:
        run()
    else:
        worker(sys.argv[1])
