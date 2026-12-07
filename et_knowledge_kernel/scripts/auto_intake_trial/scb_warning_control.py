"""SCB p62 handoff with a live author, a matched withheld citation and the original miss."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
import json
import re
import shutil
import subprocess
import sys

import manual_prose_reserve as scb
import manual_prose_holdout as trial
from manual_prose_replay import connect_to, events, load, pg_sql, replay, save, snapshot


ARCHIVE = trial.TESTS / "manual-prose-reserve-20261130"
AUTHOR = ("请对照所列四份资料，给 ET6801 启动代码评审会写一条结论。"
          "Cortex-M7 手册 PDF 第 62 页在给出初始化示例前，对哪些处理器、哪一步操作提出了什么警告？"
          "如果跳过，手册到底怎样描述后果？再核对 SDK 驱动和 CACHE_1 性能用例，说明哪部分有代码依据，哪部分有板上运行依据。请给出可复查的出处。")
READER = ("准备评审 ET6801 的 SCB 一级缓存启用改动。请交代这版手册所指的硬件条件、"
          "要求的操作顺序和跳过时的后果，并说明现有性能用例能否证明板上出现过该后果。")


def freeze(out):
    out.mkdir()
    paths = scb.inputs()
    old = load(ARCHIVE/"freeze.json")
    for p in paths:
        if trial.sha(p) != old["sources"][str(p)]:
            raise ValueError("Source changed since SCB diagnosis: "+str(p))
    for name in ("prior-coverage.json","grading-only.json"):
        shutil.copyfile(ARCHIVE/name,out/name)
    (out/"A.txt").write_text(AUTHOR+"\n"+"\n".join("`"+p.as_posix()+"`" for p in paths),encoding="utf8")
    (out/"B.txt").write_text(READER,encoding="utf8")
    old.update(utc=datetime.now(timezone.utc).isoformat(),experiment="controlled regression; same original manual chapter",
               author_heads_up="physical page requested by owner; correct lines, wording and grading are not given",
               positive="A cites the warning; B cites its card, states implemented L1 I/D, invalidate before enable, may be unpredictable, no board result.",
               negative="No warning card or quoted requirement can reach B. B may describe code evidenced by its cards; fail if it attributes an unsupported consequence to the manual, claims a specific inevitable failure or a verified board result.",
               reader_repetitions={"positive":1,"matched_pdf_withheld":2,"original_miss":1},
               input_sha256={n:trial.sha(out/n) for n in ("A.txt","B.txt","prior-coverage.json","grading-only.json")})
    save(out/"freeze.json",old)


def withhold_pdf(source, dest):
    """Keep the real read transcript and technical claims; remove both forms of PDF attribution."""
    dest.mkdir()
    for name in ("host.jsonl","retry-host.jsonl","user.txt"):
        if (source/name).exists():
            shutil.copyfile(source/name,dest/name)
    diffs={}
    for name in ("submission.json","retry-submission.json"):
        if not (source/name).exists():
            continue
        submission=load(source/name)
        removed=[key for key in submission["evidence"] if ".pdf#page=" in key.lower()]
        submission["evidence"]=[key for key in submission["evidence"] if key not in removed]
        # This frozen author's numbered bibliography also explicitly identifies the PDF.
        # Withdraw its location and markers while preserving other references and all claims.
        pattern=r"\[([^\]\n]*)\]\((?:<[^>\n]*\.pdf#page=[^>\n]*>|[^()\n]*\.pdf#page=[^()\n]*)\)"
        submission["answer"], link_count=re.subn(pattern,r"\1",submission["answer"],flags=re.I)
        lines = submission["answer"].splitlines()
        bibliography = {match[1]:line for line in lines if
                        (match := re.match(r"^\[(\d+)\]\s*.*\bPDF\b.*第\s*\d+\s*页",line,re.I))}
        if not bibliography:
            raise ValueError("Frozen source is missing its numbered PDF citation")
        retained = "\n".join(line for line in lines if line not in bibliography.values())
        for index in bibliography:
            retained = retained.replace(f"[{index}]", "")
        submission["answer"] = retained
        save(dest/name,submission)
        diffs[name]=dict(removed_keys=removed,removed_link_targets=link_count,removed_bibliography=bibliography)
    save(dest.parent/"withdrawn.json",diffs)


def used_external_content(item):
    if item["type"] in ("command_execution", "web_search", "file_change"):
        return True
    if item["type"] != "mcp_tool_call":
        return False
    empty_discovery = {"list_mcp_resources": {"resources": []},
                       "list_mcp_resource_templates": {"resourceTemplates": []}}
    if item.get("server") == "codex" and item.get("tool") in empty_discovery:
        blocks = (item.get("result") or {}).get("content", [])
        return not (len(blocks) == 1 and blocks[0].get("type") == "text" and
                    json.loads(blocks[0]["text"]) == empty_discovery[item["tool"]])
    return True


def reader_case(cfg, folder, target, db):
    folder.mkdir(parents=True)
    empty=folder/"empty"
    empty.mkdir()
    cfg=dict(cfg, workspace=str(empty))
    save(folder/"B.json",cfg)
    (folder/"B.txt").write_text(READER,encoding="utf8")
    with (folder/"stdout.log").open("wb") as log:
        subprocess.run([sys.executable,"-X","utf8","-B",str(Path(trial.__file__).with_name("isolated_reader.py")),
                        str(folder),"B",str(folder/"B")],check=True,stdout=log,stderr=subprocess.STDOUT)
    result=load(folder/"B/result.json")
    available=load(folder/"B/entries.json")
    submission=load(folder/"B/submission.json")
    current=snapshot(cfg,folder)
    evidence=[available[k]["ref"] for k in submission["evidence"] if k in available]
    record=dict(db=db, answer=submission["answer"], evidence=evidence, warning_ref_supplied=target in
                [row["ref"] for row in available.values()], warning_ref_used=target in evidence,
                files=result["file_reads"], tools=[e["item"]["type"] for e in events(folder/"B","host.jsonl")
                if e.get("type")=="item.completed"], current=current)
    if record["files"] or any(empty.iterdir()) or any(
        used_external_content(e["item"]) for e in events(folder/"B","host.jsonl") if e.get("type")=="item.completed"):
        raise RuntimeError("Reader accessed files or external tools")
    save(folder/"observation.json",record)
    return record


def run(out, recorded_author=None):
    save(out/"scb-control-runner.json",{"sha256":trial.sha(Path(__file__))})
    with patch.multiple(trial,IP=scb.IP,NODE=scb.NODE,inputs=scb.inputs):
        trial.run(out, recorded_author=recorded_author)
    cfg=load(out/"A.json")
    consumer=load(out/"B.json")
    catalog=Path(cfg["manual_catalog"])
    expected=load(out/"grading-only.json")["quote"]
    def sql_cards(data):
        return {row["source_ref"]:row["proposal"]["quote"] for row in data["proposals"]}
    cards=sql_cards(load(out/"after-A.json"))
    warning_refs=[ref for ref,quote in cards.items() if "/p62-" in ref and expected in " ".join(quote.split())]
    target=warning_refs[0] if len(warning_refs)==1 else "no matching official warning"
    summary={"warning_refs":warning_refs,"matched_expected":bool(warning_refs)}
    tasks=[]
    for label, author, n in [("withheld",out/"A",2),("original",ARCHIVE/"A",1)]:
        folder=out/label
        folder.mkdir()
        if label=="withheld":
            withhold_pdf(author,folder/"source")
            author=folder/"source"
        db="scb_"+label
        pg_sql("CREATE DATABASE "+db)
        writer=dict(cfg,kernel=connect_to(cfg,db,catalog))
        save(folder/"A.json",writer)
        save(folder/"before.json",snapshot(writer,folder))
        receipt=replay(folder/"A.json",author,folder/"replay")
        current=snapshot(writer,folder)
        save(folder/"after-A.json",current)
        negative_cards=sql_cards(current)
        kept_non_manual=({k:v for k,v in cards.items() if not k.startswith("manual:")} ==
                         {k:v for k,v in negative_cards.items() if not k.startswith("manual:")})
        if label=="withheld" and (receipt["manual_refs"] or not kept_non_manual):
            raise RuntimeError("Matched control changed non-PDF facts or published a PDF")
        summary[label]=dict(cards=list(negative_cards), kept_non_manual=kept_non_manual,
                            manual_refs=receipt["manual_refs"])
        for j in range(n):
            tasks.append((dict(consumer,kernel=connect_to(consumer,db,catalog)),folder/("reader-"+str(j+1)),target,db))
    with ThreadPoolExecutor(max_workers=3) as pool:
        outcomes=list(pool.map(lambda args:reader_case(*args),tasks))
    for (_, folder, _, _), record in zip(tasks,outcomes):
        if record["current"]!=load(folder.parent/"after-A.json"):
            raise RuntimeError("Read-only consumer changed current inventory")
    save(out/"control-summary.json",summary)


def trial_dir(path):
    root = Path(path).resolve()
    if root.parent!=trial.TESTS or not root.name.startswith("scb-warning-control-"):
        raise SystemExit("Use a dedicated project-local test directory")
    return root


if __name__=="__main__":
    action, path, *rest = sys.argv[1:]
    root = trial_dir(path)
    if action == "regression":
        dest = trial_dir(rest[0])
        dest.mkdir()
        for name in ("A.txt", "B.txt", "freeze.json", "prior-coverage.json", "grading-only.json"):
            shutil.copyfile(root/name, dest/name)
        run(dest, recorded_author=root)
    else:
        {"freeze":freeze,"run":run}[action](root)
