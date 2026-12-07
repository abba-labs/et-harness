"""Run an independent database-only consumer with just manual contribution switched off."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys

from isolated_reader import ROOT
from manual_prose_replay import check_disk, connect_to, events, load, pg_sql, replay, save, snapshot


def source_texts(current):
    """Database-generated proposal IDs may differ between stores; compare facts including multiplicity."""
    rows = current["proposals"]
    if len(rows) >= 64:
        raise RuntimeError("The inventory may exceed the current snapshot limit")
    return sorted((r["source_ref"], r["proposal"]["node"], r["proposal"]["quote"]) for r in rows)


def run(out):
    out = Path(out).resolve()
    if out.parent != ROOT/".local/tests":
        raise ValueError("Expected a frozen project-local trial")
    output = out/"without-manual"
    output.mkdir()
    check_disk(output)
    if load(output/"disk.json") != load(out/"disk.json"):
        raise RuntimeError("The positive and negative cases must run on the same disposable disk")

    writer, consumer = load(out/"A.json"), load(out/"B.json")
    if (len(writer["peripherals"]) != 1 or writer["peripherals"] != consumer["peripherals"]
            or consumer["resources"] or any(k in consumer for k in ("code_catalog", "svd_file", "svd_catalog"))):
        raise ValueError("Expected one IP and a database-only consumer")
    positive = load(out/"after-A.json")
    if positive != load(out/"after-B.json") or positive != snapshot(writer,output):
        raise RuntimeError("Positive inventory changed since the author finished")
    positive_cards = source_texts(positive)
    other_cards = [row for row in positive_cards if not row[0].startswith("manual:")]
    empty = output/"empty-workspace"
    empty.mkdir()
    # The kernel reads active.json even for a current query against an empty store.
    # Only the host creates manual submissions; both hosts lose their pins below.
    catalog = Path(writer["manual_catalog"])
    db = "without_manual_"+hashlib.sha256(out.name.encode()).hexdigest()[:12]
    pg_sql("CREATE DATABASE "+db)
    for cfg in (writer, consumer):
        cfg["kernel"] = connect_to(cfg, db, catalog)
        cfg.pop("manual_catalog",None)
        cfg.pop("manual_pins",None)
    consumer["workspace"] = str(empty)
    save(output/"A.json",writer)
    save(output/"B.json",consumer)
    shutil.copyfile(out/"B.txt",output/"B.txt")

    before = snapshot(writer,output)
    save(output/"before.json",before)
    if before["proposals"]:
        raise RuntimeError("Negative control started with previously published cards")
    receipt = replay(output/"A.json",out/"A",output/"A")
    save(output/"A-replay.json",receipt)
    after_author = snapshot(writer,output)
    save(output/"after-A.json",after_author)
    actual = source_texts(after_author)
    comparison = dict(positive_manual_refs=[ref for ref,_,_ in positive_cards if ref.startswith("manual:")],
                      identical_nonmanual_cards=actual==other_cards, positive_nonmanual=other_cards,
                      negative_cards=actual, negative_code_refs=[ref for ref,_,_ in actual if ref.startswith("code:")],
                      manual_writes=receipt["manual_refs"], original_positive_evidence_dir=str(out))
    save(output/"inventory-comparison.json",comparison)
    if actual!=other_cards or receipt["manual_refs"]:
        raise RuntimeError("Withholding manual contribution changed another card or published a manual")

    with (output/"B.stdout").open("wb") as stdout, (output/"B.stderr").open("wb") as stderr:
        cmd = [sys.executable, "-X", "utf8", "-B", str(Path(__file__).with_name("isolated_reader.py")),
               str(output), "B", str(output/"B")]
        process = subprocess.run(cmd, cwd=ROOT, stdout=stdout, stderr=stderr)
    save(output/"B-exit.json",{"exit":process.returncode})
    if process.returncode:
        raise RuntimeError("Independent consumer failed; see B.stderr")
    b = output/"B"
    after_reader = snapshot(consumer,output)
    save(output/"after-B.json",after_reader)
    available = load(b/"entries.json")
    submission = load(b/"submission.json")
    result = load(b/"result.json")
    delivered = [entry["ref"] for entry in available.values()]
    invocations = [event["item"] for trace in b.glob("*host.jsonl") for event in events(b,trace.name)
                   if event.get("type")=="item.completed" and event["item"]["type"] in
                   ("web_search","command_execution","file_change","mcp_tool_call")]
    unknown = [key for key in submission["evidence"] if key not in available]
    known = {row[0] for row in actual}
    model = load(b/"model.json")
    report = dict(database=db,model=model,fresh_reader=True,manual_ingestion_enabled=False,
                  source_files_read=result["file_reads"],tool_calls=invocations,supplied_refs=delivered,
                  cited_refs=[available[k]["ref"] for k in submission["evidence"] if k in available],
                  unknown_citations=unknown,answer=submission["answer"],store_unchanged=after_author==after_reader,
                  user_task_identical=(out/"B/user.txt").read_bytes()==(b/"user.txt").read_bytes(),
                  only_database_cards=all(e["kind"]=="knowledge" and e["ref"] in known for e in available.values()),
                  workspace_empty=not any(empty.iterdir()),original_manual_cards=len(comparison["positive_manual_refs"]),
                  code_cards=len(comparison["negative_code_refs"]),initial_positive_preserved=True)
    save(output/"observation.json",report)
    if (report["source_files_read"] or invocations or not report["only_database_cards"] or not report["workspace_empty"]
            or not report["store_unchanged"] or not report["user_task_identical"]
            or model!={"model":"gpt-6.1-terra","effort":"medium","actor":"consumer"}):
        raise RuntimeError("Independent reader failed isolation or inventory checks; see observation.json")
    return report
