"""Run blinded real knowledge-only sessions. The paired shelves differ by one manual record."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random
from time import perf_counter,perf_counter_ns
from copy import deepcopy
import secrets,sys,subprocess
import cycle_features as features
import discovery_readers
from natural_transfer_run import model_check,answer,elapsed
from manual_choice_run import excerpt,manual_card
from truth_shift_plan import HOME,ROOT,DATA,OUT,spec,save,read_json,sha,digest,choose
from cycle_audit import verify_source

TRIAL=HOME/"pairs"
def page(plan,key):
    ip,q,points,symbol,section,spans=plan["questions"][key]
    node=plan["cases"][ip]["node"]
    return excerpt(DATA,node,dict(plan["book"],spans={ip:[symbol,section,spans]}))

def code(plan,ip,table):
    base=HOME/"authors"/ip
    task=plan["cases"][ip]
    done=read_json(base/"done.json")
    assert sha(base/"shelf.json")==done["shelf"] and sha(base/"A/submission.json")==done["submission"]
    assert done["stock"][task["ref"]]==task["points"][0]["body_hash"]
    assert done["release"]==dict(id=task["uid"],removed=True,returncode=0)
    assert not (ROOT/".local/r"/task["uid"]).exists()
    shelf=read_json(base/"shelf.json")
    card,=[c for c in shelf["current"]["proposals"] if c["source_ref"]==task["ref"]]
    shelf["current"]["proposals"]=[card]
    cfg=read_json(base/"A.json")
    basecfg={k:cfg[k] for k in ("peripherals","project","source","code_pins")}
    assert not card.get("macro_definitions")
    direct=set(features.TOKEN.findall(features.MASK.sub(" ",card["proposal"]["quote"]))) & table.keys()
    # Apply the existing per-macro bound to each root independently; no extra source in either arm.
    symbols=sorted(set().union(*(features.deps([k],table) for k in sorted(direct))))
    defs={k:table[k] for k in symbols}
    verify_source(defs)
    for k,m in defs.items():
        owner=task["node"]+"/driver/"+m["file"]
        basecfg["code_pins"][owner]=m["sha"]
        row={field:m[field] for field in ("file","symbol","quote","start","end")}
        row.update(source_ref="code:sha256:"+m["sha"]+"#"+owner+"/"+k,build="STM32F407xx, USE_RTOS=0")
        card.setdefault("macro_definitions",[]).append(row)
    return shelf,basecfg

def seal():
    plan=spec()
    assert not any(read_json(HOME/"authors/status.json")["codes"].values())
    features.AREA=HOME
    probe=HOME/"probe-one/probe.c"
    probe.parent.mkdir(exist_ok=True)
    probe.write_text("".join('#include "stm32f4xx_hal_'+ip+'.h"\n' for ip in plan['cases']),encoding="utf8")
    t=perf_counter()
    table=features.headers()
    views={ip:code(plan,ip,table) for ip in plan["cases"]}
    result=dict(code=sha(Path(__file__)),server=sha(Path(discovery_readers.__file__)),protocol=sha(HOME/"plan.json"),
                header_ms=elapsed(t),probe=sha(probe),groups={})
    TRIAL.mkdir()
    for i,(key,(ip,q,*_)) in enumerate(plan["questions"].items()):
        d=TRIAL/key
        (d/"empty").mkdir(parents=True)
        base,cfg=deepcopy(views[ip])
        base["task"]=q
        t=perf_counter()
        card,pins=page(plan,key)
        ms=elapsed(t)
        cfg["manual_pins"]=pins
        text=base["current"]["proposals"][0]
        t=perf_counter_ns()
        gate=choose(plan["feedback"],text["macro_definitions"])
        micros=(perf_counter_ns()-t)/1000
        assert choose({"learned":[]},text["macro_definitions"])["adaptive"]==gate["old"]
        variants={}
        sides=[True,False] if i%2 else [False,True]
        for flag in sides+sides[::-1]:
            tag=secrets.token_hex(8)
            with_page=deepcopy(base)
            if flag:
                with_page["current"]["proposals"].append(card)
            save(d/(tag+".shelf"),with_page)
            variants[tag]=dict(manual=flag,shelf=digest(with_page))
        result["groups"][key]=dict(config=cfg,gate=gate,variants=variants,code_card=digest(text),excerpt=digest(card),
              page_ms=ms,route_us=micros,count=len(text["macro_definitions"]),ref=card["source_ref"])
    save(TRIAL/"assignment.json",result)
    (TRIAL/"assignment.sha256").write_text(sha(TRIAL/"assignment.json"))
    print("sealed",sha(TRIAL/"assignment.json"),[(k,v["gate"]) for k,v in result["groups"].items()],flush=True)

def verify():
    p=spec()
    assert sha(TRIAL/"assignment.json")== (TRIAL/"assignment.sha256").read_text()
    a=read_json(TRIAL/"assignment.json")
    assert a["protocol"]==sha(HOME/"plan.json") and sha(Path(__file__))==a["code"]
    assert sha(Path(discovery_readers.__file__))==a["server"]
    return p,a

def work(key):
    p,a=verify()
    if key in p["holdout"]:
        path=HOME/"selection.json"
        assert sha(path)==(HOME/"selection.sha256").read_text()
    g=a["groups"][key]
    d=TRIAL/key
    reads={}
    t=perf_counter()
    for index,(tag,job) in enumerate(g["variants"].items()):
        shelf=d/(tag+".shelf")
        assert digest(read_json(shelf))==job["shelf"]
        cfg=dict(g["config"],workspace=str(d/"empty"),kernel=[sys.executable,"-B",str(Path(discovery_readers.__file__).resolve()),"--serve",str(shelf)])
        r=answer(d,cfg,p["questions"][key][1],tag)
        assert digest(read_json(shelf))==job["shelf"]
        reads[tag]=dict(thread=model_check(d/tag,"project_knowledge"),order=index,**r)
        save(d/"answers.json",reads)
    save(d/"done.json",dict(ms=elapsed(t),answers=sha(d/"answers.json")))

def run(part):
    if part=="initial":
        seal()
    plan,_=verify()
    start=perf_counter()
    def launch(key):
        with (TRIAL/key/"worker.log").open("wb") as log:
            result=subprocess.run([sys.executable,"-B","-X","utf8",__file__,key],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
        print(key,result.returncode,flush=True)
        return result.returncode
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=dict(zip(plan[part],pool.map(launch,plan[part])))
    save(TRIAL/(part+".json"),dict(ms=elapsed(start),codes=codes))
    assert not any(codes.values())
if __name__=="__main__":
    name=sys.argv[1]
    if name in ("initial","holdout"):
        run(name)
    else:
        work(name)
