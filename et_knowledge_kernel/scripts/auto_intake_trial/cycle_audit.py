"""Read-only audit, feature ablation and ordered replay. Never publishes an action."""
from pathlib import Path
from statistics import median
import json
import sys
import runpy

from cycle_reader import BATCH,assignment
from cycle_features import AREA,ROOT,HAL,verified,save,read_json,sha,digest,derive,identity,bundle
from feedback_credit import measure
from feedback_ledger import EvidenceLog,attribute
from tempfile import TemporaryDirectory
from feedback_discovery import lines
from natural_transfer_evidence import inspect_reader
from natural_transfer_run import model_check

OUT=ROOT/"docs/evidence/feedback-cycle"


def probes(plan):
    logs={}
    for name in ("probe","probe-one","probe-busy-null"):
        p=AREA/name
        r=read_json(p/"results.json")
        assert r["program_sha256"]==sha(p/"probe.c")
        assert all(sha(Path(file))==value for file,value in r["headers_sha256"].items())
        assert r["runs"][0]["rows"]==r["runs"][1]["rows"] and len(r["runs"][0]["rows"])==11
        for ip,task in plan["cases"].items():
            sym=task["ref"].rsplit("/",1)[-1]
            ref=r["sources"][sym]
            a,b=ref["span"]
            text="\n".join(Path(task["file"]).read_text(encoding="utf-8-sig").splitlines()[a-1:b])
            assert ref["file_sha256"]==task["sha"]==sha(Path(task["file"]))
            assert digest(text)==task["points"][0]["body_hash"]
            assert text in (p/"probe.c").read_text(encoding="utf8")
        logs[name]=r
    return logs


def verify_source(table):
    roots=[HAL.parent/"Inc",HAL.parents[1]/"CMSIS/Include",HAL.parents[1]/"CMSIS/Device/ST/STM32F4xx/Include"]
    for m in table.values():
        path,=[d/m["file"] for d in roots if (d/m["file"]).is_file()]
        assert sha(path)==m["sha"]
        actual=path.read_text(encoding="utf-8-sig").splitlines()[m["start"]-1:m["end"]]
        assert actual==m["quote"].splitlines()


def measure_case(ip,task,group,table,memory):
    folder=BATCH/ip
    a=AREA/"authors"/ip
    meta=read_json(a/"done.json")
    assert group["author"]==sha(a/"done.json")
    assert meta["release"]==dict(id=task["uid"],removed=True,returncode=0)
    assert not (ROOT/".local/r"/task["uid"]).exists()
    assert sha(a/"A/submission.json")==meta["submission"] and sha(a/"shelf.json")==meta["shelf"]
    assert model_check(a/"A","project_files")==meta["thread"]
    assert (a/"A/user.txt").read_text(encoding="utf8")==task["task"]
    original=read_json(a/"shelf.json")
    sealed=read_json(folder/"done.json")
    assert all(sha(folder/(k+".json"))==sealed[k] for k in ("answers","grades"))
    reads=read_json(folder/"answers.json")
    grades=read_json(folder/"grades.json")
    assert reads.keys()==grades.keys()==group["jobs"].keys()
    threads=[meta["thread"]]
    outputs=[]
    for tag,job in group["jobs"].items():
        threads.extend([reads[tag]["thread"],grades[tag]["thread"]])
        snapshot=read_json(folder/(tag+".shelf"))
        assert job["shelf"]==digest(snapshot)
        for arm in job["arms"]:
            expected,_=bundle(original,task,table,arm,memory)
            assert expected==snapshot
        detail=inspect_reader(folder,tag,reads[tag],grades[tag],task,meta)
        r=folder/tag
        cfg=read_json(r/"query-config.json")
        assert cfg["code_pins"]==group["base"]["code_pins"]
        assert cfg["kernel"][-1]==str(folder/(tag+".shelf"))
        cards={c["proposal"]["id"]:c for c in snapshot["current"]["proposals"]}
        context=read_json(r/"context.json")
        searches=list(lines(r/"search.jsonl"))
        used=read_json(r/"result.json")["refs"]
        seen=set()
        defs=set()
        raw_bytes=0
        for req in searches:
            for k,rec in req["records"].items():
                assert cards[k]["source_ref"]==rec["ref"]
                macros=rec.get("macro_definitions",[])
                assert macros==cards[k].get("macro_definitions",[])
                if rec["ref"]==task["ref"]:
                    seen.update(x["symbol"] for x in macros)
                    if k in used:
                        defs.update(x["symbol"] for x in macros)
                if macros:
                    raw_bytes+=len(json.dumps(macros,ensure_ascii=False,separators=(",",":")).encode())
        initial=[x["ref"] for x in context["records"].values()]
        m=read_json(r/"metrics.json")
        outputs.append(dict(**detail,arms=job["arms"],shelf=job["shelf"],answer=reads[tag]["answer"],
            first=initial,visible_dependencies=sorted(seen),cited_dependencies=sorted(defs),
            macro_json_bytes=raw_bytes,input_tokens=sum(v.get("input_tokens",0) for v in m["token_usage"])))
    bundles={k:[r for r in outputs if k in r["arms"]] for k in verified()["arms"]}
    assert all(len(g)==2 for g in bundles.values())
    assert all(g[0]["shelf"]==g[1]["shelf"] for g in bundles.values())
    assert len({tuple(x["first"]) for x in outputs})==1
    plain=bundles["unchanged"]
    outcomes={}
    for k,g in bundles.items():
        if g[0]["shelf"]==plain[0]["shelf"]:
            outcomes[k]=dict(evidence="unchanged",decision="no_change",automatic_release=False)
            continue
        supplied=all(b["visible_dependencies"] for b in g)
        linked=all(b["cited_dependencies"] for b in g)
        decision=measure(plain,g,added=True,authenticated=True,delivered=supplied,relevant=linked)
        control=read_json(folder/(plain[0]["id"]+".shelf"))
        tested=read_json(folder/(g[0]["id"]+".shelf"))
        def supplied_names(s):
            return {m["symbol"] for c in s["current"]["proposals"] for m in c.get("macro_definitions",[])}
        changes=sorted(supplied_names(tested)-supplied_names(control))
        decision["changes"]=changes
        decision["attribution"]=attribute(decision,GOALS[ip],changes,plain,g)
        outcomes[k]=decision
    return threads,dict(author=meta,reader_ms=sealed["ms"],choices=outcomes,readers=outputs,
                        source=task["ref"],question=task["question"],selection_ms=group["cost_ms"])


def totals(data,arm):
    rows=[r for g in data.values() for r in g["readers"] if arm in r["arms"]]
    assert len(rows)==2*len(data)
    return dict(readers=len(rows),possible=4*len(rows),raw=sum(sum(r["raw"]) for r in rows),
                checked=sum(sum(r["checked"]) for r in rows),
                strict_full=sum(all(r["checked"]) and not r["hard"] and not r["unsupported"] for r in rows),
                hard=sum(bool(r["hard"]) for r in rows),unsupported=sum(bool(r["unsupported"]) for r in rows),
                queries=sum(r["tools"] for r in rows),median_ms=round(median(r["ms"] for r in rows),3),
                median_search_ms=round(median(r["search_ms"] for r in rows),3),
                extra_bytes=sum(r["macro_json_bytes"] for r in rows),
                tokens=sum(r["input_tokens"] for r in rows))


# This evaluation-only mapping is never supplied to the selector, reader or author.
# Empty tuples denote objectives not isolated by one changed definition.
LOCK=("__HAL_LOCK",)
GOALS={"usart":[(),(),LOCK,LOCK],"smartcard":[LOCK,LOCK,(),()],"hcd":[LOCK,LOCK,(),()],
       "iwdg":[(),("__HAL_IWDG_RELOAD_COUNTER",),("__HAL_IWDG_RELOAD_COUNTER","IWDG_KEY_RELOAD"),()]}


def ordered(cases,plan,table,memory,proof):
    """Open a fresh SQLite connection per operation and verify a complete replay is idempotent."""
    action,=memory
    with TemporaryDirectory(dir=AREA) as tmp:
        path=Path(tmp)/"receipts.sqlite"
        log=EvidenceLog(path)
        seed=dict(status="reproduced",source=proof["source"],function=proof["function_body"])
        assert log.record(action,proof["counterexample"],seed)
        assert not log.record(action,proof["counterexample"],seed)
        assert EvidenceLog(path).state()==memory
        trajectory=[]
        for ip,case in cases.items():
            state=EvidenceLog(path).state()
            task=plan["cases"][ip]
            base=read_json(AREA/"authors"/ip/"shelf.json")
            chosen,_=bundle(base,task,table,"feedback",state)
            key=digest(chosen)
            readers=[r for r in case["readers"] if r["shelf"]==key]
            assert len(readers)==2
            arm="unchanged" if digest(base)==key else "feedback"
            decision=case["choices"][arm]
            if arm!="unchanged":
                record=decision["attribution"]
                scope=digest([task["node"],task["sha"],task["question"],task["points"]])
                assert {identity(table[m]) for m in decision["changes"]}=={action}
                assert log.record(action,scope,record)
                assert not EvidenceLog(path).record(action,scope,record)
            now=EvidenceLog(path).state()
            trajectory.append(dict(ip=ip,previous=digest(state),choice=arm,selected=key,
                checked=sum(sum(r["checked"]) for r in readers),
                disposition=decision.get("attribution",{}).get("status",decision["decision"]),
                hard=sum(bool(r["hard"]) for r in readers),unsupported=sum(bool(r["unsupported"]) for r in readers),
                ms=[r["ms"] for r in readers],after=digest(now)))
        receipts=log.history()
        for r in receipts:
            assert not EvidenceLog(path).record(r["action"],r["scope"],r["record"])
        assert log.history()==receipts and EvidenceLog(path).state()==now
        return dict(rounds=trajectory,state=now,published=False,receipts=receipts,after_duplicate_replay=len(log.history()))


def report():
    plan=verified()
    assignment_data=assignment()
    study=read_json(BATCH/"status.json")
    assert not any(study["codes"].values()) and set(study["codes"])==set(plan["cases"])
    assert sha(AREA/"history.json")==plan["history_sha"]
    assert not any(read_json(AREA/"authors/status.json")["jobs"].values())
    catalog=read_json(AREA/"catalog.json")
    table=catalog["definitions"]
    verify_source(table)
    proof=derive(table)
    assert proof==assignment_data["counterexample"]==catalog["discovery"]
    training=runpy.run_path(str(ROOT/"scripts/test-feedback-credit.py"))["replay"]()
    threads=[]
    cases={}
    for ip,task in plan["cases"].items():
        sessions,row=measure_case(ip,task,assignment_data["cases"][ip],table,proof["memory"])
        threads.extend(sessions)
        cases[ip]=row
    assert len(set(threads))==len(threads)
    assert len(threads)==sum(1+len(c["readers"])*2 for c in cases.values())
    return dict(software=assignment_data["pins"],history=training,first=proof,model=plan["model"],effort=plan["effort"],
                sessions=len(threads),author_wall_ms=read_json(AREA/"authors/status.json")["ms"],
                reader_and_judge_wall_ms=study["ms"],table_ms=catalog["index_ms"],
                totals={k:totals(cases,k) for k in plan["arms"]},cases=cases,execution=probes(plan),
                sequential=ordered(cases,plan,table,proof["memory"],proof))


def main():
    assert not sys.flags.optimize
    data=report()
    if sys.argv[1:]==["--save"]:
        OUT.mkdir(parents=True,exist_ok=True)
        assert not (OUT/"results.json").exists()
        save(OUT/"results.json",data)
        for file in (AREA/"plan.json",AREA/"catalog.json",BATCH/"assignment.json",AREA/"plan.sha256",BATCH/"assignment.sha256"):
            (OUT/file.name).write_bytes(file.read_bytes())
        save(AREA/"manifest.json",{f.relative_to(AREA).as_posix():sha(f) for f in sorted(AREA.rglob("*")) if f.is_file() and f!=AREA/"manifest.json"})
        scripts=[ROOT/"adapters/project/feedback_ledger.py",ROOT/"adapters/project/feedback_credit.py",ROOT/"scripts/test-feedback-credit.py",*sorted(Path(__file__).parent.glob("cycle_*.py"))]
        save(OUT/"checksums.json",{f.relative_to(ROOT).as_posix():sha(f) for f in [AREA/"manifest.json",*scripts,*sorted(OUT.iterdir())]})
    else:
        assert not sys.argv[1:] and read_json(OUT/"results.json")==json.loads(json.dumps(data))
        assert all(sha(AREA/k)==h for k,h in read_json(AREA/"manifest.json").items())
        assert all(sha(ROOT/k)==h for k,h in read_json(OUT/"checksums.json").items())
    print(data["sessions"],data["totals"])
    print([(k,g["choices"]["feedback"]["decision"]) for k,g in data["cases"].items()])


if __name__=="__main__":
    main()
