"""Re-evaluate the archived effect study without model or database calls."""
import json
from hashlib import sha256
from pathlib import Path
from statistics import mean
from unittest.mock import patch

from effect_trial import ROOT, OUT, AREA, collect, digest, read, save, paths, require, assess
from effect_audit import study, checks, reconsider, VERIFY
from effect_numbered import plans, evaluate, evidence, PROMPT

DOC=ROOT/"docs/evidence/feedback-effect"


def verify():
    cases=collect()
    plan=read(OUT/"freeze.json")
    extra=read(OUT/"contrast-freeze.json")
    audit=read(OUT/"audit.json")
    numbered=read(OUT/"numbered.json")
    sealed=read(OUT/"numbered-freeze.json")
    require(plan["cases"]==extra["cohorts"]==sealed["cohorts"]==digest(cases),"changed cases")
    require(digest(plan)==read(OUT/"summary.json")["frozen"],"changed initial plan")
    require(digest(extra)==read(OUT/"contrast.json")["plan"],"changed contrast")
    require(digest(read(OUT/"crossed-freeze.json"))==read(OUT/"crossed.json")["plan"],"changed crossed test")
    require(sealed["judge"]==digest(PROMPT) and sealed["audit"]==audit["prompt"]==digest(VERIFY),"prompt changed")
    require(digest(sealed)==numbered["plan"] and plans(cases).items()<=sealed["goals"].items(),"changed final plan")
    # Rebind each anonymous result to exactly the original text, model, task and tool-free session.
    calls={}
    for path in sorted(OUT.glob("*/complete.json")):
        folder=path.parent
        job=read(folder/"input.json")
        meta=read(path)
        require(digest(job)[:24]==folder.name==meta["id"],"review input mismatch")
        require(job["model"]=="gpt-6.1-terra" and job["effort"]=="medium","wrong model")
        require(meta["answer"]==read(folder/"result.json"),"review output mismatch")
        logs=sorted(folder.glob("host-*.jsonl"))
        events=[json.loads(l) for l in logs[-1].read_text(encoding="utf8").splitlines()]
        require([e["thread_id"] for e in events if e["type"]=="thread.started"]==[meta["thread"]],"thread drift")
        require(all(e["item"]["type"] in ("agent_message","reasoning","error") for e in events
                    if e.get("type")=="item.completed"),"unexpected tools")
        calls[meta["id"]]=dict(seconds=meta["seconds"],thread=digest(meta["thread"]),input=digest(job),
                              result=digest(meta["answer"]),host_sha256=sha256(logs[-1].read_bytes()).hexdigest())
    require(len({x["thread"] for x in calls.values()})==len(calls),"shared evaluator")
    def cached(prompt,material,schema):
        key=digest(dict(prompt=prompt,material=material,schema=schema,model="gpt-6.1-terra",effort="medium"))[:24]
        require(key in calls,"missing sealed session")
        return read(OUT/key/"complete.json")
    import effect_numbered as en
    import effect_audit as ea
    from effect_contrast import context_grade
    from effect_trial import grade
    rows=study()
    with patch("effect_trial.call",cached), patch("effect_audit.call",cached), patch("effect_numbered.call",cached):
        for mode,key,name,row in rows:
            case=cases[name]
            goals=[{k:v for k,v in g.items() if k in ("ref","claim","line","requires")} for g in row["findings"]]
            judge=grade if mode=="initial" else context_grade
            grades=[judge(case,goals,r["answer"]) for r in case["before"]+case["after"]]
            require(grades==row["grades"],"grade binding")
            original=assess(case["before"],case["after"],goals,[v["marks"] for v in grades])
            require(all(row[k]==v for k,v in original.items()),"verdict drift")
        items=checks(rows)
        require(audit["input"]==digest(items),"excerpt audit drift")
        for batch,stored in ((items,audit["reviews"]),(evidence(sealed["goals"],numbered["exams"]),numbered["reviews"])):
            todo=sorted(batch.items())
            expected={k:v for i in range(0,len(todo),4) for k,v in ea.audit(todo[i:i+4]).items()}
            require(stored==expected,"review linkage")
        require(audit["results"]==reconsider(cases,rows,audit["reviews"]),"audit result drift")
        controls=read(OUT/"contrast.json")["controls"]
        require(digest(controls)==sealed["controls"],"changed controls")
        for key,exam in numbered["exams"].items():
            case=cases[key if key!="controls" else "entry"]
            texts=([x["text"] for x in controls] if key=="controls" else
                   [r["answer"] for r in case["before"]+case["after"]])
            require(exam==en.exam(case,sealed["goals"][key],texts),"exam linkage")
    require(numbered["results"]==evaluate(cases,sealed["goals"],numbered["exams"],numbered["reviews"]),"final drift")
    def cost(ids):
        unique=set(ids)
        return dict(sessions=len(unique),seconds=round(sum(calls[k]["seconds"] for k in unique),3))
    given=read(OUT/"contrast.json")["given"]
    timings=dict(individual=cost(g["call"] for row in given.values() for g in row["grades"]),
                 batched=cost(numbered["exams"][k]["call"] for k in given),
                 final_audits=cost(r["call"] for r in numbered["reviews"].values()),total=cost(calls))
    readers={}
    for name,arms in paths().items():
        for label,folders in zip(("before","after"),arms):
            info=[]
            for folder,raw in zip(folders,cases[name][label]):
                m=read(folder/"metrics.json")
                info.append(dict(session=digest(raw["reader"]),ms=m["total_ms"],tool_calls=m["tool_calls"],
                                 first=len(raw["first"]),stock=len(raw["stock"]),
                                 cited_added=sorted(set(raw["used"]) & set(cases[name]["added"])),
                                 answer=raw["answer"],receipts={s:sha256((folder/s).read_bytes()).hexdigest() for s in
                                   ("context.json","metrics.json","search.jsonl","kernel.jsonl","result.json","host.jsonl")}))
            readers.setdefault(name,dict(task=cases[name]["before"][0]["task"],issues=cases[name]["issues"]))[label]=dict(
                average_ms=round(mean(r["ms"] for r in info),3),readers=info)
    ids={r["session"] for k in readers.values() for stage in ("before","after") for r in k[stage]["readers"]}
    require(ids.isdisjoint(x["thread"] for x in calls.values()),"judge overlaps with answerer")
    for run_id in ("3a720f86d1","8e37128259"):
        area=AREA/run_id
        p=read(area/"plan.json")
        require(digest(p)==read(area/"readers.json")["plan"],"reader manifest changed")
        for k,v in p["shelves"].items():
            shelf=read(area/(k+".shelf"))
            require(v==digest(shelf),"frozen inventory changed")
            records=read(area/k/"context.json")["records"]
            require({r["ref"] for r in records.values()}=={r["source_ref"] for r in shelf["current"]["proposals"]},
                    "first batch not complete")
    files=[ROOT/"adapters/project/feedback_effect.py",ROOT/"scripts/test-feedback-effect.py",
           *sorted(Path(__file__).parent.glob("effect_*.py"))]
    output=dict(model="gpt-6.1-terra",effort="medium",reader_count=len(ids),cost=timings,
                cohorts=readers,initial=read(OUT/"summary.json")["outcomes"],contrast=read(OUT/"contrast.json"),
                excerpt_audit=audit,crossed=read(OUT/"crossed.json"),numbered=numbered,objectives=sealed["goals"],
                automatic_release=False,signatures=calls,
                implementation={str(f.relative_to(ROOT)).replace("\\","/"):sha256(f.read_bytes()).hexdigest() for f in files})
    DOC.mkdir(parents=True,exist_ok=True)
    save(DOC/"results.json",output)
    print("readers",len(ids),"timing",timings)
    print("checks",[(k,v["feedback"]["paired_score"]) for k,v in numbered["results"].items() if k!="controls"])


if __name__=="__main__":
    verify()
