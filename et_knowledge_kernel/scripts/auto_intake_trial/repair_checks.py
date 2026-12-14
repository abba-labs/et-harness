"""Safety and cost study over real accepted and rejected pilot records. No API or DB access."""
import sys
from copy import deepcopy
from statistics import median
from repair_reuse import sample,manifest,mem,LAB,spec,DIR,perf_counter,elapsed,read_json,lock,locked,sha,Path
from repair_trace import FOLDERS,verify_source
from repair_guard import recall,resolve
import repair_guard
def checks(ip):
    scope,old,alt,observed,index=sample(ip)
    entry=manifest()["policy"][ip]
    snap=entry["snapshot"]
    assert mem.learn(scope,old,alt,observed,index)==snap
    if not snap:
        assert all(v["passed"] for v in old)
        return ["stable_baseline_no_write"]
    ok=[]
    def check(label,test):
        if not test:raise ValueError(label)
        ok.append(label)
    fp=entry["expected"]
    names=sorted(snap["links"])
    data={k:index[k] for k in names}
    check("current",recall(snap,fp,scope,index,FOLDERS)==names)
    check("no_active_seal",not recall(snap,None,scope,index,FOLDERS))
    for k in scope:
        check("changed_"+k,not mem.retrieve(snap,fp,dict(scope,**{k:scope[k]+"!"}),index))
        check("missing_"+k,not mem.retrieve(snap,fp,{x:v for x,v in scope.items() if x!=k},index))
    altered=deepcopy(snap)
    altered["links"].pop(names[0])
    check("corrupted_links",not mem.retrieve(altered,fp,scope,index))
    changed=deepcopy(data)
    changed[names[0]]["quote"]+="!"
    check("corrupted_index",not mem.retrieve(snap,fp,scope,changed))
    check("original_excerpt",not resolve(changed,FOLDERS))
    check("absent",not mem.retrieve(snap,fp,scope,{}))
    check("stale_file",not resolve({names[0]:dict(data[names[0]],sha="0"*64)},FOLDERS))
    check("line_shift",not resolve({names[0]:dict(data[names[0]],start=0)},FOLDERS))
    check("outside",not resolve({names[0]:dict(data[names[0]],file="../"+data[names[0]]["file"])},FOLDERS))
    check("unavailable",not resolve(data,[]))
    check("incomplete_observation",not mem.learn(scope,old,alt,[],index))
    check("unseen_symbol",not mem.learn(scope,old,alt,observed+["missing_foreign"],index))
    check("no_failure",not mem.learn(scope,[dict(r,passed=True) for r in old],alt,observed,index))
    check("not_delivered",not mem.learn(scope,[dict(r,seen=False) for r in old],alt,observed,index))
    check("unrepeatable",not mem.learn(scope,old,alt[:1],observed,index))
    check("duplicate",not mem.learn(scope,old,[alt[0],alt[0]],observed,index))
    check("regression",not mem.learn(scope,old,[*alt[:-1],dict(alt[-1],passed=False)],observed,index))
    check("misrouted",not mem.learn(scope,old,[*alt[:-1],dict(alt[-1],scope="other")],observed,index))
    check("over_budget",not mem.learn(scope,old,alt,observed,index,budget=1))
    return ok
def benchmark(ip):
    scope,old,alt,observed,index=sample(ip)
    entry=manifest()["policy"][ip]
    snap=entry["snapshot"]
    if not snap:return None
    ids=sorted(snap["links"])
    records={k:index[k] for k in ids}
    rows=[]
    for i in range(7):
        ms={}
        for kind in (["by_record","by_file"] if i%2 else ["by_file","by_record"]):
            start=perf_counter()
            sel=mem.retrieve(snap,entry["expected"],scope,index)
            assert sel==ids
            if kind=="by_record":verify_source(records)
            else:assert resolve(records,FOLDERS)
            ms[kind]=elapsed(start)
        rows.append(ms)
    return dict(links=len(records),files=len({m["file"] for m in records.values()}),times=rows,
                median={k:median(t[k] for t in rows) for k in rows[0]})
def safety():
    cases={ip:checks(ip) for ip in spec()["cases"]}
    policy=[]
    for qualified,prior,alternative,bad,expected in [(True,True,True,False,"tie"),(True,False,True,False,"improved"),
       (False,False,True,False,"inconclusive"),(True,True,False,False,"reject"),(True,False,False,True,"reject")]:
        assert mem.assess([dict(qualified=qualified,baseline=prior,candidate=alternative,incorrect=bad)])==expected
        policy.append(expected)
    return cases,policy
if __name__=="__main__":
    assert not sys.flags.optimize
    cases,policy=safety()
    times={ip:benchmark(ip) for ip in cases}
    lock(DIR/"protection.json",dict(checks=cases,assessment=policy,guard=sha(Path(repair_guard.__file__)),timing=times,script=sha(Path(__file__))))
    print(sum(map(len,cases.values()))+len(policy),{ip:v["median"] for ip,v in times.items() if v})
