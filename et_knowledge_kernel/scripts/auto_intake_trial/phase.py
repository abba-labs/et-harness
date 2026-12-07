"""Default: re-score archived evidence. --fresh: run independent authors/readers and real PG controls."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

import confirmed
import controls
import final_trial
import ranked_readers
import recovery
import run
from complete_readers import complete
from db_stats import collect
from score import assess,historical
from run import BASE,ROOT,TESTS,load,save

DEV=TESTS/"auto-intake-20261129-105311"
FINAL=TESTS/"auto-intake-final-20261129-110243"


def score(development,final,control_root):
    report=dict(development=assess(development),holdout=assess(final),historical=historical(control_root))
    save(final/"score.json",report)
    for arm in ("development","holdout"):
        print(arm,report[arm]["score"],"incremental ms",report[arm]["incremental_ms"],flush=True)
    print(final/"score.json",flush=True)


def fresh():
    trial_id=uuid.uuid4().hex[:8]
    state=ROOT/".local/r"/trial_id
    state.mkdir(parents=True,exist_ok=False)
    os.environ["ET_KERNEL_TRIAL_ID"]=trial_id
    os.environ["WSLENV"]=":".join(v for v in (os.environ.get("WSLENV",""),"ET_KERNEL_TRIAL_ID") if v)
    folder=TESTS/("auto-intake-replay-"+trial_id)
    folder.mkdir()
    (folder/"empty").mkdir()
    print("Run directory",folder,flush=True)
    save(folder/"run.json",dict(test_id=trial_id,state=str(state),pid=os.getpid()))
    for name in ("TEMP","TMP","TMPDIR"):os.environ[name]=str(ROOT/".local/tmp")
    for script in ("test-project-conflict-citations.py","test-project-field-evidence.py","test-project-materials.py"):
        with (folder/(script+".log")).open("wb") as log:
            subprocess.run([sys.executable,"-B",str(ROOT/"scripts"/script)],stdout=log,stderr=subprocess.STDOUT,check=True)
    original=load(BASE)
    original["kernel"]=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in original["kernel"]]
    save(folder/"control-template.json",original)
    snapshot=folder/"spi_rx-2"
    (snapshot/"A").mkdir(parents=True)
    for name in ("user.txt","entries.json","result.json","submission.json"):
        shutil.copyfile(DEV/"spi_rx-2/A"/name,snapshot/"A"/name)
    (snapshot/"candidate").mkdir()
    shutil.copyfile(DEV/"spi_rx-2/candidate/config.json",snapshot/"candidate/config.json")
    started=[]
    try:
        # Register ownership before start so that a partial initialization can still be closed.
        started.append("intake")
        final_trial.read=complete
        recovery.execute(folder)
        ranked_readers.execute(folder/"ranked-readers",folder/"control-template.json")
        run.engine=confirmed.author
        final_folder=final_trial.execute()
        collect(final_folder)
        collect(folder/"recovery/history")
        started.append("stage1")
        src=Path(load(BASE)["svd_file"]).relative_to(ROOT).as_posix()
        with (folder/"benchmark.log").open("wb") as log:
            subprocess.run(["wsl","-d","Ubuntu","--","bash","scripts/accept-stage1.sh",src],
                           stdout=log,stderr=subprocess.STDOUT,check=True)
        score(DEV,final_folder,folder)
        save(folder/"completed.json",dict(final=str(final_folder),historical=str(folder/"recovery/history"),
                                         benchmark_log=str(folder/"benchmark.log")))
    finally:
        for instance in started:
            subprocess.run(["wsl","-d","Ubuntu","--","env","ET_KERNEL_PG_INSTANCE="+instance,
                            "bash","scripts/postgres-local.sh","stop"],check=False)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fresh",action="store_true")
    args=parser.parse_args()
    if args.fresh:fresh()
    else:score(DEV,FINAL,DEV)
