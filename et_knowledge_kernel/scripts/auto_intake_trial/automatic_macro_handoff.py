"""Freeze and exercise real versioned function contributions on a disposable PostgreSQL volume."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from time import perf_counter
import json
import os
import re
import secrets
import subprocess
import sys
from statistics import median

from isolated_reader import ROOT, reader
from manual_prose_replay import check_disk, events, load, pg_base, pg_sql, replay, save, snapshot
from retrieval_feedback_pilot import run_reader
from retrieval_policy import PolicyStore,json_sql
import code_sources


OUT = ROOT/".local/tests/automatic-macro-handoff-20261204"
PREVIOUS = ROOT/".local/tests/functional-source-handoff-20261204/holdout"
SDK = Path("E:/SVN/Software/ET6001/06 Relase软件包/V1.0.0")
LIB = SDK/"Libraries/ET6x_Driver"


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def freeze():
    targets = ["user.txt","A.txt","B*.txt","task*.txt","*prompt*.txt","question.txt"]
    cmd=["rg","--files","--no-ignore",".local/tests"]
    for pattern in targets:
        cmd.extend(["-g",pattern])
    paths=[ROOT/p for p in subprocess.check_output(cmd,cwd=ROOT,encoding="utf8").splitlines()]
    reports=list((ROOT/"docs").rglob("*.md"))
    pattern=re.compile(r"axi[_\s-]?dma",re.I)
    hits=[str(p.relative_to(ROOT)) for p in paths+reports if pattern.search(p.read_text(encoding="utf8",errors="replace"))]
    if hits:
        raise ValueError(f"Prior holdout evidence: {hits}")
    OUT.mkdir()
    save(OUT/"prior-coverage.json",dict(pattern=pattern.pattern,prompts=len(paths),reports=len(reports),hits=hits))
    for ip in ("PTIMER","AXIDMA"):
        area=OUT/ip
        area.mkdir()
        files=[LIB/"Src"/f"et6x_{ip.lower()}.c",LIB/"Inc"/f"et6x_{ip.lower()}.h"]
        if ip=="PTIMER":
            files.append(SDK/"Examples/PTIMER/PTIMER_IT_Time/Source/main.c")
            (area/"B.txt").write_bytes((PREVIOUS/"B-limits.txt").read_bytes())
            (area/"A.txt").write_bytes((PREVIOUS/"A.txt").read_bytes())
            rubric=load(PREVIOUS/"grading-only.json")["limits"]
            must=["IS_PRESCALER_VALUE","MAX_PRESCALER_VALUE","IS_PTIM_32_PERIPH","IS_PTIM_ALL_PERIPH","IS_LOAD_MODE","IS_WORK_MODE"]
            forbidden=["IS_PTIM_64_PERIPH","PTIM_BIT_CLR"]
            function="PTIM_Init"
        else:
            question="维护 ET6001 AXIDMA 的 AXIDMA_ChEnable。调用方要知道可传哪些通道、传 3 时实际检查和写入什么，以及已经使能时会怎样。请给出可回查依据，说明源码能证明到哪里。"
            (area/"B.txt").write_text(question,encoding="utf8")
            (area/"A.txt").write_text(question+"\n请结合下列驱动资料回答。\n"+"\n".join(str(p) for p in files),encoding="utf8")
            rubric=[
                dict(id="channel",expected="assert_param 通过 IS_AXIDMA_CHANNEL 检查 0 至 15，由头文件数值及函数核实"),
                dict(id="read",expected="读取 COMMEN.CHENREG，以 1U << ch 检查，ch=3 掩码 0x8，已使能直接返回 DRV_OK 且无重复写"),
                dict(id="write",expected="未使能时 CH_ENABLE_OFFSET=0x10001ULL 左移 ch 写入 CHENREG，ch=3 写 0x80008，随后返回 DRV_OK"),
                dict(id="boundary",expected="断言配置决定检查是否执行；源码不能证明板上成功启用或实际传输完成")]
            must=["IS_AXIDMA_CHANNEL","AXIDMA_CH_IS_ENABLE","AXIDMA_CH_ENABLE","CH_ENABLE_OFFSET",
                  *[f"AXIDMA_CH_{n}" for n in range(16)]]
            forbidden=["AXIDMA_CH_DISABLE","CH_DISABLE_OFFSET","CH_SUSPEND_OFFSET","AXIDMA_TIMEOUT","CH_ABORT_OFFSET"]
            function="AXIDMA_ChEnable"
        save(area/"rubric.json",rubric)
        save(area/"freeze.json",dict(function=function,must=must,forbidden=forbidden,files={str(p):sha(p) for p in files},
             inputs={n:sha(area/n) for n in ["A.txt","B.txt","rubric.json"]},readers=3,
             protocol="First answers only; fresh GPT-6.1 Terra medium; no shell, files or web for B. Grade answer plus its cited DB records."))


def perform(ip):
    area=OUT/ip
    frozen=load(area/"freeze.json")
    run=area/("run-"+secrets.token_hex(3))
    run.mkdir()
    check_disk(run)
    assert all(sha(area/n)==v for n,v in frozen["inputs"].items())
    assert all(sha(Path(p))==v for p,v in frozen["files"].items())
    store=PolicyStore()
    store.initialize()
    node="et6001."+ip.lower()
    trial=os.environ["ET_KERNEL_MANAGED_TRIAL"]
    catalog=ROOT/".local/r"/trial/"sources"
    begin=perf_counter()
    pins=code_sources.register(catalog,[dict(node=node,kind="test" if Path(p).name=="main.c" else "driver",
        name=Path(p).name,path=p,sha256=h) for p,h in frozen["files"].items()])
    register_ms=(perf_counter()-begin)*1000
    binary=ROOT/".local/target/release/kernel-cli"
    save(run/"inputs.json",dict(binary_sha=sha(binary),pins=pins,register_ms=register_ms))
    save(run/"taxonomy.json",[dict(id="et6001",label="ET6001"),dict(id=node,label=ip,parent="et6001")])
    rel=lambda p:p.relative_to(ROOT).as_posix()
    db="macro_"+secrets.token_hex(6)
    pg_sql("CREATE DATABASE "+db)
    kernel=[*pg_base(),"ET_KERNEL_DATABASE="+db,"ET_KERNEL_CODE_DIR="+rel(catalog),"ET_KERNEL_TIMING=1",
            "bash","scripts/postgres-local.sh","run",rel(binary),rel(run/"taxonomy.json"),"--postgres"]
    empty=run/"empty"
    empty.mkdir()
    cfg=dict(project="ET6001 "+ip+" 软件维护",peripherals={node:ip},source="",workspace=str(empty),
             resources=list(frozen["files"]),kernel=kernel,code_catalog=str(catalog),code_pins=pins)
    save(run/"A.json",cfg)
    (run/"A.txt").write_bytes((area/"A.txt").read_bytes())
    b=dict(cfg,resources=[])
    del b["code_catalog"]
    save(run/"B.json",b)
    assert not snapshot(cfg,run)["proposals"]
    if ip=="PTIMER":
        replay(run/"A.json",PREVIOUS/"baseline/A",run/"A")
    elif reader(run,"A",run/"A")!=0:
        raise RuntimeError("Fresh author failed")
    stages={e["phase"]:e["elapsed_ms"] for e in events(run/"A","phases.jsonl")}
    calls=[e for e in events(run/"A","kernel.jsonl") if e["request"]["op"]=="contribute"]
    stock=snapshot(cfg,run)
    save(run/"after-A.json",stock)
    lookup={r["source_ref"].split("/")[-1]:r for r in stock["proposals"]}
    card=lookup.get(frozen["function"],{})
    defs=card.get("macro_definitions",[])
    names={r["symbol"] for r in defs}
    # Verify physical source bytes independently of the registration index.
    for entry in stock["proposals"]:
        for r in entry.get("macro_definitions",[]):
            path,=[Path(p) for p,h in frozen["files"].items() if Path(p).name==r["file"] and h in r["source_ref"]]
            assert "\n".join(path.read_text(encoding="utf-8-sig").splitlines()[r["start"]-1:r["end"]])==r["quote"]
    save(run/"intake.json",dict(replay=ip=="PTIMER",function_present=bool(card),related=sorted(names),
        missing=sorted(set(frozen["must"])-names),unrelated=sorted(names.intersection(frozen["forbidden"])),
        proposals=len(stock["proposals"]),unique_definitions=len({r["source_ref"] for e in stock["proposals"] for r in e.get("macro_definitions",[])}),
        post_delivery_ms=stages["finished"]-stages["agent_returned"],author_ms=stages["agent_returned"]-stages["dispatch"],
        contribution_ms=sum(c["ms"] for c in calls),db_ms=sum(c["response"].get("timing",{}).get("db_us",0) for c in calls)/1000,
        operations=len(calls),errors=[c for c in calls if not c["response"]["ok"]]))
    # Both IPs use the ordinary query entry point with the same permission to search again.
    policy=dict(actions={"ordinary":"search","source_gap":"search"})
    version=sha256(json.dumps(policy,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    store.sql("INSERT INTO retrieval_trial.versions VALUES ('"+version+"',"+json_sql(policy)+") ON CONFLICT DO NOTHING")
    def consume(i):
        folder=run/f"B{i}"
        try:
            result=run_reader(run/"B.json",area/"B.txt",folder,dict(preview=version))
            if result["folder"]!=rel(folder):
                raise RuntimeError("Consumed retry; excluded from first-attempt scores")
        except Exception as exc:
            result=dict(error=repr(exc))
        save(run/f"B{i}-receipt.json",result)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(consume,range(1,4)))
    assert snapshot(cfg,run)["proposals"]==stock["proposals"]
    before=stock["proposals"]
    replay(run/"A.json",run/"A",run/"repeat")
    db_data=subprocess.check_output([*pg_base(),"bash","scripts/postgres-local.sh","psql","-XqAt","-d",db,"-c",
        "SELECT json_build_object('definitions',(SELECT count(*) FROM et_code_macro),'uses',(SELECT count(*) FROM et_code_macro_use))"],encoding="utf8")
    assert snapshot(cfg,run)["proposals"]==before
    save(run/"db-check.json",dict(repeat_inventory_unchanged=True,readers_did_not_write=True,**json.loads(db_data)))
    print(rel(run),flush=True)


def grade():
    area=OUT/"blind-grade"
    area.mkdir()
    empty=area/"empty"
    empty.mkdir()
    tasks=[]
    for ip in ("PTIMER","AXIDMA"):
        src=OUT/ip
        run,=src.glob("run-*")
        for i in range(1,4):
            folder=run/f"B{i}"
            tasks.append((src,folder))
    # The evaluator sees the original question, scoring criteria, answer and its linked evidence only.
    import random
    random.Random(52877).shuffle(tasks)
    def judge(pair):
        pos,(src,folder)=pair
        case=area/f"R{pos+1}"
        case.mkdir()
        metrics=load(folder/"metrics.json")
        receipt=load(folder.parent/(folder.name+"-receipt.json"))
        if receipt.get("error"):
            return dict(ip=src.name,reader=folder.name,valid=False,error=receipt["error"])
        assert metrics["model"]=="gpt-6.1-terra" and metrics["effort"]=="medium"
        result=load(folder/"result.json")
        records={k:r for e in events(folder,"search.jsonl") for k,r in e["records"].items()}
        assert all(records[k]["ref"]==ref for k,ref in result["refs"].items())
        assert not load(folder/"context.json")["history"]
        truth=load(src/"rubric.json")
        ids=[item["id"] for item in truth]
        evidence={k:records[k] for k in result["evidence"]}
        material=dict(question=(src/"B.txt").read_text(encoding="utf8"),criteria=truth,answer=result["answer"],citations=evidence)
        save(case/"input.json",material)
        verdict=dict(type="object",additionalProperties=False,properties=dict(score=dict(type="integer",enum=[0,1]),reason=dict(type="string")),required=["score","reason"])
        props={k:verdict for k in ids}
        props["unsupported"]=dict(type="array",items=dict(type="string"))
        save(case/"schema.json",dict(type="object",additionalProperties=False,properties=props,required=list(props)))
        prompt="逐项审查下面匿名工程答卷。每项0/1，要求所有必要内容均由作答者说出且所引原文支持。等义表述可以。定义可由所引函数的 macro_definitions 核对。不得用未被引用的材料补分，缺一个子项即不得该项。unsupported 只列答卷中具体无依据的肯定说法。源码中的断言不能证明板上结果。给简明理由。\n"+json.dumps(material,ensure_ascii=False)
        cmd=["codex","exec","--ephemeral","--skip-git-repo-check","--ignore-user-config","--disable","shell_tool",
            "--disable","memories","--disable","apps","--disable","plugins","-c",'web_search="disabled"',
            "-c","project_doc_max_bytes=0","-s","read-only","-m","gpt-6.1-terra","-c",'model_reasoning_effort="medium"',
            "-C",str(empty),"--json","--output-schema",str(case/"schema.json"),"-o",str(case/"judge.json"),"-"]
        with (case/"host.jsonl").open("wb") as host,(case/"stderr").open("wb") as err:
            subprocess.run(cmd,input=prompt.encode(),stdout=host,stderr=err,check=True,timeout=300)
        report=load(case/"judge.json")
        return dict(ip=src.name,reader=folder.name,valid=True,score={k:report[k]["score"] for k in ids},
            unsupported=report["unsupported"],elapsed_ms=metrics["total_ms"],search_ms=metrics["search_ms"],
            model_ms=metrics["agent_wall_ms"],grader=case.name)
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows=list(pool.map(judge,enumerate(tasks)))
    save(area/"results.json",rows)
    for ip in ("PTIMER","AXIDMA"):
        group=[row for row in rows if row["valid"] and row["ip"]==ip]
        print(ip,len(group),[r["score"] for r in group],median(r["elapsed_ms"] for r in group) if group else None)


def controls():
    from contextlib import closing
    from run_codex import Kernel
    area=OUT/"controls"
    area.mkdir()
    check_disk(area)
    scratch=ROOT/".local/r"/os.environ["ET_KERNEL_MANAGED_TRIAL"]
    rel=lambda p:p.relative_to(ROOT).as_posix()
    old=ROOT/".local/tests/functional-source-handoff-20261204/pga/build-new/release/kernel-cli"
    new=ROOT/".local/target/release/kernel-cli"
    pairs={}
    for ip in ("PTIMER","AXIDMA"):
        origin,=(OUT/ip).glob("run-*")
        base=load(origin/"A.json")
        node,=base["peripherals"]
        active=load(OUT/ip/"freeze.json")["files"]
        catalog=scratch/ip
        manifest=[dict(node=node,kind="test" if Path(p).name=="main.c" else "driver",name=Path(p).name,
                       path=p,sha256=h) for p,h in active.items()]
        code_sources.register(catalog,manifest)
        def config(binary,db):
            return dict(base,code_catalog=str(catalog),kernel=[*pg_base(),"ET_KERNEL_DATABASE="+db,
                "ET_KERNEL_CODE_DIR="+rel(catalog),"ET_KERNEL_TIMING=1","bash","scripts/postgres-local.sh","run",
                rel(binary),rel(origin/"taxonomy.json"),"--postgres"])
        pairs[ip]=[]
        for i in range(3):
            pair={}
            for name,binary in ([("old",old),("new",new)] if i%2==0 else [("new",new),("old",old)]):
                folder=area/f"{ip}-{i}-{name}"
                folder.mkdir()
                db="cost_"+secrets.token_hex(5)
                pg_sql("CREATE DATABASE "+db)
                cfg=config(binary,db)
                save(folder/"config.json",cfg)
                assert not snapshot(cfg,folder)["proposals"]
                result=replay(folder/"config.json",origin/"A",folder/"A")
                calls=[c for c in events(folder/"A","kernel.jsonl") if c["request"]["op"]=="contribute"]
                assert all(c["response"]["ok"] for c in calls)
                stock=snapshot(cfg,folder)["proposals"]
                pair[name]=dict(post_delivery_ms=result["post_delivery_ms"],kernel_ms=sum(c["ms"] for c in calls),
                    contributions=len(calls),functions_and_constants=sorted(x["source_ref"] for x in stock),
                    attached=sum(len(x.get("macro_definitions",[])) for x in stock))
            assert pair["old"]["functions_and_constants"]==pair["new"]["functions_and_constants"]
            assert pair["old"]["attached"]==0 and pair["new"]["attached"]>0
            pairs[ip].append(pair)
        save(area/"paired-costs.json",pairs)
        if ip=="AXIDMA":
            # Change only the header in the disposable catalog. The original SDK stays intact.
            original=next(m for m in manifest if m["name"].endswith(".h"))
            raw=Path(original["path"]).read_bytes()
            edited,n=re.subn(rb"(#define[ \t]+AXIDMA_CH_3[ \t]+\()3U",rb"\g<1>33U",raw)
            assert n==1
            hdr=scratch/"changed"/original["name"]
            hdr.parent.mkdir()
            hdr.write_bytes(edited)
            altered=[dict(m,path=hdr,sha256=sha(hdr)) if m is original else m for m in manifest]
            changed=code_sources.register(catalog,altered)
            cfg=config(new,db)
            cfg["code_pins"]=changed
            def root_card():
                return next(x for x in snapshot(cfg,area)["proposals"] if x["source_ref"].endswith("/AXIDMA_ChEnable"))
            first=root_card()
            assert not first.get("macro_definitions")
            with closing(Kernel([*cfg["kernel"],"author"],area)) as kernel:
                receipt=kernel.ask("contribute",source_ref=first["source_ref"],fact=first["proposal"]["quote"])
            after=root_card()
            leaf,=[r for r in after["macro_definitions"] if r["symbol"]=="AXIDMA_CH_3"]
            assert sha(hdr) in leaf["source_ref"] and "(33U)" in leaf["quote"]
            assert after["proposal"]["id"]==first["proposal"]["id"]
            # Migrate an actual v13 database with existing functions, then reuse the old function ID.
            oldfolder=area/f"{ip}-2-old"
            oldcfg=load(oldfolder/"config.json")
            olddb=next(s.split("=",1)[1] for s in oldcfg["kernel"] if s.startswith("ET_KERNEL_DATABASE="))
            code_sources.register(catalog,manifest)
            cfg=config(new,olddb)
            untouched=root_card()
            assert not untouched.get("macro_definitions")
            with closing(Kernel([*cfg["kernel"],"author"],area)) as kernel:
                reread=kernel.ask("contribute",source_ref=untouched["source_ref"],fact=untouched["proposal"]["quote"])
            enriched=root_card()
            assert len(enriched["macro_definitions"])==20 and enriched["proposal"]["id"]==untouched["proposal"]["id"]
            save(area/"version-check.json",dict(old_header_hidden=True,same_function_id=True,
                changed_header=leaf,change_receipt=receipt,v13_existing_proposal_reused=reread,old_editions_restored=True))


if __name__=="__main__":
    if sys.argv[1]=="freeze":
        freeze()
    elif sys.argv[1]=="grade":
        grade()
    elif sys.argv[1]=="controls":
        controls()
    else:
        perform(sys.argv[1])
