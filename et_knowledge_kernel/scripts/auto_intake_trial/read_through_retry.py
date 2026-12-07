"""Let the same reader optionally search again, with no shell, network or SDK access."""
import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from unittest.mock import patch

import run
import run_codex as host
from read_through import ReadThrough,context
from read_through_trial import CASES,counts,run_reader
from run import HERE,load,save
from score import logs


def reader(folder):
    cfg=load(folder/"config.json")
    out=folder/"B"
    native=run.subprocess.run
    available={}
    class Plugin(ReadThrough):
        def begin(self,task):
            available.update(super().begin(task))
            return available
    def scoped(cmd,**kwargs):
        flags=["--ignore-user-config","--disable","shell_tool","--disable","memories","--disable","plugins",
               "-c",'web_search="disabled"',"-c","project_doc_max_bytes=0",
               "-c","mcp_servers.registered_knowledge.command="+json.dumps(sys.executable),
               "-c","mcp_servers.registered_knowledge.args="+json.dumps(["-B",str(HERE/"registered_search_tool.py"),str(folder)])]
        result=native(cmd[:2]+flags+cmd[2:],**kwargs)
        signed=logs(folder/"tool-reads.jsonl")
        for e in logs(out/"host.jsonl"):
            item=e.get("item",{})
            if (e["type"]=="item.completed" and item.get("server")=="registered_knowledge"
                    and item.get("tool")=="search" and item.get("status")=="completed"):
                for part in (item.get("result") or {}).get("content",[]):
                    if part.get("type")!="text":continue
                    rows=json.loads(part["text"])
                    if any(row["query"]==item["arguments"]["query"] and row["records"]==rows for row in signed):
                        available.update(rows)
        save(out/"available-after-tools.json",available)
        return result
    def instructions(config,entries):
        return context(config,entries)+"\n如已有记录不足，可使用 registered_knowledge.search 改用其他关键词检索登记资料。"
    params=argparse.Namespace(config=folder/"config.json",task=folder/"task.txt",output=out,
               actor="isolated-reader",model="gpt-6.1-terra",effort="medium",sandbox="read-only")
    with patch.object(host,"ProjectPlugin",Plugin),patch.object(host,"context",instructions),patch.object(host.subprocess,"run",scoped),patch.object(sys,"argv",["reader","config","task",str(out)]):
        rc=host.run(params)
    actions=[e["item"] for e in logs(out/"host.jsonl") if e["type"]=="item.completed" and e.get("item",{}).get("type") in
             {"command_execution","mcp_tool_call","web_search","collab_tool_call","file_change"}]
    assert all(a.get("server")=="registered_knowledge" and a.get("tool")=="search" for a in actions)
    save(out/"isolation.json",dict(allowed_tool_calls=len(actions),tool_events=actions))
    return rc


def execute(root):
    trial=root.name.rsplit("-",1)[-1]
    os.environ["ET_KERNEL_TRIAL_ID"]=trial
    os.environ["WSLENV"]=":".join(x for x in (os.environ.get("WSLENV"),"ET_KERNEL_TRIAL_ID") if x)
    os.environ["PYTHONIOENCODING"]="utf8"
    run.PG=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in run.PG]
    parent=root/"same-reader-search"
    parent.mkdir()
    cases={k:CASES[k] for k in ("paraphrase","scope","clock")}
    cases.update(bitflip=dict(ip="DAC0",q="ET6801 DAC0，想让送出去的数据逐位取反。有这个开关吗，上电默认开着吗？",fields=CASES["reverse"]["fields"]),
        encoding=dict(ip="DAC0",q="ET6801 DAC0，波形数据按二进制补数解释，还是用偏置编码？复位后默认哪一种，切到另一种设几？",fields=CASES["format"]["fields"]))
    save(parent/"freeze.json",dict(cases=cases,model="gpt-6.1-terra",effort="medium",implementation=run.digest(Path(__file__))))
    configs={ip:load(root/("db-"+ip)/"config.json") for ip in ("SYSC","DAC0")}
    run.subprocess.run([*run.PG,"start"],check=True)
    try:
        before={k:counts(v) for k,v in configs.items()}
        def job(name,rep):
            case=cases[name]
            folder=parent/f"{name}-{rep}"
            (folder/"empty").mkdir(parents=True)
            cfg=dict(configs[case["ip"]],workspace=str(folder/"empty"),resources=[],trial_mode="direct")
            cfg["registered_catalog"]=cfg.pop("svd_catalog")
            for key in ("svd_file","svd_bindings"):cfg.pop(key,None)
            save(folder/"config.json",cfg)
            (folder/"task.txt").write_text(case["q"],encoding="utf8")
            with (folder/"run.out").open("wb") as out,(folder/"run.err").open("wb") as err:
                rc=run.subprocess.run([sys.executable,"-B",__file__,"reader",str(folder)],stdout=out,stderr=err).returncode
            save(folder/"exit.json",dict(rc=rc))
            if not (folder/"B/result.json").exists():raise RuntimeError(f"Reader failed: {folder}")
        with ThreadPoolExecutor(max_workers=4) as ex:
            pending=[ex.submit(job,n,rep) for rep in (1,2) for n in cases]
            pending.extend(ex.submit(run_reader,parent,configs[cases[n]["ip"]],n+"-direct",cases[n],"direct") for n in ("bitflip","encoding"))
            for f in pending:f.result()
        after={k:counts(v) for k,v in configs.items()}
        save(parent/"counts.json",dict(before=before,after=after))
        assert after==before
    finally:run.subprocess.run([*run.PG,"stop"],check=True)


if __name__=="__main__":
    if sys.argv[1]=="reader":sys.exit(reader(Path(sys.argv[2]).resolve()))
    execute(Path(sys.argv[1]).resolve())
