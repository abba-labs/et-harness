"""Check what each isolated consumer really saw. Separate decisions from provenance."""
from pathlib import Path
from collections import Counter
from statistics import median
import sys,json,re
from truth_shift_run import TRIAL,HOME,OUT,verify,read_json,digest,sha,save,page,manual_card,model_check,choose,ROOT
from truth_shift_plan import MODEL,DATA
from truth_shift_judge import common,PROMPT
import truth_shift_judge as judge
from feedback_discovery import lines,query
from cycle_audit import verify_source

def compact(s):
    return re.sub(r"[\s＊*"+chr(96)+"]+","",s)

def check_author(ip,task):
    d=HOME/"authors"/ip
    info=read_json(d/"done.json")
    assert sha(d/"shelf.json")==info["shelf"] and sha(d/"A/submission.json")==info["submission"]
    assert sha(Path(task["file"]))==task["sha"]
    a,b=task["span"]
    body="\n".join(Path(task["file"]).read_text(encoding="utf-8-sig").splitlines()[a-1:b])
    assert digest(body)==task["points"][0]["body_hash"]==info["stock"][task["ref"]]
    assert read_json(d/"A/model.json")==dict(model=MODEL,effort="medium",actor="author")
    assert model_check(d/"A","project_files")==info["thread"]
    assert (d/"A/user.txt").read_text(encoding="utf8")==task["task"]
    assert info["release"]==read_json(d/"release.json")==dict(id=task["uid"],removed=True,returncode=0)
    assert not (ROOT/".local/r"/task["uid"]).exists()
    return info

def check_delivery(folder,stock,card,manual,config,extra):
    first=read_json(folder/"context.json")
    assert first["history"]==[]
    actions=[e["item"] for e in lines(folder/"host.jsonl") if e["type"]=="item.completed" and e["item"]["type"]=="mcp_tool_call"]
    events=list(lines(folder/"search.jsonl"))
    from_agent=[e["records"] for e in events if e["origin"]=="agent"]
    assert len(actions)==len(from_agent)
    for act,server in zip(actions,from_agent):
        assert act["server"]=="project_knowledge" and act["tool"]=="search" and act["status"]=="completed" and not act.get("error")
        assert json.loads(act["result"]["content"][0]["text"])["records"]==server
    assert not first["records"] or any(x["records"]==first["records"] for x in events if x["origin"]!="agent")
    paper=manual_card(manual,stock["node"],config["manual_pins"])
    assert paper
    sent={}
    byte_count=0
    for block in [first["records"],*from_agent]:
        for id_,v in block.items():
            assert id_ not in sent or sent[id_]==v
            sent[id_]=v
            if v["ref"]==manual["source_ref"]:
                assert extra and v==paper and id_==manual["proposal"]["id"]
                byte_count+=len(json.dumps({id_:v},ensure_ascii=False,separators=(",",":")).encode())
            else:
                assert v["ref"]==card["source_ref"] and id_==card["proposal"]["id"]
                assert v["macro_definitions"]==card["macro_definitions"]
                quote="\n".join(s.strip() for s in card["proposal"]["quote"].splitlines() if s.strip())
                assert quote in v["text"]
    code_ids={v["ref"]:digest(v) for v in sent.values() if v["ref"]!=manual["source_ref"]}
    return sent,code_ids,byte_count,len(actions),list(first["records"])

def score_pair(readers):
    assert len(readers)==len({r["tag"] for r in readers})==len({r["thread"] for r in readers})==4
    groups=[[r for r in readers if r["manual"]==m] for m in [False,True]]
    assert all(len(g)==2 for g in groups)
    arms=[]
    for g in groups:
        arms.append(["".join(row["labels"][j] for row in g) for j in range(2)])
    before,after=arms
    # There is no sensible one-to-one matching of different B agents. Count only unanimous transitions as robust.
    same=bool(readers[0]["payload"]) and all(r["payload"]==readers[0]["payload"] for r in readers)
    cites=all(r["manual_seen"] and r["manual_cited"] and r["code_cited"] for r in groups[1])
    extras=any(r["extras"] for r in groups[1])
    unverified=any(r["unverified_wrong"] for r in readers)
    losses=[i+1 for i,(old,new) in enumerate(zip(before,after)) if new.count('C')<old.count('C') or new.count('W')>old.count('W')]
    safe=same and cites and not extras and not losses and not unverified
    transitions=[x+">"+y for x,y in zip(before,after)]
    return dict(transitions=transitions,same_code=same,both_cite=cites,losses=losses,extra_risk=extras,
        unaudited=unverified,repairs=[i+1 for i,t in enumerate(transitions) if safe and t=="WW>CC"],
        filled=[i+1 for i,t in enumerate(transitions) if same and t=="UU>CC"],
        retained=[i+1 for i,t in enumerate(transitions) if same and t=="CC>CC"],
        reversals=[i+1 for i,t in enumerate(transitions) if same and t=="CC>WW"])

def audit_case(key,p,a):
    ip,q,goals,*_=p["questions"][key]
    task=p["cases"][ip]
    group=a["groups"][key]
    d=TRIAL/key
    done=read_json(d/"done.json")
    assert done["answers"]==sha(d/"answers.json")
    ans=read_json(d/"answers.json")
    assert ans.keys()==group["variants"].keys()
    reference=common(p,a,key)
    manual,pins=page(p,key)
    assert group["manual_pins"]==pins if "manual_pins" in group else group["config"]["manual_pins"]==pins
    assert digest(manual)==group["excerpt"]
    rows=[]
    base=read_json(HOME/"authors"/ip/"shelf.json")
    for number,(tag,job) in enumerate(group["variants"].items()):
        folder=d/tag
        item=ans[tag]
        assert item["thread"]==model_check(folder,"project_knowledge") and item["order"]==number
        cfg=read_json(folder/"query-config.json")
        assert cfg["resources"]==[] and "code_catalog" not in cfg and cfg["kernel"][-1]==str(d/(tag+".shelf"))
        assert all(cfg[k]==v for k,v in group["config"].items())
        shelf=read_json(d/(tag+".shelf"))
        assert digest(shelf)==job["shelf"] and shelf["task"]==q
        cards=shelf["current"]["proposals"]
        card=cards[0]
        assert digest(card)==group["code_card"] and card["source_ref"]==task["ref"]
        assert {k:v for k,v in card.items() if k!="macro_definitions"}==next(c for c in base["current"]["proposals"] if c["source_ref"]==task["ref"])
        assert cards[1:]==([manual] if job["manual"] else [])
        assert choose(p["feedback"],card["macro_definitions"])==group["gate"]
        macros={}
        for m in card["macro_definitions"]:
            prefix,_,loc=m["source_ref"].partition("#")
            h=cfg["code_pins"][loc.rsplit("/",1)[0]]
            assert prefix=="code:sha256:"+h
            macros[m["symbol"]]=dict(m,sha=h)
        verify_source(macros)
        assert (folder/"user.txt").read_text(encoding="utf8").strip()==q
        metrics=read_json(folder/"metrics.json")
        assert metrics["host_dispatches"]==1 and metrics["model"]==MODEL and metrics["effort"]=="medium" and not metrics["tool_failures"]
        receipt,reason=query(folder,cfg)
        assert receipt is not None,(tag,reason)
        sent,actual,amount,calls,first=check_delivery(folder,shelf,card,manual,cfg,job["manual"])
        result=read_json(folder/"result.json")
        assert result["answer"]==item["answer"] and list(result["refs"].values())==item["refs"]
        for k,v in result["refs"].items():
            assert sent[k]["ref"]==v and v in receipt["used"]
        j=d/"judges"/tag
        meta=read_json(j/"done.json")
        assert meta["thread"]==model_check(j,None) and meta["model"]==MODEL and meta["effort"]=="medium"
        assert meta["prompt"]==digest(PROMPT) and meta["reader"]==sha(folder/"result.json")
        assert meta["input"]==sha(j/"input.json") and meta["score"]==sha(j/"score.json")
        assert read_json(j/"input.json")==dict(reference,answer=result["answer"])
        grade=read_json(j/"score.json")
        labels=[grade[k]["label"] for k in ["first","second"]]
        bad=[k for k in ["first","second"] if grade[k]["label"]=="W" and
              (not compact(grade[k]["quote"]) or compact(grade[k]["quote"]) not in compact(item["answer"]))]
        rows.append(dict(tag=tag,manual=job["manual"],thread=meta_safe(item["thread"]),judge=meta["thread"],order=number,
             labels=labels,unverified_wrong=bad,extras=grade["extras"],grading=grade,answer=item["answer"],status=item["status"],
             refs=result["refs"],manual_seen=bool(amount),manual_bytes=amount,manual_cited=manual["source_ref"] in item["refs"],
             code_cited=task["ref"] in item["refs"],payload=actual,initial=first,tools=calls,
             ms=item["ms"],search_ms=item["search_ms"],grade_ms=meta["ms"],common_reference=digest(reference),
             answer_sha=meta["reader"],evidence_sha=sha(folder/"search.jsonl"),grade_sha=meta["score"]))
    return dict(rows=rows,pair=score_pair(rows),gate=group["gate"],wall_ms=done["ms"])

def meta_safe(value):
    assert len(value)==64
    return value

def evaluate(part):
    p,a=verify()
    reader=read_json(TRIAL/(part+".json"))
    assert not any(reader["codes"].values())
    judges=read_json(TRIAL/(part+"-judges.json"))
    assert judges["script"]==sha(Path(judge.__file__)) and judges["prompt"]==digest(PROMPT)
    results={k:audit_case(k,p,a) for k in p[part]}
    return results

def stats(data,arm):
    group=[r for case in data.values() for r in case["rows"] if r["manual"]==case["gate"][arm]]
    labels=Counter(t for r in group for t in r["labels"])
    return dict(answers=len(group),points=sum(labels.values()),correct=labels['C'],wrong=labels["W"],unknown=labels["U"],
        full=sum(r["labels"]==["C","C"] and not r["extras"] for r in group),
        extra=sum(bool(r["extras"]) for r in group),seen=sum(r["manual_seen"] for r in group),
        cited=sum(r["manual_cited"] for r in group),tools=sum(r["tools"] for r in group),manual_bytes=sum(r["manual_bytes"] for r in group),
        median_ms=median(r["ms"] for r in group),search_median_ms=median(r["search_ms"] for r in group))

def select(data):
    changed=[k for k,r in data.items() if r["gate"]["adaptive"]!=r["gate"]["old"]]
    wins=[(k,i) for k in changed for i in data[k]["pair"]["repairs"]]
    risks=[k for k in changed if any(data[k]["pair"][f] for f in ["losses","extra_risk","unaudited"]) or not data[k]["pair"]["same_code"]]
    return dict(changed=changed,repairs=[list(x) for x in wins],risks=risks,choice="adaptive" if wins and not risks else "old",production=False)

def lock():
    data=evaluate("initial")
    choice=select(data)
    assert not (HOME/"selection.json").exists()
    assert all(not (TRIAL/k/"answers.json").exists() for k in spec_keys("holdout"))
    save(HOME/"selection.json",dict(**choice,training=digest(data),checker=sha(Path(__file__))))
    (HOME/"selection.sha256").write_text(sha(HOME/"selection.json"))
    print(choice,{k:v["pair"]["transitions"] for k,v in data.items()},flush=True)
def spec_keys(part):
    return verify()[0][part]
if __name__=="__main__":
    assert sys.argv[1:]==["--lock"]
    lock()
