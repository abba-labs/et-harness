"""After the blind trial, replay the corrected target recognizer without reusing any B answer."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import sys

import fact_policy_score as scoring
import fact_policy_trial as trial
from manual_prose_replay import load, save, snapshot

OUTPUT=trial.OUT/"revision"
FIRST=trial.OUT


def seal():
    hashes={}
    for p in (trial.ROOT/"adapters/project").glob("*.py"):
        hashes[str(p)]=trial.host.sha(p)
    for p in (Path(__file__),Path(trial.__file__),Path(scoring.__file__)):
        hashes[str(p.resolve())]=trial.host.sha(p)
    for stage,names,arms in (("core",list(trial.cases_for("core")),["current","safe"]),
                             ("fsi",["board"],["current","learned"])):
        folder=OUTPUT/stage
        folder.mkdir(parents=True)
        original=FIRST/stage
        for name in ["rubric.json",*(n+".txt" for n in names)]:
            (folder/name).write_bytes((original/name).read_bytes())
            hashes[str(folder/name)]=trial.host.sha(folder/name)
        save(folder/"protocol.json",dict(cases=names,arms=arms,repeats=2,workers=2,
            status="post-discovery regression; retain original blind results; do not pool or promote",
            criteria="core original thresholds; FSI board: generic acronyms no longer trigger target_gap, baseline evidence/permissions and board answer retained"))
    (OUTPUT/"core/callee-training.json").write_bytes((FIRST/"core/callee-training.json").read_bytes())
    save(OUTPUT/"hashes.json",hashes)


def run():
    assert all(trial.host.sha(Path(p))==h for p,h in load(OUTPUT/"hashes.json").items())
    trial.OUT=OUTPUT
    first_fsi,=[r for r in (FIRST/"fsi").glob("run-*") if (r/"integrity.json").exists()]
    for stage,archive in (("core",trial.OLD),("fsi",first_fsi)):
        folder=OUTPUT/stage
        trial.host.OUT=folder
        target=folder/("run-"+os.environ["ET_KERNEL_MANAGED_TRIAL"])
        target.mkdir()
        protocol=load(folder/"protocol.json")
        arms,cfg=trial.prepare(stage,target,archive)
        frozen=load(archive/"inventory.json")
        assert load(target/"inventory.json")==frozen
        rows=[]
        for rep in (1,2):
            for case in protocol["cases"]:
                order=protocol["arms"] if rep==1 else protocol["arms"][::-1]
                with ThreadPoolExecutor(max_workers=2) as pool:
                    group=[pool.submit(trial.host.read_once,target,cfg,
                        arms["learned"] if stage=="core" and a=="safe" else arms[a],
                        dict(case=case,repeat=rep,narrow=False),a) for a in order]
                    result=[f.result() for f in group]
                rows+=result
                save(target/"runs.json",rows)
                assert snapshot(cfg,target)["proposals"]==frozen
                print(stage,case,rep,[(r["arm"],r["valid"],r.get("context")) for r in result],flush=True)
        save(target/"integrity.json",dict(readers=len(rows),same_stock=True))
    assert all(trial.host.sha(Path(p))==h for p,h in load(OUTPUT/"hashes.json").items())


def grade():
    scoring.OUT=OUTPUT
    scoring.evaluate("core")
    folder=OUTPUT/"fsi"
    run,=[d for d in folder.glob("run-*") if (d/"integrity.json").exists()]
    rows=load(run/"runs.json")
    scores=scoring.grades(folder,run,rows)
    details=[]
    for row in rows:
        if row["valid"]:
            folder_run=run/row["id"]
            route=load(folder_run/"route.json")
            s=scores[row["id"]]
            row.update(marks=[s[f"f{i}"]["ok"] for i in (1,2,3)],hard=s["hard_errors"],
                       unsupported=s["unsupported"],slots=(route.get("coverage") or {}).get("prefetch",{}).get("slots"),
                       first_hash=trial.host.sha(folder_run/"context.json"))
        details.append(row)
    pairs=[{r.get("first_hash") for r in details if r["repeat"]==n} for n in (1,2)]
    save(folder/"acceptance.json",dict(rows=details,same_first=all(len(p)==1 and None not in p for p in pairs),
        all_full=all(r["valid"] and all(r["marks"]) and not r["hard"] and not r["unsupported"] for r in details)))


if __name__=="__main__":
    {"seal":seal,"run":run,"grade":grade}[sys.argv[1]]()
