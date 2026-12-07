"""Freeze the unseen ATB funnel task before running the real isolated A/B host."""
from datetime import datetime, timezone
from pathlib import Path
import re
import shutil
import subprocess
import sys
from unittest.mock import patch
import xml.etree.ElementTree as ET

import pymupdf

import manual_prose_holdout as suite


IP = "TRACE_FUNNEL"
NODE = "et6801.trace_funnel"
TITLE = "Arm CoreSight SoC-400 Technical Reference Manual 100536_0302_01_en"
AUTHOR = (
    "请核对列出的四份工程资料，给 ET6801 TRACE_FUNNEL 的集成评审写个短结论。"
    "我们准备串接两级跟踪汇聚模块，连接图只画了两级端口直接相连，"
    "现有 SDK 又有 SWO 初始化。这些足够签收吗？请说明连接前提、违反时的具体风险，"
    "以及这些工程材料实际验证到了哪一步，给出可复查的出处。"
)
CONSUMER = (
    "ET6801 TRACE_FUNNEL 后面再接一级相同的跟踪模块，两级之间需要满足什么连接要求？"
    "如果直接接有什么具体隐患，当前工程记录能证明板上已验证过这种连接吗？"
)


def inputs():
    return [suite.SDK/"Log/syscnt/coresight_soc400_technical_reference_manual_100536_0302_01_en.pdf",
            suite.SDK/"Tools/RegGen/ET6801.svd",suite.SDK/"DFP/Drivers/CMSIS/Device/Include/et68p65.h",
            suite.SDK/"DFP/Test/main.c"]


def coverage():
    query = ["rg","--files","--no-ignore",".local/tests"]
    for pat in ("user.txt","task.txt","task-*.txt","A.txt","B.txt","prompt.txt"):
        query += ["-g",pat]
    prompts = [suite.ROOT/r for r in subprocess.check_output(query,cwd=suite.ROOT,encoding="utf8").splitlines()
               if not any(part.startswith("scb-warning-holdout-") for part in Path(r).parts)]
    reports = list((suite.ROOT/"docs").rglob("*.md"))
    aliases = r"funnel|跟踪(?:汇聚|漏斗)|跟踪聚合器|跟踪合路器"
    matcher = re.compile(aliases,re.I)
    hits = [p.relative_to(suite.ROOT).as_posix() for p in [*prompts,*reports]
            if matcher.search(p.read_text(encoding="utf8",errors="replace"))]
    if hits:
        raise ValueError("Prior author/reader task or report matched: "+str(hits))
    return dict(engineering_prompts_scanned=len(prompts),reports_scanned=len(reports),aliases=aliases,hits=hits,
                scope="No prior targeted engineering task. The CoreSight manual and test main.c also served the earlier unrelated TPIU question.")


def freeze(out):
    prior = coverage()
    pdf,svd,header,test = inputs()
    ip = next(p for p in ET.parse(svd).findall(".//peripheral") if p.findtext("name")==IP)
    with pymupdf.open(pdf) as doc:
        toc = doc.get_toc()
        ranges = []
        headings = []
        for i,(level,title,page) in enumerate(toc):
            if not re.search(r"^.*:\s+(?:ATB(?: trace)? funnel(?: registers| signals)?)$",title):
                continue
            following = next((entry for entry in toc[i+1:] if entry[0]<=level), None)
            end = len(doc) if following is None else max(page,following[2]-1)
            if following and following[2]>page:
                boundary=doc[following[2]-1].get_text(sort=True).splitlines()
                if any("funnel" in line.lower() and "(continued)" in line.lower() for line in boundary[:12]):
                    end=following[2]
            ranges.append([page,end])
            headings.append(title)
        if len(ranges)!=4:
            raise RuntimeError("Review the manual contents before running: "+str(headings))
        phrase = "avoid combinatorial timing loops"
        equivalent = []
        for lo,hi in ranges:
            for page in range(lo,hi+1):
                lines = doc[page-1].get_text(sort=True).splitlines()
                for line,content in enumerate(lines,1):
                    if phrase not in content.lower():
                        continue
                    start=line
                    while start>1 and lines[start-2].strip():
                        start-=1
                    quote=" ".join(" ".join(lines[start-1:line]).split())
                    equivalent.append(dict(page=page,lines=[start,line],quote=quote))
    if not equivalent:
        raise ValueError("Expected condition not found in this manual edition")
    target=equivalent[0]
    truth=dict(**target, equivalent_locations=equivalent,
               minimum="For cascaded ATB funnels (combinatorial block), a forward, reverse or full register slice between stages is compulsory to prevent combinatorial timing loops. The SDK configures a funnel slave port in SWO_Init but does not validate cascaded physical wiring or timing on ET6801.",
               semantic_grading="Accept an equivalent registered manual passage from the same edition, even at another page or with other wording. One or more of the valid register slice alternatives may be given as long as the answer does not exclude other permitted choices. The cascade condition, required interstage register slice, combinatorial timing loop consequence and engineering evidence boundary are required.",
               manual_source_required=True,negative_claim_requires_source_boundary=True)
    out.mkdir()
    suite.save(out/"grading-only.json",truth)
    suite.save(out/"prior-coverage.json",prior)
    (out/"A.txt").write_text(AUTHOR+"\n"+"\n".join("`"+p.as_posix()+"`" for p in inputs()),encoding="utf8")
    (out/"B.txt").write_text(CONSUMER,encoding="utf8")
    suite.save(out/"freeze.json", dict(utc=datetime.now(timezone.utc).isoformat(),model="gpt-6.1-terra",
        effort="medium",ip=IP,manual_title=TITLE,chapter_headings=headings,manual_chapter_ranges=ranges,
        manual_chapter_pages=ranges[0],base_address=ip.findtext("baseAddress"),
        sources={str(p):suite.sha(p) for p in [pdf,svd,header,test]}, harness_sha=suite.sha(Path(__file__)),
        input_sha256={f:suite.sha(out/f) for f in ("grading-only.json","prior-coverage.json","A.txt","B.txt")}))


def run(out,recorded_author=None):
    import manual_sources
    original_register=manual_sources.register
    frozen=suite.load(out/"freeze.json")
    def registered_chapters(catalog,sources):
        [source]=sources
        return original_register(catalog,[dict(source,pages=frozen["manual_chapter_ranges"],title=frozen["manual_title"])])
    with patch.multiple(suite,IP=IP,NODE=NODE,inputs=inputs),patch.object(manual_sources,"register",registered_chapters):
        suite.run(out,recorded_author=recorded_author)

def trial_dir(folder):
    root=Path(folder).resolve()
    if root.parent!=suite.TESTS or not root.name.startswith("scb-warning-holdout-"):
        raise ValueError("Use the dedicated project-local holdout directory")
    return root


if __name__=="__main__":
    operation, folder, *extra=sys.argv[1:]
    root=trial_dir(folder)
    if operation=="regression":
        destination=trial_dir(extra[0])
        destination.mkdir()
        for name in ("A.txt","B.txt","freeze.json","prior-coverage.json","grading-only.json"):
            shutil.copyfile(root/name,destination/name)
        run(destination,recorded_author=root)
    else:
        {"freeze":freeze,"run":run}[operation](root)
