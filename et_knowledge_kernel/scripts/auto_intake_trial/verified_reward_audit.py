"""Recompute selections, preserve blind answers and timings, separate software from board claims."""
from tempfile import TemporaryDirectory
from copy import deepcopy
from pathlib import Path
from collections import Counter
from statistics import median
from time import perf_counter
import re
from verified_reward_plan import OUT, MODEL, ROOT, HAL
from verified_reward_run import verify, PAIR, HOME, lock, locked, elapsed, read_json, save, sha, digest, model_check
from verified_reward_score import evaluate
from verified_reward_rescue import EXP, stable, replay
from verified_reward_checks import previous, selftest, review
from verified_reward_rescue import isolated
from feedback_discovery import lines
from query_search_tool import search

def identical_queries(a):
    """Replay the *same* real requests. Do not attribute differences in query phrasing to delivery."""
    totals={}
    class Frozen:
        def __init__(self,shelf):
            self.shelf=shelf
        def ask(self,op,**params):
            if op=="lookup":
                return deepcopy(self.shelf["lookup"]) if params["clues"]==self.shelf["task"] else []
            assert op=="current" and params==dict(node=self.shelf["node"],limit=64)
            return deepcopy(self.shelf["current"])
    with TemporaryDirectory(dir=HOME) as scratch:
        for ip,g in a["groups"].items():
            c=Counter()
            for tag in g["variants"]:
                d=PAIR/ip/tag
                cfg=read_json(d/"query-config.json")
                kernel=Frozen(read_json(d.with_suffix(".shelf")))
                hit=False
                for evt in lines(d/"search.jsonl"):
                    args=[cfg,kernel,evt["node"],evt["query"],Path(scratch),evt["origin"]]
                    before=search(*args)["records"]
                    assert before==evt["records"]
                    with isolated():
                        after=search(*args)["records"]
                    assert not before or before==after
                    c["calls"]+=1
                    c["unchanged"]+=int(before==after)
                    c["recovered"]+=int(not before and bool(after))
                    c["empty"]+=int(not after)
                    hit |= bool(after)
                c["sessions_with_record"]+=int(hit)
            totals[ip]=dict(c)
    return totals

def describe(rows,arm):
    r=[v for group in rows.values() for v in group if v["arm"]==arm]
    return dict(n=len(r),seen=sum(x["delivery"]["seen"] for x in r),cited=sum(x["cited"] for x in r),
                first=sum(x["delivery"]["first"] for x in r),
                primary=dict(Counter(x["check"]["label"] for x in r)),
                secondary=dict(Counter(x["review"]["label"] for x in r)),
                fresh=dict(Counter(x["fresh"]["label"] for x in r)),
                ms=round(median(x["ms"] for x in r),2),search_ms=round(median(x["search_ms"] for x in r),2),
                calls=sum(x["calls"] for x in r),empty=sum(x["delivery"]["empty"] for x in r),
                delivered_bytes=sum(x["delivery"]["wire_bytes"] for x in r))

def inspection(p,ip,folder,rows,oracle,extra,threads):
    name=re.search(r"\b([a-z][a-z0-9]*_[a-z]+)\(",p["cases"][ip]["question"],re.ASCII)[1]
    for r in rows:
        d=folder/ip/r["tag"]
        metrics=read_json(d/"metrics.json")
        assert metrics["model"]==p["model"]==MODEL and metrics["effort"]=="medium"
        assert not metrics["tool_failures"] and r["calls"]==r["delivery"]["calls"]
        assert (d.parent/"question.txt").read_text(encoding="utf8")==p["cases"][ip]["question"]
        assert metrics["total_ms"]==r["ms"] and metrics["search_ms"]==r["search_ms"]
        assert r["thread"] not in threads
        threads.add(r["thread"])
        r["traces"]={n:sha(d/n) for n in ["host.jsonl","result.json","submission.json","metrics.json","search.jsonl","context.json"] if (d/n).is_file()}
        t=perf_counter()
        r["review"]=review(r["answer"],name,oracle["rows"][ip])
        r["fresh"]=review(r["answer"],name,extra["rows"][ip])
        r["review_ms"]=elapsed(t)
        assert r["check"]["label"]=="unscored" or r["review"]==r["check"]

def reasons(group,selected):
    def arm(side):
        return [r for r in group if r["arm"]==side]
    def record(r):
        if not r["delivery"]["seen"]:
            return "no_delivery"
        return r["review"]["label"]
    stock=arm("stock")
    after=arm(selected)
    old=[record(r) for r in stock]
    new=[record(r) for r in after]
    verified=all(record(r)=="pass" and r["fresh"]["label"]=="pass" and r["cited"] for r in after)
    repair=verified and all(record(r)=="wrong" and r["review"].get("counterexample") for r in stock)
    filled=verified and all(record(r)=="missing" and r["status"]=="insufficient" for r in stock)
    return dict(before=old,after=new,stable_repair=repair,stable_completion=filled,
                old_counterexamples=[r["review"]["counterexample"] for r in stock if r["review"].get("counterexample")])

def run():
    p,a=verify()
    original=locked(HOME/"selection.json")
    selected=locked(EXP/"selection.json")
    initial={s:evaluate(s) for s in ["train","holdout"]}
    fixed={s:replay(s) for s in ["train","holdout"]}
    assert stable(fixed["train"],a)==selected
    # The original training digest included elapsed milliseconds. Verify decision fields and regenerate a stable digest.
    first=stable(initial["train"],a)
    assert dict(first,training=original["training"])==original
    oracle=read_json(HOME/"oracle.json")
    extra=locked(HOME/"extra.json")
    assert extra["seed"]==sha(EXP/"selection.json")
    assert sha(HOME/"probe-one/oracle.c")==oracle["source"]==extra["source"]
    for name,digest_ in oracle["headers"].items():
        file,=[d/name for d in [HAL.parent/"Inc",HAL.parents[1]/"CMSIS/Device/ST/STM32F4xx/Include"] if (d/name).exists()]
        assert sha(file)==digest_
    authors={}
    sizes={}
    sessions=set()
    fresh={}
    merged={}
    for part in ("train","holdout"):
        fresh[part]={}
        merged[part]={}
        for ip,c in ((k,p["cases"][k]) for k in p[part]):
            d=HOME/"authors"/ip
            meta=read_json(d/"done.json")
            assert meta["release"]==read_json(d/"release.json")==dict(id=c["uid"],removed=True,returncode=0)
            assert not (ROOT/".local/r"/c["uid"]).exists()
            assert model_check(d/"A","project_files")==meta["thread"] and meta["thread"] not in sessions
            sessions.add(meta["thread"])
            assert sha(d/"shelf.json")==meta["shelf"]==a["groups"][ip]["stock"]
            assert sha(d/"A/submission.json")==meta["submission"]
            assert sha(Path(c["file"]))==c["sha"] and meta["stock"][c["ref"]]==c["points"][0]["body_hash"]
            authors[ip]=dict(meta,answer=read_json(d/"A/submission.json").get("answer",""))
            proposal=read_json(d/"shelf.json")["current"]["proposals"][0]["proposal"]
            sizes[ip]=len(proposal["id"])+len(proposal["claim"])+1+len("\n".join(s.strip() for s in proposal["quote"].splitlines() if s.strip()))
            inspection(p,ip,PAIR,initial[part][ip],oracle,extra,sessions)
            if (EXP/ip).is_dir():
                inspection(p,ip,EXP,fixed[part][ip],oracle,extra,sessions)
                assert not any(r["delivery"]["seen"] for r in initial[part][ip])
                fresh[part][ip]=fixed[part][ip]
            merged[part][ip]=fresh[part].get(ip,initial[part][ip])
    assert len(sessions)==40
    def summarize(groups):
        return {k:{side:describe(rows,side) for side in p["options"]} for k,rows in groups.items()}
    def rechecked(group):
        return {ip:[dict(r,check=r["review"]) for r in rows] for ip,rows in group.items()}
    actions=stable(rechecked(merged["train"]),a)
    review_actions={k:actions[k] for k in ("eligible","choice","blocked")}
    decisions={ip:reasons(group,selected["choice"]) for part in merged.values() for ip,group in part.items()}
    checks=selftest()
    pilot=read_json(HOME/"pilot.json")
    def controls(o):
        entries=[v for g in o["checks"].values() for v in g["mutants"].values()]
        return dict(vectors=sum(len(g) for g in o["rows"].values()),mutants=len(entries),
                    missed=sum(not v["misses"] for v in entries),nominal_missed=sum(v["nominal_missed"] for v in entries))
    ms=[r["score_ms"] for g in [initial,fresh] for group in g.values() for rows in group.values() for r in rows if r["check"]["label"]=="pass"]
    results=dict(model=MODEL,effort=p["effort"],n_threads=len(sessions),authors=authors,sizes=sizes,primary=summarize(initial),
                 with_fallback=summarize(merged),by_task=decisions,early=original,reselected=selected,secondary_choice=review_actions,
                 controls=dict(before=controls(pilot),after=controls(oracle),extra=sum(map(len,extra["rows"].values())),unit=checks),
                 score_ms_median=median(ms),previous=previous(),same_queries=identical_queries(a),production=False)
    OUT.mkdir(parents=True,exist_ok=True)
    for name,obj in [("results",results),("original",initial),("fallback",fresh),("plan",p),("oracle",oracle),
                     ("extra",extra),("pilot",pilot),("design",locked(EXP/"design.json")),
                     ("assignment",dict(a,groups={ip:{k:v for k,v in g.items() if k!="config"} for ip,g in a["groups"].items()}))]:
        save(OUT/(name+".json"),obj)
    paths=list(OUT.glob("*.json"))+list(Path(__file__).parent.glob("verified_*.py"))
    save(OUT/"checksums.json",{f.relative_to(ROOT).as_posix():sha(f) for f in paths if f.name!="checksums.json"})
    print("timings",median(ms),sizes)
    print("result",decisions,review_actions)

if __name__=="__main__":
    run()
