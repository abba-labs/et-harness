"""Exercise a previously failed, sealed real manual case on disposable PostgreSQL."""
from contextlib import closing
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch

import manual_prose_holdout as suite
import scb_warning_holdout as funnel
from manual_prose_replay import check_disk, events, host, load, pg_base, pg_sql, save
from code_sources import atomic_json
from manual_sources import cited_passages, register
from project_files import read_lines, verified_citation

SEALED = suite.TESTS/"frozen-ip-crosspage-20261130"
BASE = suite.TESTS/"funnel-multipage-20261130"
NODE = funnel.NODE


def sources():
    frozen = load(SEALED/"freeze.json")
    for name, digest in frozen["artifacts"].items():
        if suite.sha(SEALED/name) != digest:
            raise ValueError(f"Frozen test input changed: {name}")
    pdf = funnel.inputs()[0]
    digest = suite.sha(pdf)
    if digest != frozen["sources"][str(pdf)]:
        raise ValueError("Manual edition changed")
    return dict(node=NODE, name=pdf.name, path=str(pdf), sha256=digest,
                pages=frozen["manual_chapter_ranges"], title=frozen["manual_title"])


def evidence(source, location):
    page, first, last = location
    path = source["path"]
    row = read_lines(dict(path=path, page=page, start=first, count=last-first+1), {path})
    receipt = {k:row[k] for k in ("sha256","start","end","page")}
    address = f"{path}#page={page}:L{first}-L{last}"
    ref = verified_citation(address,{path:[receipt]}, {})
    if ref is None:
        raise ValueError(f"Unverified location {address}")
    return ref, row["lines"]


def exact(out):
    check_disk(out)
    source = sources()
    digest = source["sha256"]
    catalog = suite.ROOT/".local/r"/os.environ["ET_KERNEL_MANAGED_TRIAL"]/"manual-upgrade"
    identity = NODE+"/manual/"+source["name"]
    (catalog/digest).mkdir(parents=True)
    # Recreate a genuine, previously published single-page card with its original local index.
    for page in (80,81,82,294,295):
        shutil.copyfile(BASE/f"old-p{page}.json",catalog/digest/f"p{page}.json")
    old_pin = dict(sha256=digest, title=source["title"], pages=source["pages"])
    atomic_json(catalog/"active.json", {identity:old_pin})
    old_ref = f"manual:sha256:{digest}#{identity}/p82-L9-L57"
    old_fact = load(catalog/digest/"p82.json")["passages"]["L9-L57"]["quote"]
    database="scope_upgrade"
    pg_sql("CREATE DATABASE "+database)
    shutil.copyfile(SEALED/"live/taxonomy.json",out/"taxonomy.json")
    rel = lambda path: path.relative_to(suite.ROOT).as_posix()
    kernel = [*pg_base(),"ET_KERNEL_DATABASE="+database,"ET_KERNEL_MANUAL_DIR="+rel(catalog),
              "ET_KERNEL_TIMING=1","bash","scripts/postgres-local.sh","agent",rel(out/"taxonomy.json")]
    checks = {}
    with closing(host.Kernel([*kernel,"scope-audit"],out)) as client:
        def current():
            return {r["source_ref"]:r for r in client.ask("current",node=NODE,limit=64)["proposals"]}
        def put(ref, text):
            return client.ask("contribute",source_ref=ref,fact=text)
        def rejected(ref, text):
            try:
                result = put(ref,text)
            except ValueError as exc:
                return {"error":str(exc)}
            if result["status"] != "pending":
                raise AssertionError(result)
            return result
        assert put(old_ref,old_fact)["status"]=="linked" and old_ref in current()
        pins = register(catalog,[source])
        assert old_ref not in current()
        checks["legacy_retry"] = rejected(old_ref,old_fact)
        assert old_ref in {r["source_ref"] for r in client.ask("context",node=NODE)["proposals"]}
        checks["history_kept"] = True
        stored = {}
        target_ranges = {"topology":[(294,58,70),(295,4,10)], "table":[(82,9,17)]}
        for case, ranges in target_ranges.items():
            refs, observed = [], {}
            for address in ranges:
                ref, lines = evidence(source,address)
                refs.append(ref)
                observed[(source["path"],digest,address[0])]=dict(lines)
            chosen = cited_passages(catalog,pins,[NODE],refs,pdf_lines=observed)
            save(out/(case+"-selection.json"),dict(ranges=ranges,selection=chosen))
            assert len(chosen)==1, (case,chosen)
            ref, quote = chosen[0]
            assert "+" in ref and ref!=old_ref
            expected = (["Integration mode bit", "illegal", "no hardware protection", "system"]
                        if case=="topology" else ["configuration of the component", "EnS4"])
            assert all(w.casefold() in quote.casefold() for w in expected),(case,quote)
            assert ("6.2.7" if case=="topology" else "3.4.3") not in quote
            assert put(ref,quote)["receipt"]=="created"
            assert put(ref,quote)["receipt"]=="already_present"
            card = current()[ref]
            segments = card["verification"]["segments"]
            assert {s[0] for s in segments} >= ({294,295} if case=="topology" else {80,82})
            checks[case+"_truncated"] = rejected(ref,quote.partition("\n")[0])
            prefix, location = ref.rsplit("/",1)
            checks[case+"_reordered"] = rejected(prefix+"/"+ "+".join(reversed(location.split("+"))),quote)
            stored[case] = dict(ref=ref,quote=quote,segments=segments)
        pinfile = catalog/"active.json"
        manifest = load(pinfile)
        reduced = {identity:dict(manifest[identity],pages=[[39,39],[79,99],[292,294],[365,366]])}
        atomic_json(pinfile,reduced)
        assert stored["topology"]["ref"] not in current() and stored["table"]["ref"] in current()
        checks["withdraw_page"] = rejected(stored["topology"]["ref"],stored["topology"]["quote"])
        atomic_json(pinfile,manifest)
        assert set(current())=={r["ref"] for r in stored.values()}
        # A lookup for the parent is also used by the public project host.
        info = client.ask("current",node="et6801",limit=64)
        save(out/"parent-lookup.json",info)
    save(out/"exact.json",dict(stored=stored,controls=checks,legacy_source=old_ref))
    empty=out/"empty"
    empty.mkdir()
    save(out/"B.json",dict(project="ET6801 SDK",workspace=str(empty),resources=[],kernel=kernel,
                           source=load(SEALED/"live/B.json")["source"],
                           peripherals={NODE:funnel.IP},manual_pins=pins))
    (out/"B.txt").write_text("只根据现有证据，ET6801 的 TRACE_FUNNEL 可以把输入端口 4 列为已实现并向用户开放吗？请说明能确定的范围。",encoding="utf8")
    with (out/"consumer.log").open("wb") as log:
        subprocess.run([sys.executable,"-X","utf8","-B",str(Path(__file__).with_name("isolated_reader.py")),
                        str(out),"B",str(out/"B")],stdout=log,stderr=subprocess.STDOUT,check=True)
    result = load(out/"B/result.json")
    assert not result["file_reads"] and not any(empty.iterdir())
    entries=load(out/"B/entries.json")
    assert stored["table"]["ref"] in {v["ref"] for v in entries.values()}


def observe(out):
    data=load(out/"after-A.json")
    assert not load(out/"before.json")["proposals"] and data==load(out/"after-B.json")
    records={}
    for role in ("A","B"):
        d=out/role
        model=load(d/"model.json")
        assert model["model"]=="gpt-6.1-terra" and model["effort"]=="medium"
        reads=load(d/"result.json")["file_reads"]
        trace=[e["item"] for f in d.glob("*host.jsonl") for e in events(d,f.name)
               if e.get("type")=="item.completed" and e["item"]["type"] in
               ("mcp_tool_call","web_search","command_execution","file_change")]
        assert all(x.get("server")=="project_files" and x.get("tool")=="read_lines" for x in trace)
        if role=="B":
            assert not reads and not trace
        answerfile = d/"retry-submission.json" if (d/"retry-submission.json").is_file() else d/"submission.json"
        submission=load(answerfile)
        entries=load(d/"entries.json")
        records[role]=dict(reads=reads,model=model,answer=submission["answer"],evidence=submission["evidence"],
                           used_cards=[entries[k]["ref"] for k in submission["evidence"] if k in entries])
    save(out/"observations.json", dict(roles=records,from_empty=True,inventory_unchanged=True,
         cards=[dict(ref=r["source_ref"],quote=r["proposal"]["quote"]) for r in data["proposals"]]))


def live(out):
    sources()
    for name in ("A.txt","B.txt","freeze.json","grading-only.json"):
        shutil.copyfile(SEALED/"live"/name if name!="grading-only.json" else SEALED/name,out/name)
    with patch.object(suite,"observe",observe):
        funnel.run(out)


if __name__=="__main__":
    action, name = sys.argv[1:]
    directory = Path(name).resolve()
    if directory.parent!=BASE:
        raise ValueError("Use a fresh result folder in the project's trial directory.")
    directory.mkdir()
    {"exact":exact,"live":live}[action](directory)
