"""Replay the same FDCAN author, then test the two sealed questions on a disposable database."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
import json
import os
import sys

import fdcan_feedback_holdout as prior
from fact_policy_score import grades
from manual_prose_replay import load, pg_sql, replay, save, snapshot

ROOT = prior.ROOT
OUT = ROOT/".local/tests/fdcan-function-intake-20261208"
ARCHIVE = prior.OUT/"run-00ff4701"
AUTHOR = ARCHIVE/"author-2/A"
CASES = ("sleep","water")
EXPECTED = {fact[1] for case in CASES for fact in prior.FACTS[case]}
HOST = prior.host


def seal():
    OUT.mkdir(parents=True,exist_ok=True)
    if (OUT/"protocol.json").exists():
        raise ValueError("Protocol already frozen")
    prior.verify()
    inputs=[ARCHIVE/"inventory.json",ARCHIVE/"versions.json",AUTHOR/"submission.json",AUTHOR/"host.jsonl",
            AUTHOR/"user.txt",prior.FROZEN,*prior.SOURCES,ROOT/".local/target/release/kernel-cli"]
    inputs.extend(p for p in sorted((ROOT/"adapters/project").glob("*.py"))
                  if p.name not in {"code_sources.py","run_codex.py"})
    inputs.append(Path(__file__).resolve())
    for name in ["sleep.txt","water.txt","rubric.json"]:
        p=prior.OUT/name
        (OUT/name).write_bytes(p.read_bytes())
        inputs.extend([p,OUT/name])
    save(OUT/"protocol.json",dict(model="gpt-6.1-terra",effort="medium",policy=load(ARCHIVE/"versions.json")["current"],
         repeats=2,authors="Replay one immutable pair of model transcript and submission, three independent DB clones per arm.",
         pass_criteria="Exactly five new verified function cards, originals unchanged; duplicate replay adds no cards; each of four independent readers 6/6 supported, no unsupported or hard claims.",
         controls=["wrong digest","missing identity or duplicate definition","incomplete read"],
         baseline_modules={n:HOST.sha(ROOT/"adapters/project"/n) for n in ("code_sources.py","run_codex.py")},
         files={str(p):HOST.sha(p) for p in inputs}))


def verify():
    protocol=load(OUT/"protocol.json")
    assert all(HOST.sha(Path(p))==v for p,v in protocol["files"].items())
    return protocol


def replay_in(cfg, area, source=AUTHOR):
    area.mkdir()
    signed=load(ARCHIVE/"author-2/A.json")
    path=area/"config.json"
    catalog=ROOT/".local/r"/os.environ["ET_KERNEL_MANAGED_TRIAL"]/"code"
    save(path,dict(cfg,resources=signed["resources"],code_catalog=str(catalog)))
    info=replay(path,source,area/"A")
    calls=[r for r in HOST.read_lines(area/"A/kernel.jsonl") if r["request"]["op"]=="contribute"]
    return dict(post_ms=round(info["post_delivery_ms"],3),db_ms=round(sum(r["response"].get("timing",{}).get("db_us",0) for r in calls)/1000,3),
                refs=[r["request"]["source_ref"] for r in calls], statuses=[r["response"]["result"]["status"] for r in calls],
                model_calls=info["live_author_model_calls"])


def run(mode):
    protocol=verify()
    run=OUT/(mode+"-"+os.environ["ET_KERNEL_MANAGED_TRIAL"])
    run.mkdir()
    modules={n:HOST.sha(ROOT/"adapters/project"/n) for n in protocol["baseline_modules"]}
    if mode=="baseline":
        assert modules==protocol["baseline_modules"]
    save(run/"implementation.json",modules)
    cfg,arms=prior.setup(run,ARCHIVE.name)
    assert arms["current"]==protocol["policy"]
    original=load(ARCHIVE/"inventory.json")
    original_by_ref={r["source_ref"]:r for r in original}
    times=[]
    for i in (1,2,3):
        db="fdcan_function_"+str(i)
        pg_sql("CREATE DATABASE "+db+" TEMPLATE feedback_fdcan")
        reader_cfg=dict(cfg,kernel=["ET_KERNEL_DATABASE="+db if arg=="ET_KERNEL_DATABASE=feedback_fdcan" else arg for arg in cfg["kernel"]])
        assert snapshot(reader_cfg,run)["proposals"]==original
        row=replay_in(reader_cfg,run/f"replay-{i}")
        stock=snapshot(reader_cfg,run)["proposals"]
        by_ref={r["source_ref"]:r for r in stock}
        assert all(by_ref[k]==v for k,v in original_by_ref.items())
        added=[r for k,r in by_ref.items() if k not in original_by_ref]
        assert {r["verification"]["symbol"] for r in added}==(set() if mode=="baseline" else EXPECTED)
        assert all(r["verification_scope"]=="versioned_code" for r in added)
        assert len(added)==(0 if mode=="baseline" else 5)
        row["new_cards"]=len(added)
        times.append(row)
    save(run/"author-replays.json",times)
    save(run/"inventory.json",stock)
    if mode=="baseline":
        print("old entrance reproduced",times,flush=True)
        return
    again=replay_in(reader_cfg,run/"duplicate")
    assert snapshot(reader_cfg,run)["proposals"]==stock
    save(run/"repeat-delivery.json",again)
    records=[dict(ref=r["source_ref"],text=r["proposal"]["quote"]) for r in stock]
    present={c:prior.matches(c,records) for c in CASES}
    assert all(all(refs) for refs in present.values())
    save(run/"fact-sources.json",present)
    HOST.OUT=OUT
    jobs=[("sleep",1),("water",1),("water",2),("sleep",2)]
    def call(pair):
        c,i=pair
        return HOST.read_once(run,reader_cfg,arms["current"],dict(case=c,repeat=i,narrow=False),"current")
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows=list(pool.map(call,jobs))
    save(run/"reader-receipts.json",rows)
    assert all(r["valid"] and not r["failures"] for r in rows)
    assert len({r["session"] for r in rows})==4
    marks=grades(OUT,run,rows)
    for r in rows:
        mark=marks[r["id"]]
        case=r["case"]
        answer=load(run/r["id"]/"result.json")
        events=HOST.read_lines(run/r["id"]/"search.jsonl")
        first=[e for e in events if e["origin"]!="agent"]
        cited=[v for e in events for k,v in e["records"].items() if k in answer["evidence"] and v["ref"]==answer["refs"].get(k)]
        r.update(first=[bool(refs) for refs in prior.matches(case,[v for e in first for v in e["records"].values()])],
                 cited=[bool(refs) for refs in prior.matches(case,cited)],supported=[mark[f"f{i}"]["ok"] for i in range(1,7)],
                 hard=mark["hard_errors"],unsupported=mark["unsupported"])
    assert snapshot(reader_cfg,run)["proposals"]==stock
    verify()
    save(run/"readers.json",rows)
    passed=all(all(r["supported"]) and all(r["cited"]) and not r["hard"] and not r["unsupported"] for r in rows)
    save(run/"acceptance.json",dict(passed=passed,stock_before=len(original),stock_after=len(stock),
         author_median_ms=median(r["post_ms"] for r in times),unchanged_after_readers=True,policy=arms["current"],
         scores=[dict(case=r["case"],repeat=r["repeat"],score=sum(r["supported"]),hard=r["hard"],unsupported=r["unsupported"],
                      ms=r["ms"],search_ms=r["search_ms"]) for r in rows]))
    print("scores",[(r["case"],sum(r["supported"]),r["hard"],r["unsupported"]) for r in rows],flush=True)


if __name__=="__main__":
    if sys.argv[1]=="seal":
        seal()
    elif sys.argv[1] in ("baseline","candidate"):
        run(sys.argv[1])
