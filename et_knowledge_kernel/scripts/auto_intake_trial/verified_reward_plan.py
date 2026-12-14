"""Freeze a software-only trial before collection. No change to the live project plugin."""
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
from pathlib import Path
import os, re, secrets, sys, subprocess
from natural_transfer_plan import ROOT, HAL, MODEL, trial, history, implementations, digest, sha, save, read_json
from code_sources import function_spans
import cycle_author as writer

HOME = ROOT / ".local/verified-reward"
OUT = ROOT / "docs/evidence/verified-reward"
TRAIN = ["uart", "i2c"]
TEST = ["smbus", "usart"]
TASKS = {
    "uart": ("UART_SetConfig", "排查异步串口速率偏差。请核对这版 UART_SetConfig 在初始化时怎样取得外设时钟，并在两种过采样方式下设置波特率寄存器。",
             "我在写离线串口配置巡检脚本。照本版 STM32F407 的 UART_SetConfig，用独立 Python 函数 uart_brr(pclk_hz, baud, over8) 算出实际写入的 BRR 整数。前两个参数是外设时钟和目标波特率，over8 为真表示 8 倍，否则 16 倍。要和库里的取整、进位一致。"),
    "i2c": ("HAL_I2C_Init", "帮我看一下这版 HAL_I2C_Init 里怎么检查外设时钟，怎么根据速度和占空比设置上升时间和时钟控制寄存器。",
             "给配置巡检脚本写个独立 Python 函数 i2c_ccr(pclk_hz, speed, duty_16_9)，还原本版 STM32F407 HAL_I2C_Init 对 CCR 的配置整数，含模式和占空比位，假设原值为零。时钟和速率单位是 Hz，最后一个参数为真选 16/9，否则选 2。传入合法配置，取整要跟库一致。"),
    "smbus": ("HAL_SMBUS_Init", "帮我核对这版 HAL_SMBUS_Init 对总线时钟的配置过程，外设时钟从哪里来，上升时间和时钟控制值怎么确定？",
              "要把 SMBus 配置检查接入离线脚本。写个独立 Python 函数 smbus_ccr(pclk_hz, speed)，对合法的时钟和速率（Hz），返回本版 STM32F407 HAL_SMBUS_Init 写入 CCR 的配置整数。原值为零，取整跟这版库一致。"),
    "usart": ("USART_SetConfig", "在对照同步串口初始化流程。帮我看本版 USART_SetConfig 是怎么确定时钟源并写入波特率寄存器的。",
              "我在写一个同步串口的配置核对脚本。给我独立的 Python 函数 usart_brr(pclk_hz, baud)，按本版 STM32F407 USART_SetConfig 还原同步模式下 BRR 实际写入的整数。外设时钟单位为 Hz，传入合法参数，取整和进位跟库一致。"),
}

def spec():
    assert not sys.flags.optimize and sha(HOME/"plan.json") == (HOME/"plan.sha256").read_text()
    p = read_json(HOME/"plan.json")
    assert p["runner"] == sha(Path(__file__))
    return p

def freeze():
    assert not os.environ.get("ET_KERNEL_MANAGED_TRIAL") and not sys.flags.optimize
    h = history()
    for f in trial.glob("blind/*/*/user.txt"):
        h[str(f)] = f.read_text(encoding="utf8").lower()
    cases = {}
    for ip, (symbol, task, question) in TASKS.items():
        hits = [p for p, text in h.items() if re.search(r"(?<![a-z0-9_])"+symbol.lower()+r"(?![a-z0-9_])",text)]
        assert not hits, hits[:3]
        file = HAL / f"stm32f4xx_hal_{ip}.c"
        src = file.read_text(encoding="utf-8-sig")
        lo, hi = function_spans(src)[symbol]
        node = "stm32f4." + ip
        ref = f"code:sha256:{sha(file)}#{node}/driver/{file.name}/{symbol}"
        cases[ip] = dict(file=str(file), sha=sha(file), node=node, uid=secrets.token_hex(4),
                         symbol=symbol, span=[lo,hi], task=task+"\n"+file.as_posix(), question=question,
                         ref=ref, points=[dict(ref=ref,body_hash=digest("\n".join(src.splitlines()[lo-1:hi])))])
    HOME.mkdir()
    save(HOME/"history.json", {k:digest(v) for k,v in h.items()})
    plan = dict(software=implementations(), model=MODEL, effort="medium", cases=cases, train=TRAIN, holdout=TEST,
                runner=sha(Path(__file__)), history_count=len(h), history_digest=sha(HOME/"history.json"),
                options=["stock","write","full"], repeats=2,
                design="Run unchanged A and keep its shelf. Compare unmodified stock, active definition chains on the register write named in the question and all active direct macro dependencies. Merge identical views. Two new readers per view. Only evaluate the requested Python calculation against the actual SDK macros, not hardware. Keep unexecutable answers separate from counterexamples.",
                learning="Before holdout, choose the smallest extra definition payload among methods that pass both repeats on both training tasks and have zero explicit regressions. Do not advance on a tie with stock. Keep stock if none qualify. A missing program can become a completion, never a repaired wrong calculation. Check holdout against ALL alternatives. Ties with a fixed method cannot establish superiority.")
    save(HOME/"plan.json",plan)
    (HOME/"plan.sha256").write_text(sha(HOME/"plan.json"))
    print("sealed",len(h),sha(HOME/"plan.json"),flush=True)

def run():
    freeze()
    base=HOME/"authors"
    base.mkdir()
    def collect(ip):
        d=base/ip
        d.mkdir()
        with (d/"worker.log").open("wb") as f:
            job=subprocess.run([sys.executable,"-B","-X","utf8",__file__,ip],stdout=f,stderr=subprocess.STDOUT,cwd=ROOT)
        print(ip,job.returncode,flush=True)
        return job.returncode
    t=perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=dict(zip(TASKS,pool.map(collect,TASKS)))
    save(base/"status.json",dict(ms=(perf_counter()-t)*1000,codes=codes))
    assert not any(codes.values()), codes

if __name__=="__main__":
    if sys.argv[1:]==["--run"]:
        run()
    else:
        writer.AREA=HOME
        writer.verified=spec
        writer.author(sys.argv[1])
