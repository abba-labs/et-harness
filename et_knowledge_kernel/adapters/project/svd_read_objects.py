"""Canonical field IDs for a versioned SVD range opened by a project agent."""
from collections import defaultdict
from functools import lru_cache
import hashlib
from pathlib import Path
import re
from xml.parsers import expat

from field_evidence import Catalog, field_evidence, fields, source_tree


@lru_cache(maxsize=2)
def _definitions(path, digest, owners):
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        return ()
    root, spans = source_tree(data)
    found = defaultdict(list)
    for peripheral in root.findall("peripherals/peripheral"):
        ip = peripheral.findtext("name")
        if ip not in owners or peripheral.get("derivedFrom"):
            continue
        for field in fields(peripheral, root.findtext("access", ""), spans, require_layout=False):
            found[field.definition].append((ip + "." + field.path, field))
    return tuple(found.values())


def opened(path, digest, source, owners, ranges):
    if not owners or source != "svd:sha256:" + digest or Path(path).suffix.lower() != ".svd":
        return []
    try:
        return [group for group in _definitions(str(path),digest,tuple(sorted(owners)))
                if any(lo <= group[0][1].field_start <= group[0][1].field_end <= hi for lo,hi in ranges)]
    except (OSError, ValueError, TypeError, KeyError, expat.ExpatError):
        return []


def templates(groups):
    """Keep one native field family per XML declaration. Never invent an array index."""
    result = []
    for group in groups:
        ids = [key for key,_ in group]
        if len(ids)==1:
            result.append(dict(id=ids[0]))
            continue
        # Only compress a single bracket with an exact source-defined domain.
        # Leave more complex multidimensional families to normal source reading.
        for match in re.finditer(r"\[([A-Za-z_0-9-]+)\]",ids[0]):
            left,right = ids[0][:match.start(1)],ids[0][match.end(1):]
            replacements = [key[len(left):len(key)-len(right)] for key in ids]
            if len(set(replacements))==len(ids) and all(re.fullmatch(r"[A-Za-z_0-9-]+",x) and left+x+right==key
                                                       for x,key in zip(replacements,ids)):
                form=dict(id=left+"{index}"+right)
                if (all(x.isdecimal() and str(int(x))==x for x in replacements)
                        and list(map(int,replacements))==list(range(int(replacements[0]),int(replacements[0])+len(ids)))):
                    form["indexRange"]=[int(replacements[0]),int(replacements[-1])]
                elif len(replacements)<=16:
                    form["indexes"]=replacements
                else:
                    break
                result.append(form)
                break
    return result


class ReadFieldIDs:
    """Use the registered spelling when displaying an opened, version-bound IP source."""
    def __init__(self, source, owners, binding=None):
        self.source = source
        self.owners = owners
        self.binding = binding or {}
        self.catalog = None

    def for_receipt(self, receipt):
        path, digest = receipt["path"], receipt["sha256"]
        start, end = receipt["start"], receipt["end"]
        if self.source == "svd:sha256:" + digest:
            return templates(opened(path, digest, self.source, self.owners, [(start, end)]))
        pin = self.binding.get("svd_bindings", {}).get(digest)
        if not self.owners or not pin or self.source != "svd:sha256:" + pin["version"]:
            return []
        try:
            if self.catalog is None:
                self.catalog = Catalog(self.binding["svd_catalog"], self.source)
            ref = dict(path=path, sha256=digest, start=start, end=end)
            rows = field_evidence(self.binding, self.owners, [ref], catalog=self.catalog)
        except (OSError, ValueError, KeyError, expat.ExpatError):
            return []
        return [dict(id=key) for key in dict.fromkeys(
            r["field"] for r in rows if r["status"] == "identified" and r["wording"] == "identical")]


def selected_source_objects(config,plugin,reads,selections):
    """Resolve only literal, fully qualified IDs. A preview or file range cannot select an instance."""
    source=config.get("source","")
    owners={ip:node for node,ip in config["peripherals"].items()
            if ip in plugin.routed_peripherals and list(config["peripherals"].values()).count(ip)==1
            and ip not in {group["group"] for group in plugin.group_scopes}}
    exact={}
    for selection in selections:
        key=selection.removeprefix(source+"#")
        if key.partition(".")[0] in owners:
            exact[key]=selection
    if not exact:
        return []
    available={}
    for path,receipts in reads.items():
        ranges=[(r["start"],r["end"]) for r in receipts if "page" not in r and "svd:sha256:"+r["sha256"]==source]
        if not ranges or hashlib.sha256(Path(path).read_bytes()).hexdigest()!=source.removeprefix("svd:sha256:"):
            continue
        for group in opened(path,source.removeprefix("svd:sha256:"),source,owners,ranges):
            for key,field in group:
                if key in exact and field.description:
                    available[key]=field.description
    result=[]
    for key,quote in available.items():
        ref=source+"#"+key
        field=plugin.request("svd_field",source_ref=ref)
        if not field.get("active") or field.get("properties",{}).get("字段说明")!=quote:
            continue
        node=owners[key.partition(".")[0]]
        entry=dict(kind="local",ref=ref,text=quote,node=node,ranked=node in plugin.ranked_nodes)
        receipt,=plugin.finish({key:entry},[key])
        result.append(dict(receipt,key=exact[key],ref=ref,via="selected_read_svd_object"))
    return result
