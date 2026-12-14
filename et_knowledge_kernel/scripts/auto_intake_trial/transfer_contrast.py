"""Post-blind diagnostics. Score every frozen program without re-selecting or re-running B."""
from statistics import median
from transfer_replay import OUT,read_json,save,sha,locked,simulate_one,FUNCTION
from transfer_blind import B,D
from transfer_audit import split,score,IPS

def main():
    trial=read_json(OUT/"holdout.json")
    met=read_json(OUT/"validation.json")
    repeated=read_json(OUT/"repeat.json")
    primary=read_json(OUT/"readers.json")
    drivers=read_json(OUT/"oracle.json")["rows"]
    parts=split(drivers)
    # Credit is tied to the actual driver, never to simple similarity with the first example.
    src,dst=IPS
    old=dict((tuple(x),y) for x,y in drivers[src])
    witnesses={}
    for x,y in parts[0]:
        before=old[tuple(x)]
        signature=before^y
        if signature:
            witnesses.setdefault(hex(signature),dict(input=x,source=before,target=y))
    probe=[[z["input"],z["target"]] for z in witnesses.values()]
    assert len(probe)>0
    controls={}
    for row in primary:
        name=row["ip"]+"_cr2"
        controls[row["tag"]]=dict(ip=row["ip"],probe=score(row["answer"],name,probe),test=score(row["answer"],name,parts[1]))
    stock=read_json(D/"shelf.json")
    job=locked(B/"jobs.json")
    assert job["shelf"]==sha(D/"shelf.json") and job["programs"]==trial["job"]["programs"]
    tests={}
    for prog in ["original","prefix",*repeated["programs"]]:
        v=simulate_one(prog,stock,job["cfg"])
        tests[prog]=dict(v,hit=FUNCTION in v["ids"],position=1+v["ids"].index(FUNCTION) if FUNCTION in v["ids"] else None)
    metrics={}
    for key,program in job["programs"].items():
        assert tests[program]["payload"]==job["methods"][key]["payload"]
        rows=[r for r in trial["readers"] if key in r["methods"]]
        assert len(rows)==2
        metrics[key]=dict(unique=len(rows),hit=sum(r["target_first"] for r in rows),
          supported=sum(r["supported"] for r in rows),calls=sum(r["calls"] for r in rows),
          median_ms=round(median(r["ms"] for r in rows),3),search_ms=round(median(r["search_ms"] for r in rows),3))
    total=primary+met["fresh"]+trial["readers"]
    generations=repeated["programs"]
    results={}
    for side in ("control","feedback"):
        names=[n for n in generations if n.endswith("-"+side)]
        new=[n for n in names if not n.startswith("pair0-")]
        results[side]=dict(archive=sum(sum(v["hit"] for v in repeated["results"][n].values()) for n in new),
           sd=sum(trial["choices"]["data"][s]["checks"][n]["hit"] for n in new for s in ("head","tail")),
           sd_all=sum(trial["choices"]["data"][s]["checks"][n]["hit"] for n in names for s in ("head","tail")),
           cost_ms=round(sum(generations[n]["ms"] for n in names),3),holdout_all=sum(tests[n]["hit"] for n in names),
           holdout_first=sum(tests[n]["position"]==1 for n in names))
    data=dict(holdout_sha=sha(OUT/"holdout.json"),witnesses=witnesses,controls=controls,post_blind=tests,metrics=metrics,
              unique_readers=len(total),supported=sum(r["supported"] for r in total),generated=results,
              note="Paired generator replications are not independent tasks. Three development probes selected by distinct XOR on 180 common inputs only. The rest of the original 540 cases remain untouched. Post-blind probes did not select any reader or change its answer.")
    save(OUT/"contrast.json",data)
    print(metrics,results,len(total),data["supported"])
    print("positions",[(k,v["position"]) for k,v in tests.items()])
    print("witnesses",list(witnesses),[(v["probe"]["failed"],v["test"]["failed"]) for v in controls.values()])

if __name__=="__main__":
    main()
