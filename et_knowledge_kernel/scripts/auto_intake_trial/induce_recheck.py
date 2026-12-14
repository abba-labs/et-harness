"""Supplementary bounded Python evaluation. Keep primary labels and all original answers intact."""
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
import ast
import verified_reward_score as primary
from induce_program import OUT, HOME, digest, save, read_json, sha, locked, elapsed, ROOT
from induce_audit import summarize
from induce_blind import verify

value=primary.value
block=primary.block
ensure=primary.ensure

def assign(target,x,env):
    if isinstance(target,ast.Name):
        env[target.id]=x
    else:
        ensure(isinstance(target,ast.Tuple) and type(x) is tuple and len(target.elts)==len(x))
        for key,v in zip(target.elts,x):
            assign(key,v,env)

def sequence(n,env):
    ensure(isinstance(n,ast.Tuple) and 0<len(n.elts)<=8)
    return tuple(operand(v,env) for v in n.elts)

def operand(n,env):
    if isinstance(n,ast.Constant) and type(n.value) is str:
        return n.value
    if isinstance(n,ast.Tuple):
        return sequence(n,env)
    if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id not in env and not n.keywords:
        if n.func.id=="isinstance" and len(n.args)==2:
            ensure(isinstance(n.args[1],ast.Name) and n.args[1].id=="int" and "int" not in env)
            return isinstance(operand(n.args[0],env),int)
        if n.func.id=="all" and len(n.args)==1 and isinstance(n.args[0],ast.GeneratorExp):
            gen=n.args[0]
            ensure(len(gen.generators)==1)
            it=gen.generators[0]
            ensure(not it.ifs and not it.is_async)
            for v in sequence(it.iter,env):
                local=dict(env)
                assign(it.target,v,local)
                if not operand(gen.elt,local):
                    return False
            return True
    return value(n,env)

def statements(body,env):
    for n in body:
        if isinstance(n,ast.For):
            ensure(not n.orelse)
            for v in sequence(n.iter,env):
                assign(n.target,v,env)
                result=statements(n.body,env)
                if result is not None:
                    return result
        else:
            result=block([n],env)
            if result is not None:
                return result
    return None

def score(source,name,grid):
    # Bounded grammar only, no evaluation of arbitrary Python or unbounded iteration.
    if len(source)>20000:
        return dict(label="unscored")
    func=primary.extract(source,name)
    if func and sum(isinstance(n,(ast.For,ast.GeneratorExp)) for n in ast.walk(func))>2:
        return dict(label="unscored")
    with patch.object(primary,"value",operand),patch.object(primary,"block",statements):
        return primary.score(source,name,grid)

def controls():
    samples=["if not all(isinstance(v,int) and v > 0 for v in (x,y)): return 17",
             "for v in (x,y):\n        if not isinstance(v,int) or v<=0: return 17",
             "for k,v in (('x',x),('y',y)):\n        if not isinstance(v,int) or v<=0: return 17"]
    for form in samples:
        src="def f(x,y):\n    "+form+"\n    return x+y"
        assert score(src,"f",[[[1,2],3],[[0,5],17]])["label"]=="pass"
        assert score(src,"f",[[[0,5],5]])["label"]=="wrong"
    assert score("def f(x,y):\n    for i in range(x): return i","f",[[[1,2],0]])["label"]=="unscored"
    return 7

def run():
    p,a=verify()
    oracle=locked(HOME/"oracle.json")
    rows=read_json(OUT/"outcomes.json")
    prior=read_json(OUT/"checksums.json")
    assert all(sha(ROOT/k)==v for k,v in prior.items())
    checks=controls()
    saved={}
    for key,items in rows.items():
        name="sd_blocks" if key=="raw" else "sd_large"
        for r in items:
            t=perf_counter()
            old=r["score"]
            new=score(r["answer"],name,oracle["rows"][key])
            cost=elapsed(t)
            assert old["label"]=="unscored" or new==old
            saved[r["tag"]]=dict(original=old["label"],check=new,ms=cost)
            r["score"]=new
            r["supported"]=new["label"]=="pass" and r["delivery"]["target_seen"] and r["cited"]
    out={k:summarize(v,a["groups"][k]) for k,v in rows.items()}
    data=dict(summary=out,checks=checks,scores=saved,inputs=sha(OUT/"outcomes.json"),oracle=sha(HOME/"oracle.json"))
    save(OUT/"secondary.json",data)
    save(OUT/"history-replay.json",locked(HOME/"history_replay.json"))
    paths=list(OUT.glob("*.json"))+list(Path(__file__).parent.glob("induce_*.py"))
    save(OUT/"checksums.json",{f.relative_to(ROOT).as_posix():sha(f) for f in paths if f.name!="checksums.json"})
    for k,g in out.items():
        print(k,[(s,v["labels"],v["supported"],v["calls"],v["ms"]) for s,v in g.items()])

if __name__=="__main__":
    run()
