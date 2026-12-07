"""Run with postgres-local.sh test on an isolated volume. All output stays in the project."""
import argparse
import hashlib
import json
import os
import runpy
import statistics
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

api = runpy.run_path(str(Path(__file__).with_name("test-postgres.py")))
Client, sql, ROOT = (api[k] for k in ("Client","sql","ROOT"))
parser = argparse.ArgumentParser()
parser.add_argument("manual", type=Path)
parser.add_argument("first_svd", type=Path)
parser.add_argument("second_svd", type=Path)
args=parser.parse_args()
assert os.environ.get("ET_KERNEL_MANAGED_TRIAL") and os.environ["ET_KERNEL_PG_INSTANCE"] != "local"
run=Path(tempfile.mkdtemp(prefix="stage3-accept-", dir=ROOT/".local/tests"))
print(run,flush=True)
db="stage3"
sql("postgres","CREATE DATABASE "+db)
trace=run/"requests.jsonl"
def save(name,value):
    (run/(name+".json")).write_text(json.dumps(value,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
def ask(client,op,expect=None,**kwargs):
    payload=dict(op=op,**kwargs)
    try:
        result,(ms,timing)=client.request(payload,expect)
    except Exception as exc:
        with trace.open("a") as out: print(json.dumps(dict(actor=client.actor,request=payload,error=str(exc))),file=out)
        raise
    with trace.open("a") as out:
        print(json.dumps(dict(actor=client.actor,request=payload,result=result,expected_error=expect,ms=ms,timing=timing)),file=out)
    return result
def source(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
policies=json.loads((ROOT/"examples/et6801-gpio-short-policy.json").read_text())
read,write=(p["node"] for p in policies)
readpin,writepin=(p["policy"]["sources"][0] for p in policies)
edition="sha256:"+source(args.manual)
assert edition in readpin["source_ref"] and edition in writepin["source_ref"]
page=subprocess.check_output(["pdftotext","-f","658","-l","658","-layout",args.manual,"-"],text=True)
(run/"page658.txt").write_text(page)
assert all(s in page for s in ["18.10 INTTYPECLR","Write 1 Clears the","For falling edge or rising edge."])
other="et6801.fmac"
nodes=json.loads((ROOT/"examples/et6801-gpio-shared-feature.json").read_text())
nodes += [dict(id=n,label=n,parent="et6801.gpio") for n in (read,write)]
nodes += [dict(id=other,label="FMAC",parent="et6801"),dict(id="consumer",label="GPIO 复用",uses=[read,write])]
nodes += [dict(id="et6801.adc",label="ADC0",parent="et6801")]
overlap="et6801.fmac.mask-width"
nodes += [dict(id=overlap,label="FMAC 中断屏蔽字段位宽",parent=other)]
cat=run/"taxonomy.json"
save("taxonomy",nodes)
def ctx(actor,review=False): return Client(db,cat,actor,reviewer=review)
def current(c,node): return ask(c,"current",node=node)
def answer(c,node): return current(c,node)["source_answers"][0]
def proposal(c,node,key,pin):
    ask(c,"observe",item=dict(id="o-"+key,source_ref=pin["source_ref"],text=pin["quote"]))
    return ask(c,"submit",proposal=dict(id=key,node=node,observation="o-"+key,quote=pin["quote"],claim=pin["value"]))
def change(kind,target,withdrawn=True): return dict(kind=kind,target=target,withdrawn=withdrawn)
def request(key,rev,*changes): return dict(id=key,expected_revision=rev,reason="隔离验收 "+key,changes=changes)
def snapshot(c,label,node):
    result=current(c,node)
    save("snapshot-"+label,result)
    return result
samples=[]
register=runpy.run_path(str(ROOT/"scripts/register-svd.py"))["register"]
catalog=ROOT/".local/r"/os.environ["ET_KERNEL_MANAGED_TRIAL"]/"svd-archive"
os.environ["ET_KERNEL_SVD_DIR"]=str(catalog)
first,second=[register(p,catalog)["source"] for p in [args.first_svd,args.second_svd]]
assert first!=second
save("materials",dict(manual=dict(path=str(args.manual),sha256=edition),svd=[
    dict(path=str(path),source=ref) for path,ref in [(args.first_svd,first),(args.second_svd,second)]],
    release_binary=source(api["BIN"])))
checks=[]
with ctx("maintainer",True) as host,ctx("author-A") as a,ctx("author-B") as b:
    for p in policies: ask(host,**p)
    for c in [a,b]:
        result=ask(c,"contribute",source_ref=readpin["source_ref"],claim=readpin["value"])
        if c is a: original=result["proposal"]
        else: assert result["proposal"]==original
    ask(a,"contribute",source_ref=writepin["source_ref"],claim=writepin["value"])
    assert len(current(b,read)["proposals"])==1
    support=ask(b,"source_support",node=read,value=readpin["value"])
    assert len(support)==1 and set(support[0]["contributors"])=={"author-A","author-B"}
    checks.append("同值两位贡献者一条答案，出处和两人可查")
    peer=dict(category="manual",source_ref="fixture:stage3/equal#1",quote="Independent conflicting test control.",value="仅表示上升沿")
    p=policies[0]
    ask(host,"set_source_policy",node=read,expected_version=1,policy=dict(levels={"manual":3},sources=[readpin,peer]))
    proposal(a,read,"control-peer",peer)
    conflict=snapshot(b,"conflict",read)
    assert not conflict["proposals"] and conflict["source_answers"][0]["choice_count"]==2
    assert conflict["official_rulings"][0]["adopted_value"] is None
    req=request("withdraw-peer",0,change("source",peer["source_ref"]))
    ask(b,"apply_governance","review_forbidden",**req)
    ask(host,"apply_governance",**req)
    assert ask(host,"apply_governance",**req)["receipt"]=="already_present"
    ask(host,"apply_governance","id_conflict",**dict(req,reason="different"))
    assert answer(b,read)["choices"][0]["value"]==readpin["value"]
    checks.append("同级冲突并列，撤一份回退，拒绝越权，重试不重复记账")
    # One source row supports both reading and writing. Withdrawing just a proposal keeps the other use.
    req=request("withdraw-claim",1,change("proposal",original))
    ask(host,"apply_governance",**req)
    empty=snapshot(b,"unknown",read)
    assert not empty["proposals"] and empty["source_answers"][0]["status"]=="unconfirmed"
    assert answer(b,write)["status"]=="adopted"
    assert ask(b,"history",target=original)["entries"][0]["knowledge_state"]=="withdrawn"
    ask(host,"apply_governance",**request("restore-claim",2,change("proposal",original,False)))
    assert answer(b,read)["status"]=="adopted"
    checks.append("只撤一条读回结论，写入结论仍然可用，恢复有迹可循")
    ask(host,"apply_governance","not_found",**request("bad-batch",3,change("edition",edition),change("source","not-registered")))
    assert answer(b,read)["status"]==answer(b,write)["status"]=="adopted"
    req=request("withdraw-pdf",3,change("edition",edition))
    receipt=ask(host,"apply_governance",**req)
    assert set(receipt["affected_nodes"])=={read,write}
    assert all(answer(b,node)["status"]=="unconfirmed" for node in [read,write])
    assert not current(b,"consumer")["proposals"]
    assert ask(b,"contribute",source_ref=readpin["source_ref"],claim=readpin["value"])["status"]=="withdrawn"
    assert answer(b,read)["status"]=="unconfirmed"
    ask(host,"apply_governance","version_conflict",**request("stale",3,change("edition",edition,False)))
    ask(host,"apply_governance",**request("restore-pdf",4,change("edition",edition,False)))
    assert len(current(b,"consumer")["proposals"])==2
    checks.append("整版撤回和恢复在两个问题及共享查询生效，坏批次回滚，旧稿重交不能复活")
    events=ask(b,"source_history",node=read)
    assert any(e["governance_revision"]==4 and e["answer"]["status"]=="unconfirmed" for e in events)
    assert len(ask(b,"governance_history",node=write))==2
    # Two real SVD snapshots contain a real width difference. Their publication order is a project choice.
    fields=["FMAC.INT_MASK.INT_MASK","FMAC.INT_EN.INT_EN"]
    keys={}
    for name,prop in [(fields[0],"位宽"),(fields[1],"位宽"),(fields[0],"位偏移")]:
        ref=first+"#"+name
        val=ask(a,"svd_field",source_ref=ref)["properties"][prop]
        rec=ask(a,"contribute",source_ref=ref,fact=f"{name} | {prop} | {val}")
        assert rec["status"]=="linked"
        keys[(name,prop)]=rec["proposal"]
    removed="ADC0.ADC_CTL0.ADC2CPU_DATA_SEL"
    oldref=first+"#"+removed
    width=ask(a,"svd_field",source_ref=oldref)["properties"]["位宽"]
    assert ask(a,"contribute",source_ref=oldref,fact=f"{removed} | 位宽 | {width}")["status"]=="linked"
    group_feature="gpio-interrupt-type-read"
    for port in ["GPIOA","GPIOB"]:
        ref=first+"#"+port+".INTTYPECLR.INTTYPECLR"
        fact=f"ET6801.{port}.INTTYPECLR[15:0] | 读回 1 | For falling edge or rising edge"
        assert ask(a,"contribute",source_ref=ref,fact=fact)["status"]=="linked"
    assert len(snapshot(b,"previous",other)["proposals"])==3
    newref=second+"#"+fields[0]
    newwidth=ask(a,"svd_field",source_ref=newref)["properties"]["位宽"]
    assert newwidth=="8" and ask(a,"svd_field",source_ref=first+"#"+fields[0])["properties"]["位宽"]=="11"
    versions=[dict(category="svd",source_ref=ref+"#"+fields[0],quote=v,value=v+" 位") for ref,v in [(first,"11"),(second,"8")]]
    ask(host,"set_source_policy",node=overlap,expected_version=0,policy=dict(levels={"svd":3},sources=versions))
    for actor,key,pin in [(a,"ver-11",versions[0]),(b,"ver-8",versions[1])]:
        proposal(actor,overlap,key,pin)
    unresolved=snapshot(b,"width-dispute",overlap)
    assert unresolved["source_answers"][0]["choice_count"]==2 and not unresolved["proposals"]
    info=dict(id="select-sdk-snapshot",expected_revision=0,previous=first,source=second,reason="本项目由验证快照切到 SDK 快照")
    ask(b,"publish_svd","review_forbidden",**info)
    before_other=ask(b,"source_history",node=read)
    receipt=ask(host,"publish_svd",**info)
    assert sorted(x["status"] for x in receipt["changes"])==["changed"]*2+["unchanged"]*3+["unresolved"],receipt
    missing,=[x for x in receipt["changes"] if x["status"]=="unresolved"]
    assert missing["previous_ref"]==oldref and missing["reason"]=="unknown_svd_field"
    assert not current(b,"et6801.adc")["proposals"]
    for port in ["GPIOA","GPIOB"]:
        card,=ask(b,"current",node=group_feature,group=port)["proposals"]
        assert card["source_ref"]==second+"#"+port+".INTTYPECLR.INTTYPECLR"
    assert len(current(b,group_feature)["proposals"])==1
    checks.append("两组 GPIO 共用一条知识但保留各自新版出处，ADC 在新文件中缺原路径则留空")
    assert ask(host,"publish_svd",**info)["receipt"]=="already_present"
    ask(host,"publish_svd","version_conflict",**dict(info,id="old-state"))
    assert before_other==ask(b,"source_history",node=read)
    new=snapshot(b,"published",other)
    assert answer(b,overlap)["choices"][0]["value"]=="8 位"
    assert ask(b,"source_history",node=overlap)[-1]["svd_publication"]==info["id"]
    assert len(new["proposals"])==3
    assert all(row["source_ref"].startswith(second+"#") for row in new["proposals"])
    assert all(row["source_publication"]["id"]==info["id"] for row in new["proposals"])
    assert {row["proposal"]["claim"] for row in new["proposals"]}=={f"{f} | 位宽 | 8" for f in fields}|{fields[0]+" | 位偏移 | 0"}
    assert not ask(b,"svd_field",source_ref=first+"#"+fields[0])["active"]
    assert ask(b,"svd_field",source_ref=newref)["active"]
    for file,active in [(args.first_svd,False),(args.second_svd,True)]:
        result=json.loads(subprocess.check_output(["bash","scripts/postgres-local.sh","register-svd",file],
            env=dict(os.environ,ET_KERNEL_DATABASE=db)))
        assert result["active"]==active and result["active_basis"]=="database"
    assert ask(b,"history",target=keys[(fields[0],"位宽")])["entries"][0]["proposal"]["claim"].endswith("11")
    checks.append("真实 SVD 换版两项位宽 11 改 8，一项未变，库内自动重算，GPIO 历史不动")
    old_retry=ask(a,"contribute",source_ref=first+"#"+fields[0],fact=fields[0]+" | 位宽 | 11")
    assert (old_retry["status"],old_retry["reason"])==("candidate_rejected","svd_version_not_active")
    # Directory edits use the original stable node IDs and the existing separate catalog privilege.
    group=dict(id="signal-processing",label="数字信号处理",parent="et6801",children=[other])
    ask(host,"insert_catalog_group","catalog_forbidden",group=group,expected_revision=0)
    os.environ["ET_KERNEL_CATALOG_ADMIN"]="1"
    with ctx("catalog-owner") as admin:
        preview=ask(admin,"insert_catalog_group",expected_revision=0,group=group,preview=True)
        assert set(preview["affected_node_ids"])=={other,overlap}
        ask(admin,"insert_catalog_group",expected_revision=0,group=group)
    del os.environ["ET_KERNEL_CATALOG_ADMIN"]
    assert current(b,other)["proposals"]==new["proposals"]
    assert ask(b,"catalog_children",parent=group["id"])["children"][0]["id"]==other
    checks.append("目录插入只改层级，原节点、答案与出处不变，审核与目录权限分开")
    for _ in range(100):
        result,(ms,timing)=b.request(dict(op="current",node=other))
        samples.append(ms)
        assert len(result["proposals"])==3 and timing["db_calls"]==1
    with ThreadPoolExecutor(max_workers=2) as pool:
        def compete(i):
            req=request("race-"+str(i),5,change("source",readpin["source_ref"]))
            with ctx("host-"+str(i),True) as client:
                client.p.stdin.write(json.dumps(dict(op="apply_governance",**req))+"\n"); client.p.stdin.flush()
                return json.loads(client.p.stdout.readline())
        race=list(pool.map(compete,[1,2]))
    save("race",race)
    assert sorted(v.get("error",{}).get("code","applied") for v in race)==["applied","version_conflict"]
    checks.append("两个维护者同时修改，仅一位成功")
    final_state=current(b,other)
subprocess.run(["bash","scripts/postgres-local.sh","restart"],check=True)
with ctx("after-restart") as c:
    assert final_state==current(c,other)
    assert len(ask(c,"governance_history"))==6
    assert len(ask(c,"svd_history",device="ET6801"))==1
    checks.append("数据库重启后当前值、发布历史和权限变更回执可查")
with ctx("maintainer",True) as host,ctx("fresh-consumer") as c:
    reverse=dict(id="rollback-sdk-snapshot",expected_revision=1,previous=second,source=first,reason="项目切回先前验证快照")
    ask(host,"publish_svd",**reverse)
    restored=current(c,other)["proposals"]
    assert {row["proposal"]["id"] for row in restored}==set(keys.values())
    assert len(current(c,"et6801.adc")["proposals"])==1
    assert len(ask(c,"svd_history",device="ET6801"))==2
    assert answer(c,overlap)["choices"][0]["value"]=="11 位"
    checks.append("回切旧资料后原知识编号复用，原版独有字段恢复")
p95=sorted(samples)[94]
assert p95<50
save("acceptance",dict(checks=checks,p95_ms=p95,median_ms=statistics.median(samples),samples=samples,passed=True))
print("PASS",run,flush=True)

