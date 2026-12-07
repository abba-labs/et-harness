"""Submit batch picks to each task's own isolated database, then run a fresh DB-only reader."""
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import run
import candidate
import candidate_v2
from complete_readers import complete
from one_pass import fresh
from one_pass_score import result
from run import load, save


def main(root):
    trial=root.name.rsplit("-",1)[-1]
    run.PG=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in run.PG]
    os.environ["ET_KERNEL_TRIAL_ID"]=trial
    os.environ["WSLENV"]=":".join(x for x in (os.environ.get("WSLENV"),"ET_KERNEL_TRIAL_ID") if x)
    run.BASE=root/"template.json"
    cases=load(root/"freeze.json")["cases"]
    reports=[]
    run.subprocess.run([*run.PG,"start"],check=True)
    try:
        with ThreadPoolExecutor(max_workers=3) as workers:
            pending=[]
            for decision in load(root/"batch/score.json"):
                name=decision["case"]
                if name=="wag":continue  # Historical control has seeded cards; selection-only replay.
                rep=decision["repeat"]
                case=cases[name]
                source=root/f"{name}-{rep}-signal"
                dest=root/"batch"/f"delivery-{name}-{rep}"
                cfg=fresh(root,case,dest)
                def receive(q,rows,folder,empty):
                    assert set(rows)==set(decision["available"])
                    assert set(decision["got"])<=set(rows)
                    return {k:"batched independent selection" for k in decision["got"]}
                with run.transport(cfg,"batch-"+str(rep),dest) as k,patch.object(candidate,"select",receive):
                    candidate_v2.deliver(cfg,k,load(source/"A/entries.json"),load(source/"A/submission.json"),
                                         load(source/"A/result.json"),(source/"user.txt").read_text(encoding="utf8"),
                                         dest,root/"empty")
                save(dest/"after.json",run.snapshot(cfg,dest))
                reader=load(source/"control/reader-config.json")
                empty=dest/"empty"
                empty.mkdir()
                reader.update(kernel=cfg["kernel"],workspace=str(empty),resources=[])
                save(dest/"reader-config.json",reader)
                (dest/"B.txt").write_text(case["b"],encoding="utf8")
                pending.append((workers.submit(complete,dest),dest,case,name,rep))
            for job,dest,case,name,rep in pending:
                job.result()
                evidence=result(dest,case)
                reports.append(dict(case=name,repeat=rep,**evidence))
        save(root/"batch/delivery.json",reports)
    finally:run.subprocess.run([*run.PG,"stop"],check=True)


if __name__=="__main__":
    main(Path(sys.argv[1]).resolve())
