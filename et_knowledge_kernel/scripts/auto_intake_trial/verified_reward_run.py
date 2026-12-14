"""Blinded paired reads on the unchanged stock and two deterministic enrichment baselines."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import sys, subprocess, secrets, re
from time import perf_counter

import cycle_features as features
import discovery_readers, truth_shift_run
from natural_transfer_run import answer, model_check, elapsed
from verified_reward_plan import HOME, ROOT, sha, save, read_json, digest, spec
import verified_oracle

PAIR=HOME/"pairs"

def write_symbols(body,question,table):
    """Experiment on a single C statement with an explicitly named register; refuse ambiguity."""
    names=set(re.findall(r"\b[A-Z][A-Z0-9_]*\b",question,flags=re.ASCII))
    matches={}
    for stmt in features.MASK.sub(" ",body).split(";"):
        for line in stmt.splitlines():
            dest=re.search(r"->(\w+)\s*(?:=(?!=)|,)",line)
            if not dest or dest[1] not in names:
                continue
            if ","==dest[0][-1] and "MODIFY_REG(" not in line:
                continue
            matches.setdefault(dest[1],set()).update(set(features.TOKEN.findall(line)) & table.keys())
    if len(matches)!=1:
        return []
    return sorted({x for k in next(iter(matches.values())) for x in features.deps([k],table)})

def lock(path,obj):
    assert not path.exists()
    save(path,obj)
    path.with_suffix(".sha256").write_text(sha(path))

def locked(path):
    assert sha(path)==path.with_suffix(".sha256").read_text()
    return read_json(path)

def seal():
    p=spec()
    assert not any(read_json(HOME/"authors/status.json")["codes"].values())
    features.AREA=truth_shift_run.HOME=HOME
    begin=perf_counter()
    table=features.headers()
    a=dict(plan=sha(HOME/"plan.json"),runner=sha(Path(__file__)),oracle=sha(HOME/"oracle.json"),
           probe=sha(Path(verified_oracle.__file__)),server=sha(Path(discovery_readers.__file__)),
           headers_ms=elapsed(begin),groups={})
    PAIR.mkdir()
    for i,(ip,c) in enumerate(p["cases"].items()):
        folder=PAIR/ip
        (folder/"empty").mkdir(parents=True)
        base=HOME/"authors"/ip
        stock=read_json(base/"shelf.json")
        assert len(stock["current"]["proposals"])==1 and stock["task"]==c["question"]
        t=perf_counter()
        full,cfg=truth_shift_run.code(p,ip,table)
        full_ms=elapsed(t)
        t=perf_counter()
        lean=deepcopy(full)
        card=lean["current"]["proposals"][0]
        symbols=write_symbols(card["proposal"]["quote"],c["question"],table)
        card["macro_definitions"]=[m for m in card["macro_definitions"] if m["symbol"] in symbols]
        assert sorted(m["symbol"] for m in card["macro_definitions"])==symbols and symbols
        lean_ms=elapsed(t)
        views={"stock":stock,"write":lean,"full":full}
        budget={}
        for name,v in views.items():
            check=deepcopy(v)
            defs=check["current"]["proposals"][0].pop("macro_definitions",[])
            assert stock==check
            budget[name]=dict(symbols=[m["symbol"] for m in defs],characters=sum(len(m["quote"]) for m in defs),
                              shelf=digest(v))
        assert len(set(r["shelf"] for r in budget.values()))==3
        order=p["options"][i%3:]+p["options"][:i%3]
        variants={}
        for side in order+order[::-1]:
            tag=secrets.token_hex(7)
            save(folder/(tag+".shelf"),views[side])
            variants[tag]=side
        a["groups"][ip]=dict(config=cfg,budget=budget,variants=variants,stock=sha(base/"shelf.json"),
                             full_ms=full_ms,filter_ms=lean_ms)
        print(ip,{side:(len(v["symbols"]),v["characters"]) for side,v in budget.items()},flush=True)
    lock(PAIR/"assignment.json",a)

def verify():
    p=spec()
    a=locked(PAIR/"assignment.json")
    assert a["plan"]==sha(HOME/"plan.json") and a["runner"]==sha(Path(__file__))
    assert a["oracle"]==sha(HOME/"oracle.json") and a["probe"]==sha(Path(verified_oracle.__file__))
    assert a["server"]==sha(Path(discovery_readers.__file__))
    return p,a

def work(ip):
    p,a=verify()
    if ip in p["holdout"]:
        decision=locked(HOME/"selection.json")
        assert decision["assignment"]==sha(PAIR/"assignment.json")
        assert decision["scorer"]==sha(Path(__file__).with_name("verified_reward_score.py"))
    g=a["groups"][ip]
    d=PAIR/ip
    rows={}
    start=perf_counter()
    for tag,side in g["variants"].items():
        shelf=d/(tag+".shelf")
        assert digest(read_json(shelf))==g["budget"][side]["shelf"]
        cfg=dict(g["config"],workspace=str(d/"empty"),
                 kernel=[sys.executable,"-B",str(Path(discovery_readers.__file__).resolve()),"--serve",str(shelf)])
        r=answer(d,cfg,p["cases"][ip]["question"],tag)
        assert digest(read_json(shelf))==g["budget"][side]["shelf"]
        rows[tag]=dict(thread=model_check(d/tag,"project_knowledge"),**r)
        save(d/"answers.json",rows)
    lock(d/"done.json",dict(ms=elapsed(start),answers=sha(d/"answers.json")))

def run(part):
    p,_=verify()
    def spawn(ip):
        with (PAIR/ip/"worker.log").open("wb") as f:
            result=subprocess.run([sys.executable,"-B","-X","utf8",__file__,ip],cwd=ROOT,stdout=f,stderr=subprocess.STDOUT)
        print(ip,result.returncode,flush=True)
        return result.returncode
    start=perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=dict(zip(p[part],pool.map(spawn,p[part])))
    save(PAIR/(part+".json"),dict(ms=elapsed(start),codes=codes))
    assert not any(codes.values())

if __name__=="__main__":
    part=sys.argv[1]
    if part=="--seal":
        seal()
    elif part in ("train","holdout"):
        run(part)
    else:
        work(part)
