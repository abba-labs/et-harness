"""Freeze a natural transfer study before starting any author or reader. Offline, no policy publication."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from citation_induction_trial import ROOT, TESTS, MODEL, sha, read_json, save
from citation_induction_db import host
from feedback_discovery import digest
from code_sources import function_spans
from project_files import task_materials

trial=ROOT/".local/transfer-natural"
HAL=Path("E:/SVN/Software/ET5601/FPGA验证/STM32_Project/5601_FPGAVerify/Drivers/STM32F4xx_HAL_Driver/Src")
RUNTIME=TESTS/"feedback-induction/runtime"
CASES={
 "dcmi":(
 "排查 STM32F4 的 DCMI 采集暂停后偶尔无法恢复。请核对下面这版驱动，解释暂停和继续的状态转换、等待超时后会留下什么，以及调用方怎样判断真的恢复了。",
 "STM32F4 DCMI 暂停超时后，我们立刻请求恢复，看到成功返回。采集就一定重新开始了吗？请说明驱动的暂停条件、超时处理和恢复动作。",
 {"Suspend":["正常取得锁后仅 BUSY 才进入暂停分支，置 SUSPENDED 并清 CR.CAPTURE。",
             "等待 CAPTURE 清零超时则记超时错误、置 READY、返回 HAL_TIMEOUT。"],
  "Resume":["只有 SUSPENDED 才改回 BUSY 并置 CAPTURE。","READY 下该分支跳过，正常走到结尾仍返回 HAL_OK，不能证明已恢复。"]}),
 "dma2d":(
 "STM32F4 的 DMA2D 总线限速看不出效果。请核对这版驱动，帮我梳理死区时长配置、打开和临时关闭分别改了什么，以及重新启用时要不要重设时长。",
 "STM32F4 DMA2D 想暂时撤掉 dead time 再恢复。设置时长会直接打开吗？关闭会清掉时长吗？三个操作各动哪个寄存器字段，按此版实现怎么判断？",
 {"ConfigDeadTime":["配置把 DeadTime 左移到 DT 位置，用 AMTCR 的 DT 掩码修改。","配置函数本身不置 EN，配置时长与开启分开。"],
  "EnableDeadTime":["使能对 AMTCR 的 EN 位置位。"],
  "DisableDeadTime":["禁用只清 AMTCR.EN，未清 DT，因此仅据该实现恢复时不必重新配置时长。"]}),
 "ltdc":(
 "在 STM32F4 的 LTDC 上切换图层帧缓冲区，准备把几次修改合到一次重载。核对下面这版驱动，比较普通换址和延迟重载换址的处理，再说明最后主动重载时的动作及返回值能说明什么。",
 "STM32F4 LTDC 先只换帧缓冲地址再统一生效，应选哪个接口？它和普通换址各做了什么？最后主动请求重载时，驱动如何处理中断和重载类型，返回成功代表显示已经更新了吗？",
 {"SetAddress_NoReload":["选择 SetAddress_NoReload，更新指定图层 FBStartAdress 并调用 LTDC_SetConfig，本函数不直接要求重载。"],
  "SetAddress":["普通换址还向 SRCR 写 LTDC_SRCR_IMR 立即重载请求。"],
  "Reload":["主动 Reload 先使能 RR 中断，再把 ReloadType 写入 SRCR。","该函数不等硬件完成就能返回 HAL_OK，不足以证明显示已经更新。"]}),
 "sai":(
 "排查 STM32F4 SAI 接收静音检测的回调没有触发。请阅读这版驱动，梳理打开检测的前提、计数器和回调怎样设置，关闭时清理了什么、保留了什么。",
 "STM32F4 SAI 接收静音检测能在复位态打开或关闭吗？打开如何编程计数和回调、中断？关闭是否把这些设置都清零？根据驱动说明。",
 {"EnableRxMuteMode":["RESET 状态下开启返回 HAL_ERROR，非 RESET 才执行配置。","先清 CR2 的 MUTECNT，再把 counter 左移到对应位置写入。","保存回调到 mutecallback，并打开 SAI_IT_MUTEDET 中断。"],
  "DisableRxMuteMode":["非 RESET 时清空回调、关闭 MUTEDET 中断但未清 MUTECNT，RESET 下返回 HAL_ERROR。"]}),
 "spdifrx":(
 "STM32F4 的 SPDIFRX 正在收音频，想动态调整接收格式和屏蔽选项。请核对这版驱动，帮我判断哪些改动会被拒绝、允许时如何写寄存器，以及失败时原配置会不会被改写。",
 "STM32F4 SPDIFRX 处在接收态，保持格式和立体声选项不变而只改屏蔽选项行不行？哪些变化会返回错误，判断依据是什么，成功时对 CR 怎么更新？",
 {"SetDataFormat":["从 CR 取值，用 SPDIFRX_STATE_RCV 掩码判断接收态，不是按句柄软件状态判断。",
                   "接收态下 DRFMT 或 RXSTEO 任一个改变就返回 HAL_ERROR，写回前退出。",
                   "格式与立体声均不变时，合法的屏蔽项单独变化可通过该检查。",
                   "先清 RXSTEO、DRFMT 和四个屏蔽字段，再合入新值写回 CR，其他位保留。"]})
}
def history():
    patterns=("user.txt","A*.txt","B*.txt","task*.txt","*prompt*.txt","question*.txt","author*.txt","reader*.txt","query-config.json","plan.json","protocol.json","*question*.json")
    paths=subprocess.check_output(["rg","--files","--hidden","--no-ignore",str(ROOT/".local"),*[item for p in patterns for item in ("-g",p)]],encoding="utf8").splitlines()
    paths=sorted(set(map(Path,paths)) | set((ROOT/"docs").rglob("*.md")))
    return {p.relative_to(ROOT).as_posix():p.read_text(encoding="utf-8-sig",errors="replace").lower() for p in paths if not p.is_relative_to(trial)}


def implementations():
    files=[Path(__file__),Path(__file__).with_name("natural_transfer_run.py"),
           *[Path(__file__).with_name(s+".py") for s in ("citation_induction","citation_induction_db",
             "citation_induction_trial","manual_prose_replay","isolated_reader","feedback_transfer_coresc")],
           *sorted((ROOT/"adapters/project").glob("*.py")),RUNTIME/"isolated.sh",
           RUNTIME/"target/debug/kernel-cli",RUNTIME/"dist/usr/lib/postgresql/14/bin/postgres"]
    return {f.relative_to(ROOT).as_posix():sha(f) for f in files}


def verify():
    protocol=read_json(trial/"protocol.json")
    assert sha(trial/"protocol.json")== (trial/"seal.sha256").read_text().strip()
    assert protocol["software"]==implementations() and sha(trial/"policy.json")==protocol["policy"]
    assert all(sha(Path(c["file"]))==c["sha"] for c in protocol["cases"].values())
    return protocol


def seal():
    assert sys.flags.optimize==0
    assert not (trial/"protocol.json").exists()
    assert not os.environ.get("ET_KERNEL_MANAGED_TRIAL") and not os.environ.get("ET_PROJECT_TRIAL_FACT_MARKS")
    data=read_json(trial/"policy.json")
    expected=read_json(ROOT/"docs/evidence/feedback-discovery/results.json")["early_policy"]
    assert digest(data)==expected and sha(trial/"policy.json")==sha(TESTS/"gap-discovery/early-policy.json")
    logs=history()
    save(trial/"history.json",{name:digest(text) for name,text in logs.items()})
    cohorts={}
    for index,(ip,(author,question,targets)) in enumerate(CASES.items()):
        hits=[name for name,text in logs.items() if ip in text]
        assert not hits, hits[:2]
        path=HAL/("stm32f4xx_hal_"+ip+".c")
        source=path.read_text(encoding="utf-8-sig")
        body=function_spans(source)
        node="stm32f4."+ip
        obligations=[]
        for key,pts in targets.items():
            symbol="HAL_"+ip.upper()+"_"+key
            lo,hi=body[symbol]
            ref="code:sha256:"+sha(path)+"#"+node+"/driver/"+path.name+"/"+symbol
            quote="\n".join(source.splitlines()[lo-1:hi])
            obligations.extend(dict(ref=ref,span=[lo,hi],body_hash=digest(quote),goal=item) for item in pts)
        assert len(obligations)==4
        task=author+"\n"+path.as_posix()
        files,_=task_materials(task,str(trial),[str(path)])
        assert str(path) in files,files
        order=["baseline","learned","learned","baseline"]
        if index%2:
            order=order[1:]+order[:1]
        cohorts[ip]=dict(node=node,file=str(path),sha=sha(path),task=task,question=question,
                         points=obligations,order=order,history_hits=hits)
    protocol=dict(cases=cohorts,software=implementations(),policy=sha(trial/"policy.json"),
                  previous_freeze=expected,programs=data["programs"],model=MODEL,effort="medium",
                  history_count=len(logs),history=sha(trial/"history.json"),author_count=1,readers_per_arm=2,
                  decision="A gain requires a new authenticated citation, both new readers answering a previously missed item, no lost baseline point or new hard error. Same stock cannot earn credit.",
                  exclusions="No content-based retries, substitutions, human edits or formal updates. Preserve every failure.",
                  scoring="Independent anonymous single-reader grading. Each point also requires that reader to cite the exact frozen source and original text. Report raw and checked totals separately.")
    save(trial/"protocol.json",protocol)
    (trial/"seal.sha256").write_text(sha(trial/"protocol.json"))
    print("sealed",sha(trial/"protocol.json"),len(logs),list(cohorts),data["programs"])


if __name__=="__main__":
    seal()
