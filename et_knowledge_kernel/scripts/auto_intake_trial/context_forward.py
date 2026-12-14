"""Fresh readers after the discovery and original holdout have both finished."""
from context_transfer import NEW,check,LAB,features,structural
from context_experiment import (spec,sha,digest,lock,locked,save,read_json,MODEL,CHIP,elapsed,Path,Random,sys,
       inputs,ids,SYMBOL,SD,validate,deepcopy,perf_counter,qs,model_check)
from context_readers import (code,choose,compatible,execute,read_one,old,index,cap,bind,LIMIT)
from utility_outcomes import grade

def seal():
    p=spec()
    exp=check()
    c,stock,table,oracle=inputs()
    assert compatible(p,c,stock,oracle)
    config=deepcopy(validate()[0]["cfg"])
    sys.path.insert(0,str(LAB/"v8"))
    names,catalog=index(table)
    body=ids(stock)[SYMBOL]["proposal"]["quote"]
    plan=dict(code=sha(Path(__file__)),cfg=config,programs={s:digest(code(s)) for s in ["revision","rethink","masked"]},jobs={},cases={})
    random=Random(p["seed"]+"additional")
    packages={}
    jobs=[]
    for k,(kind,fn,task) in exp["examples"].items():
        assert qs.named_nodes(task,config["peripherals"])==[c["node"]]
        found,cost=old.js("trace",task,body,catalog)
        prior,_=cap([names[x] for x in found],table,LIMIT)
        actions=dict(prior=prior,common=p["shared"])
        choice={m:choose(m,task,p["winners"]) for m in plan["programs"]}
        for m,decision in choice.items():
            actions[m]=p["winners"][decision["id"]]["symbols"] if decision["id"] else prior
        t=perf_counter()
        structural_choice=structural(body,task)
        actions["overlap"]=actions[structural_choice]
        meta=dict(info=choice,structure=structural_choice,structure_ms=elapsed(t),features=features(body,task),prior_generation=cost,actions={})
        by_packet={}
        for method,attached in actions.items():
            view=deepcopy(stock)
            view["task"]=task
            card=ids(view)[SYMBOL]
            bind(card,table,attached,config,c["node"])
            for item in card.get("macro_definitions",[]):
                item["build"]=CHIP+", USE_RTOS=0"
            fp=digest(view)
            meta["actions"][method]=dict(fp=fp,selected=attached)
            packages[fp]=view
            by_packet.setdefault(fp,[]).append(method)
        jobs.extend(dict(key=k,fp=fp,methods=methods) for fp,methods in by_packet.items())
        plan["cases"][k]=meta
        print(k,structural_choice,{m:len(vals) for m,vals in actions.items()},flush=True)
    random.shuffle(jobs)
    import secrets
    for j in jobs:
        tag=secrets.token_hex(7)
        save(NEW/(tag+".shelf"),packages[j["fp"]])
        plan["jobs"][tag]=j
    lock(NEW/"plan.json",plan)

def verified():
    check()
    g=locked(NEW/"plan.json")
    assert g["code"]==sha(Path(__file__))
    assert all(digest(code(m))==v for m,v in g["programs"].items())
    return g

def worker(tag):
    p=verified()
    j=p["jobs"][tag]
    shelf=NEW/(tag+".shelf")
    assert digest(read_json(shelf))==j["fp"] and read_json(shelf)["task"]==check()["examples"][j["key"]][2]
    result=read_one(NEW/tag,shelf,p["cfg"])
    lock(NEW/tag/"attempt.json",result)

def audit():
    p=verified()
    exp=check()
    c,s,table,_=inputs()
    ref=locked(LAB/"oracle.json")
    status=locked(NEW/"status.json")
    assert set(p["jobs"])==set(status["codes"]) and not any(status["codes"].values())
    rows={}
    for tag,j in p["jobs"].items():
        spec_type,fn,q=exp["examples"][j["key"]]
        shelf=read_json(NEW/(tag+".shelf"))
        assert digest(shelf)==j["fp"] and shelf["task"]==q
        raw=deepcopy(shelf)
        raw["task"]=s["task"]
        defs=ids(raw)[SYMBOL].pop("macro_definitions",[])
        assert raw==s and all(x["build"]==CHIP+", USE_RTOS=0" for x in defs)
        u=grade(NEW,tag,shelf,c["ref"],table,fn,ref["rows"][spec_type])
        used=[x["symbol"] for x in defs]
        assert used==u["sent"]["symbols"] and u["sent"]["target_seen"]
        assert all(p["cases"][j["key"]]["actions"][m]["selected"]==used for m in j["methods"])
        usage=read_json(NEW/tag/"reader/metrics.json")["token_usage"]
        assert len(usage)==1
        u.update(j,count=len(defs),usage=usage[0],ok=u["correct"] and u["cited"] and u["status"]=="answered")
        rows[tag]=u
    return dict(rows=rows,plan={k:v for k,v in p.items() if k!="cfg"},status=status)
if __name__=="__main__":
    if len(sys.argv)==1:
        seal()
        execute(NEW,Path(__file__).resolve(),verified()["jobs"])
    else:
        worker(sys.argv[1])
