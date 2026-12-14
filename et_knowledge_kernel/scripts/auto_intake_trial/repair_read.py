"""Run independent blinded readers on the frozen project lookup path. Equal views share a single answer."""
from repair_source import LAB,spec,ROOT,sha,save,digest,read_json,lock,locked,elapsed,Path,sys,perf_counter,secrets
from utility_trial import read_one,execute,SD
from utility_forward import index
from utility_outcomes import grade
from induce_blind import cap,bind,programs,js
from cycle_audit import verify_source
from copy import deepcopy
from random import Random
from functools import lru_cache
import cycle_features as cf
import json
LIMIT=dict(items=48,cap=4000)
FNS={"lptim":"timer","spdifrx":"audio","cryp":"config","dcmi":"window"}
def card(stock,c):
    target,=[v for v in stock["current"]["proposals"] if v["source_ref"]==c["ref"]]
    return target
@lru_cache(None)
def inputs(ip):
    c=spec()["cases"][ip]
    path=LAB/"authors"/ip
    a=read_json(path/"done.json")
    assert sha(Path(c["file"]))==c["sha"] and sha(path/"shelf.json")==a["shelf"] and sha(path/"A/submission.json")==a["submission"]
    assert a["release"]==dict(id=c["uid"],returncode=0,removed=True) and not (ROOT/".local/r"/c["uid"]).exists()
    stock=read_json(path/"shelf.json")
    assert all(not v.get("macro_definitions") for v in stock["current"]["proposals"])
    body=card(stock,c)["proposal"]["quote"]
    assert digest(body)==c["points"][0]["body_hash"]==a["stock"][c["ref"]]
    d=LAB/"checks"/ip
    o=locked(d/"oracle.json")
    assert o["chip"]==c["chip"] and all(sha(Path(k))==v for k,v in o["headers"].items())
    assert sha(d/"definitions/index.json")==o["index"] and sha(d/"probe-one/reference.c")==o["source"]
    tab=read_json(d/"definitions/index.json")
    return c,stock,body,tab,o
def baseline(ip,q):
    c,s,body,table,o=inputs(ip)
    programs()
    sys.path.insert(0,str(LAB/"v8"))
    names,catalog=index(table)
    picks,t=js("trace",q,body,catalog)
    initial=cap([names[x] for x in picks],table,LIMIT)[0]
    t0=perf_counter()
    roots=set(cf.TOKEN.findall(cf.MASK.sub(" ",body))) & table.keys()
    all_direct=sorted(set().union(*(cf.deps([k],table) for k in roots)))
    direct=cap(all_direct,table,LIMIT)[0]
    return dict(prior=initial,direct=direct,stock=[]),dict(prior=t,direct_ms=elapsed(t0),direct_dropped=len(all_direct)-len(direct))
def view(ip,q,selected):
    c,s,body,table,o=inputs(ip)
    assert cap(selected,table,LIMIT)[0]==selected
    v=deepcopy(s)
    v["task"]=q
    src=read_json(LAB/"authors"/ip/"A.json")
    cfg={k:src[k] for k in ("peripherals","source","code_pins","project")}
    target=card(v,c)
    bind(target,table,selected,cfg,c["node"])
    for m in target.get("macro_definitions",[]):m["build"]=c["chip"]+", USE_RTOS=0"
    return v,cfg
def run_round(label,groups,copies=1):
    d=LAB/label
    d.mkdir()
    p=dict(plan=sha(LAB/"plan.json"),script=sha(Path(__file__)),groups=groups,jobs={},copies=copies)
    todo=[]
    for key,g in groups.items():
        same={}
        for method,sel in g["methods"].items():
            v,cfg=view(g["ip"],g["task"],sel)
            fp=digest(v)
            if fp not in same:
                same[fp]=dict(key=key,fp=fp,methods=[],cfg=cfg)
                save(d/(fp+".shelf"),v)
            same[fp]["methods"].append(method)
        for n in range(copies):
            todo.extend(dict(job,rep=n) for job in same.values())
    p["seed"]=secrets.token_hex(8)
    Random(p["seed"]).shuffle(todo)
    for job in todo:p["jobs"][secrets.token_hex(6)]=job
    lock(d/"plan.json",p)
    execute(d,Path(__file__).resolve(),p["jobs"])
    return finish(label)
def verify(label):
    d=LAB/label
    p=locked(d/"plan.json")
    status=locked(d/"status.json")
    assert p["script"]==sha(Path(__file__)) and p["plan"]==sha(LAB/"plan.json")
    assert set(p["jobs"])==set(status["codes"]) and not any(status["codes"].values())
    rows={}
    for tag,j in p["jobs"].items():
        g=p["groups"][j["key"]]
        ip=g["ip"]
        c,s,body,table,o=inputs(ip)
        v=read_json(d/(j["fp"]+".shelf"))
        for method in j["methods"]:
            expected,cfg=view(ip,g["task"],g["methods"][method])
            assert expected==v and cfg==j["cfg"] and digest(v)==j["fp"]
        r=grade(d,tag,v,c["ref"],table,g.get("fn",FNS[ip]),o["rows"])
        usage=read_json(d/tag/"reader/metrics.json")["token_usage"]
        assert len(usage)==1 and r["sent"]["symbols"]==g["methods"][j["methods"][0]]
        r.update(ip=ip,key=j["key"],methods=j["methods"],rep=j["rep"],usage=usage[0],ok=r["correct"] and r["cited"] and r["status"]=="answered")
        rows[tag]=r
    assert len({v["thread"] for v in rows.values()})==len(rows)
    return rows
def finish(label):
    rows=verify(label)
    lock(LAB/label/"report.json",rows)
    for r in rows.values():print(r["ip"],r["methods"],r["score"]["label"],r["status"],r["ok"],r["ms"],flush=True)
    return rows
def group(ip):
    q=spec()["cases"][ip]["question"]
    methods,t=baseline(ip,q)
    return dict(ip=ip,task=q,methods=methods,ms=t)
if __name__=="__main__":
    if len(sys.argv)==1:
        run_round("discovery",{ip:group(ip) for ip in spec()["train"]})
    else:
        tag=sys.argv[1]
        match,=[u.parent for u in LAB.glob("*/"+tag+".log")]
        p=locked(match/"plan.json")
        assert sha(Path(__file__))==p["script"]
        j=p["jobs"][tag]
        path=match/(j["fp"]+".shelf")
        assert digest(read_json(path))==j["fp"]
        lock(match/tag/"attempt.json",read_one(match/tag,path,j["cfg"]))
