"""Attribute each sealed fact from recorded receipts without changing the frozen policy."""
from collections import Counter
from pathlib import Path
import json
import sys

from fdcan_feedback_holdout import FACTS, OUT, host, load, save
from code_sources import function_spans
from feedback_attribution import locate


def audit(run):
    archive = OUT/load(OUT/"transport-replay.json")["restore"]
    inventory = load(run/"inventory.json")
    assert inventory == load(archive/"inventory.json")
    cited = set()
    submitted = set()
    functions = {}
    checks = []
    for index in (1, 2):
        folder = archive/f"author-{index}"
        cfg = load(folder/"A.json")
        answer = load(folder/"A/result.json")
        for e in host.read_lines(folder/"A/kernel.jsonl"):
            req = e["request"]
            if req["op"]=="contribute":
                submitted.add(req["source_ref"])
        paths = {Path(p).name:Path(p) for p in cfg["resources"]}
        for identity,digest in cfg["code_pins"].items():
            p = paths[identity.rsplit("/",1)[-1]]
            assert host.sha(p)==digest
            assert all(receipt["sha256"]==digest for receipt in answer["file_reads"].get(str(p),[]))
            seen = {i for receipt in answer["file_reads"].get(str(p),[]) for i in range(receipt["start"],receipt["end"]+1)}
            spans = function_spans(p.read_text(encoding="utf8",errors="replace"))
            for symbol,(start,end) in spans.items():
                ref = f"code:sha256:{digest}#{identity}/{symbol}"
                if symbol in {f[1] for fs in FACTS.values() for f in fs}:
                    assert functions.get(symbol,ref)==ref
                    functions[symbol]=ref
            for h in answer["handoff"]:
                prefix = f"code:sha256:{digest}#{identity}/"
                if not h["key"].startswith(prefix):
                    continue
                symbol=h["key"][len(prefix):]
                span=spans.get(symbol)
                full=bool(span and set(range(span[0],span[1]+1))<=seen)
                if full:
                    cited.add(h["key"])
                if h["status"]=="unknown_citation":
                    checks.append(dict(author=index,symbol=symbol,ref=h["key"],span=span,full_function_read=full))
    stage=lambda refs:dict(available=True,refs=sorted(refs))
    data = []
    phase_sizes = {}
    for phase in ("screen","confirmation"):
        rows=load(run/(phase+".json"))
        phase_sizes[phase]=len(rows)
        for row in rows:
            events=host.read_lines(run/row["id"]/"search.jsonl")
            first={r["ref"] for r in events[0]["records"].values()}
            later={r["ref"] for e in events[1:] for r in e["records"].values()}
            obs=dict(inventory=stage({r["source_ref"] for r in inventory}), b_first=stage(first),
                     b_later=stage(later),a_citations=stage(cited),a_submitted=stage(submitted),
                     b_draft=dict(available=False),b_final=stage([]))
            for i,(_,symbol,_) in enumerate(FACTS[row["case"]]):
                result=locate(dict(id=f"{row['case']}-{i+1}",reference=dict(source=functions[symbol]),observations=obs),
                              dict(b_final="supported" if row["supported"][i] else "absent"))
                # For this archive, locator presence and existence of decisive source text agree.
                assert (result["inventory"],result["first"])==(row["stock"][i],row["first"][i])
                data.append(dict(reader=row["id"],phase=phase,arm=row["arm"],**result))
    counts=Counter(cause for r in data for cause in r["causes"])
    failures=[r for r in load(archive/"screen-receipts.json") if r.get("error")]
    old_records=load(archive/failures[0]["id"]/"context.json")["records"]
    save(run/"trace-audit.json",dict(facts=data,counts=counts,unique_upstream=sorted({r["id"] for r in data if "authoring" in r["causes"]}),
         source_checks=checks,sessions=phase_sizes,failed_dispatches=len(failures),
         initial_records_utf16_units=len(json.dumps(old_records,ensure_ascii=False).encode("utf-16-le"))//2))


if __name__=="__main__":
    audit(Path(sys.argv[1]))
