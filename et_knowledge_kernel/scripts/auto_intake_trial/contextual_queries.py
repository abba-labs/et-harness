"""Black-box multi-turn trial against the public project entry and a fresh PostgreSQL database."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from uuid import uuid4

import run
from read_through_trial import counts
from run import load, save


CLOCK = "SYSC.CLK_SCNT.SEL_IN"
DIV = "QSPI.BAUDR.SCKDV"
follow = "改成 0 又会怎么样？"
CASES = {
    "clock": [
        ("时钟这个值设为 1 会怎么样？","clarification",""),
        ("我指 SYSC 里系统计数器的时钟选择。","answered",CLOCK),
        (follow,"answered",CLOCK),
        ("切到 QSPI。串行输出时钟输入 96 MHz，BAUDR 分频设为 8，输出频率是多少？","answered",DIV),
        ("那改成 4 呢？","answered",DIV),
        ("前一个问题结束了。看另一个模块，这个位写 1 会怎么样？","clarification","")],
    "fresh": [(follow,"clarification","")],
    "divider": [("QSPI 的 BAUDR 分频设为 0，串行时钟还有输出吗？","answered",DIV)],
    "outside": [("我们这块 ET6801 板子的 SYSC 系统计数器在 85°C 实测偏差有多少 ppm？","insufficient","")],
    "switch_chip": [("ET6601 的 SYSC 系统计数器时钟选择设为 1 走哪一路？","insufficient","")],
    "spin": [("SPINLOCK 进入两步锁定模式，写模式位时还得同时置哪个写入位？","answered","SPINLOCK.SL_LOCK_EN.SL_TWO_STEP_MODE_EN"),
             ("如果那一位没一起写 1，这个模式能改掉吗？","answered","SPINLOCK.SL_LOCK_EN.SL_TWO_STEP_MODE_EN")],
    "restated": [("ET6801 的 SYSC 系统计数器，时钟选择位写成 0 会怎么样？","answered",CLOCK)],
    "selected": [("系统计数器的时钟选择设成 1 会走哪一路？","answered",CLOCK)],
}
HOST_SELECTIONS = {"selected":"et6801.sysc"}


def summarize(data):
    rows = data["rows"]
    failures = []
    for row in rows:
        if (row["rc"] or row["expected"]!=row["status"] or
                row["expected_field"] and row["expected_field"] not in (row["evidence"] or [])):
            failures.append(row["case"])
    timings = [r["metrics"] for r in rows]
    measured = [m for m in timings if m["kernel_calls"] and m.get("db_ms") is not None]
    return dict(turns=len(rows),outcome_or_citation_failures=failures,knowledge_counts_unchanged=data["before"]==data["after"],
                median_total_ms=median(m["total_ms"] for m in timings),
                median_agent_wall_ms=median(m["agent_wall_ms"] for m in timings),
                median_db_ms_on_db_turns=median(m["db_ms"] for m in measured) if measured else None,
                agent_dispatches=sum(m["host_dispatches"] for m in timings),tools=sum(m["tool_calls"] for m in timings),
                searches=sum(m["searches"] for m in timings))


def prepare_project(root, trial, ips):
    workspace = root/"empty"
    workspace.mkdir()
    cfg = load(run.BASE)
    cfg.update(workspace=str(workspace),resources=[],peripherals={"et6801."+ip.lower():ip for ip in ips})
    for key in ("svd_file","svd_bindings"):
        cfg.pop(key,None)
    taxonomy = [dict(id="et6801",label="ET6801")]+[dict(id=node,label=ip,parent="et6801") for node,ip in cfg["peripherals"].items()]
    save(root/"taxonomy.json",taxonomy)
    cfg["kernel"] = [s.replace("INSTANCE=stage1","INSTANCE=intake") for s in cfg["kernel"]]
    cfg["kernel"].insert(cfg["kernel"].index("bash"),"ET_KERNEL_TRIAL_ID="+trial)
    cfg["kernel"] = ["ET_KERNEL_DATABASE=et_kernel" if s.startswith("ET_KERNEL_DATABASE=") else s for s in cfg["kernel"]]
    cfg["kernel"][-1] = (root/"taxonomy.json").relative_to(run.ROOT).as_posix()
    save(root/"config.json",cfg)
    return cfg


def main():
    trial = uuid4().hex[:8]
    root = run.TESTS/("query-session-"+trial)
    root.mkdir()
    cfg = prepare_project(root,trial,["SYSC","QSPI","DAC0","SPINLOCK"])
    implementation = {name:run.digest(run.ROOT/"adapters/project"/name) for name in
                      ("run_codex.py","query_session.py","query_search_tool.py","registered_search.py")}
    save(root/"freeze.json",dict(cases=CASES,host_selections=HOST_SELECTIONS,source=cfg["source"],
                                 model="gpt-6.1-terra",effort="medium",implementation=implementation))
    run.PG = cfg["kernel"][:cfg["kernel"].index("agent")]
    print(root,flush=True)
    subprocess.run([*run.PG,"start"],check=True)
    try:
        with run.transport(cfg,"setup",root) as k:
            k.ask("current",node="et6801.sysc")
        before = counts(cfg)
        def flow(name):
            results = []
            for i,(text,expected,key) in enumerate(CASES[name],1):
                dest = root/f"{name}-{i}"
                prompt = dest.with_suffix(".txt")
                prompt.write_text(text,encoding="utf8")
                cmd = [sys.executable,"-B",str(run.ROOT/"adapters/project/run_codex.py"),str(root/"config.json"),
                       str(prompt),str(dest),"--actor","engineer","--model","gpt-6.1-terra","--effort","medium","--query-session",name]
                if name in HOST_SELECTIONS:
                    cmd.extend(["--active-node",HOST_SELECTIONS[name]])
                with dest.with_suffix(".log").open("wb") as log:
                    rc = subprocess.run(cmd,stdout=log,stderr=log,env=dict(os.environ,PYTHONIOENCODING="utf8")).returncode
                res = load(dest/"result.json") if (dest/"result.json").exists() else {}
                results.append(dict(case=dest.name,rc=rc,expected=expected,expected_field=key,
                    status=res.get("status"),evidence=res.get("evidence"),answer=res.get("answer"),metrics=load(dest/"metrics.json")))
            return results
        with ThreadPoolExecutor(max_workers=3) as pool:
            rows = [item for group in pool.map(flow,CASES) for item in group]
        data = dict(before=before,after=counts(cfg),rows=rows)
        save(root/"results.json",data)
        summary = summarize(data)
        save(root/"summary.json",summary)
        if summary["outcome_or_citation_failures"] or not summary["knowledge_counts_unchanged"]:
            raise RuntimeError(f"Review query trial outcomes in {root}")
    finally:
        subprocess.run([*run.PG,"stop"],check=True)


if __name__=="__main__":
    if len(sys.argv)==2:
        results = Path(sys.argv[1])
        save(results.with_name("summary.json"),summarize(load(results)))
    else:
        main()
