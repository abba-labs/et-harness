"""Freeze a cross-IP positive/negative contrast and verify software output with the original driver."""
import sys,secrets,subprocess
from time import perf_counter
from random import Random
from pathlib import Path
from utility_trial import HOME,ROOT,save,sha,digest,read_json,locked,lock,elapsed,MODEL
from transfer_failure import history,trial,implementations,author,HAL,function_spans
from revise_reference import definitions
from cycle_features import linux

BASE=HOME/"forward"
IP="dsi"
SYMBOL="HAL_DSI_ConfigPhyTimer"
CHIP="STM32F469xx"
QUESTIONS={
 "snapshot":"STM32F469 的 DSI 链路切换后要核对时钟通道定时。按照本版 HAL_DSI_ConfigPhyTimer，给我可以单独运行的 Python 函数 clock_timer(old, lp2hs, hs2lp)，复算最终写出的 CLTCR 完整 uint32 值。old 是调用前日志里的任意 uint32 快照，后两个参数是合法的两个时钟通道时间值，按驱动原始整数传入，已成功拿到锁。",
 "clear":"STM32F469 的 DSI 上电日志已确认 CLTCR 初值为 0。按照本版 HAL_DSI_ConfigPhyTimer，给我可以单独运行的 Python 函数 clock_timer_zero(lp2hs, hs2lp)，复算最终写出的 CLTCR 完整 uint32 值。两个参数是合法的两个时钟通道时间值，按驱动原始整数传入，已成功拿到锁。"}
NAMES={"snapshot":"clock_timer","clear":"clock_timer_zero"}

def prepare():
    h=history()
    for f in list(trial.glob("blind/*/*/user.txt"))+list((ROOT/"docs").glob("*.md")):
        h[str(f)]=f.read_text(encoding="utf8").lower()
    assert not any(IP in v for v in h.values()) and not BASE.exists()
    file=HAL/("stm32f4xx_hal_"+IP+".c")
    src=file.read_text(encoding="utf-8-sig")
    lo,hi=function_spans(src)[SYMBOL]
    node="stm32f4."+IP
    ref=f"code:sha256:{sha(file)}#{node}/driver/{file.name}/{SYMBOL}"
    task="帮我对照这版 STM32F469 的 DSI 驱动梳理一下时钟通道和数据通道的定时配置，说明两个方向的时间不一样时驱动怎样处理，便于我检查日志。\n"+file.as_posix()
    case=dict(symbol=SYMBOL,span=[lo,hi],node=node,file=str(file),sha=sha(file),task=task,question=QUESTIONS["snapshot"],
       ref=ref,points=[dict(body_hash=digest("\n".join(src.splitlines()[lo-1:hi])),ref=ref)],uid=secrets.token_hex(4))
    BASE.mkdir()
    save(BASE/"history.json",{k:digest(v) for k,v in h.items()})
    lock(BASE/"plan.json",dict(model=MODEL,effort="medium",history=len(h),history_sha=sha(BASE/"history.json"),
        software=implementations(),script=sha(Path(__file__)),cases={IP:case},tasks=QUESTIONS,
        design="Holdout, one real configuration routine. Compare independent fresh readers of unmodified A, offline evidence generated with and without verified history, and a simple reference closure. All have the same task and lookup functions. No changing generated policies after observing DSI. Reuse identical visible packages. Two readers per distinct package. Primary score by executing results only. Log support separately."))
    print("frozen",len(h),flush=True)

def spec():
    p=locked(BASE/"plan.json")
    assert sha(Path(__file__))==p["script"] and QUESTIONS==p["tasks"]
    return p

HEAD='#include "stm32f4xx_hal_dsi.h"\n'
MAIN=r"""
#include <stdio.h>
int main(void) {
    unsigned old,a,b;
    while(scanf("%u%u%u",&old,&a,&b)==3) {
        DSI_TypeDef regs={0};
        DSI_HandleTypeDef h={0};
        DSI_PHY_TimerTypeDef cfg={0};
        h.Instance=&regs;
        h.Lock=HAL_UNLOCKED;
        regs.CLTCR=old;
        cfg.ClockLaneLP2HSTime=a;
        cfg.ClockLaneHS2LPTime=b;
        if(HAL_DSI_ConfigPhyTimer(&h,&cfg)!=HAL_OK) return 2;
        printf("%u\n",(unsigned)regs.CLTCR);
    }
    return 0;
}
"""

def compile_reference():
    t=perf_counter()
    c=spec()["cases"][IP]
    src=Path(c["file"])
    assert sha(src)==c["sha"]
    lo,hi=c["span"]
    body="\n".join(src.read_text(encoding="utf-8-sig").splitlines()[lo-1:hi])
    assert digest(body)==c["points"][0]["body_hash"]
    d=BASE/"probe-one"
    d.mkdir(exist_ok=True)
    (d/"probe.c").write_text(HEAD,encoding="utf8")
    file=d/"reference.c"
    file.write_text(HEAD+body+"\n"+MAIN,encoding="utf8")
    folders=[HAL.parent/"Inc",HAL.parents[1]/"CMSIS/Include",HAL.parents[1]/"CMSIS/Device/ST/STM32F4xx/Include"]
    wsl=["wsl","-d","Ubuntu-22.04","-u","root","--exec","env","TMPDIR="+linux(d)]
    cc=wsl+["gcc","-std=c11","-D"+CHIP,"-DUSE_RTOS=0"]+["-I"+linux(p) for p in folders]
    rng=Random(sha(BASE/"plan.json"))
    points=[(x,y) for x in [0,1,255,512,1023] for y in [0,1,256,511,1023]]
    while len(points)<192:
        pair=(rng.randrange(1024),rng.randrange(1024))
        if pair not in points:
            points.append(pair)
    triples=[(old,a,b) for a,b in points for old in (0,0xffffffff,rng.getrandbits(32))]
    data="".join("%d %d %d\n"%q for q in triples)
    outputs=[]
    for mode in ("-O0","-O2"):
        exe=d/("driver"+mode)
        assert not exe.exists()
        try:
            with (d/(mode+".log")).open("wb") as log:
                subprocess.run(cc+[mode,linux(file),"-o",linux(exe)],stderr=log,check=True)
            answer=subprocess.check_output(wsl+[linux(exe)],input=data,encoding="utf8")
            outputs.append(digest(answer))
        finally:
            exe.unlink(missing_ok=True)
    assert outputs[0]==outputs[1]
    rows={"snapshot":[],"clear":[]}
    for (old,a,b),y in zip(triples,answer.splitlines(),strict=True):
        assert int(y)==((old&0xfc00fc00) | max(a,b)*65537)
        rows["snapshot"].append([[old,a,b],int(y)])
        if not old:
            rows["clear"].append([[a,b],int(y)])
    assert len(rows["clear"])==192
    t2=perf_counter()
    table=definitions(BASE,CHIP)
    save(BASE/"definitions/index.json",table)
    lock(BASE/"oracle.json",dict(rows=rows,digests=outputs,source=sha(file),index=sha(BASE/"definitions/index.json"),
         files={p.name:sha(p) for p in [folders[0]/"stm32f4xx_hal_dsi.h",folders[-1]/"stm32f469xx.h"]},
         index_ms=elapsed(t2),total_ms=elapsed(t)))
    print("oracle",len(rows["snapshot"]),len(rows["clear"]),flush=True)

def collect():
    (BASE/"authors"/IP).mkdir(parents=True)
    author.AREA=BASE
    author.verified=spec
    author.author(IP)
    print("release",read_json(BASE/"authors"/IP/"done.json")["release"])

if __name__=="__main__":
    if len(sys.argv)==1:
        prepare()
        collect()
    compile_reference()
