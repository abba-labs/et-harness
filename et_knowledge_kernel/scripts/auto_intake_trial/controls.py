"""Original receipts, paired PostgreSQL replay, identity controls and ranked WDG counterevidence."""
import copy
from concurrent.futures import ThreadPoolExecutor
import run
from run import (ROOT, TESTS, BASE, PG, Path, database, digest, finish, load, reader, save,
                 snapshot, subprocess, sys, transport)
from project_plugin import ProjectPlugin
from candidate import pool

HISTORY = {
 "qep":("QEP0","field-delivery-20261129/final-qep",["QEP0.WDG.CFG2WDG_UPRD","QEP0.CTRL1.CFG2WDG_EN"],
        ["QEP0.WDG.WCNT"],"ET6801 QEP0 周期设为 7，计数 6 和 7 时哪个达到中断条件？看门狗使能位写 0 与 1 有什么区别？"),
 "emif":("EMIF0","field-delivery-20261129/final-mixed",["EMIF0.CFG_DMC_RCR.cfg_sdr_rfsh","EMIF0.CFG_DMC_RCR.cfg_sdr_rfmax"],
         [],"ET6801 EMIF0 刷新周期字段取 11，最多行数字段取 3。11 和 3 各表示什么？能直接换算纳秒吗？"),
 "wag":("WAG","plugin-accept-20261129/run-repeat",["WAG.R0.WAG_R0","WAG.MAU_CTRL0.MAU_NOI"],
        ["WAG.CLK_DIV_PARA.WAG_CLK_DIV_PARA"],"ET6801 WAG R0 配 21、MAU 迭代字段配 4，各对应多少个周期，延迟用哪个时钟？"),
 "wdg":("WDG0","handoff-scope-rca-20261129/ordinary-wide-1",["WDG0.CTRL.HALT_EN","WDG0.RELOAD_REQ.WWDG_RELOAD_REQ"],
        ["WDG0.LOCK.WWDG_LOCK"],"ET6801 WDG0 暂停使能位为 1 时 CPU 停止，看门狗怎么办？一次喂狗请求之后还要软件清请求位吗？")
}


def isolate():
    # Only new control databases use the extra local volume.
    run.PG=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in PG]
    subprocess.run([*run.PG,"start"],check=True)


def old(run_dir,name):
    ip,original,core,allowed,question=HISTORY[name]
    folder=run_dir/"history"/name
    folder.mkdir(parents=True)
    src=TESTS/original
    entries=load(src/"entries.json")
    response=load(src/"submission.json")
    result=load(src/"result.json") if (src/"result.json").exists() else {"field_evidence":[]}
    bindings=dict(load(TESTS/"field-recovery-20261129/all-source-bindings.json"),**load(BASE)["svd_bindings"])
    user=(src/"user.txt").read_text(encoding="utf8")
    save(folder/"oracle.json",dict(core=core,allowed=allowed,source=str(src),response_sha=digest(src/"submission.json")))
    for treatment in ("baseline","candidate"):
        out=folder/treatment
        cfg=database(out,ip,[],bindings)
        node=next(iter(cfg["peripherals"]))
        local={k:dict(v,node=node) for k,v in entries.items()}
        with transport(cfg,"initial-seed",out) as k:
            for row in entries.values():
                if row["kind"]=="knowledge":
                    k.ask("contribute", source_ref=row["ref"], fact=row["text"])
        save(out/"seeded.json",snapshot(cfg,out))
        with transport(cfg,"original-author",out) as k:
            if treatment=="baseline":
                receipts=ProjectPlugin(cfg,k.ask).finish(local,response["evidence"])
                save(out/"receipt.json",receipts)
            else:
                finish(cfg,k,local,response,result,user,out,run_dir/"empty")
        save(out/"after.json",snapshot(cfg,out))
        reader(cfg,question,out)


def negative(run_dir):
    out=run_dir/"negative"
    cfg=database(out,"EMIF0",[],load(BASE)["svd_bindings"])
    src=TESTS/"field-delivery-20261129/final-mixed"
    original=load(src/"result.json")["field_evidence"][0]
    from field_evidence import field_evidence
    citation=original["citation"]
    invalid={}
    for tag in ("wrong_instance","wrong_version","wrong_chip","no_quote","changed_after_read"):
        alt=copy.deepcopy(cfg)
        chosen=["EMIF0"]
        cite=dict(citation)
        if tag=="wrong_instance": chosen=["EMIF1"]
        elif tag=="wrong_version": alt["svd_bindings"][citation["sha256"]]["version"]="0"*64
        elif tag=="wrong_chip": alt["source"]="svd:sha256:"+"d"*64
        elif tag=="no_quote": cite.update(start=56,end=56)
        else: cite["sha256"]="0"*64
        records=field_evidence(alt,chosen,[cite])
        dest=out/tag
        dest.mkdir()
        with transport(cfg,"negative-probe",dest) as k:
            decision=finish(cfg,k,{},{"evidence":[]},{"field_evidence":records},"复核字段",dest,run_dir/"empty")
        assert not decision["decisions"]
        invalid[tag]=records
    save(out/"controls.json",invalid)
    assert not snapshot(cfg,out)["proposals"]
    save(out/"after.json",snapshot(cfg,out))


def ranked(run_dir):
    out=run_dir/"rank"
    cfg=database(out,"WDG0",[])
    fixture=load(TESTS/"path-reverse-20261129/fixture.json")
    node=next(iter(cfg["peripherals"]))
    policy=dict(fixture["policy"],node=node)
    reviewer=dict(cfg,kernel=list(cfg["kernel"]))
    reviewer["kernel"].insert(reviewer["kernel"].index("bash"),"ET_KERNEL_CAN_REVIEW=1")
    with transport(reviewer,"fixture-owner",out) as k:
        k.ask(**policy)
        wrong=fixture["wrong"]
        k.ask("contribute",source_ref=wrong["source_ref"],claim=wrong["value"])
    save(out/"low.json",snapshot(cfg,out))
    ref=fixture["right"]["source_ref"]
    key=ref.split("#")[1]
    row=dict(kind="local",ref=ref,text=fixture["right"]["quote"],node=node)
    with transport(cfg,"reviewing-engineer",out) as k:
        finish(cfg,k,{key:row},{"evidence":[key]},{},"ET6801 WDG0 HALT_EN 置 1 后 CPU 暂停时看门狗是否暂停？",out,run_dir/"empty")
    high=snapshot(cfg,out)
    save(out/"high.json",high)
    assert high["source_answers"][0]["confidence"]=="high" and high["proposals"][0]["proposal"]["claim"]==fixture["right"]["value"]
    with transport(cfg,"other-contributor",out) as k:
        peer=fixture["peer"]
        k.ask("contribute",source_ref=peer["source_ref"],claim=peer["value"])
    equal=snapshot(cfg,out)
    save(out/"equal.json",equal)
    assert not equal["proposals"] and equal["source_answers"][0]["status"]=="conflict"
    with transport(cfg,"new-reader",out) as k:
        save(out/"history.json",k.ask("source_history",node=node))


def repeat(run_dir):
    out=run_dir/"duplicate"
    cfg=database(out,"EMIF0",[])
    row=load(TESTS/"field-delivery-20261129/final-mixed/result.json")["field_evidence"][0]
    receipts=[]
    for actor in ("author-A","author-A","author-B"):
        with transport(cfg,actor,out) as k:
            rc=k.ask("contribute",source_ref=row["registered_ref"],fact=f"{row['field']} | 字段说明 | {row['registered_quote']}")
            receipts.append(dict(actor=actor,receipt=rc,history=k.ask("get_contribution",id=rc["id"])))
    save(out/"receipts.json",receipts)
    state=snapshot(cfg,out)
    save(out/"after.json",state)
    assert len(state["proposals"])==1 and len({r["receipt"]["proposal"] for r in receipts})==1


def controls(run_dir):
    isolate()
    template=load(BASE)
    template["kernel"]=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in template["kernel"]]
    save(run_dir/"control-template.json",template)
    run.BASE=run_dir/"control-template.json"
    save(run_dir/"historical-oracle.json",HISTORY)
    with ThreadPoolExecutor(max_workers=3) as ex:
        jobs=[ex.submit(old,run_dir,n) for n in HISTORY]
        jobs.extend(ex.submit(f,run_dir) for f in (negative,ranked,repeat))
        errors=[]
        for j in jobs:
            try:j.result()
            except Exception as e:errors.append(repr(e))
    save(run_dir/"control-errors.json",errors)
    if errors:raise RuntimeError(errors)


if __name__=="__main__":
    controls(Path(sys.argv[1]).resolve())
