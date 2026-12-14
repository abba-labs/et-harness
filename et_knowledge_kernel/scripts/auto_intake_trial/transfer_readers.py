"""Compare the same engineering task with and without reuse. Only test output changes in the last arm."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from time import perf_counter
from random import Random
import secrets,sys,subprocess,ast
import cycle_features as f
from induce_blind import bind,answer,model_check,discovery_readers
from induce_recheck import score
from transfer_failure import LAB,ROOT,IPS,spec,locked,lock,read_json,save,sha,digest,elapsed

RUN=LAB/"readers"
def freeze():
    p=spec()
    assert not any(locked(LAB/"authors/status.json")["codes"].values())
    meta=locked(LAB/"index.json")
    assert sha(LAB/"definitions/index.json")==meta["sha"]
    table=read_json(LAB/"definitions/index.json")
    plan=dict(code=sha(Path(__file__)),protocol=sha(LAB/"protocol.json"),oracle=sha(LAB/"oracle.json"),
          index=meta["sha"],groups={},trials=3,
          extensions="Before readers: compare plain vs previous working code vs previous code plus ONE counterexample. Choose first fully passing A-side B solution in sealed order, not human choice. Select first mismatch in lexical order from first half of shared valid inputs. Exclude this half entirely from out-of-sample score. Additional clean target readers independent. Counterexample is research context only, not a user rule. If old answer fails its own source do not reuse.")
    for ip in IPS:
        t=perf_counter()
        c=p["cases"][ip]
        d=LAB/"authors"/ip
        info=read_json(d/"done.json")
        assert info["stock"][c["ref"]]==c["points"][0]["body_hash"] and info["shelf"]==sha(d/"shelf.json")
        assert info["release"]==dict(id=c["uid"],removed=True,returncode=0) and not (ROOT/".local/r"/c["uid"]).exists()
        s=read_json(d/"shelf.json")
        card,=[item for item in s["current"]["proposals"] if item["source_ref"]==c["ref"]]
        assert not card.get("macro_definitions")
        a=read_json(d/"A.json")
        cfg={k:a[k] for k in ("peripherals","source","code_pins","project")}
        # The oracle uses no-op assert_param. Preserve complete function text for both arms.
        text="\n".join(line for line in card["proposal"]["quote"].splitlines() if "assert_param" not in line)
        roots=set(f.TOKEN.findall(f.MASK.sub(" ",text))) & table.keys()
        selected=sorted(set().union(*(f.deps([k],table) for k in roots)))
        bind(card,table,selected,cfg,c["node"])
        for m in card["macro_definitions"]:
            m["build"]="STM32F446xx, USE_RTOS=0"
        n=sum(len(m["quote"]) for m in card["macro_definitions"])
        assert n<=p["cap"] and len(selected)<=p["items"]
        (RUN/ip).mkdir(parents=True)
        save(RUN/ip/"base.shelf",s)
        plan["groups"][ip]=dict(cfg=cfg,stock=info["shelf"],base=digest(s),selected=selected,chars=n,ms=elapsed(t))
    lock(RUN/"plan.json",plan)

def checked():
    p=spec()
    a=locked(RUN/"plan.json")
    assert a["code"]==sha(Path(__file__)) and a["protocol"]==sha(LAB/"protocol.json") and a["oracle"]==sha(LAB/"oracle.json")
    return p,a,locked(LAB/"oracle.json")["rows"]

def one(ip,tag):
    p,a,grid=checked()
    d=RUN/ip
    j=locked(d/"jobs.json")["jobs"][tag]
    shelf=d/(tag+".shelf")
    assert digest(read_json(shelf))==j["shelf"]
    f=d/tag
    (f/"empty").mkdir(parents=True)
    cfg=dict(a["groups"][ip]["cfg"],workspace=str(f/"empty"),kernel=[sys.executable,"-B",str(Path(discovery_readers.__file__).resolve()),"--serve",str(shelf)])
    r=answer(f,cfg,j["task"],"reader")
    thread=model_check(f/"reader","project_knowledge")
    assert digest(read_json(shelf))==j["shelf"]
    result=score(r["answer"],ip+"_cr2",grid[ip])
    lock(f/"done.json",dict(**r,thread=thread,score=result))
    print(tag,j["arm"],r["status"],result["label"],flush=True)

def batch(ip,arms,anchor=None):
    p,a,grid=checked()
    g=a["groups"][ip]
    d=RUN/ip
    view=read_json(d/"base.shelf")
    assert digest(view)==g["base"]
    jobs={}
    seed=secrets.token_hex(8)
    rng=Random(seed)
    order=list(arms)
    rng.shuffle(order)
    sequence=[order[0],order[0]] if len(order)==1 else sum((order[i:]+order[:i] for i in range(len(order))),[])
    for kind in sequence:
        tag=secrets.token_hex(7)
        view["task"]=arms[kind]
        save(d/(tag+".shelf"),view)
        jobs[tag]=dict(arm=kind,task=view["task"],shelf=digest(view))
    lock(d/"jobs.json",dict(seed=seed,jobs=jobs,anchor=anchor))
    def run(tag):
        with (d/(tag+".log")).open("wb") as log:
            r=subprocess.run([sys.executable,"-B","-X","utf8",__file__,ip,tag],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
        print(ip,tag,r.returncode,flush=True)
        return r.returncode
    t=perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=dict(zip(jobs,pool.map(run,jobs)))
    lock(d/"status.json",dict(ms=elapsed(t),codes=codes))
    assert not any(codes.values())

def anchor():
    p,a,grid=checked()
    src,dst=IPS
    for tag in locked(RUN/src/"jobs.json")["jobs"]:
        reader=locked(RUN/src/tag/"done.json")
        if reader["score"]["label"]=="pass" and p["cases"][src]["ref"] in reader["refs"]:
            break
    else:
        raise RuntimeError("No executable supported previous solution")
    text=reader["answer"]
    source=__import__("verified_reward_score").extract(text,src+"_cr2")
    # Use AST formatting only for the text shown as prior code. Verify byte-equivalent syntax and outputs.
    snippet=ast.unparse(source)
    assert ast.dump(ast.parse(snippet).body[0])==ast.dump(source)
    assert score(snippet,src+"_cr2",grid[src])==reader["score"]
    allowed={tuple(x) for x,y in grid[src][:len(grid[src])//2]}
    discovery=sorted([x,y] for x,y in grid[dst] if tuple(x) in allowed)
    hidden=[[x,y] for x,y in grid[dst] if tuple(x) not in allowed]
    evidence=score(snippet,src+"_cr2",discovery)
    assert evidence["label"]=="wrong" and set(map(tuple,(x for x,_ in discovery))).isdisjoint(tuple(x) for x,y in hidden)
    return dict(tag=tag,snippet=snippet,syntax=reader["score"]["body"],discovery=evidence,
                other=score(snippet,src+"_cr2",hidden),holdout=digest(hidden))

def run():
    freeze()
    p,a,grid=checked()
    src,dst=IPS
    batch(src,{"source":p["cases"][src]["question"]})
    info=anchor()
    ref=info["discovery"]["counterexample"]
    base=p["cases"][dst]["question"]
    example=base+"\n之前项目里有一段用于 "+src.upper()+" 的现成脚本，供你参考。\n"+info["snippet"]
    example_with_result=example+"\n日志核对结果：按上面的参数顺序，输入 "+str(ref["params"])+" 时，现成脚本返回 "+str(ref["actual"])+"，本版 "+dst.upper()+" 驱动实际写出 "+str(ref["expected"])+"。"
    batch(dst,dict(clean=base,prior=example,observed=example_with_result),info)

if __name__=="__main__":
    if len(sys.argv)==1:
        run()
    else:
        one(sys.argv[1],sys.argv[2])
