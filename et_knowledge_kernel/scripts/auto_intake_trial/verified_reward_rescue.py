"""Offline replication of a size-induced failed delivery, without changing the project plugin."""
from pathlib import Path
from contextlib import contextmanager
from unittest.mock import patch
import re, sys, json
from time import perf_counter
from verified_reward_run import (HOME, PAIR, ROOT, verify, locked, lock, save, read_json, sha, digest, elapsed,
                                 answer, model_check, discovery_readers, secrets)
from verified_reward_score import evaluate, summary, audit, select
from feedback_discovery import lines
import project_plugin, query_session

EXP=HOME/"fallback"
original=project_plugin.relevant

def stable(rows,a):
    return select({ip:[{k:v for k,v in row.items() if k!="score_ms"} for row in batch]
                   for ip,batch in rows.items()},a)

def reserve(rows,task,count,budget):
    selected=original(rows,task,count,budget)
    if selected or count<=0 or len(rows)!=1 or budget!=4000:
        return selected
    key,row=rows[0]
    ref=row.get("ref","")
    if not (ref.startswith("code:sha256:") and row.get("code_span") and
            4000<len(key)+len(row["text"])<=6000 and
            len(json.dumps(row,ensure_ascii=False).encode("utf8"))<=65536):
        return selected
    symbol=ref.rsplit("/",1)[-1]
    if symbol in re.findall(r"[A-Za-z_][A-Za-z0-9_]*",task):
        return {key:row}
    return selected

@contextmanager
def isolated():
    # The query host and its separate read-only search process must see the same experiment.
    with patch.object(query_session,"__file__",str(EXP/"query_session.py")),patch.object(project_plugin,"relevant",reserve):
        yield

def setup():
    p,a=verify()
    old=locked(HOME/"selection.json")
    data=evaluate("train")
    assert dict(stable(data,a),training=old["training"])==old and old["blocked"]
    samples=[]
    for ip in old["blocked"]:
        rows=data[ip]
        assert all(r["delivery"]["empty"]==r["delivery"]["calls"]>0 for r in rows)
        for r in rows:
            for e in lines(PAIR/ip/r["tag"]/"search.jsonl"):
                assert not e["records"] and e["source_scope"]["current_cards_returned"]==1
                samples.append(digest(e))
    EXP.mkdir()
    stub=EXP/"query_search_tool.py"
    stub.write_text("import sys\nfrom pathlib import Path\nsys.path.pop(0)\nsys.path.insert(0,"+repr(str(Path(__file__).parent))+")\n"
                    "from verified_reward_rescue import isolated\nfrom query_search_tool import serve\n"
                    "with isolated(): serve(Path(sys.argv[1]).resolve())\n",encoding="utf8")
    lock(EXP/"design.json",dict(code=sha(Path(__file__)),stub=sha(stub),first=sha(HOME/"selection.json"),
                               empty_searches=len(samples),traces=digest(samples),
                               change="Empty result, only one verified code card, exact symbol, 4001..6000, <=64 KiB JSON. No default change. Reuse unaffected tasks. Learn again on the same two training functions, freeze before holdout. Compare all three methods even if the selector abstains."))

def validate():
    obj=locked(EXP/"design.json")
    assert sha(Path(__file__))==obj["code"] and sha(EXP/"query_search_tool.py")==obj["stub"]
    assert sha(HOME/"selection.json")==obj["first"]
    return verify()

def collect(ip):
    p,a=validate()
    if ip in p["holdout"]:
        assert locked(EXP/"selection.json")["training"]
    base=PAIR/ip
    g=a["groups"][ip]
    d=EXP/ip
    (d/"empty").mkdir(parents=True)
    tags={secrets.token_hex(7):tag for tag in g["variants"]}
    lock(d/"variants.json",tags)
    rows={}
    t=perf_counter()
    for tag,old in tags.items():
        side=g["variants"][old]
        shelf=d/(tag+".shelf")
        shelf.write_bytes((base/(old+".shelf")).read_bytes())
        assert digest(read_json(shelf))==g["budget"][side]["shelf"]
        cfg=dict(g["config"],workspace=str(d/"empty"),
                 kernel=[sys.executable,"-B",str(Path(discovery_readers.__file__).resolve()),"--serve",str(shelf)])
        with isolated():
            r=answer(d,cfg,p["cases"][ip]["question"],tag)
        rows[tag]=dict(thread=model_check(d/tag,"project_knowledge"),**r)
        save(d/"answers.json",rows)
    lock(d/"done.json",dict(ms=elapsed(t),answers=sha(d/"answers.json")))

def replay(part):
    p,a=validate()
    rows=evaluate(part)
    for ip in p[part]:
        d=EXP/ip
        if not d.exists():
            continue
        g=a["groups"][ip]
        mapping=locked(d/"variants.json")
        assert list(mapping.values())==list(g["variants"])
        variants={tag:g["variants"][old] for tag,old in mapping.items()}
        rows[ip]=audit(ip,d,dict(g,variants=variants),p,read_json(HOME/"oracle.json"))
    return rows

def train():
    setup()
    for ip in locked(HOME/"selection.json")["blocked"]:
        collect(ip)
    rows=replay("train")
    selection=stable(rows,validate()[1])
    lock(EXP/"selection.json",selection)
    print(summary(rows),selection,flush=True)

def holdout():
    p,a=validate()
    assert stable(replay("train"),a)==locked(EXP/"selection.json")
    # Only repeat if the original cannot transport this record irrespective of B.
    for ip in p["holdout"]:
        card,=read_json(HOME/"authors"/ip/"shelf.json")["current"]["proposals"]
        c=card["proposal"]
        size=len(c["id"])+len(c["claim"])+1+len("\n".join(s.strip() for s in c["quote"].splitlines() if s.strip()))
        if 4000<size<=6000:
            collect(ip)
    print(summary(replay("holdout")))

if __name__=="__main__":
    {"train":train,"holdout":holdout}[sys.argv[1]]()
