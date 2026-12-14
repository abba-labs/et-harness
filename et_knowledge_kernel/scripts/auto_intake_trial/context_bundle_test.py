"""Prospective follow-up to compare function-level experience with question-level routing."""
from context_bundle import BOX,TEXT,contract,examples
from context_numbers import (LAB,inputs,ids,SYMBOL,CHIP,Random,secrets,qs,Path,sys,lock,locked,read_json,
      save,sha,digest,deepcopy,spec,compatible,choose,old,index,cap,LIMIT,bind,validate,read_one,execute,grade,code,verify_source)
from context_experiment import model_check,elapsed,perf_counter
D=BOX/"blind"

def seal():
    assert not D.exists()
    p=contract()
    c,s,table,o=inputs()
    assert compatible(spec(),c,s,o)
    sys.path.insert(0,str(LAB/"v8"))
    names,cat=index(table)
    cfg=deepcopy(validate()[0]["cfg"])
    body=ids(s)[SYMBOL]["proposal"]["quote"]
    static={"direct":p["all_direct"],"mined":p["shadow_trace"][-1]["after"]}
    actors={}
    for role in p["inputs"]:
        d=BOX/role
        r=locked(d/"receipt.json")
        assert r["thread"]==model_check(d,None) and sha(d/"host.jsonl")==r["host"]
        assert sha(d/"proposal.json")==r["response"] and sha(d/"input.json")==p["inputs"][role]
        static[role]=r["packet"]
        actors[role]=dict(r,proposal=read_json(d/"proposal.json"))
    g=dict(cfg=cfg,protocol=sha(BOX/"protocol.json"),code=sha(Path(__file__)),actors=actors,groups={},jobs={})
    jobs=[]
    all_views={}
    for k,(_,_,q) in p["examples"].items():
        values,timing=old.js("trace",q,body,cat)
        baseline,_=cap([names[x] for x in values],table,LIMIT)
        opts=dict(static,prior=baseline)
        group=dict(actions={},timing=timing)
        deliveries={}
        for method,symbols in opts.items():
            t=perf_counter()
            assert cap(symbols,table,LIMIT)[0]==symbols
            view=deepcopy(s)
            view["task"]=q
            bind(ids(view)[SYMBOL],table,symbols,cfg,c["node"])
            for item in ids(view)[SYMBOL].get("macro_definitions",[]):
                item["build"]=CHIP+", USE_RTOS=0"
            fp=digest(view)
            group["actions"][method]=dict(fp=fp,selected=symbols,bind_ms=elapsed(t))
            deliveries.setdefault(fp,[]).append(method)
            all_views[fp]=view
        jobs.extend(dict(key=k,fp=f,methods=v) for f,v in deliveries.items())
        g["groups"][k]=group
    D.mkdir()
    Random(p["seed"]).shuffle(jobs)
    for j in jobs:
        tag=secrets.token_hex(7)
        save(D/(tag+".shelf"),all_views[j["fp"]])
        g["jobs"][tag]=j
    lock(D/"plan.json",g)
    print("distinct",len(jobs),flush=True)
def plan():
    g=locked(D/"plan.json")
    assert g["code"]==sha(Path(__file__)) and g["protocol"]==sha(BOX/"protocol.json")
    return g
def audit():
    p=contract()
    g=plan()
    s=locked(D/"status.json")
    assert set(g["jobs"])==set(s["codes"]) and not any(s["codes"].values())
    c,stock,table,o=inputs()
    ref=locked(LAB/"oracle.json")["rows"]
    data,full,steps=examples()
    assert data==read_json(BOX/"feedback/input.json") and full==p["all_direct"] and steps==p["shadow_trace"]
    for x in data["cases"]:del x["trials"]
    assert data==read_json(BOX/"no_results/input.json")
    rows={}
    for tag,j in g["jobs"].items():
        key=j["key"]
        kind,fn,q=p["examples"][key]
        view=read_json(D/(tag+".shelf"))
        assert digest(view)==j["fp"] and view["task"]==q
        raw=deepcopy(view)
        raw["task"]=stock["task"]
        defs=ids(raw)[SYMBOL].pop("macro_definitions",[])
        assert stock==raw and all(m["build"]==CHIP+", USE_RTOS=0" for m in defs)
        names=[m["symbol"] for m in defs]
        verify_source({k:table[k] for k in names})
        assert all(g["groups"][key]["actions"][m]["selected"]==names for m in j["methods"])
        r=grade(D,tag,view,c["ref"],table,fn,ref[kind])
        usage=read_json(D/tag/"reader/metrics.json")["token_usage"]
        assert len(usage)==1 and r["sent"]["target_seen"] and r["sent"]["symbols"]==names
        r.update(j,count=len(names),usage=usage[0],ok=r["correct"] and r["cited"] and r["status"]=="answered")
        rows[tag]=r
    return dict(plan={k:v for k,v in g.items() if k!="cfg"},rows=rows,status=s,training=p,prompt=TEXT,
                training_samples=read_json(BOX/"feedback/input.json")["cases"])
if __name__=="__main__":
    if len(sys.argv)==1:
        seal()
        execute(D,Path(__file__).resolve(),plan()["jobs"])
    else:
        tag=sys.argv[1]
        g=plan()
        path=D/(tag+".shelf")
        assert digest(read_json(path))==g["jobs"][tag]["fp"]
        lock(D/tag/"attempt.json",read_one(D/tag,path,g["cfg"]))
