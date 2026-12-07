"""Summarize observed search requests, first target field delivery and final output."""
import json
from pathlib import Path
import sys
from statistics import median

from run import load, save
from query_session import events


def profile(root):
    data, cases = load(root/"results.json"), load(root/"freeze.json")["cases"]
    rows = []
    completed_messages = []
    for run in data["rows"]:
        folder = root/f"{run['arm']}-{run['case']}-{run['rep']}"
        host = events(folder/"host.jsonl")
        times = events(folder/"host-timing.jsonl")
        if times and len(host)!=len(times):
            raise ValueError(f"Incomplete timestamps in {folder}")
        if times and run["rc"]==0:
            submission = load(folder/"submission.json")
            messages = [(i,e["item"]["text"]) for i,e in enumerate(host) if e["type"]=="item.completed"
                        and e.get("item",{}).get("type")=="agent_message"]
            completed = [i for i,e in enumerate(host) if e["type"]=="turn.completed"]
            if messages and completed:
                idx,text = messages[-1]
                completed_messages.append(dict(run=folder.name,matches_submission=json.loads(text)==submission,
                    final_before_completion=idx<completed[-1],
                    completion_to_host_return_ms=round(run["metrics"]["agent_wall_ms"]-times[completed[-1]]["ms"],2)))
        if run["prefetch_hit"] is not False:
            continue
        expected = cases[run["case"]][1]
        pending, calls = set(), {}
        groups = 0
        first = ready = final = None
        first_hit_group = None
        for i,event in enumerate(host):
            item = event.get("item",{})
            at = times[i]["ms"] if times else None
            if event["type"]=="item.completed" and item.get("type")=="agent_message":
                final = at
            if item.get("server")!="project_knowledge" or item.get("tool")!="search":
                continue
            key = item["id"]
            if event["type"]=="item.started":
                groups += int(not pending)
                pending.add(key)
                if not calls:
                    first = at
                calls[key] = dict(query=item["arguments"]["query"],group=groups,start_ms=at)
            elif event["type"]=="item.completed":
                pending.discard(key)
                hit = False
                result = item.get("result") or {}
                if not result.get("isError"):
                    for part in result.get("content",[]):
                        if part.get("type")=="text":
                            payload = json.loads(part["text"])
                            hit |= expected in payload.get("records",payload)
                calls[key].update(end_ms=at,returned_target=hit)
                if hit and first_hit_group is None:
                    ready,first_hit_group = at,calls[key]["group"]
        metrics = run["metrics"]
        row = dict(arm=run["arm"],case=run["case"],rep=run["rep"],passed=run["passed"],target=expected,
                   groups=groups,target_group=first_hit_group,calls=list(calls.values()),total_ms=metrics["total_ms"])
        if times and first is not None and ready is not None and final is not None:
            row["phases_ms"] = dict(dispatch_to_first_query=first,first_query_to_target=round(ready-first,2),
                target_to_answer=round(final-ready,2),answer_to_host_return=round(metrics["agent_wall_ms"]-final,2),
                outside_host=round(metrics["total_ms"]-metrics["agent_wall_ms"],2))
        rows.append(row)
    summary = {}
    for arm in sorted({r["arm"] for r in rows}):
        for group in ("original","holdout"):
            sample = [r for r in rows if r["arm"]==arm and r["case"].startswith("recover_")==(group=="original")]
            if not sample:
                continue
            timed = [r["phases_ms"] for r in sample if "phases_ms" in r]
            summary[arm+"_"+group] = dict(n=len(sample),passed=sum(r["passed"] for r in sample),
                calls=sum(len(r["calls"]) for r in sample),groups=sum(r["groups"] for r in sample),
                first_group_hits=sum(r["target_group"]==1 for r in sample),median_total_ms=median(r["total_ms"] for r in sample),
                median_phases_ms={k:median(row[k] for row in timed) for k in timed[0]} if timed else None)
    save(root/"first-hit-profile.json",dict(summary=summary,rows=rows,completion_checks=completed_messages))


if __name__=="__main__":
    for arg in sys.argv[1:]:
        profile(Path(arg))
