"""Replay an actual author's recorded delivery through the public host; measure paired costs.

Run from Windows through postgres-local.sh test. The consumer is always a fresh,
source-limited Terra session. The author replay is explicitly labelled and never
calls a model. The same replay can measure a separately frozen blind author's cost.
"""
from contextlib import closing, redirect_stdout
from collections import Counter
from pathlib import Path
from statistics import median
from types import SimpleNamespace
from unittest.mock import patch
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time

from isolated_reader import ROOT, host, reader

sys.path.insert(0, str(ROOT / "scripts"))
ARCHIVE = ROOT / ".local/tests/manual-only-tpiu-20261130/tpiu-timed/final"
NODE = "et6801.trace_tpiu"


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def events(folder, filename):
    return [json.loads(line) for line in (folder / filename).read_text(encoding="utf8").splitlines() if line]


def pg_base():
    trial = os.environ.get("ET_KERNEL_MANAGED_TRIAL", "")
    if not re.fullmatch("[0-9a-f]{8}", trial):
        raise RuntimeError("Run inside the disposable postgres-local.sh test volume")
    return ["wsl", "-d", "Ubuntu", "--", "env", "ET_KERNEL_MANAGED_TRIAL="+trial,
            "ET_KERNEL_TRIAL_ID="+trial, "ET_KERNEL_PG_INSTANCE=stage1"]


def pg_sql(statement):
    cmd = [*pg_base(), "bash", "scripts/postgres-local.sh", "psql", "-XqAt", "-d", "postgres", "-c", statement]
    return subprocess.check_output(cmd, encoding="utf8").strip()


def check_disk(out):
    directory = pg_sql("SHOW data_directory")
    trial = os.environ["ET_KERNEL_MANAGED_TRIAL"]
    if not directory.endswith("/.local/r/"+trial+"/stage1/volume/cluster/data"):
        raise RuntimeError("Expected this run's disposable disk, got " + directory)
    save(out/"disk.json", dict(trial=trial, data_directory=directory))


def implementation(out):
    paths=[Path(__file__), Path(__file__).with_name("isolated_reader.py"),
           ROOT/"adapters/project/manual_sources.py", ROOT/"adapters/project/manual_handoff.py", ROOT/"adapters/project/code_sources.py",
           ROOT/"adapters/project/run_codex.py", ROOT/"adapters/project/project_plugin.py", ROOT/"adapters/project/project_files.py",
           *sorted((ROOT/"crates/kernel-cli/src/postgres").glob("*.rs"))]
    save(out/"implementation.json", {p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
                                    for p in paths if p.is_file()})


def connect_to(cfg, db, catalog):
    args = cfg["kernel"]
    pos = args.index("bash")
    keep = [a for a in args[:pos] if a.startswith("ET_KERNEL_") and not a.startswith(
        ("ET_KERNEL_MANAGED_TRIAL=", "ET_KERNEL_TRIAL_ID=", "ET_KERNEL_PG_INSTANCE=", "ET_KERNEL_DATABASE=", "ET_KERNEL_MANUAL_DIR="))]
    return [*pg_base(), *keep, "ET_KERNEL_DATABASE="+db,
            "ET_KERNEL_MANUAL_DIR="+catalog.relative_to(ROOT).as_posix(), *args[pos:]]


def replay(cfg, source, destination):
    """Replace only Codex's archived stdout and final submission, keeping real hooks and PostgreSQL."""
    args = SimpleNamespace(config=cfg, task=source/"user.txt", output=destination, actor="author",
                           model="gpt-6.1-terra", effort="medium", sandbox="read-only", query_session=None)
    native = subprocess.run
    dispatches = []
    def recorded(command, **kwargs):
        if command[:2] != ["codex", "exec"]:
            return native(command, **kwargs)
        retry = bool(dispatches)
        out = Path(command[command.index("-o")+1])
        submission = "retry-submission.json" if retry else "submission.json"
        transcript = "retry-host.jsonl" if retry else "host.jsonl"
        shutil.copyfile(source/submission, out)
        kwargs["stdout"].write((source/transcript).read_bytes())
        dispatches.append(transcript)
        return subprocess.CompletedProcess(command, 0)
    with patch.object(host.subprocess, "run", recorded), redirect_stdout(io.StringIO()):
        status = host.run(args)
    if status or not dispatches:
        raise RuntimeError("Author replay did not complete: " + str(destination))
    phases = {p["phase"]:p["elapsed_ms"] for p in events(destination, "phases.jsonl")}
    result = load(destination/"result.json")
    calls = [e for e in events(destination,"kernel.jsonl") if e["request"]["op"]=="contribute"
             and e["request"].get("source_ref","").startswith("manual:")]
    return dict(post_delivery_ms=phases["finished"]-phases["agent_returned"],
                manual=result.get("manual_contribution",{}), live_author_model_calls=0,
                replays=dispatches, references=result["source_citations"],
                manual_refs=[r["request"]["source_ref"] for r in calls],
                receipts=[r["response"] for r in calls],
                db_ms=sum(r["response"].get("timing",{}).get("db_us",0) for r in calls)/1000)


def snapshot(cfg, directory):
    with closing(host.Kernel([*cfg["kernel"],"audit"],directory)) as kernel:
        return kernel.ask("current",node=next(iter(cfg["peripherals"])),limit=64)


def tpiu_controls(out, cfg, signed):
    from project_plugin import ProjectPlugin
    node=next(iter(cfg["peripherals"]))
    sha=signed["sha256"]
    calls=events(out/"A","kernel.jsonl")
    good=next(c["request"] for c in calls if c["request"]["op"]=="contribute"
              and c["request"].get("source_ref","").startswith("manual:")
              and "/p332-" in c["request"]["source_ref"] and "synchronization packet" in c["request"]["fact"])
    ref, quote=good["source_ref"],good["fact"]
    normalize=lambda text:" ".join(text.split())
    # A printed heading and lead-in can precede the body; check every body word
    # against the previously frozen source, and check the lead-in at its own lines.
    if not normalize(quote).endswith(normalize(signed["text"])):
        raise RuntimeError("Published Timed definition differs from the verified whole section")
    from project_files import read_lines
    source_path=signed["pdf"]
    context=read_lines(dict(path=source_path,page=332,start=17,count=17),{source_path})
    possible_quote=normalize(" ".join(text for _,text in context["lines"]))
    if not possible_quote.endswith(normalize(quote)):
        raise RuntimeError("Published quotation includes words outside the original passage and its lead-in")
    with closing(host.Kernel([*cfg["kernel"],"negative-controls"],out)) as kernel:
        cases={"partial_without_condition":(ref,"The first thing the trace port outputs after returning to normal trace is a synchronization packet."),
               "wrong_version":(ref.replace(sha,"0"*64,1),quote),
               "different_ip":(ref.replace("#"+node+"/","#et6801.other/"),quote)}
        rows={}
        for name,(locator,fact) in cases.items():
            try:
                rows[name]=kernel.ask("contribute",source_ref=locator,fact=fact)
            except ValueError as exc:
                rows[name]=dict(error=str(exc))
            if rows[name].get("status")=="linked":
                raise RuntimeError("Counterexample linked: "+name)
        alternate=dict(cfg,manual_pins={key:"0"*64 for key in cfg["manual_pins"]})
        retrieved=ProjectPlugin(alternate,kernel.ask).begin_nodes("TRACE_TPIU",[node])
        wrong_version=[v.get("ref","") for v in retrieved.values() if v.get("ref","").startswith("manual:")]
        if wrong_version:
            raise RuntimeError("Reader saw a different manual version")
        current=kernel.ask("current",node=node,limit=64)
        if current!=load(out/"after-A.json"):
            raise RuntimeError("Negative controls changed the public inventory")
    save(out/"controls.json",dict(cases=rows,reader_wrong_version_manual_cards=wrong_version,
                                  full_conditional_quote_matches_original=True,current_unchanged=True))


def settings(original, db, catalog, pins, workspace, writer):
    cfg = dict(original, workspace=str(workspace), manual_pins=pins)
    cfg["kernel"] = connect_to(cfg,db,catalog)
    if writer:
        cfg["manual_catalog"] = str(catalog)
    else:
        cfg.pop("manual_catalog",None)
        cfg["resources"] = []
    return cfg


def measured_pairs(out, source, producer, catalog, pins, count=5, expected_refs=None):
    """Alternating order, matched citations, fresh DB per arm and a same-DB repeat."""
    rows=[]
    for i in range(count):
        pair={}
        for label in (("off","on") if i%2==0 else ("on","off")):
            d=out/("pair-"+str(i+1)+"-"+label)
            d.mkdir()
            db="pair_"+str(i+1)+"_"+label
            pg_sql("CREATE DATABASE "+db)
            cfg=settings(producer,db,catalog,pins,out/"empty",True)
            if label=="off":
                cfg.pop("manual_catalog",None)
                cfg.pop("manual_pins",None)
            save(d/"A.json",cfg)
            pair[label]=replay(d/"A.json",source,d/"A")
            if label=="on":
                pair["repeat"]=replay(d/"A.json",source,d/"repeat")
        verify_pair_citations(pair)
        if pair["on"]["manual_refs"]!=pair["repeat"]["manual_refs"]:
            raise RuntimeError("Manual handoff changed during the repeat")
        if expected_refs is not None and set(pair["on"]["manual_refs"])!=set(expected_refs):
            raise RuntimeError("Replay differs from the observed engineering handoff")
        for label,expected in [("on","created"),("repeat","already_present")]:
            if not all(r.get("result",{}).get("receipt")==expected for r in pair[label]["receipts"]):
                raise RuntimeError("Unexpected receipt for "+label)
        pair["added_post_delivery_ms"]=pair["on"]["post_delivery_ms"]-pair["off"]["post_delivery_ms"]
        rows.append(pair)
        save(out/"pairs.json",rows)
    return summarize_pairs(out,rows)


def verify_pair_citations(pair):
    # Both arms replay the same recorded submission and reads. Enabling manual
    # handoff may additionally recover verified PDF citations from that answer.
    def group(references):
        other=[]
        pdf=Counter()
        for ref in references:
            if Path(ref["path"]).suffix.lower()==".pdf":
                pdf[json.dumps(ref,sort_keys=True)]+=1
            else:
                other.append(ref)
        return other,pdf
    off,off_pdf=group(pair["off"]["references"])
    on,on_pdf=group(pair["on"]["references"])
    if off!=on or off_pdf-on_pdf or pair["off"]["manual_refs"]:
        raise RuntimeError("Non-PDF citations changed, a verified PDF citation was lost, or the off arm wrote a manual card")


def summarize_pairs(out,rows):
    def hook_median(arm):
        durations=[(p[arm]["manual"] or {}).get("total_ms") for p in rows]
        if all(value is None for value in durations):
            return None
        if any(value is None for value in durations):
            raise RuntimeError("The same recorded delivery did not consistently enter the manual hook")
        return median(durations)
    wrote=bool(rows[0]["on"]["manual_refs"])
    result=dict(samples=len(rows),new_model_calls=0,manual_records_written=wrote,
                paired_extra_median_ms=median(p["added_post_delivery_ms"] for p in rows),
                first_hook_median_ms=hook_median("on"),
                repeat_hook_median_ms=hook_median("repeat"),
                db_first_median_ms=median(p["on"]["db_ms"] for p in rows) if wrote else None,
                db_repeat_median_ms=median(p["repeat"]["db_ms"] for p in rows) if wrote else None,
                contributions_per_first=len(rows[0]["on"]["manual_refs"]))
    save(out/"cost.json",result)
    return result


def tpiu(out):
    from manual_sources import register
    out.mkdir()
    empty=out/"empty"
    empty.mkdir()
    check_disk(out)
    implementation(out)
    source=ARCHIVE/"A"
    signed=load(ARCHIVE.parents[1]/"source-check.json")
    pdf=Path(signed["pdf"])
    catalog=out/"registered-manual"
    # All TPIU register and functional sections, taken from this edition's contents.
    scope=dict(node=NODE,name=pdf.name,path=str(pdf),sha256=signed["sha256"],pages=[[143,180],[322,333]],
               title="Arm CoreSight SoC-400 Technical Reference Manual (100536_0302_01_en)")
    start=time.perf_counter()
    pins=register(catalog,[scope])
    save(out/"registration.json",dict(source=scope,pins=pins,cold_ms=(time.perf_counter()-start)*1000))
    pg_sql("CREATE DATABASE tpiu_replay")
    for role in ("A","B"):
        cfg=settings(load(ARCHIVE/(role+".json")),"tpiu_replay",catalog,pins,empty,role=="A")
        save(out/(role+".json"),cfg)
        shutil.copyfile(ARCHIVE/(role+".txt"),out/(role+".txt"))
    producer=load(out/"A.json")
    before=snapshot(producer,out)
    save(out/"before.json",before)
    if before["proposals"]:
        raise RuntimeError("Nonempty starting inventory")
    first=replay(out/"A.json",source,out/"A")
    save(out/"first.json",first)
    after_author=snapshot(producer,out)
    save(out/"after-A.json",after_author)
    with (out/"B.stdout").open("w",encoding="utf8") as log,redirect_stdout(log):
        status=reader(out,"B",out/"B")
    if status:
        raise RuntimeError("Fresh B failed")
    after_reader=snapshot(producer,out)
    save(out/"after-B.json",after_reader)
    if after_reader!=after_author or list(empty.iterdir()) or load(out/"B/result.json")["file_reads"]:
        raise RuntimeError("Reader was not isolated")
    print("Fresh B completed. Output: "+str(out/"B/result.json"),flush=True)
    if not first["manual_refs"]:
        raise RuntimeError("Author replay yielded no manual records")
    tpiu_controls(out,producer,signed)
    measured_pairs(out,source,producer,catalog,pins,expected_refs=first["manual_refs"])


def measure_saved_holdout(original,out):
    """Restore the frozen project inputs on a disposable disk without rerunning either model."""
    from manual_sources import register
    from code_sources import register as register_code
    out.mkdir()
    (out/"empty").mkdir()
    check_disk(out)
    cfg=load(original/"A.json")
    frozen=load(original/"freeze.json")
    pdf,svd,driver,test=map(Path,cfg["resources"])
    for path in (pdf,svd,driver,test):
        if hashlib.sha256(path.read_bytes()).hexdigest()!=frozen["sources"][str(path)]:
            raise ValueError("Frozen input changed: "+str(path))
    node=next(iter(cfg["peripherals"]))
    scratch=ROOT/".local/r"/os.environ["ET_KERNEL_MANAGED_TRIAL"]
    manual,code,svds=(scratch/name for name in ("manual","code","svd"))
    pages=frozen.get("manual_chapter_ranges") or [frozen["manual_chapter_pages"]]
    title=frozen.get("manual_title") or "Arm Cortex-M7 Processor Technical Reference Manual r1p2, DDI 0489F"
    pins=register(manual,[dict(node=node,name=pdf.name,path=str(pdf),sha256=frozen["sources"][str(pdf)],
                               pages=pages,title=title)])
    code_pins=register_code(code,[dict(node=node,kind=k,name=p.name,path=str(p),sha256=frozen["sources"][str(p)])
                                  for k,p in (("driver",driver),("test",test))])
    if pins!=cfg["manual_pins"] or code_pins!=cfg["code_pins"]:
        raise ValueError("Restored pins differ from the frozen project")
    def relative(p):
        return p.relative_to(ROOT).as_posix()
    svd_arg="/mnt/"+svd.drive[0].lower()+svd.as_posix()[2:]
    subprocess.run([*pg_base(),"ET_KERNEL_SVD_DIR="+relative(svds),"bash","scripts/postgres-local.sh",
                    "register-svd",svd_arg],check=True,stdout=subprocess.DEVNULL)
    cfg.update(code_catalog=str(code),svd_catalog=str(svds))
    cfg["kernel"]=[("ET_KERNEL_SVD_DIR="+relative(svds) if v.startswith("ET_KERNEL_SVD_DIR=") else
                    "ET_KERNEL_CODE_DIR="+relative(code) if v.startswith("ET_KERNEL_CODE_DIR=") else v)
                   for v in cfg["kernel"]]
    refs=[c["request"]["source_ref"] for c in events(original/"A","kernel.jsonl")
          if c["request"]["op"]=="contribute" and c["request"].get("source_ref","").startswith("manual:")]
    measured_pairs(out,original/"A",cfg,manual,pins,expected_refs=refs)


if __name__=="__main__":
    out=Path(sys.argv[-1]).resolve()
    if not out.is_relative_to(ROOT/".local/tests"):
        raise ValueError("Use a new project-local evidence directory")
    if len(sys.argv)==4 and sys.argv[1]=="cost-only":
        measure_saved_holdout(Path(sys.argv[2]).resolve(),out)
    elif len(sys.argv)==2:
        tpiu(out)
    else:
        raise SystemExit("Use OUT or cost-only SAVED_HOLDOUT OUT")
