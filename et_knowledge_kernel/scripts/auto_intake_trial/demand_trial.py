"""Pair identical authors across internal selectors and independently query each resulting DB."""
import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

import one_pass
import property_trial
import run
from complete_readers import complete
from demand_select import select
from latency_warm import Server
from one_pass_score import result
from property_source import excerpts
from run import HERE, TESTS, load, save


CASES=load(HERE/"demand_cases.json")
READERS={
    "SYSC":"仅根据 ET6801 SYSC 正式记录：时钟选择位为 1 时系统计数器用哪个源？未限定容量的 2M PFlash 的 BANKSWAP 为 1 时两个 1M 区如何映射？分别给结论，缺证据时指出。",
    "CAN0":"仅根据 ET6801 CAN0 正式记录：warningStatus=1 时至少几个计数器达到什么限值？busOffStatus=1 时已经 Bus_Off 吗？请分别作答，有缺口就说明。",
}
for case in CASES.values():case["b"]=READERS[case["ip"]]
OLD=TESTS/"property-scope-b7f77f50"/"cross-file-links"
SWAPS=[("sys-bank","sys-clock"),("can-warning","can-off")]
CONTROLS=[("sys-names","sys-both"),("can-names","can-both")]


def call(server,root,name,arm,group):
    dest=root/f"{name}-{arm}"
    if arm=="mapped":return select(server,dest,group)
    return property_trial.select_batch(server,root,dest,group,"properties")


def archived(server,root):
    names=("frequency","watermark")
    original=load(OLD/"batch-1/selector-input.json")
    prompts=json.loads(original["question"])
    group=[(n,dict(question=prompts[str(i)],rows=load(OLD/"offers"/n/"input.json")["rows"])) for i,n in enumerate(names)]
    oracle=load(OLD/"freeze.json")["cases"]
    scores=[]
    for rep in range(4):
        for arm in (("whole","mapped") if rep%2 else ("mapped","whole")):
            prefix=f"qspi-{rep+1}"
            chosen=call(server,root,prefix,arm,group)
            if arm=="whole":assert load(root/(prefix+"-"+arm)/"selector-input.json")==original
            for n in names:
                scores.append(dict(task=n,repeat=rep+1,arm=arm,expected=oracle[n]["core"],got=list(chosen[n]["description"]),
                                   issues=chosen[n].get("issues",[])))
            save(root/"qspi.json",scores)


def execute(root):
    by_ip={c["ip"]:c for c in CASES.values()}
    configs={ip:one_pass.fresh(root,c,root/("input-"+ip)) for ip,c in by_ip.items()}
    batches=[(rep,pair) for rep in (1,2) for pair in (SWAPS+CONTROLS if rep==1 else SWAPS)]
    jobs=[(n,rep,"plain") for rep,pair in batches for n in pair]
    server=Server(root)
    try:
        with patch.object(one_pass,"CASES",CASES),ThreadPoolExecutor(max_workers=4) as authors:
            futures=[authors.submit(one_pass.authjob,root,j) for j in jobs]
            archived(server,root)
            for f in futures:f.result()
        results=[]
        with ThreadPoolExecutor(max_workers=3) as readers:
            pending=[]
            for i,(rep,pair) in enumerate(batches):
                tasks={}
                group=[]
                for n in pair:
                    name=f"{n}-{rep}"
                    a=root/(name+"-plain")
                    t=property_trial.offer(root,name,configs[CASES[n]["ip"]],a/"A",(a/"user.txt").read_text(encoding="utf8"))
                    tasks[n]=t
                    group.append((n,dict(rows=t["rows"],question={"用户任务":t["question"],
                        "已核对的驱动原文":excerpts(t["args"][2],t["args"][1]["answer"])})))
                for arm in (("whole","mapped") if i%2 else ("mapped","whole")):
                    chosen=call(server,root,f"fresh-{i+1}",arm,group)
                    for n in pair:
                        d=property_trial.write_case(root,f"{n}-{rep}",arm,CASES[n],tasks[n],chosen[n]["description"])
                        pending.append((readers.submit(complete,d),n,rep,arm,d,chosen[n].get("issues",[])))
            for f,n,rep,arm,d,issues in pending:
                f.result()
                results.append(dict(case=n,repeat=rep,arm=arm,issues=issues,**result(d,CASES[n])))
        save(root/"delivery.json",results)
    finally:server.close()


if __name__=="__main__":
    trial=uuid4().hex[:8]
    root=TESTS/("demand-"+trial)
    (root/"empty").mkdir(parents=True)
    with patch.object(property_trial,"CASES",CASES):property_trial.prepare(root,trial)
    freeze=load(root/"freeze.json")
    freeze.update(implementation={p:run.digest(HERE/p) for p in ("demand_trial.py","demand_select.py","demand_cases.json")},
                  comparator="Same A, code and SVD evidence; legacy properties vs per-requirement attribution",
                  gate="Zero extras and missing required fields, no invalid model bindings, isolated B reuses or abstains")
    save(root/"freeze.json",freeze)
    print(root,flush=True)
    run.subprocess.run([*run.PG,"start"],check=True)
    try:execute(root)
    finally:run.subprocess.run([*run.PG,"stop"],check=True)
