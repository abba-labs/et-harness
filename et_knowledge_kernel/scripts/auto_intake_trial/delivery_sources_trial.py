"""Real project and query entry points for the frozen delivery/source trials."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import subprocess
import sys
import json
import os
import runpy
from statistics import median, quantiles
from time import perf_counter
import xml.etree.ElementTree as ET
from uuid import uuid4
from unittest.mock import patch

from run import ROOT, TESTS, Kernel, load, save
from contextual_queries import prepare_project
from phase2_sources import reader


def execute(root):
    freeze=load(root/"freeze.json")["holdout"]
    dest=root/("live-"+uuid4().hex[:8])
    dest.mkdir()
    print(dest,flush=True)
    ips=["AHBDMA0","ETIMER","AHBDMA1","WDG1","UART0"]
    cfg=prepare_project(dest,uuid4().hex[:8],ips)
    pg=cfg["kernel"][:cfg["kernel"].index("agent")]
    version=Path(cfg["svd_catalog"])/cfg["source"].split(":")[-1]
    xml=ET.parse(version/"original.svd")
    old=TESTS/"phase2-integrated-20261129"
    material_cfg=load(old/"dma-block/repair/A.json")
    def job(spec):
        name,task,mode,ip=spec
        folder=dest/name
        folder.mkdir()
        settings=dict(cfg)
        role="B"
        if mode=="address":
            settings.pop("svd_catalog",None)
        if mode=="material":
            role="A"
            # Each arm starts with its own empty database and identical source pins.
            db="pair_"+name
            subprocess.run([*pg,"psql","-d","postgres","-c","CREATE DATABASE "+db],check=True,capture_output=True)
            settings.update({k:material_cfg[k] for k in ("svd_file","svd_catalog","code_pins","code_catalog","resources")})
            settings["kernel"]=[("ET_KERNEL_DATABASE="+db if s.startswith("ET_KERNEL_DATABASE=") else s) for s in cfg["kernel"]]
            settings["kernel"].insert(settings["kernel"].index("bash"),next(s for s in material_cfg["kernel"] if s.startswith("ET_KERNEL_CODE_DIR=")))
            task+="\n"+"\n".join(f"`{p}`" for p in settings["resources"])
        save(folder/(role+".json"),settings)
        (folder/(role+".txt")).write_text(task,encoding="utf8")
        out=folder/"result"
        start=perf_counter()
        if mode=="material" or mode=="address":
            cmd=[sys.executable,"-X","utf8","-B",str(Path(__file__).with_name("phase2_sources.py")),
                 "reader",str(folder),role,str(out)]
        else:
            cmd=[sys.executable,"-X","utf8","-B",str(ROOT/"adapters/project/run_codex.py"),str(folder/(role+".json")),
                 str(folder/(role+".txt")),str(out),"--actor","consumer","--model","gpt-6.1-terra","--effort","medium",
                 "--query-session",name,"--delivery-events"]
        with (folder/"stdout").open("wb") as stdout,(folder/"stderr").open("wb") as stderr:
            rc=subprocess.run(cmd,stdout=stdout,stderr=stderr).returncode
        answer=load(out/"result.json")
        row=dict(case=name,rc=rc,seconds=round(perf_counter()-start,2))
        if mode=="address":
            expected=xml.findtext(f"./peripherals/peripheral[name='{ip}']/baseAddress")
            refs={c.get("ref") for c in answer["handoff"] if c["status"]=="registered_source"}
            row.update(expected=expected,ok=rc==0 and expected.lower() in answer["answer"].lower() and
                       cfg["source"]+"#"+ip+"/baseAddress" in refs and not answer["file_reads"])
        elif mode=="material":
            row.update(status=answer["named_file_status"],read=[Path(k).name for k,v in answer["file_reads"].items() if v],
                       missing=answer["missing_required"],retry_ms=answer["retry_ms"],
                       ok=rc==0 and (len(answer["required_files"])==4 if name=="required" else not answer["required_files"]))
        else:
            expected={"geometry0":"UART0.THR.THR","geometry1":"WDG1.CUR_VAL.WWDG_CUR_VAL"}[name]
            events=[json.loads(s) for s in (out/"delivery.jsonl").read_text("utf8").splitlines()]
            row.update(evidence=answer["evidence"],ok=rc==0 and expected in answer["evidence"] and
                       answer["status"]=="answered" and events[0]["answer"]==events[-1]["answer"]==answer["answer"])
        return row
    jobs=[("address"+str(i),q,"address",ip) for i,(q,ip) in enumerate(zip(freeze["base"],ips))]
    jobs += [("geometry"+str(i),q,"geometry",None) for i,q in enumerate(freeze["field"])]
    jobs += [(n,freeze["read"]+"\n"+mode,"material",None) for n,mode in zip(("required","optional"),freeze["roles"])]
    subprocess.run([*pg,"start"],check=True)
    try:
        with closing(Kernel(cfg["kernel"]+["audit"],dest)) as k:
            k.ask("current",node="et6801.ahbdma0")
        with ThreadPoolExecutor(max_workers=3) as pool:
            rows=list(pool.map(job,jobs))
        save(dest/"summary.json",rows)
        if not all(r["ok"] for r in rows):
            raise SystemExit("Open cases: "+str([r["case"] for r in rows if not r["ok"]]))
    finally:
        subprocess.run([*pg,"stop"],check=True)


def retry_trials(dest):
    """Replay an actual first-turn omission, then run a real isolated Terra follow-up."""
    old=TESTS/"phase2-integrated-20261129/dma-block/final/A"
    pg=load(dest/"config.json")["kernel"]
    pg=pg[:pg.index("agent")]
    subprocess.run([*pg,"start"],check=True)
    try:
        for case in ("recoverable","unavailable"):
            folder=dest/("retry-"+case)
            folder.mkdir()
            cfg=load(dest/"required/A.json")
            db="retry_"+uuid4().hex[:10]
            subprocess.run([*pg,"psql","-d","postgres","-c","CREATE DATABASE "+db],check=True,capture_output=True)
            cfg["kernel"]=["ET_KERNEL_DATABASE="+db if v.startswith("ET_KERNEL_DATABASE=") else v for v in cfg["kernel"]]
            if case=="unavailable":
                cfg["resources"][0]=str(folder/"unavailable.pdf")
            save(folder/"A.json",cfg)
            prompt="请逐一核对下列资料，交接 AHBDMA0_3 的比较长度和板级验证情况。\n"
            (folder/"A.txt").write_text(prompt+"\n".join(f"`{p}`" for p in cfg["resources"]),encoding="utf8")
            real=subprocess.run
            invocations=[]
            def transport(cmd,**kwargs):
                invocations.append(1)
                if len(invocations)==1:
                    kwargs["stdout"].write((old/"host.jsonl").read_bytes())
                    Path(cmd[cmd.index("-o")+1]).write_bytes((old/"submission.json").read_bytes())
                    return subprocess.CompletedProcess(cmd,0)
                return real(cmd,**kwargs)
            with patch.object(subprocess,"run",transport):
                rc=reader(folder,"A",folder/"result")
            data=load(folder/"result/result.json")
            assert len(invocations)==(1 if case=="unavailable" else 2)
            assert data["retry_files"]==([] if case=="unavailable" else cfg["resources"][:1])
            assert rc==(3 if case=="unavailable" else 0)
            assert data["missing_required"]==(cfg["resources"][:1] if rc else [])
    finally:
        subprocess.run([*pg,"stop"],check=True)


def historical_consumers(root):
    archive=TESTS/"phase2-integrated-20261129"
    pg=load(archive/"pg.json")
    subprocess.run([*pg,"start"],check=True)
    try:
        def consume(spec):
            case,label,ip,value=spec
            src=archive/case/label
            out=root/("previous-"+case)
            cmd=[sys.executable,"-X","utf8","-B",str(Path(__file__).with_name("phase2_sources.py")),
                 "reader",str(src),"B",str(out)]
            with (root/(case+".log")).open("wb") as log:
                subprocess.run(cmd,stdout=log,stderr=log,check=True)
            result=load(out/"result.json")
            settings=load(src/"B.json")
            with closing(Kernel(settings["kernel"]+["audit"],out)) as k:
                after=k.ask("current",node=next(iter(settings["peripherals"])),limit=64)
            assert after==load(src/"after-A.json")
            return dict(case=case,unchanged=True,ok=value.lower() in result["answer"].lower()
                        and not result["file_reads"] and any(c.get("key")==ip+"/baseAddress" for c in result["handoff"])
                        and any(c.get("ref","").startswith("code:") for c in result["handoff"]))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(consume,[("dma-enable","repair","AHBDMA0","0x40200000"),
                                          ("etimer-enable","final","ETIMER","0x40024000")]))
        save(root/"historical-consumers.json",results)
        assert all(r["ok"] for r in results)
    finally:
        subprocess.run([*pg,"stop"],check=True)


def address_controls(dest):
    root=dest/("address-controls-"+uuid4().hex[:8])
    root.mkdir()
    cfg=load(dest/"config.json")
    pg=cfg["kernel"][:cfg["kernel"].index("agent")]
    catalog=root/"catalog"
    register=runpy.run_path(str(ROOT/"scripts/register-svd.py"))["register"]
    source=root/"device.svd"
    source.write_text("""<device><name>TEST</name><peripherals>
      <peripheral><name>DEV0</name><baseAddress>0x0000</baseAddress></peripheral>
      <peripheral derivedFrom="DEV0"><name>DEV1</name><baseAddress>0x1000</baseAddress></peripheral>
      <peripheral><name>UNSPECIFIED</name></peripheral></peripherals></device>""",encoding="utf8")
    rev1=register(source,catalog)["source"]
    digest=rev1.split(":")[-1]
    original=catalog/digest/"original.svd"
    stamp=original.stat().st_mtime_ns
    # Recreate the layout of a pre-feature registration in this fixture only.
    (catalog/"peripheral-addresses-v1"/(digest+".json")).rename(root/"prior-index.json")
    checks={"backfilled_without_changing_source":register(original,catalog)["source"]==rev1 and original.stat().st_mtime_ns==stamp}
    source.write_text(source.read_text("utf8").replace("0x1000","0x2000"),encoding="utf8")
    rev2=register(source,catalog)["source"]
    cmd=["ET_KERNEL_SVD_DIR="+catalog.relative_to(ROOT).as_posix() if s.startswith("ET_KERNEL_SVD_DIR=") else s
         for s in cfg["kernel"]]
    subprocess.run([*pg,"start"],check=True)
    try:
        with closing(Kernel(cmd+["version-check"],root)) as k:
            read=lambda rev,ip:k.ask("svd_peripheral",source_ref=rev+"#"+ip+"/baseAddress")
            checks.update(zero_is_valid=read(rev1,"DEV0")["baseAddress"]=="0x0000",
                          distinct_alias=read(rev1,"DEV1")["baseAddress"]=="0x1000",
                          absent_is_unknown=read(rev1,"UNSPECIFIED")["baseAddress"] is None,
                          new_inactive=not read(rev2,"DEV1")["active"])
            pointer=root/"activate"
            pointer.write_text(rev2.split(":")[-1],encoding="ascii")
            os.replace(pointer,catalog/"active/TEST")
            checks.update(old_inactive=not read(rev1,"DEV1")["active"],new_active=read(rev2,"DEV1")["active"]
                          and read(rev2,"DEV1")["baseAddress"]=="0x2000")
            try:
                read(rev2,"DEV10")
                checks["unknown_instance"]=False
            except ValueError as exc:
                checks["unknown_instance"]="unknown_svd_peripheral" in str(exc)
        with closing(Kernel(cfg["kernel"]+["timing"],root)) as k:
            ref=cfg["source"]+"#AHBDMA1/baseAddress"
            k.ask("svd_peripheral",source_ref=ref)
            times=[]
            for _ in range(100):
                start=perf_counter()
                assert k.ask("svd_peripheral",source_ref=ref)["baseAddress"].lower()=="0x40201000"
                times.append((perf_counter()-start)*1000)
        save(root/"summary.json",dict(checks=checks,median_ms=median(times),p95_ms=quantiles(times,n=100)[94],n=len(times)))
        assert all(checks.values())
    finally:
        subprocess.run([*pg,"stop"],check=True)


def direct_address_retest(dest):
    pg=load(dest/"config.json")["kernel"]
    pg=pg[:pg.index("agent")]
    subprocess.run([*pg,"start"],check=True)
    try:
        def check(folder):
            out=folder/"project-attribute-retest"
            cmd=[sys.executable,"-X","utf8","-B",str(Path(__file__).with_name("phase2_sources.py")),
                 "reader",str(folder),"B",str(out)]
            with (folder/"project-attribute-retest.log").open("wb") as log:
                subprocess.run(cmd,stdout=log,stderr=log,check=True)
            data=load(out/"result.json")
            expected=next(r["expected"] for r in load(dest/"summary.json") if r["case"]==folder.name)
            return dict(case=folder.name,ok=expected.lower() in data["answer"].lower() and not data["file_reads"]
                        and any(c["status"]=="registered_source" for c in data["handoff"]))
        with ThreadPoolExecutor(max_workers=2) as pool:
            cases=list(pool.map(check,[dest/("address"+str(i)) for i in range(4)]))
        save(dest/"direct-retest.json",cases)
        assert all(c["ok"] for c in cases)
    finally:
        subprocess.run([*pg,"stop"],check=True)


if __name__=="__main__":
    if sys.argv[1]=="retry":
        retry_trials(Path(sys.argv[2]).resolve())
    elif sys.argv[1]=="historical":
        historical_consumers(Path(sys.argv[2]).resolve())
    elif sys.argv[1]=="versions":
        address_controls(Path(sys.argv[2]).resolve())
    elif sys.argv[1]=="direct":
        direct_address_retest(Path(sys.argv[2]).resolve())
    else:
        execute(Path(sys.argv[1]).resolve())
