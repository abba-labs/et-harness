"""Final blind check of the strategy selected from four previous tasks."""
from copy import deepcopy
import sys

from holdout_cycle import AREA,ROOT,OLD,scope,sha,digest,select,read_json,save,pick_cycle,Path,a,b
import holdout_cycle
import cycle_audit as audit

PROBE=ROOT/".local/holdout-pvd-proof"
OUT=ROOT/"docs/evidence/feedback-cycle-holdout"


def selection_tests():
    data=read_json(OLD/"results.json")
    choices=[]
    for length in range(1,len(data["cases"])+1):
        choices.append(select(dict(cases=dict(list(data["cases"].items())[:length])))["selected"])
    assert choices==["unchanged","fixed_return","fixed_return","all_called"]
    modified=deepcopy(data)
    test=next(q for q in modified["cases"]["hcd"]["readers"] if "all_called" in q["arms"])
    test["hard"]=["synthetic check"]
    rejected=select(modified)
    assert rejected["selected"]=="fixed_return"
    duplicate=deepcopy(data)
    rows=[q for q in duplicate["cases"]["usart"]["readers"] if "all_called" in q["arms"]]
    rows[1]["id"]=rows[0]["id"]
    try:
        select(duplicate)
    except ValueError:
        pass
    else:
        raise AssertionError("counted the same reader twice")
    return dict(ordered_prefix_replay=choices,simulated_hard=rejected["selected"],duplicate_rejected=True)


def holdout():
    assert not sys.flags.optimize
    scope()
    audit.AREA=AREA
    audit.BATCH=b.BATCH
    plan=a.verified()
    frozen=read_json(AREA/"frozen.json")
    choice=read_json(AREA/"choice.json")
    assert frozen==dict(plan=sha(AREA/"plan.json"),choice=sha(AREA/"choice.json"))
    assert choice["selector"]==sha(Path(pick_cycle.__file__)) and choice["runner"]==sha(Path(holdout_cycle.__file__))
    assert choice["history"]==sha(OLD/"results.json")
    assert all(choice[k]==v for k,v in select(read_json(OLD/"results.json")).items())
    assignment=b.assignment()
    definitions=read_json(AREA/"catalog.json")
    audit.verify_source(definitions["definitions"])
    probe=read_json(PROBE/"results.json")
    task=plan["cases"]["pwr"]
    assert probe["source"]["sha256"]==task["sha"]==sha(Path(task["file"]))
    code=Path(task["file"]).read_text(encoding="utf-8-sig")
    symbol=task["ref"].rsplit("/",1)[-1]
    lo,hi=a.function_spans(code)[symbol]
    assert probe["source"]["span"]==[lo,hi]
    body="\n".join(code.splitlines()[lo-1:hi])
    assert digest(body)==task["points"][0]["body_hash"] and body in (PROBE/"probe.c").read_text(encoding="utf8")
    assert all(sha(Path(k))==v for k,v in probe["headers_sha256"].items())
    assert sha(PROBE/"probe.c")==probe["program_sha256"]
    assert len(probe["runs"])==2 and probe["runs"][0]["rows"]==probe["runs"][1]["rows"]
    assert probe["runs"][0]["rows"]==["0,8,0,0,8","1,65536,1,65536,65536","2,65544,1,65544,65536"]
    # No attempt to award any single dependency a win from a multi-definition bundle.
    audit.GOALS["pwr"]=[(),(),(),()]
    threads,data=audit.measure_case("pwr",task,assignment["cases"]["pwr"],definitions["definitions"],definitions["discovery"]["memory"])
    assert len(threads)==len(set(threads))
    prior=read_json(OLD/"results.json")
    prior_ids={r["id"] for c in prior["cases"].values() for r in c["readers"]}
    assert not prior_ids.intersection(r["id"] for r in data["readers"])
    selected=choice["selected"]
    assert len([r for r in data["readers"] if selected in r["arms"]])==2
    return dict(choice=choice,source_proof=probe,selection_guards=selection_tests(),ip="pwr",sessions=len(threads),
                model=plan["model"],effort=plan["effort"],study=data,history_count=plan["history_count"],
                author_ms=read_json(AREA/"authors/status.json")["ms"],readers_ms=read_json(b.BATCH/"status.json")["ms"],
                precomputation_ms=definitions["index_ms"],production=False,
                totals={k:audit.totals({"pwr":data},k) for k in plan["arms"]})


if __name__=="__main__":
    result=holdout()
    if sys.argv[1:]==["--save"]:
        OUT.mkdir(exist_ok=True,parents=True)
        assert not (OUT/"results.json").exists()
        save(OUT/"results.json",result)
        for path in [AREA/"plan.json",AREA/"choice.json",AREA/"frozen.json",AREA/"catalog.json",b.BATCH/"assignment.json"]:
            (OUT/path.name).write_bytes(path.read_bytes())
        save(AREA/"manifest.json",{p.relative_to(ROOT).as_posix():sha(p) for d in (AREA,PROBE)
            for p in sorted(d.rglob("*")) if p.is_file() and p!=AREA/"manifest.json"})
        extra=[Path(__file__).with_name(n+".py") for n in ("holdout_cycle","pick_cycle","probe_pvd")]
        save(OUT/"checksums.json",{p.relative_to(ROOT).as_posix():sha(p)
            for p in [Path(__file__),*extra,AREA/"manifest.json",*sorted(OUT.iterdir())]})
    else:
        import json
        assert not sys.argv[1:]
        assert json.loads(json.dumps(result))==read_json(OUT/"results.json")
        for f in (AREA/"manifest.json", OUT/"checksums.json"):
            assert all(sha(ROOT/k)==v for k,v in read_json(f).items())
    print(result["sessions"],result["choice"]["selected"],result["totals"])
