"""Replay the four archived CPU0 deliveries at the normal project host, on a disposable database."""
import argparse
from contextlib import closing, redirect_stdout
import hashlib
import io
from pathlib import Path
import runpy
import subprocess
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from isolated_reader import ROOT, host
from manual_prose_replay import check_disk, events, load, pg_base, save
from query_search_tool import search

NODE = "et6801.cpu0"
FIELD = "CPU0.TSCLKCHANGE.M7_TSCLKCHANGE"
TOPIC = "CPU0 时钟通知寄存器的使用场合、通知和清除。"


def replay(config, task, archived, response, folder, *, draft=None):
    args = SimpleNamespace(config=config, task=task, output=folder, actor=archived.parent.name,
                           model="gpt-6.1-terra", effort="medium", sandbox="read-only", query_session=None)
    native = subprocess.run
    dispatches = []

    def use_original(command, **kwargs):
        if command[:2] != ["codex", "exec"]:
            return native(command, **kwargs)
        if dispatches:
            raise ValueError("Unexpected request to rerun the archived author")
        save(Path(command[command.index("-o")+1]), response)
        kwargs["stdout"].write((archived/"events.jsonl").read_bytes())
        dispatches.append(True)
        return subprocess.CompletedProcess(command, 0)

    with patch.object(host.subprocess, "run", use_original), redirect_stdout(io.StringIO()):
        status = host.run(args,feature_draft=draft) if draft is not None else host.run(args)
    if status or dispatches != [True]:
        raise ValueError("Archived delivery could not be processed", folder, status)
    return load(folder/"result.json")


def exercise(archive, output, binary, expect_missing=False):
    output.mkdir(parents=True, exist_ok=False)
    check_disk(output)
    trial = load(output/"disk.json")["trial"]
    catalog = ROOT/".local"/"r"/trial/"cpu0-catalog"
    pack = load(archive/"ip3/public.json")
    svd = Path(pack["sources"][0])
    meta = runpy.run_path(str(ROOT/"scripts/register-svd.py"))["register"](svd, catalog)
    pin = "svd:sha256:" + load(archive/"freeze.json")["sources"][str(svd)]
    assert meta["source"] == pin and meta["active"]
    version = catalog / pin.split(":")[-1]
    shard = load(version/"index.json")["peripherals"]["CPU0"]
    expected_quote = load(version/f"{shard}.json")[FIELD.split(".", 1)[1]]["字段说明"]
    seed = output/"seed.json"
    save(seed, [dict(id="et6801", label="ET6801"), dict(id=NODE, parent="et6801", label="CPU0")])
    workspace = output/"empty"
    workspace.mkdir()
    task = output/"task.txt"
    question = next(q["text"] for q in pack["questions"] if q["id"] == "q4")
    task.write_text(pack["intro"] + "\n" + question + "\n按需参考下列已提供的项目资料\n" +
                    "\n".join(pack["sources"]), encoding="utf8")
    sql = [*pg_base(),"bash","scripts/postgres-local.sh","psql","-At","-d","postgres","-c"]
    reports = []
    worlds = sorted((archive/"runs").glob("ip3_*/author"))
    if len(worlds) != 4:
        raise ValueError("Expected both original arms and both replicates")
    for idx, archived in enumerate([*worlds, worlds[0]]):
        negative = idx == len(worlds)
        world = "no-citation" if negative else archived.parent.name
        case = output/world
        case.mkdir()
        db = "condition_" + uuid4().hex
        subprocess.run([*sql, "CREATE DATABASE "+db], check=True, capture_output=True)
        binary_args = (["run", binary.relative_to(ROOT).as_posix(), seed.relative_to(ROOT).as_posix(),"--postgres"]
                       if binary else ["agent",seed.relative_to(ROOT).as_posix()])
        command = [*pg_base(), "ET_KERNEL_DATABASE="+db,
                   "ET_KERNEL_SVD_DIR="+catalog.relative_to(ROOT).as_posix(),
                   "bash","scripts/postgres-local.sh",*binary_args]
        config = dict(kernel=command, workspace=str(workspace),project="ET6801",source=pin,
                      peripherals={NODE:"CPU0"},resources=pack["sources"],svd_catalog=str(catalog))
        save(case/"config.json", config)
        answer = next(a for a in load(archived/"original.json")["answers"] if a["question_id"] == "q4")
        response = dict(answer=answer["answer"],evidence=[] if negative else answer["evidence"])
        result = replay(case/"config.json", task, archived, response, case/"A")
        if result["warnings"]:
            raise ValueError(result["warnings"])
        with closing(host.Kernel([*command, "B"],case)) as kernel:
            reader = dict(source=pin,peripherals={NODE:"CPU0"},resources=[])
            query = search(reader,kernel,NODE,TOPIC,case,"db-only")
            raw = kernel.ask("current",node=NODE,limit=64)
        assert all(row.get("kind")=="knowledge" for row in query["records"].values())
        save(case/"readback.json",query)
        save(case/"current.json",raw)
        records = list(query["records"].values())
        if negative or expect_missing:
            assert not records, (world, records)
        else:
            item, = records
            assert item["ref"]==pin+"#"+FIELD and item["text"].endswith(expected_quote), item
        phases = {e["phase"]:e["elapsed_ms"] for e in events(case/"A","phases.jsonl")}
        calls = [e for e in events(case/"A","kernel.jsonl") if e["request"]["op"] == "contribute"]
        reports.append(dict(world=world,archive=str(archived.relative_to(ROOT)),db=db,negative=negative,
                            answer=response["answer"],references=response["evidence"],
                            source_hash=hashlib.sha256((archived/"original.json").read_bytes()).hexdigest(),
                            stored=len(records),receipts=[c["response"] for c in calls],
                            handoff=result["handoff"],post_delivery_ms=round(phases["finished"]-phases["agent_returned"],2)))
    save(output/"summary.json",reports)
    print([(row["world"],row["stored"]) for row in reports])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--binary",type=Path,help="Previously built project-local kernel to hold the database code fixed")
    parser.add_argument("--expect-missing",action="store_true",help="Verify the archived pre-fix behavior")
    cli=parser.parse_args()
    exercise(cli.archive.resolve(),cli.output.resolve(),cli.binary.resolve() if cli.binary else None,cli.expect_missing)
