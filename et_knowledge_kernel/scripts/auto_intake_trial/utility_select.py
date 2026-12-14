"""Local exact-context learning, offline only. No approximate matches and no live policy changes."""
from collections import defaultdict
from random import Random
from pathlib import Path
from statistics import median
from time import perf_counter
import sys,secrets
from utility_comments import RECHECK,verified
from utility_forward import (BASE,STAGE,D,inputs,programs,checked,TRAIN,execute,read_one,sha,save,
            lock,locked,read_json,digest,HOME,ids,SYMBOL,elapsed)
from utility_dsi import QUESTIONS,NAMES,CHIP,spec
from utility_trial import ROOT,OUT,STUDY,MODEL,qs,discovery_readers
from utility_outcomes import grade,summary
from utility_induce import PROMPT
from cycle_audit import verify_source

TRIAL=BASE/"paired-reuse"

def review(study,p,c,source,table,oracle):
    status=locked(study/"status.json")
    assert set(status["codes"])==set(p["jobs"]) and not any(status["codes"].values())
    rows=[]
    for tag,j in p["jobs"].items():
        view=read_json(study/(tag+".shelf"))
        assert view["task"]==QUESTIONS[j["key"]] and j["fp"]==digest(view)
        raw=read_json(study/(tag+".shelf"))
        raw["task"]=source["task"]
        extra=ids(raw)[SYMBOL].pop("macro_definitions",[])
        assert raw==source and all(m["build"]==CHIP+", USE_RTOS=0" for m in extra)
        names=[m["symbol"] for m in extra]
        verify_source({n:table[n] for n in names})
        row=grade(study,tag,view,c["ref"],table,NAMES[j["key"]],oracle["rows"][j["key"]])
        assert row["sent"]["symbols"]==names and row["sent"]["target_seen"]
        rows.append(dict(row,fp=j["fp"],key=j["key"],methods=j["methods"],selected=names,chars=sum(len(m["quote"]) for m in extra)))
    return rows

def scope(c,stock,oracle,task):
    # Match exact question and stock only, including the active compiler index and project/node.
    return digest([task,stock,c["sha"],c["node"],CHIP,oracle["index"],sha(Path(qs.__file__)),MODEL,"medium"])

def learn(rows):
    # Feasibility first. No special case for numerical constants, macro names or source modules.
    by_digest=defaultdict(list)
    for r in rows:
        by_digest[r["fp"]].append(r)
    eligible=[]
    for key,group in by_digest.items():
        assert len(group)==2 and group[0]["selected"]==group[1]["selected"]
        if all(v["correct"] and v["cited"] and v["status"]=="answered" for v in group):
            eligible.append((group[0]["chars"],len(group[0]["selected"]),key))
    return min(eligible)[2] if eligible else None

def prepare():
    assert not TRIAL.exists()
    c,s,table,oracle=inputs()
    first=checked()
    second=verified()
    rows=review(STAGE,first,c,s,table,oracle)
    more=review(RECHECK,second,c,s,table,oracle)
    assert len({r["thread"] for r in rows+more})==len(rows+more)
    actions={k:{**x["actions"],**second["tasks"].get(k,{})} for k,x in first["tasks"].items()}
    training=locked(TRAIN/"done.json")
    compiled={}
    for label,(d,side) in programs().items():
        compiled[label]=read_json(d/side/"program.json")
    assert sha(TRAIN/"rep1/trace/input.json")==sha(TRAIN/"rep2/trace/input.json")
    protocol=dict(model=MODEL,effort="medium",prompt=PROMPT,generation=training,
          experiment=spec(),author=read_json(D/"done.json"),submissions=compiled,protocol=sha(STAGE/"plan.json"),
          inputs={k:read_json(TRAIN/"rep1"/k/"input.json") for k in ("trace","masked")},
          main={k:v for k,v in first.items() if k!="cfg"},comment_check={k:v for k,v in second.items() if k!="cfg"},
          status=[locked(d/"status.json") for d in [STAGE,RECHECK]],oracle=oracle,rows=rows+more,scores={})
    validate=protocol["inputs"]["masked"]["cases"]
    assert [{k:v for k,v in item.items() if k!="observations"} for item in protocol["inputs"]["trace"]["cases"]]==validate
    TRIAL.mkdir()
    memory={}
    configs={}
    seed=secrets.token_hex(8)
    todo=[]
    prev={**first["cfg"]["code_pins"],**second["cfg"]["code_pins"]}
    t=perf_counter()
    for key,variants in actions.items():
        data=[r for r in rows+more if r["key"]==key]
        measured={}
        for method,val in variants.items():
            g=[r for r in data if r["fp"]==val["fp"]]
            assert len(g)==2 and all(r["selected"]==val["selected"] and r["chars"]==val["chars"] for r in g)
            measured[method]=dict(summary(g),chars=val["chars"],count=len(val["selected"]),fp=val["fp"],tags=[r["tag"] for r in g])
        protocol["scores"][key]=measured
        main=learn([r for r in rows if r["key"]==key])
        winner=learn(data)
        assert winner is not None
        sig=scope(c,s,oracle,QUESTIONS[key])
        memory[sig]=dict(winner=winner,primary_only=main,tags=[r["tag"] for r in data if r["fp"]==winner])
        configs[key]=dict(scope=sig,methods=dict(stock=variants["stock"]["fp"],prior=variants["prior"]["fp"],learned=winner))
    ms=elapsed(t)
    # Automatic rejection tests keep a stored decision local to its original, verified instance.
    for k,q in QUESTIONS.items():
        assert scope(c,s,oracle,q+"?") not in memory
        assert scope(c,s,dict(oracle,index="x"),q) not in memory
        assert scope(c,dict(s,current={}),oracle,q) not in memory
    save(OUT/"forward.json",protocol)
    lock(TRIAL/"memory.json",dict(records=memory,ms=ms,forward=sha(OUT/"forward.json")))
    for k,g in configs.items():
        for fp in dict.fromkeys(g["methods"].values()):
            methods=[method for method,value in g["methods"].items() if value==fp]
            todo.append(dict(key=k,fp=fp,methods=methods))
    Random(seed).shuffle(todo)
    jobs={}
    for job in todo+todo[::-1]:
        row=next(r for r in rows+more if r["fp"]==job["fp"])
        path=next(x for x in [STAGE,RECHECK] if (x/(row["tag"]+".shelf")).is_file())
        tag=secrets.token_hex(7)
        (TRIAL/(tag+".shelf")).write_bytes((path/(row["tag"]+".shelf")).read_bytes())
        jobs[tag]=job
    lock(TRIAL/"plan.json",dict(cfg=dict(first["cfg"],code_pins=prev),memory=sha(TRIAL/"memory.json"),
            order=seed,groups=configs,jobs=jobs,script=sha(Path(__file__)),host=sha(Path(qs.__file__)),
            backend=sha(Path(discovery_readers.__file__)),description="Follow-up. One new pair of readers for each distinct packet. No retry, re-selection or template matching. Exact task, stock, build and model."))
    print("learned",ms,"ms",flush=True)
    for key,g in configs.items():
        print(key,[(m,v["count"],v["correct"]) for m,v in protocol["scores"][key].items()],
            [m for m,v in protocol["scores"][key].items() if v["fp"]==g["methods"]["learned"]],flush=True)

def validate():
    g=locked(TRIAL/"plan.json")
    learned=locked(TRIAL/"memory.json")
    assert g["memory"]==sha(TRIAL/"memory.json") and learned["forward"]==sha(OUT/"forward.json")
    assert g["script"]==sha(Path(__file__)) and g["host"]==sha(Path(qs.__file__)) and g["backend"]==sha(Path(discovery_readers.__file__))
    return g,learned

def run(tag):
    p,memory=validate()
    task=p["jobs"][tag]
    key=task["key"]
    if "learned" in task["methods"]:
        c,s,_,oracle=inputs()
        sig=scope(c,s,oracle,QUESTIONS[key])
        assert memory["records"][sig]["winner"]==task["fp"]
    f=TRIAL/(tag+".shelf")
    assert digest(read_json(f))==task["fp"]
    lock(TRIAL/tag/"attempt.json",read_one(TRIAL/tag,f,p["cfg"]))

if __name__=="__main__":
    if len(sys.argv)==1:
        prepare()
        execute(TRIAL,Path(__file__).resolve(),validate()[0]["jobs"])
    else:
        run(sys.argv[1])
