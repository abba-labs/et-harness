"""Re-run the missed exact identifier, and verify changes with wrong-source counterexamples."""
from concurrent.futures import ThreadPoolExecutor
import copy
import run
import controls
from candidate_v2 import deliver
from final_trial import confined
from run import TESTS,Path,load,save,sys,database,transport,snapshot


def regression(run_dir,dest):
    src=run_dir/"spi_rx-2/A"
    cfg=database(dest/"spi","SPI0",[],load(run_dir/"spi_rx-2/candidate/config.json")["svd_bindings"])
    response=load(src/"submission.json")
    result=load(src/"result.json")
    question=(src/"user.txt").read_text(encoding="utf8")
    for case in ("wrong_version","wrong_instance","no_matching_id","outside_read_span","genuine"):
        out=dest/"spi"/case
        out.mkdir()
        alt=copy.deepcopy(cfg)
        seen=copy.deepcopy(result)
        submitted=copy.deepcopy(response)
        if case=="wrong_version":
            for binding in alt["svd_bindings"].values():binding["version"]="0"*64
        elif case=="wrong_instance":
            for binding in alt["svd_bindings"].values():binding["instances"]=["SPI2"]
        elif case=="no_matching_id":
            submitted["evidence"]=["SPI2.RXFTLR.RFT"]
        elif case=="outside_read_span":
            for path in seen["file_reads"]:
                if path.lower().endswith(".svd"):
                    for ref in seen["file_reads"][path]:ref.update(start=1,end=2)
        with transport(cfg,"regression",out) as k:
            deliver(alt,k,load(src/"entries.json"),submitted,seen,question,out,run_dir/"empty")
        state=snapshot(cfg,out)
        save(out/"after.json",state)
        refs=[x["source_ref"].split("#")[-1] for x in state["proposals"]]
        assert refs==(["SPI0.RXFTLR.RFT"] if case=="genuine" else []),(case,refs)
    confined(cfg,run.CASES["spi_rx"]["b"],dest/"spi")


def execute(run_dir):
    dest=run_dir/"recovery"
    dest.mkdir()
    (dest/"empty").mkdir()
    controls.isolate()
    run.BASE=run_dir/"control-template.json"
    controls.finish=deliver
    controls.reader=confined
    tasks=[(regression,(run_dir,dest)),(controls.negative,(dest,)),(controls.ranked,(dest,)),
           (controls.repeat,(dest,))]+[(controls.old,(dest,n)) for n in controls.HISTORY]
    errors=[]
    with ThreadPoolExecutor(max_workers=3) as ex:
        jobs=[ex.submit(f,*args) for f,args in tasks]
        for (f,args),j in zip(tasks,jobs):
            try:j.result()
            except Exception as e:errors.append([f.__name__,str(args[-1]),repr(e)])
    save(dest/"errors.json",errors)
    if errors:raise RuntimeError(errors)

if __name__=="__main__":
    execute(Path(sys.argv[1]).resolve())
