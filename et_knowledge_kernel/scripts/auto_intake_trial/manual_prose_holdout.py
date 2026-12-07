"""Freeze an unseen ET6801 case, then run isolated project-host A/B on a disposable disk."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import pymupdf

from isolated_reader import ROOT

TESTS = ROOT/".local/tests"
SDK = Path("D:/lihuan/vibe_code/code/SDK/et6801-sdk-main")
IP = "FPU"
NODE = "et6801.fpu"
Q_A = ("请核对所列四份资料，给 ET6801 FPU 浮点性能示例的维护者留一个评审意见："
       "针对次正规输入，哪些指令可以按零做预期、在什么前提下，还有哪些指令要单独处理？"
       "当前启动代码和性能示例能否证明这个边界在板上测过？请给出可回查的出处。")
Q_B = ("我在维护 ET6801 FPU 的测试判据。打开冲零模式后，一份把所有次正规输入都当零的"
       "指令测试是否可靠？请具体列出哪些情况适用、哪些是例外，并说明已有证据能否确认板子已经验证。")


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2)+"\n", encoding="utf8")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs():
    base = Path("E:/SVN/Software/ET6001/01 设计文档/00 SDK开发文档/00-IP资料/SNPS IP")
    return [base/"DDI0489F_cortex_m7_r1p2_trm.pdf", SDK/"Tools/RegGen/ET6801.svd",
            SDK/"DFP/Drivers/CMSIS/Device/Source/system_et6x.c",
            SDK/"DFP/Examples/FPU/FPU_PerfTest/Source/FPU_DSP_Perf_test.c"]


def prior_coverage():
    args = ["rg", "--files", "--no-ignore", ".local/tests"]
    for pattern in ("user.txt", "task.txt", "task-*.txt", "A.txt", "B.txt", "prompt.txt"):
        args.extend(["-g", pattern])
    prompts = subprocess.check_output(args, cwd=ROOT, encoding="utf8").splitlines()
    reports = list((ROOT/"docs").rglob("*.md"))
    aliases = r"(?<![A-Za-z0-9])(?:FPU|FPSCR|FPv5|floating[- ]point unit|浮点(?:运算)?单元|浮点协处理器)(?![A-Za-z0-9])"
    pattern = re.compile(aliases, flags=re.I)
    def hits(paths):
        return [p.relative_to(ROOT).as_posix() for p in paths
                if pattern.search(p.read_text(encoding="utf8", errors="replace"))]
    return dict(engineering_prompts_scanned=len(prompts), reports_scanned=len(reports), aliases=aliases,
                prompt_hits=hits(ROOT/p for p in prompts), report_hits=hits(reports))


def freeze(out):
    coverage = prior_coverage()
    if coverage["prompt_hits"] or coverage["report_hits"]:
        raise RuntimeError("Holdout is not fresh: " + json.dumps(coverage, ensure_ascii=False))
    out.mkdir()
    doc, svd, driver, test = inputs()
    save(out/"prior-coverage.json", coverage)
    original = ET.parse(svd)
    peripheral = next(p for p in original.findall(".//peripheral") if p.findtext("name") == IP)
    with pymupdf.open(doc) as pdf:
        chapters = [item for item in pdf.get_toc() if item[0] == 1]
        chapter = next(i for i, c in enumerate(chapters) if c[1] == "Floating Point Unit")
        scope = [chapters[chapter][2], chapters[chapter+1][2]-1]
        expected_page = next(p for p in pdf if "arithmetic operations and are not affected by flush-to-zero mode" in p.get_text(sort=True))
        lines = expected_page.get_text(sort=True).splitlines()
        start = next(i for i, line in enumerate(lines) if "Setting the FPSCR.FZ bit" in line)
        stop = next(i for i in range(start, len(lines)) if not lines[i].strip())
        truth = dict(page=expected_page.number+1, lines=[start+1, stop],
                     quote=" ".join(" ".join(lines[start:stop]).split()),
                     minimum=("FPSCR.FZ=1; subnormal arithmetic inputs treated as zero; VABS/VNEG/VMOV unaffected; "
                              "no ET6801 board result in supplied evidence"),
                     sdk_scope="SystemInit grants CP10/11 access conditionally; FPU_DSP_Perf_test times math routines",
                     manual_source_required=True, negative_claim_requires_source_boundary=True,
                     extra_unrelated_manual_cards_count_as_spurious=True)
    save(out/"grading-only.json", truth)
    (out/"A.txt").write_text(Q_A+"\n"+"\n".join("`"+p.as_posix()+"`" for p in inputs()), encoding="utf8")
    (out/"B.txt").write_text(Q_B, encoding="utf8")
    save(out/"freeze.json", dict(utc=datetime.now(timezone.utc).isoformat(), model="gpt-6.1-terra", effort="medium",
         ip=IP, manual_chapter_pages=scope, registers=[r.findtext("name") for r in peripheral.iter("register")],
         sources={str(p):sha(p) for p in [doc,svd,driver,test]},
         input_sha256={key:sha(out/key) for key in ["A.txt","B.txt","grading-only.json","prior-coverage.json"]}))


def linux(path):
    return "/mnt/" + path.drive[0].lower() + path.as_posix()[2:]


def observe(out):
    """Measure provenance and isolation separately from independent semantic review of the two answers."""
    truth = load(out/"grading-only.json")
    target = " ".join(truth["quote"].split())
    before, after_a, after_b = [load(out/(key+".json")) for key in ("before","after-A","after-B")]
    manual = [c for c in after_a["proposals"] if c["source_ref"].startswith("manual:")]
    good = [c["source_ref"] for c in manual
            if target in " ".join(c["proposal"]["quote"].split())]
    b_entries = load(out/"B/entries.json")
    used = load(out/"B/submission.json")["evidence"]
    used_refs = [b_entries[k]["ref"] for k in used if k in b_entries]
    a = load(out/"A/result.json")
    b = load(out/"B/result.json")
    roles = {}
    for key in ("A","B"):
        phases = {event["phase"]:event["elapsed_ms"] for event in
                  map(json.loads,(out/key/"phases.jsonl").read_text(encoding="utf8").splitlines())}
        roles[key] = dict(model=load(out/key/"model.json"),host_ms=phases["finished"],
                          model_call_wall_ms=phases["agent_returned"]-phases["dispatch"])
    evidence = dict(roles=roles, grade_source=truth, a_materials_read=sum(bool(v) for v in a["file_reads"].values()),
                    b_materials_read=sum(bool(v) for v in b["file_reads"].values()),
                    inventory_before=len(before["proposals"]), inventory_after=len(after_a["proposals"]),
                    b_unchanged=after_a==after_b, accepted_manual_refs=[c["source_ref"] for c in manual],
                    full_target_paragraph_stored=good, b_input_refs=[v["ref"] for v in b_entries.values()],
                    b_used_refs=used_refs, b_used_full_paragraph=bool(set(used_refs)&set(good)),
                    a_manual_hook=a.get("manual_contribution",{}))
    recorded = (out/"A-replay.json").is_file()
    evidence.update(blind=not recorded, live_author=not recorded, live_consumer=True)
    save(out/("regression-observations.json" if recorded else "blind-observations.json"), evidence)


def run(out, recorded_author=None, *, source_manifest=None, visible_resources=None, measure_manual=True):
    from manual_prose_replay import check_disk, pg_base, pg_sql, connect_to, implementation, measured_pairs, replay, snapshot
    from code_sources import register as register_code
    from manual_sources import register as register_manual
    check_disk(out)
    implementation(out)
    save(out/"holdout-harness-version.json", {"runner_sha256":sha(Path(__file__))})
    record = load(out/"freeze.json")
    if any(sha(out/k)!=v for k,v in record["input_sha256"].items()) or any(sha(Path(k))!=v for k,v in record["sources"].items()):
        raise ValueError("Frozen holdout inputs changed")
    (out/"empty").mkdir()
    (out/"consumer-empty").mkdir()
    trial = os.environ["ET_KERNEL_MANAGED_TRIAL"]
    scratch = ROOT/".local/r"/trial
    svd_dir = scratch/"holdout-svd"
    code_dir = scratch/"holdout-code"
    manual_dir = scratch/"holdout-manual"
    relative = lambda p: p.relative_to(ROOT).as_posix()
    if source_manifest is None:
        doc, svd, driver, tests = inputs()
        code_files = [("driver", driver), ("test", tests)]
        visible_resources = list(map(str, inputs()))
    else:
        doc, = [Path(item["path"]) for item in source_manifest if item["role"] == "pdf"]
        svd, = [Path(item["path"]) for item in source_manifest if item["role"] == "svd"]
        code_files = [(item["role"], Path(item["path"])) for item in source_manifest if item["role"] in ("driver", "test")]
        if visible_resources is None:
            visible_resources = [item["path"] for item in source_manifest]
    started = time.perf_counter()
    svd_record = json.loads(subprocess.check_output([*pg_base(), "ET_KERNEL_SVD_DIR="+relative(svd_dir),
                       "bash", "scripts/postgres-local.sh", "register-svd", linux(svd)], cwd=ROOT, encoding="utf8"))
    svd_ms = (time.perf_counter()-started)*1000
    started = time.perf_counter()
    code_pins = register_code(code_dir,[dict(node=NODE,kind=k,name=p.name,path=str(p),sha256=record["sources"][str(p)])
                                        for k,p in code_files])
    code_ms = (time.perf_counter()-started)*1000
    started = time.perf_counter()
    manual_pins = register_manual(manual_dir,[dict(node=NODE,name=doc.name,path=str(doc),
                       sha256=record["sources"][str(doc)],pages=record.get("manual_chapter_ranges", [record["manual_chapter_pages"]]),
                       title=record.get("manual_title", "Arm Cortex-M7 Processor Technical Reference Manual r1p2, DDI 0489F"))])
    save(out/"registration.json", dict(svd_ms=svd_ms,code_ms=code_ms,manual_ms=(time.perf_counter()-started)*1000,
                                       manual_pins=manual_pins,code_pins=code_pins,svd=svd_record))
    save(out/"taxonomy.json", [dict(id="et6801",label="ET6801"),dict(id=NODE,label=IP,parent="et6801")])
    if not re.fullmatch("[A-Za-z][A-Za-z0-9_]*",IP):
        raise ValueError("Invalid trial database name")
    db = "holdout_"+IP.lower()
    pg_sql("CREATE DATABASE "+db)
    kernel = [*pg_base(),"ET_KERNEL_SVD_DIR="+relative(svd_dir),"ET_KERNEL_CODE_DIR="+relative(code_dir),
              "ET_KERNEL_TIMING=1","bash","scripts/postgres-local.sh","agent",relative(out/"taxonomy.json")]
    a = dict(project="ET6801 SDK 调试维护",peripherals={NODE:IP},source=svd_record["source"],workspace=str(out/"empty"),
             resources=visible_resources,kernel=kernel,svd_file=str(svd),svd_catalog=str(svd_dir),code_pins=code_pins,
             code_catalog=str(code_dir),manual_pins=manual_pins,manual_catalog=str(manual_dir))
    a["kernel"] = connect_to(a,db,manual_dir)
    b = dict(a,workspace=str(out/"consumer-empty"),resources=[])
    for key in ("svd_catalog","svd_file","code_catalog","manual_catalog"):
        del b[key]
    save(out/"A.json",a)
    save(out/"B.json",b)
    pre=snapshot(a,out)
    if pre["proposals"]:
        raise RuntimeError("Knowledge store was populated before blind test")
    save(out/"before.json",pre)
    if recorded_author is not None:
        original_index = load(recorded_author/"A.json")
        for pin_key in ("source","code_pins","manual_pins","peripherals","resources"):
            if original_index[pin_key] != a[pin_key]:
                raise ValueError("Regression pin mismatch: "+pin_key)
        author = replay(out/"A.json",recorded_author/"A",out/"A")
        save(out/"A-replay.json",author)
        save(out/"after-A.json",snapshot(a,out))
        roles = [("B",b)]
    else:
        roles = [("A",a),("B",b)]
    for role,settings in roles:
        with (out/(role+".stdout")).open("wb") as stdout, (out/(role+".stderr")).open("wb") as stderr:
            process = subprocess.run([sys.executable,"-X","utf8","-B",str(Path(__file__).with_name("isolated_reader.py")),
                                      str(out),role,str(out/role)], cwd=ROOT,stdout=stdout,stderr=stderr)
        save(out/(role+"-exit.json"),dict(exit=process.returncode))
        if not (out/role/"result.json").is_file():
            raise RuntimeError(f"{role} did not deliver; see {out}")
        save(out/("after-"+role+".json"),snapshot(settings,out))
    if recorded_author is None:
        save(out/"blind-finished.json",dict(utc=datetime.now(timezone.utc).isoformat()))
    else:
        save(out/"regression-finished.json",dict(utc=datetime.now(timezone.utc).isoformat(),blind=False,
                live_author_calls=0,live_consumer=True,source=str(recorded_author.relative_to(ROOT))))
    observe(out)
    if not measure_manual:
        return
    source = recorded_author/"A" if recorded_author is not None else out/"A"
    try:
        measured_pairs(out,source,a,manual_dir,manual_pins)
    except Exception as exc:
        save(out/"timing-failure.json",dict(error=repr(exc)))
        raise


def trial_dir(path):
    out=Path(path).resolve()
    if out.parent != TESTS or not out.name.startswith("manual-prose-holdout-"):
        raise SystemExit("Use a dedicated project-local manual-prose-holdout-* output directory")
    return out


if __name__ == "__main__":
    action, path, *extra = sys.argv[1:]
    out = trial_dir(path)
    if action == "regression":
        import shutil
        dest = trial_dir(extra[0])
        dest.mkdir()
        for name in ("A.txt","B.txt","freeze.json","prior-coverage.json","grading-only.json"):
            shutil.copyfile(out/name,dest/name)
        run(dest,recorded_author=out)
    else:
        {"freeze":freeze,"run":run,"observe":observe}[action](out)
