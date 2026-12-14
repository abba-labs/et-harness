"""Offline discovery from delivery receipts only. Never writes to knowledge or policy storage."""
from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re

from code_sources import IDENT, function_spans, header_constants
from feedback_attribution import physical_coverage
from project_files import file_evidence_refs


def digest(obj):
    return sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def lines(path):
    with path.open(encoding="utf-8-sig") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def version(cfg, node):
    return digest([node, cfg.get("source"), cfg.get("code_pins", {}), cfg.get("manual_pins", {})])


def inventory(events, node):
    """Missing from a closed page, not merely absent from search results."""
    snapshots = []
    for event in events:
        request = event["request"]
        if request.get("op") != "current" or request.get("node") != node:
            continue
        if event["response"].get("ok") is not True:
            return None
        row = event["response"].get("result", {})
        cards = row.get("proposals")
        if (not isinstance(cards, list) or type(request.get("limit")) is not int or len(cards) >= request["limit"]
                or set(request)-{"op","node","limit"} or row.get("available_children")
                or row.get("has_more") or row.get("next_cursor") or row.get("truncated")
                or row.get("source_answers") or row.get("node", {}).get("id") != node):
            return None
        if any(not c.get("source_ref") or c.get("version_conflict") or not c.get("proposal",{}).get("id")
               or c["proposal"].get("node") != node for c in cards):
            return None
        snapshots.append({c["proposal"]["id"]:c for c in cards})
        if len(snapshots[-1]) != len(cards) or snapshots[-1] != snapshots[0]:
            return None
    return snapshots[0] if snapshots else None


def checked_citations(result, searches):
    used = result.get("refs")
    if not isinstance(used,dict) or set(used) != set(result.get("evidence", [])):
        return None
    seen = defaultdict(set)
    for event in searches:
        for key, entry in event["records"].items():
            seen[key].add(entry.get("ref"))
    if any(not isinstance(ref, str) or seen[key] != {ref} for key, ref in used.items()):
        return None
    return set(used.values())


def query(folder, cfg):
    """Keep independent, committed, same-scope questions with recoverable inventory."""
    required = ("result.json","kernel.jsonl","context.json","user.txt","search.jsonl","metrics.json")
    missing = [f for f in required if not (folder/f).is_file()]
    if missing:
        return None, "missing_"+missing[0]
    result = read(folder/"result.json")
    metrics = read(folder/"metrics.json")
    if metrics.get("model") != "gpt-6.1-terra" or metrics.get("effort") != "medium":
        return None, "different_or_unknown_model"
    if metrics.get("status") != result.get("status") or metrics.get("tool_failures") or not result.get("revision"):
        return None, "failed_or_uncommitted"
    if result["status"] not in ("answered", "insufficient") or read(folder/"context.json").get("history") != []:
        return None, "clarification_or_prior_context"
    searches = list(lines(folder/"search.jsonl"))
    nodes = {e.get("node") for e in searches}
    if len(nodes) != 1 or not nodes <= cfg["peripherals"].keys():
        return None, "unbounded_nodes"
    node, = nodes
    cards = inventory(lines(folder/"kernel.jsonl"), node)
    if cards is None:
        return None, "incomplete_or_changing_inventory"
    cited = checked_citations(result, searches)
    if cited is None:
        return None, "unmatched_citation"
    question = (folder/"user.txt").read_text(encoding="utf-8-sig").strip()
    edition = version(cfg,node)
    # B may be backed by a different set of databases across arms. Never match A by title.
    evidence = {c["source_ref"] for c in cards.values()}
    attached = {m["source_ref"] for c in cards.values() for m in c.get("macro_definitions", [])}
    for e in searches:
        evidence.update(r["ref"] for r in e["records"].values() if r.get("ref"))
        attached.update(m["source_ref"] for r in e["records"].values() for m in r.get("macro_definitions", []))
    # Independently check support in the later run. A row merely being in the DB is insufficient.
    used = {k:ref for k,ref in result["refs"].items() if k in cards and cards[k]["source_ref"] == ref
            and cards[k].get("verification_scope") in ("versioned_code", "versioned_manual","svd_field")
            and cards[k]["proposal"]["quote"] and cards[k].get("knowledge_state") == "reviewed"}
    macro_refs = defaultdict(set)
    for e in searches:
        for k, record in e["records"].items():
            if k in used:
                known = {m["source_ref"] for m in cards[k].get("macro_definitions", [])}
                macro_refs[used[k]].update(m["source_ref"] for m in record.get("macro_definitions", [])
                                           if m["source_ref"] in known)
    named = set(re.findall(IDENT, question+"\n"+"\n".join(e["query"] for e in searches)))
    student = next((e["thread_id"] for e in lines(folder/"host.jsonl")
                    if e.get("type")=="thread.started"),None) if (folder/"host.jsonl").is_file() else None
    if not student or not question or not cfg.get("kernel"):
        return None, "missing_session_identity"
    return dict(node=node, task=question, group=digest([edition, question]), edition=edition,
                db=digest(cfg["kernel"]), folder=folder, stock=evidence, attached=attached, used=set(used.values()),
                macro_refs=macro_refs, named=named, status=result["status"], reader=student,
                ids=set(cards), time=(folder/"kernel.jsonl").stat().st_mtime_ns), "eligible"


def definitions(file, sha):
    path = Path(file)
    if path.suffix.lower() not in (".h",".c") or not path.is_file():
        return {}
    data = path.read_bytes()
    if sha256(data).hexdigest() != sha:
        return {}
    return _definitions(data,path.suffix.lower()==".h")


@lru_cache(maxsize=32)
def _definitions(data,header):
    text = data.decode("utf-8-sig").replace("\r\n","\n")
    const = header_constants(text, allow_guard=header)
    functions = function_spans(text)
    return {sym:(a,b,"function" if sym in functions else "constant")
            for sym,(a,b) in {**const, **functions}.items()}


def covered(sha, lo, hi, spans):
    return physical_coverage(dict(sha256=sha,start=lo,end=hi),
                             dict(physical_refs=spans, physical_refs_complete=True)) is True


def cited_objects(cfg, node, result, submission):
    """Reconstruct code targets solely from A's evidence, using the version A actually read."""
    scope = result.get("intake_scope", {})
    if scope.get("declaration_lookup"):
        return {}
    keys = {k.removeprefix("fact:") for k in submission["evidence"]}
    if scope.get("fact_mark_trial") or scope.get("marked"):
        keys.intersection_update(scope.get("marked") or ())
    ignore = set(scope.get("references_only", []))
    reads = result["file_reads"]
    pins = cfg["code_pins"]
    files = {}
    resources = {str(Path(path)).casefold() for path in cfg.get("resources",[]) if Path(path).is_absolute()}
    for identity,sha in pins.items():
        if identity.partition("/")[0] != node:
            continue
        matches = [name for name,spans in reads.items() if Path(name).name == identity.rsplit("/",1)[-1]
                   and str(Path(name)).casefold() in resources and any(s["sha256"]==sha for s in spans)]
        if len(matches)==1:
            files[identity] = matches[0]
    # Resolve original file ranges with the host parser, restricted to registered files.
    counts_by_path = Counter(files.values())
    files = {k:p for k,p in files.items() if counts_by_path[p]==1}
    in_scope = {path:reads[path] for path in files.values()}
    refs = file_evidence_refs(sorted(keys), in_scope, {})
    ranges = [row for group in refs.values() for row in group]
    symbols = set(re.findall(IDENT, submission["answer"]))
    spans = {k:definitions(f,pins[k]) for k,f in files.items()}
    counts = Counter(sym for table in spans.values() for sym in table)
    sources = {}
    for owner, table in spans.items():
        sha, path = pins[owner],files[owner]
        same = [r for r in ranges if r["path"]==path and r["sha256"]==sha]
        for sym,(lo,hi,kind) in table.items():
            ref = f"code:sha256:{sha}#{owner}/{sym}"
            if ref in ignore or not covered(sha,lo,hi,reads[path]):
                continue
            if ref in keys:
                why = "pinned"
            elif sym in symbols and sym in keys and counts[sym]==1:
                why = "unique_symbol"
            elif covered(sha,lo,hi,same):
                why = "cited_span"
            elif sym in symbols and any(r["start"]<=hi and r["end"]>=lo for r in same):
                why = "named_overlap"
            else:
                continue
            sources[ref] = dict(start=lo,end=hi,kind=kind,match=why)
    return sources


def author(folder, cfg, node):
    result, submitted = read(folder/"result.json"),read(folder/"submission.json")
    calls = list(lines(folder/"kernel.jsonl"))
    # run_codex may append a verified link footer after the original submission.
    answer = submitted.get("answer")
    rendered = result.get("answer","")
    if (not result.get("file_reads") or not isinstance(submitted.get("evidence"),list)
            or not cfg.get("kernel") or not answer
            or (rendered != answer and not rendered.startswith(answer+"\n\n已核对出处　"))):
        return None
    before = inventory(calls,node)
    if before is None:
        return None
    candidates = cited_objects(cfg,node,result,submitted)
    writes = [op for op in calls if op["request"]["op"] == "contribute"]
    attempted = {op["request"].get("source_ref") for op in writes}
    linked = {op["response"].get("result",{}).get("proposal") for op in writes} - {None}
    return dict(candidates=candidates,submitted=attempted, linked=linked | set(before), folder=folder,
                time=(folder/"result.json").stat().st_mtime_ns, version=version(cfg,node),
                db=digest(cfg["kernel"]), id=digest([version(cfg,node), submitted]))


def gaps(a, b):
    """Available at the first unsuccessful question. No labels, future sessions or source catalogs."""
    if (a["db"]!=b["db"] or a["version"]!=b["edition"] or a["time"]>b["time"]
            or not a["linked"] <= b["ids"]):
        return {}
    return {k:detail for k,detail in a["candidates"].items()
            if k not in b["stock"] | b["attached"] | a["submitted"]}


def compare(rows):
    """Cross-check with exact repeat questions. Separate record use from correctness."""
    ranked = defaultdict(list)
    for b in rows:
        if b["status"]=="answered" and b["reader"]:
            ranked[b["group"]].append(b)
    for b in rows:
        alternatives = [x for x in ranked[b["group"]] if x["reader"]!=b["reader"] and x["time"]>b["time"]]
        b["later"] = {ref:{x["reader"] for x in alternatives if ref in x["used"]}
                      for ref in set().union(*(x["used"] for x in alternatives)) - b["stock"] - b["attached"]}
        b["macro_diff"] = {(parent,child) for x in alternatives for parent in x["used"] & b["used"]
                           for child in x["macro_refs"].get(parent, ()) if child not in b["attached"] | b["stock"]}


def discover(rows, authors):
    # A whole replay of one submission does not constitute another training event.
    leads = {}
    for b in rows:
        for a in authors.get((b["db"], b["node"]),()):
            for ref,detail in gaps(a,b).items():
                later = b.get("later",{}).get(ref,set())
                if b["status"]!="insufficient" and not later:
                    continue
                key = (b["group"],ref)
                if key not in leads:
                    leads[key] = dict(node=b["node"], task=b["task"], ref=ref, **detail,
                                      authors=set(), first=set(), consumers=set(), matched=set(),
                                      answers=set(), observations=set(), named=False)
                lead = leads[key]
                lead["authors"].add(a["id"])
                lead["observations"].add((a["folder"],b["folder"]))
                if b["status"] == "insufficient":
                    lead["named"] |= ref.rsplit("/",1)[1] in b["named"]
                    lead["first"].add(b["reader"])
                else:
                    lead["answers"].add(b["reader"])
                if later:
                    lead["consumers"].update(later)
                    if b["status"]=="insufficient":
                        lead["matched"].update(later)
    return leads
