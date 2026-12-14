"""Counterbalanced blind replay on one immutable base snapshot per new driver.
Deduplicate identical treatments before sending any prompts. No use of grades in serving.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter
from random import Random
import traceback
import secrets
import subprocess
import sys

from cycle_features import AREA,HAL,ROOT,verified,digest,read_json,sha,save,derive,bundle,identity
from natural_transfer_run import model_check,mark,answer,elapsed
import discovery_readers

BATCH=AREA/"readers"


def pins():
    files=[Path(__file__),Path(discovery_readers.__file__),Path(__file__).with_name("cycle_features.py"),
           ROOT/"adapters/project/feedback_credit.py",AREA/"catalog.json",AREA/"plan.json",AREA/"probe-one/results.json"]
    return {p.relative_to(ROOT).as_posix():sha(p) for p in files}


def prepare():
    plan=verified()
    assert not any(read_json(AREA/"authors/status.json")["jobs"].values())
    table=read_json(AREA/"catalog.json")
    proof=derive(table["definitions"])
    assert proof==table["discovery"]
    folders=[HAL.parent/"Inc",HAL.parents[1]/"CMSIS/Include",HAL.parents[1]/"CMSIS/Device/ST/STM32F4xx/Include"]
    for macro in table["definitions"].values():
        f,=[d/macro["file"] for d in folders if (d/macro["file"]).is_file()]
        assert sha(f)==macro["sha"]
        assert "\n".join(f.read_text(encoding="utf-8-sig").splitlines()[macro["start"]-1:macro["end"]])==macro["quote"]
    BATCH.mkdir()
    run=dict(pins=pins(),cases={},counterexample=proof,
        credit="Evaluate evidence separately from answer and errors. Two independent improvements required. Scope and version mandatory. Freeze the history-based arm for all blind tests. Additionally replay decisions in chronological order; any major error or lost point on the proposed variant disables that variant. A tie cannot establish learning beyond the fixed baseline.")
    for i,(ip,task) in enumerate(plan["cases"].items()):
        f=BATCH/ip
        (f/"empty").mkdir(parents=True)
        original=AREA/"authors"/ip
        record=read_json(original/"done.json")
        assert record["shelf"]==sha(original/"shelf.json") and record["submission"]==sha(original/"A/submission.json")
        a_cfg=read_json(original/"A.json")
        src=read_json(original/"shelf.json")
        assert src["task"]==task["question"] and task["ref"] in record["stock"]
        assert record["stock"][task["ref"]]==task["points"][0]["body_hash"]
        groups={}
        base={k:a_cfg[k] for k in ("peripherals","project","source","code_pins")}
        costs={}
        for arm in plan["arms"]:
            t=perf_counter()
            snapshot,extra=bundle(src,task,table["definitions"],arm,proof["memory"])
            costs[arm]=elapsed(t)
            base["code_pins"].update(extra)
            sig=digest(snapshot)
            groups.setdefault(sig,dict(arms=[],shelf=snapshot))["arms"].append(arm)
        assert digest(bundle(src,task,table["definitions"],"feedback",{})[0])==digest(src)
        # Same tasks, lookup, data and source versions for each arm. No model sees the arm name.
        save(f/"rubric.json",{ip:[p["goal"] for p in task["points"]]})
        (f/(ip+".txt")).write_text(task["question"],encoding="utf8")
        order=list(groups)
        Random(29893+i).shuffle(order)
        jobs={}
        for sig in order+list(reversed(order)):
            tag=secrets.token_hex(8)
            save(f/(tag+".shelf"),groups[sig]["shelf"])
            jobs[tag]=dict(shelf=sig,arms=groups[sig]["arms"])
        run["cases"][ip]=dict(jobs=jobs,base=base,cost_ms=costs,author=sha(original/"done.json"))
    save(BATCH/"assignment.json",run)
    (BATCH/"assignment.sha256").write_text(sha(BATCH/"assignment.json"))
    print("frozen",[(k,len(v["jobs"])) for k,v in run["cases"].items()],flush=True)


def assignment():
    assert not sys.flags.optimize
    assert sha(BATCH/"assignment.json")== (BATCH/"assignment.sha256").read_text().strip()
    run=read_json(BATCH/"assignment.json")
    assert pins()==run["pins"]
    return run


def run_one(ip):
    task=verified()["cases"][ip]
    group=assignment()["cases"][ip]
    path=BATCH/ip
    t=perf_counter()
    answers={}
    for i,(tag,item) in enumerate(group["jobs"].items()):
        shelf=path/(tag+".shelf")
        assert digest(read_json(shelf))==item["shelf"]
        cfg=dict(group["base"],workspace=str(path/"empty"),
                 kernel=[sys.executable,"-B",str(Path(discovery_readers.__file__).resolve()),"--serve",str(shelf)])
        result=answer(path,cfg,task["question"],tag)
        assert digest(read_json(shelf))==item["shelf"]
        answers[tag]=dict(arm=item["arms"][0],order=i,thread=model_check(path/tag,"project_knowledge"),**result)
        save(path/"answers.json",answers)
    (path/"grading/empty").mkdir(parents=True)
    grades={}
    for tag in sorted(answers):
        grades[tag]=mark(path,ip,tag)
        save(path/"grades.json",grades)
    assignment()
    save(path/"done.json",dict(ms=elapsed(t),grades=sha(path/"grades.json"),answers=sha(path/"answers.json")))


def run():
    prepare()
    start=perf_counter()
    def worker(ip):
        path=BATCH/ip
        with (path/"worker.log").open("wb") as f:
            p=subprocess.run([sys.executable,"-B","-X","utf8",str(Path(__file__).resolve()),ip],
                    cwd=ROOT,stdout=f,stderr=subprocess.STDOUT)
        print(ip,p.returncode,flush=True)
        return p.returncode
    names=list(assignment()["cases"])
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=dict(zip(names,pool.map(worker,names)))
    save(BATCH/"status.json",dict(ms=elapsed(start),codes=codes))
    assert not any(codes.values())


if __name__=="__main__":
    if sys.argv[1:]==["--run"]:
        run()
    else:
        ip=sys.argv[1]
        assert ip in verified()["cases"]
        try:
            run_one(ip)
        except Exception:
            (BATCH/ip/"error.txt").write_text(traceback.format_exc(),encoding="utf8")
            raise
