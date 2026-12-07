"""A task-scoped, read-only MCP search over the same registered field retrieval used for prefill."""
import json
from pathlib import Path
import sys
import time

import run
from read_through import ReadThrough
from run import load


def serve(folder):
    cfg=load(folder/"config.json")
    question=(folder/"task.txt").read_text(encoding="utf8")
    tool=dict(name="search",description="按工程关键词检索本任务所涉芯片外设的登记原文。可用中文、英文或缩写。",
              inputSchema=dict(type="object",required=["query"],additionalProperties=False,
                               properties={"query":{"type":"string","maxLength":300}}),
              annotations=dict(readOnlyHint=True,destructiveHint=False,openWorldHint=False))
    with run.transport(cfg,"read-only-retriever",folder) as kernel:
        allowed=[r["node"] for r in kernel.ask("lookup",clues=question) if r["node"] in cfg["peripherals"]]
        store=ReadThrough(cfg,kernel.ask)
        for raw in sys.stdin.buffer:
            msg=json.loads(raw)
            if "id" not in msg:continue
            response=dict(jsonrpc="2.0",id=msg["id"])
            meth=msg.get("method")
            if meth=="initialize":
                response["result"]=dict(protocolVersion=msg["params"]["protocolVersion"],capabilities={"tools":{}},
                                        serverInfo={"name":"registered_knowledge","version":"1"})
            elif meth=="tools/list":response["result"]=dict(tools=[tool])
            elif meth=="tools/call" and msg["params"]["name"]=="search":
                try:
                    t=time.perf_counter()
                    query=msg["params"]["arguments"]["query"]
                    if not isinstance(query,str) or not 0<len(query.strip())<=300:raise ValueError("invalid query")
                    records=store.registered_rows(query,allowed)
                    with (folder/"tool-reads.jsonl").open("a",encoding="utf8") as log:
                        log.write(json.dumps(dict(query=query,records=records,ms=(time.perf_counter()-t)*1000),ensure_ascii=False)+"\n")
                    response["result"]=dict(content=[dict(type="text",text=json.dumps(records,ensure_ascii=False))],isError=False)
                except (KeyError,ValueError,OSError,RuntimeError) as e:
                    response["result"]=dict(content=[dict(type="text",text=str(e))],isError=True)
            elif meth=="ping":response["result"]={}
            else:response["error"]=dict(code=-32601,message="Method unavailable")
            print(json.dumps(response,ensure_ascii=True),flush=True)


if __name__=="__main__":serve(Path(sys.argv[1]).resolve())
