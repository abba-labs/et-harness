"""Run the frozen holdout with eight independent authors and sixteen confined readers."""
import time
from concurrent.futures import ThreadPoolExecutor
import run
from run import HERE,TESTS,BASE,Path,digest,load,save,sys
from controls import isolate
from closed import read
from candidate_v2 import deliver


def confined(cfg,question,folder):
    empty=folder/"empty"
    empty.mkdir()
    pure=dict(cfg,workspace=str(empty),resources=[])
    for k in ("svd_file","svd_catalog","svd_bindings"):
        pure.pop(k,None)
    save(folder/"reader-config.json",pure)
    (folder/"B.txt").write_text(question,encoding="utf8")
    read(folder)


def execute():
    isolate()
    run.CASES=load(HERE/"final_cases.json")
    folder=TESTS/("auto-intake-final-"+time.strftime("%Y%m%d-%H%M%S"))
    run.prepare(folder)
    freeze=load(folder/"freeze.json")
    freeze["files"]["scripts/auto_intake_trial/final_cases.json"]=digest(HERE/"final_cases.json")
    save(folder/"freeze.json",freeze)
    cfg=load(BASE)
    cfg["kernel"]=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in cfg["kernel"]]
    run.BASE=folder/"template.json"
    save(run.BASE,cfg)
    run.finish=deliver
    run.reader=confined
    print(folder,flush=True)
    with ThreadPoolExecutor(max_workers=4) as p:
        jobs={(n,r):p.submit(run.group,folder,n,r) for r in (1,2) for n in run.CASES}
        errors=[]
        for job,future in jobs.items():
            try:future.result()
            except Exception as e:errors.append([job,repr(e)])
    save(folder/"errors.json",errors)
    if errors:raise RuntimeError(errors)
    return folder


if __name__=="__main__":
    execute()
