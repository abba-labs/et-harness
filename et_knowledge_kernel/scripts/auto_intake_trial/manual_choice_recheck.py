"""Follow-up: freeze the two independent misses; compare selected fallback against the old gate."""
import sys,subprocess,secrets
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from time import perf_counter
from manual_choice_run import (AREA,BATCH,ROOT,save,read_json,digest,sha,elapsed,verify,answer,mark,model_check,discovery_readers)
from manual_choice_plan import PROOF
from manual_choice_audit import produce,inspect
from manual_choice_select import paired,outcomes

HERE=AREA/"replay"
DEST=PROOF/"recheck.json"

def freeze():
    original=produce()
    plan,pre,assignment=verify()
    choice=original["choice"]["preferred"]
    assert choice!="hold"
    misses=[x for x in original["variants"] if not x["gate"]["history"] and x["gate"][choice] and
            original["cases"][x["key"]]["paired"]["feedback"]=="retain"]
    assert misses
    HERE.mkdir()
    manifest=dict(parent=digest(original),strategy=choice,code=sha(Path(__file__)),scopes={},
                  purpose="All missed reformulations with repeatable measured benefit now covered by candidate; diagnostic only. No unseen IP claim.")
    for i,item in enumerate(misses):
        case=item["key"]
        d=HERE/str(i)/case
        (d/"empty").mkdir(parents=True)
        group=assignment["tasks"][case]
        task=pre["jobs"][case]
        (d/(case+".txt")).write_text(item["q"],encoding="utf8")
        save(d/"rubric.json",{case:task["goals"]})
        jobs={}
        order=[True,False] if i%2 else [False,True]
        for with_page in order+order[::-1]:
            tag=secrets.token_hex(8)
            base=next(t for t,v in group["order"].items() if v["with_manual"]==with_page)
            shelf=read_json(BATCH/case/(base+".shelf"))
            assert digest(shelf)==group["order"][base]["digest"]
            shelf["task"]=item["q"]
            save(d/(tag+".shelf"),shelf)
            jobs[tag]=dict(with_manual=with_page,digest=digest(shelf))
        manifest["scopes"][str(i)]=dict(case=case,item=item,order=jobs)
    save(HERE/"manifest.json",manifest)
    (HERE/"seal").write_text(sha(HERE/"manifest.json"))
    return manifest

def check():
    assert sha(HERE/"manifest.json")== (HERE/"seal").read_text()
    data=read_json(HERE/"manifest.json")
    assert sha(Path(__file__))==data["code"]
    return data

def work(i):
    ticket=check()["scopes"][i]
    _,pre,assignment=verify()
    case=ticket["case"]
    d=HERE/i/case
    answers={}
    grades={}
    t=perf_counter()
    for idx,(tag,job) in enumerate(ticket["order"].items()):
        shelf=d/(tag+".shelf")
        assert digest(read_json(shelf))==job["digest"]
        cfg=dict(assignment["tasks"][case]["base"],workspace=str(d/"empty"),
                 kernel=[sys.executable,"-B",str(Path(discovery_readers.__file__).resolve()),"--serve",str(shelf)])
        result=answer(d,cfg,ticket["item"]["q"],tag)
        answers[tag]=dict(arm="masked",order=idx,thread=model_check(d/tag,"project_knowledge"),**result)
        save(d/"answers.json",answers)
    (d/"grading/empty").mkdir(parents=True)
    for tag in sorted(answers):
        grades[tag]=mark(d,case,tag)
        save(d/"grades.json",grades)
    save(d/"done.json",dict(ms=elapsed(t),answers=sha(d/"answers.json"),grades=sha(d/"grades.json")))

def summary():
    data=check()
    original=produce()
    assert digest(original)==data["parent"]
    details=[]
    sessions=[]
    for i,ticket in data["scopes"].items():
        plan,pre,a=verify()
        case=ticket["case"]
        pre["jobs"][case]["q"]=ticket["item"]["q"]
        group=a["tasks"][case]
        group["order"]=ticket["order"]
        group["predicted"]=ticket["item"]["gate"]
        result,_=inspect(case,plan["cases"][pre["jobs"][case]["ip"]],pre,a,sessions,[],False,root=HERE/i)
        details.extend(result["readers"])
    assert len(set(sessions))==len(sessions)==len(details)*2
    old_sessions=set()
    for path in [*BATCH.glob("*/answers.json"),*BATCH.glob("*/grades.json")]:
        old_sessions.update(r["thread"] for r in read_json(path).values())
    assert old_sessions.isdisjoint(sessions)
    return dict(freeze=data,threads=len(sessions),answers=details,
                history=outcomes([r for r in details if not r["manual"]]),
                fallback=outcomes([r for r in details if r["manual"]]),
                wall_ms=read_json(HERE/"status.json")["ms"],production=False)

def run():
    data=freeze()
    print("Sealed",data["strategy"],len(data["scopes"]),sha(HERE/"manifest.json"),flush=True)
    def launch(i):
        with (HERE/i/"worker.log").open("wb") as log:
            p=subprocess.run([sys.executable,"-B","-X","utf8",__file__,i],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
        return p.returncode
    start=perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=list(pool.map(launch,data["scopes"]))
    save(HERE/"status.json",dict(codes=codes,ms=elapsed(start)))
    assert not any(codes)
    assert not DEST.exists()
    result=summary()
    save(DEST,result)
    print(result["history"],result["fallback"])
if __name__=="__main__":
    if sys.argv[1:]==["--run"]:
        run()
    elif sys.argv[1:]==["--check"]:
        assert summary()==read_json(DEST)
        print("replay verified")
    else:
        work(sys.argv[1])
