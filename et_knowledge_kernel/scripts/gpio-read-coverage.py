"""Final holdout: a whole-claim score cannot override a fragment with no source-backed role."""
from pathlib import Path
import json
import re
import runpy
import sys
import time
import unicodedata

w=runpy.run_path(str(Path(__file__).with_name("gpio-read-worlds.py")))
pilot=w["pilot"]

def assess(model,raw,decision):
    if not decision["accept"]:
        return dict(accept=False,reason="prior_gate")
    details=[]
    text=unicodedata.normalize("NFKC",raw).lower()
    for part in re.split(r"[，,;；。！!\n]+|但是|然而|不过|但",text):
        part=part.strip()
        if not part:
            continue
        role=bool(pilot["EDGE"].search(part) or pilot["AXIS"].search(part) or pilot["OP"].search(part)
                  or (pilot["ONE"].search(part) and re.search("位|值|寄存器|字段",part)))
        if not role:
            return dict(accept=False,reason="unassigned_clause",part=part)
        if pilot["lexical_cover"](part):
            continue
        yes=model.score(part,"作者认可该判断。")
        no=model.score(part,"作者否定了这一说法。")
        details.append(dict(part=part,yes=yes,no=no))
        if no>.35 and no>yes+.12:
            return dict(accept=False,reason="unresolved_assertion_polarity",parts=details)
    return dict(accept=True,reason="all_clauses_accounted",parts=details)

def run(folder,replay=False):
    pilot["verify_source"]()
    m=pilot["base"]["NLI"]()
    prior=json.loads((folder/"worlds.json").read_text("utf8")) if replay else {}
    results={}
    for x in json.loads((folder/"inputs.json").read_text("utf8")):
        raw=x["claim"];k=x["id"];start=time.perf_counter()
        assert x["source_ref"]==pilot["base"]["LOC"]
        if not replay:
            s=w["scores"](m,raw,x["source_ref"])
            prior[k]=dict(**s,accept=w["decide"](raw,s))
        record=assess(m,raw,prior[k])
        record["ms"]=(time.perf_counter()-start)*1000
        # Compare the exact previous-round method on the same utterance.
        pairs=[(m.score(raw,r),m.score(r,raw)) for r in pilot["base"]["REFS"]["read"]]
        competing=max(m.score(raw,pilot["base"]["FOILS"]["read"]),m.score(raw,pilot["old"]["PROBES"]["read"]))
        record["old"]=any(min(f,r)>=.35 and (f*r)**.5>=.55 and f-competing>=.25 for f,r in pairs)
        results[k]=record
    if not replay:
        (folder/"worlds.json").write_text(json.dumps(prior,ensure_ascii=False,indent=2),"utf8")
    (folder/"coverage.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),"utf8")

if __name__=="__main__":
    name=sys.argv[1]
    run(pilot["OUT"]/name,replay=(name=="b"))
