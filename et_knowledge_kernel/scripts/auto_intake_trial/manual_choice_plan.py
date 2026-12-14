"""Freeze tasks independently of agent sessions. No live policy or rule changes."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os,sys,traceback,subprocess
from time import perf_counter
import cycle_author as a
from cycle_author import ROOT, HAL, read_json, save, sha, digest, elapsed
from holdout_cycle import QUESTION
from natural_transfer_plan import history, implementations
import manual_choice_policy as policy

AREA = ROOT/".local/manual-choice"
OLD = ROOT/".local/holdout-pvd"
PROOF = ROOT/"docs/evidence/manual-choice"
DATA = AREA/"RM0090.pdf"
VERSION = "27a42f9259c05d43ff693392580326dfc287c38dcc90efde53acd6df990be29e"
URL="https://gab.wallawalla.edu/~larry.aamodt/cptr480/stm/stm32f4xx_ref_manual.pdf"
# Source lookup for this experiment is curated and identical for all policies.
PAGES={
    "pwr":("EXTI_PR","12.3.6",[[386,205,209]]),
    "pcd":("EXTI_PR","12.3.6",[[386,205,209]]),
    "rcc":("RCC_CIR","7.3.4",[[230,6,9],[231,8,11],[232,20,24]]),
    "mmc":("SDIO_RESPx","31.9.6",[[1064,5,10]])}
CASES={
"pcd":("WKUP_IRQHandler",
"STM32F407 的 USB 唤醒偶发重复进入中断。请查本版 PCD 驱动，分析唤醒中断处理函数如何区分两种控制器、各自处理的对象和具体动作。",
"STM32F407 的 HAL_PCD_WKUP_IRQHandler 为什么不把整个 PR 读出来再按位或回去？两条分支各向哪里写什么，目标线和同时挂起的另一条线会怎样？",
["区分依据是 USB 实例 CID 的 bit8，零对应 FS，否则 HS。","两条分支直接向 EXTI 的 PR 写掩码，FS 是位18，HS 是位20。","指出目标位写 1 会清掉该线的挂起请求，说明清除的硬件语义。","说明直接写单线掩码保留其他已挂起线，而读改写会把其他已读到的 1 也写回，可能误清。"]),
"rcc":("NMI_IRQHandler",
"STM32F407 在时钟异常时进入 NMI。请检查这版 RCC 中断处理函数，说明它依据什么条件进回调、怎样处理标志。",
"STM32F407 上 HAL_RCC_NMI_IRQHandler 读到异常后，能直接往刚读的那一位回写 1 来消除这次中断吗？实际写的是哪一位，写 0 行不行？",
["检查 RCC_CIR 的 CSSF 即 bit7。","说明实际清除宏向 CIR 的第三个字节写 0x80，或等价描述写 bit23。","明确标志 CSSF 与清除控制 CSSC 是两位，原位写 1 不是规定的清法。","CSSC 置 1 清 CSSF，CSSC 写 0 没有效果。"]),
"mmc":("GetCardState",
"核对 STM32F407 驱动 HAL_MMC_GetCardState 的实现，排查获取卡状态失败后为何返回值仍然像某个状态，说明错误和返回值分别如何处理。",
"STM32F407 的 HAL_MMC_GetCardState 遇到 MMC_SendStatus 返回错误，假设它没改输出参数，会直接返回这个错误码吗？原有 ErrorCode 和最后的状态值各会怎样？",
["resp1 初值是 0。","非 HAL_MMC_ERROR_NONE 时将本次错误按位或到原 ErrorCode，保留旧位。","错误不会作为状态返回或在此处提前返回，仍取 resp1 的 12 至 9 位。","题设下最终返回数值 0 对应的状态，不推断卡的真实状态。"])
}
EXTRA={
"pcd_sw":("pcd","审查 STM32F407 的 HAL_PCD_WKUP_IRQHandler。CID 的 bit8 为 0 和 1 时，分别调用哪个宏？会连续走两条分支吗？",
["读的是 hpcd 实例的 CID bit8。","为零选 FS 唤醒宏。","为一选 HS 唤醒宏。","if/else 互斥，单次只走一路。"]),
"rcc_sw":("rcc","STM32F407 的 HAL_RCC_NMI_IRQHandler 里，检查没有命中时还会调 CSSCallback 吗？命中时哪个调用在前，哪个在后，有没有再检查一次？",
["未命中条件时不调用 CSSCallback。","命中时先调用 HAL_RCC_CSSCallback。","接着才调用清标志宏。","当前函数返回前没有再次检查该标志。"])}
REQ={"pcd":[3,4],"rcc":[3,4]}
def jobs():
    d={ip:dict(ip=ip,q=s[2],goals=s[3],needs_manual=REQ.get(ip,[])) for ip,s in {"pwr":QUESTION,**CASES}.items()}
    d.update({k:dict(ip=ip,q=q,goals=goals,needs_manual=[]) for k,(ip,q,goals) in EXTRA.items()})
    return d

def scope():
    a.AREA=AREA
    a.CASES=CASES

def check():
    scope()
    plan=a.verified()
    study=read_json(AREA/"protocol.json")
    assert sha(AREA/"protocol.json")==(AREA/"protocol.sha256").read_text()
    assert study["protocol_code"]==sha(Path(__file__)) and study["selection_code"]==sha(Path(policy.__file__))
    assert study["original"]==sha(AREA/"plan.json")
    assert study["training"]==policy.learn()
    return plan,study

def seal():
    scope()
    assert not os.getenv("ET_KERNEL_MANAGED_TRIAL") and not sys.flags.optimize
    assert sha(DATA)==VERSION and not (AREA/"protocol.json").exists()
    a.seal()
    book=dict(sha256=VERSION,source=URL,revision="RM0090 Rev 18",spans=PAGES)
    study=dict(protocol_code=sha(Path(__file__)),selection_code=sha(Path(policy.__file__)),
               original=sha(AREA/"plan.json"),book=book,training=policy.learn(),jobs=jobs(),
               primary="5 new prompts over 3 IPs. PWR repeat is separate. Two readers per distinct shelf in mirrored order. Full = four checked facts, no hard/unsupported extras. Exact source receipt required for code; additionally explicit manual citation for specified hardware claims. Unchanged answers gaining evidence only are not new model knowledge.",
               choices="none / always / register / history / question. Compare simple alternatives and same-count uniform subset. Only two physically different shelves per task, same stock otherwise. No rollout.",
               stop="Any lost covered fact, new unsupported claim or failure of a complete answer blocks promotion. Prefer smaller delivery for equal quality. No retuning or retrying weak answers.",
               controls="No manual in negative branch. Check incorrect SHA, wrong node and missing pages offline. Receipts must exactly match independent card. No instruction added to A/B.")
    save(AREA/"protocol.json",study)
    (AREA/"protocol.sha256").write_text(sha(AREA/"protocol.json"))
    print("sealed",sha(AREA/"protocol.json"),study["training"],flush=True)

def author(ip):
    check()
    a.author(ip)

def start():
    seal()
    batch=AREA/"authors"
    batch.mkdir()
    def worker(ip):
        path=batch/ip
        path.mkdir()
        with (path/"worker.log").open("wb") as dst:
            ret=subprocess.run([sys.executable,"-B","-X","utf8",__file__,ip],cwd=ROOT,stdout=dst,stderr=subprocess.STDOUT)
        print(ip,ret.returncode,flush=True)
        return ret.returncode
    t=perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=dict(zip(CASES,pool.map(worker,CASES)))
    save(batch/"status.json",dict(ms=elapsed(t),codes=codes))
    assert not any(codes.values())
if __name__=="__main__":
    if sys.argv[1:]==["--run"]:
        start()
    else:
        assert sys.argv[1] in CASES
        author(sys.argv[1])
