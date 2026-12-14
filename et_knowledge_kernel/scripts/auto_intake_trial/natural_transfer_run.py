"""Run sealed engineering tasks under isolated PostgreSQL. No strategy editing or content retries."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import secrets
import subprocess
import sys
from time import perf_counter
import traceback
from unittest.mock import patch

from natural_transfer_plan import trial, verify, read_json, save, sha, digest, ROOT, MODEL
from citation_induction_db import database, trial_config, config, submit, answer, stock, reader, events
import citation_induction_db as intake
import feedback_transfer_coresc as grader


def elapsed(start):
    return round((perf_counter()-start)*1000,3)


def model_check(folder,permitted):
    logs=events(folder,"host.jsonl")
    ids=[r["thread_id"] for r in logs if r["type"]=="thread.started"]
    assert len(ids)==1
    for event in logs:
        if event["type"]!="item.completed":
            continue
        item=event["item"]
        if item["type"]=="mcp_tool_call":
            assert item["server"]==permitted and permitted
        else:
            assert item["type"] not in ("web_search","command_execution","file_change","collab_tool_call")
    return digest(ids[0])


def provenance(current,cfg):
    for ref,quote in current.items():
        prefix,key=ref.split("#")
        owner,func=key.rsplit("/",1)
        pin=cfg["code_pins"][owner]
        assert prefix=="code:sha256:"+pin
        shard=read_json(Path(cfg["code_catalog"])/pin/(owner+".json"))
        a,b=shard["functions"][func]
        assert quote=="\n".join(shard["lines"][a-1:b])
    return {k:digest(v) for k,v in current.items()}


def conduct(ip,area,uid):
    protocol=verify()
    item=protocol["cases"][ip]
    original=Path(item["file"])
    node=item["node"]
    resources=[str(original)]
    author=area/"A"
    programs=read_json(trial/"policy.json")["programs"]
    z=dict(ip=ip,model=MODEL,effort="medium",uid=uid,arms={},readers={},policy=protocol["policy"])
    def record():
        save(area/"trace.json",z)
    record()
    start=perf_counter()
    with database(area,uid) as (sql,command):
        z["pg_start_ms"]=elapsed(start)
        sources=config(area,node,[(original,"driver")])
        cfg=trial_config(area,sql,command,node,sources,"author")
        save(area/"A.json",dict(cfg,resources=resources))
        (area/"A.txt").write_text(item["task"],encoding="utf8")
        tick=perf_counter()
        with redirect_stdout(io.StringIO()):
            assert reader(area,"A",author)==0
        ms=elapsed(tick)
        assert (author/"user.txt").read_text(encoding="utf8")==item["task"]
        a=read_json(author/"result.json")
        phases={e["phase"]:e["elapsed_ms"] for e in events(author,"phases.jsonl")}
        before=stock(cfg,area)
        z["author"]=dict(ms=ms,post_ms=round(phases["finished"]-phases["agent_returned"],3),
            thread=model_check(author,"project_files"),inputs=sha(author/"submission.json"),
            reads=a["file_reads"].get(str(original),[]),warnings=a["warnings"],
            retry=bool(a.get("retry_files")),stock=provenance(before,cfg))
        record()
        arms={}
        stocks={}
        # Identical answer and read receipts. Only the resolver differs.
        order=list(dict.fromkeys(item["order"]))
        for arm in order:
            cfg=trial_config(area,sql,command,node,sources,arm)
            carry=programs if arm=="learned" else {}
            hits=[]
            original_apply=intake.apply
            def instrument(config,nodes,keys,reads,digests,aliases):
                t=perf_counter()
                result=original_apply(config,nodes,keys,reads,digests,aliases)
                hits.append(dict(ms=elapsed(t),keys=len(keys),matched=[aliases[k] for k in keys if k in aliases],
                                 resolved=[aliases[k] for k in keys if k in aliases and k in result]))
                return result
            with patch.object(intake,"apply",instrument):
                current,metrics=submit(area,cfg,author,carry,resources,arm)
            assert sha(author/"submission.json")==sha(area/arm/"submission.json")
            arms[arm]=cfg
            stocks[arm]=current
            z["arms"][arm]=dict(**metrics,stock=provenance(current,cfg),alias=hits)
            record()
        z["exact_author_replay"]=stocks["baseline"]==before
        z["lost_originals"]=[r for r,q in before.items() if stocks["learned"].get(r)!=q]
        z["added"]=sorted(stocks["learned"].keys()-stocks["baseline"].keys())
        record()
        assert z["exact_author_replay"] and not z["lost_originals"]
        for i,arm in enumerate(item["order"]):
            tag=secrets.token_hex(8)
            result=answer(area,arms[arm],item["question"],tag)
            assert stock(arms[arm],area)==stocks[arm]
            z["readers"][tag]=dict(arm=arm,order=i,thread=model_check(area/tag,"project_knowledge"),**result)
            record()
        z["ready"]=True
        record()
    assert sha(original)==item["sha"]
    z["time_with_database_ms"]=elapsed(start)
    z["released"]=read_json(area/"release.json")["removed"]
    record()


def mark(area,ip,tag):
    grader.OUT=area
    tick=perf_counter()
    score=grader.judge(area,dict(case=ip,id=tag))
    return dict(score=score,ms=elapsed(tick),thread=model_check(area/"grading"/tag,None))


def worker(ip,area,uid):
    try:
        conduct(ip,area,uid)
        spec=verify()["cases"][ip]
        (area/"grading/empty").mkdir(parents=True)
        save(area/"rubric.json",{ip:[v["goal"] for v in spec["points"]]})
        (area/(ip+".txt")).write_text(spec["question"],encoding="utf8")
        tags=sorted(read_json(area/"trace.json")["readers"])
        grades={}
        for tag in tags:
            grades[tag]=mark(area,ip,tag)
            save(area/"grades.json",grades)
        verify()
        save(area/"complete.json",dict(trace=sha(area/"trace.json"),grades=sha(area/"grades.json")))
    except Exception:
        (area/"error.txt").write_text(traceback.format_exc(),encoding="utf8")
        raise


def run():
    protocol=verify()
    batch=trial/"blind"
    batch.mkdir()
    plan={ip:secrets.token_hex(4) for ip in protocol["cases"]}
    save(batch/"jobs.json",plan)
    begin=perf_counter()
    def launch(ip):
        area=batch/ip
        area.mkdir()
        t=perf_counter()
        with (area/"runner.log").open("wb") as out:
            p=subprocess.run([sys.executable,"-B","-X","utf8",str(Path(__file__).resolve()),"--worker",ip,plan[ip]],
                             cwd=ROOT,stdout=out,stderr=subprocess.STDOUT)
        print(ip,"completed" if not p.returncode else "failed",round(elapsed(t)/1000,1),flush=True)
        return dict(code=p.returncode,elapsed_ms=elapsed(t))
    with ThreadPoolExecutor(max_workers=2) as pool:
        result=dict(zip(plan,pool.map(launch,plan)))
    save(batch/"status.json",dict(runs=result,elapsed_ms=elapsed(begin)))
    assert not any(v["code"] for v in result.values())


if __name__=="__main__":
    assert sys.flags.optimize==0
    if sys.argv[1:2]==["--worker"]:
        worker(sys.argv[2],trial/"blind"/sys.argv[2],sys.argv[3])
    elif sys.argv[1:]==["--run"]:
        run()
