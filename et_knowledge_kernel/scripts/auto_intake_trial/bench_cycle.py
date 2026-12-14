"""Measure only the warm Python evidence packaging step with fixed source tables."""
from statistics import median
from pathlib import Path
from time import perf_counter_ns
from random import Random
from cycle_features import AREA,ROOT,read_json,save,digest,bundle
import sys


def bench():
    rows={}
    rnd=Random(7919)
    for directory in (AREA, ROOT/".local/holdout-pvd"):
        plan=read_json(directory/"plan.json")
        catalog=read_json(directory/"catalog.json")
        assignment=read_json(directory/"readers/assignment.json")
        for ip,t in plan["cases"].items():
            snap=read_json(directory/"authors"/ip/"shelf.json")
            expected={k:j["shelf"] for j in assignment["cases"][ip]["jobs"].values() for k in j["arms"]}
            times={key:[] for key in plan["arms"]}
            for _ in range(51):
                names=list(times)
                rnd.shuffle(names)
                for name in names:
                    start=perf_counter_ns()
                    result,_=bundle(snap,t,catalog["definitions"],name,catalog["discovery"]["memory"])
                    ms=(perf_counter_ns()-start)/1000000
                    assert digest(result)==expected[name]
                    times[name].append(ms)
            rows[ip]={k:dict(median_ms=median(v),p95_ms=sorted(v)[48],all_ms=v) for k,v in times.items()}
    return rows


if __name__=="__main__":
    assert not sys.flags.optimize
    rows=bench()
    if sys.argv[1:]==["--save"]:
        path=ROOT/"docs/evidence/feedback-cycle-timing.json"
        assert not path.exists()
        save(path,dict(scope="warm Python packaging only, no WSL, SQL, model or probe time",results=rows))
    print({ip:[round(r["median_ms"],3) for r in row.values()] for ip,row in rows.items()})
