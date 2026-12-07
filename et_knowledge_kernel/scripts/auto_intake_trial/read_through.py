"""Read-only experimental adapter over the registered catalog and the kernel's source decisions."""
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

import run
import candidate
import reader
from latency_warm import Server, Trace
from registered_search import RegisteredSearch
from run import load, save


class ReadThrough(RegisteredSearch):
    def begin(self,task):
        cfg=self.config
        folder=Path(sys.argv[3])
        start=time.perf_counter()
        candidates=self.request("lookup",clues=task)
        nodes=list(dict.fromkeys(c["node"] for c in candidates if c["node"] in cfg["peripherals"]))
        self.routed_peripherals=tuple(cfg["peripherals"][n] for n in nodes)
        evidence=self.registered_rows(task,nodes)
        fetched=time.perf_counter()
        save(folder/"retrieved.json",evidence)
        selector_s=0
        if cfg["trial_mode"]=="filtered" and evidence:
            sd=folder/"selection"
            (sd/"empty").mkdir(parents=True)
            server=Server(sd)
            try:
                def rpc(cmd,**opts):server.select(Trace(),"warm",sd,sd,cmd,**opts)
                t=time.perf_counter()
                with patch.object(candidate,"subprocess",SimpleNamespace(run=rpc)):
                    selected=candidate.select(task,evidence,sd,sd/"empty")
                selector_s=time.perf_counter()-t
                evidence={k:v for k,v in evidence.items() if k in selected}
            finally:server.close()
        save(folder/"timing.json",dict(retrieve_ms=(fetched-start)*1000,selector_s=selector_s,
                                       prepare_ms=(time.perf_counter()-start)*1000))
        return evidence

    def finish(self,entries,citations):
        return [dict(key=k,status="read_registered_source",ref=entries[k]["ref"]) for k in citations if k in entries]


def context(cfg,entries):
    rows=[dict(field=key,source=r["ref"],properties=r["properties"],
               **({"source_decision":r["update"]} if "update" in r else {})) for key,r in entries.items()]
    return ("以下是已登记知识库的查询结果。请回答用户问题，并在 evidence 中列出实际援引的 field；"
            "依据不足时指出缺口。有来源决定时说明适用结论和旧说法的地位。\n"+
            json.dumps(rows,ensure_ascii=False))


if __name__=="__main__":
    cfg=load(Path(sys.argv[1]))
    if cfg["trial_mode"]=="empty":
        sys.exit(reader.main())
    with patch.object(reader.host,"ProjectPlugin",ReadThrough),patch.object(reader.host,"context",context):
        sys.exit(reader.main())
