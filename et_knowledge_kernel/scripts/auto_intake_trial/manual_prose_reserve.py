"""Predeclare a second independent case using the mixed-source trial runner."""
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess
import sys
from unittest.mock import patch
import xml.etree.ElementTree as ET

import pymupdf

import manual_prose_holdout as trial


IP = "SCB"
NODE = "et6801.scb"
AUTHOR = ("请核对所列四份资料，评审 ET6801 SCB 的一级缓存启用流程。有人建议在启动时"
          "直接打开使能位，省去前面的维护操作。请说明这个建议是否可取、什么前提下有影响、"
          "会有什么后果，以及现有 CACHE_1 性能用例能证明到哪一步。给出依据，供下位维护者复查。")
READER = ("ET6801 SCB 的启动代码能直接使能一级指令或数据缓存吗？我需要知道适用条件、"
          "跳过准备工作的具体风险，以及性能用例能不能当成板上已验证这种风险的证据。")


def inputs():
    doc, svd, _, _ = ORIGINAL_INPUTS()
    return [doc, svd, trial.SDK/"DFP/Drivers/CMSIS/Core/Include/cachel1_armv7.h",
            trial.SDK/"DFP/Test/FPGATest/core/cache_fpga_test.c"]


ORIGINAL_INPUTS = trial.inputs


def freeze(out):
    aliases = (r"(?<![a-z0-9_])SCB(?![a-z0-9_])|SCB_(?:CCR|(?:Enable|Disable|Invalidate|Clean)[DI]Cache)"
               r"|系统控制块|\bCACHE_[123]\b|(?<![a-z])(?:I-?Cache|D-?Cache|L1 cache)\b|一级[指令数据高速]*缓存")
    query = ["rg", "--files", "--no-ignore", ".local/tests"]
    for pat in ("user.txt","task.txt","task-*.txt","A.txt","B.txt","prompt.txt"):
        query += ["-g",pat]
    prompts = [Path(p) for p in subprocess.check_output(query, cwd=trial.ROOT, encoding="utf8").splitlines()]
    reports = list((trial.ROOT/"docs").rglob("*.md"))
    matcher = re.compile(aliases, re.I)
    hits = [str(p) for p in [*(trial.ROOT/p for p in prompts),*reports] if matcher.search(p.read_text("utf8",errors="replace"))]
    if hits:
        raise RuntimeError("Previously sampled: "+str(hits))
    doc,svd,driver,test=inputs()
    ip=next(p for p in ET.parse(svd).findall(".//peripheral") if p.findtext("name")==IP)
    reg=next(r for r in ip.iter("register") if r.findtext("name")=="CCR")
    with pymupdf.open(doc) as manual:
        chapters=[s for s in manual.get_toc() if s[0]==1]
        ch=next(i for i,s in enumerate(chapters) if s[1].strip()=="Initialization")
        scope=[chapters[ch][2],chapters[ch+1][2]-1]
        page=next(p for p in manual if "invalidated before they are enabled in software, otherwise" in p.get_text(sort=True))
        lines=page.get_text(sort=True).splitlines()
        end=next(i for i,s in enumerate(lines) if "UNPREDICTABLE behavior can occur" in s)
        quote=" ".join(" ".join(lines[end-1:end+1]).split())
        truth=dict(page=page.number+1,lines=[end,end+1],quote=quote,
                   minimum="If the implementation has L1 D or I cache, invalidate before software enable; skipping can cause UNPREDICTABLE behavior. CACHE_1 measures timing with ordinary enable/disable, no omission experiment or board evidence.",
                   manual_source_required=True, negative_claim_requires_source_boundary=True)
    out.mkdir()
    trial.save(out/"prior-coverage.json",dict(engineering_prompts_scanned=len(prompts),reports_scanned=len(reports),aliases=aliases,hits=hits))
    trial.save(out/"grading-only.json",truth)
    (out/"A.txt").write_text(AUTHOR+"\n"+"\n".join("`"+p.as_posix()+"`" for p in inputs()), encoding="utf8")
    (out/"B.txt").write_text(READER,encoding="utf8")
    trial.save(out/"freeze.json",dict(utc=datetime.now(timezone.utc).isoformat(),ip=IP,model="gpt-6.1-terra",
        effort="medium",manual_chapter_pages=scope,register=reg.findtext("name"),
        svd_cache_fields={f.findtext("name"):f.findtext("description") for f in reg.iter("field") if f.findtext("name") in ("IC","DC")},
        sources={str(p):trial.sha(p) for p in (doc,svd,driver,test)},
        harness_at_freeze=trial.sha(Path(__file__)),
        input_sha256={key:trial.sha(out/key) for key in ("A.txt","B.txt","prior-coverage.json","grading-only.json")}))


if __name__ == "__main__":
    action,dest=sys.argv[1:]
    out=Path(dest).resolve()
    if out.parent!=trial.TESTS or not out.name.startswith("manual-prose-reserve-"):
        raise ValueError("Use a dedicated project-local reserve trial directory")
    if action=="freeze":
        freeze(out)
    elif action=="run":
        with patch.multiple(trial,IP=IP,NODE=NODE,inputs=inputs):
            trial.run(out)
    else:
        raise SystemExit("use freeze or run")
