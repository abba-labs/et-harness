"""Pair two frozen read-only shelves. Only an independently addressable manual card differs."""
from concurrent.futures import ThreadPoolExecutor
from random import Random
from pathlib import Path
from copy import deepcopy
from statistics import median
from time import perf_counter,perf_counter_ns
import subprocess,sys,secrets,traceback
from manual_choice_plan import AREA,OLD,ROOT,DATA,HAL,save,read_json,sha,digest,elapsed,check,policy
from natural_transfer_run import model_check,mark,answer
import cycle_features as f
import discovery_readers
from manual_handoff import manual_card

BATCH=AREA/"readers"

def original(ip):
    return (OLD if ip=="pwr" else AREA)/"authors"/ip

def excerpt(data,node,book):
    symbol,section,spans=book["spans"][node.split(".")[-1]]
    assert sha(data)==book["sha256"]
    import fitz
    with fitz.open(data) as doc:
        assert book["revision"] in doc[0].get_text()
        lines=[]
        for page,lo,hi in spans:
            text=doc[page-1].get_text()
            assert book["revision"] in text
            part=text.splitlines()[lo-1:hi]
            assert len(part)==hi-lo+1
            lines.extend(t.rstrip() for t in part)
    filename="RM0090-Rev18.pdf"
    key=node+"/manual/"+filename
    suffix="+".join("p%d-L%d-L%d"%tuple(s) for s in spans)
    ref="manual:sha256:"+book["sha256"]+"#"+key+"/"+suffix
    title=book["revision"]+" §"+section+" "+symbol
    pins={key:book["sha256"]}
    c=dict(verification_scope="versioned_manual",knowledge_state="reviewed",version_conflict=False,version=1,
           source_ref=ref,verification=dict(segments=spans,title=title),
           proposal=dict(node=node,id="manual-"+digest(ref)[:22],quote="\n".join(lines),claim=title))
    assert manual_card(c,node,pins)
    assert manual_card(c,node,{key:"0"*64}) is None and manual_card(c,node+"x",pins) is None
    assert manual_card(c,node,{}) is None
    if len(spans)>1:
        broken=deepcopy(c)
        broken["verification"]["segments"]=spans[:-1]
        assert manual_card(broken,node,pins) is None
    return c,pins

def code_shelf(ip,task,table):
    d=original(ip)
    info=read_json(d/"done.json")
    assert info["shelf"]==sha(d/"shelf.json") and info["submission"]==sha(d/"A/submission.json")
    assert info["release"]["removed"] and not (ROOT/".local/r"/info["release"]["id"]).exists()
    cfg=read_json(d/"A.json")
    base={k:cfg[k] for k in ("peripherals","project","source","code_pins")}
    original_stock=read_json(d/"shelf.json")
    shelf,pins=f.bundle(original_stock,task,table,"all_called",{})
    base["code_pins"].update(pins)
    defs={}
    for card in shelf["current"]["proposals"]:
        if card["source_ref"]!=task["ref"]:
            continue
        quote=card["proposal"]["quote"]
        assert digest(quote)==info["stock"][task["ref"]]==task["points"][0]["body_hash"]
        # Include literal arguments as well as called macros, in BOTH arms.
        if ip!="pwr":
            tokens=set(f.TOKEN.findall(f.MASK.sub(" ",quote)))
            extra={k for k in tokens & table.keys() if not table[k]["callable"]}
            for k in f.deps(extra,table):
                row=table[k]
                owner=task["node"]+"/driver/"+row["file"]
                base["code_pins"][owner]=row["sha"]
                ref="code:sha256:"+row["sha"]+"#"+owner+"/"+k
                if any(x["source_ref"]==ref for x in card.get("macro_definitions",[])):
                    continue
                block={k:row[k] for k in ("file","symbol","start","end","quote")}
                card.setdefault("macro_definitions",[]).append(dict(**block,source_ref=ref,build="STM32F407xx, USE_RTOS=0"))
        defs={x["symbol"]:x for x in card.get("macro_definitions",[])}
    flags=dict(intake=task["ref"] in info["stock"],shelf=digest(shelf))
    if ip=="pwr":
        recorded=read_json(ROOT/"docs/evidence/feedback-cycle-holdout/results.json")["study"]["readers"]
        assert {r["shelf"] for r in recorded if "all_called" in r["arms"]}=={flags["shelf"]}
    return shelf,base,list(defs.values()),flags

def seal():
    plan,pre=check()
    assert not any(read_json(AREA/"authors/status.json")["codes"].values())
    old=read_json(OLD/"plan.json")
    tasks=dict(plan["cases"],pwr=old["cases"]["pwr"])
    f.AREA=AREA
    probe=AREA/"probe-one/probe.c"
    probe.parent.mkdir(exist_ok=True)
    probe.write_text("".join('#include "stm32f4xx_hal_'+ip+'.h"\n' for ip in plan["cases"]),encoding="utf8")
    t=perf_counter()
    table=f.headers()
    header_ms=elapsed(t)
    BATCH.mkdir()
    config=dict(protocol=sha(AREA/"protocol.json"),script=sha(Path(__file__)),header_ms=header_ms,
                host=sha(Path(discovery_readers.__file__)),tasks={},subjects={})
    inputs={}
    for ip,task in tasks.items():
        assert sha(Path(task["file"]))==task["sha"]
        cat=table if ip!="pwr" else read_json(OLD/"catalog.json")["definitions"]
        shelf,base,defs,flags=code_shelf(ip,task,cat)
        t=perf_counter()
        card,pins=excerpt(DATA,task["node"],pre["book"])
        manual_ms=elapsed(t)
        base["manual_pins"]=pins
        inputs[ip]=(shelf,base,defs,card)
        config["subjects"][ip]=dict(**flags,manual_ms=manual_ms,manual_ref=card["source_ref"],
                    excerpt_sha=digest(card["proposal"]["quote"]),func=task["ref"],author=sha(original(ip)/"done.json"))
    for i,(key,job) in enumerate(pre["jobs"].items()):
        ip=job["ip"]
        stock,base,defs,card=inputs[ip]
        d=BATCH/key
        (d/"empty").mkdir(parents=True)
        (d/(key+".txt")).write_text(job["q"],encoding="utf8")
        save(d/"rubric.json",{key:job["goals"]})
        cfg=deepcopy(stock)
        cfg["task"]=job["q"]
        assert stock["task"]==job["q"] or key.endswith("_sw")
        t=perf_counter()
        arms=policy.choose(pre["training"],job["q"],defs)
        first_ms=elapsed(t)
        assert not policy.choose({"experiences":[]},job["q"],defs)["history"]
        times=[]
        for _ in range(101):
            tic=perf_counter_ns()
            assert policy.choose(pre["training"],job["q"],defs)==arms
            times.append(perf_counter_ns()-tic)
        order=[True,False]
        Random(391+i).shuffle(order)
        orders={}
        for provide in order+order[::-1]:
            tag=secrets.token_hex(8)
            variant=deepcopy(cfg)
            if provide:
                variant["current"]["proposals"].append(card)
            save(d/(tag+".shelf"),variant)
            orders[tag]=dict(with_manual=provide,digest=digest(variant))
        config["tasks"][key]=dict(order=orders,predicted=arms,base=base,first_ms=first_ms,
                                 median_us=median(times)/1000,observed=sorted(x["symbol"] for x in defs))
    save(BATCH/"assignment.json",config)
    (BATCH/"assignment.sha256").write_text(sha(BATCH/"assignment.json"))
    print("pinned",sha(BATCH/"assignment.json"),[(k,r["predicted"]) for k,r in config["tasks"].items()],flush=True)

def verify():
    plan,pre=check()
    path=BATCH/"assignment.json"
    assert sha(path)==(BATCH/"assignment.sha256").read_text()
    a=read_json(path)
    assert a["script"]==sha(Path(__file__)) and a["host"]==sha(Path(discovery_readers.__file__))
    assert a["protocol"]==sha(AREA/"protocol.json")
    return plan,pre,a

def worker(key):
    plan,pre,assignment=verify()
    task=pre["jobs"][key]
    path=BATCH/key
    group=assignment["tasks"][key]
    answers={}
    grades={}
    t=perf_counter()
    for seq,(tag,test) in enumerate(group["order"].items()):
        shelf=path/(tag+".shelf")
        assert digest(read_json(shelf))==test["digest"]
        cfg=dict(group["base"],workspace=str(path/"empty"),
                 kernel=[sys.executable,"-B",str(Path(discovery_readers.__file__).resolve()),"--serve",str(shelf)])
        r=answer(path,cfg,task["q"],tag)
        answers[tag]=dict(arm="masked",order=seq,thread=model_check(path/tag,"project_knowledge"),**r)
        assert digest(read_json(shelf))==test["digest"]
        save(path/"answers.json",answers)
    (path/"grading/empty").mkdir(parents=True)
    for tag in sorted(answers):
        grades[tag]=mark(path,key,tag)
        save(path/"grades.json",grades)
    verify()
    save(path/"done.json",dict(ms=elapsed(t),answers=sha(path/"answers.json"),grades=sha(path/"grades.json")))

def run():
    seal()
    t=perf_counter()
    def launch(k):
        with (BATCH/k/"worker.log").open("wb") as file:
            ret=subprocess.run([sys.executable,"-B","-X","utf8",__file__,k],cwd=ROOT,stdout=file,stderr=subprocess.STDOUT)
        print(k,ret.returncode,flush=True)
        return ret.returncode
    keys=list(verify()[2]["tasks"])
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=dict(zip(keys,pool.map(launch,keys)))
    save(BATCH/"status.json",dict(codes=codes,ms=elapsed(t)))
    assert not any(codes.values())

if __name__=="__main__":
    if sys.argv[1:]==["--run"]:
        run()
    else:
        worker(sys.argv[1])
