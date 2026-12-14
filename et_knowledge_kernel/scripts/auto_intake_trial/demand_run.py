"""Blind, no-retry study. Run one IP per worker process, two workers at most."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
from pathlib import Path
from time import perf_counter
import io
import secrets
import subprocess
import sys
import traceback

from demand_plan import AREA,trial,verify,ROOT,sha,read_json,save,digest,learn
from natural_transfer_run import database,config,trial_config,reader,submit,stock,answer,mark,events,model_check,elapsed,provenance
from citation_induction_db import host
from code_sources import function_evidence_refs

BATCH=AREA/"blind"


def recover(path,cfg,author,refs):
    """Exercise existing source checks in a scratch DB, never modify a formal entry."""
    assert cfg["kernel"][0]=="wsl" and "isolated.sh" in " ".join(cfg["kernel"])
    assert cfg["kernel"][cfg["kernel"].index("kernel")+1].endswith("_repair")
    out=path/"add"
    out.mkdir()
    reads=read_json(author/"result.json")["file_reads"]
    citations=function_evidence_refs(cfg,list(cfg["peripherals"]),refs,reads,{})
    assert set(citations)==set(refs)
    with closing(host.Kernel([*cfg["kernel"],"feedback-trial"],out)) as kernel:
        for ref in refs:
            proof,=citations[ref]
            file=Path(proof["path"])
            assert sha(file)==proof["sha256"]
            quote="\n".join(file.read_text(encoding="utf-8-sig").splitlines()[proof["start"]-1:proof["end"]])
            kernel.ask("contribute",source_ref=ref,fact=quote)
    calls=events(out,"kernel.jsonl")
    assert len(calls)==len(refs) and all(e["response"]["ok"] for e in calls)
    return sum(x["response"].get("timing",{}).get("db_us",0) for x in calls)/1000


def execute(ip,path):
    plan=verify()
    task=plan["cases"][ip]
    node=task["node"]
    src=Path(task["file"])
    uid=plan["jobs"][ip]
    z=dict(uid=uid,ip=ip,arms={},readers={})
    def flush():
        save(path/"trace.json",z)
    def ask(cfg,role):
        tag=secrets.token_hex(8)
        response=answer(path,cfg,task["question"],tag)
        assert provenance(stock(cfg,path),cfg)==z["arms"]["baseline" if role=="feedback" else role]["stock"]
        z["readers"][tag]=dict(order=len(z["readers"]),arm=role,thread=model_check(path/tag,"project_knowledge"),**response)
        flush()
        return tag
    t=perf_counter()
    with database(path,uid) as (sql,command):
        sources=config(path,node,[(src,"driver")])
        cfg=trial_config(path,sql,command,node,sources,"baseline")
        resources=[str(src)]
        if task["source"]=="historical":
            h=trial/"blind"/ip
            a=h/"A"
            before,details=submit(path,cfg,a,{},resources,"baseline")
            assert provenance(before,cfg)==read_json(h/"trace.json")["author"]["stock"]
            z["author"]=dict(archived=True,sha=sha(a/"submission.json"),post_ms=details["post_ms"])
            z["arms"]["baseline"]=dict(stock=provenance(before,cfg))
            tag=task["feedback_tag"]
            arm=read_json(h/"trace.json")["readers"][tag]["arm"]
            a_cfg=read_json(h/(arm+".json"))
            a_data=h/arm
            feedback=h/tag
            assert sha(a_data/"submission.json")==z["author"]["sha"]
        else:
            a=path/"A"
            a_cfg=dict(cfg,resources=resources)
            save(path/"A.json",a_cfg)
            (path/"A.txt").write_text(task["task"],encoding="utf8")
            tick=perf_counter()
            with redirect_stdout(io.StringIO()):
                assert reader(path,"A",a)==0
            total=elapsed(tick)
            phases={e["phase"]:e["elapsed_ms"] for e in events(a,"phases.jsonl")}
            assert (a/"user.txt").read_text(encoding="utf8")==task["task"]
            assert read_json(a/"model.json")==dict(actor="author",model=plan["model"],effort=plan["effort"])
            before=stock(cfg,path)
            z["author"]=dict(archived=False,thread=model_check(a,"project_files"),sha=sha(a/"submission.json"),
                             ms=total,post_ms=round(phases["finished"]-phases["agent_returned"],3),
                             warnings=read_json(a/"result.json")["warnings"])
            z["arms"]["baseline"]=dict(stock=provenance(before,cfg))
            a_data=a
            flush()
            tag=ask(cfg,"feedback")
            feedback=path/tag
        assert sha(src)==task["sha"]
        tick=perf_counter()
        signal=learn(a_data,a_cfg,feedback)
        z["signal"]=dict(tag=tag,ms=elapsed(tick),**signal)
        flush()
        if signal["refs"]:
            assert not set(signal["refs"]) & before.keys()
            new_cfg=trial_config(path,sql,command,node,sources,"repair")
            duplicate,stats=submit(path,new_cfg,a,{},resources,"repair")
            assert duplicate==before and sha(path/"repair/submission.json")==z["author"]["sha"]
            tick=perf_counter()
            db=recover(path,new_cfg,a,signal["refs"])
            cost=elapsed(tick)
            after=stock(new_cfg,path)
            assert before.items()<=after.items() and after.keys()-before.keys()==set(signal["refs"])
            z["arms"]["repair"]=dict(stock=provenance(after,new_cfg),add_ms=cost,db_ms=db,base_post_ms=stats["post_ms"])
            flush()
            for role in task["order"]:
                ask(cfg if role=="baseline" else new_cfg,role)
    z["release"]=read_json(path/"release.json")
    z["through_readers_ms"]=elapsed(t)
    flush()
    assert z["release"]==dict(id=uid,removed=True,returncode=0)
    save(path/"rubric.json",{ip:[p["goal"] for p in task["points"]]})
    (path/"grading/empty").mkdir(parents=True)
    (path/(ip+".txt")).write_text(task["question"],encoding="utf8")
    grades={}
    for tag in sorted(z["readers"]):
        grades[tag]=mark(path,ip,tag)
        save(path/"grades.json",grades)
    verify()
    save(path/"complete.json",dict(trace=sha(path/"trace.json"),grades=sha(path/"grades.json"),total_ms=elapsed(t)))


def run():
    plan=verify()
    BATCH.mkdir()
    start=perf_counter()
    def worker(ip):
        path=BATCH/ip
        path.mkdir()
        with (path/"worker.log").open("wb") as log:
            p=subprocess.run([sys.executable,"-B","-X","utf8",str(Path(__file__).resolve()),ip],
                             stdout=log,stderr=subprocess.STDOUT,cwd=ROOT)
        print(ip,p.returncode,flush=True)
        return p.returncode
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=dict(zip(plan["jobs"],pool.map(worker,plan["jobs"])))
    save(BATCH/"status.json",dict(codes=results,elapsed_ms=elapsed(start)))
    assert not any(results.values())


if __name__=="__main__":
    if sys.argv[1:]==["--run"]:
        run()
    else:
        ip=sys.argv[1]
        assert ip in verify()["jobs"]
        try:
            execute(ip,BATCH/ip)
        except Exception:
            (BATCH/ip/"error.txt").write_text(traceback.format_exc(),encoding="utf8")
            raise
