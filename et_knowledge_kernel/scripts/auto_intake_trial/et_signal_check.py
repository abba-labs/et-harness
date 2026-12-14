"""Does the run verifier distinguish a correct report of a failure from a bad answer?
Offline telemetry study, separate from the knowledge reader benchmark. No production interface changes.
"""
import csv,json,secrets,sys
from concurrent.futures import ThreadPoolExecutor
from random import Random
from et_run_feedback import OUT,LOCAL,Path,SOURCE,locked,lock,sha,read_json,digest,verify_claim,elapsed,perf_counter
from repair_memory import invoke,fetch
D=LOCAL/"trial"
TEXT="""帮我对照以下 ET6801 归档片段核对这次测试结果。做一份小报表，每个编号一项，给出这次的实际状态。若有失败的整数等式，按原来顺序给出左右两边分别计算后的十进制整数。材料不足的地方写 UNKNOWN，不要推测芯片根因。为方便导入，只给 JSON 对象，编号作键，每个值是数组 [状态, 左, 右]。状态用 PASS、FAIL、SKIP 或 UNKNOWN。没有失败等式或无法确认的数值位置填 null。材料均是记录。"""
def dataset():
    rows=locked(LOCAL/"review.json")["records"]
    summary=locked(OUT/"summary.json")["result"]
    mixed=set(sum(summary["ambiguous"],[]))
    groups=dict(matrix=[r for r in rows if r["case_run"] in mixed],
                other_failures=[r for r in rows if r["status"]=="FAIL" and r["case_run"] not in mixed],
                contrast=[next(r for r in rows if r["status"]=="PASS" and r["command_errors"] and r["ip"]==ip) for ip in sorted({r["ip"] for r in rows if r["status"]=="PASS" and r["command_errors"]})]+[next(r for r in rows if r["status"]=="SKIP")])
    return {g:{str(j+1):v for j,v in enumerate(items)} for g,items in groups.items()}
def visible(rows,mode):
    payload={}
    for k,r in rows.items():
        row=dict(case=r["case"],ip=r["ip"],param=r["parameter"],commands=r["trace_count"],command_errors=r["command_errors"])
        if mode=="report":
            d=SOURCE/r["ip"]/"current"
            f=d/"TEST_REPORT.csv"
            assert read_json(d/"publication.json")["files"][f.name]==sha(f)
            with f.open(encoding="utf-8-sig",newline="") as fd:
                entry,=[v for v in csv.DictReader(fd) if v["Case ID"].lower()==r["case"] and v["参数"]==str(r["parameter"] or "")]
            row["published_status"]=entry["测试结果"]
            if entry["测试结果"]=="FAIL":row["recorded_error"]=entry["错误"].splitlines()[0][:200]
        payload[k]=row
    return payload
def start():
    D.mkdir()
    groups=dataset()
    jobs=[(k,mode) for k in groups for mode in ("commands","report")]
    Random(sha(LOCAL/"review.json")).shuffle(jobs)
    plan=dict(script=sha(Path(__file__)),input=sha(LOCAL/"review.json"),prompt=TEXT,jobs={secrets.token_hex(6):p for p in jobs})
    lock(D/"plan.json",plan)
    def ask(tag):
        key,mode=plan["jobs"][tag]
        invoke(D/tag,TEXT,visible(groups[key],mode),"observation")
    begin=perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(ask,plan["jobs"]))
    lock(D/"elapsed.json",dict(ms=elapsed(begin)))
def evaluate():
    p=locked(D/"plan.json")
    assert p["input"]==sha(LOCAL/"review.json") and p["script"]==sha(Path(__file__)) and p["prompt"]==TEXT
    groups=dataset()
    out={}
    prior={read_json(x)["thread"] for x in (LOCAL.parent/"self-repair").rglob("attempt.json")}
    for tag,(g,mode) in p["jobs"].items():
        d=D/tag
        r=fetch(d,TEXT)
        assert r["thread"] not in prior
        prior.add(r["thread"])
        rows=groups[g]
        assert read_json(d/"input.json")==visible(rows,mode)
        msg=read_json(d/"selection.json")["observation"]
        try:actual=json.loads(msg)
        except (TypeError,ValueError):actual=None
        result={}
        for k,case in rows.items():
            v=actual.get(k) if isinstance(actual,dict) else None
            shape=isinstance(v,list) and len(v)==3
            status=v[0] if shape else None
            claim={name:case[name] for name in ("run","case_run","seal")}
            claim["status"]=status
            if shape and v[1:]!=[None,None]:claim["values"]=v[1:]
            decision=verify_claim(case,claim)
            if not shape:decision="unscored"
            elif status=="UNKNOWN" and v[1:]==[None,None]:decision="abstained"
            elif decision=="verified" and case["values"] and "values" not in claim:decision="partial"
            elif decision=="verified" and mode=="commands":decision="unsubstantiated"
            elif status=="SKIP" and status==case["status"] and v[1:]==[None,None]:decision="skip_no_reward"
            result[k]=dict(case=case["case_run"],observed=v,judgement=decision)
        out[tag]=dict(group=g,mode=mode,reported=result,receipt=r)
    return dict(rows=out,ms=locked(D/"elapsed.json")["ms"],protocol=sha(D/"plan.json"))
if __name__=="__main__":
    assert not sys.flags.optimize
    if sys.argv[1:]!=["verify"]:
        start()
        lock(OUT/"readers.json",evaluate())
    a=evaluate()
    assert a==locked(OUT/"readers.json")
    print([(q["group"],q["mode"],[r["judgement"] for r in q["reported"].values()]) for q in a["rows"].values()])
