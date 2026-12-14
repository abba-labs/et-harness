"""Rebuild independent receipts. Run only after the paired and identical-reference trials."""
import sys,json
from pathlib import Path
from statistics import median
from copy import deepcopy
from manual_choice_run import (AREA,BATCH,OLD,ROOT,DATA,original,verify,excerpt,sha,digest,read_json,
                               save,model_check,manual_card,policy)
import manual_choice_counter as counter
from manual_choice_plan import PROOF
from natural_transfer_plan import MODEL
from natural_transfer_evidence import inspect_reader
from feedback_discovery import lines
from cycle_audit import verify_source
from manual_choice_select import complete,paired,outcomes,select

def diagnostic(key,tag,answer,threads,refpack):
    path=counter.DIR/key/tag
    d=read_json(path/"done.json")
    assert d["model"]==MODEL and d["effort"]=="medium" and d["prompt"]==digest(counter.PROMPT)
    assert d["thread"]==model_check(path,None)
    threads.append(d["thread"])
    assert all(d[k]==sha(path/(k+".json")) for k in ["score","material"])
    mat=read_json(path/"material.json")
    assert mat["answer"]==answer and refpack==mat["evidence"]
    g=read_json(path/"score.json")
    raw=[g["f"+str(i+1)]["ok"] for i in range(4)]
    return dict(score=raw,hard=g["hard_errors"],unsupported=g["unsupported"],ms=d["ms"],input=d["material"],
                full=all(raw) and not g["hard_errors"] and not g["unsupported"],judgment=g)

def check_author(ip,task,subject,threads):
    d=original(ip)
    assert sha(d/"done.json")==subject["author"]
    info=read_json(d/"done.json")
    assert info["shelf"]==sha(d/"shelf.json") and info["submission"]==sha(d/"A/submission.json")
    assert task["sha"]==sha(Path(task["file"]))
    assert info["stock"][task["ref"]]==task["points"][0]["body_hash"]
    assert info["thread"]==model_check(d/"A","project_files")
    assert (d/"A/user.txt").read_text(encoding="utf8")==task["task"]
    assert read_json(d/"A/model.json")==dict(model=MODEL,effort="medium",actor="author")
    assert read_json(d/"release.json")==info["release"]==dict(id=task["uid"],removed=True,returncode=0)
    assert not (ROOT/".local/r"/task["uid"]).exists()
    if ip!="pwr":
        threads.append(info["thread"])
    return info

def inspect(key,task,pre,assignment,threads,phrases,do_common=True,root=BATCH):
    d=root/key
    job=pre["jobs"][key]
    group=assignment["tasks"][key]
    ip=job["ip"]
    subject=assignment["subjects"][ip]
    card,pins=excerpt(DATA,task["node"],pre["book"])
    assert pins==group["base"]["manual_pins"] and card["source_ref"]==subject["manual_ref"]
    assert digest(card["proposal"]["quote"])==subject["excerpt_sha"]
    spec=dict(task,question=job["q"],points=[dict(task["points"][0],goal=g) for g in job["goals"]])
    ans=read_json(d/"answers.json")
    grader=read_json(d/"grades.json")
    summary=read_json(d/"done.json")
    assert all(summary[k]==sha(d/(k+".json")) for k in ["answers","grades"])
    assert set(ans)==set(grader)==set(group["order"])
    refpack=counter.common(key) if do_common and key in ("pcd","pwr","rcc") else None
    rows=[]
    control=None
    macros={}
    for tag,treatment in group["order"].items():
        folder=d/tag
        threads.extend([ans[tag]["thread"],grader[tag]["thread"]])
        shelf=read_json(d/(tag+".shelf"))
        assert digest(shelf)==treatment["digest"]
        assert shelf["task"]==job["q"]
        cards={x["proposal"]["id"]:x for x in shelf["current"]["proposals"]}
        shadow=deepcopy(shelf)
        if treatment["with_manual"]:
            assert shadow["current"]["proposals"].pop()==card
        shadow["task"]=task["question"]
        assert digest(shadow)==subject["shelf"]
        if control is None:
            control=shadow
        assert control==shadow
        original_code=read_json(original(ip)/"shelf.json")
        raw_cards=deepcopy(shadow)
        for original_card,c in zip(original_code["current"]["proposals"],raw_cards["current"]["proposals"]):
            if "macro_definitions" in original_card:
                c["macro_definitions"]=original_card["macro_definitions"]
            else:
                c.pop("macro_definitions",None)
        assert raw_cards==original_code
        for c in cards.values():
            for m in c.get("macro_definitions",[]):
                prefix,_,name=m["source_ref"].partition("#")
                sha256=group["base"]["code_pins"][name.rsplit("/",1)[0]]
                assert prefix=="code:sha256:"+sha256
                macros[m["symbol"]]=dict(m,sha=sha256)
        cfg=read_json(folder/"query-config.json")
        assert all(group["base"][k]==cfg[k] for k in ["manual_pins","code_pins"])
        assert cfg["kernel"][-1]==str(d/(tag+".shelf"))
        stock={c["source_ref"]:digest(c["proposal"]["quote"]) for c in cards.values()}
        detail=inspect_reader(d,tag,ans[tag],grader[tag],spec,dict(stock=stock))
        assert detail["status"] in ["answered","insufficient"]
        used=read_json(folder/"result.json")["refs"]
        seen=False
        cost=0
        n=0
        for event in lines(folder/"search.jsonl"):
            for k,v in event["records"].items():
                assert v["ref"]==cards[k]["source_ref"]
                assert v.get("macro_definitions",[])==cards[k].get("macro_definitions",[])
                if v["ref"]==subject["manual_ref"]:
                    seen=True
                    assert treatment["with_manual"] and v==manual_card(card,task["node"],pins)
                    n+=1
                    cost+=len(json.dumps({k:v},ensure_ascii=False,separators=(",",":")).encode())
        cited=subject["manual_ref"] in used.values()
        assert not cited or seen
        checked=[x and (i not in job["needs_manual"] or cited) for i,x in enumerate(detail["checked"],1)]
        met=read_json(folder/"metrics.json")
        row=dict(detail,checked=checked,answer=ans[tag]["answer"],manual=treatment["with_manual"],
                 manual_cited=cited,manual_seen=seen,manual_bytes=cost,manual_deliveries=n,refs=used,
                 tokens=sum(t.get("input_tokens",0) for t in met["token_usage"]))
        row["passed"]=complete(row)
        if refpack:
            row["common_reference"]=diagnostic(key,tag,row["answer"],threads,refpack)
        rows.append(row)
    verify_source(macros)
    defs=next(c for c in control["current"]["proposals"] if c["source_ref"]==subject["func"]).get("macro_definitions",[])
    assert policy.choose(pre["training"],job["q"],defs)==group["predicted"]
    reform=[]
    if key!="pwr":
        for index,batch in enumerate(phrases):
            for q in batch[key]:
                gate=policy.choose(pre["training"],q,defs)
                reform.append(dict(key=key,batch=index,q=q,expected=bool(job["needs_manual"]),gate=gate))
    return dict(gate=group["predicted"],paired=paired(rows),readers=rows,reader_judge_wall_ms=summary["ms"]),reform

def produce():
    plan,pre,a=verify()
    times=read_json(BATCH/"status.json")
    assert not any(times["codes"].values()) and sha(DATA)==pre["book"]["sha256"]
    history=read_json(AREA/"history.json")
    assert len(history)==plan["history_count"] and sha(AREA/"history.json")==plan["history_sha"]
    tasks=dict(plan["cases"],pwr=read_json(OLD/"plan.json")["cases"]["pwr"])
    threads=[]
    authors={ip:check_author(ip,t,a["subjects"][ip],threads) for ip,t in tasks.items()}
    runner=read_json(PROOF/"phrasing.json")
    bykey={}
    variants=[]
    for k,v in pre["jobs"].items():
        bykey[k],new=inspect(k,tasks[v["ip"]],pre,a,threads,runner)
        variants.extend(new)
    keys=[k for k in bykey if k!="pwr"]
    assert len(threads)==len(set(threads))==3+24+24+12
    chosen=select(keys,bykey,variants)
    robustness={}
    for arm in chosen["options"]:
        miss=[i for i,x in enumerate(variants) if x["expected"] and not x["gate"][arm]]
        surplus=[i for i,x in enumerate(variants) if not x["expected"] and x["gate"][arm]]
        robustness[arm]=dict(missed=miss,unneeded=surplus,correct=len(variants)-len(miss)-len(surplus))
    trial=dict(model=MODEL,effort="medium",unique_sessions=len(threads),new_agents=dict(A=3,B=24,judges=24,content_only=12),
             test_scope="Controlled evidence selection, not live manual intake or model-weight learning. PWR is a repeat.",
             author_wall_ms=read_json(AREA/"authors/status.json")["ms"],reader_and_judge_wall_ms=times["ms"],
             authors=authors,cases=bykey,variants=variants,robustness=robustness,choice=chosen,
             diagnostic_wall_sum_ms=sum(r["common_reference"]["ms"] for v in bykey.values() for r in v["readers"] if "common_reference" in r))
    return trial

def main():
    outcome=produce()
    files=[AREA/"plan.json",AREA/"protocol.json",BATCH/"assignment.json"]
    outputs=[PROOF/p.name for p in files]+[PROOF/"results.json",PROOF/"phrasing.json"]
    paths=outputs+[PROOF/"metadata-control.json",PROOF/"recheck.json",ROOT/"scripts/test-manual-choice.py"]
    paths+=sorted(Path(__file__).parent.glob("manual_choice_*.py"))
    if sys.argv[1:]==["--publish-local"]:
        for p in files:
            assert not (PROOF/p.name).exists()
            (PROOF/p.name).write_bytes(p.read_bytes())
        save(PROOF/"results.json",outcome)
        save(PROOF/"checksums.json",{p.resolve().relative_to(ROOT).as_posix():sha(p) for p in paths})
    assert read_json(PROOF/"results.json")==outcome
    assert all(sha(PROOF/p.name)==sha(p) for p in files)
    assert all(sha(ROOT/f)==s for f,s in read_json(PROOF/"checksums.json").items())
    print("verified",len(outcome["cases"]),outcome["unique_sessions"],outcome["choice"]["preferred"])
if __name__=="__main__":
    main()
