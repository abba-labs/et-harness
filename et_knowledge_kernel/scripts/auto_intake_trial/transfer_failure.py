"""Freeze a natural transfer test. A reads actual drivers; blank B sessions only read the frozen shelf."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter
import os,sys,re,subprocess,secrets
from induce_program import ROOT,HAL,sha,digest,read_json,save,trial,history,implementations,MODEL,lock,locked,elapsed
from code_sources import function_spans
import cycle_author as author

LAB=ROOT/".local/transfer-counterexample"
OUT=ROOT/"docs/evidence/transfer-counterexample"
IPS=("fmpi2c","fmpsmbus")
PLAN=LAB/"protocol.json"

def freeze():
    assert not sys.flags.optimize and not os.environ.get("ET_KERNEL_MANAGED_TRIAL")
    h=history()
    for f in list(trial.glob("blind/*/*/user.txt"))+list((ROOT/"docs").glob("*.md")):
        h[str(f)]=f.read_text(encoding="utf8").lower()
    cases={}
    for ip in IPS:
        assert not any(ip in v for v in h.values())
        fn=ip.upper()+"_TransferConfig"
        file=HAL/f"stm32f4xx_hal_{ip}.c"
        s=file.read_text(encoding="utf-8-sig")
        lo,hi=function_spans(s)[fn]
        node="stm32f4."+ip
        ref=f"code:sha256:{sha(file)}#{node}/driver/{file.name}/{fn}"
        question=f"我要给 STM32F446 的 {ip.upper()} 驱动日志做离线核对。写一个独立 Python 函数 {ip}_cr2(old, addr, size, mode, request)，按这版 {fn} 计算赋给 CR2 的完整 uint32 值。old 是此前 CR2 的 32 位原始快照，其余参数按驱动实参的原始整数直接传入，均合法。只复算软件最后写出的数值。"
        task=f"帮我核对 STM32F446 这版 {fn} 的实现，看传输配置时怎样处理已有的 CR2、传输字节数和读写方向，便于把日志和驱动行为对上。"
        cases[ip]=dict(symbol=fn,file=str(file),sha=sha(file),node=node,ref=ref,span=[lo,hi],uid=secrets.token_hex(4),
            question=question,task=task+"\n"+file.as_posix(),points=[dict(body_hash=digest("\n".join(s.splitlines()[lo-1:hi])),ref=ref)])
    LAB.mkdir()
    save(LAB/"history.json",{k:digest(v) for k,v in h.items()})
    lock(PLAN,dict(history=len(h),history_sha=sha(LAB/"history.json"),model=MODEL,effort="medium",cases=cases,
          software=implementations(),runner=sha(Path(__file__)),items=48,cap=4000,
          contract="Two closely related drivers on the same controller; not independent architectures. Unchanged A and active versioned definitions. Calibrate on the first driver, reserve the second. Executable host oracle from exact function under corresponding SDK. Compare only software output for valid parameters. Freeze reference and split before readers.",
          design="Two fresh B sessions without old answers on each task. On the second compare the same task plus the first independently verified solution as prior example. Do not include any supposed fix or diagnosis. Separate abstention, unsupported syntax, failed vectors, passing results. Do not claim a corrected reader from rejecting a reused algorithm. No changes to live behavior."))
    print("sealed",len(h),sha(PLAN),flush=True)

def spec():
    p=locked(PLAN)
    assert not sys.flags.optimize and p["runner"]==sha(Path(__file__))
    return p

def collect(ip):
    d=LAB/"authors"/ip
    d.mkdir(parents=True)
    with (d/"worker.log").open("wb") as log:
        proc=subprocess.run([sys.executable,"-B","-X","utf8",__file__,ip],stdout=log,stderr=subprocess.STDOUT,cwd=ROOT)
    print(ip,proc.returncode,flush=True)
    return proc.returncode

if __name__=="__main__":
    if len(sys.argv)==1:
        freeze()
        t=perf_counter()
        with ThreadPoolExecutor(max_workers=2) as pool:
            codes=dict(zip(IPS,pool.map(collect,IPS)))
        lock(LAB/"authors/status.json",dict(ms=elapsed(t),codes=codes))
        assert not any(codes.values())
    else:
        author.AREA=LAB
        author.verified=spec
        author.author(sys.argv[1])
