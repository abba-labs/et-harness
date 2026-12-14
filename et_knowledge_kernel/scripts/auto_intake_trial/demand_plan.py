"""Freeze a same-submission test of feedback-driven recovery before any new reader."""
from natural_transfer_plan import ROOT, trial, history, HAL, RUNTIME, sha, read_json, save, digest, implementations, MODEL
from code_sources import function_spans
from demand_recovery import learn
from pathlib import Path
from time import perf_counter
import secrets
import sys

AREA=ROOT/".local/transfer-span"
FRESH={
"irda":(
"STM32F4 的 IRDA 用 DMA 接收时要临时停一下再继续。请核对这个版本的驱动，解释暂停和恢复分别检查什么、怎样处理接收错误和校验，以及是否会重新开启接收请求。",
"接收还处于忙状态、没开奇偶校验，STM32F4 IRDA 的 DMA 暂停后再恢复，错误中断和接收请求各是什么变化？原本没开 DMA 请求时两步还能按同样的逻辑理解吗？",
{"DMAPause":["暂停接收要求 RxState 为 BUSY_RX 且 CR3.DMAR 已置位，任一不满足跳过。","暂停清掉 CR1.PEIE、CR3.EIE 以及 CR3.DMAR。"],
 "DMAResume":["恢复接收只检查 RxState 为 BUSY_RX，先清 ORE，不以原先 DMAR 已置位为前提。","有校验才开启 PEIE，无校验时不置 PEIE，均重新置 EIE 和 DMAR。"]}),
"pccard":(
"在 STM32F4 PCCARD 上做状态查询，发现有时轮询很久，有时马上返回。帮我核对这版驱动里两种读卡状态的实现，梳理句柄忙、卡忙、超时和就绪的处理差别。",
"STM32F4 PCCARD 两种读状态做法，哪一种只读一次，哪一种等卡不忙？如果句柄本身在忙会怎样？如果超时和就绪标志同时出现，单次读取会报什么？",
{"GetStatus":["GetStatus 在句柄 BUSY 下直接返回 ONGOING。","否则读备用状态，值等于 PCCARD_BUSY 且计数未耗尽就重读递减，计数到零返回超时错误。"],
 "ReadStatus":["ReadStatus 在句柄 BUSY 下同样返回 ONGOING，其余情况只读取一次备用状态。","单读先按掩码判断超时，再判断就绪，都不满足则仍是忙，因此两者同时命中时优先超时。"]}),
"exti":(
"STM32F4 的 EXTI 偶尔有挂起却没有调用回调。请阅读这一版驱动，核对中断处理顺序、手工读挂起和手工清挂起各自做什么，尤其注意边沿参数有没有改变访问的位。",
"STM32F4 EXTI 没注册回调时，中断处理函数还会清挂起吗？结合这版驱动说明 PR 的读、清以及回调顺序。手工查询和清除时换一个合法的 Edge 会改变读写的位吗？",
{"IRQHandler":["中断处理按 Line 取掩码并检查 PR，对应位非零才进入处理。","先向 PR 写掩码，再看 PendingCallback 是否非空并调用。没注册也会清。"],
 "GetPending":["GetPending 取 PR 对应位并右移到最低位，Edge 只用于参数检查，位由 Line 决定。"],
 "ClearPending":["ClearPending 直接对 PR 写入由 Line 得到的单比特掩码，Edge 只用于参数检查。"]})}


def previous():
    outcomes={}
    for d in sorted((trial/"blind").glob("*/trace.json")):
        records=[]
        for tag,b in read_json(d)["readers"].items():
            cfg=read_json(d.parent/(b["arm"]+".json"))
            t=perf_counter()
            row=learn(d.parent/b["arm"],cfg,d.parent/tag)
            records.append(dict(tag=tag,ms=round((perf_counter()-t)*1000,4),**row))
        outcomes[d.parent.name]=records
    return outcomes


def software():
    return {**implementations(),**{p.relative_to(ROOT).as_posix():sha(p) for p in Path(__file__).parent.glob("demand_*.py")}}


def seal():
    assert not (AREA/"protocol.json").exists()
    data=history()
    for f in (trial/"blind").glob("*/*/user.txt"):
        data[f.relative_to(ROOT).as_posix()]=f.read_text(encoding="utf8").lower()
    save(AREA/"history.json",{k:digest(v) for k,v in data.items()})
    prior=previous()
    save(AREA/"signals.json",prior)
    cases={"dcmi":dict(read_json(trial/"protocol.json")["cases"]["dcmi"],source="historical",
                       feedback_tag=prior["dcmi"][0]["tag"])}
    for ip,(task,q,goals) in FRESH.items():
        assert not any(ip in s for s in data.values()),ip
        file=HAL/f"stm32f4xx_hal_{ip}.c"
        node="stm32f4."+ip
        code=file.read_text(encoding="utf-8-sig")
        spans=function_spans(code)
        points=[]
        for name,claims in goals.items():
            func=f"HAL_{ip.upper()}_{name}"
            lo,hi=spans[func]
            ref=f"code:sha256:{sha(file)}#{node}/driver/{file.name}/{func}"
            points.extend(dict(ref=ref,goal=c,span=[lo,hi],body_hash=digest("\n".join(code.splitlines()[lo-1:hi]))) for c in claims)
        assert len(points)==4
        cases[ip]=dict(task=task+"\n"+file.as_posix(),question=q,points=points,file=str(file),node=node,
                       sha=sha(file),source="new",order=["repair","baseline","baseline","repair"])
    cases["dcmi"]["order"]=["baseline","repair","repair","baseline"]
    save(AREA/"protocol.json",dict(model=MODEL,effort="medium",history_count=len(data),history_sha=sha(AREA/"history.json"),
        cases=cases,signals_sha=sha(AREA/"signals.json"),software=software(),jobs={ip:secrets.token_hex(4) for ip in cases},
        compare="Use first historical DCMI failure, or one fresh unprompted B0. No retries. No extra readers if identical evidence. If different, two new readers on each of two isolated versions. No B0 in the effect score.",
        credit="New cited source matching precommitted bytes and new point answered by both readers, absent in both controls, no point loss, hard errors, unsupported extra claims or unrelated added source. Same inventory gets no reward.",
        scope="Offline prototype only. Each IP gets an empty PG volume. Only recovered driver source may be tested. No formal promotion."))
    (AREA/"seal.sha256").write_text(sha(AREA/"protocol.json"))
    print("sealed",sha(AREA/"protocol.json"),len(data),list(cases))


def verify():
    assert not sys.flags.optimize
    plan=read_json(AREA/"protocol.json")
    assert sha(AREA/"protocol.json")== (AREA/"seal.sha256").read_text().strip()
    assert sha(AREA/"signals.json")==plan["signals_sha"] and plan["software"]==software()
    assert all(sha(Path(row["file"]))==row["sha"] for row in plan["cases"].values())
    return plan


if __name__=="__main__":
    seal()
