"""Exercise the current code extractor, in a disposable catalog. Never open a kernel or DB."""
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import json

from discover_gaps import OUT, TESTS, read, digest
from citation_induction import apply, induce, resolver
from citation_induction_trial import trial
from code_sources import cited_code, function_evidence_refs, register
from project_files import answer_file_citations, file_evidence_refs


def rebuild(catalog, cfg, node):
    files = []
    for identity,sha in cfg["code_pins"].items():
        owner,role,name = identity.split("/")
        if owner != node:
            continue
        path, = [p for p in cfg["resources"] if Path(p).name==name]
        files.append(dict(node=owner, kind=role, name=name, path=path, sha256=sha))
    pins = register(catalog, files)
    return dict(code_catalog=str(catalog),code_pins=pins)


def extract(cfg, node, response, reads, keys, programs=None):
    hashes = {}
    answer = response["answer"]
    sources = file_evidence_refs(keys,reads,hashes)
    if programs:
        aliases = resolver(cfg,[node],answer,programs)
        sources.update(apply(cfg,[node],keys,reads,hashes,aliases))
    else:
        sources.update(function_evidence_refs(cfg,[node],keys,reads,hashes))
    refs = [r for group in sources.values() for r in group]
    for suffix in (".c",".h"):
        refs.extend(answer_file_citations(answer,reads,hashes,suffix,desktop_paths=True))
    direct = dict(cited_code(cfg,[node],answer,refs))
    index = read(Path(cfg["code_catalog"])/(node+".macro-uses-v1.json"))
    attachments = {m for ref in direct for m in index["functions"].get(ref,())}
    return direct, attachments


def inputs(records):
    per_a = defaultdict(list)
    for item in records:
        for a in {a for a,_ in item["observations"]}:
            per_a[a,item["node"]].append(item)
    cases = {}
    for (path,node), items in sorted(per_a.items()):
        folder = TESTS/path
        cfg = read(folder.with_suffix(".json"))
        result = read(folder/"result.json")
        scope = result["intake_scope"]
        # This experiment replays ordinary engineering submissions only.
        if scope.get("declaration_lookup") or scope.get("fact_mark_trial") or scope.get("references_only"):
            raise ValueError("scope requires a separate replay")
        submission = read(folder/"submission.json")
        reads = result["file_reads"]
        entries = read(folder/"entries.json")
        keys = [k for k in submission["evidence"] if k not in entries]
        unknown = sorted({h["key"] for h in result["handoff"] if h["status"]=="unknown_citation"
                          and h["key"] in keys})
        identity = digest([node,cfg["code_pins"],submission,reads,keys,unknown])
        row = cases.setdefault(identity,dict(node=node,cfg=cfg,submission=submission,reads=reads,keys=keys,
                                             unknown=unknown, attempts=set(), items={}))
        row["items"].update({i["id"]:i for i in items})
        row["attempts"].add(path)
    return cases


def replay(records, *, learn=False):
    runs = []
    programs = []
    cases = inputs(records)
    for identity, case in sorted(cases.items()):
        node = case["node"]
        with TemporaryDirectory(dir=OUT,prefix="extract-") as scratch:
            cfg = rebuild(Path(scratch), case["cfg"], node)
            args = (cfg,node,case["submission"],case["reads"],case["keys"])
            direct, attached = extract(*args)
            unresolved = [r for r in case["items"].values() if r["ref"] not in set(direct) | attached]
            # Training inputs exclude all later B answers, votes and case scores.
            pairs = sorted({(k,item["ref"]) for item in unresolved
                            if learn and item["kind"]=="function"
                            for k in case["unknown"]})
            proposal = induce(pairs)
            updated, deps = extract(*args,programs=proposal) if proposal else (direct,attached)
            assert all(updated.get(k)==v for k,v in direct.items()) and attached <= deps
            if proposal:
                added = set(updated)-set(direct)
                if not added or not added <= {r["ref"] for r in unresolved}:
                    raise ValueError("proposal has no isolated benefit, or changed unrelated records")
                for ref in added:
                    pin,owner = ref.split("#")
                    name,sym = owner.rsplit("/",1)
                    shard = read(Path(scratch)/pin.split(":")[-1]/(name+".json"))
                    lo,hi = shard["functions"][sym]
                    assert updated[ref]=="\n".join(shard["lines"][lo-1:hi])
                programs.append(dict(author=identity,node=node,programs=proposal))
            runs.append(dict(author=identity, node=node, occurrences=len(case["attempts"]),
                             candidates=sorted(case["items"]), current=sorted(direct),
                             dependencies=sorted(attached), added=sorted(updated.keys()-direct.keys()),
                             added_dependencies=sorted(deps-attached)))
    detail = []
    for item in records:
        ref = item["ref"]
        receipts = [run for run in runs if item["id"] in run["candidates"]]
        def outcome(run):
            if ref in run["current"]:
                return "direct"
            if ref in run["dependencies"]:
                return "attached"
            return "miss"
        states = {outcome(r) for r in receipts}
        detail.append(dict(id=item["id"],current=next(iter(states)) if len(states)==1 else "mixed",
                           author_snapshots=len(receipts),recovered=sum(ref in r["added"] for r in receipts)))
    return dict(details=detail, counts=dict(Counter(d["current"] for d in detail)),
                inputs=runs,proposals=programs)


if __name__=="__main__":
    start=perf_counter()
    early=read(OUT/"early.json")
    learning=replay(early, learn=True)
    programs=Counter()
    for proposal in learning["proposals"]:
        programs.update(proposal["programs"])
    freeze=dict(early=digest(early),learning=learning,programs=dict(programs))
    (OUT/"early-policy.json").write_text(json.dumps(freeze,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
    # Only now consult later consumers and existing controlled source tests.
    data=read(OUT/"discovery.json")
    summary=replay(data["candidate_records"])
    summary["source"]=digest(data)
    summary["initial"]=freeze
    summary["controlled"]=trial(dict(empty={},learned=dict(programs),fixed={"{symbol}":1}))
    learned_nodes={p["node"] for p in learning["proposals"]}
    assert not learned_nodes.intersection(s["node"] for s in summary["controlled"])
    (OUT/"replay.json").write_text(json.dumps(summary,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
    print(summary["counts"],len(summary["inputs"]),freeze["programs"],round(perf_counter()-start,3))
