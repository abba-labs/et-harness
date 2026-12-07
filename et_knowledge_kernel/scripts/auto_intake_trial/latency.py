"""Instrument real post-delivery runs; original selectors, source checks and PG writes are retained."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread
import time
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import run
import candidate
import candidate_v2
from run import Kernel, ROOT, TESTS, load, save

ORIGINAL = TESTS/"auto-intake-final-20261129-110243"
DEV = TESTS/"auto-intake-20261129-105311"
CASES = {
    "aes": (ORIGINAL/"aes_dma-1", ORIGINAL/"aes_dma-1/candidate", "AES.CRTL.DMA_MODE"),
    "xbar": (ORIGINAL/"xbar_key-1", ORIGINAL/"xbar_key-1/candidate", "XBAR.KEY.XBAR_KEY"),
    "spi": (DEV/"spi_rx-2", DEV/"recovery/spi/genuine", "SPI0.RXFTLR.RFT"),
}
FLAGS = {
    "default": [],
    "no_hooks": ["--disable","hooks"],
    "lean": ["--ignore-user-config","--disable","hooks","--disable","plugins","--disable","shell_tool",
             "--disable","memories","-c",'web_search="disabled"',"-c","project_doc_max_bytes=0"],
}


class Trace:
    def __init__(self):
        self.start=time.perf_counter_ns()
        self.events=[]

    def point(self,name,**details):
        self.events.append(dict(t_ms=(time.perf_counter_ns()-self.start)/1e6,event=name,**details))

    def timed(self,name,fn,*args,**kwargs):
        self.point(name+"+")
        try:return fn(*args,**kwargs)
        finally:self.point(name+"-")


def cli(trace,mode,archive,folder,cmd,**options):
    assert cmd[:2]==["codex","exec"] and options["check"]
    supplied=json.loads(options["input"])
    assert supplied==load(archive/"selector-input.json"),"payload differs from frozen A"
    trace.point("cli+",payload_bytes=len(options["input"]),field_count=len(supplied["fields"]))
    if mode=="replay":
        save(folder/"selected.json",load(archive/"selected.json"))
        trace.point("cli-")
        return
    argv=cmd[:2]+FLAGS[mode]+cmd[2:]
    proc=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    trace.point("spawn")
    def drain(pipe,output,stream):
        with pipe:
            for raw in pipe:
                if stream=="stdout":
                    item=json.loads(raw)
                    trace.point(item["type"],kind=item.get("item",{}).get("type"),usage=item.get("usage"))
                    output.write(raw)
                else:
                    output.write(raw)
                    msg=raw.decode("utf8",errors="replace").lower()
                    for tag,needle in (("mcp_retry","retrying attempt"),("mcp_failed","mcp server startup failed"),
                                       ("hook_log","hook"),("mcp_shutdown","during shutdown")):
                        if needle in msg:trace.point(tag)
    readers=[Thread(target=drain,args=(proc.stdout,options["stdout"],"stdout")),
             Thread(target=drain,args=(proc.stderr,options["stderr"],"stderr"))]
    for reader in readers:reader.start()
    try:
        proc.stdin.write(options["input"])
        proc.stdin.close()
        rc=proc.wait(timeout=options["timeout"])
    finally:
        if proc.poll() is None:proc.kill()
        proc.wait()
        for reader in readers:reader.join()
    trace.point("cli-")
    if rc:raise subprocess.CalledProcessError(rc,argv)


def once(root,pg,case,mode,label,model_call=cli):
    original,archive,expected=CASES[case]
    dest=root/label
    dest.mkdir()
    cfg=load(original/"candidate/config.json")
    db="lat_"+uuid4().hex[:16]
    subprocess.run([*pg,"psql","-At","-d","postgres","-c","CREATE DATABASE "+db],check=True,stdout=subprocess.DEVNULL)
    cmd=[s if not s.startswith("ET_KERNEL_DATABASE=") else "ET_KERNEL_DATABASE="+db for s in cfg["kernel"]]
    cmd=["ET_KERNEL_PG_INSTANCE=intake" if s.startswith("ET_KERNEL_PG_INSTANCE=") else s for s in cmd]
    cmd.insert(cmd.index("bash"),"ET_KERNEL_TRIAL_ID="+os.environ["ET_KERNEL_TRIAL_ID"])
    cfg["kernel"]=cmd
    save(dest/"config.json",cfg)
    node=next(iter(cfg["peripherals"]))
    # As in the original test, initialize and verify the empty snapshot outside the timed section.
    with run.transport(cfg,"setup",dest) as k:
        assert not k.ask("current",node=node)["proposals"]
    src=original/"A"
    question=(src/"user.txt").read_text(encoding="utf8").strip()
    trace=Trace()
    trace.point("start")
    k=trace.timed("open_kernel",Kernel,[*cmd,"engineer"],dest)
    try:
        orig_ask=k.ask
        def measured_ask(op,**kw):return trace.timed("kernel."+op,orig_ask,op,**kw)
        def capture(cmd,**kw):return model_call(trace,mode,archive,dest,cmd,**kw)
        with ExitStack() as stack:
            for module,name in ((candidate,"pool"),(candidate_v2,"field_evidence")):
                fn=getattr(module,name)
                def wrapped(*a,_fn=fn,_name=name,**kw):return trace.timed(_name,_fn,*a,**kw)
                stack.enter_context(patch.object(module,name,wrapped))
            stack.enter_context(patch.object(candidate,"subprocess",SimpleNamespace(run=capture)))
            stack.enter_context(patch.object(k,"ask",measured_ask))
            trace.point("read_input+")
            entries,answer,result=(load(src/f) for f in ("entries.json","submission.json","result.json"))
            trace.point("read_input-")
            candidate_v2.deliver(cfg,k,entries,answer,result,question,dest,root/"empty")
        trace.point("receipt")
    finally:
        k.close()
        trace.point("cleanup")
        save(dest/"timeline.json",sorted(trace.events,key=lambda e:e["t_ms"]))
    with run.transport(cfg,"audit",dest) as k:
        state=k.ask("current",node=node)
    refs=[r["source_ref"].split("#")[-1] for r in state["proposals"]]
    save(dest/"check.json",dict(case=case,mode=mode,database=db,refs=refs,expected=expected,passed=refs==[expected]))
    print(label,refs,flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--rounds",type=int,default=2)
    args=p.parse_args()
    trial=uuid4().hex[:8]
    root=TESTS/("intake-latency-"+trial)
    root.mkdir()
    (root/"empty").mkdir()
    os.environ["ET_KERNEL_TRIAL_ID"]=trial
    os.environ["WSLENV"]=":".join(v for v in (os.environ.get("WSLENV",""),"ET_KERNEL_TRIAL_ID") if v)
    pg=["wsl","-d","Ubuntu","--","env","ET_KERNEL_PG_INSTANCE=intake","ET_KERNEL_TRIAL_ID="+trial,
        "bash","scripts/postgres-local.sh"]
    arms=["default","no_hooks","lean","replay"]
    schedule=[]
    for repeat in range(args.rounds):
        for i,case in enumerate(CASES):
            order=arms[i:]+arms[:i]
            if repeat%2:order=order[::-1]
            schedule.extend((case,mode,f"r{repeat+1}-{case}-{mode}") for mode in order)
    save(root/"protocol.json",dict(schedule=schedule,flags=FLAGS,model="gpt-6.1-terra",effort="medium",
         start="before opening the kernel transport and reading A artifacts",end="decision receipt saved",
         replay="frozen selector response after verifying identical payload; still validates sources and creates a new proposal"))
    print(root,flush=True)
    subprocess.run([*pg,"start"],check=True,stdout=subprocess.DEVNULL)
    try:
        for case,mode,label in schedule:once(root,pg,case,mode,label)
    finally:subprocess.run([*pg,"stop"],check=True)

if __name__=="__main__":main()
