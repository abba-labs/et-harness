"""Audit a sealed blind run from receipts alone. Does not launch an agent or modify the experiment."""
from statistics import median
from collections import Counter
import sys

from natural_transfer_plan import ROOT, trial, read_json, save, sha, MODEL, digest
from natural_transfer_run import model_check
from feedback_discovery import covered, inventory, lines, query, cited_objects, author, discover
from feedback_effect import observe, pair

BATCH = trial/"blind"
ARMS = ("baseline", "learned")
OUT = ROOT/"docs/evidence/natural-transfer"


def protocol():
    spec = read_json(trial/"protocol.json")
    assert sha(trial/"protocol.json") == (trial/"seal.sha256").read_text().strip()
    assert spec["history"] == sha(trial/"history.json")
    assert spec["history_count"] == len(read_json(trial/"history.json"))
    assert spec["policy"] == sha(trial/"policy.json")
    assert digest(read_json(trial/"policy.json")) == spec["previous_freeze"]
    assert spec["previous_freeze"] == read_json(ROOT/"docs/evidence/feedback-discovery/results.json")["early_policy"]
    assert (spec["model"],spec["effort"]) == (MODEL,"medium")
    return spec


def name(key):
    return key.rsplit("/",1)[-1]


def inspect_author(path, task, trace):
    folder = path/"A"
    cfg = read_json(path/"A.json")
    expected = dict(model=MODEL, effort="medium", actor="author")
    assert read_json(folder/"model.json") == expected
    assert (folder/"user.txt").read_text(encoding="utf8") == task["task"]
    a = trace["author"]
    assert model_check(folder,"project_files") == a["thread"]
    assert all(sha(path/key/"submission.json")==a["inputs"] for key in ("A", *ARMS))
    assert trace["exact_author_replay"] and not trace["lost_originals"]
    submission = read_json(folder/"submission.json")
    original = read_json(folder/"result.json")
    assert a["reads"] == original["file_reads"].get(task["file"],[])
    assert all(read_json(path/arm/"result.json")["file_reads"]==original["file_reads"] for arm in ARMS)
    cited = cited_objects(cfg,task["node"],original,submission)
    keys = {k.removeprefix("fact:") for k in submission["evidence"]}
    report = {}
    for point in task["points"]:
        ref = point["ref"]
        assert ref.startswith("code:sha256:"+task["sha"]+"#")
        report[name(ref)] = dict(lines=point["span"], full_read=covered(task["sha"],*point["span"],a["reads"]),
            exact_key=name(ref) in keys, mentioned=name(ref) in submission["answer"],
            citation=cited.get(ref,{}).get("match") if isinstance(cited.get(ref),dict) else cited.get(ref),
            **{k:trace["arms"][k]["stock"].get(ref)==point["body_hash"] for k in ARMS})
    return dict(targets=report, submission_sha=a["inputs"], ms=a["ms"], post_ms=a["post_ms"],
                evidence=submission["evidence"], retry=a["retry"], warnings=a["warnings"])


def inspect_reader(path, tag, run, grade, task, arm):
    folder = path/tag
    judge = path/"grading"/tag
    cfg = read_json(path/(tag+".json"))
    assert cfg["resources"]==[] and "code_catalog" not in cfg
    assert model_check(folder,"project_knowledge")==run["thread"]
    assert model_check(judge,None)==grade["thread"]
    r = read_json(folder/"result.json")
    m = read_json(folder/"metrics.json")
    assert m["host_dispatches"]==1 and m["model"]==MODEL and m["effort"]=="medium"
    assert not m["tool_failures"] and not read_json(folder/"context.json")["history"]
    assert run["answer"]==r["answer"] and list(r["refs"].values())==run["refs"]
    assert (folder/"user.txt").read_text(encoding="utf8").strip()==task["question"]
    receipt, reason = query(folder,cfg)
    assert receipt is not None, (folder,reason)
    cards = inventory(lines(folder/"kernel.jsonl"),task["node"])
    assert {c["source_ref"]:digest(c["proposal"]["quote"]) for c in cards.values()} == arm["stock"]
    sent = {key:row for e in lines(folder/"search.jsonl") for key,row in e["records"].items()}
    scored = grade["score"]
    assert read_json(judge/"score.json")==scored
    assert read_json(judge/"input.json")==dict(question=task["question"],criteria=[x["goal"] for x in task["points"]],
          answer=r["answer"],cited={k:sent[k] for k in r["evidence"]})
    actual = set()
    for k,ref in r["refs"].items():
        assert ref in receipt["used"] and sent[k]["ref"]==ref
        quote = "\n".join(s.strip() for s in cards[k]["proposal"]["quote"].splitlines() if s.strip())
        if quote and quote in sent[k].get("text",""):
            actual.add(ref)
    raw = [scored["f"+str(i+1)]["ok"] for i in range(len(task["points"]))]
    backed = [p["ref"] in actual and arm["stock"].get(p["ref"])==p["body_hash"] for p in task["points"]]
    checked = [a and b for a,b in zip(raw,backed)]
    return dict(id=tag, arm=run["arm"], order=run["order"], status=r["status"],
                cited=sorted(map(name,actual)), raw=raw, exact_evidence=backed, checked=checked,
                hard=scored["hard_errors"], unsupported=scored["unsupported"],
                reasons=[scored["f"+str(i+1)]["reason"] for i in range(len(raw))],
                ms=run["ms"], tools=run["calls"], search_ms=run["search_ms"], grading_ms=grade["ms"],
                model_ms=m["agent_wall_ms"], prefetch_ms=m["prefetch_ms"], db_ms=m["db_ms"],
                response_sha=sha(folder/"result.json"),delivery_sha=sha(folder/"search.jsonl"),
                grader_sha=sha(judge/"score.json"))


def compare(task, added, rows):
    by_arm = {k:[r for r in rows if r["arm"]==k] for k in ARMS}
    assert all(len(g)==2 for g in by_arm.values())
    counts = {k:[sum(bits) for bits in zip(*(r["checked"] for r in g))] for k,g in by_arm.items()}
    up,down,candidate = [],[],[]
    for n,(old,new) in enumerate(zip(*(counts[k] for k in ARMS)),1):
        if new > old:
            up.append(n)
            if new==2 and task["points"][n-1]["ref"] in added:
                candidate.append(n)
        if new < old:
            down.append(n)
    unsafe = any(r["hard"] or r["unsupported"] for r in by_arm["learned"])
    return dict(correct_readers=counts, increased=up, decreased=down, matched_gain=candidate,
                credited=[] if down or unsafe else candidate, learned_has_flag=unsafe)


def aggregate(cases,k):
    rs = [r for c in cases for r in c["readers"] if r["arm"]==k]
    def mid(key):
        return round(median(r[key] for r in rs),3)
    return dict(readers=len(rs), raw=sum(sum(r["raw"]) for r in rs),
                checked=sum(sum(r["checked"]) for r in rs), possible=sum(len(r["checked"]) for r in rs),
                full=sum(all(r["checked"]) and not r["hard"] and not r["unsupported"] for r in rs),
                hard_answers=sum(bool(r["hard"]) for r in rs), unsupported_answers=sum(bool(r["unsupported"]) for r in rs),
                status=dict(Counter(r["status"] for r in rs)), calls=sum(r["tools"] for r in rs),
                median_reader_ms=mid("ms"), median_model_ms=mid("model_ms"), median_search_ms=mid("search_ms"),
                median_prefetch_ms=mid("prefetch_ms"), median_db_ms=mid("db_ms"), median_grading_ms=mid("grading_ms"),
                written=sum(c["arms"][k]["writes"] for c in cases),
                target_functions=sum(t[k] for c in cases for t in c["author"]["targets"].values()),
                median_post_ms=median(c["arms"][k]["post_ms"] for c in cases))


def feedback_check(path,task,readers):
    """Read-only diagnosis. Keep raw observations separate from rubric scores."""
    observed, leads = {}, {}
    for arm in ARMS:
        folders = [path/t for t,v in readers.items() if v["arm"]==arm]
        observed[arm] = [observe(f) for f in folders]
        cfg = read_json(path/(arm+".json"))
        a = author(path/arm,cfg,task["node"])
        if a is None:
            leads[arm] = None
            continue
        bs = [query(f,read_json(f/"query-config.json"))[0] for f in folders]
        assert all(b["db"]==a["db"] and b["edition"]==a["version"] and a["linked"]<=b["ids"] for b in bs)
        findings = discover(bs,{(a["db"],task["node"]):[a]})
        leads[arm] = sorted(name(k[1]) for k in findings)
    try:
        comparison = pair(observed["baseline"],observed["learned"])
    except ValueError as exc:
        if str(exc)!="no treatment":
            raise
        return dict(comparison="no treatment", leads=leads, issues=[], added=[])
    return dict(comparison="different inventory", leads=leads, issues=comparison["issues"],
                added=sorted(map(name,comparison["added"])))


def analyze(spec,ip,threads):
    task = spec["cases"][ip]
    path = BATCH/ip
    trace = read_json(path/"trace.json")
    grades = read_json(path/"grades.json")
    assert read_json(path/"complete.json")==dict(trace=sha(path/"trace.json"),grades=sha(path/"grades.json"))
    assert trace["ready"] and trace["released"] and trace["policy"]==spec["policy"] and not task["history_hits"]
    release = read_json(path/"release.json")
    assert release==dict(id=trace["uid"],removed=True,returncode=0)
    assert not (ROOT/".local/r"/trace["uid"]).exists()
    assert not (path/"error.txt").exists()
    assert trace["readers"].keys()==grades.keys()
    assert list(r["arm"] for r in trace["readers"].values())==task["order"]
    ids = [trace["author"]["thread"]]+[v["thread"] for items in (trace["readers"],grades) for v in items.values()]
    assert len(set(ids))==9 and not set(ids).intersection(threads)
    threads.update(ids)
    author = inspect_author(path,task,trace)
    rows = [inspect_reader(path,t,r,grades[t],task,trace["arms"][r["arm"]]) for t,r in trace["readers"].items()]
    arms = {}
    for key,arm in trace["arms"].items():
        arms[key] = dict(cards=sorted(map(name,arm["stock"])),writes=arm["writes"], db_ms=arm["db_ms"],post_ms=arm["post_ms"],
            matched=[name(r) for hit in arm["alias"] for r in hit["matched"]],
            resolved=[name(r) for hit in arm["alias"] for r in hit["resolved"]],
            resolver_ms=round(sum(hit["ms"] for hit in arm["alias"]),3))
    assert trace["author"]["stock"]==trace["arms"]["baseline"]["stock"]
    assert trace["arms"]["baseline"]["stock"].items()<=trace["arms"]["learned"]["stock"].items()
    assert set(trace["added"])==trace["arms"]["learned"]["stock"].keys()-trace["arms"]["baseline"]["stock"].keys()
    check = feedback_check(path,task,trace["readers"])
    assert check["added"]==sorted(map(name,trace["added"]))
    return dict(author=author, arms=arms, added=list(map(name,trace["added"])), readers=rows,
                comparison=compare(task,trace["added"],rows), feedback=check,
                post_delta_ms=round(arms["learned"]["post_ms"]-arms["baseline"]["post_ms"],3),
                database_release=release, pg_version=read_json(path/"disk.json")["version"],
                trace_sha=sha(path/"trace.json"),grades_sha=sha(path/"grades.json"))


def report():
    spec = protocol()
    status = read_json(BATCH/"status.json")
    assert list(status["runs"])==list(spec["cases"]) and not any(v["code"] for v in status["runs"].values())
    threads = set()
    cases = {ip:analyze(spec,ip,threads) for ip in spec["cases"]}
    summary = {key:aggregate(cases.values(),key) for key in ARMS}
    changes = [c["post_delta_ms"] for c in cases.values()]
    all_targets = [t for c in cases.values() for t in c["author"]["targets"].values()]
    outcomes = dict(sessions=len(threads), ips=len(cases),targets=len(all_targets),
        read=sum(t["full_read"] for t in all_targets), bare_target_keys=sum(t["exact_key"] for t in all_targets),
        experience_matches=sum(len(c["arms"]["learned"]["matched"]) for c in cases.values()),
        resolved=sum(len(c["arms"]["learned"]["resolved"]) for c in cases.values()),
        stock_changed=sum(bool(c["added"]) for c in cases.values()), added=sum(len(c["added"]) for c in cases.values()),
        credited_points=sum(len(c["comparison"]["credited"]) for c in cases.values()),
        regressions=sum(len(c["comparison"]["decreased"]) for c in cases.values()),
        median_delta_ms=median(changes), min_delta_ms=min(changes), max_delta_ms=max(changes),
        median_author_ms=median(c["author"]["ms"] for c in cases.values()),
        median_live_post_ms=median(c["author"]["post_ms"] for c in cases.values()))
    return dict(protocol_sha=sha(trial/"protocol.json"),policy_sha=spec["policy"],previous_freeze=spec["previous_freeze"],
                model=spec["model"],effort=spec["effort"],history_count=spec["history_count"],process=status,
                summary=summary,outcomes=outcomes, cases=cases)


def answers(result):
    spec = protocol()
    data = {}
    for ip,case in result["cases"].items():
        path = BATCH/ip
        original = read_json(path/"A/submission.json")
        readers = []
        for row in case["readers"]:
            response = read_json(path/row["id"]/"result.json")
            readers.append(dict(id=row["id"],arm=row["arm"],answer=response["answer"],
                                citations=response["refs"],checked=row["checked"],ms=row["ms"]))
        data[ip] = dict(task=spec["cases"][ip]["task"],author=original["answer"],
                        question=spec["cases"][ip]["question"],readers=readers)
    return data


def main():
    assert not sys.flags.optimize
    result = report()
    if sys.argv[1:]==["--save"]:
        OUT.mkdir(exist_ok=True,parents=True)
        for filename in ("protocol.json","policy.json","seal.sha256"):
            (OUT/filename).write_bytes((trial/filename).read_bytes())
        save(OUT/"results.json",result)
        save(OUT/"answers.json",answers(result))
        selected = sorted(p for p in trial.rglob("*") if p.is_file() and p.name!="raw.sha256.json")
        save(trial/"raw.sha256.json",{p.relative_to(trial).as_posix():sha(p) for p in selected})
        files = [trial/"raw.sha256.json",OUT/"results.json",OUT/"protocol.json",OUT/"policy.json",OUT/"answers.json"]
        if (OUT/"discovery.json").exists():
            files.append(OUT/"discovery.json")
        save(OUT/"checksums.json",{p.name:sha(p) for p in files})
    else:
        assert not sys.argv[1:]
        assert result == read_json(OUT/"results.json")
        assert answers(result)==read_json(OUT/"answers.json")
        audit = read_json(trial/"raw.sha256.json")
        assert all(sha(trial/p)==v for p,v in audit.items())
        assert all(sha((trial if p=="raw.sha256.json" else OUT)/p)==v for p,v in read_json(OUT/"checksums.json").items())
    print(result["outcomes"],result["summary"])


if __name__=="__main__":
    main()
