"""Repeat the frozen final tasks with author access restricted to the project-files MCP."""
import argparse
import json
from unittest.mock import patch
import final_trial
import run
import run_codex as host
from complete_readers import complete
from run import HERE,Path,sys,os,subprocess

def author(cfg_path,question,folder,actor):
    task=folder.with_suffix(".txt")
    task.write_text(question,encoding="utf8")
    with folder.with_suffix(".stdout").open("wb") as out,folder.with_suffix(".stderr").open("wb") as err:
        call=subprocess.run([sys.executable,"-B",str(HERE/"confirmed.py"),"author",str(cfg_path),str(task),
                             str(folder),actor],stdout=out,stderr=err,env=dict(os.environ,PYTHONIOENCODING="utf8"))
    if not (folder/"result.json").exists(): raise RuntimeError(f"{folder}: {call.returncode}")
    return call.returncode

def one(cfg,task,dest,actor):
    original=subprocess.run
    def scoped(cmd,**kwargs):
        assert cmd[:2]==["codex","exec"]
        return original(cmd[:2]+["--ignore-user-config","--disable","memories","--disable","shell_tool",
                                 "--disable","plugins","-c",'web_search="disabled"',"-c","project_doc_max_bytes=0"]+cmd[2:],**kwargs)
    args=argparse.Namespace(config=Path(cfg),task=Path(task),output=Path(dest),actor=actor,
                            model="gpt-6.1-terra",effort="medium",sandbox="read-only")
    with patch.object(host.subprocess,"run",scoped):
        return host.run(args)

if __name__=="__main__":
    if sys.argv[1:2]==["author"]:
        sys.exit(one(*sys.argv[2:]))
    run.engine=author
    final_trial.read=complete
    final_trial.execute()
