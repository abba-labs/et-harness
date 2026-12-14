"""Survey only raw host logs. Grading files and scenario names are never decision inputs."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"adapters/project"))
from feedback_discovery import author, compare, digest, discover, query, read

TESTS = ROOT/".local/tests"
OUT = TESTS/"gap-discovery"


def scan():
    status = Counter()
    files = subprocess.check_output(["rg","--files","--hidden","--no-ignore","-g","query-config.json",
                                     "-g","result.json",str(TESTS)],encoding="utf8").splitlines()
    paths = sorted(map(Path,files))
    rows = []
    for p in paths:
        if p.name!="query-config.json":
            continue
        row, reason = query(p.parent,read(p))
        status[reason]+=1
        if row:
            rows.append(row)
    needs = defaultdict(set)
    for b in rows:
        needs[b["db"]].add(b["node"])
    authors = defaultdict(list)
    for p in paths:
        if p.name!="result.json" or p.with_name("query-config.json").is_file():
            continue
        folder = p.parent
        config = folder.with_suffix(".json")
        if not (config.is_file() and (folder/"submission.json").is_file() and (folder/"kernel.jsonl").is_file()):
            continue
        cfg = read(config)
        if not isinstance(cfg,dict) or not cfg.get("code_pins"):
            continue
        db = digest(cfg.get("kernel"))
        for node in needs.get(db,()):
            a = author(folder,cfg,node)
            if a:
                authors[db,node].append(a)
    return status,rows,authors


def first_pass(rows,authors):
    # First pass: one failed query at a time. Never use the comparison to select A.
    leads = {}
    for b in rows:
        single = discover([dict(b,later={})],authors)
        for key,lead in single.items():
            row = leads.setdefault(key,dict(id=digest(key)[:18],node=lead["node"],kind=lead["kind"],
                                           ref=lead["ref"],observations=set()))
            row["observations"].update((a.relative_to(TESTS).as_posix(), b.relative_to(TESTS).as_posix())
                                       for a,b in lead["observations"])
    return [dict(row,observations=sorted(row["observations"])) for _,row in sorted(leads.items())]


def report(status,rows,authors):
    initial = first_pass(rows,authors)
    matched = {b["reader"] for b in rows if (b["db"],b["node"]) in authors}
    compare(rows)
    leads = discover(rows,authors)
    assert {r["id"] for r in initial} == {digest(key)[:18] for key,lead in leads.items() if lead["first"]}
    facts = []
    for key, v in sorted(leads.items()):
        if not v["first"] and not v["consumers"]:
            continue
        info = {k:w for k,w in v.items() if not isinstance(w,set)}
        evidence = sorted((a.relative_to(TESTS).as_posix(), b.relative_to(TESTS).as_posix())
                          for a,b in v["observations"])
        info.update(observations=evidence, **{k:len(v[k]-{None}) for k in
                    ("authors","first","consumers","matched","answers")})
        info["id"] = digest(key)[:18]
        info["group"] = key[0]
        info["priority"] = "explicit" if info["named"] else "repeated" if info["consumers"]>=2 else "weak"
        info["later_observations"] = sorted({
            r["folder"].relative_to(TESTS).as_posix() for r in rows
            if r["group"]==key[0] and r["reader"] in v["consumers"] and key[1] in r["used"]})
        facts.append(info)
    by_task = defaultdict(list)
    for b in rows:
        by_task[b["group"]].append(b)
    groups = []
    for g, pool in sorted(by_task.items()):
        records = set().union(*(s["later"].keys() for s in pool))
        outcomes = Counter(s["status"] for s in pool)
        dependencies = set().union(*(s["macro_diff"] for s in pool))
        if records or dependencies or outcomes["insufficient"]:
            groups.append(dict(id=g,node=pool[0]["node"],question=pool[0]["task"],statuses=dict(outcomes),
                               new_citations=sorted(records),attachment_differences=sorted(dependencies)))
    return dict(status=dict(status),groups=len(by_task),author_receipts=sum(map(len,authors.values())),
                linked_sessions=len(matched), early=len(initial), priorities=dict(Counter(f["priority"] for f in facts)),
                query_differences=groups, candidate_records=facts)


if __name__=="__main__":
    start=perf_counter()
    OUT.mkdir(parents=True,exist_ok=True)
    status, rows, authors = scan()
    early = first_pass(rows,authors)
    (OUT/"early.json").write_text(json.dumps(early,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    data=report(status,rows,authors)
    (OUT/"discovery.json").write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print({k:v for k,v in data.items() if not isinstance(v,list)},len(data["candidate_records"]),
          "elapsed",round(perf_counter()-start,3))
