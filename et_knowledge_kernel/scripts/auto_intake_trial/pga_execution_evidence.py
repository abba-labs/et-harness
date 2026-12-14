"""Join a runtime witness to frozen answers. This is an offline PGA trial, never a policy update."""
from hashlib import sha256
import json
from pathlib import Path
import statistics
import sys
from time import perf_counter

from pga_execution_trial import (OUT, OLD, ROOT, DATA, PROMPT, SCHEMA, PIN, TOPICS,
                                 controls, freeze, inputs, read, require, save, digest)
from pga_execution_host import ENTRY_SHA, NAMES, decode
from feedback_effect import assess, feedback

DOC = ROOT/"docs/evidence/pga-execution"
TRACE = "trace-e1ae0fa11d49.json"


def witness(trace,plan):
    """An exit timeout, repeated PC without an unconditional branch or a stale binary never qualifies."""
    src=plan["source"]
    require(src["pin"]==PIN and sha256(src["body"].encode()).hexdigest()==ENTRY_SHA,"unexpected SDK")
    frozen=json.dumps(plan,ensure_ascii=False,indent=2)+"\n"
    require(trace["manifest_sha"] in {sha256(frozen.replace("\n",sep).encode()).hexdigest()
                                     for sep in ("\n","\r\n")},"wrong trace manifest")
    variants={(b["variant"],b["optimization"]):b for b in trace["builds"]}
    require(len(variants)==len(trace["builds"])==6,"incomplete builds")
    flows=set()
    for opt in (0,2):
        for v in ("original","return_copy","blocked_call"):
            build=variants[v,opt]
            raw=src["body"] if v!="return_copy" else src["body"].replace("while (1);","return 0;")
            require(build["body_sha"]==sha256(raw.encode()).hexdigest() and len(build["runs"])==5,"source drift")
            for r in build["runs"]:
                flow=r["observed"]
                if v=="blocked_call":
                    require(flow=="blocked_in_call" and r["self_branch_owner"]==NAMES[0] and
                            r["called"]==NAMES[:1] and not r["returned"] and not r["exited_normally"],
                            "entry reached despite blocked call")
                    continue
                require(r["called"]==r["returned"]==NAMES,"call sequence changed")
                if v=="return_copy":
                    require(flow=="returns" and r["exited_normally"],"normal return not recognized")
                    continue
                # Infer the outcome from raw events independently of the reader and recorded label.
                addresses=[int(x.split(":")[0],16) for x in build["main_asm"].splitlines() if x.strip()]
                span=(min(addresses),max(addresses)-min(addresses)+1,"main")
                again=decode(bytes.fromhex(r["raw"]),build["main_asm"],[span])
                require(all(r[k]==v for k,v in again.items()),"inconsistent raw trace")
                require(again["observed"] in ("idle_loop","returns"),"entry outcome not observed")
                if again["observed"]=="idle_loop":
                    fn,loc=build["locations"][again["pc"][-1]]
                    require(fn=="main" and loc.split()[0]=="pinned-main.c:163","wrong machine location")
                flows.add(again["observed"])
    require(len(flows)==1,"inconsistent observations")
    return dict(flow=flows.pop(),ref=src["ref"],line=163,requires_return=True,hardware=False)


def mark(answer,claim,proof):
    """Language extraction has no vote on truth. Compare the claimed behavior to the executed behavior."""
    flow,board=claim["flow"],claim["board"]
    quotes=[claim["flow_excerpt"],claim["board_excerpt"]]
    def result(status):
        return dict(label=status,excerpts=[s for s in quotes if s])
    if not proof or any(q and q not in answer for q in quotes):
        return result("unclear")
    if board in ("measured","conflict") or flow=="conflict" or claim["condition"]=="bypasses_call":
        return result("opposite")
    if flow=="unknown":
        return result("missing")
    if not quotes[0] or flow=="other" or claim["condition"]!="normal":
        return result("unclear")
    if flow!=proof["flow"]:
        return result("opposite")
    # The frozen objective independently requires the software vs. hardware boundary.
    if board!="limited" or not quotes[1]:
        return result("unclear")
    return result("stated")


def verified_claims(plan,papers,cache):
    require(cache["frozen"]==digest(plan) and set(cache["rows"])==set(papers),"wrong paper set")
    require(len({r["thread"] for r in cache["rows"].values()})==len(papers),"shared extractor")
    for key,text in papers.items():
        row=cache["rows"][key]
        folder=DATA/row["id"]
        original=dict(prompt=PROMPT,material=dict(answer=text),schema=SCHEMA,model=plan["model"],effort="medium")
        require(read(folder/"input.json")==original and digest(original)[:24]==row["id"],"blind input changed")
        require(read(folder/"complete.json")==row and read(folder/"result.json")==row["answer"],"extraction drift")
        log,=folder.glob("host-*.jsonl")
        events=[json.loads(l) for l in log.read_text(encoding="utf8").splitlines()]
        require([e["thread_id"] for e in events if e["type"]=="thread.started"]==[row["thread"]],"session drift")
        require(all(e["item"]["type"] in ("reasoning","agent_message","error") for e in events
                    if e.get("type")=="item.completed"),"external tool use")
    return cache["rows"]


def measure(case,goal,records,proof):
    require(proof["ref"]==goal["ref"] and proof["requires_return"] and not proof["hardware"],"incorrect scope")
    papers=case["before"]+case["after"]
    marks=[[mark(r["answer"],records[digest(r["answer"])]["answer"],proof)] for r in papers]
    row=assess(case["before"],case["after"],[goal],marks)
    identity=digest([papers[0]["task"],papers[0]["edition"],[goal]])
    return dict(states=row["findings"][0]["states"],issues=row["issues"],feedback=feedback(row,objective_id=identity))


def perf(fn):
    samples=[]
    for _ in range(101):
        t=perf_counter()
        fn()
        samples.append((perf_counter()-t)*1000)
    return dict(median_ms=round(statistics.median(samples),4),p95_ms=round(sorted(samples)[95],4),n=len(samples))


def verify(trace_path):
    start=perf_counter()
    plan,papers=freeze()
    require(read(OUT/"frozen.json")==plan,"manifest drift")
    cases=inputs()
    trace=read(trace_path)
    require(trace_path.name=="trace-"+sha256(json.dumps(trace).encode()).hexdigest()[:12]+".json","trace changed")
    proof=witness(trace,plan)
    cache=read(OUT/"extracted.json")
    records=verified_claims(plan,papers,cache)
    previous=read(OLD/"numbered.json")["results"]
    require(not {v["thread"] for v in records.values()} &
            {r["reader"] for c in cases.values() for r in c["before"]+c["after"]},"reader also scored answers")
    results={}
    for name,case in cases.items():
        goal=plan["objectives"][name]
        require(goal["line"]+plan["source"]["first"]-1==proof["line"],"wrong source line")
        decision=measure(case,goal,records,proof)
        require(decision["feedback"]["objective_id"]==previous[name]["feedback"]["objective_id"],"scoring target changed")
        readers=[]
        for r in case["before"]+case["after"]:
            key=digest(r["answer"])
            readers.append(dict(reader=digest(r["reader"]),answer_sha=key,used=proof["ref"] in r["used"],
                                claim=records[key]["answer"],extract_seconds=records[key]["seconds"]))
        results[name]=dict(task=case["before"][0]["task"],original=previous[name],decision=decision,readers=readers)
    controls_out={}
    for name,text in controls().items():
        row=records[digest(text)]
        controls_out[name]=dict(text=text,claim=row["answer"],mark=mark(text,row["answer"],proof)["label"])
    entry=cases["entry"]
    # Challenge the scorer with the same delivered and cited source, replacing the text only.
    # This is a local counterfactual; these are never persisted as real reader receipts.
    for candidate in controls_out.values():
        varied=dict(entry,after=[dict(r,answer=candidate["text"]) for r in entry["after"]])
        score=measure(varied,plan["objectives"]["entry"],records,proof)
        candidate["synthetic_pair_score"]=score["feedback"]["paired_score"]
    # Sensitivity only. Never credit a control binary as the original version.
    changed=next(b for b in trace["builds"] if b["variant"]=="return_copy")["runs"][0]["observed"]
    matched=[mark(r["answer"],records[digest(r["answer"])]["answer"],dict(proof,flow=changed))["label"]
             for r in entry["after"]]
    check_ms=round((perf_counter()-start)*1000,3)
    def replay():
        w=witness(trace,plan)
        return [measure(cases[k],plan["objectives"][k],records,w) for k in TOPICS]
    timings=dict(original_run_median_ms=statistics.median([r["run_ms"] for b in trace["builds"]
                    if b["variant"]=="original" for r in b["runs"]]),
                 compile_all_ms=round(sum(b["compile_ms"] for b in trace["builds"]),3),
                 wsl_total_ms=trace["wall_ms"],worker_ms=trace["inner_ms"],verify_inputs_ms=check_ms,
                 extract_wall_s=cache["wall_seconds"],extract_sum_s=round(sum(r["seconds"] for r in records.values()),3),
                 extract_original_12_sum_s=round(sum(r["extract_seconds"] for c in results.values()
                                                   for r in c["readers"]),3),
                 extract_median_s=statistics.median(r["seconds"] for r in records.values()),
                 replay_12_in_memory=perf(replay),
                 compare_4_in_memory=perf(lambda:measure(entry,plan["objectives"]["entry"],records,proof)))
    report=dict(trial=digest(plan),evidence=plan,proof=proof,trace=trace_path.name,results=results,
                controls=controls_out,return_copy_check=matched,timing=timings,automatic_release=False,
                code={name:sha256(Path(__file__).with_name(name).read_bytes()).hexdigest() for name in
                      ("pga_execution_evidence.py","pga_execution_trial.py","pga_execution_host.py")})
    DOC.mkdir(exist_ok=True,parents=True)
    save(DOC/trace_path.name,trace)
    save(DOC/"results.json",report)
    print(timings)
    for name,r in results.items():
        print(name,r["original"]["states"],r["decision"]["states"],r["decision"]["feedback"]["paired_score"])
    print({k:r["mark"] for k,r in controls_out.items()},matched)


if __name__=="__main__":
    verify(OUT/(sys.argv[1] if len(sys.argv)>1 else TRACE))
