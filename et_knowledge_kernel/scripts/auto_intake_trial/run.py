"""Run from Windows: python -B scripts/auto_intake_trial/run.py"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TESTS = ROOT/".local/tests"
BASE = TESTS/"field-delivery-20261129/mixed.json"
sys.path.insert(0,str(ROOT/"adapters/project"))
from run_codex import Kernel, load, save
from project_plugin import ProjectPlugin
from candidate import finish

PG = ["wsl","-d","Ubuntu","--","env","ET_KERNEL_PG_INSTANCE=stage1","bash","scripts/postgres-local.sh"]
SDK = Path(load(TESTS/"wdg-path-task-20261129/config.json")["workspace"])
CASES = load(HERE/"cases.json")


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def transport(cfg, actor, folder):
    return contextlib.closing(Kernel([*cfg["kernel"],actor],folder))


def database(folder, ip, files, bindings=None):
    folder.mkdir(parents=True)
    name = "intake_"+uuid.uuid4().hex[:16]
    subprocess.run([*PG,"psql","-At","-d","postgres","-c","CREATE DATABASE "+name],
                   check=True,stdout=subprocess.DEVNULL)
    node = "et6801."+ip.lower()
    save(folder/"taxonomy.json",[dict(id="et6801",label="ET6801"),dict(id=node,label=ip,parent="et6801")])
    cfg = load(BASE)
    cfg.update(peripherals={node:ip},workspace=str(files[0].parent) if files else str(folder),
               resources=list(map(str,files)),svd_bindings=bindings or {})
    if files:
        cfg["svd_bindings"]={digest(files[1]):dict(version=cfg["source"].split(":")[-1],instances=[ip])}
    cfg["kernel"]=["ET_KERNEL_DATABASE="+name if a.startswith("ET_KERNEL_DATABASE=") else a for a in cfg["kernel"]]
    cfg["kernel"][-1]=(folder/"taxonomy.json").relative_to(ROOT).as_posix()
    save(folder/"config.json",cfg)
    with transport(cfg,"initial",folder) as k:
        state=k.ask("current",node=node)
        assert not state["proposals"]
        save(folder/"before.json",state)
    return cfg


def engine(cfg_path, prompt, folder, actor):
    path=folder.with_suffix(".txt")
    path.write_text(prompt,encoding="utf8")
    cmd=[sys.executable,"-B",str(ROOT/"adapters/project/run_codex.py"),str(cfg_path),str(path),str(folder),
         "--actor",actor,"--model","gpt-6.1-terra","--effort","medium"]
    with folder.with_suffix(".stdout").open("wb") as out, folder.with_suffix(".stderr").open("wb") as err:
        run=subprocess.run(cmd,stdout=out,stderr=err,env=dict(os.environ,PYTHONIOENCODING="utf-8"))
    if not (folder/"result.json").exists():
        raise RuntimeError(f"{folder}: host exited {run.returncode}; see stderr")
    return run.returncode


def snapshot(cfg, folder):
    with transport(cfg,"independent-reader",folder) as k:
        state=k.ask("current",node=next(iter(cfg["peripherals"])))
    return state


def reader(cfg, question, folder):
    workspace=folder/"empty"
    workspace.mkdir()
    pure=dict(cfg,workspace=str(workspace),resources=[])
    for name in ("svd_file","svd_catalog","svd_bindings"):
        pure.pop(name,None)
    save(folder/"reader-config.json",pure)
    engine(folder/"reader-config.json",question,folder/"B","reader")


def group(run, name, rep):
    case=CASES[name]
    suite=run/f"{name}-{rep}"
    files=sorted((run/"materials"/case["ip"]).iterdir(),key=lambda p:p.suffix)
    baseline=suite/"baseline"
    candidate=suite/"candidate"
    cfg=database(baseline,case["ip"],files)
    alt=database(candidate,case["ip"],files)
    question=f"请打开 {files[0].parent.as_posix()} 目录，先阅读驱动，再用 SVD 核对，给出两份资料的行号。"+case["a"]
    engine(baseline/"config.json",question,suite/"A","engineer-"+str(rep))
    src=suite/"A"
    with transport(alt,"engineer-"+str(rep),candidate) as kernel:
        finish(alt,kernel,load(src/"entries.json"),load(src/"submission.json"),load(src/"result.json"),
               question,candidate,run/"empty")
    for folder,config in ((baseline,cfg),(candidate,alt)):
        save(folder/"after.json",snapshot(config,folder))
    with ThreadPoolExecutor(max_workers=2) as p:
        list(p.map(lambda x:reader(x[1],case["b"],x[0]),[(baseline,cfg),(candidate,alt)]))
    print("finished",name,rep,flush=True)


def prepare(run):
    run.mkdir()
    (run/"empty").mkdir()
    sources={}
    for case in CASES.values():
        folder=run/"materials"/case["ip"]
        folder.mkdir(parents=True,exist_ok=True)
        for f in (SDK/f"DFP/Drivers/ET6x_Driver/Src/et6x_{case['driver']}.c",SDK/"Tools/RegGen/svd"/case["svd"]):
            shutil.copyfile(f,folder/f.name)
            assert digest(f)==digest(folder/f.name)
            sources[str(f)]=digest(f)
    files = list(HERE.glob("*.py"))+[HERE/"cases.json"]+list((ROOT/"adapters/project").glob("*.py"))
    save(run/"freeze.json",dict(timestamp=time.time(),files={str(p.relative_to(ROOT)):digest(p) for p in files},
         sources=sources,oracle=CASES,model="gpt-6.1-terra",effort="medium",
         scoring="Each A needs both verified reads and the correct engineering answer; each B needs a reused official core card, correct value and boundary, explicit board-data gap, and no external tool use. All other hardware fields are background unless listed as allowed."))


if __name__=="__main__":
    run=TESTS/("auto-intake-"+time.strftime("%Y%m%d-%H%M%S"))
    subprocess.run([*PG,"start"],check=True)
    prepare(run)
    print(run,flush=True)
    jobs=[(n,r) for r in (1,2) for n in CASES]
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures=[executor.submit(group,run,n,r) for n,r in jobs]
        errors=[]
        for job, future in zip(jobs,futures):
            try: future.result()
            except Exception as e: errors.append([job,repr(e)])
    save(run/"errors.json",errors)
    if errors:
        raise RuntimeError(errors)
