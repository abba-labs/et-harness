"""Audit raw sessions, exact persisted fields, and the difference between missing input and deselection."""
from pathlib import Path
import sys

from run import load, save
from score import logs, stats, usage


def score(root):
    cases=load(root/"freeze.json")["cases"]
    history={"software":[],"status":["PFLASH.EFC_IND_STS.EFC_INDIRECT_STS"],
             "fifo":["QSPI.TXFTLR.TXFTHR"],"joint":["QSPI.TXFTLR.TXFTHR","QSPI.BAUDR.SCKDV"]}
    authors=[]
    for folder in sorted(root.glob("*-plain/A")):
        host=logs(folder/"host.jsonl")
        calls=[e["item"] for e in host if e["type"]=="item.completed" and e["item"]["type"] in
               ("mcp_tool_call","command_execution","web_search")]
        reads=list(dict.fromkeys(Path(i["arguments"]["path"]).suffix for i in calls if i.get("server")=="project_files"))
        result=load(folder/"result.json")
        authors.append(dict(case=folder.parent.name,model=load(folder/"model.json"),session=usage(folder/"host.jsonl")["session"],
                            first=logs(folder/"kernel.jsonl")[0]["request"]["op"],read_order=reads,
                            verified=result["named_file_status"],outside=[i for i in calls if i.get("server")!="project_files"],
                            answer=load(folder/"submission.json")["answer"],file_reads=result["file_reads"]))
    trials,perf=[],{}
    for folder in sorted(root.glob("batch-*")):
        batch=load(folder/"batch.json")
        mode=folder.name.split("-")[-1]
        perf.setdefault(mode,[]).append(batch["seconds"])
        for task,picks in batch["choices"].items():
            historical=task in history
            expected=history[task] if historical else cases[task.rsplit("-",1)[0]]["core"]
            available=None if historical else list(load(root/"offers"/task/"input.json")["rows"])
            got=set(picks["description"])
            trials.append(dict(name=task,mode=mode,batch=folder.name,prior=historical,expected=expected,
                         available=available,missing=sorted(set(expected)-got),extra=sorted(got-set(expected)),picks=picks))
    delivery=load(root/"delivery.json")
    aggregate={}
    for mode in perf:
        ds=[r for r in delivery if r["mode"]==mode]
        ts=[t for t in trials if t["mode"]==mode]
        by_prior={}
        for prior in (True,False):
            group=[t for t in ts if t["prior"]==prior]
            by_prior["archived" if prior else "fresh"]=dict(tasks=len(group),
                exact=sum(not(t["missing"] or t["extra"]) for t in group),missing=sum(len(t["missing"]) for t in group),
                extra=sum(len(t["extra"]) for t in group))
        aggregate[mode]=dict(**by_prior,inventory=sum(r["exact"] for r in ds),
                             reader_refs=sum(r["b_exact"] for r in ds),batch_seconds=stats(perf[mode]))
    save(root/"audit.json",dict(aggregate=aggregate,authors=authors,decisions=trials))
    return aggregate


if __name__=="__main__":
    print(score(Path(sys.argv[1])))
