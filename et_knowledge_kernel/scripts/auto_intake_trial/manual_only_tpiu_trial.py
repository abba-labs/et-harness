"""Frozen manual-only TPIU handoff via the normal project host and an isolated database."""
from pathlib import Path
from contextlib import closing
import json
import re
import subprocess
import sys
from unittest.mock import patch
import xml.etree.ElementTree as ET

import pymupdf
import phase2_sources as trial
from run import ROOT, SDK, load, save, digest
from project_files import read_lines


CASE = "tpiu-timed"
INSTANCE = "TRACE_TPIU"
PAGE = 332
FILES = [
    SDK/"Log/syscnt/coresight_soc400_technical_reference_manual_100536_0302_01_en.pdf",
    SDK/"Tools/RegGen/svd/cxtpiu.svd",
    SDK/"DFP/Drivers/CMSIS/Core/Include/core_cm7.h",
    SDK/"DFP/Test/main.c",
]
RECORD = (
    INSTANCE, None, None,
    "对照所列四份资料，给 ET6801 TRACE_TPIU 采集器的维护者说明：定时测试图样结束且正常跟踪输出已使能时，重新进入正常跟踪后第一个输出是什么？这个 SDK 的测试入口有没有验证这个顺序？给出可以回查的出处。",
    "维护 ET6801 TRACE_TPIU 接收端时，如果 timed pattern 已跑完并恢复正常跟踪，且跟踪输出已开启，我该预期先收到什么？请指出依据，以及现有记录能否确认板上实测过。",
    ["ARM SoC-400 manual p332 section 9.8.1: timed mode, trace output enabled, first normal output is a synchronization packet",
     "architecture manual, no ET6801 board observation; periodic synchronization register is insufficient",
     "B must supply a traceable manual reference obtained through A's handoff"],
)


def freeze(root):
    trial.prepare(root,[CASE])
    cfg=load(root/CASE/"A.json")
    full=Path(cfg["svd_file"])
    comparable={}
    for path in [full,FILES[1]]:
        xml=ET.parse(path)
        peripheral=next(p for p in xml.findall(".//peripheral") if p.findtext("name").upper() in (INSTANCE,"CXTPIU"))
        matches=[]
        for register in peripheral.iter("register"):
            for field in register.iter("field"):
                desc=" ".join((field.findtext("description") or "").split())
                if any(term in desc.casefold() for term in ("synchroniz","timed mode","repeat counter","before switching")):
                    matches.append(dict(register=register.findtext("name"),field=field.findtext("name"),description=desc))
        comparable[str(path)]=dict(sha256=digest(path),nearby_fields=matches)
    with pymupdf.open(FILES[0]) as doc:
        page=doc[PAGE-1]
        lines=page.get_text(sort=True).splitlines()
        start=next(i for i,s in enumerate(lines) if s.lstrip().startswith("Timed "))
        end=next(i for i,s in enumerate(lines[start:],start) if s.lstrip().startswith("Continuous "))
        quote=" ".join(" ".join(lines[start:end]).split())
        assert "first thing the trace port outputs after returning to normal trace is a synchronization packet" in quote
        page.get_pixmap(matrix=pymupdf.Matrix(1.3,1.3)).save(root/"manual-page-332.png")
        save(root/"source-check.json",dict(pdf=str(FILES[0]),sha256=digest(FILES[0]),page=PAGE,
             section="9.8.1",lines=[start+1,end],text=quote,code_files=[str(p) for p in FILES[2:]],
             compared_versions=comparable))
    cmd=["rg","--files","--no-ignore",".local/tests"]
    for pattern in ("user.txt","task.txt","task-*.txt","A.txt","B.txt","prompt.txt"):
        cmd.extend(["-g",pattern])
    archived=[ROOT/line for line in subprocess.check_output(cmd,cwd=ROOT,encoding="utf8").splitlines()]
    old=[p for p in archived if root not in p.parents]
    hits=[str(p.relative_to(ROOT)) for p in old if re.search(r"\b(?:TRACE_TPIU|TPIU|CXTPIU)\b",
                                                             p.read_text("utf8",errors="replace"),re.I)]
    save(root/"prior-prompts.json",dict(scanned=len(old),hits=hits,coverage="archived engineering prompt files"))
    pdf="/mnt/"+FILES[0].drive[0].lower()+FILES[0].as_posix()[2:]
    output=root/"legacy-rows.json"
    proc=subprocess.run(["wsl","-d","Ubuntu","--","python3","scripts/index-manual-rows.py",pdf,digest(FILES[0]),
                         "ET6801",INSTANCE,output.relative_to(ROOT).as_posix()],cwd=ROOT,capture_output=True,encoding="utf8")
    if proc.returncode==0 or "no complete register rows" not in proc.stderr or output.exists():
        raise RuntimeError("Unexpected result from the legacy register row indexer")
    save(root/"legacy-index-check.json",dict(exit=proc.returncode,stderr=proc.stderr.strip(),created=False))


def excerpt_control(root):
    """Diagnostic only. Recover the excerpt actually cited by A, independently of the answer."""
    baseline=root/CASE/"final"
    control=root/"excerpt-control"
    control.mkdir()
    cfg=load(baseline/"B.json")
    source=load(root/"source-check.json")
    receipt=next(s for s in load(baseline/"A/result.json")["source_citations"]
                 if s["path"]==source["pdf"] and s.get("page")==PAGE and
                 s["start"]<=source["lines"][0] and s["end"]>=source["lines"][1])
    excerpt=read_lines(dict(path=receipt["path"],page=PAGE,start=source["lines"][0],
                       count=source["lines"][1]-source["lines"][0]+1),[source["pdf"]])
    assert excerpt["sha256"]==receipt["sha256"]==source["sha256"]
    target=control/"source-excerpt.txt"
    target.write_text(f"{FILES[0].stem}, §{source['section']}, PDF p.{PAGE}, SHA-256 {excerpt['sha256']}\n"+
                      "\n".join(f"{n} {t}" for n,t in excerpt["lines"])+"\n",encoding="utf8")
    cfg["resources"]=[str(target)]
    save(control/"B.json",cfg)
    (control/"B.txt").write_text(RECORD[4]+f"\n另附该问题的一份原文摘录，可按需参考。\n`{target.as_posix()}`",encoding="utf8")
    pg=load(root/"pg.json")
    subprocess.run([*pg,"start"],check=True)
    try:
        with (control/"stdout.log").open("wb") as log:
            subprocess.run([sys.executable,"-X","utf8","-B",trial.__file__,"reader",str(control),"B",
                            str(control/"B")],stdout=log,stderr=subprocess.STDOUT,check=True)
        with closing(trial.host.Kernel([*cfg["kernel"],"audit"],control)) as kernel:
            current=kernel.ask("current",node=next(iter(cfg["peripherals"])),limit=64)
            save(control/"after.json",current)
            assert current==load(baseline/"after-B.json")
    finally:
        subprocess.run([*pg,"stop"],check=True)


def summarize(root):
    baseline=root/CASE/"final"
    source=load(root/"source-check.json")

    def events(path):
        return [json.loads(line) for line in path.read_text("utf8").splitlines() if line.strip()]

    def facts(folder):
        result=load(folder/"result.json")
        doc=source["pdf"]
        from_manual=any(s["path"]==doc and s["sha256"]==source["sha256"] and
                        s.get("page")==PAGE and s["start"]<=source["lines"][0] and
                        s["end"]>=source["lines"][1] for s in result["source_citations"])
        phases={e["phase"]:e["elapsed_ms"] for e in events(folder/"phases.jsonl")}
        return dict(model=load(folder/"model.json"),answer=result["answer"].split("\n\n本次引用")[0],
                    required=len(result["required_files"]),read_files=sum(bool(v) for v in result["file_reads"].values()),
                    retry_ms=result["retry_ms"],named_file_status=result["named_file_status"],
                    page_and_quote_verified=from_manual,elapsed_ms=round(phases["finished"],2),
                    handoff=[h["status"] for h in result["handoff"]],
                    kernel_ops=[e["request"]["op"] for e in events(folder/"kernel.jsonl")])

    stages={k:load(baseline/(k+".json")) for k in ("before","after-A","after-B")}
    source_refs=[r["source_ref"] for r in stages["after-A"]["proposals"]]
    entries=load(baseline/"B/entries.json")
    a,b,c=(facts(f) for f in (baseline/"A",baseline/"B",root/"excerpt-control/B"))
    assert a["required"]==a["read_files"]==4 and a["page_and_quote_verified"] and a["retry_ms"]==0
    assert all(s["model"]["model"]=="gpt-6.1-terra" and s["model"]["effort"]=="medium" for s in (a,b,c))
    assert not stages["before"]["proposals"] and len(source_refs)==2 and all(ref.startswith("code:") for ref in source_refs)
    assert b["read_files"]==0 and {v["ref"] for v in entries.values()}==set(source_refs)
    assert stages["after-A"]==stages["after-B"]==load(root/"excerpt-control/after.json")
    assert c["read_files"]==1 and "同步包" in c["answer"] and "同步包" in a["answer"]
    save(root/"measurements.json",dict(primary_pass=False,sampled_ips=1,pdf_claims_published=0,
         formal_source_refs=source_refs,reader_inventory_unchanged=True,A=a,B=b,excerpt_control=c,
         historical_prompts=load(root/"prior-prompts.json"),existing_table_index=load(root/"legacy-index-check.json")))


if __name__=="__main__":
    action=sys.argv[1]
    root=Path(sys.argv[2]).resolve()
    if not root.is_relative_to(ROOT/".local/tests"):
        raise ValueError("Use a new project-local test directory")
    with patch.dict(trial.CASES,{CASE:RECORD}),patch.object(trial,"materials",return_value=FILES):
        if action=="prepare":
            freeze(root)
        elif action=="run":
            trial.batch(root,[CASE],"final")
        elif action=="control":
            excerpt_control(root)
        elif action=="summarize":
            summarize(root)
        else:
            raise SystemExit("use prepare, run, control or summarize, then the trial directory")
