"""Summarize monotonic measurements without double-counting SQL within client calls."""
from collections import defaultdict
import json
import math
from pathlib import Path
from statistics import median
import sys

from run import load,save


def describe(values):
    s=sorted(values)
    return dict(median=round(median(s),2),p95=round(s[math.ceil(.95*len(s))-1],2),
                min=round(s[0],2),max=round(s[-1],2))


def collect(folder):
    check=load(folder/"check.json")
    events=load(folder/"timeline.json")
    times={e["event"]:e["t_ms"] for e in events}
    elapsed=lambda a,b:times[b]-times[a]
    total=elapsed("start","receipt")
    calls=[json.loads(line) for line in (folder/"kernel.jsonl").read_bytes().splitlines()]
    initial=calls[0]["response"]["result"]["proposals"]
    cards=calls[-1]["response"]["result"]["proposals"]
    assert not initial
    fields=load(folder/"selector-input.json")["fields"]
    expected=check["expected"]
    quote=next(f["quote"] for f in fields if f["field"]==expected)
    correct=(len(cards)==1 and cards[0]["source_ref"]==load(folder/"config.json")["source"]+"#"+expected
             and cards[0]["knowledge_state"]=="reviewed" and cards[0]["verification_scope"]=="svd_field"
             and cards[0]["proposal"]["quote"]==quote and
             cards[0]["proposal"]["claim"]==f"{expected} | 字段说明 | {quote}")
    calls=calls[1:-1]  # empty snapshot before timing and audit in a fresh process afterward
    phase_ms=dict(total=total,local_before_selector=elapsed("start","cli+"),
                  selector=elapsed("cli+","cli-"),after_selector=elapsed("cli-","receipt"),
                  kernel=sum(c["ms"] for c in calls),
                  sql=sum(c["response"]["timing"]["db_us"]/1000 for c in calls),
                  source_check=sum(c["ms"] for c in calls if c["request"]["op"]=="svd_field"),
                  contribution=sum(c["ms"] for c in calls if c["request"]["op"]=="contribute"))
    usage={}
    if "turn.started" in times:
        phase_ms.update(before_turn=elapsed("cli+","turn.started"),
                        turn=elapsed("turn.started","turn.completed"),
                        after_turn=elapsed("turn.completed","cli-"))
        event=next(e for e in events if e["event"]=="turn.completed")
        usage=event.get("usage") or {}
    if "output_file_ready" in times:
        phase_ms.update(completed_to_file=elapsed("turn.completed","output_file_ready"),
                        file_to_exit=elapsed("output_file_ready","process_exit"))
    return dict(folder=str(folder),**check,full_card_matches=correct,ms=phase_ms,usage=usage,payload=load(folder/"selector-input.json"),
                selected=load(folder/"selected.json"),db_calls=sum(c["response"]["timing"]["db_calls"] for c in calls),
                mcp_retries=sum(e["event"]=="mcp_retry" for e in events))


def main():
    roots=[Path(a).resolve() for a in sys.argv[1:]]
    rows=[collect(p.parent) for root in roots for p in sorted(root.glob("r*/check.json"))]
    groups=defaultdict(list)
    for row in rows:groups[row["mode"]].append(row)
    out={}
    for key,batch in groups.items():
        sums={k:describe([row["ms"][k] for row in batch]) for k in batch[0]["ms"]}
        out[key]=dict(n=len(batch),correct=sum(row["passed"] and row["full_card_matches"] for row in batch),ms=sums,
                      selector_share=sum(r["ms"]["selector"] for r in batch)/sum(r["ms"]["total"] for r in batch))
        print(key,out[key]["correct"],len(batch),{k:v["median"] for k,v in sums.items()})
    save(roots[0]/"summary.json",dict(groups=out,rows=rows))

if __name__=="__main__":main()
