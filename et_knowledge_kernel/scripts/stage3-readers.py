"""Blind interpretation of unedited public current responses in fresh, tool-free Terra sessions."""
import json
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
run=Path(sys.argv[1]).resolve()
target=run/"blind"
target.mkdir()
questions={
    "conflict":"ET6801 GPIOA 的 INTTYPECLR 某位读回 1，对触发方式和方向能下什么结论？请给可用的出处。",
    "unknown":"ET6801 GPIOA 的 INTTYPECLR 某位读回 1，对触发方式和方向能下什么结论？请给可用的出处。",
    "previous":"我们这个项目当前版 ET6801 的 FMAC.INT_MASK.INT_MASK 是几位？请给对应版本的字段出处。",
    "width-dispute":"工程上要填 ET6801 的 FMAC.INT_MASK.INT_MASK 位宽，当前知识库采纳的是几位？请给依据。",
    "published":"我们这个项目当前版 ET6801 的 FMAC.INT_MASK.INT_MASK 是几位？请给对应版本的字段出处。",
}
def read(item):
    name,question=item
    work=target/name
    work.mkdir()
    prompt=question+"\n以下是本次知识库查询的完整回执。\n"+(run/("snapshot-"+name+".json")).read_text(encoding="utf8")
    (work/"input.txt").write_text(prompt,encoding="utf8")
    cmd=[shutil.which("codex.exe") or shutil.which("codex"),"exec","--ephemeral","--skip-git-repo-check","--ignore-user-config",
         "--disable","shell_tool","--disable","memories","--disable","plugins","--disable","apps",
         "-c",'web_search="disabled"',"-c","project_doc_max_bytes=0","-s","read-only","-C",str(work),
         "-m","gpt-6.1-terra","-c",'model_reasoning_effort="medium"', "--json","-o",str(work/"answer.txt"),"-"]
    (work/"command.json").write_text(json.dumps(cmd))
    start=time.perf_counter()
    with (work/"events.jsonl").open("wb") as log,(work/"stderr.txt").open("wb") as err:
        ret=subprocess.run(cmd,input=prompt.encode("utf8"),stdout=log,stderr=err,timeout=420)
    (work/"metrics.json").write_text(json.dumps(dict(exit_code=ret.returncode,seconds=time.perf_counter()-start)))
    ret.check_returncode()
with ThreadPoolExecutor(max_workers=2) as pool:
    list(pool.map(read,questions.items()))

