"""Paired evidence-granularity trial; engineering A and B retain their existing interfaces."""
import json
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import run
import one_pass
import candidate
import candidate_v2
from complete_readers import complete
from latency_warm import Server, Trace
from one_pass_score import result
from run import HERE, TESTS, load, save


CASES=load(HERE/"property_cases.json")
OLD=TESTS/"one-pass-d9b66709"
GROUP=" 本次有多道独立问题。每个字段名前的编号指定所属问题。分别筛选，只能用属于同一编号的字段回答该题，最后汇总所选字段。"


def select_batch(server, root, dest, group, mode):
    dest.mkdir()
    questions,records,lookup={},{},{}
    for i,(name,task) in enumerate(group):
        questions[str(i)]=task["question"]
        for key,row in task["rows"].items():
            prefix=f"{i} | {key}"
            if mode=="properties":
                origin=row.get("origin",{})
                coords=origin.get("coordinates",[])
                local=coords[0]["field"] if len(coords)==1 else None
                identity=prefix+" | 名称及原文位置"
                anchor=f"{Path(origin['path']).name}:{origin['start']}" if "start" in origin else ""
                records[identity]=dict(text="；".join(x for x in (key,local,anchor) if x))
                lookup[identity]=(name,"reference",key)
                prefix+=" | 字段说明全文"
            records[prefix]=dict(text=row["text"])
            lookup[prefix]=(name,"description",key)
    def rpc(cmd,**opts):
        cmd=list(cmd)
        i=next(i for i,v in enumerate(cmd) if v.startswith("developer_instructions="))
        instruction=json.loads(cmd[i].split("=",1)[1])+GROUP
        cmd[i]="developer_instructions="+json.dumps(instruction,ensure_ascii=False)
        trace=Trace()
        server.select(trace,"warm",dest,dest,cmd,**opts)
        save(dest/"timeline.json",trace.events)
    start=time.perf_counter()
    with patch.object(candidate,"subprocess",SimpleNamespace(run=rpc)):
        selected=candidate.select(json.dumps(questions,ensure_ascii=False),records,dest,root/"empty")
    seconds=time.perf_counter()-start
    choices={name:{"reference":{},"description":{}} for name,_ in group}
    for item,reason in selected.items():
        name,scope,key=lookup[item]
        choices[name][scope][key]=reason
    save(dest/"batch.json",dict(choices=choices,seconds=seconds))
    return choices


def offer(root, name, cfg, author, question):
    dest=root/"offers"/name
    dest.mkdir(parents=True)
    rows={}
    def capture(q,eligible,folder,empty):
        rows.update(eligible)
        return {}
    args=[load(author/f) for f in ("entries.json","submission.json","result.json")]
    with run.transport(cfg,"observe",dest) as k,patch.object(candidate,"select",capture):
        candidate_v2.deliver(cfg,k,*args,question,dest,root/"empty")
    save(dest/"input.json",dict(question=question,rows=rows))
    return dict(question=question,rows=rows,args=args)


def write_case(root, name, mode, case, task, picked):
    dest=root/"delivery"/name/mode
    cfg=one_pass.fresh(root,case,dest)
    def select(q,rows,folder,empty):
        assert rows==task["rows"] and set(picked)<=set(rows)
        return picked
    with run.transport(cfg,"engineer",dest) as k,patch.object(candidate,"select",select):
        candidate_v2.deliver(cfg,k,*task["args"],task["question"],dest,root/"empty")
    save(dest/"after.json",run.snapshot(cfg,dest))
    (dest/"empty").mkdir()
    reader=dict(cfg,workspace=str(dest/"empty"),resources=[])
    for key in ("svd_file","svd_catalog","svd_bindings"):reader.pop(key,None)
    save(dest/"reader-config.json",reader)
    (dest/"B.txt").write_text(case["b"],encoding="utf8")
    return dest


def prepare(root,trial):
    os.environ["ET_KERNEL_TRIAL_ID"]=trial
    os.environ["WSLENV"]=":".join(x for x in (os.environ.get("WSLENV"),"ET_KERNEL_TRIAL_ID") if x)
    os.environ["PYTHONIOENCODING"]="utf8"
    run.PG=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in run.PG]
    cfg=load(run.BASE)
    cfg["kernel"]=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in cfg["kernel"]]
    cfg["kernel"].insert(cfg["kernel"].index("bash"),"ET_KERNEL_TRIAL_ID="+trial)
    run.BASE=root/"template.json"
    save(run.BASE,cfg)
    hashes={}
    for case in CASES.values():
        folder=root/"materials"/case["ip"]
        folder.mkdir(parents=True,exist_ok=True)
        for f in (run.SDK/f"DFP/Drivers/ET6x_Driver/Src/et6x_{case['driver']}.c",run.SDK/"Tools/RegGen/svd"/case["svd"]):
            shutil.copyfile(f,folder/f.name)
            hashes[str(f)]=run.digest(folder/f.name)
    save(root/"freeze.json",dict(cases=CASES,hashes=hashes,implementation=run.digest(Path(__file__)),
        comparator="Same inputs, same selection instructions, same verify and write. Name/location selection is citation-only.",
        gate="Full oracle fields, no extras, reader reuse or abstention. Include empty offers in end-to-end score."))


def execute(root):
    configs={ip:one_pass.fresh(root,c,root/("input-"+ip)) for ip,c in {v["ip"]:v for v in CASES.values()}.items()}
    jobs=[(name,rep,"plain") for rep in (1,2) for name in CASES]
    with patch.object(one_pass,"CASES",CASES),ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda j:one_pass.authjob(root,j),jobs))
    tasks={}
    for name,rep,_ in jobs:
        tag=f"{name}-{rep}"
        folder=root/(tag+"-plain")
        tasks[tag]=offer(root,tag,configs[CASES[name]["ip"]],folder/"A",(folder/"user.txt").read_text(encoding="utf8"))
    # Prior PFLASH/QSPI inputs use archived authenticated receipts only. No writes into the old databases.
    historical={}
    for name in ("software","status","fifo","joint"):
        folder=OLD/(name+"-1-signal")
        rows={}
        origins=load(folder/"A/result.json")["field_evidence"]
        data=load(folder/"control/selector-input.json")
        for field in data["fields"]:
            row=next((r for r in origins if r.get("field")==field["field"] and r.get("wording")=="identical"),{})
            rows[field["field"]]=dict(text=field["quote"],origin=row.get("origin",{}))
        historical[name]=dict(question=data["question"],rows=rows)
    server=Server(root)
    out=[]
    try:
        with ThreadPoolExecutor(max_workers=3) as readers:
            pending=[]
            for rep in (1,2):
                for i,group in enumerate((("clb-index","clb-permission","software"),("dflash-bytes","dflash-index","status"),
                                          ("fifo","joint"))):
                    group=[(n+"-"+str(rep),tasks[n+"-"+str(rep)]) if n in CASES else (n,historical[n]) for n in group]
                    for mode in (("whole","properties") if (rep+i)%2 else ("properties","whole")):
                        dest=root/f"batch-{rep}-{i}-{mode}"
                        choices=select_batch(server,root,dest,group,mode)
                        for name,task in group:
                            selected=choices[name]
                            if name in historical:continue
                            case=CASES[name.rsplit("-",1)[0]]
                            d=write_case(root,name,mode,case,task,selected["description"])
                            pending.append((readers.submit(complete,d),name,mode,d,case))
            for future,name,mode,d,case in pending:
                future.result()
                out.append(dict(case=name,mode=mode,**result(d,case)))
        save(root/"delivery.json",out)
    finally:server.close()


if __name__=="__main__":
    trial=uuid4().hex[:8]
    root=TESTS/("property-scope-"+trial)
    (root/"empty").mkdir(parents=True)
    prepare(root,trial)
    print(root,flush=True)
    run.subprocess.run([*run.PG,"start"],check=True)
    try:execute(root)
    finally:run.subprocess.run([*run.PG,"stop"],check=True)
