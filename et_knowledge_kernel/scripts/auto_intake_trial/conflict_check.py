"""Re-deliver the exact two failed reader answers, then run independent readers on the same databases."""
import argparse
import shutil
import sys
from pathlib import Path
from unittest.mock import patch
import run
import run_codex as host
from complete_readers import complete
from run import load,save

def one(folder):
    old=folder/"B-contained"
    dest=folder/"fixed-replay"
    config=folder/"reader-config.json"
    args=argparse.Namespace(config=config,task=folder/"B.txt",output=dest,model="gpt-6.1-terra",
                            effort="medium",sandbox="read-only",actor="replay-reader")
    def same_model(cmd,**kw):
        assert cmd[:2]==["codex","exec"]
        kw["stdout"].write((old/"host.jsonl").read_bytes())
        shutil.copyfile(old/"submission.json",dest/"submission.json")
    with patch.object(host.subprocess,"run",same_model):
        assert host.run(args)==0
    given=load(old/"submission.json")
    rows=load(dest/"result.json")["handoff"]
    assert given==load(dest/"submission.json")
    assert rows and all(r["status"]=="conflict" and r.get("ref") for r in rows),rows
    assert all(run.json.loads(s)["request"]["op"]!="contribute" for s in (dest/"kernel.jsonl").read_bytes().splitlines())
    new=folder/"fixed-live"
    new.mkdir()
    for n in ("B.txt","reader-config.json"):shutil.copyfile(folder/n,new/n)
    complete(new)
    live=load(new/"B-contained/result.json")
    save(new/"verified.json",dict(handoff=live["handoff"],answer=live["answer"]))
    assert live["handoff"] and all(r["status"]=="conflict" for r in live["handoff"])

if __name__=="__main__":
    base=Path(sys.argv[1]).resolve()
    # The replay temporarily replaces subprocess.run inside this process.
    # Keep the two paired replays sequential.
    for v in ("candidate","baseline"):one(base/v/"equal")
