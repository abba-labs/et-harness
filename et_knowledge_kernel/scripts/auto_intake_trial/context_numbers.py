"""Post-hoc numerical representation check. No editing the learned rules or retraining on findings."""
from context_forward import (NEW,LAB,spec,sha,digest,lock,locked,save,read_json,MODEL,CHIP,elapsed,Path,Random,sys,
    inputs,ids,SYMBOL,SD,validate,deepcopy,perf_counter,qs,model_check,code,choose,compatible,execute,
    read_one,old,index,cap,bind,LIMIT,grade)
import secrets
from cycle_audit import verify_source
DEST=LAB/"numeric"
FORM="STM32F469 DSI，CLTCR 在调用前的旧值为 {}。请按本版 HAL_DSI_ConfigPhyTimer 写出独立 Python 函数 fixed(before, up, down)，返回最后写入 CLTCR 的完整 uint32。before 是这次调用前的原始值，up 和 down 是时钟通道两个方向的合法时间整数。已成功获取锁。"
SPELLINGS=["0","0x00000000","32768","0x8000","4294967295","0xFFFFFFFF"]
LIVE=["0x00000000","4294967295","0xFFFFFFFF"]

def prepare():
    assert not DEST.exists()
    p=spec()
    c,s,table,oracle=inputs()
    assert compatible(p,c,s,oracle)
    sys.path.insert(0,str(LAB/"v8"))
    cfg=deepcopy(validate()[0]["cfg"])
    names,catalog=index(table)
    body=ids(s)[SYMBOL]["proposal"]["quote"]
    jobs=[]
    packets={}
    g=dict(script=sha(Path(__file__)),cfg=cfg,program=digest(code("rethink")),variants={},jobs={},
        note="Two equal nonzero values in different formats. This check was designed after inspecting a generated regex. No new policy training. Floor is a post-hoc comparator turning only an opted-in route into the previously verified common package.")
    for token in SPELLINGS:
        task=FORM.format(token)
        meta=dict(task=task,value=int(token,0),decisions={})
        for side in ("revision","rethink","masked"):
            meta["decisions"][side]=choose(side,task,p["winners"])
        g["variants"][token]=meta
        if token not in LIVE:continue
        found,info=old.js("trace",task,body,catalog)
        prior,_=cap([names[j] for j in found],table,LIMIT)
        meta.update(actions={},prior_generation=info)
        options=dict(prior=prior,common=p["shared"])
        for side,choice in meta["decisions"].items():
            options[side]=p["winners"][choice["id"]]["symbols"] if choice["id"] else prior
        options["floor"]=p["shared"] if meta["decisions"]["rethink"]["id"] else prior
        grouped={}
        for method,defs in options.items():
            view=deepcopy(s)
            view["task"]=task
            card=ids(view)[SYMBOL]
            bind(card,table,defs,cfg,c["node"])
            for x in card.get("macro_definitions",[]):
                x["build"]=CHIP+", USE_RTOS=0"
            fp=digest(view)
            grouped.setdefault(fp,[]).append(method)
            meta["actions"][method]=dict(fp=fp,selected=defs)
            packets[fp]=view
        jobs.extend(dict(key=token,fp=fp,methods=methods) for fp,methods in grouped.items())
    DEST.mkdir()
    Random(p["seed"]+"numbers").shuffle(jobs)
    for j in jobs:
        tag=secrets.token_hex(7)
        save(DEST/(tag+".shelf"),packets[j["fp"]])
        g["jobs"][tag]=j
    lock(DEST/"plan.json",g)
    print(len(jobs),"additional sessions",flush=True)

def plan():
    g=locked(DEST/"plan.json")
    assert g["script"]==sha(Path(__file__)) and g["program"]==digest(code("rethink"))
    return g

def launch(tag):
    g=plan()
    path=DEST/(tag+".shelf")
    assert digest(read_json(path))==g["jobs"][tag]["fp"]
    lock(DEST/tag/"attempt.json",read_one(DEST/tag,path,g["cfg"]))

def audit():
    g=plan()
    status=locked(DEST/"status.json")
    assert set(g["jobs"])==set(status["codes"]) and not any(status["codes"].values())
    c,s,table,oracle=inputs()
    all_rows=locked(LAB/"oracle.json")["rows"]["snapshot"]
    data={}
    for tag,j in g["jobs"].items():
        task=g["variants"][j["key"]]
        view=read_json(DEST/(tag+".shelf"))
        assert digest(view)==j["fp"] and view["task"]==task["task"]
        temp=deepcopy(view)
        temp["task"]=s["task"]
        defs=ids(temp)[SYMBOL].pop("macro_definitions",[])
        assert temp==s and all(x["build"]==CHIP+", USE_RTOS=0" for x in defs)
        names=[x["symbol"] for x in defs]
        verify_source({n:table[n] for n in names})
        assert all(task["actions"][method]["selected"]==names for method in j["methods"])
        v=[r for r in all_rows if r[0][0]==task["value"]]
        assert len(v)==128
        r=grade(DEST,tag,view,c["ref"],table,"fixed",v)
        use=read_json(DEST/tag/"reader/metrics.json")["token_usage"]
        assert len(use)==1 and r["sent"]["symbols"]==names and r["sent"]["target_seen"]
        r.update(j,count=len(names),usage=use[0],ok=r["correct"] and r["cited"] and r["status"]=="answered")
        data[tag]=r
    return dict(plan={k:v for k,v in g.items() if k!="cfg"},rows=data,status=status)
if __name__=="__main__":
    if len(sys.argv)==1:
        prepare()
        execute(DEST,Path(__file__).resolve(),plan()["jobs"])
    else:
        launch(sys.argv[1])
