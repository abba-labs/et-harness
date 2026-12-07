"""Pass the frozen CAN/CPU authors through the normal task host and real concurrent database writers."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time
from uuid import uuid4
from unittest.mock import patch

from condition_replay import ROOT, host, load, pg_base, replay, save
from manual_prose_replay import check_disk
from project_plugin import ProjectPlugin
from query_search_tool import search


def author(case, idx):
    plan=load(case/"plan.json")
    archived=Path(plan["authors"][idx])
    item=next(a for a in load(archived/"original.json")["answers"] if a["action"]=="create")
    call=host.Kernel.ask
    def rendezvous(kernel,op,**params):
        if op=="bind_feature":
            (case/f"ready-{idx}").touch()
            deadline=time.monotonic()+20
            while not (case/f"ready-{1-idx}").exists():
                if time.monotonic()>deadline:
                    raise RuntimeError("Other original submission did not reach the feature writer")
                time.sleep(.03)
        return call(kernel,op,**params)
    with patch.object(host.Kernel,"ask",rendezvous):
        result=replay(case/"config.json", case/"task.txt", archived,
                      {k:item[k] for k in ("answer","evidence")},case/f"author-{idx}",
                      draft=dict(parent=plan["node"],label=item["feature_name"],revision=plan["revision"]))
    if result["warnings"]:
        raise ValueError(result["warnings"])


def race(archive,out):
    out.mkdir(parents=True,exist_ok=False)
    check_disk(out)
    trial=load(out/"disk.json")["trial"]
    catalog=ROOT/".local/r"/trial/"catalog"
    sql=[*pg_base(),"bash","scripts/postgres-local.sh","psql","-At","-d","postgres","-c"]
    reports=[]
    for ip in ("ip1","ip3"):
        case=out/ip
        case.mkdir()
        (case/"empty").mkdir()
        pack=load(archive/ip/"public.json")
        name=pack["ip"]
        node="et6801."+name.lower()
        seed=case/"seed.json"
        save(seed,[dict(id="et6801",label="ET6801"),dict(id=node,parent="et6801",label=name)])
        svd=next(Path(f) for f in pack["sources"] if Path(f).name=="ET6801.svd")
        registered=runpy.run_path(str(ROOT/"scripts/register-svd.py"))["register"](svd,catalog)
        assert registered["active"] and registered["source"].endswith(load(archive/"freeze.json")["sources"][str(svd)])
        db="feature_host_"+uuid4().hex
        subprocess.run([*sql,"CREATE DATABASE "+db],capture_output=True,check=True)
        command=[*pg_base(),"ET_KERNEL_DATABASE="+db,"ET_KERNEL_SVD_DIR="+catalog.relative_to(ROOT).as_posix(),
                 "bash","scripts/postgres-local.sh","agent",seed.relative_to(ROOT).as_posix()]
        writer=command.copy()
        writer.insert(writer.index("bash"),"ET_KERNEL_CATALOG_ADMIN=1")
        cfg=dict(project="ET6801",kernel=writer,workspace=str(case/"empty"),source=registered["source"],
                 peripherals={node:name},resources=pack["sources"],svd_catalog=str(catalog))
        save(case/"config.json",cfg)
        both=[archive/"runs"/f"{ip}_template_{i}"/"author" for i in (1,2)]
        q=next(a["question_id"] for a in load(both[0]/"original.json")["answers"] if a["action"]=="create")
        question=next(a["text"] for a in pack["questions"] if a["id"]==q)
        (case/"task.txt").write_text(pack["intro"]+"\n"+question+"\n可按需参考\n"+"\n".join(pack["sources"]),encoding="utf8")
        with closing(host.Kernel([*command,"planning"],case)) as k:
            revision=k.ask("catalog_status")["revision"]
        assert revision==0
        save(case/"plan.json",dict(node=node,authors=list(map(str,both)),revision=revision,source=registered["source"],question=q))
        def launch(index):
            result=subprocess.run([sys.executable,"-X","utf8","-B",str(Path(__file__).resolve()),"author",str(case),str(index)],
                                  env=dict(os.environ,PYTHONUTF8="1"),capture_output=True,timeout=120)
            (case/f"author-{index}.log").write_bytes(result.stdout+result.stderr)
            result.check_returncode()
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(launch,(0,1)))
        classified=[load(case/f"author-{i}"/"result.json")["feature_classification"] for i in (0,1)]
        assert sorted(c["status"] for c in classified)==["created","reused"],classified
        feature,={c["feature"] for c in classified}
        with closing(host.Kernel([*command,"new-reader"],case)) as k:
            directory=k.ask("catalog_children",parent=node)
            current=k.ask("current",node=feature,limit=64)
            reader=dict(peripherals={node:name},source=cfg["source"])
            rows=ProjectPlugin(reader,k.ask).begin_nodes(question,[feature])
            from_parent=search(reader,k,node,question,case,"through-ip")["records"]
            from_feature=search(reader,k,feature,question,case,"through-feature")["records"]
        save(case/"directory.json",directory)
        save(case/"readback.json",current)
        save(case/"reader-entries.json",rows)
        assert len(directory["children"])==len(current["proposals"])==len(rows)==1
        key,=rows
        for result in (rows,from_parent,from_feature):
            assert result[key]["feature"]==feature and len(result[key]["classification_sources"])==2,result
        assert len({s["input"] for c in classified for s in c["sources"]})==2,classified
        reports.append(dict(ip=name,feature=feature,directory_count=len(directory["children"]),facts=len(rows),
                            results=classified, reader_keys=list(rows)))
    save(out/"summary.json",reports)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="action",required=True)
    run=sub.add_parser("race")
    run.add_argument("archive",type=Path)
    run.add_argument("output",type=Path)
    a=sub.add_parser("author")
    a.add_argument("case",type=Path)
    a.add_argument("index",type=int,choices=[0,1])
    args=p.parse_args()
    if args.action=="author":
        author(args.case.resolve(),args.index)
    else:
        race(args.archive.resolve(),args.output.resolve())
