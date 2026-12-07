"""Score against the frozen oracle; retain each answer and trace back to A's input."""
import sys
from pathlib import Path

from run import load, save
from score import logs, stats, usage


def compare(root):
    cases=load(root/"freeze.json")["cases"]
    outcomes=load(root/"delivery.json")
    for r in outcomes:
        expected=set(cases[r["case"]]["core"])
        received=set(r["facts"])
        tag=f"{r['case']}-{r['repeat']}"
        offered=set(load(root/"offers"/tag/"input.json")["rows"])
        r.update(extra=sorted(received-expected),missing=sorted(expected-received),
                 absent_before_selection=sorted(expected-offered),offered=sorted(offered))
    authors=[]
    for a in sorted(root.glob("*-plain/A")):
        record=load(a/"result.json")
        tools=[e["item"] for e in logs(a/"host.jsonl") if e["type"]=="item.completed"
               and e["item"]["type"] in {"mcp_tool_call","command_execution","web_search"}]
        reads=[Path(t["arguments"]["path"]).suffix for t in tools if t.get("server")=="project_files" and t.get("status")=="completed"]
        authors.append(dict(task=a.parent.name,session=usage(a/"host.jsonl")["session"],model=load(a/"model.json"),
                            first=logs(a/"kernel.jsonl")[0]["request"]["op"],read_order=list(dict.fromkeys(reads)),
                            verified=record["named_file_status"],outside=[t for t in tools if t.get("server")!="project_files"]))
    metrics={}
    for arm in ("whole","mapped"):
        fresh=[r for r in outcomes if r["arm"]==arm]
        old=[r for r in load(root/"qspi.json") if r["arm"]==arm]
        speed={}
        for p in ("fresh","qspi"):
            batches=sorted(root.glob(f"{p}-*-{arm}/batch.json"))
            speed[p]=stats(load(b)["seconds"] for b in batches)
        metrics[arm]=dict(fresh=len(fresh),exact=sum(r["exact"] for r in fresh),reader=sum(r["b_exact"] for r in fresh),
            extra=sum(len(r["extra"]) for r in fresh),missing=sum(len(r["missing"]) for r in fresh),
            unavailable=sum(len(r["absent_before_selection"]) for r in fresh),invalid=sum(bool(r["issues"]) for r in fresh),
            qspi_exact=sum(set(r["got"])==set(r["expected"]) for r in old),qspi=len(old),
            qspi_invalid=sum(bool(r["issues"]) for r in old),speed=speed)
    save(root/"audit.json",dict(metrics=metrics,authors=authors,outcomes=outcomes))
    return metrics


if __name__=="__main__":print(compare(Path(sys.argv[1])))
