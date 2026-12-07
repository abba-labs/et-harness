"""Test the same assignment protocol returning immutable evidence IDs instead of copying prose."""
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import run
from complete_readers import complete
from demand_select import select
from demand_trial import CASES, CONTROLS, OLD, SWAPS
from latency_warm import Server
from one_pass_score import result
from property_source import excerpts
from property_trial import write_case
from run import HERE, load, save


def main(root):
    dest=root/"by-id"
    (dest/"empty").mkdir(parents=True)
    save(dest/"freeze.json",dict(code={f:run.digest(HERE/f) for f in ("demand_ref.py","demand_select.py")},
            contract="Same tasks, roles, exact user span and same verified source. Return only task-scoped IDs."))
    trial=root.name.rsplit("-",1)[-1]
    os.environ["ET_KERNEL_TRIAL_ID"]=trial
    os.environ["WSLENV"]=":".join(x for x in (os.environ.get("WSLENV"),"ET_KERNEL_TRIAL_ID") if x)
    run.PG=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in run.PG]
    run.BASE=root/"template.json"
    run.subprocess.run([*run.PG,"start"],check=True)
    try:
        server=Server(dest)
        try:
            archived=[]
            original=load(OLD/"batch-1/selector-input.json")
            questions=json.loads(original["question"])
            group=[(n,dict(question=questions[str(i)],rows=load(OLD/"offers"/n/"input.json")["rows"]))
                   for i,n in enumerate(("frequency","watermark"))]
            for i in range(1,5):
                choices=select(server,dest/f"qspi-{i}",group,references_only=True)
                archived.extend(dict(rep=i,case=n,**c) for n,c in choices.items())
            save(dest/"qspi.json",archived)
            batches=[(rep,pair) for rep in (1,2) for pair in (SWAPS+CONTROLS if rep==1 else SWAPS)]
            with ThreadPoolExecutor(max_workers=3) as readers:
                pending=[]
                for i,(rep,pair) in enumerate(batches,1):
                    tasks={}
                    group=[]
                    for n in pair:
                        name=f"{n}-{rep}"
                        a=root/(name+"-plain")/"A"
                        t=load(root/"offers"/name/"input.json")
                        t["args"]=[load(a/f) for f in ("entries.json","submission.json","result.json")]
                        tasks[n]=t
                        group.append((n,dict(question={"用户任务":t["question"],"已核对的驱动原文":excerpts(t["args"][2],t["args"][1]["answer"])},rows=t["rows"])))
                    batch=dest/f"fresh-{i}"
                    choices=select(server,batch,group,references_only=True)
                    assert load(batch/"selector-input.json")==load(root/f"fresh-{i}-mapped"/"selector-input.json")
                    for n in pair:
                        d=write_case(root,f"{n}-{rep}","by-id",CASES[n],tasks[n],choices[n]["description"])
                        pending.append((readers.submit(complete,d),n,rep,d,choices[n]["issues"]))
                out=[]
                for future,n,rep,d,issues in pending:
                    future.result()
                    out.append(dict(case=n,repeat=rep,issues=issues,**result(d,CASES[n])))
                save(dest/"delivery.json",out)
        finally:server.close()
    finally:run.subprocess.run([*run.PG,"stop"],check=True)


if __name__=="__main__":main(Path(sys.argv[1]).resolve())
