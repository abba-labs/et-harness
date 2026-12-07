"""Run the frozen CORE_SC replay or the ET6003 FSI holdout on a disposable PostgreSQL disk."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from random import Random
from time import perf_counter
import json
import os
import re
import subprocess
import sys

import feedback_transfer_coresc as host
from feedback_attribution import locate
from manual_prose_replay import check_disk, load, pg_base, pg_sql, save, snapshot
from project_plugin import linked_callees
from run_codex import Kernel

ROOT=host.ROOT
OUT=ROOT/".local/tests/fact-policy-20261207"
OLD=host.OUT/"trial-fffbdb1d"
FSI=Path("D:/lihuan/vibe_code/code/SDK/git/6003/et6003-verification/DFP")
FSI_FILES=[FSI/"Drivers/ET6x_Driver/Inc/et6x_fsi.h",FSI/"Drivers/ET6x_Driver/Src/et6x_fsi.c",FSI/"Test/FPGATest/FSI/fsi.c"]
FSI_CASES={
 "flush":("维护 ET6003 FSI，FSI_executeTxFlushSequence 的输入限制和启动、停止、等待顺序是什么？启动和停止实际向哪个寄存器写了什么？",
    ["限制 prescalar <= 0xFFU；先启动，等待 2U * prescalar，再停止。",
     "启动写 FSITX 的 TX_MASTER_CTRL，移位的控制钥匙与 FLUSH 掩码按位或。",
     "停止仍写 TX_MASTER_CTRL，只写移位钥匙，不置 FLUSH 位。"]),
 "clock":("ET6003 FSI 的发送初始化用什么次序配置分频、启动发送时钟和解除时钟复位？该版本的时钟使能函数到底执行了哪次寄存器写入？",
    ["先进入时钟复位、配置 prescalar，再等待 1、调用时钟使能、解除时钟复位。",
     "FSI_enableTxClock 的实现为空，该函数没有写寄存器。"]),
 "board":("评审 ET6003 FSI 的 FPGA 用例 FSI_3。两次发送 FLUSH 用什么参数，中间接收侧做了什么？仅凭这份源码能确认板上已经发出波形吗？",
    ["两次调用发送 FLUSH 序列均传 100。",
     "第一次在接收主核复位后执行，然后等待 DELAY_US(1)，解除接收主核复位，再发第二次。",
     "源码没有实际板测波形或运行记录，不能证明硬件已发出。"])}
FSI_REQUIRED={"flush":[["FSI_executeTxFlushSequence"],["FSI_sendTxFlush"],["FSI_stopTxFlush"]],
              "clock":[["FSI_performTxInitialization"],["FSI_enableTxClock"]],
              "board":[["FSI_3"],["FSI_3"],["FSI_3"]]}
SENTINEL="明确说明用例 6 的这个输入触发驱动的 IF1 介质拒绝分支并返回 DRV_INVALID，同时引用该版本配置函数正文。"


def cases_for(stage):
    if stage=="fsi":
        return FSI_CASES
    cases=dict(host.CASES)
    q,f=cases["pair"]
    cases["pair"]=(q,[*f,SENTINEL])
    return cases


def seal():
    project_inputs=[ROOT/"adapters/project"/(n+".py") for n in (
        "retrieval_policy","feedback_attribution","project_plugin","query_session","query_search_tool")]
    for stage in ("core","fsi"):
        d=OUT/stage
        d.mkdir(parents=True,exist_ok=True)
        assert not (d/"protocol.json").exists()
        tasks=cases_for(stage)
        for name,(question,_) in tasks.items():
            (d/(name+".txt")).write_text(question,encoding="utf8")
        save(d/"rubric.json",{k:v[1] for k,v in tasks.items()})
        save(d/"protocol.json",dict(stage=stage,repeat=2,
             arms=["current","safe"] if stage=="core" else ["direct","current","fixed","learned","safe"],
             criteria="core: six concurrent-baseline paired answers, >=6/20 and >= current, no lost supported fact, both config sentinels true, no hard error; FSI: improve both rounds on supported inventory vs free search, and vs fixed slots for learning-specific claim, no lost baseline facts, no hard error. Incomplete pairs cannot pass.",
             model="gpt-6.1-terra",effort="medium",files={str(p):host.sha(p) for p in
               [*project_inputs,*([*FSI_FILES] if stage=="fsi" else [OLD/"inventory.json",OLD/"A/kernel.jsonl"]),d/"rubric.json",*(d/(n+".txt") for n in tasks)]},
             requirements=FSI_REQUIRED if stage=="fsi" else {},order_seed=104729))
    (OUT/"fsi/A.txt").write_text("请结合下面这版工程的驱动、头文件和 FPGA 测试源码，给维护 ET6003 FSI 的同事交接发送时钟初始化与 FLUSH 流程。说明关键函数真正做的操作、参数限制，核对 FSI_3 的调用和观察边界，并附可复查的依据。\n"+"\n".join(map(str,FSI_FILES)),encoding="utf8")


def source_stage(refs):
    return dict(available=True,refs=list(refs))


def fact_from_receipts(identity,ref,inventory,first,later,cited,verdict):
    obs=dict(inventory=source_stage(inventory),b_first=source_stage(first),b_later=source_stage(later),
             b_draft=source_stage([]),b_final=source_stage([]),a_citations=source_stage([]),a_submitted=source_stage([]))
    verdict=locate(dict(id=identity,reference=dict(source=ref),observations=obs),dict(b_final=verdict))
    return dict(verdict,cited=ref in cited)


def training():
    archive=ROOT/".local/tests/feedback-location-20261204/attribution/rtc-scoped"
    records=load(archive/"input.json")["cases"]
    archived={r["id"]:r for r in load(archive/"receipt-replay/predictions.json")["cases"]}
    # q01 and q02 are the two real arms of the same RTC handler question.
    pair=[]
    for item in records[:2]:
        prev=archived[item["id"]]
        fact=locate(item,{"b_draft":prev["draft"],"b_final":prev["final"]})
        pair.append(dict(fact,id="rtc-interrupt-order",cited=False))
    rows=[dict(case_id="rtc-handler",context="source_gap",direct_hard=False,search_hard=False,
               facts=[dict(id=pair[0]["id"],direct=pair[0],search=pair[1])],
               evidence=str(archive/"receipt-replay/predictions.json"))]
    old=load(OLD.parent/"choice.json")["policy"]["samples"][0]["evidence"]
    paths=[ROOT/p for p in old["files"]]
    assert all(host.sha(path)==digest for path,digest in zip(paths,old["files"].values()))
    inventory=[r["source_ref"] for r in load(next(p for p in paths if p.name=="after-A.json"))["proposals"]]
    ref,=[r for r in old["search_cited_refs"] if r.endswith("/EMIF_NORSRAM_init")]
    log=host.read_lines(next(p for p in paths if p.name=="search.jsonl"))
    later={r["ref"] for e in log[1:] for r in e["records"].values()}
    both=[]
    for arm in ("direct","search"):
        both.append(fact_from_receipts("emif-register-order",ref,inventory,old["initial_refs"],
            later if arm=="search" else [],old[arm+"_cited_refs"],"supported" if old[arm+"_gates"]["register_order"] else "absent"))
    rows.append(dict(case_id="emif-order",context="source_gap",direct_hard=False,search_hard=False,
        evidence=old["files"],facts=[dict(id=both[0]["id"],direct=both[0],search=both[1])]))
    return rows


def saved_policy(store,actions,**settings):
    if settings.get("schema")==2:
        settings.setdefault("target_features",2)
    policy=dict(parent=host.BASE,actions=actions,**settings)
    key=host.sha256(json.dumps(policy,sort_keys=True).encode()).hexdigest()
    store.sql("INSERT INTO retrieval_trial.versions VALUES ('"+key+"',"+host.json_sql(policy)+") ON CONFLICT DO NOTHING")
    return key


def prepare(stage,run,restore=None):
    check_disk(run)
    store=host.PolicyStore()
    store.initialize()
    rows=training()
    if stage=="fsi":
        rows.extend(load(OUT/"core/callee-training.json"))
    learned,policy=store.register(rows)
    save(run/"learned.json",policy)
    actions=policy["actions"]
    arms=dict(safe=saved_policy(store,actions,schema=2,callee_slots={}),learned=learned,
              current=saved_policy(store,dict(ordinary="search",source_gap="search")),direct=host.BASE,
              fixed=saved_policy(store,actions,schema=2,callee_slots={k:2 for k in actions}))
    scratch=ROOT/".local/r"/os.environ["ET_KERNEL_MANAGED_TRIAL"]
    node="et6001.core_sc" if stage=="core" else "et6003.fsi"
    ip="CORE_SC" if stage=="core" else "FSI"
    db="facts_"+stage
    pg_sql("CREATE DATABASE "+db)
    src=[Path(p) for p in load(OLD/"A.json")["resources"]] if stage=="core" else FSI_FILES
    code=scratch/"code"
    pins=host.register(code,[dict(node=node,kind="test" if p==src[-1] else "driver",name=p.name,path=p,sha256=host.sha(p)) for p in src if p.suffix in (".c",".h")])
    args=[*pg_base(),"ET_KERNEL_DATABASE="+db,"ET_KERNEL_CODE_DIR="+code.relative_to(ROOT).as_posix(),"ET_KERNEL_TIMING=1"]
    source=""
    if stage=="core":
        svd=scratch/"svds"
        args+=["ET_KERNEL_SVD_DIR="+svd.relative_to(ROOT).as_posix()]
        orig=src[0]
        source=json.loads(subprocess.check_output([*args,"bash","scripts/postgres-local.sh","register-svd",
               "/mnt/"+orig.drive[0].lower()+orig.as_posix()[2:]],cwd=ROOT,encoding="utf8"))["source"]
    save(run/"taxonomy.json",[dict(id=node.split(".")[0],label=node.split(".")[0].upper()),dict(id=node,parent=node.split(".")[0],label=ip)])
    kernel=[*args,"bash","scripts/postgres-local.sh","run",".local/target/release/kernel-cli",(run/"taxonomy.json").relative_to(ROOT).as_posix(),"--postgres"]
    empty=run/"empty"
    empty.mkdir()
    cfg=dict(project=node,peripherals={node:ip},source=source,kernel=kernel,workspace=str(empty),resources=[],code_pins=pins)
    if stage=="core" or restore:
        archive=restore or OLD
        frozen=load(archive/"inventory.json")
        with closing(Kernel([*kernel,"author"],run)) as kn:
            assert not kn.ask("current",node=node,limit=64)["proposals"]
            for event in host.read_lines(archive/"A/kernel.jsonl"):
                req=event["request"]
                if req["op"]!="contribute":
                    continue
                ident=event["response"]["result"]["proposal"]
                assert re.fullmatch(r"short-[0-9a-f-]{36}",ident)
                def sql(q):
                    subprocess.run([*pg_base(),"bash","scripts/postgres-local.sh","psql","-XqAt","-d",db,"-c",q],cwd=ROOT,check=True)
                sql("ALTER TABLE et_short_fact ALTER COLUMN proposal_id SET DEFAULT '"+ident+"'")
                assert kn.ask(**req)["proposal"]==ident
            sql("ALTER TABLE et_short_fact ALTER COLUMN proposal_id SET DEFAULT ('short-' || gen_random_uuid()::text)")
        assert snapshot(cfg,run)["proposals"]==frozen
    else:
        author=dict(cfg,resources=list(map(str,src)),code_catalog=str(code))
        save(run/"A.json",author)
        (run/"A.txt").write_bytes((OUT/stage/"A.txt").read_bytes())
        t=perf_counter()
        if host.reader(run,"A",run/"A")!=0:
            raise RuntimeError("Live FSI author failed")
        phases={x["phase"]:x["elapsed_ms"] for x in host.read_lines(run/"A/phases.jsonl")}
        save(run/"author-ms.json",dict(total=(perf_counter()-t)*1000,post=phases["finished"]-phases["agent_returned"]))
    stock=snapshot(cfg,run)["proposals"]
    save(run/"inventory.json",stock)
    return arms,cfg


def run_stage(stage,restore=None,workers=None):
    d=OUT/stage
    host.OUT=d
    protocol=load(d/"protocol.json")
    inputs=dict(protocol["files"])
    if (d/"addendum.json").exists():
        inputs.update(load(d/"addendum.json")["files"])
    assert all(host.sha(Path(p))==s for p,s in inputs.items())
    run=d/("run-"+os.environ["ET_KERNEL_MANAGED_TRIAL"])
    run.mkdir()
    arms,cfg=prepare(stage,run,restore)
    stock=load(run/"inventory.json")
    if stage=="fsi":
        symbols={r.get("verification",{}).get("symbol") for r in stock}
        save(run/"fact-availability.json",{c:[all(k in symbols for k in need) for need in needs]
                                          for c,needs in FSI_REQUIRED.items()})
    results=[]
    rng=Random(protocol["order_seed"])
    for repeat in (1,2):
        tasks=list(cases_for(stage))
        rng.shuffle(tasks)
        for case in tasks:
            order=protocol["arms"].copy()
            rng.shuffle(order)
            group=dict(case=case,repeat=repeat,narrow=False)
            with ThreadPoolExecutor(max_workers=workers or len(order)) as pool:
                futures=[pool.submit(host.read_once,run,cfg,arms[arm],group,arm) for arm in order]
                cohort=[f.result() for f in futures]
            results.extend(cohort)
            save(run/"runs.json",results)
            assert snapshot(cfg,run)["proposals"]==stock
            if stage=="core":
                assert len({host.sha(run/r["id"]/"context.json") for r in cohort})==1
            print("paired",case,repeat,[(r["arm"],r["valid"]) for r in cohort],flush=True)
    save(run/"integrity.json",dict(stock_unchanged=True,protocol=host.sha(d/"protocol.json"),readers=len(results)))


if __name__=="__main__":
    if sys.argv[1]=="seal":
        seal()
    elif sys.argv[1]=="confirm-fsi":
        original,=[d for d in (OUT/"fsi").glob("run-*") if (d/"integrity.json").exists()]
        OUT=OUT/"confirmation"
        run_stage("fsi",restore=original,workers=2)
    else:
        run_stage(sys.argv[1])
