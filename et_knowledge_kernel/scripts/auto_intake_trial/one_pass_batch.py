"""Replay live, isolated selector inputs with several independent questions per call."""
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import run
import candidate
from latency_warm import Server, Trace
from run import load, save


def main(root):
    dest=root/"batch"
    dest.mkdir()
    (dest/"empty").mkdir()
    server=Server(dest)
    wag=root.parent/"auto-intake-20261129-105311/recovery/history/wag/candidate"
    cases=load(root/"freeze.json")["cases"]
    out=[]
    try:
        for rep in (1,2):
            # Put the very same flash field in a required question and a background-only question.
            for subset in (("status","software","wag"),("baud","joint","fifo")):
                folder=dest/(str(rep)+"-"+"-".join(subset))
                folder.mkdir()
                questions,rows,oracles,controls={},{},{},{}
                for i,name in enumerate(subset):
                    p=wag if name=="wag" else root/f"{name}-{rep}-signal"/"control"
                    if not (p/"selector-input.json").exists():
                        continue  # Identical empty-pool short circuit on both paths.
                    tag=str(i)
                    original=load(p/"selector-input.json")
                    questions[tag]=original["question"]
                    keys={f["id"]:f["field"] for f in original["fields"]}
                    controls[tag]=[keys[f["id"]] for f in load(p/"selected.json")["selected"]]
                    oracles[tag]=[] if name=="wag" else cases[name]["core"]
                    for f in original["fields"]:
                        rows[tag+" | "+f["field"]]=dict(text=f["quote"])
                def rpc(cmd,**opts):
                    cmd=list(cmd)
                    i=next(i for i,v in enumerate(cmd) if v.startswith("developer_instructions="))
                    base=json.loads(cmd[i].split("=",1)[1])
                    base+=" 本次有多道独立问题。每个字段名前的编号指定所属问题。分别筛选，只能用属于同一编号的字段回答该题，最后汇总所选字段。"
                    cmd[i]="developer_instructions="+json.dumps(base,ensure_ascii=False)
                    trace=Trace()
                    server.select(trace,"warm",folder,folder,cmd,**opts)
                    save(folder/"trace.json",trace.events)
                t=time.perf_counter()
                with patch.object(candidate,"subprocess",SimpleNamespace(run=rpc)):
                    chosen=candidate.select(json.dumps(questions,ensure_ascii=False),rows,folder,root/"empty")
                seconds=time.perf_counter()-t
                for tag in questions:
                    got=sorted(k.split(" | ",1)[1] for k in chosen if k.startswith(tag+" | "))
                    out.append(dict(repeat=rep,case=subset[int(tag)],batch=folder.name,seconds=seconds,
                                    got=got,control=sorted(controls[tag]),expected=sorted(oracles[tag]),
                                    available=[k.split(" | ",1)[1] for k in rows if k.startswith(tag+" | ")]))
                save(dest/"score.json",out)
    finally:
        server.close()


if __name__=="__main__":main(Path(sys.argv[1]).resolve())
