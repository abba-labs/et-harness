"""Blind reader confinement in a separate process. The project host and database path stay real."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import run
import run_codex as host

def main():
    cfg, task, out=map(Path,sys.argv[1:4])
    native=subprocess.run
    def confined(cmd,**kwargs):
        assert cmd[:2]==["codex","exec"]
        if "--db-only" in sys.argv[4:]:
            cmd=list(cmd)
            pos=next(i for i,s in enumerate(cmd) if s.startswith("developer_instructions="))
            original=json.loads(cmd[pos].split("=",1)[1])
            cmd[pos]="developer_instructions="+json.dumps(original+"\n本次读者只可使用随请求交付的数据库记录。没有依据时直接说明缺口；无需调用工具寻找其他来源。",ensure_ascii=False)
        flags=["--ignore-user-config","--disable","shell_tool","--disable","memories",
               "--disable","plugins","-c",'web_search="disabled"',"-c","project_doc_max_bytes=0"]
        return native(cmd[:2]+flags+cmd[2:],**kwargs)
    args=argparse.Namespace(config=cfg,task=task,output=out,actor="isolated-reader",
                            model="gpt-6.1-terra",effort="medium",sandbox="read-only")
    with patch.object(host.subprocess,"run",confined):
        status=host.run(args)
    events=[json.loads(s) for s in (out/"host.jsonl").read_bytes().splitlines() if s]
    actions=[e["item"] for e in events if e.get("item",{}).get("type") in
             {"command_execution","mcp_tool_call","web_search","collab_tool_call","file_change"}]
    run.save(out/"isolation.json",dict(tool_events=actions,flags=flags_for_receipt(),explicit_reader_scope="--db-only" in sys.argv[4:]))
    return 4 if actions else status


def flags_for_receipt():
    return dict(user_config=False,shell=False,memories=False,plugins=False,web_search=False,project_docs=False)


if __name__=="__main__":
    sys.exit(main())
