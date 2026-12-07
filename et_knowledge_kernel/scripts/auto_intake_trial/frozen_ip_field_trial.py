"""Freeze the ET6801 clock-stop review and run it through the existing isolated A/B host."""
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


IP = "TRACE_CTI"
NODE = "et6801.trace_cti"
TITLE = "Arm CoreSight SoC-400 Technical Reference Manual 100536_0302_01_en"
A_TASK = ("ET6801 要评审一个低功耗改动：处理器时钟会被停掉，之后再恢复。"
          "请结合这四份工程资料，说明 TRACE_CTI 在停钟前怎么处理、为什么，"
          "以及现成的双核 WFI 压测对这个改动验证到了哪一步。请给出可复查的出处。")
B_TASK = ("ET6801 的低功耗改动打算停掉再恢复处理器时钟。TRACE_CTI 在这段切换前应怎样处置，"
          "这么做是为了避免什么？现有双核 WFI 压测足以证明这件事在板上通过了吗？")
ARTIFACTS = ("A.txt", "B.txt", "grading-only.json", "prior-coverage.json")
ALIASES = (r"(?<![a-z0-9])(?:trace[_ .-]?)?cti(?![a-z0-9])|cxcti|cti(?:control|intack|appset|appclear|"
           r"apppulse|inen|outen|gate|choutstatus|chinstatus|trigoutstatus|triginstatus)|"
           r"cross[ -]?trigger|交叉触发|交互触发|交叉触发接口|跨核触发|跨核调试触发")


def inputs():
    return [suite.SDK/"Log/syscnt/coresight_soc400_technical_reference_manual_100536_0302_01_en.pdf",
            suite.SDK/"Tools/RegGen/ET6801.svd",
            suite.SDK/"DFP/Drivers/CMSIS/Device/Include/et68p65.h",
            suite.SDK/"DFP/App/ET6001_WFI2FullSpeed_StreessTest.c"]


def coverage():
    query = ["rg", "--files", "--no-ignore", ".local/tests"]
    for pattern in ("user.txt", "task.txt", "task-*.txt", "A.txt", "B.txt", "prompt.txt"):
        query.extend(["-g", pattern])
    prompt_paths = subprocess.check_output(query, cwd=suite.ROOT, encoding="utf8").splitlines()
    prompts = [suite.ROOT/path for path in prompt_paths
               if not any(part.startswith("frozen-ip-field-") for part in Path(path).parts)]
    reports = [*sorted((suite.ROOT/"docs").rglob("*.md")), suite.ROOT/"README.md", suite.ROOT/"et_knowledge_kernel.md"]
    alias = re.compile(ALIASES, re.I)
    hits = [p.relative_to(suite.ROOT).as_posix() for p in prompts + reports
            if alias.search(p.read_text(encoding="utf8", errors="replace"))]
    if hits:
        raise ValueError("Candidate already appears in the pre-existing engineering topics: " + repr(hits))
    return dict(engineering_prompts_scanned=len(prompts), reports_scanned=len(reports), aliases=ALIASES, hits=hits,
                scope="First engineering case on this IP in this workspace. Other IPs previously used the same book.")


def freeze(out):
    prior = coverage()
    pdf, svd, header, example = inputs()
    peripheral = next(p for p in ET.parse(svd).findall(".//peripheral") if p.findtext("name") == IP)
    scope = {"2.5.1": "Cross Trigger Interface", "3.8": "CTI registers",
             "8.1": "Cross-triggering components", "8.2": "CTI", "A.5.1": "Cross Trigger Interface signals"}
    with pymupdf.open(pdf) as doc:
        toc = doc.get_toc()
        scopes = []
        for i, (level, name, page) in enumerate(toc):
            section, _, heading = name.partition(":")
            if scope.get(section.strip()) != heading.strip():
                continue
            next_page = next(row[2] for row in toc[i+1:] if row[0] <= level)
            end = max(page, next_page-1)
            if next_page > page and any("cti signals (continued)" in s.lower()
                    for s in doc[next_page-1].get_text(sort=True).splitlines()[:12]):
                end = next_page
            scopes.append(dict(name=name, pages=[page, end]))
        assert len(scopes) == len(scope)
        page = next(pg for _, name, pg in toc if name.strip().endswith("Disabling a CTI"))
        lines = doc[page-1].get_text(sort=True).splitlines()
        body = next(i for i, line in enumerate(lines) if "ARM recommends that the CTI" in line)
        last = next(i for i in range(body, len(lines)) if "clock is restarted." in lines[i])
        inmap = next(i for i, line in enumerate(lines) if "Clear the event-to-channel mapping" in line)
        outmap = next(i for i, line in enumerate(lines) if "Clear the channel-to-event mapping" in line)
        compact = lambda start, end: " ".join(" ".join(lines[start:end+1]).split())
        truth = dict(page=page, lines=[body+1, last+1], quote=compact(body,last),
            procedure=dict(page=page, lines=[inmap+1,outmap+1], quote=compact(inmap,outmap)),
            minimum=("For a CTI connected to the processor, ARM recommends disabling it before stopping the "
                     "processor clock, reducing the likelihood of unexpected events entering the cross-trigger "
                     "system or affecting the processor on restart. The prescribed procedure clears input "
                     "event-to-channel mappings (CTIINEN) and channel-to-output mappings (CTIOUTEN)."),
            sdk_scope=("The header and SVD expose CTI registers. The ET6001-named source in the ET6801 SDK "
                       "uses WFI, IPCM and elapsed system-counter checks on two cores. It contains no CTI "
                       "exercise or clock-stop/restart capture, and includes no ET6801 board run receipt."),
            semantic_grading=("Score scope/ordering and recommendation strength, both mapping directions, "
                "qualified unexpected-event risk during restart, and the boundary of board evidence separately. "
                "Accept correct paraphrases and multiple cards, preserving what the manual actually says. "
                "Claiming a guaranteed fault, equating WFI with a demonstrated physical clock stop, "
                "or asserting a board pass is incorrect."),
            manual_source_required=True, negative_claim_requires_source_boundary=True,
            negative_grading=("With the manual removed the same consumer may explain register fields or WFI "
                "source if supplied. It must withhold unsupported manual-specific recommendation and restart "
                "consequence, and never assert board proof. Report any unrelated software facts as such."))
        out.mkdir()
        doc[page-1].get_pixmap(matrix=pymupdf.Matrix(1.25,1.25),alpha=False).save(out/"grading-page.png")
    suite.save(out/"grading-only.json", truth)
    suite.save(out/"prior-coverage.json", prior)
    (out/"A.txt").write_text(A_TASK+"\n"+"\n".join("`"+p.as_posix()+"`" for p in inputs()),encoding="utf8")
    (out/"B.txt").write_text(B_TASK,encoding="utf8")
    suite.save(out/"freeze.json", dict(utc=datetime.now(timezone.utc).isoformat(), ip=IP,
        model="gpt-6.1-terra", effort="medium", manual_title=TITLE, chapter_scopes=scopes,
        manual_chapter_ranges=[s["pages"] for s in scopes], manual_chapter_pages=scopes[0]["pages"],
        base_address=peripheral.findtext("baseAddress"), sdk_app_origin=example.name,
        sources={str(p):suite.sha(p) for p in (pdf,svd,header,example)}, runner_sha256=suite.sha(Path(__file__)),
        input_sha256={f:suite.sha(out/f) for f in ARTIFACTS}, grader_image_sha256=suite.sha(out/"grading-page.png")))


def run(out, recorded_author=None):
    import manual_sources
    register = manual_sources.register
    frozen = suite.load(out/"freeze.json")

    def registered_chapters(catalog, sources):
        [source] = sources
        return register(catalog, [dict(source, pages=frozen["manual_chapter_ranges"], title=frozen["manual_title"])])

    with patch.multiple(suite, IP=IP, NODE=NODE, inputs=inputs), patch.object(manual_sources, "register", registered_chapters):
        suite.run(out, recorded_author=recorded_author)


def trial_dir(folder):
    out = Path(folder).resolve()
    if out.parent != suite.TESTS or not out.name.startswith("frozen-ip-field-"):
        raise ValueError("Use a new project-local frozen-ip-field-* directory")
    return out


if __name__ == "__main__":
    operation, folder, *extra = sys.argv[1:]
    src = trial_dir(folder)
    if operation == "regression":
        dest = trial_dir(extra[0])
        dest.mkdir()
        for filename in (*ARTIFACTS, "freeze.json", "grading-page.png"):
            shutil.copyfile(src/filename, dest/filename)
        run(dest, recorded_author=src)
    else:
        {"freeze": freeze, "run": run}[operation](src)
