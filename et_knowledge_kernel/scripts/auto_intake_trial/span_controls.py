"""Offline safeguards. Test structural matching separately from whether someone intended a citation."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from statistics import median
import sys

from natural_transfer_plan import trial, ROOT, TESTS, read_json, sha, save
from span_candidate import choose, train, induce
from discovery_replay import rebuild
from code_sources import register, cited_code

AREA=ROOT/".local/transfer-span"
DISCOVERY=ROOT/"docs/evidence/natural-transfer/discovery.json"
HISTORY=("stage2-joint-20261130/ip1/name/run","stage2-closeout-current/runs/sram_name/regression-path")


def run():
    leads=read_json(DISCOVERY)["leads"]
    start=perf_counter()
    policy=train(trial,leads)
    ms=(perf_counter()-start)*1000
    assert train(trial,[])==[] and policy and train(trial,leads*2)==policy
    assert not induce([("code:sha256:abc#x/driver/x.c/A_B_Call","Call",["A_B_Call","C_D_Call"])])
    cases={}
    for d in sorted((trial/"blind").glob("*/A.json"))+[TESTS/h/"A.json" for h in HISTORY]:
        folder=d.parent
        cfg=read_json(d)
        node,=cfg["peripherals"]
        a=read_json(folder/"A/result.json")
        sub=read_json(folder/"A/submission.json")
        with TemporaryDirectory(dir=AREA) as scratch:
            catalog=rebuild(Path(scratch),cfg,node)
            baseline=dict(cited_code(catalog,[node],sub["answer"],a["source_citations"]))
            def select(programs):
                return choose(catalog,[node],sub["answer"],a["source_citations"],a["file_reads"],
                              baseline,programs,a.get("intake_scope",{}))
            assert not select([])
            times=[]
            for i in range(15):
                tick=perf_counter()
                extra=select(policy)
                times.append(round((perf_counter()-tick)*1000,4))
                assert all(ref not in baseline for ref in extra)
            expected=None
            if (folder/"trace.json").exists():
                expected=read_json(folder/"trace.json")["arms"]["baseline"]["stock"]
                assert set(baseline)==set(expected)
            cases[node]=dict(origin=folder.relative_to(ROOT).as_posix(),submission=sha(folder/"A/submission.json"),
                             added=sorted(extra),bounds_ms=times,median_ms=median(times),
                             original=sorted(baseline),historical=expected is None)
            if expected is None:
                assert not extra
    tests={}
    with TemporaryDirectory(dir=AREA) as scratch:
        base=Path(scratch)
        node="board.port"
        src=base/"port.c"
        src.write_text("int XX_Port_Hold(void)\n{\n return PORT_LATCH;\n}\n"
                       "int XX_Port_Read(void)\n{\n return PORT_VALUE;\n}\n"
                       "int YY_Port_Read(void)\n{\n return PORT_COUNT;\n}\n",encoding="utf8")
        owner=node+"/driver/port.c"
        pin=sha(src)
        pins=register(base/"catalog",[dict(node=node,kind="driver",name=src.name,path=str(src),sha256=pin)])
        cfg=dict(code_catalog=str(base/"catalog"),code_pins=pins)
        def check(label,expected,*,answer="Hold 读取 PORT_LATCH",lo=1,hi=12,read=12,version=pin,scope=None,
                  other=False,nodes=None):
            span=dict(path=str(src),sha256=version,start=lo,end=hi)
            reads={str(src):[dict(start=1,end=read,sha256=pin)]}
            if other:
                reads[str(base/"copy/port.c")]=list(reads[str(src)])
            selected=choose(cfg,nodes or [node],answer,[span],reads,{},policy,scope or {})
            got=sorted(k.split("/")[-1] for k in selected)
            tests[label]=got
            assert got==expected,(label,got)
        only=["XX_Port_Hold"]
        check("unrelated_neighbors",only)
        check("only_missing_final_brace",only,hi=3)
        check("missing_body",[],hi=2)
        check("missing_signature",[],lo=2)
        check("incomplete_read",[],read=3)
        check("wrong_version",[],version="0"*64)
        check("conflicting_copy",[],other=True)
        check("duplicate_name",[],answer="Read 读取 PORT_VALUE")
        check("no_identifier",[],answer="读取 PORT_LATCH")
        check("different_operation",[],answer="Hold 读取 PORT_COUNT")
        check("different_paragraph",[],answer="Hold\nPORT_LATCH")
        check("wrong_node",[],nodes=["board.other"])
        check("declaration_only",[],scope=dict(declaration_lookup="function"))
        check("context_only",[],scope=dict(references_only=["x"]))
        check("marked",[],scope=dict(fact_mark_trial=True))
        # Observed limitation, deliberately kept outside the structural pass count.
        negated=choose(cfg,[node],"本次不分析 Hold 是否读 PORT_LATCH。",[
            dict(path=str(src),start=1,end=12,sha256=pin)],{str(src):[dict(start=1,end=12,sha256=pin)]},{},policy,{})
    return dict(programs=policy,training_ms=ms,training_sha=sha(DISCOVERY),cases=cases,
                structural_controls=tests,semantic_counterexample=dict(answer="本次不分析 Hold 是否读 PORT_LATCH。",
                added=[k.split("/")[-1] for k in negated],expected=[]))


if __name__=="__main__":
    assert sys.flags.optimize==0
    record=run()
    print(record["programs"],{k:[v.split("/")[-1] for v in c["added"]] for k,c in record["cases"].items()})
    print(record["semantic_counterexample"])
    if "--freeze" in sys.argv:
        assert not (AREA/"learning.json").exists()
        save(AREA/"learning.json",record)
