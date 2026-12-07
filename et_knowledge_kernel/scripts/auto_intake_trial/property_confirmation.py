"""Run actual fresh engineering authors and readers on the two-field boundary."""
import os
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import run
import one_pass
from complete_readers import complete
from latency_warm import Server
from property_mixed import TASKS
from property_source import excerpts
from property_trial import OLD, offer, select_batch, write_case
from one_pass_score import result
from run import load, save


def main(root, recover_links=False):
    authors=root/"cross-file-delivery"
    dest=root/"cross-file-links" if recover_links else authors
    (dest/"empty").mkdir(parents=True)
    trial=root.name.rsplit("-",1)[-1]
    os.environ["ET_KERNEL_TRIAL_ID"]=trial
    os.environ["WSLENV"]=":".join(x for x in (os.environ.get("WSLENV"),"ET_KERNEL_TRIAL_ID") if x)
    os.environ["PYTHONIOENCODING"]="utf8"
    run.PG=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in run.PG]
    run.BASE=root/"template.json"
    shutil.copytree(OLD/"materials/QSPI",dest/"materials/QSPI")
    b="仅根据 ET6801 QSPI 正式记录，SSI 时钟 80 MHz、BAUDR 为 4，能推算多少 MHz？非 Controller 模式能否依赖发送启动水位？分别指出缺少依据的部分。"
    cases={n:dict(ip="QSPI",a=q,b=b,core=core) for n,(q,core) in TASKS.items()}
    save(dest/"freeze.json",dict(cases=cases,recover_links=recover_links,authors=str(authors),
                                 files={p.name:run.digest(p) for p in (dest/"materials/QSPI").iterdir()}))
    run.subprocess.run([*run.PG,"start"],check=True)
    try:
        cfg=one_pass.fresh(dest,cases["both"],dest/"input-QSPI")
        if not recover_links:
            with patch.object(one_pass,"CASES",cases),ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(lambda n:one_pass.authjob(dest,(n,1,"plain")),cases))
        tasks={}
        for n in cases:
            d=authors/(n+"-1-plain")
            tasks[n]=offer(dest,n,cfg,d/"A",(d/"user.txt").read_text(encoding="utf8"))
        server=Server(dest)
        try:
            with ThreadPoolExecutor(max_workers=3) as workers:
                pending=[]
                for i,names in enumerate((("names","both"),("frequency","watermark"))):
                    group=[]
                    for n in names:
                        t=tasks[n]
                        answer=t["args"][1]["answer"] if recover_links else None
                        group.append((n,dict(rows=t["rows"],question={"用户任务":t["question"],"已核对的驱动原文":excerpts(t["args"][2],answer)})))
                    decisions=select_batch(server,dest,dest/f"batch-{i}",group,"properties")
                    for n in names:
                        d=write_case(dest,n,"properties",cases[n],tasks[n],decisions[n]["description"])
                        pending.append((workers.submit(complete,d),n,d))
                out=[]
                for job,n,d in pending:
                    job.result()
                    out.append(dict(task=n,available=list(tasks[n]["rows"]),**result(d,cases[n])))
                save(dest/"delivery.json",out)
        finally:server.close()
    finally:run.subprocess.run([*run.PG,"stop"],check=True)


if __name__=="__main__":main(Path(sys.argv[1]).resolve(),"--recover-links" in sys.argv[2:])
