"""Read-only verification and local evidence export for the technical-truth experiment."""
import json,sys
from pathlib import Path
from collections import Counter
from statistics import median
import truth_shift_run as runner
import truth_shift_followup as follow
import truth_shift_audit as audit
import truth_shift_judge as judge
import truth_shift_views as views
from truth_shift_plan import ROOT,HOME,OUT,DATA,MODEL,sha,digest,save,read_json,choose,train,HISTORY
from truth_shift_run import TRIAL,manual_card,model_check
from feedback_discovery import lines,query
from cycle_audit import verify_source

def inspect_new(p,a,k,frozen,assign):
    g=a["groups"][k]
    ip,question,goals,*_=p["questions"][k]
    task=p["cases"][ip]
    orig=g["parent"]
    orig_ip=frozen["questions"][orig][0]
    assert task["node"]==frozen["cases"][orig_ip]["node"] and task["sha"]==sha(Path(task["file"]))
    d=follow.BASE/k
    material=views.common(p,a,k)
    proof,mp=runner.page(frozen,orig)
    assert digest(proof)==g['excerpt'] and mp==g['config']['manual_pins']
    done=read_json(d/"done.json")
    assert sha(d/"answers.json")==done["answers"]
    reads=read_json(d/"answers.json")
    true_stock=read_json(HOME/"authors"/orig_ip/"shelf.json")
    record,=[c for c in true_stock["current"]["proposals"] if c["source_ref"]==task["ref"]]
    assert task["points"][0]["body_hash"]==digest(record["proposal"]["quote"])
    results=[]
    for tag,job in g["variants"].items():
        shelf=read_json(d/(tag+".shelf"))
        assert digest(shelf)==job["shelf"] and shelf["task"]==question
        cards=shelf["current"]["proposals"]
        assert cards[1:]==([proof] if job["manual"] else [])
        code=cards[0]
        assert digest(code)==g["code_card"] and {k:v for k,v in code.items() if k!="macro_definitions"}==record
        defs=code.get("macro_definitions",[])
        assert choose(p["memory"],defs)==g["gate"]
        if defs:
            assert digest(code)==assign["groups"][orig]["code_card"]
        folder=d/tag
        response=read_json(folder/"result.json")
        metric=read_json(folder/"metrics.json")
        cfg=read_json(folder/"query-config.json")
        assert not cfg["resources"] and not cfg.get("code_catalog") and cfg["kernel"][-1]==str(d/(tag+".shelf"))
        assert all(cfg[x]==v for x,v in g["config"].items())
        assert metric["model"]==MODEL and metric["effort"]=="medium" and metric["host_dispatches"]==1 and not metric["tool_failures"]
        assert model_check(folder,"project_knowledge")==reads[tag]["thread"]
        assert (folder/"user.txt").read_text(encoding="utf-8").strip()==question
        assert response["answer"]==reads[tag]["answer"] and list(response["refs"].values())==reads[tag]["refs"]
        receipt,reason=query(folder,cfg)
        assert receipt is not None,reason
        if defs:
            sent,payload,amount,calls,first=audit.check_delivery(folder,shelf,code,proof,cfg,job["manual"])
        else:
            context=read_json(folder/"context.json")
            assert context["history"]==[]
            first=list(context["records"])
            events=list(lines(folder/"search.jsonl"))
            actions=[x["item"] for x in lines(folder/"host.jsonl") if x["type"]=="item.completed" and x["item"]["type"]=="mcp_tool_call"]
            calls=len(actions)
            assert all(x["tool"]=="search" and x["status"]=="completed" and not x.get("error") for x in actions)
            blocks=[json.loads(x["result"]["content"][0]["text"])["records"] for x in actions]
            assert [e["records"] for e in events if e["origin"]=="agent"]==blocks
            sent={}
            payload={}
            amount=0
            for block in [context["records"],*blocks]:
                for name,row in block.items():
                    if row["ref"]==proof["source_ref"]:
                        assert job["manual"] and row==manual_card(proof,task["node"],mp)
                        amount+=len(json.dumps({name:row},ensure_ascii=False,separators=(",",":")).encode())
                    else:
                        assert row["ref"]==record["source_ref"] and not row.get("macro_definitions")
                        text="\n".join(s.strip() for s in record["proposal"]["quote"].splitlines() if s.strip())
                        assert text in row["text"]
                        payload[row["ref"]]=digest(row)
                    assert name not in sent or sent[name]==row
                    sent[name]=row
        for name,ref in response["refs"].items():
            assert sent[name]["ref"]==ref and ref in receipt["used"]
        j=d/"judges"/tag
        gr=read_json(j/"score.json")
        meta=read_json(j/"done.json")
        assert meta["model"]==MODEL and meta["effort"]=="medium" and model_check(j,None)==meta["thread"]
        assert meta["input"]==sha(j/"input.json") and meta["score"]==sha(j/"score.json")
        assert meta["prompt"]==digest(judge.PROMPT) and meta["reader"]==sha(folder/"result.json")
        assert read_json(j/"input.json")==dict(material,answer=response["answer"])
        bad=[x for x in ["first","second"] if gr[x]["label"]=="W" and
             (not audit.compact(gr[x]["quote"]) or audit.compact(gr[x]["quote"]) not in audit.compact(response["answer"]))]
        row=dict(tag=tag,manual=job["manual"],thread=reads[tag]["thread"],judge=meta["thread"],
                order=reads[tag]["order"],labels=[gr[x]["label"] for x in ("first","second")],
                extras=gr["extras"],unverified_wrong=bad,grading=gr,answer=response["answer"],status=response["status"],
                manual_seen=bool(amount),manual_cited=proof["source_ref"] in reads[tag]["refs"],
                code_cited=task["ref"] in reads[tag]["refs"],payload=payload,refs=response["refs"],manual_bytes=amount,
                ms=reads[tag]["ms"],search_ms=reads[tag]["search_ms"],grade_ms=meta["ms"],tools=calls,initial=first,
                common_reference=digest(material),answer_sha=meta["reader"],evidence_sha=sha(folder/"search.jsonl"),grade_sha=meta["score"])
        results.append(row)
    return dict(rows=results,pair=audit.score_pair(results),gate=g["gate"],wall_ms=done["ms"])

def table(group):
    return {arm:audit.stats(group,arm) for arm in ("none","old","adaptive","always")}

def audit_all():
    p,a=runner.verify()
    assert sha(HOME/"history.json")==p["history_digest"] and sha(DATA)==p["book"]["sha256"]
    authors={ip:audit.check_author(ip,t) for ip,t in p["cases"].items()}
    initial=audit.evaluate("initial")
    hold=audit.evaluate("holdout")
    selected=read_json(HOME/"selection.json")
    assert sha(HOME/"selection.json")== (HOME/"selection.sha256").read_text()
    assert selected==dict(**audit.select(initial),training=digest(initial),checker=sha(Path(audit.__file__)))
    first={**initial,**hold}
    extra,assignment=follow.verify()
    assert extra["parent"]==digest(first) and extra["memory"]==follow.learn(first,p["feedback"])
    assert read_json(follow.BASE/"initial-judges.json")["recovery"]==sha(Path(views.__file__))
    later={k:inspect_new(extra,assignment,k,p,a) for k in extra["initial"]}
    groups={**first,**later}
    sessions=[r["thread"] for r in authors.values()]
    for k,g in groups.items():
        assert len({r["common_reference"] for r in g["rows"]})==1
        assert g["pair"]["same_code"],k
        assert not g["pair"]["unaudited"],k
        for row in g["rows"]:
            sessions.extend([row["thread"],row["judge"]])
    assert len(set(sessions))==len(sessions)==3+9*8
    return dict(model=MODEL,effort="medium",sessions=len(sessions),authors=authors,
        times_ms=dict(authors=read_json(HOME/"authors/status.json")["ms"],headers=a["header_ms"],
            initial=read_json(TRIAL/"initial.json")["ms"],holdout=read_json(TRIAL/"holdout.json")["ms"],
            followup=read_json(follow.BASE/"initial.json")["ms"]),
        version=p["book"],previous=p["feedback"],locked_before_nand=selected,followup=extra["memory"],
        cases=groups,summary=dict(discovery=table(initial),reserved=table(hold),primary=table(first),followup=table(later)),
        transitions={k:dict(Counter(t for g in v.values() for t in g["pair"]["transitions"])) for k,v in [("primary",first),("followup",later)]},
        production=False)

def main():
    report=audit_all()
    exports={HOME/"plan.json":"plan.json",TRIAL/"assignment.json":"assignment.json",
             HOME/"selection.json":"decision.json",follow.BASE/"plan.json":"followup-plan.json",
             follow.BASE/"assignment.json":"followup-assignment.json"}
    if sys.argv[1:]==["--export"]:
        OUT.mkdir(parents=True,exist_ok=True)
        assert not (OUT/"results.json").exists()
        for src,name in exports.items():
            (OUT/name).write_bytes(src.read_bytes())
        save(OUT/"results.json",report)
        files=[*(OUT/name for name in exports.values()),OUT/"results.json",OUT/"controls.json",OUT/"stability.json",
               *sorted(Path(__file__).resolve().parent.glob("truth_shift_*.py")),ROOT/"scripts/test-truth-shift.py"]
        save(OUT/"checksums.json",{path.relative_to(ROOT).as_posix():sha(path) for path in files})
    assert read_json(OUT/"results.json")==report
    assert all(sha(OUT/name)==sha(src) for src,name in exports.items())
    assert all(sha(ROOT/name)==value for name,value in read_json(OUT/"checksums.json").items())
    print("Verified",report["sessions"],report["transitions"])
if __name__=="__main__":
    main()
