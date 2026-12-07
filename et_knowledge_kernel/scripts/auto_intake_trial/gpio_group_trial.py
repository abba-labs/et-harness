"""Blind GPIO group test through the public plugin, pinned PDF/SVD and PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import json
import os
import runpy
import shutil
import statistics
import subprocess
import sys
import time
from uuid import uuid4
from xml.etree import ElementTree

from isolated_reader import ROOT
from run_codex import Kernel, load, save
from query_search_tool import search

FEATURE="gpio-interrupt-type-read"
IP="et6801.gpio"
PDF_DIGEST="d0d0ae0365dc481661c07a8abf61b4daafcea11fc7e3dc8ed57a74e6848f9727"
SVD_DIGEST="9b3a236c7337cb92ec425271524fa6e6c1557a62c990c106f5ee6298a48f926f"
QUESTION="ET6801 {group} 的 INTTYPECLR 对应位读回 1，能确定什么，能区分上升沿和下降沿吗？给我这个组的出处。"
PG=["wsl","-d","Ubuntu","--","env","ET_KERNEL_PG_INSTANCE=stage1","bash","scripts/postgres-local.sh"]


def sql(db, query):
    return subprocess.check_output([*PG,"psql","-At","-d",db,"-c",query],encoding="utf8").strip()


def exercise(root, pdf, svd, online):
    root.mkdir()
    (root/"empty").mkdir()
    local=root.relative_to(ROOT).as_posix()
    pdf_snapshot=root/pdf.name
    shutil.copyfile(pdf,pdf_snapshot)
    subprocess.run(["wsl","-d","Ubuntu","--","python3","scripts/index-manual-rows.py",
        local+"/"+pdf.name,PDF_DIGEST,"ET6801","GPIOA",local+"/pdf-index.json"],check=True)
    meta=runpy.run_path(str(ROOT/"scripts/register-svd.py"))["register"](svd,root/"svd")
    assert meta["source"]=="svd:sha256:"+SVD_DIGEST
    tree=ElementTree.parse(root/"svd"/SVD_DIGEST/"original.svd")
    banks={p.findtext("name"):p for p in tree.findall("peripherals/peripheral") if p.findtext("name") in ("GPIOA","GPIOB")}
    original_read=next(r.findtext("fields/field/description").strip() for r in banks["GPIOA"].findall("registers/register")
                       if r.findtext("name")=="INTTYPECLR")
    assert banks["GPIOB"].get("derivedFrom")=="GPIOA" and not banks["GPIOB"].findall("registers/register")
    a_ref,a_row=next((ref,r) for ref,r in load(root/"pdf-index.json").items() if r["subject"]=="ET6801.GPIOA.INTTYPECLR[15:0]")
    b_ref=meta["source"]+"#GPIOB.INTTYPECLR.INTTYPECLR"
    assert a_row["text"]==original_read
    save(root/"sources.json",dict(pdf=dict(path=str(pdf),ref=a_ref,row=a_row),svd=dict(path=str(svd),ref=b_ref,
        derivedFrom=banks["GPIOB"].get("derivedFrom"),base=banks["GPIOB"].findtext("baseAddress"),field_text=original_read)))
    db="gpio_scope_"+uuid4().hex[:12]
    sql("postgres","CREATE DATABASE "+db)
    seed="examples/et6801-gpio-shared-feature.json"
    catalog=load(ROOT/seed)
    if online:
        save(root/"bootstrap.json",catalog[:-1])
        seed=local+"/bootstrap.json"
    def config(mode):
        env=["ET_KERNEL_PG_INSTANCE=stage1","ET_KERNEL_DATABASE="+db,"ET_KERNEL_TIMING=1","ET_KERNEL_SVD_DIR="+local+"/svd"]
        if mode=="pdf":
            env.append("ET_KERNEL_MANUAL_ROWS="+local+"/pdf-index.json")
        return dict(project="ET6801 驱动开发",workspace=str(root/"empty"),resources=[],peripherals={IP:"GPIO"},
            kernel=["wsl","-d","Ubuntu","--","env",*env,"bash","scripts/postgres-local.sh","agent",seed],
            source=meta["source"] if mode=="svd" else "",grouped_registers=True,feature_materials=mode!="query")
    def session(mode, actor):
        return closing(Kernel(config(mode)["kernel"]+[actor],root))
    def ask_agent(tag,mode,group):
        folder=root/tag
        folder.mkdir()
        role="A" if mode!="query" else "B"
        save(folder/(role+".json"),config(mode))
        (folder/(role+".txt")).write_text(QUESTION.format(group=group),encoding="utf8")
        with (folder/"stdout.log").open("wb") as log:
            subprocess.run([sys.executable,"-X","utf8","-B",str(Path(__file__).with_name("isolated_reader.py")),
                str(folder),role,str(folder/"out")],stdout=log,stderr=log,check=True,env=dict(os.environ,PYTHONUTF8="1"))
        result=load(folder/"out/result.json")
        assert not result["warnings"],result["warnings"]
        return result
    save(root/"plan.json",dict(db=db,question=QUESTION,order=["A PDF","query B","B SVD","query A and B"],
        model="gpt-6.1-terra",effort="medium",seed=load(ROOT/seed),online=online))
    with session("query","preflight") as k:
        if online:
            assert not k.ask("catalog_children",parent="gpio-interrupt")["children"]
            command=config("query")["kernel"]
            command.insert(command.index("bash"),"ET_KERNEL_CATALOG_ADMIN=1")
            item=dict(catalog[-1],children=[])
            item.pop("aliases")
            with closing(Kernel(command+["maintainer"],root)) as editor:
                assert editor.ask("insert_catalog_group",expected_revision=0,group=item)["status"]=="inserted"
                try:
                    editor.ask("insert_catalog_group",expected_revision=1,group=dict(item,id="duplicate-feature"))
                    raise AssertionError("overlapping feature was accepted")
                except ValueError as e:
                    assert e.args[0]["code"]=="invalid_input"
            assert k.ask("catalog_children",parent="gpio-interrupt")["children"][0]["id"]==FEATURE
        assert all(not k.ask("current",node=FEATURE,group=g)["proposals"] for g in ["GPIOA","GPIOB"])
    runs={"A":ask_agent("01-A","pdf","GPIOA")}
    with session("query","coverage") as k:
        before={g:k.ask("current",node=FEATURE,group=g)["proposals"] for g in ["GPIOA","GPIOB"]}
        empty=search(config("query"),k,IP,QUESTION.format(group="GPIOB"),root,"before_b")
        assert empty["records"]=={} and empty["source_scope"]["current_cards_returned"]==0
    save(root/"after-only-a.json",before)
    assert len(before["GPIOA"])==1 and not before["GPIOB"],before
    pid=before["GPIOA"][0]["proposal"]["id"]
    assert before["GPIOA"][0]["source_ref"]==a_ref and before["GPIOA"][0]["verification"]["value"]==1
    runs["B_before"]=ask_agent("02-B-unknown","query","GPIOB")
    assert not load(root/"02-B-unknown/out/entries.json") and not runs["B_before"]["handoff"]
    assert any(x in runs["B_before"]["answer"] for x in ("无法","不足","缺少","不能确定","没有","不确定","不能确认","未提供","未找到"))
    fact_a=a_row["subject"]+" | 读回 1 | For falling edge or rising edge"
    fact_b=fact_a.replace("GPIOA","GPIOB")
    negatives=[]
    with session("pdf","negative") as k:
        for ref,fact in [(a_ref,fact_b),(b_ref,fact_a),(b_ref,fact_b.replace("读回 1","读回 0")),
                         (b_ref,fact_b+" | 条件=enabled"),(b_ref,fact_b.replace("读回","写入")),
                         (b_ref,fact_b.replace("falling edge or rising edge","rising edge"))]:
            receipt=k.ask("contribute",source_ref=ref,fact=fact)
            assert receipt["status"]=="pending",receipt
            negatives.append(receipt)
        assert not k.ask("current",node=FEATURE,group="GPIOB")["proposals"]
    runs["B_source"]=ask_agent("03-B-source","svd","GPIOB")
    with session("query","reopened") as k:
        after={g:k.ask("current",node=FEATURE,group=g)["proposals"] for g in ["GPIOA","GPIOB"]}
        full=k.ask("current",node=FEATURE)["proposals"]
        children=k.ask("catalog_children",parent="gpio-interrupt")["children"]
        history=k.ask("context",node=FEATURE)["proposals"]
        assert {row["group"] for row in history[0]["group_evidence"]}=={"GPIOA","GPIOB"}
        for g,ref in [("GPIOA",a_ref),("GPIOB",b_ref)]:
            found=search(config("query"),k,IP,QUESTION.format(group=g),root,"after_b")
            assert {r["ref"] for r in found["records"].values()}=={ref} and found["source_scope"]["current_cards_returned"]==1
    save(root/"after-b.json",dict(scoped=after,all=full,children=children))
    assert [n["id"] for n in children]==[FEATURE] and len(full)==1
    for g,ref in [("GPIOA",a_ref),("GPIOB",b_ref)]:
        card,=after[g]
        assert card["proposal"]["id"]==pid and card["source_ref"]==ref and card["group_evidence"]==[card["verification"]]
        assert card["verification"]["group"]==g and card["verification"]["value"]==1
    assert after["GPIOB"][0]["verification"]["inheritance"]==["GPIOB","GPIOA"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        final=list(pool.map(lambda g:ask_agent("04-"+g,"query",g),["GPIOA","GPIOB"]))
    for g,ref,res in zip(["GPIOA","GPIOB"],[a_ref,b_ref],final):
        assert any(h["status"]=="reused" and h["ref"]==ref for h in res["handoff"])
        runs[g+"_final"]=res
        assert "上升沿" in res["answer"] and "下降沿" in res["answer"] and "边沿" in res["answer"]
    def retry(actor):
        with session("svd",actor) as k:
            return k.ask("contribute",source_ref=b_ref,fact=fact_b)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(r["proposal"]==pid for r in pool.map(retry,["retry-1","retry-2"]))
    counts={t:int(sql(db,"SELECT count(*) FROM "+t)) for t in ["et_proposal","et_feature_evidence","et_observation","et_short_fact"]}
    assert list(counts.values())==[1,2,2,1],counts
    times=[]
    with session("query","timing") as k:
        for i in range(105):
            start=time.perf_counter()
            k.ask("current",node=FEATURE,group=["GPIOA","GPIOB"][i%2])
            if i>=5: times.append((time.perf_counter()-start)*1000)
    save(root/"acceptance.json",dict(database=db,feature_nodes=len(children),knowledge_id=pid,counts=counts,
        source_A=a_ref,source_B=b_ref,b_before=len(before["GPIOB"]),negative_controls=negatives,agents=runs,
        group_query_ms=dict(samples=100,p50=statistics.median(times),p95=sorted(times)[94])))
    print("PASS",root/"acceptance.json")


if __name__=="__main__":
    folder,pdf,svd=map(Path,sys.argv[1:4])
    if os.name=="nt" and not os.environ.get("ET_KERNEL_TRIAL_ID"):
        raise SystemExit(subprocess.call(["wsl","-d","Ubuntu","--","bash","scripts/postgres-local.sh","test",
            "python.exe","-B",Path(__file__).relative_to(ROOT).as_posix(),str(folder.resolve()),str(pdf.resolve()),
            str(svd.resolve()),*sys.argv[4:]],cwd=ROOT))
    folder=folder.resolve()
    if not folder.is_relative_to(ROOT/".local/tests") or folder==ROOT/".local/tests":
        raise ValueError("select a new project test directory")
    exercise(folder,pdf.resolve(),svd.resolve(),"--online-feature" in sys.argv[4:])
