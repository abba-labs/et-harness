"""Optional macro metadata in the follow-up. Do not rewrite any frozen question or answer."""
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter,sleep
from pathlib import Path
import json
import truth_shift_followup as follow
import truth_shift_judge as judge
from truth_shift_followup import BASE,verify,read_json,digest,sha,save
from manual_handoff import manual_card

def common(p,a,key):
    target,q,goals,*_=p["questions"][key]
    group=a["groups"][key]
    tag=next(t for t,v in group["variants"].items() if v["manual"])
    shelf=read_json(BASE/key/(tag+".shelf"))
    assert digest(shelf)==group["variants"][tag]["shelf"]
    code,man=shelf["current"]["proposals"]
    v=manual_card(man,shelf["node"],group["config"]["manual_pins"])
    assert v and code["source_ref"]==p["cases"][target]["ref"]
    packet=dict(question=q,targets=goals,build="STM32F407xx, USE_RTOS=0",file=code["source_ref"],
        function=code["proposal"]["quote"],defines=[m["quote"] for m in code.get("macro_definitions",[])],manual=v["text"])
    if "macro_definitions" in code:
        origin=judge.TRIAL
        try:
            judge.TRIAL=BASE
            assert packet==judge.common(p,a,key)
        finally:
            judge.TRIAL=origin
    return packet

def resume():
    p,a=verify()
    assert not list(BASE.glob("*/judges/*"))
    assert "KeyError: 'macro_definitions'" in (BASE/"grade.log").read_text(encoding="utf8")
    judge.TRIAL=BASE
    jobs=[]
    for k in p["initial"]:
        pack=common(p,a,k)
        jobs.extend((k,tag,pack) for tag in a["groups"][k]["variants"])
    t=perf_counter()
    finished=[]
    with ThreadPoolExecutor(max_workers=2) as pool:
        while jobs:
            assert perf_counter()-t<900
            for x in list(jobs):
                k,tag,_=x
                file=BASE/k/"answers.json"
                if file.exists():
                    try:
                        if tag not in read_json(file):
                            continue
                    except json.JSONDecodeError:
                        continue
                    finished.append(pool.submit(judge.single,x))
                    jobs.remove(x)
            if jobs:
                sleep(2)
        ids=[v.result() for v in finished]
    save(BASE/"initial-judges.json",dict(processed=ids,script=sha(Path(judge.__file__)),prompt=digest(judge.PROMPT),
        recovery=sha(Path(__file__)),wall_including_wait_ms=(perf_counter()-t)*1000))
    print("verified grading resumed",len(ids))

if __name__=="__main__":
    resume()
