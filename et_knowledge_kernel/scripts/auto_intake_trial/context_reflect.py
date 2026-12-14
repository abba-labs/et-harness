"""Separate feedback-derived changes from natural regeneration; blind holdout has no path to either writer."""
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
from pathlib import Path
from copy import deepcopy
from statistics import median
from unittest.mock import patch
from context_experiment import (LAB,PROMPT,ARCHIVE,OUT,spec,inputs,digest,read_json,lock,locked,sha,save,
       elapsed,ids,SYMBOL,MODEL,synth,CHIP,sys,model_check)
from context_readers import verify,code
from utility_outcomes import grade
from cycle_audit import verify_source

REVISE=PROMPT+"""
现在你有一次改写机会。给出前版程序和一批新任务记录，有些批次能观察到实际交付、独立执行结果及成本，有些只能看到前版的决定。请自行推断问题并写出完整改进程序。之后只在其他没见过的任务上比较。不要写死任何完整样例。执行结果中 pass 表示提交的函数通过独立测例，missing 表示没交函数，wrong 表示已交函数但测错，unscored 表示暂时不能评价。"""
def audit(wave):
    p=spec()
    g=verify(wave)
    c,s,table,_=inputs()
    folder=LAB/wave
    reference=locked(LAB/"oracle.json")
    assert reference["runs"][0]==reference["runs"][1] and reference["source"]==sha(LAB/"probe/ref.c")
    status=locked(folder/"status.json")
    assert set(g["jobs"])==set(status["codes"]) and not any(status["codes"].values())
    rows={}
    for tag,j in g["jobs"].items():
        path=folder/tag
        view=read_json(folder/(tag+".shelf"))
        item=p["tasks"][j["key"]]
        assert item["wave"]==wave and view["task"]==item["task"] and digest(view)==j["fp"]
        raw=deepcopy(view)
        raw["task"]=s["task"]
        defs=ids(raw)[SYMBOL].pop("macro_definitions",[])
        used=[m["symbol"] for m in defs]
        assert raw==s and all(m["build"]==CHIP+", USE_RTOS=0" for m in defs)
        assert all(g["items"][j["key"]]["methods"][name]["selected"]==used for name in j["methods"])
        verify_source({n:table[n] for n in used})
        row=grade(folder,tag,view,c["ref"],table,item["fn"],reference["rows"][item["kind"]])
        m=read_json(path/"reader/metrics.json")
        assert m["explicit_nodes"]==[c["node"]] and row["sent"]["target_seen"] and row["sent"]["symbols"]==used
        assert len(m["token_usage"])==1
        row.update(j,count=len(used),usage=m["token_usage"][0],ok=row["correct"] and row["cited"] and row["status"]=="answered")
        rows[tag]=row
    assert len({x["thread"] for x in rows.values()})==len(rows)
    return dict(plan={k:v for k,v in g.items() if k!="cfg"},rows=rows,status=status)

def feedback(report):
    base=read_json(LAB/"initial/input.json")
    assert sha(LAB/"initial/input.json")==spec()["inputs"]["initial"]
    base["previous"]=code("initial")
    base["reviews"]=[]
    for key,item in report["plan"]["items"].items():
        record=dict(task=spec()["tasks"][key]["task"],decision=item["choices"]["initial"]["id"],observations=[])
        for row in report["rows"].values():
            if row["key"]!=key:continue
            record["observations"].append(dict(material=row["sent"]["symbols"],chars=item["methods"][row["methods"][0]]["chars"],
                first_choice="initial" in row["methods"],status=row["status"],tested=row["score"]["label"],
                reference_seen=row["cited"],answer_if_failed=None if row["ok"] else row["answer"][:450],ms=row["ms"],calls=row["calls"]))
        base["reviews"].append(record)
    return base

def prepare():
    assert not (LAB/"holdout").exists()
    report=audit("discovery")
    lock(LAB/"discovery/report.json",report)
    data=feedback(report)
    hidden=deepcopy(data)
    for item in hidden["reviews"]:
        item.pop("observations")
    info={}
    for role,obj in [("revision",data),("masked",hidden)]:
        dest=LAB/role
        (dest/"empty").mkdir(parents=True)
        save(dest/"input.json",obj)
        info[role]=sha(dest/"input.json")
        lock(dest/"input-proof.json",dict(study=sha(LAB/"discovery/report.json"),input=info[role],prompt=digest(REVISE),code=sha(Path(__file__))))
    # Do not rank generations by the holdout. Only revision is primary. Masked is a separate control.
    with patch.multiple(synth,HOME=LAB,PROMPT=REVISE),patch.object(synth,"spec",lambda:dict(inputs=info)):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(synth.generate,info))
    for side,result in zip(info,results):
        lock(LAB/side/"receipt.json",dict(result,prompt=digest(REVISE)))

if __name__=="__main__":
    if len(sys.argv)==1:
        prepare()
    elif sys.argv[1]=="audit":
        result=audit("holdout")
        lock(LAB/"holdout/report.json",result)
        for r in result["rows"].values():
            print(r["key"],r["methods"],r["count"],r["score"]["label"],r["status"],round(r["ms"]))
