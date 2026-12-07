"""Replay the missing local-name field against original authenticated reads; exercise reject cases."""
import copy
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from unittest.mock import patch

import run
import candidate_v2
from complete_readers import complete
from demand_select import select
from demand_trial import CASES
from field_evidence import field_evidence
from latency_warm import Server
from one_pass_score import result
from property_source import excerpts
from property_trial import offer, select_batch, write_case
from run import load, save


def guard(cfg, result):
    token="SYSC.CFG_CLK_SCNT.sel_in"
    target="SYSC.CLK_SCNT.SEL_IN"
    refs=[dict(r,path=p) for p,spans in result["file_reads"].items() if p.endswith(".svd") for r in spans]
    def matched(config,receipts,key=token):
        return candidate_v2.local_citations(field_evidence(config,["SYSC"],receipts),["SYSC"],{key})
    records=field_evidence(cfg,["SYSC"],refs)
    example=next(r for r in records if r.get("field")==target and r["status"]=="identified")
    diff=copy.deepcopy(example)
    diff["wording"]="different"
    collision=dict(example,field="SYSC.OTHER.FIELD")
    checks=dict(genuine=matched(cfg,refs)=={target},
        only_cited_register_line=not matched(cfg,[dict(refs[0],start=619,end=619)]),
        wrong_instance=not matched(cfg,refs,"OTHER.CFG_CLK_SCNT.sel_in"),
        misspelling=not matched(cfg,refs,token.upper()),
        wrong_source_hash=not matched(cfg,[dict(r,sha256="0"*64) for r in refs]),
        wrong_version=not matched(dict(cfg,source="svd:sha256:"+"0"*64),refs),
        contradictory_wording=not candidate_v2.local_citations([example,diff],["SYSC"],{token}),
        ambiguous=not candidate_v2.local_citations([example,collision],["SYSC"],{token}))
    assert all(checks.values())
    return checks


def main(root):
    dest=root/"local-names"
    (dest/"empty").mkdir(parents=True)
    run.BASE=root/"template.json"
    run.PG=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in run.PG]
    os.environ["ET_KERNEL_TRIAL_ID"]=root.name.rsplit("-",1)[1]
    os.environ["WSLENV"]=":".join(x for x in (os.environ.get("WSLENV"),"ET_KERNEL_TRIAL_ID") if x)
    cfg=load(root/"input-SYSC/config.json")
    source=root/"sys-clock-2-plain/A"
    save(dest/"checks.json",guard(cfg,load(source/"result.json")))
    run.subprocess.run([*run.PG,"start"],check=True)
    try:
        server=Server(dest)
        try:
            with patch.object(candidate_v2,"deliver",partial(candidate_v2.deliver,local_names=True)),ThreadPoolExecutor(max_workers=3) as readers:
                tasks={}
                group=[]
                for n in ("sys-bank","sys-clock"):
                    a=root/(n+"-2-plain")
                    t=offer(dest,n,cfg,a/"A",(a/"user.txt").read_text(encoding="utf8"))
                    tasks[n]=t
                    group.append((n,dict(rows=t["rows"],question={"用户任务":t["question"],"已核对的驱动原文":excerpts(t["args"][2],t["args"][1]["answer"])})))
                pending=[]
                for arm in ("whole","by-id"):
                    choices=select_batch(server,dest,dest/arm,group,"properties") if arm=="whole" else select(server,dest/arm,group,references_only=True)
                    for n,t in tasks.items():
                        folder=write_case(root,n+"-2","local-"+arm,CASES[n],t,choices[n]["description"])
                        pending.append((readers.submit(complete,folder),n,arm,folder))
                out=[]
                for future,n,arm,folder in pending:
                    future.result()
                    out.append(dict(case=n,arm=arm,**result(folder,CASES[n])))
                save(dest/"delivery.json",out)
        finally:server.close()
    finally:run.subprocess.run([*run.PG,"stop"],check=True)


if __name__=="__main__":main(Path(sys.argv[1]).resolve())
