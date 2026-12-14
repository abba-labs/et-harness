"""Diagnostic crossed checks: when two tasks add the same source, swap their frozen probes."""
import sys
from concurrent.futures import ThreadPoolExecutor
from effect_trial import collect, OUT, assess, digest, read, save, require
from effect_contrast import context_grade


def challenges(cases, frozen):
    tests={}
    for donor,obj in sorted(frozen["auto"].items()):
        source=cases[donor]
        for name,dest in sorted(cases.items()):
            if dest["added"]!=source["added"] or not obj["goals"]:
                continue
            if dest["before"][0]["task"]==source["before"][0]["task"]:
                continue
            support={r for g in obj["goals"] for r in [g["ref"],*g.get("requires",())]}
            def identical(ref):
                return dest["after"][0]["stock"].get(ref)==source["after"][0]["stock"].get(ref)
            if all(identical(r) for r in support):
                tests[f"{donor}_to_{name}"]=dict(task=name,donor=donor,goals=obj["goals"])
    return tests


def run():
    cases=collect()
    frozen=read(OUT/"contrast-freeze.json")
    require(digest(cases)==frozen["cohorts"],"changed evidence")
    tests=challenges(cases,frozen)
    print("crossed",list(tests),flush=True)
    if "--run" not in sys.argv:
        return
    plan=OUT/"crossed-freeze.json"
    if plan.exists():
        require(read(plan)==tests,"changed probes")
    else:
        save(plan,tests)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs={}
        for key,item in tests.items():
            case=cases[item["task"]]
            jobs[key]=[pool.submit(context_grade,case,item["goals"],r["answer"])
                       for r in case["before"]+case["after"]]
        results={}
        for key,item in tests.items():
            case=cases[item["task"]]
            grades=[f.result() for f in jobs[key]]
            row=assess(case["before"],case["after"],item["goals"],[g["marks"] for g in grades])
            results[key]=dict(**row,grades=grades)
            print(key,row["verdict"],[g["states"] for g in row["findings"]],flush=True)
    save(OUT/"crossed.json",dict(plan=digest(tests),outcomes=results))


if __name__=="__main__":
    run()
