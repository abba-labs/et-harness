"""Verify independent execution, unique readers and identical-packet aliasing. Export no credentials."""
from pathlib import Path
from statistics import median
from collections import Counter,defaultdict
import sys
from context_experiment import (LAB,OUT,ROOT,ARCHIVE,read_json,save,sha,digest,locked,MODEL,PROMPT,
    spec,history,inputs,ids,SYMBOL)
from context_reflect import REVISE
from context_transfer import NEWPROMPT,check
from context_readers import code,choose
import context_forward,context_floor,context_numbers,context_bundle_test
from induce_recheck import score

PARTS=("discovery","holdout","forward","numeric","confirm","bundle")

def summaries(records):
    groups=defaultdict(list)
    for tag,r in records.items():
        for method in r["methods"]:
            groups[method].append(r)
    report={}
    for method,rows in groups.items():
        assert len({r["key"] for r in rows})==len(rows)
        report[method]=dict(n=len(rows),ok=sum(r["ok"] for r in rows),
          status=dict(Counter(r["status"] for r in rows)),grades=dict(Counter(r["score"]["label"] for r in rows)),
          symbols=sum(r["count"] for r in rows),tokens=sum(r["usage"]["input_tokens"] for r in rows),
          cached=sum(r["usage"]["cached_input_tokens"] for r in rows),calls=sum(r["calls"] for r in rows),
          sum_ms=round(sum(r["ms"] for r in rows),2),median_ms=round(median(r["ms"] for r in rows),2),
          median_search_ms=round(median(r["search_ms"] for r in rows),2),receipts={r["key"]:r["tag"] for r in rows})
    return report

def describe(name,k,meta,group):
    if name in ("discovery","holdout"):
        j=meta["primary"]["tasks"][k]
        return j["task"],j["kind"],j["fn"],None,group["items"][k]["methods"]
    if name=="forward":
        kind,fn,q=meta["forward"]["examples"][k]
        return q,kind,fn,None,group["cases"][k]["actions"]
    if name=="numeric":
        o=group["variants"][k]
        assert int(k,0)==o["value"]
        return o["task"],"snapshot","fixed",o["value"],o["actions"]
    if name=="bundle":
        kind,fn,q=meta["bundle_examples"][k]
        return q,kind,fn,None,group["groups"][k]["actions"]
    kind,fn,q,value=group["cases"][k]
    return q,kind,fn,value,group["groups"][k]["actions"]

def build():
    OUT.mkdir(parents=True,exist_ok=True)
    sys.path.insert(0,str(LAB/"v8"))
    p=spec()
    raw,winners,shared=history()
    assert raw==read_json(LAB/"initial/input.json") and shared==p["shared"] and winners==p["winners"]
    assert p["parent"]==sha(ARCHIVE/"checksums.json")
    c,s,table,oracle=inputs()
    meta=dict(primary=p,forward=check(),generator={},prior_knowledge=raw,driver=ids(s)[SYMBOL]["proposal"]["quote"],
        evidence=sha(ARCHIVE/"forward.json"),replays={},supplementary="Masked and revision diagnostics use frozen data only. Rethink saw discovery and holdout before forward. Numeric diagnostic followed inspection. Confirmation was performed with frozen programs and an unchanged common set.")
    source=locked(LAB/"oracle.json")
    assert source["driver"]==c["sha"] and source["source"]==sha(LAB/"probe/ref.c")
    save(OUT/"oracle.json",source)
    for name,prompt in [("initial",PROMPT),("revision",REVISE),("masked",REVISE),("rethink",NEWPROMPT)]:
        stored=locked(LAB/name/"receipt.json")
        assert stored["prompt"]==digest(prompt) and code(name)==read_json(LAB/name/"program.json")["source"]
        inp=read_json(LAB/name/"input.json")
        meta["generator"][name]=dict(receipt=stored,prompt=prompt,program=read_json(LAB/name/"program.json"),data=inp)
    a=read_json(LAB/"revision/input.json")
    for r in a["reviews"]:del r["observations"]
    assert a==read_json(LAB/"masked/input.json")
    for key,item in p["tasks"].items():
        meta["replays"][key]={n:choose(n,item["task"],winners)["id"] for n in meta["generator"]}
    allrows={}
    for name in PARTS:
        if name in ("discovery","holdout"):
            d=locked(LAB/name/"report.json")
        else:
            d={"forward":context_forward,"numeric":context_numbers,"confirm":context_floor,"bundle":context_bundle_test}[name].audit()
        if name=="bundle":
            meta["bundle_examples"]=d["training"]["examples"]
        for tag,r in d["rows"].items():
            base=LAB/name if name!="bundle" else context_bundle_test.D
            folder=base/tag/"reader"
            for f,h in r["proof"].items():
                assert sha(folder/f)==h
            assert digest(read_json(base/(tag+".shelf")))==r["fp"]
            assert read_json(folder/"metrics.json")["model"]==MODEL
            assert read_json(folder/"metrics.json")["effort"]=="medium"
        d["summary"]=summaries(d["rows"])
        allrows[name]=d
        save(OUT/(name+".json"),d)
    # Frozen holdout: compare the shadow control on the identical delivered packets.
    matched={}
    for key,item in allrows["holdout"]["plan"]["items"].items():
        decision=meta["replays"][key]["masked"]
        base=item["methods"]["prior"]["selected"]
        vals=winners[decision]["symbols"] if decision else base
        match,=[r["tag"] for r in allrows["holdout"]["rows"].values() if r["key"]==key and r["sent"]["symbols"]==vals]
        matched[key]=match
    meta["masked_holdout_receipts"]=matched
    syms=sorted({n for report in allrows.values() for r in report["rows"].values() for n in r["sent"]["symbols"]})
    save(OUT/"definitions.json",{n:{k:table[n][k] for k in ("file","start","end","sha","quote")} for n in syms})
    save(OUT/"study.json",meta)

def verify():
    meta=read_json(OUT/"study.json")
    data=read_json(OUT/"oracle.json")
    assert data["runs"][0]==data["runs"][1]
    for kind,rows in data["rows"].items():
        for inp,y in rows:
            v,*rest=inp
            if kind in ("snapshot","clear"):
                assert y==((v&0xfc00fc00)|(max(rest)*65537))
            elif kind=="data":
                assert y==((v&0x8000)|rest[0]|(rest[1]<<16)|(rest[2]<<24))
            else:
                assert kind=="stop" and y==((v&0xffff00ff)|(rest[0]<<8))
    assert {tuple(x) for x,y in data["rows"]["snapshot"]}.isdisjoint(tuple(x) for x,y in read_json(ARCHIVE/"forward.json")["oracle"]["rows"]["snapshot"])
    assert meta["primary"]["model"]=="gpt-6.1-terra" and meta["primary"]["effort"]=="medium"
    threads=[v["receipt"]["thread"] for v in meta["generator"].values()]
    labels=Counter()
    for name in PARTS:
        d=read_json(OUT/(name+".json"))
        if name=="bundle":
            threads.extend(x["thread"] for x in d["plan"]["actors"].values())
            assert d["training"]["model"]==MODEL and d["training"]["effort"]=="medium"
            assert d["training"]["examples"]==meta["bundle_examples"]
            assert all(g["actions"]["mined"]["selected"]==d["training"]["shadow_trace"][-1]["after"]
                       for g in d["plan"]["groups"].values())
        assert not any(d["status"]["codes"].values()) and set(d["status"]["codes"])==set(d["rows"])
        assert summaries(d["rows"])==d["summary"]
        seen=set()
        for tag,r in d["rows"].items():
            threads.append(r["thread"])
            assert tag==r["tag"] and r["fp"] not in seen
            seen.add(r["fp"])
            q,kind,fn,value,methods=describe(name,r["key"],meta,d["plan"])
            assert all(r["fp"]==methods[m]["fp"] and methods[m]["selected"]==r["sent"]["symbols"] for m in r["methods"])
            assert set(r["methods"])=={m for m in methods if methods[m]["fp"]==r["fp"]}
            grid=[x for x in data["rows"][kind] if value is None or x[0][0]==value]
            assert len(grid)>=128
            result=score(r["answer"],fn,grid)
            assert result==r["score"] and r["ok"]==(result["label"]=="pass" and r["status"]=="answered" and r["cited"])
            assert r["count"]==len(r["sent"]["symbols"]) and r["calls"]==len(r["sent"]["queries"])
            assert r["cited"]==any(ref.endswith("/"+SYMBOL) for ref in r["refs"])
            labels[(r["status"],result["label"])]+=1
        print(name,len(d["rows"]),{k:[v["ok"],v["n"],v["symbols"],v["median_ms"]] for k,v in d["summary"].items()})
    assert len(threads)==len(set(threads))
    assert len(threads)==89
    # Reconstruct the learned symbol set using only the frozen citations, searches and definitions.
    import cycle_features as cf
    defs=read_json(OUT/"definitions.json")
    # The C body masker skips preprocessor lines. Tokenize the replacement text after the name.
    index={k:dict(tokens=cf.TOKEN.findall(cf.MASK.sub(" ",v["quote"].split(k,1)[-1]))) for k,v in defs.items()}
    candidates=set(cf.TOKEN.findall(cf.MASK.sub(" ",meta["driver"]))) & index.keys()
    discovered=set()
    log=[]
    for phase in ("discovery","holdout"):
        entries=list(read_json(OUT/(phase+".json"))["rows"].values())
        for key in sorted({r["key"] for r in entries}):
            group=[r for r in entries if r["key"]==key]
            positive=[set(r["sent"]["symbols"]) for r in group if r["ok"]]
            for r in group:
                if not positive or r["status"]!="insufficient":
                    continue
                wanted=set(cf.TOKEN.findall(" ".join(r["sent"]["queries"])))
                added=(wanted & candidates & set.intersection(*positive))-set(r["sent"]["symbols"])
                discovered.update(added)
                full=sorted(set().union(*(cf.deps([k],index) for k in discovered)))
                log.append(dict(tag=r["tag"],new=sorted(added),stage=phase,after=full))
    assert log==read_json(OUT/"bundle.json")["training"]["shadow_trace"]
    print("different sessions",len(threads),"reader outcomes",labels)
if __name__=="__main__":
    assert not sys.flags.optimize
    if len(sys.argv)==1:
        build()
    else:
        for file,h in read_json(OUT/"checksums.json").items():
            assert (ROOT/file).resolve().is_relative_to(ROOT) and sha(ROOT/file)==h,file
    verify()
