"""An isolated prefetch experiment: never alter the task, catalog, supplement, node, or tool permissions."""
from pathlib import Path
from time import perf_counter
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from random import Random
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json,re,sys,secrets,subprocess
from transfer_failure import ROOT,LAB,IPS,OUT,lock,locked,read_json,save,sha,digest,elapsed
from transfer_learn import EXP,SD,spec,variants,qs
from transfer_readers import checked,RUN,model_check,answer,discovery_readers

TEST=EXP/"validation"

def adapt(method,text,target,catalog):
    if not target or target[2]!="explicit" or len(target[1])<=500 or method=="original":
        return target
    if method=="prefix":
        return (target[0],text[:500].strip(),target[2])
    sys.path.insert(0,str(LAB/"v8"))
    from py_mini_racer import MiniRacer
    meta=locked(EXP/"programs.json")[method]
    d=EXP/method
    assert meta["program"]==sha(d/"program.json") and meta["input"]==sha(d/"input.json")
    src=read_json(d/"program.json")["source"]
    assert len(src)<16000 and not re.search(r"\b(?:Function|eval|require|constructor|prototype|globalThis|random|Date)\b|\bimport\s*(?:\(|\{)",src)
    ctx=MiniRacer()
    try:
        ctx.set_hard_memory_limit(48*1024*1024)
        ctx.eval('"use strict";\n'+src,timeout_sec=1)
        query=ctx.eval("select.apply(null,"+json.dumps([text,target[0],catalog[target[0]]])+")",timeout_sec=1)
    finally:
        ctx.close()
    if not isinstance(query,str) or not 0<len(query.strip())<=500:
        return None
    return target[0],query.strip(),target[2]

def route(method,text,catalog):
    return adapt(method,text,qs.prefetch_target(text,qs.named_nodes(text,catalog),None,[]),catalog)

class Frozen:
    def __init__(self,shelf):
        self.shelf=shelf
    def ask(self,op,**params):
        if op=="lookup":
            return deepcopy(self.shelf["lookup"]) if params["clues"]==self.shelf["task"] else []
        assert op=="current" and params==dict(node=self.shelf["node"],limit=64)
        return deepcopy(self.shelf["current"])

def simulate(method,task,stock,cfg):
    start=perf_counter()
    t=route(method,task,cfg["peripherals"])
    cost=elapsed(start)
    records={}
    scope=None
    if t and len(t[1])<=500:
        with TemporaryDirectory(dir=EXP) as d:
            result=qs.search(cfg,Frozen(stock),t[0],t[1],Path(d),t[2])
        records,scope=result["records"],result["source_scope"]
    return dict(query=t[1] if t and scope is not None else None,origin=t[2] if t else None,
                ids=[x["ref"].split("/")[-1] for x in records.values()],
                payload=digest([records,scope,t[2] if t else None]),ms=cost)

def sources():
    p,plan,_=checked()
    ip=IPS[1]
    g=plan["groups"][ip]
    current=read_json(RUN/ip/"base.shelf")
    assert digest(current)==g["base"]
    yield "current",current,g["cfg"],p["cases"][ip]["symbol"]
    a=locked(SD/"blind/assignment.json")
    group=a["groups"]["raw"]
    fp=group["actions"]["trace"]["shelf"]
    tag=next(k for k,v in group["arms"].items() if v==fp)
    prev=read_json(SD/"blind/raw"/(tag+".shelf"))
    assert digest(prev)==fp
    yield "archive",prev,a["cfg"],"HAL_SD_GetCardCSD"

def seal():
    assert not TEST.exists()
    p=spec()
    base,cat,held=variants()
    assert held==p["transfer"]
    (_,stock,cfg,symbol),(_,sd,scfg,sym2)=sources()
    methods=["original","prefix","control","feedback"]
    seed=secrets.token_hex(9)
    rng=Random(seed)
    design=dict(code=sha(Path(__file__)),seed=seed,programs=sha(EXP/"programs.json"),groups={},checks=[],
                host=sha(Path(qs.__file__)),description="Same question, same records and scope share one pair. FMPSMBUS reuses the three original long prompt answers per arm. For SD, two readers per unique initial context for each real-code placement. Not a novel IP.")
    for n in (499,500,501,600,691):
        for second in (False,True):
            head=base["clean"]+("\nFMPI2C\n" if second else "\n\n")
            q=head+"a"*(n-len(head))
            assert len(q)==n
            r=simulate("original",q,stock,cfg)
            assert (symbol in r["ids"])==(n<=500)
            design["checks"].append(dict(length=n,other=second,return_ids=r["ids"]))
    for kind in methods:
        for s in (base["clean"],base["prior"],base["observed"]):
            nodes={**cat,"stm32f4.fmpi2c":"FMPI2C"}
            if len(qs.named_nodes(s,nodes))>1:
                assert route(kind,s,nodes) is None
        assert route(kind,base["clean"],cat)==route("original",base["clean"],cat)
        assert route(kind,"无硬件标识"*110,cat) is None
    for key,task in {**{k:base[k] for k in ("prior","observed")},**held}.items():
        is_sd=key in held
        view=deepcopy(sd if is_sd else stock)
        view["task"]=task
        config=scfg if is_sd else cfg
        d=TEST/key
        d.mkdir(parents=True)
        save(d/"stock.json",view)
        opts={m:simulate(m,task,view,config) for m in methods}
        by_payload={}
        # Prefer running the generated adapter for equal payloads, and retain all individual query traces.
        for m in reversed(methods):
            by_payload.setdefault(opts[m]["payload"],[]).append(m)
        group=dict(task=task,shelf=digest(view),methods=opts,cfg=config,symbol=sym2 if is_sd else symbol,arms={})
        if not is_sd:
            original=opts["original"]["payload"]
            assert by_payload[original]==["original"]
            del by_payload[original]
        names=list(by_payload.values())
        rng.shuffle(names)
        for vals in names+names[::-1]:
            group["arms"][secrets.token_hex(7)]=vals
        design["groups"][key]=group
        print(key,len(group["arms"]),[(m,e["ids"]) for m,e in opts.items()],flush=True)
    lock(TEST/"plan.json",design)

def verified():
    spec()
    a=locked(TEST/"plan.json")
    assert a["programs"]==sha(EXP/"programs.json") and a["code"]==sha(Path(__file__)) and a["host"]==sha(Path(qs.__file__))
    return a

def worker(key):
    d=TEST/key
    g=verified()["groups"][key]
    shelf=d/"stock.json"
    assert digest(read_json(shelf))==g["shelf"]
    old=qs.prefetch_target
    start=perf_counter()
    rows={}
    for tag,methods in g["arms"].items():
        folder=d/tag
        (folder/"empty").mkdir(parents=True)
        cfg=dict(g["cfg"],workspace=str(folder/"empty"),kernel=[sys.executable,"-B",str(Path(discovery_readers.__file__).resolve()),"--serve",str(shelf)])
        def choose(text,nodes,active,past):
            return adapt(methods[0],text,old(text,nodes,active,past),cfg["peripherals"])
        with patch.object(qs,"prefetch_target",choose):
            result=answer(folder,cfg,g["task"],"reader")
        box=folder/"reader"
        first=read_json(box/"context.json")
        assert digest([first["records"],first["source_scope"],first["records_selected_by"]])==g["methods"][methods[0]]["payload"]
        rows[tag]=dict(thread=model_check(box,"project_knowledge"),**result)
        save(d/"answers.json",rows)
    lock(d/"done.json",dict(ms=elapsed(start),answers=sha(d/"answers.json")))

def run():
    seal()
    def spawn(key):
        with (TEST/key/"worker.log").open("wb") as f:
            proc=subprocess.run([sys.executable,"-B","-X","utf8",__file__,key],stdout=f,stderr=subprocess.STDOUT,cwd=ROOT)
        print(key,proc.returncode,flush=True)
        return proc.returncode
    names=["tail","head","prior","observed"]
    start=perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=dict(zip(names,pool.map(spawn,names)))
    lock(TEST/"status.json",dict(ms=elapsed(start),codes=codes))
    assert not any(codes.values())

if __name__=="__main__":
    if len(sys.argv)==1:
        run()
    else:
        worker(sys.argv[1])
