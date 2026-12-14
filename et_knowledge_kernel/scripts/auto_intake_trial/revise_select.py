"""Replay old tasks only. Use one locked selection rule on both independent pools."""
from time import perf_counter
from pathlib import Path
import sys, json, re
from induce_blind import cap
from induce_program import RAW,OLD as CALC
from revise_trial import LAB,PREV,OLD,lock,locked,sha,digest,read_json,programs,elapsed,SIDES
from revise_reference import definitions

def pack(table):
    ids={"r"+str(i):n for i,n in enumerate(sorted(table,key=digest))}
    index=json.dumps([dict(id=i,symbol=n,file=table[n]["file"],text=table[n]["quote"]) for i,n in ids.items()],ensure_ascii=False)
    return ids,index

def source(label):
    if label=="parent":
        return read_json(LAB/"control0/input.json")["parent"]
    return read_json(LAB/label/"program.json")["source"]

def execute(label,task,body,table,catalog,p):
    sys.path.insert(0,str(LAB/"v8"))
    from py_mini_racer import MiniRacer
    t=perf_counter()
    ids,index=catalog
    src=source(label)
    assert len(src)<30000 and not re.search(r"\b(?:Function|require|eval|import|globalThis|Date|random|prototype|constructor)\b",src)
    ctx=MiniRacer()
    try:
        ctx.set_hard_memory_limit(192*1024*1024)
        ctx.eval('"use strict";\n'+src,timeout_sec=2)
        ctx.eval("const argv=JSON.parse("+json.dumps(json.dumps([[],task,body]))+"),catalog=JSON.parse("+json.dumps(index)+");",timeout_sec=4)
        s=ctx.eval("JSON.stringify(select(argv[0],argv[1],argv[2],catalog))",timeout_sec=10)
    finally:
        ctx.close()
    assert isinstance(s,str) and len(s)<128000
    out=json.loads(s)
    assert isinstance(out,list) and all(type(x) is str and x in ids for x in out)
    names=[ids[x] for x in out]
    selected,n=cap(names,table,p)
    return dict(ordered=names,selected=selected,chars=n,ms=elapsed(t))

def old_cases():
    folder=LAB/"archive"
    (folder/"probe-one").mkdir(parents=True,exist_ok=True)
    (folder/"probe-one/probe.c").write_bytes((RAW/"probe-one/probe.c").read_bytes())
    calc=read_json(OLD/"history-replay.json")
    table=definitions(folder,"STM32F407xx")
    catalog=pack(table)
    assert digest(catalog[1])==calc["catalog"]
    records=read_json(PREV/"trace/input.json")["cases"]
    for ip,c in read_json(CALC/"plan.json")["cases"].items():
        text=next(z["given"] for z in records if z["task"]==c["question"])
        assert digest(text)==c["points"][0]["body_hash"]
        yield ip,c["question"],text,table,catalog,calc["rows"][ip]["need"]
    table=read_json(PREV/"definitions/index.json")
    catalog=pack(table)
    assert digest(catalog[1])==locked(PREV/"blind/assignment.json")["catalog"]
    prev=read_json(LAB/"control0/input.json")
    for c in prev["cases"]:
        need=["CARD_SDSC","CARD_SDHC_SDXC"] if c["id"]=="raw" else []
        yield c["id"],c["task"],prev["source"],table,catalog,need

def decide(records):
    choices={}
    for group in SIDES:
        valid=[k for k,r in records.items() if k.startswith(group) and len(r["tasks"])==6 and
               all(not a.get("error") and not a["missing"] for a in r["tasks"].values()) and r["chars"]<=records["parent"]["chars"]]
        choices[group]=min(valid,key=lambda k:(records[k]["chars"],k)) if valid else "parent"
    return choices

def run():
    p=programs()
    assert not (LAB/"selected.json").exists()
    t=perf_counter()
    items={k:dict(tasks={},chars=0,code=digest(source(k))) for k in ["parent",*p["inputs"]]}
    assert items["parent"]["code"]==p["parent"]
    for ip,q,body,table,catalog,need in old_cases():
        for name,r in items.items():
            try:
                reply=execute(name,q,body,table,catalog,p)
                reply["missing"]=sorted(set(need)-set(reply["selected"]))
                r["chars"]+=reply["chars"]
            except Exception as e:
                if name=="parent":
                    raise
                reply=dict(error=type(e).__name__,detail=str(e)[:240])
            r["tasks"][ip]=reply
        assert not items["parent"]["tasks"][ip]["missing"]
        print("replay",ip,flush=True)
    choice=decide(items)
    data=dict(records=items,choices=choice,plan=sha(LAB/"plan.json"),code=sha(Path(__file__)),
              generated=sha(LAB/"generated.json"),ms=elapsed(t))
    lock(LAB/"selected.json",data)
    print(choice,[(k,r["chars"],[z for z,v in r["tasks"].items() if v.get("error") or v.get("missing")]) for k,r in items.items()])

if __name__=="__main__":
    run()
