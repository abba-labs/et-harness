"""Isolated test of answering from the registered SVD without a prior contribution."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import run
from run import HERE, TESTS, load, save


CASES=load(HERE/"read_through_cases.json")


def run_reader(root,cfg,name,case,arm):
    folder=root/name
    empty=folder/"empty"
    empty.mkdir(parents=True)
    config=dict(cfg,workspace=str(empty),resources=[],trial_mode=arm)
    config["registered_catalog"]=config.pop("svd_catalog")
    for k in ("svd_file","svd_bindings"):config.pop(k,None)
    save(folder/"config.json",config)
    (folder/"task.txt").write_text(case["q"],encoding="utf8")
    with (folder/"run.out").open("wb") as out,(folder/"run.err").open("wb") as err:
        rc=subprocess.run([sys.executable,"-B",str(HERE/"read_through.py"),str(folder/"config.json"),
                           str(folder/"task.txt"),str(folder/"B"),"--db-only"],stdout=out,stderr=err).returncode
    save(folder/"exit.json",dict(rc=rc))
    if not (folder/"B/result.json").is_file():
        raise RuntimeError(f"reader failed at {folder}, rc={rc}")


def counts(cfg):
    db=next(k.split("=",1)[1] for k in cfg["kernel"] if k.startswith("ET_KERNEL_DATABASE="))
    tables=("et_proposal","et_observation","et_short_input","et_source_event")
    sql="SELECT "+", ".join("(SELECT count(*) FROM "+table+")" for table in tables)
    vals=subprocess.check_output([*run.PG,"psql","-At","-d",db,"-c",sql],encoding="utf8").strip().split("|")
    return dict(zip(tables,map(int,vals)))


def run_suite(root):
    cfgs={ip:run.database(root/("db-"+ip),ip,[]) for ip in sorted({c["ip"] for c in CASES.values()})}
    before={ip:counts(cfg) for ip,cfg in cfgs.items()}
    save(root/"before.json",before)
    assert all(not any(c.values()) for c in before.values())
    jobs=[]
    for i,(n,c) in enumerate(CASES.items()):
        modes=["empty","direct","filtered"]
        for arm in modes[i%3:]+modes[:i%3]:
            jobs.append((root,cfgs[c["ip"]],n+"-"+arm,c,arm))
    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(lambda args:run_reader(*args),jobs))
    after={ip:counts(cfg) for ip,cfg in cfgs.items()}
    save(root/"after-empty-phase.json",after)
    assert before==after
    cfg=cfgs["WDG0"]
    fix=load(TESTS/"path-reverse-20261129/fixture.json")
    driver=run.SDK/"DFP/Drivers/ET6x_Driver/Src/et6x_wdg.c"
    wrong,right=fix["wrong"],fix["right"]
    assert run.digest(driver)==wrong["source_ref"].split(":")[-1].split("#")[0]
    assert wrong["quote"] in driver.read_text(encoding="utf8").splitlines()[45]
    policy=dict(fix["policy"],node="et6801.wdg0")
    policy["policy"]=dict(policy["policy"],sources=[wrong,right])
    admin=dict(cfg,kernel=list(cfg["kernel"]))
    admin["kernel"].insert(admin["kernel"].index("bash"),"ET_KERNEL_CAN_REVIEW=1")
    with run.transport(admin,"test-source-owner",root) as k:
        field=k.ask("svd_field",source_ref=right["source_ref"])
        assert field["active"] and field["properties"]["字段说明"]==right["quote"]
        k.ask(**policy)
        k.ask("contribute",source_ref=wrong["source_ref"],claim=wrong["value"])
    save(root/"correction-sources.json",dict(driver=str(driver),line=46,original=wrong,corrected=right,policy=policy))
    lo=counts(cfg)
    run_reader(root,cfg,"lower-source",CASES["halt"],"direct")
    assert lo==counts(cfg)
    with run.transport(cfg,"second-contributor",root) as k:
        k.ask("contribute",source_ref=right["source_ref"],claim=right["value"])
        save(root/"source-history.json",k.ask("source_history",node="et6801.wdg0"))
    hi=counts(cfg)
    with ThreadPoolExecutor(max_workers=3) as ex:
        cases=[("corrected-1","halt"),("corrected-2","halt"),("unrelated-after","unlock")]
        list(ex.map(lambda pair:run_reader(root,cfg,pair[0],CASES[pair[1]],"direct"),cases))
    save(root/"after-correction.json",dict(after_low_write=lo,after_high_write=hi,after_queries=counts(cfg)))
    assert hi==counts(cfg)


if __name__=="__main__":
    trial=uuid4().hex[:8]
    root=TESTS/("read-through-"+trial)
    root.mkdir()
    os.environ["ET_KERNEL_TRIAL_ID"]=trial
    os.environ["WSLENV"]=":".join(x for x in (os.environ.get("WSLENV"),"ET_KERNEL_TRIAL_ID") if x)
    os.environ["PYTHONIOENCODING"]="utf8"
    run.PG=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in run.PG]
    cfg=load(run.BASE)
    cfg["kernel"]=[s.replace("INSTANCE=stage1","INSTANCE=intake") for s in cfg["kernel"]]
    cfg["kernel"].insert(cfg["kernel"].index("bash"),"ET_KERNEL_TRIAL_ID="+trial)
    run.BASE=root/"template.json"
    save(run.BASE,cfg)
    version=Path(cfg["svd_catalog"])/cfg["source"].split(":")[-1]
    assert run.digest(version/"original.svd")==cfg["source"].split(":")[-1]
    save(root/"freeze.json",dict(cases=CASES,source=cfg["source"],code=run.digest(HERE/"read_through.py"),
        scoring="Exact required field refs from source, abstain for board measurement, separately count context noise and extra citations."))
    print(root,flush=True)
    subprocess.run([*run.PG,"start"],check=True)
    try:run_suite(root)
    finally:subprocess.run([*run.PG,"stop"],check=True)
