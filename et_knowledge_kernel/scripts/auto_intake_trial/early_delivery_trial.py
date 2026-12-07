"""Measure receipt arrival in a separate client while sampling the session database."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from statistics import median
from time import perf_counter
from uuid import uuid4

import run
from contextual_queries import prepare_project
from read_through_trial import counts
from run import load, save

FLOWS = {
    "clock":[("时钟选择位写 1 会怎么样？","clarification",None),
             ("我说的是 SYSC 的系统计数器时钟选择。","answered","SYSC.CLK_SCNT.SEL_IN"),
             ("那改为 0 呢？","answered","SYSC.CLK_SCNT.SEL_IN")],
    "lookup":[("I2C0 作主机读 EEPROM，写完地址后紧接着发第二个起始，控制寄存器哪个开关允许这么做？",
               "answered","I2C0.IC_CON.IC_RESTART_EN")],
    "missing":[("ET6801 这块板上，SYSC 系统计数器在 85°C 实测偏差多少 ppm？","insufficient",None)],
    "systick":[("SYSTICK 的 CSR 中 COUNTFLAG 是哪一位，访问属性是什么？","answered","SYSTICK.CSR.COUNTFLAG")],
    "write_effect":[("SYSTICK 的 COUNTFLAG 能靠软件写 1 来模拟一次计数到零吗？当前这份 SVD 到底说明了什么？",
                     "insufficient",None)],
}


def main():
    trial = uuid4().hex[:8]
    root = run.TESTS/("early-delivery-"+trial)
    root.mkdir()
    print(root,flush=True)
    cfg = prepare_project(root,trial,["SYSC","I2C0","SYSTICK"])
    pg = cfg["kernel"][:cfg["kernel"].index("agent")]
    run.PG = pg
    actor = "engineering-reader"
    save(root/"freeze.json",dict(flows=FLOWS,source=cfg["source"],model="gpt-6.1-terra",effort="medium",
        hashes={p.name:run.digest(p) for p in (run.ROOT/"adapters/project").glob("*.py")}))
    subprocess.run([*pg,"start"],check=True)
    try:
        with run.transport(cfg,"setup",root) as k:
            k.ask("current",node="et6801.sysc")
            for flow in FLOWS.values():
                for _,_,field in flow:
                    if field:
                        r = k.ask("svd_field",source_ref=cfg["source"]+"#"+field)
                        assert r["active"]
        before = counts(cfg)
        def flow(job):
            name,rep = job
            session = f"{name}-{rep}"
            identity = [str(root/"config.json"),cfg["workspace"],cfg["project"],cfg["source"],cfg["peripherals"],
                        cfg["kernel"],actor,session]
            key = hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
            rows = []
            for number,(question,status,field) in enumerate(FLOWS[name],1):
                out = root/f"{session}-{number}"
                prompt = out.with_suffix(".txt")
                prompt.write_text(question,encoding="utf8")
                cmd = [sys.executable,"-B",str(run.ROOT/"adapters/project/run_codex.py"),str(root/"config.json"),
                       str(prompt),str(out),"--query-session",session,"--actor",actor,"--model","gpt-6.1-terra",
                       "--effort","medium","--delivery-events"]
                observed = []
                t = perf_counter()
                with out.with_suffix(".stderr").open("wb") as err, subprocess.Popen(cmd,stdout=subprocess.PIPE,
                        stderr=err,env=dict(os.environ,PYTHONIOENCODING="utf8")) as proc:
                    for line in proc.stdout:
                        received = round((perf_counter()-t)*1000,2)
                        event = json.loads(line)
                        with closing(sqlite3.connect((run.ROOT/".local/project-query/sessions.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
                            rev = db.execute("SELECT coalesce(max(rev),0) FROM turns WHERE scope=?",(key,)).fetchone()[0]
                        observed.append(dict(ms=received,event=event,revision_seen=rev,process_alive=proc.poll() is None))
                    rc = proc.wait()
                save(out/"client.json",observed)
                result = load(out/"result.json") if (out/"result.json").exists() else {}
                states = [v["event"]["state"] for v in observed]
                protocol_ok = states==["preview","committed"] and all(
                    all(v["event"].get(k)==result.get(k) for k in ("status","answer","evidence","refs")) for v in observed)
                ok = result.get("status")==status and (not field or field in result.get("evidence",[]))
                lead = round(observed[-1]["ms"]-observed[0]["ms"],2) if protocol_ok else None
                rows.append(dict(case=out.name,rc=rc,outcome_ok=bool(ok),protocol_ok=protocol_ok,
                    revision_ok=protocol_ok and [v["revision_seen"] for v in observed]==[number-1,number],
                    preview_ms=observed[0]["ms"] if protocol_ok else None,
                    saved_ms=observed[-1]["ms"] if protocol_ok else None,lead_ms=lead,result=result))
            return rows
        with ThreadPoolExecutor(max_workers=3) as pool:
            rows = [row for group in pool.map(flow,[(name,i) for i in (1,2) for name in FLOWS]) for row in group]
        after = counts(cfg)
        save(root/"results.json",dict(rows=rows,before=before,after=after))
        leads = [r["lead_ms"] for r in rows if r["lead_ms"] is not None]
        save(root/"summary.json",dict(n=len(rows),verified_delivery=len(leads),outcomes=sum(r["outcome_ok"] for r in rows),
            observed_revision_transitions=sum(r["revision_ok"] for r in rows),median_lead_ms=median(leads) if leads else None,
            knowledge_unchanged=before==after))
        assert before==after and all(not r["rc"] and r["outcome_ok"] and r["protocol_ok"] and r["revision_ok"] for r in rows)
    finally:
        subprocess.run([*pg,"stop"],check=True)


if __name__=="__main__":
    main()
