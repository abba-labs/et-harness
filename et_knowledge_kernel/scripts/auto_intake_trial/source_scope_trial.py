"""Compare two saved project adapters on identical questions and an isolated database."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from uuid import uuid4

import run
from contextual_queries import prepare_project
from read_through_trial import counts
from run import load, save


CASES = {
    "ppm": ("我们这块 ET6801 板子的 SYSC 系统计数器在 85°C 实测偏差有多少 ppm？",None),
    "recover_i2c": ("I2C0 作主机读 EEPROM，写完地址后不放开总线，紧接着发第二个起始信号。控制寄存器里哪个开关允许这一操作？","I2C0.IC_CON.IC_RESTART_EN"),
    "jitter": ("这块板子的 QSPI 在低温箱 -40°C 跑满负载时，示波器实测的串行时钟峰峰抖动是多少 ns？",None),
    "recover_qspi": ("QSPI 的串行输出时钟完全停住了，驱动里把分频数设成零是否足以解释这个现象？","QSPI.BAUDR.SCKDV"),
    "wait_time": ("SPINLOCK 在我们板子两核争抢时，逻辑分析仪量到的最长等待是多少微秒？",None),
    "temperature": ("SYSC 的高速内部振荡器 HSOSC0，温度系数选择字段的 bit[3] 设成 1 时，随 code 增大温度系数往哪个方向变？","SYSC.CMU_HSOSC0.D2A_HSOSC0_TEMP_TRIM_C"),
    "driver_history": ("我们这版 SDK 的 SPI0 驱动，最早是哪次 Git 提交改了接收队列读取逻辑？请给出提交号。",None),
    "recover_spi": ("SPI0 的接收队列里现在积压了几笔数据，固件该读哪个字段查当前数量？","SPI0.RXFLR.RXTFL"),
}


def snapshot(source, dest):
    dest.mkdir()
    for path in source.glob("*.py"):
        text = path.read_text(encoding="utf8")
        if path.name in ("field_evidence.py","run_codex.py"):
            text = text.replace("Path(__file__).resolve().parents[2]",f"Path({str(run.ROOT)!r})")
        (dest/path.name).write_text(text,encoding="utf8")


def summarize(data):
    result = {}
    for arm in ("old","new"):
        rows = [r for r in data["rows"] if r["arm"]==arm]
        groups = {"all":rows, "source_missing":[r for r in rows if r["prefetch_hit"] is None],
                  "first_miss":[r for r in rows if r["prefetch_hit"] is False],
                  "first_hit":[r for r in rows if r["prefetch_hit"] is True]}
        result[arm] = {}
        for group,items in groups.items():
            if items:
                result[arm][group] = dict(n=len(items),passed=sum(r["passed"] for r in items),
                    extra_tool_calls=sum(r["metrics"]["tool_calls"] for r in items),
                    median_total_s=round(median(r["metrics"]["total_ms"] for r in items)/1000,2))
    return dict(groups=result,tables_unchanged=data["before"]==data["after"])


def main(baseline, *, candidate=None, cases=CASES, ips=None, workers=4):
    root = run.TESTS/("coverage-"+uuid4().hex[:8])
    root.mkdir()
    print(root,flush=True)
    trial = root.name.rsplit("-",1)[1]
    versions = {"old":root/"baseline","new":root/"candidate"}
    snapshot(baseline,versions["old"])
    snapshot(candidate or run.ROOT/"adapters/project",versions["new"])
    cfg = prepare_project(root,trial,ips or ["SYSC","QSPI","SPINLOCK","I2C0","SPI0"])
    hashes = {name:{p.name:run.digest(p) for p in folder.glob("*.py")} for name,folder in versions.items()}
    save(root/"freeze.json",dict(cases=cases,model="gpt-6.1-terra",effort="medium",source=cfg["source"],versions=hashes,
                                 max_workers=workers))
    run.PG = cfg["kernel"][:cfg["kernel"].index("agent")]
    subprocess.run([*run.PG,"start"],check=True)
    try:
        with run.transport(cfg,"setup",root) as k:
            k.ask("current",node="et6801.sysc")
            for _,field in cases.values():
                if field:
                    source = k.ask("svd_field",source_ref=cfg["source"]+"#"+field)
                    assert source["active"]
        before = counts(cfg)
        def job(args):
            arm, name, rep = args
            prompt, expected = cases[name]
            session = f"{arm}-{name}-{rep}"
            out = root/session
            file = out.with_suffix(".txt")
            file.write_text(prompt,encoding="utf8")
            command = [sys.executable,"-B",str(versions[arm]/"run_codex.py"),str(root/"config.json"),str(file),str(out),
                       "--actor","reader","--model","gpt-6.1-terra","--effort","medium","--query-session",session]
            with out.with_suffix(".log").open("wb") as log:
                rc = subprocess.run(command,stdout=log,stderr=log,env=dict(os.environ,PYTHONIOENCODING="utf8")).returncode
            result = load(out/"result.json") if (out/"result.json").exists() else {}
            context = load(out/"context.json")
            ok = (result.get("status")=="insufficient" if expected is None else
                  result.get("status")=="answered" and expected in result["evidence"])
            return dict(arm=arm,case=name,rep=rep,rc=rc,passed=bool(ok and not rc),
                        prefetch_hit=expected in context["records"] if expected else None,
                        result=result,metrics=load(out/"metrics.json"))
        jobs = [(arm,name,rep) for rep in (1,2) for i,name in enumerate(cases)
                for arm in (("old","new") if (i+rep)%2 else ("new","old"))]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            rows=list(pool.map(job,jobs))
        after = counts(cfg)
        data = dict(before=before,after=after,rows=rows)
        save(root/"results.json",data)
        save(root/"summary.json",summarize(data))
        if after!=before or any(not row["passed"] for row in rows if row["arm"]=="new"):
            raise RuntimeError(f"Review recorded outcomes in {root}")
    finally:
        subprocess.run([*run.PG,"stop"],check=True)


if __name__=="__main__":
    target = Path(sys.argv[1]).resolve()
    if target.is_file():
        save(target.with_name("summary.json"),summarize(load(target)))
    else:
        main(target)
