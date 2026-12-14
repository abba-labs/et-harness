"""A diagnostic-only control for a missing build label in the equal-reference PWR check."""
from unittest.mock import patch
from pathlib import Path
import sys
import manual_choice_counter as c
from manual_choice_plan import PROOF
from manual_choice_run import verify,read_json,save,sha,digest,model_check,BATCH,AREA

BASE=AREA/"common-with-build"
ORIGINAL=c.common
OUT=PROOF/"metadata-control.json"

def source(key):
    assert key=="pwr"
    a=verify()[2]
    subject=a["subjects"][key]
    seen=set()
    for tag in a["tasks"][key]["order"]:
        data=read_json(BATCH/key/(tag+".shelf"))
        fn=next(x for x in data["current"]["proposals"] if x["source_ref"]==subject["func"])
        seen.add(tuple(sorted(set(m["build"] for m in fn["macro_definitions"]))))
    (build,),=seen
    return dict(**ORIGINAL(key),build=build,source_ref=subject["func"])

def audit():
    result={}
    ids=set()
    for tag in verify()[2]["tasks"]["pwr"]["order"]:
        old=c.DIR/"pwr"/tag
        new=BASE/"pwr"/tag
        before=read_json(old/"material.json")
        after=read_json(new/"material.json")
        assert after==dict(before,evidence=source("pwr"))
        assert before["evidence"]==ORIGINAL("pwr")
        row=read_json(new/"done.json")
        assert row["material"]==sha(new/"material.json") and row["score"]==sha(new/"score.json")
        assert model_check(new,None)==row["thread"]!=read_json(old/"done.json")["thread"]
        assert row["prompt"]==read_json(old/"done.json")["prompt"]==digest(c.PROMPT)
        ids.add(row["thread"])
        result[tag]=dict(run=row,before=read_json(old/"score.json"),after=read_json(new/"score.json"))
    assert len(ids)==4
    return dict(original_score_unchanged=True,driver=source("pwr")["source_ref"],build=source("pwr")["build"],checks=result)
if __name__=="__main__":
    if sys.argv[1:]==["--run"]:
        with patch.object(c,"DIR",BASE),patch.object(c,"common",source):
            c.run(["pwr"])
        assert not OUT.exists()
        save(OUT,audit())
    assert read_json(OUT)==audit()
    print("verified metadata control")
