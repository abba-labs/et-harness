"""Repeat byte-identical inputs after one conflicting result; no selector or rule changes."""
import json
import sys
from pathlib import Path
from latency_warm import Server
from property_trial import select_batch
from run import load, save


def main(root):
    dest=root/"mixed-repeat"
    (dest/"empty").mkdir(parents=True)
    server=Server(dest)
    cases=("frequency","watermark")
    summary=[]
    try:
        for rep in (1,2,3):
            order=("cross-file-links","cross-file-delivery") if rep%2 else ("cross-file-delivery","cross-file-links")
            for arm in order:
                base=root/arm
                original=load(base/"batch-1/selector-input.json")
                prompts=json.loads(original["question"])
                group=[(n,dict(question=prompts[str(i)],rows=load(base/"offers"/n/"input.json")["rows"])) for i,n in enumerate(cases)]
                folder=dest/f"{rep}-{arm}"
                got=select_batch(server,dest,folder,group,"properties")
                assert load(folder/"selector-input.json")==original
                for n in cases:
                    expected=load(base/"freeze.json")["cases"][n]["core"]
                    summary.append(dict(rep=rep,arm=arm,task=n,expected=expected,got=list(got[n]["description"]),
                                        exact=set(expected)==set(got[n]["description"])))
                save(dest/"score.json",summary)
    finally:server.close()


if __name__=="__main__":main(Path(sys.argv[1]).resolve())
