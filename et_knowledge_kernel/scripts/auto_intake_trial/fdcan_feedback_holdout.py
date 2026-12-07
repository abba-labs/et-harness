"""Prospective FDCAN experiment with separate screening and confirmation readers."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from random import Random
from time import perf_counter
import os
import re
import subprocess
import sys

from fact_policy_trial import ROOT, OUT as PREVIOUS, check_disk, host, load, pg_base, pg_sql, save, saved_policy, snapshot
from fact_policy_score import grades
from run_codex import Kernel

OUT = ROOT / ".local/tests/feedback-gap-holdout-20261207"
FROZEN = PREVIOUS / "revision/fsi/run-60e8a899/learned.json"
SDK = host.SDK
SOURCES = [SDK/"Drivers/ET6x_Driver/Inc/et6x_fdcan.h", SDK/"Drivers/ET6x_Driver/Src/et6x_fdcan.c",
           SDK/"Test/UnitTest/test_canfd.c"]
NODE = "et6001.fdcan"
ARMS = ["current", "fixed", "learned"]
QUESTIONS = {
    "tx": "维护 ET6001 FDCAN 的 FDCAN_SendMsgWithTxBuffer。专用发送缓冲有哪些拒绝条件，填 RAM 失败还会不会发请求？标准与扩展 ID 在首字里各怎么放，元素地址怎么算，最后怎么触发发送？请按该版实际代码说明。",
    "sleep": "调试 ET6001 的 FDCAN_TestCase_PowerDown。到底怎样发出进出低功耗的请求、按哪个位判断进出成功、退出后还做什么？多久放弃？用例打印的现象能说明真的做了结果断言吗？",
    "water": "复核 ET6001 的 FDCAN_TestCase_WaterMark。三个 FIFO 的水位设多少、送哪条中断线？驱动对发送和接收分别限制多少，三个水位分别落在哪个寄存器字段？这个用例验证了真实中断到达吗？",
}
# A fact is available only when the pinned source and decisive fragments survived intake.
# For B, repeat the fragment check against the actual delivered text (which can be clipped).
FACTS = {
    "tx": [
        ("专用缓冲号的位置超出或等于配置的专用缓冲个数就返回 DRV_ERROR。", "FDCAN_AddMsgToTxBuffer", ["POSITION_VAL(BufferIndex)>=", "FDCAN_TXBC_NDTB_POS", "return DRV_ERROR"]),
        ("对应 TXBRP 位已有待发请求也返回 DRV_ERROR。", "FDCAN_AddMsgToTxBuffer", ["TXBRP&BufferIndex", "return DRV_ERROR"]),
        ("AddMsgToTxBuffer 非 OK 时退出，不会调用发请求的步骤。", "FDCAN_SendMsgWithTxBuffer", ["FDCAN_AddMsgToTxBuffer(", "if(status!=DRV_OK)", "break;", "FDCAN_EnableTxBufferRequest("]),
        ("标准 ID 左移 18 位，扩展 ID 直接放入首字。", "FDCAN_CopyMsgToRAM", ["Identifier<<18", "FDCAN_EXTENDED_ID|", "pTxHeader->Identifier);"]),
        ("发送元素地址等于 TxBufferSA 加 BufferIndex 乘 TxElmtSize 乘 4。", "FDCAN_CopyMsgToRAM", ["TxBufferSA+(BufferIndex*hfdcan->Init.TxElmtSize*4U)"]),
        ("发请求是将所给缓冲位掩码直接写 TXBAR。", "FDCAN_EnableTxBufferRequest", ["TXBAR=BufferIndex;"]),
    ],
    "sleep": [
        ("进入时置 CCCR.CSR，读到 CSA 为 1 才表示应答。", "FDCAN_EnterPowerDownMode", ["SET_BIT(hfdcan->CANx->CCCR,FDCAN_CCCR_CSR_MSK)", "==FDCAN_CCCR_CSA_MSK"]),
        ("退出时清 CCCR.CSR，等 CSA 为 0。", "FDCAN_ExitPowerDownMode", ["CLEAR_BIT(hfdcan->CANx->CCCR,FDCAN_CCCR_CSR_MSK)", "!=FDCAN_CCCR_CSA_MSK"]),
        ("退出确认后清 CCCR.INIT 再返回成功。", "FDCAN_ExitPowerDownMode", ["CLEAR_BIT(hfdcan->CANx->CCCR,FDCAN_CCCR_INIT_MSK)", "return DRV_OK"]),
        ("进入超时路径最多轮询 1000 次，每次未满足延时 1000 微秒，最后 DRV_ERROR。", "FDCAN_EnterPowerDownMode", ["i<1000", "DELAY_US(1000)", "return DRV_ERROR"]),
        ("退出超时路径同样最多 1000 次，每次未满足延时 1000 微秒，最后 DRV_ERROR。", "FDCAN_ExitPowerDownMode", ["i<1000", "DELAY_US(1000)", "return DRV_ERROR"]),
        ("该测试调用进出函数后打印状态和 CCCR，没有断言成功。", "FDCAN_TestCase_PowerDown", ["FDCAN_EnterPowerDownMode(g_hfdcan_cur)", "FDCAN_ExitPowerDownMode(g_hfdcan_cur)", "(int)status,g_hfdcan_cur->CANx->CCCR"]),
    ],
    "water": [
        ("Tx event、Rx FIFO0、Rx FIFO1 均配置水位 3。", "FDCAN_TestCase_WaterMark", ["FDCAN_CFG_TX_EVENT_FIFO,3)", "FDCAN_CFG_RX_FIFO0,3)", "FDCAN_CFG_RX_FIFO1,3)"]),
        ("用例开线掩码 0x1，即 INT0。", "FDCAN_TestCase_WaterMark", ["FDCAN_SetITLineEnableMsk(g_hfdcan_cur,0x1U)"]),
        ("驱动参数断言对发送事件最大 32、对接收最大 64。", "FDCAN_ConfigFifoWatermark", ["IS_FDCAN_MAX_VALUE(Watermark,32U)", "IS_FDCAN_MAX_VALUE(Watermark,64U)"]),
        ("发送事件写 TXEFC.EFWM。", "FDCAN_ConfigFifoWatermark", ["TXEFC,FDCAN_TXEFC_EFWM_MSK"]),
        ("接收分别写 RXF0C.F0WM 和 RXF1C.F1WM。", "FDCAN_ConfigFifoWatermark", ["RXF0C,FDCAN_RXF0C_F0WM_MSK", "RXF1C,FDCAN_RXF1C_F1WM_MSK"]),
        ("用例只配置并打印，没有等待、检查或断言真实中断到达。", "FDCAN_TestCase_WaterMark", ["IR_SHIFT_RF1W", "FDCAN_SetITLineEnableMsk", "return;"]),
    ],
}
AUTHOR = [
    "给维护这版 ET6001 FDCAN 的同事梳理专用缓冲与 FIFO 发送路径。沿实际调用说明拒绝/忙的原因、怎样填入消息 RAM、怎样提交请求，以及二者的差别。给出可复查的代码出处。",
    "请审查这版 ET6001 FDCAN 单测里低功耗和水位功能的覆盖。结合驱动说明测试怎样配置，哪些状态或超时由驱动判断，哪些结果单测真正检查了。给出可复查的代码出处。",
]

def seal():
    OUT.mkdir(parents=True, exist_ok=True)
    if (OUT/"protocol.json").exists():
        raise RuntimeError("Protocol already sealed")
    entries = [Path(__file__), FROZEN, *SOURCES, ROOT/".local/target/release/kernel-cli"]
    entries.extend(sorted((ROOT/"adapters/project").glob("*.py")))
    for case, question in QUESTIONS.items():
        path = OUT/(case+".txt")
        path.write_text(question, encoding="utf8")
        entries.append(path)
    save(OUT/"rubric.json", {k:[f[0] for f in v] for k,v in FACTS.items()})
    for i, task in enumerate(AUTHOR):
        p = OUT/f"author-{i+1}.txt"
        p.write_text(task+"\n"+"\n".join(map(str,SOURCES)),encoding="utf8")
        entries.append(p)
    save(OUT/"protocol.json", dict(model="gpt-6.1-terra",effort="medium",screen=2,repeats=2,arms=ARMS,seed=30011,
         screening="Two independent baseline readers per case. Prefer a stocked fact both missed whose complete evidence both first batches lacked. Next prefer a common stocked miss; else choose most stocked misses as exploratory. Break ties by tx, sleep, water. Confirm one case with entirely new sessions.",
         success="Confirm on both repetitions: improved supported stocked facts over current and fixed, no baseline supported fact lost, no unsupported or hard claims. Separate retrieval/delivery and upstream gaps; no changes to policies or prompts after seal.",
         files={str(p):host.sha(p) for p in [*entries,OUT/"rubric.json"]}))

def verify():
    files = dict(load(OUT/"protocol.json")["files"])
    if (OUT/"transport-replay.json").exists():
        files.update(load(OUT/"transport-replay.json")["files"])
    assert all(host.sha(Path(p))==digest for p,digest in files.items())

def matches(case, records):
    result = []
    for _, symbol, parts in FACTS[case]:
        def matches_record(r):
            content = "".join(r["text"].split())
            return r["ref"].endswith("/"+symbol) and all("".join(p.split()) in content for p in parts)
        result.append(sorted(r["ref"] for r in records if matches_record(r)))
    return result

def setup(run, restore):
    check_disk(run)
    store = host.PolicyStore()
    store.initialize()
    frozen = load(FROZEN)
    learned, model = store.register(frozen["samples"])
    assert model == frozen
    actions = model["actions"]
    arms = dict(current=saved_policy(store, dict(ordinary="search",source_gap="search")),
                learned=learned, fixed=saved_policy(store,actions,schema=2,callee_slots={k:2 for k in actions}))
    save(run/"versions.json", arms)
    db = "feedback_fdcan"
    pg_sql("CREATE DATABASE "+db)
    code = ROOT/".local/r"/os.environ["ET_KERNEL_MANAGED_TRIAL"]/"code"
    pins = host.register(code, [dict(node=NODE,kind="test" if p==SOURCES[-1] else "driver",
                                 name=p.name,path=p,sha256=host.sha(p)) for p in SOURCES])
    (run/"empty").mkdir()
    save(run/"taxonomy.json",[dict(id="et6001",label="ET6001"),dict(id=NODE,parent="et6001",label="FDCAN")])
    kernel = [*pg_base(),"ET_KERNEL_DATABASE="+db,"ET_KERNEL_CODE_DIR="+code.relative_to(ROOT).as_posix(),
              "ET_KERNEL_TIMING=1","bash","scripts/postgres-local.sh","run",".local/target/release/kernel-cli",
              (run/"taxonomy.json").relative_to(ROOT).as_posix(),"--postgres"]
    cfg = dict(project=NODE, peripherals={NODE:"FDCAN"}, source="", kernel=kernel,workspace=str(run/"empty"),resources=[],code_pins=pins)
    if restore:
        archive = OUT/restore
        # Rebuild only on this experiment's new, empty, disposable database.
        def sql(statement):
            subprocess.run([*pg_base(),"bash","scripts/postgres-local.sh","psql","-XqAt","-d",db,"-c",statement],
                           cwd=ROOT,check=True)
        assert snapshot(cfg,run)["proposals"] == []
        with closing(Kernel([*kernel,"author"],run)) as writer:
            for index in range(1,len(AUTHOR)+1):
                for event in host.read_lines(archive/f"author-{index}/A/kernel.jsonl"):
                    request=event["request"]
                    if request["op"]!="contribute":
                        continue
                    key=event["response"]["result"]["proposal"]
                    assert re.fullmatch(r"short-[0-9a-f-]{36}",key)
                    sql("ALTER TABLE et_short_fact ALTER COLUMN proposal_id SET DEFAULT '"+key+"'")
                    assert writer.ask(**request)["proposal"]==key
            sql("ALTER TABLE et_short_fact ALTER COLUMN proposal_id SET DEFAULT ('short-' || gen_random_uuid()::text)")
        assert snapshot(cfg,run)["proposals"] == load(archive/"inventory.json")
        assert arms == load(archive/"versions.json")
        return cfg, arms
    times = []
    for index in range(1,len(AUTHOR)+1):
        folder=run/f"author-{index}"
        folder.mkdir()
        save(folder/"A.json", dict(cfg, resources=list(map(str,SOURCES)),code_catalog=str(code)))
        (folder/"A.txt").write_bytes((OUT/f"author-{index}.txt").read_bytes())
        start=perf_counter()
        status=host.reader(folder,"A",folder/"A")
        if status:
            raise RuntimeError(f"Author {index}: {status}")
        phases={x["phase"]:x["elapsed_ms"] for x in host.read_lines(folder/"A/phases.jsonl")}
        times.append(dict(total_ms=round((perf_counter()-start)*1000),after_return_ms=phases["finished"]-phases["agent_returned"]))
        save(run/"authors.json",times)
    return cfg, arms

def run():
    verify()
    host.OUT=OUT
    directory=OUT/("run-"+os.environ["ET_KERNEL_MANAGED_TRIAL"])
    directory.mkdir()
    restore = load(OUT/"transport-replay.json")["restore"] if (OUT/"transport-replay.json").exists() else None
    cfg, arms=setup(directory,restore)
    stock=snapshot(cfg,directory)["proposals"]
    assert len(stock)<64
    save(directory/"inventory.json",stock)
    records=[dict(ref=p["source_ref"],text=p["proposal"]["quote"]) for p in stock]
    available={k:matches(k,records) for k in QUESTIONS}
    save(directory/"availability.json",available)
    rng=Random(30011)

    def exercise(jobs, phase):
        rng.shuffle(jobs)
        def call(job):
            case, repeat, arm=job
            return host.read_once(directory,cfg,arms[arm],dict(case=case,repeat=repeat,narrow=False),arm)
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows=list(pool.map(call,jobs))
        save(directory/(phase+"-receipts.json"),rows)
        assert all(r["valid"] and not r["failures"] for r in rows), "Invalid session; inspect receipts"
        marks=grades(OUT,directory,rows)
        for row in rows:
            case=row["case"]
            events=host.read_lines(directory/row["id"]/"search.jsonl")
            refs={k:r for e in events for k,r in e["records"].items()}
            evidence=load(directory/row["id"]/"result.json")["evidence"]
            mark=marks[row["id"]]
            row.update(stock=list(map(bool,available[case])),first=list(map(bool,matches(case,events[0]["records"].values()))),
                       delivered=list(map(bool,matches(case,refs.values()))),cited=list(map(bool,matches(case,[refs[k] for k in evidence]))),
                       supported=[mark[f"f{i+1}"]["ok"] for i in range(len(FACTS[case]))],
                       hard=mark["hard_errors"],unsupported=mark["unsupported"])
        save(directory/(phase+".json"),rows)
        assert snapshot(cfg,directory)["proposals"]==stock
        verify()
        return rows

    screen=exercise([(c,i,"current") for c in QUESTIONS for i in (1,2)],"screen")
    ranking={}
    for case in QUESTIONS:
        group=[r for r in screen if r["case"]==case]
        missed=[[i for i,ok in enumerate(r["supported"]) if available[case][i] and not ok] for r in group]
        common=set(missed[0]) & set(missed[1])
        missing_first=[i for i in sorted(common) if all(not r["first"][i] for r in group)]
        ranking[case]=dict(both_missed=sorted(common),both_lacked_initial=missing_first,
                           rank=[bool(missing_first),bool(common),len(missing_first),len(common),sum(map(len,missed))])
    case=max(QUESTIONS,key=lambda c:ranking[c]["rank"])
    save(directory/"selection.json",dict(case=case,screen=ranking))
    print("Screen completed; selected",case,ranking[case]["rank"],flush=True)
    confirmation=exercise([(case,i,arm) for i in (1,2) for arm in ARMS],"confirmation")
    assert len({r["session"] for r in screen+confirmation})==len(screen+confirmation)
    summary={}
    for arm in ARMS:
        rows=sorted((r for r in confirmation if r["arm"]==arm),key=lambda r:r["repeat"])
        summary[arm]=dict(in_stock=[sum(s and ok for s,ok in zip(r["stock"],r["supported"])) for r in rows],
            end_to_end=[sum(r["supported"]) for r in rows],stock_den=sum(map(bool,available[case])),
            total_den=len(FACTS[case]),seconds=[round(r["ms"]/1000,2) for r in rows],searches=[r["searches"] for r in rows],
            hard=[r["hard"] for r in rows],unsupported=[r["unsupported"] for r in rows])
    save(directory/"summary.json",dict(case=case,screened=len(screen),confirmed=len(confirmation),cards=len(stock),
         results=summary,stock_unchanged=True,model=load(OUT/"protocol.json")["model"],protocol_sha=host.sha(OUT/"protocol.json")))
    print(summary,flush=True)

if __name__=="__main__":
    {"seal":seal,"run":run}[sys.argv[1]]()
