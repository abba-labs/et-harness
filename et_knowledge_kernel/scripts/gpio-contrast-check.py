"""Second pilot: calibrate on set A, freeze the decision rule before scoring set B."""
import json
import math
from pathlib import Path
import runpy
import statistics
import sys
import time

base=runpy.run_path(str(Path(__file__).with_name("gpio-equivalence-case.py")))
here=base["HERE"]
PROBES={
    "read": "该位读到 1 也可能不表示边沿触发，解释这个值还需要另一个条件。",
    "write": "向目标位写 1 仍可能清不掉中断类型位，清除还需要另一个条件。",
}

def predict(folder):
    model=base["NLI"]()
    decisions={}
    for item in json.loads((folder/"inputs.json").read_text("utf8")):
        start=time.perf_counter()
        raw,action=item["claim"],item["optimistic"]["action"]
        assert item["source_ref"]==base["LOC"]
        refs=base["REFS"][action]
        pairs=[(model.score(raw,r),model.score(r,raw)) for r in refs]
        deny=model.score(raw,base["FOILS"][action])
        condition=model.score(raw,PROBES[action])
        # Each pair must qualify independently: do not take the better half of each rendering.
        accept=any(min(f,r)>=.35 and math.sqrt(f*r)>=.55 and f-max(deny,condition)>=.25 for f,r in pairs)
        decisions[item["id"]]=dict(action=action,pairs=pairs,opposite=deny,condition_probe=condition,
                                    accept=accept,ms=(time.perf_counter()-start)*1000)
    (folder/"contrast.json").write_text(json.dumps(decisions,indent=2),encoding="utf8")

if __name__=="__main__":
    predict(here if sys.argv[1]=="a" else here/"b")
