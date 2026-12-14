"""Isolated stock interventions, without touching argument text, permissions or production config."""
from pathlib import Path
from copy import deepcopy
from time import perf_counter
from concurrent.futures import ThreadPoolExecutor
from random import Random
from unittest.mock import patch
from contextlib import nullcontext
import secrets,sys,subprocess
from transfer_route import TEST,verified,SD,qs,answer,model_check,discovery_readers
from transfer_failure import ROOT,MODEL,read_json,save,digest,sha,lock,locked,elapsed,OUT as PRIOR
from induce_recheck import score
from feedback_discovery import lines

HOME=ROOT/".local/evidence-utility"
OUT=ROOT/"docs/evidence/evidence-utility"
STUDY=HOME/"ablation"

def ids(stock):
    return {p["source_ref"].rsplit("/",1)[1]:p for p in stock["current"]["proposals"]}

def altered(stock,drop):
    s=deepcopy(stock)
    s["current"]["proposals"]=[v for k,v in ids(s).items() if k not in drop]
    assert len(ids(stock))-len(ids(s))==len(drop)
    return s

def source():
    p=verified()
    s=read_json(TEST/"tail"/"stock.json")
    g=p["groups"]["tail"]
    assert digest(s)==g["shelf"] and s["task"]==g["task"]
    short=read_json(SD/"authors/sd/shelf.json")
    assert s["task"].endswith(short["task"]) and short["lookup"]==s["lookup"]
    target=g["symbol"]
    bg,=[k for k,c in ids(s).items() if c["proposal"]["quote"] in s["task"]]
    assert target!=bg and ids(s)[target]["proposal"]["quote"] not in s["task"]
    placebo=min((k for k in ids(s) if k not in (bg,target)),key=lambda n:abs(len(ids(s)[n]["proposal"]["quote"])-len(ids(s)[bg]["proposal"]["quote"])))
    evidence=read_json(PRIOR/"validation.json")
    assert all(sha(ROOT/k)==v for k,v in read_json(PRIOR/"checksums.json").items())
    oracle=read_json(PRIOR/"sd-vectors.json")
    assert digest(oracle)==evidence["sd_oracle"]["sha"]
    return g["cfg"],s,short["task"],target,bg,placebo,oracle

def prepare():
    cfg,s,q,t,b,n,v=source()
    assert not STUDY.exists()
    STUDY.mkdir(parents=True)
    assignments={}
    for prompt in ("tail","short"):
        for case,drop in dict(all=[],without_background=[b],without_target=[t],without_both=[t,b],placebo=[n]).items():
            shelf=altered(s,drop)
            if prompt=="short":
                shelf["task"]=q
                assert all(x["proposal"]["quote"] not in q for x in ids(s).values())
            group=prompt+"-"+case
            save(STUDY/(group+".shelf"),shelf)
            assignments[group]=dict(drop=drop,prompt=prompt,case=case,shelf=digest(shelf))
    seed=secrets.token_hex(7)
    order=list(assignments)
    Random(seed).shuffle(order)
    plan=dict(model=MODEL,effort="medium",script=sha(Path(__file__)),host=sha(Path(qs.__file__)),backend=sha(Path(discovery_readers.__file__)),
        cfg=cfg,seed=seed,target=t,background=b,placebo=n,stock=digest(s),oracle=digest(v),fn="sd_blocks",
        tasks=dict(tail=s["task"],short=q),order={secrets.token_hex(6):k for k in order+order[::-1]},assignments=assignments,
        measurement="No initial packet. Existing on-demand lookup remains available. Original long task already skips prefetch. Factorially remove the background card, the whole target including macros, both, or an unrelated similar-length card. Cross with presence of pasted background. Grade by execution alone; report missing, refusal, exclusions and references separately. Small exploratory replicates, no deployment.")
    lock(STUDY/"protocol.json",plan)

def check():
    p=locked(STUDY/"protocol.json")
    assert not sys.flags.optimize and p["script"]==sha(Path(__file__)) and p["host"]==sha(Path(qs.__file__)) and p["backend"]==sha(Path(discovery_readers.__file__))
    return p

def read_one(folder,shelf,cfg,method=None):
    (folder/"empty").mkdir(parents=True)
    cfg=dict(cfg,workspace=str(folder/"empty"),kernel=[sys.executable,"-B",str(Path(discovery_readers.__file__).resolve()),"--serve",str(shelf)])
    task=read_json(shelf)["task"]
    with (patch.object(qs,"prefetch_target",method) if method else nullcontext()):
        row=answer(folder,cfg,task,"reader")
    box=folder/"reader"
    thread=model_check(box,"project_knowledge")
    return dict(**row,thread=thread)

def run(tag):
    p=check()
    group=p["order"][tag]
    f=STUDY/(group+".shelf")
    assert digest(read_json(f))==p["assignments"][group]["shelf"]
    folder=STUDY/tag
    r=read_one(folder,f,p["cfg"],(lambda *args:None) if p["assignments"][group]["prompt"]=="short" else None)
    assert not read_json(folder/"reader/context.json")["records"]
    lock(folder/"attempt.json",r)

def execute(study,script,order):
    def spawn(tag):
        with (study/(tag+".log")).open("wb") as log:
            r=subprocess.run([sys.executable,"-B","-X","utf8",str(script),tag],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
        print(tag,r.returncode,flush=True)
        return r.returncode
    t=perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=dict(zip(order,pool.map(spawn,order)))
    lock(study/"status.json",dict(ms=elapsed(t),codes=codes))
    assert not any(codes.values())
if __name__=="__main__":
    if len(sys.argv)==1:
        prepare()
        execute(STUDY,Path(__file__).resolve(),check()["order"])
    else:
        run(sys.argv[1])
