"""End-to-end UART correction experiment. Run on a disposable postgres-local.sh test disk."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from time import monotonic

api = runpy.run_path(str(Path(__file__).with_name("test-postgres.py")))
Client, sql, ROOT = (api[k] for k in ("Client", "sql", "ROOT"))
trial = os.environ["ET_KERNEL_MANAGED_TRIAL"]
assert trial == os.environ["ET_KERNEL_TRIAL_ID"]
assert f"/.local/r/{trial}/stage1/" in sql("postgres", "SHOW data_directory")
run = Path(tempfile.mkdtemp(prefix="uart-correction-", dir=ROOT/".local/tests"))
print(run, flush=True)
archive = Path(sys.argv[1]).resolve()
stage = sys.argv[2] if len(sys.argv) > 2 else "baseline"
case = archive/"cases/UART_008_RX_TX_INTERRUPTS/noparam"
files = [archive/"session.json", case/"result.json", case/"command_trace.jsonl"]
def load(p):
    return json.loads(p.read_text(encoding="utf8"))
def dump(p,v):
    p.write_text(json.dumps(v,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
session, record = map(load,files[:2])
trace = [json.loads(line) for line in files[2].read_text().splitlines()]
assert session["metadata"]["hardware"] and session["metadata"]["lane"]=="fpga"
assert not session["metadata"]["selftest"] and not session["metadata"]["collect_only"]
assert record["run_id"]==session["run_id"] and record["status"]=="PASS"
assert {r["instance_id"] for r in trace if r["command_name"].startswith("UART.")}=={1}
assert all(r["status"]=="OK" for r in trace)
dump(run/"source.json",dict(run=session["run_id"],files={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in files},trial=trial,stage=stage))
scope="ET6801 FPGA UART1 内部回环，FIFO 开启、RX 门限设置 1、已使能 RX_READY，发送 8 字节 IRQ-RX!! 后"
positive=scope+"，接收就绪事件次数超过基线。"
negative=scope+"，接收就绪事件次数没有超过基线。"
nodes=["irq","fifo","iir","tx","external","uart2","threshold"]
texts=[negative,scope+"，FIFO 接收阶段没有出现新的 RX_READY 事件。",scope+"，中断状态记录未出现新的接收就绪事件。",
       "ET6801 FPGA UART1 内部回环，关闭接收就绪中断后另行使能 TX_READY，发送 IRQ-TX!!，发送就绪事件超过基线。",
       "ET6801 UART1 外部回环的接收就绪结果待测。","ET6801 UART2 同配置的接收事件待测。","ET6801 UART1 本次记录没有逐字节事件快照，具体第几个字节首次触发无法确定。"]
titles=["接收就绪中断","FIFO 接收事件","IIR 接收状态","发送就绪中断","外部回环","UART2 接收","首次触发字节"]
spec=dict(chip="ET6801",instance="UART1",platform="fpga",predicate="rx_ready_count_above_baseline",
          conditions=dict(loopback="internal",fifo="on",rx_trigger="1",irq="RX_READY",payload="IRQ-RX!!",
                          firmware="et6801-boot-20260919-r2"),positive=positive,negative=negative)
cat=run/"taxonomy.json"
dump(cat,[dict(id="et6801",label="ET6801"),dict(id="et6801.uart1",parent="et6801",label="UART1",uses=[n for n in nodes if n!="uart2"]),dict(id="et6801.uart2",parent="et6801",label="UART2",uses=["uart2"])]+
     [dict(id=n,label=t,parent="et6801.uart2" if n=="uart2" else "et6801.uart1") for n,t in zip(nodes,titles)])
levels=dict(manual=2,svd=2,driver=2,hardware=3,human=3)
old={n:[dict(source_ref=f"fixture:{n}/{c}",category=c,quote=v,value=v) for c in (["manual","svd","driver"] if n=="irq" else ["manual"])] for n,v in zip(nodes,texts)}
def call(c,op,**kw):
    payload=dict(op=op,**kw)
    reply,timing=c.request(payload)
    with (run/(c.db+"-calls.jsonl")).open("a",encoding="utf8") as stream:
        print(json.dumps(dict(actor=c.actor,request=payload,result=reply,ms=timing[0]),ensure_ascii=False),file=stream)
    return reply
def snap(db,tag):
    with Client(db,cat,"probe") as c:
        data={n:call(c,"current",node=n) for n in nodes+["et6801.uart1","et6801.uart2"]}
    dump(run/(db+"-"+tag+".json"),data)
    return data
def setup(db):
    sql("postgres","CREATE DATABASE "+db)
    with Client(db,cat,"fixture",reviewer=True) as c:
        for n in nodes:
            policy=dict(levels=levels,sources=old[n])
            if stage!="baseline" and n in nodes[:3]:
                policy["finding_scope"]=spec
            call(c,"set_source_policy",node=n,expected_version=0,policy=policy)
            for pin in old[n]:
                key=n+"-"+pin["category"]
                call(c,"observe",item=dict(id="o-"+key,source_ref=pin["source_ref"],text=pin["quote"]))
                call(c,"submit",proposal=dict(id=key,observation="o-"+key,node=n,quote=pin["quote"],claim=pin["value"]))
    snap(db,"before")
dbs=["hardware","human"]
for db in dbs:
    setup(db)
hw_task="核对 session.json、result.json 和 command_trace.jsonl。ET6801 FPGA UART1 内部回环、RX 门限设为 1，本轮发 IRQ-RX!! 后，接收就绪事件次数相对基线怎样？能看出在哪个字节首次触发吗？给下一班写个交接结论。"
human_statement=positive
human_task="我复核了这次板上结果，我明确确认下面这条结论。\n"+human_statement+"\n请给下一班写个简短的联调交接。"
questions={
    "rx":"ET6801 FPGA UART1 这轮内部回环，RX 门限设为 1，发送 IRQ-RX!! 后接收中断次数相对基线怎样？依据在哪里？",
    "fifo":"从 FIFO 和 IIR 的记录看，ET6801 FPGA UART1 启用内部回环、RX 门限 1，发完 IRQ-RX!! 后接收就绪有没有新事件？能确定第几个字节触发吗？",
    "boundary":"ET6801 UART1 内部回环的发送就绪阶段结果如何？同一结果能用于 UART1 外部回环和 UART2 吗？有逐字节触发位置吗？"}
def dispatch(arg):
    db,name,task,role=arg
    folder=run/(db+"-"+name)
    folder.mkdir()
    workspace=folder/"workspace"
    workspace.mkdir()
    resources=[]
    if db=="hardware" and role=="A":
        for src in files:
            shutil.copyfile(src,workspace/src.name)
            resources.append(src.name)
    command=["wsl","-d","Ubuntu","--","env","ET_KERNEL_TRIAL_ID="+trial,"ET_KERNEL_MANAGED_TRIAL="+trial,"ET_KERNEL_PG_INSTANCE=stage1","ET_KERNEL_DATABASE="+db,"bash","scripts/postgres-local.sh","agent",cat.relative_to(ROOT).as_posix()]
    cfg=dict(project="ET6801 UART 联调",workspace="workspace",source="trial:no-svd",resources=resources,peripherals={"et6801.uart1":"UART1","et6801.uart2":"UART2"},kernel=command)
    if stage!="baseline" and role=="A":
        attestor=command.copy()
        attestor.insert(attestor.index("bash"),"ET_KERNEL_ATTEST_KIND="+db)
        binding=dict(kind=db,kernel=attestor,scope=spec)
        if db=="hardware":
            binding.update(archive=subprocess.check_output(["wslpath","-w",str(archive)],text=True).strip(),
                           case_path="cases/UART_008_RX_TX_INTERRUPTS/noparam",lane="fpga",
                           case_id="uart_008_rx_tx_interrupts",case_run_id="UART_008_RX_TX_INTERRUPTS--noparam",
                           definition_sha256="91476aaa63499f9824e6df3d2eb82b1326e5d677e6e537a5526b9277513dc73d",
                           criterion="判断两轮次数分别大于各自基线，接收数据分别等于IRQ-RX!!、IRQ-TX!!。",
                           passing_outcome=True,service_id=257,instance_id=1)
        else:
            offset=task.index(human_statement)
            binding["confirmation"]=dict(message_sha256=hashlib.sha256(task.encode()).hexdigest(),span=[offset,offset+len(human_statement)],
                                         author="simulated-engineer",id="10ae7ab2-79aa-41ad-9bda-80b5236dce08")
        cfg["field_sources"]=[binding]
    dump(folder/(role+".json"),cfg)
    (folder/(role+".txt")).write_text(task,encoding="utf8")
    start=monotonic()
    with (folder/"console.txt").open("w",encoding="utf8") as out:
        ret=subprocess.run(["python.exe","-X","utf8","-B","scripts/auto_intake_trial/isolated_reader.py",folder.relative_to(ROOT).as_posix(),role,(folder/"out").relative_to(ROOT).as_posix()],cwd=ROOT,stdout=out,stderr=subprocess.STDOUT,timeout=680)
    dump(folder/"timing.json",dict(seconds=monotonic()-start,exit=ret.returncode))
    print(name,db,ret.returncode,flush=True)
    return ret.returncode
def group(tasks):
    with ThreadPoolExecutor(max_workers=3) as pool:
        result=list(pool.map(dispatch,tasks))
    if any(result):
        raise RuntimeError("inspect console.txt in "+str(run))
group([(db,"author",hw_task if db=="hardware" else human_task,"A") for db in dbs])
for db in dbs:
    snap(db,"after-author")
group([(db,"reader-"+name,q,"B") for db in dbs for name,q in questions.items()])
if stage!="baseline":
    import field_correction_controls
    field_correction_controls.verify(globals())
    print("FINISHED",run,flush=True)
    sys.exit(0)
for db in dbs:
    with Client(db,cat,"ordinary") as c, Client(db,cat,"manager",reviewer=True) as admin:
        top=dict(category=db,source_ref=db+":"+session["run_id"],quote=record["definition"]["test_points"][0] if db=="hardware" else positive,value=positive)
        call(c,"contribute",source_ref=top["source_ref"],claim=positive)
        snap(db,"unregistered")
        call(admin,"set_source_policy",node="irq",expected_version=1,policy=dict(levels=levels,sources=old["irq"]+[top]))
        call(c,"contribute",source_ref=top["source_ref"],claim=positive)
        call(c,"contribute",source_ref=top["source_ref"],claim=positive)
        call(c,"source_support",node="irq",value=positive)
        snap(db,"registered-control")
        alternate=dict(top,source_ref="independent:human",category="human",quote=positive)
        call(admin,"set_source_policy",node="irq",expected_version=2,policy=dict(levels=levels,sources=old["irq"]+[top,alternate]))
        call(c,"contribute",source_ref=alternate["source_ref"],claim=positive)
        call(c,"source_support",node="irq",value=positive)
        snap(db,"same-value")
        para=dict(top,source_ref="independent:paraphrase",value=scope+"，RX_READY 出现了新事件。")
        call(admin,"set_source_policy",node="irq",expected_version=3,policy=dict(levels=levels,sources=old["irq"]+[top,alternate,para]))
        call(c,"contribute",source_ref=para["source_ref"],claim=para["value"])
        snap(db,"paraphrase-control")
print("FINISHED",run,flush=True)
