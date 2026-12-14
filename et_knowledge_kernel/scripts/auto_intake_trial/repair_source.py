"""Isolated contributors. New functions found by checking the previous questions and plans."""
import sys,re,secrets,subprocess
from pathlib import Path
from time import perf_counter
from concurrent.futures import ThreadPoolExecutor
from transfer_failure import ROOT,HAL,MODEL,history,trial,implementations,author,function_spans,sha,save,read_json,lock,locked,digest,elapsed
LAB=ROOT/".local/self-repair"
CASES={
 "lptim":("STM32F413xx","HAL_LPTIM_Init","帮我对照 HAL_LPTIM_Init 看看 CFGR 初始化时哪些旧位会留下。尤其软件触发与外部触发，外部计数和内部计数时，滤波和极性分别怎么处理？",
          "复查 STM32F413 低功耗定时器日志。按 HAL_LPTIM_Init 写独立 Python 函数 timer(old)，返回初始化后 CFGR 的完整 uint32。old 是任意 uint32 旧值。内部时钟 APB/低速振荡器、内部计数、软件触发、8 分频、输出低极性、周期末更新，两个采样时间和其余未指定字段都为 0，初始化成功。"),
 "spdifrx":("STM32F446xx","HAL_SPDIFRX_SetDataFormat","接收音频过程中改数据格式不一定生效。帮我核对 HAL_SPDIFRX_SetDataFormat 什么情况下保持原样，什么时候修改 CR，哪些位会一起变化？",
             "要复算 STM32F446 音频日志。按 HAL_SPDIFRX_SetDataFormat 写独立 Python 函数 audio(old)，返回调用后的完整 CR uint32。old 是任意 uint32 旧值，句柄有效，格式使用 MSB 对齐，立体声开启，前导类型和奇偶错误两项屏蔽打开，另两项屏蔽关掉。被驱动拒绝时也返回调用后的实际值。"),
 "cryp":("STM32F417xx","HAL_CRYP_SetConfig","帮我核对 HAL_CRYP_SetConfig 成功时把哪些配置写入控制寄存器，哪些仅保留在句柄，状态不允许时如何返回？",
         "对照 STM32F417 的 HAL_CRYP_SetConfig 复查配置日志。给出独立 Python 函数 config(old)，返回调用后的 CR 完整 uint32。old 是任意 uint32 旧值。就绪且未锁定，调用成功。使用 CRYP 外设、AES 的 CBC 模式、256 位密钥和 8 位数据类型。"),
 "dcmi":("STM32F407xx","HAL_DCMI_ConfigCrop","帮我从 HAL_DCMI_ConfigCrop 核对裁剪起点和窗口大小分别怎么打包到寄存器，驱动有没有做减一转换？",
         "复查 STM32F407 的图像采集裁剪日志。按 HAL_DCMI_ConfigCrop 给我独立 Python 函数 window(w,h)，返回成功写出的 CWSIZER 完整 uint32。两个参数是直接传给驱动的合法 XSize 和 YSize 整数。")}
def setup():
    h=history()
    for f in trial.glob("blind/*/*/user.txt"):
        h[str(f)]=f.read_text(encoding="utf8").lower()
    assert not LAB.exists()
    cases={}
    for ip,(chip,symbol,text,q) in CASES.items():
        hits=[k for k,v in h.items() if re.search(r"\b"+symbol.lower()+r"\b",v)]
        assert not hits,(ip,hits[:3])
        f=HAL/("stm32f4xx_hal_"+ip+".c")
        src=f.read_text(encoding="utf-8-sig")
        lo,hi=function_spans(src)[symbol]
        node="stm32f4."+ip
        ref=f"code:sha256:{sha(f)}#{node}/driver/{f.name}/{symbol}"
        cases[ip]=dict(chip=chip,symbol=symbol,node=node,file=str(f),sha=sha(f),span=[lo,hi],uid=secrets.token_hex(4),
                task=chip+"。"+text+"\n"+f.as_posix(),question=q,ref=ref,previous_substring_hits=sum(ip in v for v in h.values()),
                points=[dict(ref=ref,body_hash=digest("\n".join(src.splitlines()[lo-1:hi])))])
    LAB.mkdir()
    save(LAB/"prior.json",{k:digest(v) for k,v in h.items()})
    lock(LAB/"plan.json",dict(software=implementations(),cases=cases,model=MODEL,effort="medium",history=sha(LAB/"prior.json"),
        source=sha(Path(__file__)),train=["lptim"],blind=["cryp","spdifrx","dcmi"],
        design="New routines. Discover from the first family alone. No holdout feedback or source in synthesis. Freeze before transfer. Include a straightforward crop as a non-regression control. Reference is C software only."))
def spec():
    p=locked(LAB/"plan.json")
    assert sha(Path(__file__))==p["source"] and sha(LAB/"prior.json")==p["history"]
    return p
def main():
    setup()
    def launch(ip):
        folder=LAB/"authors"/ip
        folder.mkdir(parents=True)
        with (folder/"worker.log").open("wb") as log:
            rc=subprocess.run([sys.executable,"-B","-X","utf8",str(Path(__file__).resolve()),ip],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT).returncode
        print(ip,rc,flush=True)
        return rc
    t=perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=dict(zip(CASES,pool.map(launch,CASES)))
    lock(LAB/"authors/status.json",dict(codes=codes,ms=elapsed(t)))
    assert not any(codes.values())
if __name__=="__main__":
    if len(sys.argv)==1:main()
    else:
        author.AREA=LAB
        author.verified=spec
        author.author(sys.argv[1])
