"""Scoped retrieval of registered fields and applicable source decisions."""
from collections import Counter
import math
from pathlib import Path
import re

from project_plugin import ProjectPlugin, load, terms

ACCESS_ORIGIN_LABELS = {
    "field":"字段显式声明", "register":"字段继承寄存器的声明", "cluster":"字段继承寄存器组的声明",
    "peripheral":"字段继承外设的声明", "device":"字段继承器件的声明",
}


def restore_access_origin(cfg, key, record):
    """Earlier read receipts carried effective permissions without the declaration level."""
    props=record.get("properties",{})
    source=cfg.get("source","")
    if ("访问属性" not in props or record.get("property_sources") or not cfg.get("svd_catalog")
            or record.get("ref")!=source+"#"+key or not re.fullmatch(r"svd:sha256:[0-9a-f]{64}",source)):
        return
    ip,sep,field=key.partition(".")
    if not sep:
        return
    catalog=Path(cfg["svd_catalog"])
    digest=source.rsplit(":",1)[1]
    try:
        shard=load(catalog/digest/"index.json")["peripherals"][ip]
        indexed=load(catalog/digest/(str(shard)+".json"))
        if indexed.get(field)!=props:
            return
        levels=load(catalog/"access-origins-v1"/digest/(str(shard)+".json"))
    except (FileNotFoundError,KeyError):
        return
    if levels.get(field) in ACCESS_ORIGIN_LABELS:
        record["property_sources"]={"访问属性":ACCESS_ORIGIN_LABELS[levels[field]]}


def hits(cfg, task, nodes, *, origins=None):
    prefix, digest=cfg["source"].rsplit(":",1)
    if prefix!="svd:sha256" or not re.fullmatch("[0-9a-f]{64}",digest):
        raise ValueError("invalid source pin")
    catalog=Path(cfg.get("registered_catalog") or cfg["svd_catalog"])
    version=catalog/digest
    manifest=load(version/"index.json")
    if (catalog/"active"/manifest["device"]).read_text().strip()!=digest:
        return []
    rows=[]
    for node in nodes:
        ip=cfg["peripherals"][node]
        if cfg.get("grouped_registers") and ip not in manifest["peripherals"]:
            continue
        query=terms(task)-terms(ip+" "+manifest["device"])
        shard=load(version/(str(manifest["peripherals"][ip])+".json"))
        if origins is not None:
            path = catalog/"access-origins-v1"/digest/(str(manifest["peripherals"][ip])+".json")
            if path.is_file():
                origins[ip] = load(path)
        rows.extend((node,ip+"."+key,properties,terms(key+" "+properties.get("字段说明","")) & query)
                    for key,properties in shard.items() if properties.get("字段说明"))
    freq=Counter(term for *_,match in rows for term in match)
    scores=[sum(math.log1p(len(rows)/freq[w]) for w in sorted(match)) for *_,match in rows]
    best=max(scores,default=0)
    minimum=max(math.log1p(len(rows)/4),0.60*best)
    ranked = sorted(zip(rows,scores),key=lambda pair:(-pair[1],pair[0][1]))
    hits = [(node,key,props,score) for (node,key,props,_),score in ranked if score>=minimum][:3]
    if hits:
        return hits

    # A term occurring in several fields can miss the prose threshold even when
    # it is an actual identifier. Offer bounded name matches without admitting
    # arbitrary low-scoring descriptions. Keep the original scores for tracing.
    named = []
    for (node,key,props,matched),score in ranked:
        path = key.split(".",1)[1].lower()
        words = {w for w in matched if w.isascii() and any(c.isalpha() for c in w)}
        identifiers = terms(path) & words
        if identifiers:
            exact = path.rsplit(".",1)[-1] in words
            order = (-len(identifiers),not exact,-score,len(path),key)
            named.append((order,(node,key,props,score)))
    return [row for _,row in sorted(named,key=lambda pair:pair[0])[:3]]


def scoped_update(ref,props,decision,history):
    policies=[e["policy_snapshot"] for e in history if e.get("policy_snapshot")]
    if not policies:return None
    policy=policies[-1]
    sources=policy["sources"]
    raw=[s for s in sources if s["source_ref"]==ref and s["quote"]==props["字段说明"]]
    if len(raw)!=1:return None
    rank=policy["levels"]
    choices=decision["choices"]
    if not choices:return None
    seen=[]
    for event in history:
        for c in event["answer"]["choices"]:
            item={k:c[k] for k in ("source_ref","quote","value","category")}
            if item not in seen:seen.append(item)
    raw_rank=rank[raw[0]["category"]]
    winning_rank=max(rank[c["category"]] for c in choices)
    if winning_rank<raw_rank:
        status="登记原文的来源等级更高；低等级说法仅作溯源"
    elif decision["status"]=="conflict" or (winning_rank==raw_rank and any(c["value"]!=raw[0]["value"] for c in choices)):
        status="同等级来源存在分歧，保留冲突"
    else:
        status="按已配置的来源等级采纳当前结论"
    return dict(status=status,current=choices,history=seen,levels=rank)


class RegisteredSearch(ProjectPlugin):
    def registered_rows(self,task,nodes):
        cfg=self.config
        current={n:self.request("current",node=n,limit=64) for n in nodes}
        evidence={}
        histories={}
        origins = {}
        for node,key,indexed,score in hits(cfg,task,nodes,origins=origins):
            ref=cfg["source"]+"#"+key
            field=self.request("svd_field",source_ref=ref)
            if not field["active"] or field["properties"]!=indexed:continue
            info=dict(kind="registered_svd",node=node,ref=ref,text=indexed["字段说明"],
                      properties=indexed,score=score)
            if "访问属性" in indexed:
                ip, path = key.split(".",1)
                level = origins.get(ip,{}).get(path)
                info["property_sources"] = {"访问属性": ACCESS_ORIGIN_LABELS.get(level,"来源层级未登记，仅知 SVD 有效值")}
            for decision in current[node].get("source_answers",[]):
                scope=decision["node"]
                if scope not in histories:histories[scope]=self.request("source_history",node=scope)
                update=scoped_update(ref,indexed,decision,histories[scope])
                if update:info["update"]=update
            evidence[key]=info
        return evidence
