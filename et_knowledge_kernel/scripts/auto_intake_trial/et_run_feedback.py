"""Read published snapshots only. Verify narrow claims about an archived test run, never silicon truth."""
from collections import Counter,defaultdict
from pathlib import Path
from time import perf_counter
import ast,csv,json,hashlib,operator,sys
from repair_source import ROOT,save,sha,lock,locked,read_json,elapsed,digest
SOURCE=Path("D:/lihuan/vibe_code/codex/workspaces/ET_Harness_Refactor_Unified_Local_git/01_Code/artifacts/records/ET6801")
OUT=ROOT/"docs/evidence/et-run-signals"
LOCAL=ROOT/".local/et-run-signals"
OPS={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mod:operator.mod,ast.BitAnd:operator.and_,ast.BitOr:operator.or_,ast.BitXor:operator.xor}
def literal(node):
    if isinstance(node,ast.Constant) and type(node.value) is int and node.value.bit_length()<=64:return node.value
    if isinstance(node,ast.BinOp) and type(node.op) in OPS:
        value=OPS[type(node.op)](literal(node.left),literal(node.right))
        if value.bit_length()<=65:return value
    raise ValueError()
def sides(line):
    if len(line)>300 or not line.startswith("assert "):return None
    try:
        stmt,=ast.parse(line).body
        if not isinstance(stmt,ast.Assert) or stmt.msg is not None:return None
        expr=stmt.test
        if not isinstance(expr,ast.Compare) or len(expr.ops)!=1 or not isinstance(expr.ops[0],ast.Eq):return None
        a,b=literal(expr.left),literal(expr.comparators[0])
        if a!=b:return [a,b]
    except (ArithmeticError,SyntaxError,ValueError,RecursionError):pass
    return None
def verify_claim(case,claim):
    if not claim or claim.get("run")!=case["run"] or claim.get("case_run")!=case["case_run"] or claim.get("seal")!=case["seal"]:
        return "unknown"
    if case["status"] not in ("PASS","FAIL") or claim.get("status") not in ("PASS","FAIL"):return "unknown"
    if case["status"]!=claim["status"]:return "contradicted"
    if set(claim)-{"case_run","run","seal","status","values"}:return "unknown"
    if "values" in claim:
        x=claim["values"]
        if not case["values"] or not isinstance(x,list) or len(x)!=2 or any(type(z) is not int for z in x):return "unknown"
        if case["values"]!=x:return "contradicted"
    return "verified"
def scan():
    records=[]
    bundles={}
    keys=set()
    for path in sorted(SOURCE.glob("*/current/publication.json")):
        d=path.parent
        if d.parent.name=="_PIPELINE":continue
        published=read_json(path)["files"]
        for key,h in published.items():
            file=(d/key).resolve(strict=True)
            assert file.is_relative_to(d.resolve()) and sha(file)==h
        def get(name):
            assert name in published
            raw=(d/name).read_bytes()
            assert hashlib.sha256(raw).hexdigest()==published[name]
            return raw.decode("utf-8-sig")
        run,ex,ses,m=[json.loads(get(n+".json")) for n in ("run_manifest","execution","session","manifest")]
        uid=run["run_id"]
        assert all(k["run_id"]==uid for k in [ex,ses,m])
        uid=d.parent.name+"/"+uid
        assert uid not in bundles
        assert ex["lane"]=="fpga" and ex["hardware"] and not ex["selftest"] and ex["state"]=="FINISHED"
        report=list(csv.DictReader(get("TEST_REPORT.csv").splitlines(keepends=True)))
        cross={(r["Case ID"].lower(),r["参数"]):r for r in report}
        logs=get("pytest.stdout.log")
        pieces=sorted(k for k in published if k.startswith("cases/") and k.endswith("/result.json"))
        assert len(report)==len(cross)==len(pieces)==run["result_count"]==ses["result_count"]
        actual=Counter()
        for ref in pieces:
            item=json.loads(get(ref))
            assert item["run_id"]==run["run_id"] and (uid,item["case_run_id"]) not in keys
            keys.add((uid,item["case_run_id"]))
            ip=item["ip_id"].upper()
            assert ip==d.parent.name
            case,param=item["case_id"],item["parameter_id"]
            match=cross.pop((case,"" if param is None else str(param)))
            status=item["status"]
            assert status==match["测试结果"]
            actual[status]+=1
            trace=item["trace"]
            file=ref.rsplit("/",1)[0]+"/command_trace.jsonl"
            calls=[json.loads(x) for x in get(file).splitlines() if x]
            assert len(calls)==trace["command_count"]==int(match["Command数"])
            assert trace["error_count"]==int(match["Command异常数"])
            assert all(r["scope"]==item["case_run_id"] for r in calls)
            keys_present=sorted(set().union(*(r.keys() for r in calls)))
            observed=item.get("error") or {}
            first=(observed.get("message") or "").splitlines()
            values=None
            line=None
            if status=="FAIL" and first and first[0] in match["错误"] and first[0] in logs and "FAILED "+item["nodeid"] in logs:
                values=sides(first[0])
                if values:line=first[0]
            seal=digest([uid,ref,published[ref],published[file],published["TEST_REPORT.csv"],published["pytest.stdout.log"],sha(path)])
            records.append(dict(ip=ip,run=uid,case=case,parameter=param,case_run=item["case_run_id"],status=status,
             trace_count=len(calls),command_errors=trace["error_count"],shape=digest([[q.get(k) for k in ("service_id","instance_id",
             "command_id","command_name","readonly","request_size","response_size","status","retry_count","error_type","error_status")] for q in calls]),
             raw_values=bool(set(keys_present)&{"request","response","request_payload","response_payload","payload","data","values"}),
             line=line,values=values,seal=seal))
        assert not cross and actual==ses["status_counts"]
        bundles[uid]=dict(ip=d.parent.name,source_dirty=m["source_dirty"],counts=dict(actual),published=len(published),sha=sha(path))
    assert records
    return dict(runs=bundles,records=records,code=sha(Path(__file__)))
def analysis(data):
    rows=data["records"]
    labels=Counter(r["status"] for r in rows)
    groups=defaultdict(list)
    tests=Counter()
    for row in rows:
        groups[(row["run"],row["case"],row["shape"])].append(row)
        query={k:row[k] for k in ("run","case_run","status","seal")}
        if row["values"]:query["values"]=row["values"]
        expected="unknown" if row["status"]=="SKIP" else "verified"
        assert verify_claim(row,query)==expected
        tests["original_"+expected]+=1
        if expected=="verified":
            assert verify_claim(row,dict(query,status="FAIL" if query["status"]=="PASS" else "PASS"))=="contradicted"
            tests["swapped_status"]+=1
        for k in ("run","case_run","seal"):
            assert verify_claim(row,dict(query,**{k:"altered"}))=="unknown"
            tests["other_"+k]+=1
        if row["values"]:
            assert verify_claim(row,dict(query,values=row["values"][::-1]))=="contradicted"
            assert verify_claim(row,dict(query,values=[False,True]))=="unknown"
            tests["swapped_values"]+=1
        assert verify_claim(row,dict(query,cause="hardware"))=="unknown"
        tests["unsupported_cause"]+=1
    for expr in ("assert x == 0","assert 0 == 0","assert 1/0 == 2","assert 1%0 == 2","assert f() == 0","assert 0 == 1 == 2","assert 1==True","assert 1==0; f()"):
        assert sides(expr) is None
        tests["rejected_expression"]+=1
    bad=[v for v in groups.values() if {"PASS","FAIL"}<={item["status"] for item in v}]
    return dict(counts=dict(labels),ips=len(data["runs"]),checked_files=sum(v["published"] for v in data["runs"].values()),
      dirty=sum(v["source_dirty"] for v in data["runs"].values()),trace_values=sum(r["raw_values"] for r in rows),
      fail_clean=sum(r["status"]=="FAIL" and r["command_errors"]==0 for r in rows),
      pass_with_error=sum(r["status"]=="PASS" and r["command_errors"]>0 for r in rows),
      empty_fails=[r for r in rows if r["status"]=="FAIL" and not r["values"]],known_comparisons=[r for r in rows if r["values"]],
      ambiguous=[[r["case_run"] for r in group] for group in bad],checks=dict(tests),proof=digest(data))
if __name__=="__main__":
    assert not sys.flags.optimize
    t=perf_counter()
    obj=scan()
    result=analysis(obj)
    if sys.argv[1:]!=["verify"]:
        LOCAL.mkdir()
        OUT.mkdir()
        lock(LOCAL/"review.json",obj)
        lock(OUT/"summary.json",dict(ms=elapsed(t),result=result))
    assert obj==locked(LOCAL/"review.json") and result==locked(OUT/"summary.json")["result"]
    print(result["counts"],result["checked_files"],result["fail_clean"],result["pass_with_error"],result["ambiguous"][:2],[(x["ip"],x["values"]) for x in result["known_comparisons"]],elapsed(t))
