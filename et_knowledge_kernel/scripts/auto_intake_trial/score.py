"""Recompute counts from actual receipts. Preserve full answers for semantic review against the frozen oracle."""
import argparse
import json
import math
import statistics
from collections import Counter
from pathlib import Path
from run import TESTS,load,save
from controls import HISTORY

def logs(path):
    return [json.loads(s) for s in path.read_bytes().splitlines() if s] if path.exists() else []

def usage(path):
    events=logs(path)
    counts=Counter()
    for event in events:
        if event["type"]=="turn.completed":
            counts.update(event["usage"])
    return dict(session=next((e["thread_id"] for e in events if e["type"]=="thread.started"),None),
                usage=dict(counts))

def reader_result(folder):
    for name in ("B-contained","B-closed"):
        dest=folder/name
        if (dest/"isolation.json").exists() and not load(dest/"isolation.json")["tool_events"]:
            ans=load(dest/"result.json")
            return dict(folder=name,**usage(dest/"host.jsonl"),answer=load(dest/"submission.json")["answer"],
                        refs=[r["ref"].split("#")[-1] for r in ans["handoff"] if r["status"]=="reused"],
                        record_ids=[r["key"] for r in ans["handoff"] if r["status"]=="reused"])
    raise ValueError(f"No clean reader: {folder}")

def metrics(requests):
    return dict(operations=dict(Counter(r["request"]["op"] for r in requests)),
                db_calls=sum(r["response"].get("timing",{}).get("db_calls",0) for r in requests),
                db_ms=sum(r["response"].get("timing",{}).get("db_us",0) for r in requests)/1000,
                kernel_ms=sum(r["response"].get("timing",{}).get("kernel_us",0) for r in requests)/1000,
                client_ms=sum(r["ms"] for r in requests),
                write_receipts=[r["response"].get("result") for r in requests if r["request"]["op"]=="contribute"])

def stats(values):
    values=sorted(values)
    return dict(n=len(values),p50=round(statistics.median(values),3),
                p95=round(values[math.ceil(len(values)*.95)-1],3),total=round(sum(values),3))

def assess(root):
    cases=load(root/"freeze.json")["oracle"]
    rows=[]
    for n,c in cases.items():
        for i in (1,2):
            s=root/f"{n}-{i}"
            src=s/"A"
            answer=load(src/"submission.json")
            result=load(src/"result.json")
            events=logs(src/"host.jsonl")
            reads=[e["item"]["arguments"] for e in events if e["type"]=="item.completed" and
                   e["item"].get("server")=="project_files" and e["item"].get("status")=="completed"]
            ext=[e["item"] for e in events if e["type"]=="item.completed" and
                 (e["item"]["type"] in ("command_execution","web_search") or
                  (e["item"]["type"]=="mcp_tool_call" and e["item"].get("server")!="project_files"))]
            a_requests=logs(src/"kernel.jsonl")
            phases={r["phase"]:r["elapsed_ms"] for r in logs(src/"phases.jsonl")}
            data=dict(case=n,repeat=i,author=usage(src/"host.jsonl"),user=(src/"user.txt").read_text(encoding="utf8"),
                      answer=answer["answer"],oracle_a=c["expected_a"],oracle_b=c["expected_b"],
                      model=load(src/"model.json"),first_op=a_requests[0]["request"]["op"],named=result["named_file_status"],
                      read_order=[Path(r["path"]).suffix for r in reads],other_author_access=ext,
                      baseline_e2e_ms=phases["finished"],author_inference_ms=phases["agent_returned"]-phases["dispatch"],
                      baseline_host=metrics(a_requests))
            for v in ("baseline","candidate"):
                d=s/v
                cards=load(d/"after.json")["proposals"]
                refs=[r["source_ref"].split("#")[-1] for r in cards]
                b=reader_result(d)
                data[v]=dict(refs=refs,core_in_db=c["core"] in refs,
                             extra=[x for x in refs if x not in [c["core"],*c["allowed"]]],
                             B_core_cited=c["core"] in b["refs"],B=b)
            cand=s/"candidate"
            sel=usage(cand/"selector.jsonl")
            calls=logs(cand/"kernel.jsonl")
            # The first and last requests in this file are the initial/final independent snapshot.
            data.update(selector=sel,candidate_host=metrics(calls[1:-1]),
                        candidate_decisions=load(cand/"decision.json")["decisions"],
                        selector_and_write_ms=load(cand/"decision.json")["elapsed_ms"],
                        incremental_ms=( (cand/"decision.json").stat().st_mtime_ns-(src/"phases.jsonl").stat().st_mtime_ns)/1e6)
            data["total_to_candidate_ms"]=data["baseline_e2e_ms"]+data["incremental_ms"]
            rows.append(data)
    metrics_by_arm={arm:dict(db_core=sum(r[arm]["core_in_db"] for r in rows),
        reuse=sum(r[arm]["B_core_cited"] for r in rows),background=sum(len(r[arm]["extra"]) for r in rows))
        for arm in ("baseline","candidate")}
    return dict(rows=rows,score=metrics_by_arm,incremental_ms=stats(r["incremental_ms"] for r in rows),
                a_to_candidate_ms=stats(r["total_to_candidate_ms"] for r in rows),
                baseline_a_ms=stats(r["baseline_e2e_ms"] for r in rows),
                selector_tokens={k:stats(r["selector"]["usage"].get(k,0) for r in rows)
                                 for k in ("input_tokens","cached_input_tokens","output_tokens","reasoning_output_tokens")},
                selectors=sum(bool(r["selector"]["session"]) for r in rows),
                reader_sessions=len(set(r[v]["B"]["session"] for r in rows for v in ("baseline","candidate"))),
                author_sessions=len(set(r["author"]["session"] for r in rows)))

def historical(root):
    rows=[]
    for n,(ip,src,core,allowed,q) in HISTORY.items():
        for v in ("baseline","candidate"):
            d=root/"recovery/history"/n/v
            refs=[r["source_ref"].split("#")[-1] for r in load(d/"after.json")["proposals"]]
            b=reader_result(d)
            rows.append(dict(case=n,arm=v,refs=refs,missing=sorted(set(core)-set(refs)),
                             extra=sorted(set(refs)-set(core)-set(allowed)),B=b,
                             B_complete=all(f in b["refs"] for f in core)))
    return rows

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--development",type=Path,default=TESTS/"auto-intake-20261129-105311")
    p.add_argument("--final",type=Path,default=TESTS/"auto-intake-final-20261129-110243")
    a=p.parse_args()
    report=dict(development=assess(a.development),holdout=assess(a.final),historical=historical(a.development))
    out=a.final/"score.json"
    save(out,report)
    for part in ("development","holdout"):
        row=report[part]
        print(part,json.dumps({k:v for k,v in row.items() if k!="rows"},ensure_ascii=False))
    print(out)

if __name__=="__main__":
    main()
