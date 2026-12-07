"""Compare fresh, isolated model threads on one stdio server with the exec-per-decision host."""
import json
import argparse
import os
from pathlib import Path
from queue import Queue, Empty
import subprocess
import sys
from threading import Thread
import time
from uuid import uuid4

from latency import CASES, FLAGS, TESTS, Trace, cli, load, once, save


def file_cli(trace,mode,archive,dest,cmd,**opts):
    # Match the historical file redirection exactly; observe output from a separate read handle.
    assert json.loads(opts["input"])==load(archive/"selector-input.json")
    trace.point("cli+")
    cmd=cmd[:2]+FLAGS[mode]+cmd[2:]
    proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=opts["stdout"],stderr=opts["stderr"])
    trace.point("spawn")
    try:
        proc.stdin.write(opts["input"])
        proc.stdin.close()
        ready=False
        pending=b""
        deadline=time.monotonic()+opts["timeout"]
        with (dest/"selector.jsonl").open("rb") as stream:
            while True:
                exited=proc.poll() is not None
                parts=(pending+stream.read()).split(b"\n")
                pending=parts.pop()
                for raw in parts:
                    if raw.strip():
                        e=json.loads(raw)
                        trace.point(e["type"],kind=e.get("item",{}).get("type"),usage=e.get("usage"))
                if not ready and (dest/"selected.json").exists():
                    try:ready="selected" in load(dest/"selected.json")
                    except (ValueError,OSError):pass
                    if ready:trace.point("output_file_ready")
                if exited:
                    trace.point("process_exit",returncode=proc.returncode)
                    break
                if time.monotonic()>deadline:raise TimeoutError("selector")
                time.sleep(.01)
        if proc.returncode:raise subprocess.CalledProcessError(proc.returncode,cmd)
    finally:
        if proc.poll() is None:proc.kill()
        proc.wait()
    trace.point("cli-")


class Server:
    def __init__(self,root):
        self.root=root
        self.serial=0
        self.incoming=Queue()
        self.trace=Trace()
        self.stderr=(root/"server.stderr").open("wb")
        self.proc=subprocess.Popen(["codex","app-server","--stdio"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                   stderr=self.stderr)
        def listen():
            try:
                for line in self.proc.stdout:self.incoming.put(json.loads(line))
            finally:self.incoming.put(None)
        self.reader=Thread(target=listen,daemon=True)
        self.reader.start()
        try:
            self.rpc("initialize",dict(clientInfo=dict(name="intake_benchmark",version="1.0")))
            self.send(dict(method="initialized"))
            self.trace.point("initialized")
        except BaseException:
            self.close()
            raise

    def send(self,message):
        self.proc.stdin.write(json.dumps(message,ensure_ascii=False).encode()+b"\n")
        self.proc.stdin.flush()

    def next(self):
        try:msg=self.incoming.get(timeout=90)
        except Empty:raise TimeoutError("server did not reply within 90 seconds")
        if msg is None:raise EOFError("server closed")
        if "method" in msg and "id" in msg:
            self.send(dict(id=msg["id"],error=dict(code=-32601,message="Tool or approval outside selector scope")))
            raise RuntimeError("Unexpected server request: "+msg["method"])
        return msg

    def rpc(self,method,params):
        self.serial+=1
        self.send(dict(id=self.serial,method=method,params=params))
        while True:
            msg=self.next()
            if msg.get("id")==self.serial:
                if "error" in msg:raise ValueError(msg["error"])
                return msg["result"]

    def select(self,trace,mode,archive,dest,cmd,validator=None,**options):
        trace.point("cli+")
        payload=options["input"].decode()
        assert json.loads(payload)==load(archive/"selector-input.json")
        instruction=json.loads(next(a.split("=",1)[1] for a in cmd if a.startswith("developer_instructions=")))
        meta=self.rpc("thread/start",dict(cwd=str(self.root/"empty"),model="gpt-6.1-terra",sandbox="read-only",
                       ephemeral=True,developerInstructions=instruction,approvalPolicy="never"))
        thread=meta["thread"]["id"]
        trace.point("thread.started",thread=thread,model=meta.get("model"))
        result=self.rpc("turn/start",dict(threadId=thread,model="gpt-6.1-terra",effort="medium",
                    input=[dict(type="text",text=payload)],outputSchema=load(dest/"selector-schema.json")))
        turn=result["turn"]["id"]
        trace.point("turn.started")
        answer=None
        token_data=None
        first_output=None
        last_output=None
        chunks=0
        while True:
            msg=self.next()
            method=msg.get("method","")
            p=msg.get("params",{})
            if p.get("threadId")!=thread:continue
            if method=="thread/tokenUsage/updated":
                token_data=p.get("tokenUsage")
            if method=="item/agentMessage/delta" and p.get("turnId")==turn and p.get("delta"):
                chunks+=1
                last_output=(time.perf_counter_ns()-trace.start)/1e6
                if first_output is None:
                    first_output=last_output
                    trace.point("first_answer_chunk")
            if method=="item/completed" and p.get("turnId")==turn:
                item=p["item"]
                trace.point("item.completed",kind=item["type"])
                if item["type"]=="agentMessage":answer=item["text"]
                elif item["type"] not in ("reasoning","userMessage"):
                    raise RuntimeError("Unexpected selector item: "+item["type"])
            if method=="turn/completed" and p["turn"]["id"]==turn:
                completed=p["turn"]
                if completed["status"]!="completed" or completed.get("error") or answer is None:
                    raise RuntimeError("No completed structured result: "+str(completed.get("error")))
                trace.point("turn.completed",duration_ms=completed.get("durationMs"),usage=token_data)
                break
        content=json.loads(answer)
        if validator is None:
            ids={f["id"] for f in json.loads(payload)["fields"]}
            if set(content)!={"selected"} or not isinstance(content["selected"],list):
                raise ValueError("Malformed selection")
            for row in content["selected"]:
                if set(row)!={"id","reason"} or row["id"] not in ids or not isinstance(row["reason"],str):
                    raise ValueError("Invalid selected field")
        else:
            validator(content)
        save(dest/"selected.json",content)
        trace.point("unsubscribe+")
        self.rpc("thread/unsubscribe",dict(threadId=thread))
        trace.point("cli-")
        save(dest/"server-receipt.json",dict(thread=thread,turn=turn,status=completed["status"],
                                            duration_ms=completed.get("durationMs"),usage=token_data,
                                            chunks=chunks,first_chunk_ms=first_output,last_chunk_ms=last_output))

    def close(self):
        self.trace.point("shutdown+")
        self.proc.stdin.close()
        try:self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.reader.join(timeout=2)
        self.stderr.close()
        self.trace.point("shutdown-",returncode=self.proc.returncode)
        save(self.root/"server-lifecycle.json",self.trace.events)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream-only",action="store_true",help="Three additional RPC probes of first visible output.")
    args=parser.parse_args()
    trial=uuid4().hex[:8]
    root=TESTS/("intake-latency-warm-"+trial)
    root.mkdir()
    (root/"empty").mkdir()
    pg=["wsl","-d","Ubuntu","--","env","ET_KERNEL_PG_INSTANCE=intake","ET_KERNEL_TRIAL_ID="+trial,
        "bash","scripts/postgres-local.sh"]
    os.environ["ET_KERNEL_TRIAL_ID"]=trial
    print(root,flush=True)
    subprocess.run([*pg,"start"],check=True)
    try:
        server=Server(root)
        try:
            mode="warm_stream" if args.stream_only else "warm"
            for rep in ((1,) if args.stream_only else (1,2)):
                for case in CASES:
                    once(root,pg,case,mode,f"r{rep}-{case}-{mode}",server.select)
        finally:server.close()
        if args.stream_only:return
        # Recheck timing with the exact original file handles. Vary only the unused connector.
        FLAGS["file_default"]=[]
        FLAGS["no_et_harness"]=["-c","mcp_servers.et_harness.enabled=false"]
        for i,case in enumerate(CASES):
            modes=["file_default","no_et_harness"]
            for mode in modes[::1 if i%2==0 else -1]:
                once(root,pg,case,mode,f"r1-{case}-{mode}",file_cli)
    finally:subprocess.run([*pg,"stop"],check=True)

if __name__=="__main__":main()
