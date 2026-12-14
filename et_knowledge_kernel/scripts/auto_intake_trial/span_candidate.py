"""Offline function locator experiment. No registration, policy publication or model access."""
from collections import Counter
from pathlib import Path
import re

from citation_induction import parts
from code_sources import IDENT, MASK, read_json, function_evidence_refs
from feedback_discovery import covered
from project_files import file_evidence_refs


def ordinary(scope):
    return not any(scope.get(k) for k in ("declaration_lookup","references_only","fact_mark_trial","marked"))


def abbreviations(symbol):
    words=symbol.split("_")
    for count in range(1,len(words)):
        for take,seq in (("left",words[:count]),("right",words[-count:])):
            if all(seq):
                yield (take,count),"_".join(seq)


def induce(samples):
    """Keep a transform only if a historical miss identifies one unambiguous program."""
    support={}
    for ref,answer,names in samples:
        keys=set(re.findall(IDENT,answer))
        symbol=parts(ref)["symbol"]
        if symbol in keys:
            continue
        matches=[program for program,key in abbreviations(symbol) if key in keys and
                 sum(shorten(n,dict(side=program[0],count=program[1]))==key for n in names)==1]
        if len(matches)==1:
            support.setdefault(matches[0],set()).add(ref)
    return [dict(side=p[0],count=p[1],support=len(refs)) for p,refs in sorted(support.items())]


def train(old,leads):
    samples=[]
    for item in leads:
        if item["kind"]!="function" or item["match"]!="cited_span":
            continue
        ref=item["ref"]
        ident=parts(ref)
        folder=old/"blind"/ident["node"].split(".")[-1]
        cfg=read_json(folder/"learned.json")
        a=read_json(folder/"learned/result.json")
        submitted=read_json(folder/"learned/submission.json")
        if not ordinary(a["intake_scope"]) or cfg["project"]!=item["node"]:
            continue
        reads=a["file_reads"]
        proof=function_evidence_refs(cfg,[item["node"]],[ref],reads,{})
        if ref not in proof:
            continue
        span,=proof[ref]
        ranges=file_evidence_refs(submitted["evidence"],reads,{})
        same=[r for group in ranges.values() for r in group if r["path"]==span["path"]]
        if covered(ident["sha"],span["start"],span["end"],same):
            names=[n for owner,pin in cfg["code_pins"].items() if owner.partition("/")[0]==item["node"]
                   for n in read_json(Path(cfg["code_catalog"])/pin/(owner+".json"))["functions"]]
            samples.append((ref,submitted["answer"],names))
    return induce(samples)


def tokens(text):
    return set(re.findall(IDENT,text))


def shorten(word,program):
    components=word.split("_")
    n=program["count"]
    if len(components)<=n or not all(components):
        return word
    return "_".join(components[-n:] if program["side"]=="right" else components[:n])


def choose(cfg,nodes,answer,refs,reads,existing,programs,scope):
    """Locate only additional driver evidence. Inputs never contain question rubrics."""
    if not programs or not ordinary(scope) or len(nodes)!=1 or not refs:
        return {}
    node,=nodes
    pins=cfg["code_pins"]
    cat=Path(cfg["code_catalog"])
    if read_json(cat/"active.json")!=pins:
        return {}
    shards={}
    for owner,pin in pins.items():
        chip,kind,file=owner.split("/")
        if chip==node:
            shards[owner]=read_json(cat/pin/(owner+".json"))
    paragraphs=[tokens(line) for line in answer.splitlines() if line.strip()]
    candidates={}
    for program in programs:
        names=Counter(shorten(sym,program) for table in shards.values() for sym in table["functions"])
        for owner,table in shards.items():
            _,kind,file=owner.split("/")
            if kind!="driver" or Path(file).suffix.lower()!=".c":
                continue
            same=[r for r in refs if "page" not in r and r["sha256"]==pins[owner] and Path(r["path"]).name==file]
            for sym,(lo,hi) in table["functions"].items():
                ref=f"code:sha256:{pins[owner]}#{owner}/{sym}"
                if ref in existing:
                    continue
                key=shorten(sym,program)
                if key==sym or names[key]!=1 or not key.isidentifier():
                    continue
                passages=[p for p in paragraphs if key in p]
                if not passages:
                    continue
                # Only a last line made entirely of a closing brace may be outside the citation.
                end=hi-int(table["lines"][hi-1].strip()=="}")
                if not any(r["start"]<=lo<=end<=r["end"] for r in same):
                    continue
                quote="\n".join(table["lines"][lo-1:hi])
                body=MASK.sub(" ",quote).partition("{")[2]
                tech={s for w in tokens(body) if "_" in w for s in (w,shorten(w,program)) if s!=key}
                if any(tech & p for p in passages):
                    candidates[ref]=quote
    if not candidates:
        return {}
    verified=function_evidence_refs(cfg,nodes,list(candidates),reads,{})
    return {ref:candidates[ref] for ref,proof in verified.items()
            if any(r["path"]==proof[0]["path"] and r["sha256"]==proof[0]["sha256"]
                   and r["start"]<=proof[0]["start"]<=r["end"] for r in refs)}
