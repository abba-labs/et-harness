"""Adversarial replay, independent inputs only. No LLM and no writes to the archived tasks."""
from collections import Counter
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
import sys
from demand_plan import AREA,trial,read_json,save,sha
from demand_recovery import learn,locate
from discover_gaps import scan,TESTS
from discovery_replay import rebuild
from code_sources import register
from span_controls import HISTORY


def controls():
    checks={}
    with TemporaryDirectory(dir=AREA) as scratch:
        base=Path(scratch)
        node="board.port"
        src=base/"port.c"
        src.write_text("int Port_Hold(void)\n{\n return PORT_LATCH;\n}\n"
                       "int Port_Read(void)\n{\n return PORT_VALUE;\n}\n"
                       "int Port_Idle(void)\n{\n return PORT_COUNT;\n}\n",encoding="utf8")
        owner=node+"/driver/port.c"
        pin=sha(src)
        descriptor=dict(node=node,kind="driver",name=src.name,path=str(src),sha256=pin)
        cfg=dict(code_catalog=str(base/"catalog"),code_pins=register(base/"catalog",[descriptor]))
        ref=f"code:sha256:{pin}#{owner}/Port_Hold"
        def test(name,*,requested=("Port_Hold",),wanted=False,excluded=(),read=12,lo=1,hi=12,
                 version=pin,scope=None,other=False,owner_node=node):
            span=dict(path=str(src),sha256=version,start=lo,end=hi)
            reads={str(src):[dict(start=1,end=read,sha256=pin)]}
            if other:
                reads[str(base/"also/port.c")]=list(reads[str(src)])
            got=locate(cfg,owner_node,set(requested),set(excluded),scope or {},reads,[span])
            checks[name]=[s.rsplit("/",1)[-1] for s in got]
            assert got==([ref] if wanted else []),name
        test("one_requested_among_three",wanted=True)
        test("last_brace_only",hi=3,wanted=True)
        test("empty_demand",requested=[])
        test("abbreviation_not_demand",requested=["Hold"])
        test("unrelated_function",requested=["Port_Idle"],hi=4)
        test("missing_executable_line",hi=2)
        test("uncited_declaration",lo=2)
        test("not_read_through_end",read=3)
        test("wrong_sha",version="0"*64)
        test("wrong_node",owner_node="board.other")
        test("two_read_copies",other=True)
        test("already_in_stock",excluded=[ref])
        test("lookup_only",scope={"declaration_lookup":"function"})
        test("reference_only",scope={"references_only":[ref]})
        test("explicit_scope",scope={"fact_mark_trial":True})
        other=base/"duplicate.c"
        other.write_bytes(src.read_bytes())
        cfg["code_pins"]=register(base/"catalog",[descriptor,dict(descriptor,path=str(other),name=other.name)])
        test("duplicate_definition")
    return checks


def archive():
    start=perf_counter()
    status,rows,authors=scan()
    records=[]
    for b in rows:
        if b["status"]!="insufficient":
            continue
        for a in authors.get((b["db"],b["node"]),[]):
            if a["version"]!=b["edition"] or a["time"]>b["time"] or not a["linked"]<=b["ids"]:
                continue
            f=a["folder"]
            cfg=read_json(f.with_suffix(".json"))
            row=dict(node=b["node"],a=f.relative_to(TESTS).as_posix(),b=b["folder"].relative_to(TESTS).as_posix())
            with TemporaryDirectory(dir=AREA) as tmp:
                try:
                    copy=rebuild(Path(tmp),cfg,b["node"])
                except (ValueError,OSError) as err:
                    records.append(dict(row,unavailable=str(err)))
                    continue
                begin=perf_counter()
                result=learn(f,dict(cfg,code_catalog=copy["code_catalog"]),b["folder"])
                records.append(dict(row,ms=round((perf_counter()-begin)*1000,4),**result))
    return dict(scan_ms=round((perf_counter()-start)*1000,3),sessions=dict(status),
                eligible_pairs=len(records),nodes=dict(Counter(r["node"] for r in records)),
                reasons=dict(Counter(r.get("reason","unavailable") for r in records)),results=records)


def timing():
    out={}
    for t in sorted((trial/"blind").glob("*/trace.json")):
        for tag,b in read_json(t)["readers"].items():
            folder=t.parent
            a=folder/b["arm"]
            cfg=read_json(folder/(b["arm"]+".json"))
            times=[]
            for _ in range(7):
                start=perf_counter()
                case=learn(a,cfg,folder/tag)
                times.append(round((perf_counter()-start)*1000,4))
            out[tag]=dict(node=folder.name,ms=times,median_ms=median(times),**case)
    return out


def historical_negatives():
    cases={}
    for h in HISTORY:
        folder=TESTS/h
        cfg=read_json(folder/"A.json")
        node,=cfg["peripherals"]
        a=read_json(folder/"A/result.json")
        with TemporaryDirectory(dir=AREA) as tmp:
            cat=rebuild(Path(tmp),cfg,node)
            names={s for owner,pin in cat["code_pins"].items() for s in read_json(Path(tmp)/pin/(owner+".json"))["functions"]}
            # Artificially request every name. The two known call-only test routines must never be returned.
            refs=locate(cat,node,names,set(),a.get("intake_scope",{}),a["file_reads"],a["source_citations"])
            cases[h]=dict(all_names=len(names),added=refs,sha=sha(folder/"A/submission.json"))
            assert not any("/test/" in r for r in refs)
    return cases


if __name__=="__main__":
    assert not sys.flags.optimize
    z=dict(controls=controls(),historical_negatives=historical_negatives(),old=timing(),archive=archive())
    if "--save" in sys.argv:
        assert not (AREA/"checks.json").exists()
        save(AREA/"checks.json",z)
    print(z["archive"]["nodes"],z["archive"]["reasons"],len(z["controls"]))
    print([e["refs"] for e in z["archive"]["results"] if e.get("refs")][:3])
