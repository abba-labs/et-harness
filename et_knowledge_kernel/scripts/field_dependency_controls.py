"""Matched scope keys and an explicit two-hop dependency. Synthetic control data only."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
import os


def run(t):
    client,sql,save,call,check=(t[k] for k in ("Client","sql","save","dispatch","check"))
    db="dependencies"
    sql("postgres","CREATE DATABASE "+db)
    base=dict(chip="ET6801",instance="CRC",platform="fpga",conditions={"mode":"A"},predicate="ready",
              positive="本条件下就绪位为 1。",negative="本条件下就绪位为 0。")
    catnodes=[dict(id="et6801",label="ET6801"),dict(id="other",label="OTHER"),
              dict(id="crc",parent="et6801",label="CRC"),dict(id="cordic",parent="et6801",label="CORDIC"),
              dict(id="syscnt",parent="et6801",label="SYSCNT"),dict(id="other.crc",parent="other",label="CRC")]
    parents={"original":"crc","alias":"crc","new-chip":"other.crc","new-ip":"cordic","new-platform":"crc",
             "new-predicate":"crc","new-condition":"crc","consumer":"cordic","downstream":"syscnt"}
    changes={"new-chip":dict(chip="OTHER"),"new-ip":dict(instance="CORDIC"),"new-platform":dict(platform="silicon"),
             "new-predicate":dict(predicate="busy"),"new-condition":dict(conditions={"mode":"B"}),
             "consumer":dict(instance="CORDIC",predicate="own_value"),"downstream":dict(instance="SYSCNT",predicate="own_value")}
    specs={n:dict(base,**changes.get(n,{})) for n in parents}
    for n,p in parents.items():
        uses={"consumer":["original"],"downstream":["consumer"]}.get(n,[])
        catnodes.append(dict(id=n,label=n,parent=p,uses=uses))
    cat=t["run"]/"dependency-taxonomy.json"
    save(cat.name,catnodes)
    with client(db,cat,"setup",reviewer=True) as c:
        for n,q in specs.items():
            pin=dict(source_ref="fixture:"+n,category="manual",quote=q["negative"],value=q["negative"])
            call(c,"set_source_policy",node=n,expected_version=0,policy=dict(levels={"manual":2},sources=[pin],finding_scope=q))
            call(c,"contribute",source_ref=pin["source_ref"],claim=pin["value"])
    def snap(c):
        return {n:c.ask(dict(op="current",node=n)) for n in specs}
    def answer(row):
        return {r["node"]:r for r in row["source_answers"]}
    os.environ["ET_KERNEL_ATTEST_KIND"]="human"
    with client(db,cat,"observer",reviewer=True) as c:
        before=snap(c)
        original=dict(scope=base,source_ref="human-confirmation:axis-main",quote=base["positive"],outcome=True)
        first=call(c,"attest_finding",**original)
        after=snap(c)
        for n in changes:
            if n not in ("consumer","downstream"):
                check("matched pair differs only in "+n,before[n]==after[n])
        a,b=answer(before["consumer"]),answer(after["consumer"])
        check("linked view updates only its imported answer",a["consumer"]==b["consumer"] and
              any(r["choices"][0]["value"]==base["positive"] for n,r in b.items() if n!="consumer"))
        check("second hop does not rewrite or inherit grandparent",before["downstream"]==after["downstream"] and
              {r["node"] for r in after["downstream"]["source_answers"]}=={"downstream","consumer"})
        save("dependency-views.json",dict(before=before,after=after))
        # Simultaneous unrelated updates and a repeat of the first event.
        tasks=["new-ip","new-chip","new-condition","original"]
        barrier=Barrier(len(tasks))
        def write(n):
            req=original if n=="original" else dict(scope=specs[n],source_ref="human-confirmation:axis-"+n,
                                                      quote=specs[n]["positive"],outcome=True)
            with client(db,cat,"writer-"+n) as writer:
                barrier.wait(timeout=15)
                return call(writer,"attest_finding",**req)
        with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
            receipts=list(pool.map(write,tasks))
        last=snap(c)
        check("parallel independent writes plus retry",sorted(r["receipt"] for r in receipts)==["already_present","created","created","created"]
              and {n for n in specs if last[n]!=after[n]}==set(tasks[:-1]))
        save("parallel-receipts.json",receipts)
    del os.environ["ET_KERNEL_ATTEST_KIND"]
