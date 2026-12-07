"""Use scoped readback as an additional recognition path under a shared whole-claim gate."""
import json
from pathlib import Path
import runpy
import time

c=runpy.run_path(str(Path(__file__).with_name("gpio-read-coverage.py")))
w=c["w"]
pilot=c["pilot"]

def decide(m,raw,location):
    assert location==pilot["base"]["LOC"]
    s=w["scores"](m,raw,location)
    # Reuse scores common to the frozen previous-round and truth-table decisions.
    forward_short=s["core"][0]
    reverse_short=m.score(pilot["base"]["REFS"]["read"][0],raw)
    forward_long=m.score(raw,pilot["base"]["REFS"]["read"][1])
    reverse_long=s["positive"][0]
    opposite=max(s["probes"][:2])
    old=any(min(f,r)>=.35 and (f*r)**.5>=.55 and f-opposite>=.25
            for f,r in [(forward_short,reverse_short),(forward_long,reverse_long)])
    scoped=w["decide"](raw,s)
    fallback=old and w["eligible"](raw)
    guard=c["assess"](m,raw,dict(accept=scoped or fallback))
    return dict(old=old,scoped=scoped,old_eligible=fallback,**guard)

def run(folder):
    pilot["verify_source"]()
    m=pilot["base"]["NLI"]()
    out={}
    for item in json.loads((folder/"inputs.json").read_text("utf8")):
        start=time.perf_counter()
        decision=decide(m,item["claim"],item["source_ref"])
        out[item["id"]]=dict(**decision,ms=(time.perf_counter()-start)*1000)
    (folder/"combined.json").write_text(json.dumps(out,ensure_ascii=False,indent=2),"utf8")

if __name__=="__main__":
    run(pilot["OUT"]/"d")
