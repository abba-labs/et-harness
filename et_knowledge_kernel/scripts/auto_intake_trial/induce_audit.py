"""Audit all reader sessions and keep raw outcomes distinct from program attribution."""
from pathlib import Path
from time import perf_counter
from statistics import median
from collections import Counter
from copy import deepcopy
import re,json
from induce_program import HOME,ROOT,OUT,TASKS,read_json,save,sha,digest,locked,model_check,MODEL,elapsed,PROMPT,dataset
from induce_blind import verify,BLIND,cap
from verified_reward_checks import review
from feedback_discovery import lines
from cycle_audit import verify_source
from cycle_features import HAL

def delivery(d,shelf,target,table):
    first=read_json(d/"context.json")
    assert not first["history"]
    calls=[e["item"] for e in lines(d/"host.jsonl") if e["type"]=="item.completed" and e["item"]["type"]=="mcp_tool_call"]
    logs=list(lines(d/"search.jsonl"))
    events=[e["records"] for e in logs if e["origin"]=="agent"]
    assert len(calls)==len(events)
    for tool,records in zip(calls,events):
        assert tool["server"]=="project_knowledge" and tool["status"]=="completed" and not tool.get("error")
        assert json.loads(tool["result"]["content"][0]["text"])["records"]==records
    assert any(e["origin"]!="agent" and first["records"]==e["records"] for e in logs) or not first["records"]
    cards={c["proposal"]["id"]:c for c in shelf["current"]["proposals"]}
    seen={}
    n=0
    symbols=[]
    for packet in [first["records"],*events]:
        for k,v in packet.items():
            item=cards[k]
            assert v["ref"]==item["source_ref"] and seen.setdefault(k,v)==v
            assert "\n".join(s.strip() for s in item["proposal"]["quote"].splitlines() if s.strip()) in v["text"]
            defs=v.get("macro_definitions",[])
            assert defs==item.get("macro_definitions",[])
            if v["ref"]==target:
                symbols=[m["symbol"] for m in defs]
                for m in defs:
                    actual=table[m["symbol"]]
                    assert all(m[t]==actual[t] for t in ("quote","symbol","file","start","end"))
                    assert m["source_ref"].partition("#")[0]=="code:sha256:"+actual["sha"]
            else:
                assert not defs
            n+=len(json.dumps(v,ensure_ascii=False).encode("utf8"))
    raw=deepcopy(first["records"])
    for v in raw.values():
        v.pop("macro_definitions",None)
    return dict(body_first=digest(raw),first=[v["ref"].rsplit("/",1)[-1] for v in raw.values()],
                target_seen=any(v["ref"]==target for v in seen.values()),symbols=symbols,calls=len(events),bytes=n,
                queries=[e["query"] for e in logs if e["origin"]=="agent"])

def check_key(key,p,a,threads,table,oracle):
    c=p["cases"]["sd"]
    g=a["groups"][key]
    folder=BLIND/key
    done=locked(folder/"done.json")
    assert done["answers"]==sha(folder/"answers.json")
    answers=read_json(folder/"answers.json")
    assert set(answers)==set(g["arms"])
    rows=[]
    baseline=read_json(HOME/"authors/sd/shelf.json")
    name=re.search(r"\b(sd_\w+)\(",TASKS[key],re.ASCII)[1]
    for tag,fp in g["arms"].items():
        v=answers[tag]
        d=folder/tag
        assert model_check(d,"project_knowledge")==v["thread"] and v["thread"] not in threads
        threads.add(v["thread"])
        metrics=read_json(d/"metrics.json")
        assert metrics["model"]==MODEL and metrics["effort"]=="medium" and not metrics["tool_failures"]
        assert metrics["total_ms"]==v["ms"] and metrics["search_ms"]==v["search_ms"]
        assert (folder/"question.txt").read_text(encoding="utf8")==p["questions"][key]
        result=read_json(d/"result.json")
        assert v["answer"]==result["answer"] and list(result["refs"].values())==v["refs"]
        shelf=read_json(folder/(tag+".shelf"))
        assert digest(shelf)==fp
        dest=delivery(d,shelf,c["ref"],table)
        assert dest["calls"]==v["calls"]
        card,=[k for k in shelf["current"]["proposals"] if k["source_ref"]==c["ref"]]
        defs=card.pop("macro_definitions",[])
        assert shelf==dict(baseline,task=p["questions"][key])
        aliases=[k for k,e in g["actions"].items() if e["shelf"]==fp]
        assert aliases and all(g["actions"][s]["selected"]==[m["symbol"] for m in defs] for s in aliases)
        t=perf_counter()
        score=review(v["answer"],name,oracle["rows"][key])
        costs=elapsed(t)
        assert v["calls"]==dest["calls"]
        cited=c["ref"] in v["refs"]
        supported=score["label"]=="pass" and dest["target_seen"] and cited
        rows.append(dict(tag=tag,arms=aliases,delivery=dest,score=score,score_ms=costs,cited=cited,supported=supported,
                         evidence={k:sha(d/k) for k in ("result.json","host.jsonl","submission.json","search.jsonl","metrics.json","context.json")},**v))
    assert len({r["delivery"]["body_first"] for r in rows})==1
    return rows

def summarize(rows,g):
    scores={}
    for side,rec in g["actions"].items():
        r=[t for t in rows if side in t["arms"]]
        assert len(r)==2
        scores[side]=dict(supported=sum(t["supported"] for t in r),labels=[t["score"]["label"] for t in r],
                          cited=sum(t["cited"] for t in r),seen=sum(t["delivery"]["target_seen"] for t in r),
                          ms=round(median(t["ms"] for t in r),2),search_ms=round(median(t["search_ms"] for t in r),2),
                          calls=sum(t["calls"] for t in r),delivered_bytes=sum(t["delivery"]["bytes"] for t in r),
                          definitions=len(rec["selected"]),chars=rec["chars"],timing=g["runs"].get(side,{}).get("ms"))
    return scores

def run():
    p,a=verify()
    assert not any(locked(BLIND/"status.json")["codes"].values())
    auth=HOME/"authors/sd"
    info=read_json(auth/"done.json")
    assert info["shelf"]==sha(auth/"shelf.json")==a["stock"] and info["submission"]==sha(auth/"A/submission.json")
    assert info["release"]==read_json(auth/"release.json")==dict(removed=True,id=p["cases"]["sd"]["uid"],returncode=0)
    assert not (ROOT/".local/r"/p["cases"]["sd"]["uid"]).exists()
    assert model_check(auth/"A","project_files")==info["thread"]
    assert read_json(auth/"A/model.json")==dict(actor="author",model=MODEL,effort="medium")
    runs=dict(locked(HOME/"programs.json"),zero=locked(HOME/"zero/done.json"))
    threads={info["thread"]}
    generated={}
    for k,v in runs.items():
        d=HOME/k
        assert sha(d/"host.jsonl")==v["host"] and model_check(d,None)==v["thread"] and v["thread"] not in threads
        threads.add(v["thread"])
        program=read_json(d/"program.json")
        assert not re.search(r"(?i)HAL_SD_GetCardCSD|CARD_SDSC|CARD_SDHC_SDXC|sd_blocks|sd_large",program["source"])
        generated[k]=dict(program=program,record=v,history_identifier_count=len(re.findall(r"\bhistory\b",program["source"])))
    cases=read_json(HOME/"trace/input.json")["cases"]
    assert cases==dataset()
    assert read_json(HOME/"masked/input.json")["cases"]==[{k:v for k,v in z.items() if k not in ("trace","status","response")} for z in cases]
    assert not read_json(HOME/"zero/input.json")["cases"]
    oracle=locked(HOME/"oracle.json")
    assert sha(Path(p["cases"]["sd"]["file"]))==oracle["source"]
    assert sha(HOME/"probe-one/reference.c")==oracle["probe"]
    for file,h in oracle["headers"].items():
        folder=HAL.parent/"Inc" if file.startswith("stm32f4xx") else HAL.parents[1]/"CMSIS/Device/ST/STM32F4xx/Include"
        assert sha(folder/file)==h
    assert sha(HOME/"definitions/index.json")==locked(HOME/"index.json")["defs"]
    table=read_json(HOME/"definitions/index.json")
    keys=sorted(table,key=digest)
    defs={n:table[n] for g in a["groups"].values() for action in g["actions"].values() for n in action["selected"]}
    verify_source(defs)
    results={}
    rankings={}
    for key,g in a["groups"].items():
        results[key]=check_key(key,p,a,threads,table,oracle)
        rankings[key]={}
        for label,w in g["runs"].items():
            ordered=[keys[int(t[1:])] for t in w["ids"]]
            assert cap(ordered,table,p)[0]==g["actions"][label]["selected"]
            rankings[key][label]=dict(ordered=ordered,
                card_type_positions={n:ordered.index(n)+1 if n in ordered else None for n in ("CARD_SDSC","CARD_SDHC_SDXC")})
    summary={k:summarize(rows,a["groups"][k]) for k,rows in results.items()}
    out=dict(summary=summary,rankings=rankings,model=MODEL,effort=p["effort"],threads=len(threads),
             agent_answers=sum(len(v) for v in results.values()),author=info,initial_failure=locked(HOME/"initial_failure.json"),
             controls=oracle["negative"],programs=runs,live_changes=False,original_history=sha(HOME/"history.json"),
             input_count=len(cases),index=locked(HOME/"index.json"),ms=locked(BLIND/"status.json")["ms"])
    OUT.mkdir(exist_ok=True,parents=True)
    for name,data in (("protocol",p),("generator",dict(prompt=PROMPT,programs=generated)),
                      ("assignment",{k:v for k,v in a.items() if k!="cfg"}),("outcomes",results),
                      ("oracle",oracle),("results",out),("extra-control",locked(HOME/"zero/control.json"))):
        save(OUT/(name+".json"),data)
    paths=list(OUT.glob("*.json"))+list(Path(__file__).parent.glob("induce_*.py"))
    save(OUT/"checksums.json",{x.relative_to(ROOT).as_posix():sha(x) for x in paths if x.name!="checksums.json"})
    print("readers",out["agent_answers"])
    for key,g in summary.items():
        print(key,[(k,s["labels"],s["supported"],s["ms"]) for k,s in g.items()])

if __name__=="__main__":
    run()
