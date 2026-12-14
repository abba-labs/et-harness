"""Offline, version-scoped recovery after an actual unsuccessful lookup. No write API."""
from collections import Counter
from pathlib import Path
import re

from code_sources import IDENT, function_evidence_refs, read_json
from feedback_discovery import author, lines, query
from project_files import file_evidence_refs


def locate(cfg,node,requested,excluded,scope,reads,ranges):
    """Return pointers to uniquely named driver definitions, never generated claims."""
    if not requested or any(scope.get(k) for k in ("declaration_lookup","marked","fact_mark_trial","references_only")):
        return []
    cat=Path(cfg["code_catalog"])
    pins=cfg["code_pins"]
    if read_json(cat/"active.json")!=pins:
        return []
    names=Counter()
    candidates={}
    for identity,pin in pins.items():
        owner,kind,file=identity.split("/")
        if owner!=node:
            continue
        shard=read_json(cat/pin/(identity+".json"))
        names.update(shard["functions"].keys())
        if kind!="driver" or Path(file).suffix.lower()!=".c":
            continue
        for sym in requested & shard["functions"].keys():
            ref="code:sha256:"+pin+"#"+identity+"/"+sym
            lo,hi=shard["functions"][sym]
            if ref not in excluded and lo<hi:
                candidates[ref]=(sym,lo,hi-int(shard["lines"][hi-1].strip()=="}"))
    verified=function_evidence_refs(cfg,[node],list(candidates),reads,{})
    result=[]
    for ref,proof in verified.items():
        sym,first,last=candidates[ref]
        if names[sym]!=1:
            continue
        if any(r["path"]==proof[0]["path"] and r["sha256"]==proof[0]["sha256"] and
               r["start"]<=first<=last<=r["end"] for r in ranges):
            result.append(ref)
    return sorted(result)


def learn(a_folder,cfg,b_folder):
    """One historical A and one subsequent reader. Do not read a rubric or subsequent answers."""
    b,reason=query(b_folder,read_json(b_folder/"query-config.json"))
    if not b or b["status"]!="insufficient":
        return dict(reason=reason if not b else "no_failure",refs=[])
    requested={word for row in lines(b_folder/"search.jsonl") if row["origin"]=="agent"
               for word in re.findall(IDENT,row["query"])}
    if not requested:
        return dict(reason="no_explicit_search",refs=[])
    a=author(a_folder,cfg,b["node"])
    if not a or a["db"]!=b["db"] or a["version"]!=b["edition"] or a["time"]>b["time"] or not a["linked"]<=b["ids"]:
        return dict(reason="unmatched_history",refs=[])
    result=read_json(a_folder/"result.json")
    sub=read_json(a_folder/"submission.json")
    reads=result["file_reads"]
    verified=file_evidence_refs(sub["evidence"],reads,{})
    ranges=[r for group in verified.values() for r in group if r in result["source_citations"]]
    refs=locate(cfg,b["node"],requested,b["stock"]|b["attached"]|a["submitted"],
                result.get("intake_scope",{}),reads,ranges)
    return dict(reason="new_evidence" if refs else "unconfirmed",requested=sorted(requested),refs=refs)
