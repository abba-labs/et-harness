"""Recheck raw blind receipts and publish only a reproducible local report."""
from pathlib import Path
import sys
from demand_plan import trial,AREA,read_json,save,digest,sha,ROOT,MODEL
from demand_recovery import learn
from natural_transfer_evidence import inspect_reader
from natural_transfer_run import model_check
from feedback_effect import observe,pair
from feedback_discovery import lines

OUT=ROOT/"docs/evidence/demand-recovery"


def study():
    plan=read_json(AREA/"protocol.json")
    assert (AREA/"seal.sha256").read_text().strip()==sha(AREA/"protocol.json")
    assert plan["signals_sha"]==sha(AREA/"signals.json") and plan["history_sha"]==sha(AREA/"history.json")
    assert (plan["model"],plan["effort"])==(MODEL,"medium")
    for name,pin in plan["software"].items():
        if "/runtime/target/" not in name:
            assert sha(ROOT/name)==pin,name
    work=AREA/"blind"
    status=read_json(work/"status.json")
    assert not any(status["codes"].values()) and status["codes"].keys()==plan["jobs"].keys()
    out={}
    threads=[]
    for ip,task in plan["cases"].items():
        path=work/ip
        meta=read_json(path/"complete.json")
        assert all(sha(path/(key+".json"))==meta[key] for key in ("trace","grades"))
        trace=read_json(path/"trace.json")
        grades=read_json(path/"grades.json")
        signal=trace["signal"]
        uid=plan["jobs"][ip]
        assert trace["release"]==read_json(path/"release.json")==dict(id=uid,removed=True,returncode=0)
        assert not (ROOT/".local/r"/uid).exists()
        assert grades.keys()==trace["readers"].keys()
        tag=signal["tag"]
        if task["source"]=="historical":
            old=trial/"blind"/ip
            assert tag==task["feedback_tag"]
            arm=read_json(old/"trace.json")["readers"][tag]["arm"]
            author=old/arm
            query=old/tag
            assert sha(path/"baseline/submission.json")==trace["author"]["sha"]
        else:
            author=path/"A"
            query=path/tag
            assert trace["readers"][tag]["arm"]=="feedback"
            assert read_json(author/"model.json")==dict(actor="author",model=MODEL,effort="medium")
            assert model_check(author,"project_files")==trace["author"]["thread"]
            threads.append(trace["author"]["thread"])
        assert sha(author/"submission.json")==trace["author"]["sha"]
        assert sha(Path(task["file"]))==task["sha"]
        assert (author/"user.txt").read_text(encoding="utf8")==task["task"]
        check=learn(author,read_json(author.with_suffix(".json")),query)
        assert check=={k:v for k,v in signal.items() if k not in ("ms","tag")}
        result=dict(source=task["source"],author=trace["author"],signal=signal,arms=trace["arms"],
                    release=trace["release"],timing=meta,readers=[],author_answer=read_json(author/"submission.json")["answer"],
                    author_evidence=read_json(author/"submission.json")["evidence"],
                    prior_searches=[r["query"] for r in lines(query/"search.jsonl") if r["origin"]=="agent"])
        for name,b in trace["readers"].items():
            threads.extend((b["thread"],grades[name]["thread"]))
            stock=trace["arms"]["baseline" if b["arm"]=="feedback" else b["arm"]]
            detail=inspect_reader(path,name,b,grades[name],task,stock)
            detail.update(answer=b["answer"],first=[v["ref"].rsplit("/",1)[-1] for v in read_json(path/name/"context.json")["records"].values()])
            result["readers"].append(detail)
        if not signal["refs"]:
            assert len(result["readers"])==1 and set(trace["arms"])=={"baseline"}
            result["comparison"]=dict(status="unchanged",credited=[])
        else:
            assert sha(path/"repair/submission.json")==trace["author"]["sha"]
            assert [row["arm"] for row in result["readers"] if row["arm"]!="feedback"]==task["order"]
            groups={role:[r for r in result["readers"] if r["arm"]==role] for role in ("baseline","repair")}
            stock_pair=pair(*[[observe(path/r["id"]) for r in g] for g in groups.values()])
            assert stock_pair["added"]==signal["refs"]
            for ref in signal["refs"]:
                assert ref in trace["arms"]["repair"]["stock"]
            counts={k:[sum(t) for t in zip(*(r["checked"] for r in g))] for k,g in groups.items()}
            changes=list(zip(counts["baseline"],counts["repair"]))
            gains=[i+1 for i,(old,new) in enumerate(changes) if old==0 and new==2 and task["points"][i]["ref"] in signal["refs"]]
            lost=[i+1 for i,(old,new) in enumerate(changes) if old>new]
            risk=any(r["hard"] or r["unsupported"] for r in groups["repair"])
            unrelated=sorted(set(signal["refs"])-{p["ref"] for p in task["points"]})
            credited=gains if not lost and not risk and not unrelated else []
            result["comparison"]=dict(status="paired",correct_readers=counts,gained=gains,lost=lost,risk=risk,
                unrelated=unrelated,credited=credited,delivery=stock_pair,automatic_release=False)
        out[ip]=result
    assert len(threads)==len(set(threads))
    return dict(seal=sha(AREA/"protocol.json"),sessions=len(threads),model=MODEL,effort="medium",run=status,cases=out)


if __name__=="__main__":
    assert not sys.flags.optimize
    data=study()
    if sys.argv[1:]==["--save"]:
        OUT.mkdir(exist_ok=True,parents=True)
        assert not (OUT/"results.json").exists()
        for key in ("protocol.json","learning.json","checks.json","signals.json","seal.sha256","induction-v0.json"):
            (OUT/key).write_bytes((AREA/key).read_bytes())
        save(OUT/"results.json",data)
        save(AREA/"manifest.json",{p.relative_to(AREA).as_posix():sha(p) for p in sorted(AREA.rglob("*")) if p.is_file() and p!=AREA/"manifest.json"})
        save(OUT/"sha256.json",{p.name:sha(p) for p in [AREA/"manifest.json",*sorted(OUT.glob("*.json"))]})
    else:
        assert len(sys.argv)==1
        assert read_json(OUT/"results.json")==data
        assert all(sha(AREA/k)==v for k,v in read_json(AREA/"manifest.json").items())
        assert all(sha((AREA if k=="manifest.json" else OUT)/k)==v for k,v in read_json(OUT/"sha256.json").items())
    print("sessions",data["sessions"],"ms",data["run"]["elapsed_ms"])
    for ip,c in data["cases"].items():
        print(ip,c["signal"]["reason"],c["comparison"]["credited"],[(b["arm"],sum(b["checked"]),b["status"],round(b["ms"]),len(b["hard"]),len(b["unsupported"])) for b in c["readers"]])
