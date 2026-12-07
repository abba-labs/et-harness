"""Paired, isolated A/B trial. No production host import points to this module."""
import copy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import run
import confirmed
import candidate
import candidate_v2
from latency_warm import Server,Trace
from complete_readers import complete
from run import HERE,ROOT,TESTS,load,save

CASES=load(HERE/"one_pass_cases.json")
FOCUS={"description":"本答案直接回答用户问题所用的核心硬件字段。可填已有字段标识或实际 SVD 文件名:定义行号；仅背景省略，无核心硬件事实可填空，不确定可填 null。",
       "anyOf":[{"type":"null"},{"type":"array","items":{"type":"string"}}]}

def one_author(arm,cfg,task,dest,actor):
    schema=copy.deepcopy(confirmed.host.SCHEMA)
    if arm=="signal":
        schema["properties"]["focus"]=FOCUS
        schema["required"].append("focus")
    def collect_only(self,entries,keys):
        return [dict(key=k,status="staged") for k in keys]
    with patch.object(confirmed.host,"SCHEMA",schema),patch.object(confirmed.host.ProjectPlugin,"finish",collect_only):
        return confirmed.one(cfg,task,dest,actor)

def choose(signal,rows,entries,held):
    if not rows:return "empty",{}
    if not isinstance(signal,list) or held:return "review",{}
    picked=set()
    for token in signal:
        if token in rows:
            picked.add(token)
            continue
        if entries.get(token,{}).get("kind")=="knowledge":continue
        match=re.fullmatch(r"(.+\.svd):(\d+)",token,re.I)
        if not match:return "review",{}
        matches=[]
        for key,row in rows.items():
            origin=row.get("origin",{})
            if (Path(origin.get("path","")).name==Path(match[1]).name and
                    origin.get("start")==int(match[2])):matches.append(key)
        if len(matches)!=1:return "review",{}
        picked.add(matches[0])
    if picked!=set(rows):return "review",{}
    return "direct",{key:"A selected unique verified evidence" for key in picked}

def fresh(root,case,dest):
    files=sorted((root/"materials"/case["ip"]).iterdir(),key=lambda p:p.suffix)
    return run.database(dest,case["ip"],files)

def authjob(root,job):
    name,rep,arm=job
    c=CASES[name]
    folder=root/f"{name}-{rep}-{arm}"
    folder.mkdir()
    cfg=root/("input-"+c["ip"])/"config.json"
    question=f"请打开 {(root/'materials'/c['ip']).as_posix()} 里的资料，先读驱动，再用 SVD 核对，附两个文件的行号。"+c["a"]
    task=folder/"user.txt"
    task.write_text(question,encoding="utf8")
    with (folder/"author.stdout").open("wb") as out,(folder/"author.stderr").open("wb") as err:
        rc=subprocess.run([sys.executable,"-B",__file__,"author",arm,str(cfg),str(task),str(folder/"A"),f"engineer-{rep}"],
                          stdout=out,stderr=err).returncode
    save(folder/"author-status.json",dict(rc=rc))
    if not (folder/"A/result.json").exists():raise RuntimeError(f"Missing author result at {folder}")
    print("author",folder.name,rc,flush=True)

def process(root,job,server):
    name,rep,arm=job
    case=CASES[name]
    d=root/f"{name}-{rep}-{arm}"
    a=d/"A"
    response=load(a/"submission.json")
    entries=load(a/"entries.json")
    result=load(a/"result.json")
    question=(d/"user.txt").read_text(encoding="utf8")
    decision={}
    live_seconds=0
    def measured(q,rows,dest,empty):
        nonlocal live_seconds
        held=result.get("warnings") or any(r["status"]!="identified" or r.get("wording")!="identical" for r in result["field_evidence"])
        route,picked=choose(response.get("focus"),rows,entries,held)
        decision.update(route=route,focus=response.get("focus"),picked=picked,eligible=list(rows))
        def rpc(cmd,**opts):
            trace=Trace()
            server.select(trace,"warm",dest,dest,cmd,**opts)
            save(dest/"selector-timeline.json",trace.events)
        t=time.perf_counter()
        with patch.object(candidate,"subprocess",SimpleNamespace(run=rpc)):
            selected=ordinary_select(q,rows,dest,empty)
        live_seconds=time.perf_counter()-t
        decision["control"]=selected
        return selected
    ordinary_select=candidate.select
    def deliver(treatment,selector):
        dest=d/treatment
        cfg=fresh(root,case,dest)
        t=time.perf_counter()
        with run.transport(cfg,f"engineer-{rep}",dest) as k,patch.object(candidate,"select",selector):
            candidate_v2.deliver(cfg,k,entries,response,result,question,dest,root/"empty")
            elapsed=time.perf_counter()-t
        state=run.snapshot(cfg,dest)
        save(dest/"after.json",state)
        return cfg,elapsed
    cfg,full_seconds=deliver("control",measured)
    reader_jobs=[]
    def prepare_b(dest,cfg):
        workspace=dest/"empty"
        workspace.mkdir()
        cfg=dict(cfg,workspace=str(workspace),resources=[])
        for k in ("svd_catalog","svd_file","svd_bindings"):cfg.pop(k,None)
        save(dest/"reader-config.json",cfg)
        (dest/"B.txt").write_text(case["b"],encoding="utf8")
        reader_jobs.append(dest)
    prepare_b(d/"control",cfg)
    if arm=="signal":
        def routed(q,rows,dest,empty):
            assert list(rows)==decision["eligible"]
            held=result.get("warnings") or any(r["status"]!="identified" or r.get("wording")!="identical" for r in result["field_evidence"])
            route,picked=choose(response["focus"],rows,entries,held)
            assert (route,picked)==(decision["route"],decision["picked"])
            return decision["control"] if route=="review" else picked
        alt,db_seconds=deliver("hybrid",routed)
        prepare_b(d/"hybrid",alt)
        decision.update(hybrid_db_s=db_seconds,hybrid_s=db_seconds+(live_seconds if decision["route"]=="review" else 0))
    decision.update(control_s=full_seconds,selector_s=live_seconds,called=bool(decision["eligible"]))
    save(d/"pair.json",decision)
    print("handoff",d.name,decision["route"],flush=True)
    return reader_jobs

def main():
    trial=uuid4().hex[:8]
    root=TESTS/("one-pass-"+trial)
    root.mkdir()
    (root/"empty").mkdir()
    os.environ["ET_KERNEL_TRIAL_ID"]=trial
    os.environ["WSLENV"]=":".join(v for v in (os.environ.get("WSLENV",""),"ET_KERNEL_TRIAL_ID") if v)
    os.environ["PYTHONIOENCODING"]="utf8"
    run.PG=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in run.PG]
    cfg=load(run.BASE)
    cfg["kernel"]=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in cfg["kernel"]]
    cfg["kernel"].insert(cfg["kernel"].index("bash"),"ET_KERNEL_TRIAL_ID="+trial)
    run.BASE=root/"template.json"
    save(run.BASE,cfg)
    hashes={}
    for c in CASES.values():
        p=root/"materials"/c["ip"]
        p.mkdir(parents=True,exist_ok=True)
        for f in (run.SDK/f"DFP/Drivers/ET6x_Driver/Src/et6x_{c['driver']}.c",run.SDK/"Tools/RegGen/svd"/c["svd"]):
            shutil.copyfile(f,p/f.name)
            hashes[str(f)]=run.digest(p/f.name)
    jobs=[]
    for rep in (1,2):
        for i,n in enumerate(CASES):
            arms=["signal","plain"] if (rep+i)%2 else ["plain","signal"]
            jobs.extend((n,rep,arm) for arm in arms)
    save(root/"freeze.json",dict(cases=CASES,files=hashes,jobs=jobs,code=run.digest(Path(__file__)),schema=FOCUS,
        score="Verified original reads; exact core, no other card; B must cite formal cards and meet expected answer. No extra calls for empty pool; fallback for unconfirmed choice. Report A time as well."))
    print(root,flush=True)
    subprocess.run([*run.PG,"start"],check=True)
    try:
        for c in {v['ip']:v for v in CASES.values()}.values():fresh(root,c,root/("input-"+c["ip"]))
        with ThreadPoolExecutor(max_workers=4) as ex:list(ex.map(lambda j:authjob(root,j),jobs))
        server=Server(root)
        try:
            with ThreadPoolExecutor(max_workers=3) as readers:
                pending=[]
                for j in jobs:pending.extend(readers.submit(complete,d) for d in process(root,j,server))
                for future in pending:future.result()
        finally:server.close()
    finally:subprocess.run([*run.PG,"stop"],check=True)

if __name__=="__main__":
    if sys.argv[1:2]==["author"]:sys.exit(one_author(*sys.argv[2:]))
    main()
