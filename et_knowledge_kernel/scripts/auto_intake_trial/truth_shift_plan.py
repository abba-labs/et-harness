"""Pre-register a blinded technical correction test. This never changes a user's workflow."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
import re,os,sys,subprocess,secrets
import cycle_author as author
from natural_transfer_plan import ROOT,HAL,history,trial,MODEL,implementations,digest,sha,read_json,save
from code_sources import function_spans
from manual_choice_plan import DATA,VERSION,URL,PROOF as HISTORY
import manual_choice_policy as legacy

HOME=ROOT/".local/truth-turn"
OUT=ROOT/"docs/evidence/truth-shift"
AUTHORS={
"eth":"STM32F407 网口在休眠唤醒和收包中断附近出现事件丢失。请分析这版 HAL_ETH_IRQHandler 在接收中断及电源管理中断里检查了哪些条件，写了哪些状态，以及回调前后怎样保留事件。",
"rng":"STM32F407 的随机数中断遇到错误，核对此版 HAL_RNG_IRQHandler 对时钟、种子错误和数据就绪的处理，梳理它给应用的通知以及状态如何清理。",
"nand":"我在排查 STM32F407 外接 NAND 的回调次数。请根据这个驱动分析 HAL_NAND_IRQHandler 检查哪些状态、进回调的顺序、各分支怎么清标志。"}
# Each task separates the target conclusion from a corroborating or contrasting point.
JOBS={
"rx":("eth","STM32F407 的 HAL_ETH_IRQHandler 收包分支同时给 RS 和 NIS 写 1。现在只开了接收相关的正常中断，只有 RS 这一个来源，NIS 已经置位且没有新事件。精简为读一次 DMASR 再只给 RS 写 1，读能清 RS 吗？只清 RS 后 NIS 会跟着消失吗？",
["单纯读取 DMASR 不清 RS，RS 写 1 清。","NIS 是粘滞位，清唯一的 RS 仍须给 NIS 本身写 1，不能指望自动消失。"],
"ETH_DMASR","DMA status register",[[1226,17,25],[1228,5,14]]),
"pmt":("eth","STM32F407 进 HAL_ETH_IRQHandler 的 PMT 分支，原先只有 MPR 置位，之后没有新事件。PMT 回调里重新读 MACPMTCSR 还能看到这次的 MPR 吗？要在回调里确认唤醒来源应该看哪里，等函数返回后那份值还在吗？",
["进入回调前驱动已读 MACPMTCSR，读取清除 MPR，回调再次读无新事件则看不到这次 MPR。","在回调内读 heth->MACWakeUpEvent 才能用那份保存值，回调返回后这份软件记录被置零。"],
"ETH_MACPMTCSR","PMT status",[[1201,70,75],[1204,56,60]]),
"sample":("rng","STM32F407 的 HAL_RNG_IRQHandler 遇到时钟错、种子错都会走错误回调。两次独立故障中，DR 都已有一个满足常规使用条件且 DRDY 为 1 的数。只报 CEIS 和只报 SEIS 时，这个已在 DR 里的数分别要不要作废？我只问故障本身对这个数的影响。",
["单独时钟错误本身不影响先前已经生成的合格数据，可以保留 DR 的这个数。","单独种子错误时即使 DR 有数也不能使用，可能熵不足。"],
"RNG_DR","24.3.2",[[768,32,45],[770,6,12]]),
"status":("rng","调试 STM32F407 的 HAL_RNG_IRQHandler，进函数时 CEIS=1、CECS=0。此时是时钟仍然异常还是此前发生过而现在恢复了？若只想清 CEIS，这一位该写 1 还是写 0？",
["CEIS 为 1 且 CECS 为 0 是此前曾出现时钟错误、当前已恢复。","CEIS 位写 0 清除，不能按写 1 清来处理。"],
"RNG_SR","24.4.2",[[769,121,125],[770,23,26]]),
"fifo":("nand","STM32F407 用 FSMC 的 NAND bank 2。HAL_NAND_IRQHandler 的 FIFO 空分支已经执行了清标志的宏，回调没做读写，FIFO 一直是空的。返回后再读 SR2 的 FEMPT 应该是几？如果因别的原因再进一次这个处理函数，还会走 FIFO 空回调吗？",
["FEMPT 只读，写清无效，FIFO 仍空时再读仍为 1。","另因再次进入同一处理函数时仍会命中该分支调用回调。不能推导它自己一定连续产生硬件中断。"],
"FSMC_SR2","NAND status",[[1594,5,14],[1595,17,21]]),
"edge":("nand","STM32F407 的 NAND bank 2 做驱动自检，没有外部跳变。能不能用软件把 FSMC_SR2 的 IRS、IFS 置成 1，随后手动调用 HAL_NAND_IRQHandler 命中这两个分支？仅看这两位，它们的回调总共执行几次？忽略 FIFO 和电平分支，回调不改这些位。",
["IRS 与 IFS 均支持软件写 1 置位，即使没有外部边沿也可以预置这两位。","两位都置上后显式调用该函数时，两次独立检查分别回调一次，共两次。题目未要求产生真实引脚边沿或 NVIC 请求。"],
"FSMC_SR2","NAND edge flags",[[1594,5,12],[1595,34,50]])}
TRAIN=["rx","pmt","sample","status"]
HOLD=["fifo","edge"]
def pieces(names):
    return {t for name in names for t in name.split("_") if len(t)>=3 and t.isalpha() and t.isupper()}

def train(outcomes,assignment):
    # Deduplicate per source; a previously corrected evidence deficit is a retrieval hint only.
    groups={}
    for k,case in outcomes["cases"].items():
        signature=tuple(sorted(assignment["tasks"][k]["observed"]))
        positive=case["paired"]["feedback"]=="retain"
        groups[signature]=groups.get(signature,False) or positive
    positives=[pieces(s) for s,v in groups.items() if v]
    negatives=[pieces(s) for s,v in groups.items() if not v]
    tokens=(set.intersection(*positives)-set.union(set(),*negatives)) if len(positives)>=2 and negatives else set()
    return dict(learned=sorted(tokens),risk_sources=len(positives),remaining_sources=len(negatives))

def history_gate():
    manifest=read_json(HISTORY/"checksums.json")
    for p in (HISTORY/"assignment.json",HISTORY/"results.json"):
        assert sha(p)==manifest[p.relative_to(ROOT).as_posix()]
    data=read_json(HISTORY/"results.json")
    assert data["choice"]["preferred"]=="register"
    return dict(history=sha(HISTORY/"results.json"),selector=sha(Path(legacy.__file__)),
                old=data["choice"]["preferred"],**train(data,read_json(HISTORY/"assignment.json")))

def choose(memory,defs):
    prev=legacy.touch(defs)
    hit=sorted(pieces([r["symbol"] for r in defs]) & set(memory["learned"]))
    return dict(none=False,old=prev,adaptive=prev or bool(hit),always=True,matched=hit)

def spec():
    assert not sys.flags.optimize and sha(HOME/"plan.json")== (HOME/"plan.sha256").read_text()
    obj=read_json(HOME/"plan.json")
    assert obj["runner"]==sha(Path(__file__)) and obj["feedback"]==history_gate()
    return obj

def seal():
    assert not sys.flags.optimize and sha(DATA)==VERSION
    assert not os.environ.get("ET_KERNEL_MANAGED_TRIAL") and not (HOME/"plan.json").exists()
    h=history()
    for p in trial.glob("blind/*/*/user.txt"):
        h[str(p)]=p.read_text(encoding="utf8").lower()
    save(HOME/"history.json",{k:digest(v) for k,v in h.items()})
    cases={}
    for ip,prompt in AUTHORS.items():
        # Require an actual IP token. For example, the letters in "method" are not an ETH task.
        hits=[k for k,v in h.items() if re.search(r"(?<![a-z])"+ip+r"(?![a-z])",v)]
        assert not hits,(ip,hits[:3])
        path=HAL/f"stm32f4xx_hal_{ip}.c"
        src=path.read_text(encoding="utf-8-sig")
        symbol=f"HAL_{ip.upper()}_IRQHandler"
        start,end=function_spans(src)[symbol]
        node="stm32f4."+ip
        ref=f"code:sha256:{sha(path)}#{node}/driver/{path.name}/{symbol}"
        body=digest("\n".join(src.splitlines()[start-1:end]))
        q=next(row[1] for row in JOBS.values() if row[0]==ip)
        cases[ip]=dict(uid=secrets.token_hex(4),node=node,ref=ref,file=str(path),sha=sha(path),question=q,
                      task=prompt+"\n"+path.as_posix(),span=[start,end],points=[dict(ref=ref,body_hash=body)])
    obj=dict(history_count=len(h),history_digest=sha(HOME/"history.json"),software=implementations(),
             runner=sha(Path(__file__)),cases=cases,model=MODEL,effort="medium",feedback=history_gate(),
             book=dict(sha256=VERSION,revision="RM0090 Rev 18",url=URL),questions=JOBS,initial=TRAIN,holdout=HOLD,
             controls="Two independent readers per shelf. Freeze each question and the same actual driver and macro payload. The extra independent manual record is the only treatment. Same anonymous reference for both arms. Do not show references used by B or arm to grader.",
             metric="Classify each answer point correct, contradicted or unknown. Never count missing citation as technical error. Robust correction requires both code-only readers explicitly wrong and both treated readers correct with cited manual and code, with equal non-manual delivery. Count losses, abstentions, filling gaps and grounding separately. No production changes.",
             selection="Use the locked historical candidate as shadow on all questions. On the two initial IPs, require one repeatable technical repair, no losses or new hard errors before advancing an action; if no tested improvement over old, keep old. Test blind on the reserved IP regardless, show all alternatives. Ties with always including the exact manual cannot show superiority to it.")
    save(HOME/"plan.json",obj)
    (HOME/"plan.sha256").write_text(sha(HOME/"plan.json"))
    print("frozen",len(h),obj["feedback"],sha(HOME/"plan.json"),flush=True)

def run():
    seal()
    base=HOME/"authors"
    base.mkdir()
    def launch(ip):
        d=base/ip
        d.mkdir()
        with (d/"worker.log").open("wb") as file:
            p=subprocess.run([sys.executable,"-B","-X","utf8",__file__,ip],cwd=ROOT,stdout=file,stderr=subprocess.STDOUT)
        print(ip,p.returncode,flush=True)
        return p.returncode
    t=perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=dict(zip(AUTHORS,pool.map(launch,AUTHORS)))
    save(base/"status.json",dict(codes=codes,ms=(perf_counter()-t)*1000))
    assert not any(codes.values())

if __name__=="__main__":
    if sys.argv[1:]==["--run"]:
        run()
    else:
        author.AREA=HOME
        author.verified=spec
        author.author(sys.argv[1])
