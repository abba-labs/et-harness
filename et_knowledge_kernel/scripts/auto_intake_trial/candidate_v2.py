"""Recover only explicitly cited field identifiers from authenticated SVD read receipts."""
from collections import defaultdict
from candidate import finish
from field_evidence import field_evidence
from run_codex import save

def local_citations(records, instances, missing):
    """Resolve an explicit instance + verbatim local path with one verified interpretation."""
    matches=defaultdict(set)
    blocked=set()
    for row in records:
        coords=row.get("origin",{}).get("coordinates",[])
        for coord in coords:
            for ip in instances:
                key=ip+"."+coord["field"]
                if key not in missing:continue
                field=row.get("field","")
                if (len(coords)!=1 or row["status"]!="identified" or row.get("wording")!="identical"
                        or not field.startswith(ip+".")):
                    blocked.add(key)
                else:matches[key].add(field)
    return {next(iter(fields)) for key,fields in matches.items() if len(fields)==1 and key not in blocked}


def deliver(cfg,kernel,entries,response,result,question,dest,empty_workspace,*,local_names=False):
    seen={row.get("field") for row in result.get("field_evidence", [])}
    missing={key for key in response["evidence"] if key.count(".")>=2 and key not in entries and key not in seen}
    extra=[]
    if missing:
        nodes=kernel.ask("lookup",clues=question)
        instances=[cfg["peripherals"][row["node"]] for row in nodes if row["node"] in cfg["peripherals"]]
        refs=[dict(r,path=path) for path,ranges in result.get("file_reads",{}).items()
              if path.lower().endswith(".svd") for r in ranges]
        hits=set()
        records=field_evidence(cfg,instances,refs)
        if local_names:missing=missing | local_citations(records,instances,missing)
        for row in records:
            field=row.get("field")
            if row["status"]=="identified" and field in missing and row["registered_ref"] not in hits:
                hits.add(row["registered_ref"])
                extra.append(row)
    expanded=[*result.get("field_evidence",[]),*extra]
    blocked=set()
    for row in expanded:
        if row.get("wording")=="different":
            blocked.add(row["field"])
        if row["status"] in ("layout_conflict","ambiguous"):
            for item in row.get("alternatives",[]):
                blocked.add(item if isinstance(item,str) else item["field"])
    save(dest/"recovered.json",dict(extra=extra,blocked=sorted(blocked)))
    applicable={k:v for k,v in entries.items() if k not in blocked}
    safe=[row for row in expanded if row.get("field") not in blocked or row.get("wording")!="identical"]
    return finish(cfg,kernel,applicable,response,dict(result,field_evidence=safe),question,dest,empty_workspace)
