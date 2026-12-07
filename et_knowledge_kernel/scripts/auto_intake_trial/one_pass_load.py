"""Controlled arrivals of real, preselected ET6801 fields. No model time is simulated here."""
import json
import os
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from queue import Queue, Empty
from threading import Barrier

import run
from run import load, save
from score import stats


def profile(root, sources, name, count):
    dest = root/"pressure"/name
    cfg = run.database(dest, "QSPI", sources)
    ref = cfg["source"] + "#"
    doc = ET.parse(sources[1])
    fields = []
    with run.transport(cfg, "fixture", dest) as k:
        for reg in doc.findall(".//register"):
            for field in reg.findall("./fields/field"):
                key = ".".join(("QSPI",reg.findtext("name"),field.findtext("name")))
                if "%" in key or "[" in key or key in dict(fields):
                    continue
                try:
                    value = k.ask("svd_field", source_ref=ref+key)
                except ValueError:
                    continue
                desc = value.get("properties",{}).get("字段说明")
                if value.get("active") and desc:
                    fields.append((key,desc))
                if len(fields) >= count: break
            if len(fields) >= count: break
    assert fields
    q = Queue()
    jobs = [fields[i%len(fields)] for i in range(100)]
    for i, field in enumerate(jobs): q.put((i,field))
    start = []
    gate = Barrier(5,action=lambda:start.append(time.perf_counter()))
    def work(kernel, worker):
        kernel.ask("current",node="et6801.qspi")
        events = []
        gate.wait(timeout=90)
        while True:
            try: i,(key,desc) = q.get_nowait()
            except Empty: break
            begin=time.perf_counter()
            try:
                receipt=kernel.ask("contribute",source_ref=ref+key,fact=f"{key} | 字段说明 | {desc}")
            except (RuntimeError, ValueError, TimeoutError) as exc:
                receipt={"status":"error","detail":str(exc)}
            end=time.perf_counter()
            events.append(dict(i=i,worker=worker,field=key,queue_ms=1000*(begin-start[0]),
                               service_ms=1000*(end-begin),receipt=receipt,done=1000*(end-start[0])))
        return events
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=4) as pool:
        futures=[]
        for i in range(4):
            worker=dest/f"worker-{i}"
            worker.mkdir()
            k=stack.enter_context(run.transport(cfg,f"load-{i}",worker))
            futures.append(pool.submit(work,k,i))
        # All arrivals are released as one burst, after the four kernel connections are warm.
        gate.wait(timeout=90)
        rows=[r for f in futures for r in f.result()]
    save(dest/"arrivals.json", sorted(rows,key=lambda r:r["i"]))
    final = run.snapshot(cfg,dest)
    save(dest/"after.json",final)
    db=next(k.split("=",1)[1] for k in cfg["kernel"] if k.startswith("ET_KERNEL_DATABASE="))
    sql="SELECT COALESCE(json_agg(body->>'claim'),'[]') FROM et_proposal"
    observed = json.loads(run.subprocess.check_output([*run.PG,"psql","-At","-d",db,"-c",sql],encoding="utf8"))
    expected=sorted(f"{key} | 字段说明 | {desc}" for key,desc in fields)
    seconds=max(r["done"] for r in rows)/1000
    return dict(arrivals=len(rows),unique=len(fields),rows=len(observed),exact=sorted(observed)==expected,
                statuses=dict(Counter(r["receipt"]["status"] for r in rows)),
                receipts=dict(Counter(r["receipt"].get("receipt","error") for r in rows)),seconds=seconds,
                per_second=100/seconds,queue_ms=stats(r["queue_ms"] for r in rows),
                service_ms=stats(r["service_ms"] for r in rows))


def main(root):
    trial=root.name.rsplit("-",1)[-1]
    os.environ["ET_KERNEL_TRIAL_ID"]=trial
    os.environ["WSLENV"]=":".join(x for x in (os.environ.get("WSLENV"),"ET_KERNEL_TRIAL_ID") if x)
    run.PG=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in run.PG]
    run.BASE=root/"template.json"
    sources=sorted((root/"materials/QSPI").iterdir(),key=lambda p:p.suffix)
    run.subprocess.run([*run.PG,"start"],check=True)
    try:
        data={name:profile(root,sources,name,n) for name,n in (("mostly-new",100),("repeats",20))}
        save(root/"pressure"/"summary.json",data)
        print(data)
    finally: run.subprocess.run([*run.PG,"stop"],check=True)


if __name__=="__main__":
    main(Path(sys.argv[1]).resolve())
