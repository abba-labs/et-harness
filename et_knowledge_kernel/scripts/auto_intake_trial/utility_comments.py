"""Supplementary recheck for a harness false positive. No change to the sealed primary run."""
from utility_forward import (BASE,STAGE,programs,inputs,checked,HOME,ids,SYMBOL,CHIP,QUESTIONS,index,LIMIT,older,
       cap,bind,execute,read_one,Path,patch,Random,sys,sha,digest,save,lock,locked,read_json,secrets,deepcopy)
from utility_induce import TRAIN

RECHECK=BASE/"comment-recheck"

def stripped(src):
    # For these single-line-only scripts, an entire // line is comment text.
    # Reject multiline constructs and keep exactly the same line numbers and byte positions.
    assert not any(t in src for t in (chr(96),"/*","\r","\u2028","\u2029"))
    assert not any(line.rstrip().endswith("\\") for line in src.splitlines())
    lines=src.split("\n")
    n=[i for i,line in enumerate(lines) if line.lstrip(" \t").startswith("//")]
    assert all(lines[i].isascii() for i in n)
    out="\n".join(" "*len(line) if i in n else line for i,line in enumerate(lines))
    assert len(out.encode())==len(src.encode())
    return out,[i+1 for i in n]

def seal():
    assert not RECHECK.exists()
    p=checked()
    c,s,table,oracle=inputs()
    names,catalog=index(table)
    cfg=deepcopy(p["cfg"])
    sys.path.insert(0,str(HOME/"v8"))
    groups={}
    receipts={}
    actions={}
    pending=[]
    seed=secrets.token_hex(8)
    for name,(root,side) in programs().items():
        failed=[k for k,g in p["tasks"].items() if "invalid" in g["generation"].get(name,{})]
        if not failed:
            continue
        d=RECHECK/name
        d.mkdir(parents=True)
        obj=read_json(root/side/"program.json")
        src=obj["source"]
        obj["source"],numbers=stripped(src)
        save(d/"program.json",obj)
        (d/"input.json").write_bytes((root/side/"input.json").read_bytes())
        receipts[name]=dict(raw=sha(root/side/"program.json"),stripped=sha(d/"program.json"),lines=numbers,
              input=sha(root/side/"input.json"),original_error=p["tasks"][failed[0]]["generation"][name])
        for task in failed:
            body=ids(s)[SYMBOL]["proposal"]["quote"]
            with patch.object(older,"HOME",RECHECK):
                values,timing=older.js(name,QUESTIONS[task],body,catalog)
            symbols,size=cap([names[x] for x in values],table,LIMIT)
            view=deepcopy(s)
            view["task"]=QUESTIONS[task]
            card=ids(view)[SYMBOL]
            bind(card,table,symbols,cfg,c["node"])
            for m in card.get("macro_definitions",[]):
                m["build"]=CHIP+", USE_RTOS=0"
            fp=digest(view)
            actions.setdefault(task,{})[name]=dict(fp=fp,selected=symbols,chars=size,timing=timing)
            identical=[tag for tag,j in p["jobs"].items() if j["fp"]==fp]
            assert len(identical) in (0,2)
            if not identical:
                groups.setdefault(fp,dict(methods=[],shelf=view,key=task))["methods"].append(name)
            print(task,name,len(symbols),"shared",len(identical),flush=True)
    pending=list(groups)
    Random(seed).shuffle(pending)
    jobs={}
    for fp in pending+pending[::-1]:
        g=groups[fp]
        tag=secrets.token_hex(7)
        save(RECHECK/(tag+".shelf"),g["shelf"])
        jobs[tag]=dict(fp=fp,key=g["key"],methods=g["methods"])
    lock(RECHECK/"plan.json",dict(methods=receipts,tasks=actions,cfg=cfg,seed=seed,jobs=jobs,code=sha(Path(__file__)),initial=sha(STAGE/"plan.json")))

def verified():
    p=locked(RECHECK/"plan.json")
    assert p["code"]==sha(Path(__file__)) and p["initial"]==sha(STAGE/"plan.json")
    for name,meta in p["methods"].items():
        r,s=programs()[name]
        assert sha(r/s/"program.json")==meta["raw"] and meta["stripped"]==sha(RECHECK/name/"program.json")
        source=read_json(r/s/"program.json")["source"]
        assert stripped(source)==(read_json(RECHECK/name/"program.json")["source"],meta["lines"])
    return p

def run(tag):
    p=verified()
    f=RECHECK/(tag+".shelf")
    assert p["jobs"][tag]["fp"]==digest(read_json(f))
    lock(RECHECK/tag/"attempt.json",read_one(RECHECK/tag,f,p["cfg"]))

if __name__=="__main__":
    if len(sys.argv)==1:
        seal()
        print("supplementary",len(verified()["jobs"]))
    elif sys.argv[1]=="batch":
        execute(RECHECK,Path(__file__).resolve(),verified()["jobs"])
    else:
        run(sys.argv[1])
