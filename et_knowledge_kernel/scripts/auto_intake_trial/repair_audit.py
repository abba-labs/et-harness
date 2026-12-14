"""Rebuild the records, replay scoring and recheck the frozen study. No new model, V8 or DB required."""
from collections import Counter
from statistics import median
from contextlib import nullcontext
from unittest.mock import patch
from repair_source import ROOT,LAB,Path,spec,read_json,sha,digest,save,locked,sys,MODEL
from repair_memory import lesson,training_input,LEARN,BASE,PICK,selections,fetch,judge,catalog,expand
from repair_loop import programs,checked,HERE,HOME
from repair_reuse import manifest,DIR,sample,mem,rr,trace,inputs,updated,QUESTIONS
from repair_checks import safety
from verified_reward_run import model_check
from repair_trace import gaps
import json

OUT=ROOT/"docs/evidence/self-repair"
PHASES=["discovery","validation","read-confirm","read-forward","transfer-read"]
def verify_data():
    assert not sys.flags.optimize
    p=spec()
    trials={}
    authors={}
    observations={}
    threads=[]
    learning={}
    for ip,c in p["cases"].items():
        r=trace(ip)
        folder=LAB/"authors"/ip
        a=read_json(folder/"done.json")
        assert model_check(folder/"A","project_files")==a["thread"]
        assert read_json(folder/"A/model.json")==dict(actor="author",model=MODEL,effort="medium")
        assert (folder/"A/user.txt").read_text(encoding="utf8")==c["task"]
        threads.append(a["thread"])
        authors[ip]=dict(a,question=c["question"],symbol=c["symbol"],history=c["previous_substring_hits"])
        i=LAB/"checks"/ip
        o=locked(i/"oracle.json")
        inf=locked(i/"influence.json")
        assert inf["coverage"]==sha(i/"coverage.json") and inf["hashes"][0]==inf["hashes"][1]
        assert sha(i/"probe-one/contrast.c")==inf["program"]
        alt=locked(DIR/ip/"reference.json")
        assert alt["digests"][0]==alt["digests"][1]
        assert not {tuple(v) for v,y in alt["rows"]}&{tuple(v) for v,y in o["rows"]}
        assert len(alt["rows"])==512
        observations[ip]=dict(used=r["executed"],added=sorted(r["added"]),changed=inf["changed"],unchanged=inf["unchanged"],
            probes=inf["comparisons"],cases=len(o["rows"]),inputs=len(alt["rows"]),timing_ms=dict(reference=o["total_ms"],index=o["index_ms"],trace=r["ms"],influence=inf["elapsed_ms"],next=alt["ms"]),
            proofs={n:sha(i/(n+".json")) for n in ("coverage","oracle","influence")},new_check=sha(DIR/ip/"reference.json"))
    for folder,data in ((HOME,programs()),(HERE,checked())):
        for key,v in data.items():
            threads.append(v["thread"])
            proposal=read_json(folder/key/"program.json")
            learning[key]=dict(v,diagnosis=proposal["diagnosis"],basis=proposal["basis"],program=proposal["source"])
    assert read_json(BASE/"lesson/input.json")==training_input()
    threads.append(fetch(BASE/"lesson",LEARN)["thread"])
    learning["note"]=dict(fetch(BASE/"lesson",LEARN),observation=lesson())
    selector={}
    for side in ("confirm","forward"):
        selected=selections(side)
        for ip,items in selected.items():
            selector[ip]=items
            for v in items.values():threads.append(v["run"]["thread"])
    memory=manifest()
    snapshot={}
    protections=locked(DIR/"protection.json")
    assert safety()==(protections["checks"],protections["assessment"])
    for ip,data in memory["policy"].items():
        scope,old,new,used,index=sample(ip)
        assert data["scope"]==scope and data["snapshot"]==mem.learn(scope,old,new,used,index)
        if data["snapshot"]:
            d=DIR/ip/"fresh"
            r=fetch(d,PICK)
            threads.append(r["thread"])
            info=dict(catalog(ip),task=QUESTIONS[ip][1],note="")
            assert info==read_json(d/"input.json")
            fresh=expand(read_json(d/"selection.json")["names"],info["names"],index)[0]
            selector[ip]["fresh"]=dict(run=r,selected=fresh)
        snapshot[ip]=dict(data,intersection=sorted(set.intersection(*(set(r["sources"]) for r in new))))
    from repair_boundary import ablate
    boundary=locked(DIR/"boundary.json")
    assert boundary["replay"]==ablate()
    for ip,c in boundary["changed"].items():
        assert c["source"]==sha(DIR/ip/"changed.c") and c["hashes"][0]==c["hashes"][1]
        assert c["script"]==sha(Path(__file__).with_name("repair_boundary.py"))
        assert c["previous"]==snapshot[ip]["scope"]["invocation"]!=c["current"]
        assert not mem.retrieve(snapshot[ip]["snapshot"],snapshot[ip]["expected"],dict(snapshot[ip]["scope"],invocation=c["current"]),inputs(ip)[3])
    unique={}
    for label in PHASES:
        d=LAB/label
        groups=locked(d/"plan.json")["groups"]
        rows=locked(d/"report.json")
        with (patch.object(rr,"inputs",updated) if label=="transfer-read" else nullcontext()):
            checks=rr.verify(label)
        assert set(rows)==set(checks)
        for tag,r in rows.items():
            actual=checks[tag]
            actual["grading_ms"]=r["grading_ms"]
            assert r==actual
            threads.append(r["thread"])
            ip=r["ip"]
            assert r["sent"]["target_seen"]
            r["missing"]=gaps(ip,r["sent"]["symbols"])
            r["missing_changed"]=sorted(set(r["missing"])&set(observations[ip]["changed"]))
            if label=="transfer-read":
                # Coverage fields here refer to the first call site, NOT a new support judgement.
                r["coverage_source"]="previous_call"
        if label.startswith("read-"):
            side=label[5:]
            decision=locked(BASE/side/"decision.json")
            assert decision["results"]==judge(side,rows) and decision["report"]==sha(d/"report.json")
            for ip,g in groups.items():
                for k,v in g["methods"].items():
                    if k!="prior":assert v==selector[ip][k]["selected"]
        if label=="transfer-read":
            for ip,g in groups.items():
                assert g["task"]==QUESTIONS[ip][1]
                m=snapshot[ip]
                frozen=m["snapshot"]
                if frozen:
                    assert g["methods"]["fresh"]==selector[ip]["fresh"]["selected"]
                    assert g["methods"]["remember"]==mem.retrieve(frozen,m["expected"],m["scope"],inputs(ip)[3])
                else:assert g["methods"]["remember"]==g["methods"]["prior"]
        trials[label]=dict(groups=groups,rows=rows,timing=locked(d/"status.json")["ms"])
        unique[label]=len(rows)
    assert len(threads)==len(set(threads))
    return dict(threads=len(threads),distinct=unique,model=MODEL,effort="medium",authors=authors,observations=observations,
                induction=learning,selector=selector,retained=snapshot,protection=protections,phases=trials,boundaries=boundary)
def summary(data):
    tables={}
    for label,q in data["phases"].items():
        tables[label]={}
        for ip,g in q["groups"].items():
            methods={}
            for k in g["methods"]:
                vals=[r for r in q["rows"].values() if r["ip"]==ip and k in r["methods"]]
                assert len(vals)==(1 if label in ("discovery","validation") else 2)
                methods[k]=dict(n=len(vals),ok=sum(r["ok"] for r in vals),wrong=sum(r["score"]["label"]=="wrong" for r in vals),
                        grade=dict(Counter(r["score"]["label"] for r in vals)),coverage_gaps=vals[0]["missing"],influence_gaps=vals[0]["missing_changed"],
                        reader_s=round(sum(r["ms"] for r in vals)/1000,3),lookup_ms=round(sum(r["search_ms"] for r in vals),3),
                        input_tokens=sum(r["usage"]["input_tokens"] for r in vals),records=[r["tag"] for r in vals])
            tables[label][ip]=methods
    pairs=[]
    for ip,m in tables["transfer-read"].items():
        for n in range(2):
            rows=data["phases"]["transfer-read"]["rows"]
            def pick(k):
                entry,=[r for r in rows.values() if r["ip"]==ip and k in r["methods"] and r["rep"]==n]
                return entry
            a,b=pick("prior"),pick("remember")
            pairs.append(dict(ip=ip,rep=n,baseline=a["ok"],candidate=b["ok"],incorrect=b["score"]["label"]=="wrong",
                qualified=all(r["score"]["label"] in ["pass","wrong"] or r["status"]=="insufficient" for r in [a,b])))
    # A correct numerical answer with a citation can still lack the definitions needed to reproduce it.
    confirm=data["phases"]["validation"]["rows"]
    shared=set.intersection(*(set(r["sent"]["symbols"]) for r in confirm.values() if r["ok"]))
    validation_missing=sorted(set(data["observations"][spec()["train"][0]]["changed"])-shared)
    assert validation_missing
    costs={}
    for key in ("prior","remember","fresh"):
        group=data["phases"]["transfer-read"]
        matched=[r for r in group["rows"].values() if key in r["methods"] and data["retained"][r["ip"]]["snapshot"]]
        n=len(matched)
        timings=[group["groups"][r["ip"]]["timing"] for r in matched]
        costs[key]=dict(n=n,correct=sum(r["ok"] for r in matched),
                  mean_reader_ms=round(sum(r["ms"] for r in matched)/n,3),mean_tool_ms=round(sum(r["search_ms"] for r in matched)/n,3),
                  mean_input_tokens=round(sum(r["usage"]["input_tokens"] for r in matched)/n),
                  preparation_ms=round(sum(t["fresh_ms"] if key=="fresh" else t["remember_ms"] if key=="remember" else t["prior"]["prior"]["ms"] for t in timings)/n,3))
    return dict(threads=data["threads"],unique=data["distinct"],tables=tables,pairs=pairs,decision=mem.assess(pairs),release=False,
                comparable=costs,validation_intersection_missing=validation_missing)
def inventory():
    files=[p for p in LAB.rglob("*") if p.is_file() and not p.is_relative_to(LAB/"v8")]
    scripts=Path(__file__).resolve().parent
    files+=list(scripts.glob("repair_*.py"))+[scripts/"evidence_memory.py"]
    files+=[scripts/(name+".py") for name in ("induce_program","induce_blind","utility_trial","utility_outcomes","induce_audit","induce_recheck","cycle_features","cycle_author","verified_reward_run","cycle_audit")]
    files+=list((ROOT/"adapters/project").glob("*.py"))
    return {p.relative_to(ROOT).as_posix():sha(p) for p in sorted(files)}
def main(write=False):
    data=verify_data()
    report=summary(data)
    if write:OUT.mkdir()
    files={}
    for name,obj in [("summary",report),*data.items()]:
        if not isinstance(obj,dict):continue
        path=OUT/(name+".json")
        if write:save(path,obj)
        assert obj==read_json(path)
        files[path.relative_to(ROOT).as_posix()]=sha(path)
    files.update(inventory())
    if write:save(OUT/"checksums.json",files)
    assert read_json(OUT/"checksums.json")==files
    print("validated",len(files),data["distinct"],data["threads"],report["decision"])
if __name__=="__main__":main(sys.argv[1:]==["archive"])
