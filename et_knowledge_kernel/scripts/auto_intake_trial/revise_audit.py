"""Recheck the measurement chain and export matched raw answers, revisions and gate decisions."""
from pathlib import Path
from statistics import median
from time import perf_counter
from copy import deepcopy
from collections import Counter
from induce_audit import delivery
from induce_recheck import score
from induce_program import model_check
from revise_trial import ROOT,LAB,OUT,TASKS,IP,MODEL,OLD,PROMPT,locked,save,read_json,digest,sha,elapsed
from revise_cycle import ROUND,PROMPT as SECOND
from revise_transfer import PAIR,verify,first,selection
from cycle_audit import verify_source
from revise_select import decide

def review_programs(folder,thread_ids):
    out={}
    p=locked(folder/"plan.json")
    records=locked(folder/"generated.json")
    sel=locked(folder/"selected.json")
    assert decide(sel["records"])==sel["choices"]
    for name,meta in records.items():
        d=folder/name
        assert meta["host"]==sha(d/"host.jsonl") and meta["thread"]==model_check(d,None)
        assert meta["thread"] not in thread_ids
        thread_ids.add(meta["thread"])
        assert meta["input"]==p["inputs"][name]==sha(d/"input.json")
        assert meta["program"]==sha(d/"program.json")
        orig=read_json(d/"program.json")
        assert digest(orig["source"])==sel["records"][name]["code"]
        text=read_json(d/"input.json")
        assert digest(text["parent"])==p.get("parent",p.get("source"))
        assert not any(k in str(text) for k in ["HAL_CEC_SetDeviceAddress","cec_update","cec_add"])
        assert not any(k in orig["source"] for k in ["HAL_CEC_SetDeviceAddress","cec_update","cec_add","CEC_OWN_ADDRESS_NONE","CEC_CFGR_OAR"])
        out[name]=dict(meta=meta,program=orig)
    for n in range(3):
        ex=read_json(folder/f"trace{n}/input.json")
        ct=read_json(folder/f"control{n}/input.json")
        ex.pop("observations" if folder==LAB else "checks")
        assert ct==ex
    return out

def audit_answers(key,p,group,table,oracle,threads):
    baseline=read_json(LAB/"authors"/IP/"shelf.json")
    ref=p["cases"][IP]["ref"]
    name="cec_update" if key=="general" else "cec_add"
    rows=[]
    for attr,path in [("reused",first.BLIND),("arms",PAIR)]:
        folder=path/key
        tags=group[attr]
        if not tags:
            continue
        info=locked(folder/"done.json")
        assert info["answers"]==sha(folder/"answers.json")
        original=read_json(folder/"answers.json")
        assert set(tags)==set(original) and (folder/"question.txt").read_text(encoding="utf8")==TASKS[key]
        for tag,fp in tags.items():
            d=folder/tag
            shelf=read_json(folder/(tag+".shelf"))
            assert digest(shelf)==fp
            r=original[tag]
            assert model_check(d,"project_knowledge")==r["thread"] and r["thread"] not in threads
            threads.add(r["thread"])
            m=read_json(d/"metrics.json")
            raw=read_json(d/"result.json")
            assert m["model"]==MODEL and m["effort"]=="medium" and not m["tool_failures"]
            assert m["total_ms"]==r["ms"] and m["search_ms"]==r["search_ms"]
            assert r["answer"]==raw["answer"] and r["refs"]==list(raw["refs"].values())
            sent=delivery(d,shelf,ref,table)
            assert sent["calls"]==r["calls"]
            card,=[c for c in shelf["current"]["proposals"] if c["source_ref"]==ref]
            defs=card.pop("macro_definitions",[])
            assert all(x["build"]=="STM32F446xx, USE_RTOS=0" for x in defs)
            assert shelf==dict(baseline,task=TASKS[key])
            labels=[s for s,b in group["actions"].items() if b["shelf"]==fp]
            assert labels and all(group["actions"][l]["selected"]==[v["symbol"] for v in defs] for l in labels)
            t=perf_counter()
            check=score(r["answer"],name,oracle["rows"][key])
            ms=elapsed(t)
            attributed=ref in r["refs"] and sent["target_seen"]
            logs={s:sha(d/s) for s in ("context.json","result.json","submission.json","metrics.json","search.jsonl","host.jsonl") if (d/s).is_file()}
            rows.append(dict(tag=tag,arms=labels,reused=attr=="reused",receipt=sent,proven=attributed,
                       score=check,score_ms=ms,pass_with_evidence=check["label"]=="pass" and attributed,logs=logs,**r))
    assert len({row["receipt"]["body_first"] for row in rows})==1
    return rows

def stats(rows,action,role):
    data=[r for r in rows if role in r["arms"]]
    assert len(data)==2
    return dict(supported=sum(v["pass_with_evidence"] for v in data),
                labels=[v["score"]["label"] for v in data],status=[v["status"] for v in data],
                chars=action["chars"],count=len(action["selected"]),calls=sum(v["calls"] for v in data),
                seen=sum(v["receipt"]["target_seen"] for v in data),cited=sum(v["proven"] for v in data),
                bytes=sum(v["receipt"]["bytes"] for v in data),
                ms=round(median(v["ms"] for v in data),2),retrieval_ms=round(median(v["search_ms"] for v in data),3),
                prepare_ms=action.get("ms"),tags=[v["tag"] for v in data])

def summary(selection_data):
    return {n:dict(chars=d["chars"],missed={k:v.get("missing",[]) for k,v in d["tasks"].items() if v.get("missing")},
             failed=[k for k,v in d["tasks"].items() if v.get("error")],
             tasks={k:dict(chars=v.get("chars"),n=len(v.get("selected",[]))) for k,v in d["tasks"].items()}) for n,d in selection_data["records"].items()}

def run():
    p,a=verify()
    old=locked(LAB/"selected.json")
    new=selection()
    oracle=locked(LAB/"oracle.json")
    assert not any(locked(PAIR/"status.json")["codes"].values()) and not any(locked(first.BLIND/"status.json")["codes"].values())
    assert sha(LAB/"probe-one/reference.c")==oracle["harness"] and oracle["consistency"][0]==oracle["consistency"][1]
    assert sha(Path(p["cases"][IP]["file"]))==p["cases"][IP]["sha"]
    auth=LAB/"authors"/IP
    info=read_json(auth/"done.json")
    assert info["shelf"]==a["stock"]==sha(auth/"shelf.json") and info["submission"]==sha(auth/"A/submission.json")
    assert read_json(auth/"A/model.json")==dict(model=MODEL,effort="medium",actor="author")
    assert info["thread"]==model_check(auth/"A","project_files") and info["release"]==read_json(auth/"release.json")
    assert not (ROOT/".local/r"/info["release"]["id"]).exists()
    assert a["index"]==sha(LAB/"definitions/index.json")
    table=read_json(LAB/"definitions/index.json")
    verify_source({s:table[s] for group in a["groups"].values() for act in group["actions"].values() for s in act["selected"]})
    assert all(table[s]["sha"]==oracle["headers"][table[s]["file"]] for s in ("CEC_CFGR_OAR","CEC_OWN_ADDRESS_NONE"))
    threads={info["thread"]}
    sources=dict(first=review_programs(LAB,threads),second=review_programs(ROUND,threads))
    assignment=deepcopy(a)
    assignment.pop("cfg")
    results={}
    raw={}
    for key,group in a["groups"].items():
        rows=audit_answers(key,p,group,table,oracle,threads)
        raw[key]=rows
        results[key]={label:stats(rows,action,label) for label,action in group["actions"].items()}
    n=sum(len(r) for r in raw.values())
    assert n+13==len(threads)
    record=dict(model=MODEL,effort="medium",sessions=len(threads),n_readers=n,first=summary(old),second=summary(new),
        first_choices=old["choices"],second_choices=new["choices"],source_for_second=locked(ROUND/"plan.json")["start"],results=results,
        author=info,stock_count=len(info["stock"]),count=len(table),index_ms=locked(first.BLIND/"assignment.json")["index_ms"],
        reader_ms=[locked(f/"status.json")["ms"] for f in [first.BLIND,PAIR]],
        generation_ms={key:sum(v["meta"]["ms"] for v in items.values()) for key,items in sources.items()},
        replay_ms=[old["ms"],new["ms"]],production=False)
    OUT.mkdir(exist_ok=True,parents=True)
    for name,obj in (("protocol",p),("selection",old),("iteration",locked(ROUND/"plan.json")),("second-selection",new),
                     ("sources",dict(prompts=[PROMPT,SECOND],sources=sources)),("results",record),
                     ("answers",raw),("assignment",assignment),("oracle",oracle)):
        save(OUT/(name+".json"),obj)
    paths=list(OUT.glob("*.json"))+list(Path(__file__).parent.glob("revise_*.py"))
    save(OUT/"checksums.json",{x.relative_to(ROOT).as_posix():sha(x) for x in paths if x.name!="checksums.json"})
    print(n,len(threads),record["second_choices"])
    for k,v in results.items():
        print(k,[(s,z["labels"],z["count"],z["chars"],z["ms"]) for s,z in v.items()])

if __name__=="__main__":
    run()
