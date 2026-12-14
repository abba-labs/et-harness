"""Run identical questions on isolated copies of the same stock. Deduplicate identical evidence."""
from context_experiment import (LAB,OUT,Path,TRIAL,QUESTIONS,CHIP,SD,validate,lock,locked,read_json,save,qs,
     scope,MODEL,inputs,ids,SYMBOL,spec,sha,digest,elapsed,perf_counter,deepcopy,Random,secrets,sys,
     model_check,patch,json,re)
from utility_forward import index,cap,bind,LIMIT
from utility_trial import read_one,execute
import induce_blind as old

def code(side):
    d=LAB/side
    r=locked(d/"receipt.json")
    assert sha(d/"program.json")==r["program"] and sha(d/"input.json")==r["input"]
    assert r["thread"]==model_check(d,None) and sha(d/"host.jsonl")==r["host"]
    return read_json(d/"program.json")["source"]

def choose(side,text,available):
    src=code(side)
    assert len(src)<22000 and not re.search(r"\b(?:Function|eval|require|import|prototype|constructor|globalThis|Date|random)\b",src)
    from py_mini_racer import MiniRacer
    t=perf_counter()
    ctx=MiniRacer()
    try:
        ctx.set_hard_memory_limit(48*1024*1024)
        ctx.eval('"use strict";\n'+src,timeout_sec=1)
        t1=perf_counter()
        arg=json.dumps(text)
        result=ctx.eval("select("+arg+")",timeout_sec=1)
        cpu=elapsed(t1)
    finally:
        ctx.close()
    assert result==None or (type(result) is str and result in available)
    return dict(id=result,ms=elapsed(t),engine_ms=cpu)

def compatible(p,c,s,oracle):
    return p["context"]==[digest(s),c["sha"],oracle["index"],CHIP,MODEL,sha(Path(qs.__file__))]

def seal(wave):
    dest=LAB/wave
    assert not dest.exists() and wave in ("discovery","holdout")
    p=spec()
    sys.path.insert(0,str(LAB/"v8"))
    c,s,table,oracle=inputs()
    assert compatible(p,c,s,oracle)
    assert not compatible(p,c,dict(s,task="changed"),oracle) and not compatible(p,c,s,dict(oracle,index="changed"))
    old_plan,memory=validate()
    cfg=deepcopy(old_plan["cfg"])
    names,catalog=index(table)
    variants=["initial"]
    if wave=="holdout":
        assert locked(LAB/"revision/input-proof.json")["study"]==sha(LAB/"discovery/report.json")
        variants+=["revision"]
    script={side:sha(LAB/side/"program.json") for side in variants}
    plan=dict(wave=wave,code=sha(Path(__file__)),policy=script,items={},jobs={},cfg=cfg,protocol=sha(LAB/"protocol.json"),
              oracle=sha(LAB/"oracle.json"),seed=p["seed"]+wave)
    packages={}
    candidates=[]
    body=ids(s)[SYMBOL]["proposal"]["quote"]
    for key,item in p["tasks"].items():
        if wave!=item["wave"]:continue
        q=item["task"]
        assert scope(c,s,oracle,q) not in memory["records"]
        values,info=old.js("trace",q,body,catalog)
        assert all(v in names for v in values)
        baseline,n=cap([names[v] for v in values],table,LIMIT)
        choices=dict(prior=baseline,common=p["shared"])
        if item["pair"]:
            choices["bare"]=[]
        details={}
        for method in variants:
            record=choose(method,q,p["winners"])
            details[method]=record
            choices[method]=p["winners"][record["id"]]["symbols"] if record["id"] else baseline
        actions={}
        by_packet={}
        for method,symbols in choices.items():
            view=deepcopy(s)
            view["task"]=q
            card=ids(view)[SYMBOL]
            assert not card.get("macro_definitions")
            bind(card,table,symbols,cfg,c["node"])
            for macro in card.get("macro_definitions",[]):
                macro["build"]=CHIP+", USE_RTOS=0"
            fp=digest(view)
            packages[fp]=view
            by_packet.setdefault(fp,[]).append(method)
            actions[method]=dict(fp=fp,selected=symbols,chars=sum(len(table[name]["quote"]) for name in symbols))
        plan["items"][key]=dict(choices=details,methods=actions,prior_generation=info)
        for fp,methods in by_packet.items():
            candidates.append(dict(key=key,fp=fp,methods=methods))
    Random(plan["seed"]).shuffle(candidates)
    dest.mkdir()
    for candidate in candidates:
        tag=secrets.token_hex(7)
        plan["jobs"][tag]=candidate
        save(dest/(tag+".shelf"),packages[candidate["fp"]])
    lock(dest/"plan.json",plan)
    print(wave,"distinct sessions",len(candidates),flush=True)
    for key,v in plan["items"].items():
        print(key,{k:len(x["selected"]) for k,x in v["methods"].items()},flush=True)

def verify(wave):
    p=spec()
    plan=locked(LAB/wave/"plan.json")
    assert plan["code"]==sha(Path(__file__)) and plan["protocol"]==sha(LAB/"protocol.json")
    assert plan["oracle"]==sha(LAB/"oracle.json")
    assert all(sha(LAB/v/"program.json")==h for v,h in plan["policy"].items())
    return plan

def worker(tag):
    wave,=[a for a in ["discovery","holdout"] if (LAB/a/(tag+".shelf")).is_file()]
    d=LAB/wave
    plan=verify(wave)
    info=plan["jobs"][tag]
    f=d/(tag+".shelf")
    assert digest(read_json(f))==info["fp"] and read_json(f)["task"]==spec()["tasks"][info["key"]]["task"]
    response=read_one(d/tag,f,plan["cfg"])
    lock(d/tag/"attempt.json",response)

if __name__=="__main__":
    mode=sys.argv[1]
    if mode in ("discovery","holdout"):
        seal(mode)
        execute(LAB/mode,Path(__file__).resolve(),verify(mode)["jobs"])
    else:
        worker(mode)
