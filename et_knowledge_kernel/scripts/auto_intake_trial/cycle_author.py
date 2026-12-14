"""Freeze the jobs before any author. Only write to a disposable project test disk."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
from pathlib import Path
from time import perf_counter
import io
import secrets
import subprocess
import sys
import traceback

from natural_transfer_plan import ROOT, HAL, TESTS, trial, MODEL, history, read_json, save, digest, sha, implementations
from natural_transfer_run import database, config, trial_config, reader, events, model_check, elapsed, provenance
from citation_induction_db import host
from code_sources import function_spans

AREA=ROOT/".local/feedback-cycle"
CASES={
"usart":("DMAPause",
"排查 STM32F4 USART 暂停 DMA 后仍在接收数据。请核对本版驱动的暂停接口，说明它实际改动了什么、什么情况下能走到这一步，以及返回值能说明什么。",
"STM32F4 USART 原先 DMAT、DMAR 都已置位。调用 HAL_USART_DMAPause，正常拿到锁会返回什么，两个请求位会怎样？如果另一个调用已经持有句柄锁，又会返回什么、两个位会不会变化？",
["正常取得锁最终返回 HAL_OK。","正常路径清除 CR3 的 DMAT，DMAR 保留。","入口锁已占用时返回 HAL_BUSY。","锁已占用会在改 CR3 之前退出，DMAT 和 DMAR 都保留。"]),
"smartcard":("Receive_IT",
"STM32F4 SMARTCARD 的中断接收有时启动不了。请根据这版驱动梳理前置判断顺序、失败返回值以及成功后怎样开始接收。",
"STM32F4 HAL_SMARTCARD_Receive_IT 在 RxState 为 READY、数据指针有效、长度为 1 但句柄锁已占用时，会返回什么？接收状态和接收中断会被它改动吗？保持锁占用，改传空指针，或改成 RxState 本来就忙且指针为空，分别如何返回？",
["READY 且参数有效但锁已占用时返回 HAL_BUSY。","该次调用不更新接收状态也不启用接收中断。","READY 且空指针先返回 HAL_ERROR，不受此时锁占用影响。","RxState 非 READY 时先返回 HAL_BUSY，不进入空指针检查。"]),
"hcd":("Stop",
"核对 STM32F4 USB 主机停止接口的实现。上层希望据此判断底层停止是否成功，也担心并发。请分析这一版代码能保证什么。",
"STM32F4 HAL_HCD_Stop 调用时句柄锁已被占用，会返回什么，还会执行 USB_StopHost 吗？如果锁空闲而底层调用返回 HAL_ERROR，上层看到什么？能把这个返回值当作硬件已停的证明吗？",
["入口锁已占用时 HAL_HCD_Stop 返回 HAL_BUSY。","锁已占用不会调用 USB_StopHost。","获得锁后忽略底层返回值，即使底层返回 HAL_ERROR 也正常解锁并返回 HAL_OK。","仅凭 HAL_OK 不能证明硬件已停。"]),
"iwdg":("Refresh",
"我在评审 STM32F4 独立看门狗的喂狗逻辑。请核对此版刷新接口，说明它做的操作和返回成功的含义。",
"STM32F4 HAL_IWDG_Refresh 正常执行会返回什么，代码最终向哪个寄存器写什么值？这个函数有没有等待硬件确认？",
["函数正常走到结尾返回 HAL_OK。","刷新操作目标是看门狗实例的 KR 寄存器。","写入的键值为 0xAAAA 或其等值表示。","这段实现没有等待硬件完成或确认。"])
}


def seal():
    assert not (AREA/"plan.json").exists() and not sys.flags.optimize
    h=history()
    for f in trial.glob("blind/*/*/user.txt"):
        h[str(f)]=f.read_text(encoding="utf8").lower()
    save(AREA/"history.json",{k:digest(t) for k,t in h.items()})
    jobs={}
    for ip,(verb,a,q,goals) in CASES.items():
        hits=[k for k,s in h.items() if ip in s]
        assert not hits,(ip,hits[:3])
        path=HAL/f"stm32f4xx_hal_{ip}.c"
        name="HAL_"+ip.upper()+"_"+verb
        source=path.read_text(encoding="utf-8-sig")
        lo,hi=function_spans(source)[name]
        node="stm32f4."+ip
        ref=f"code:sha256:{sha(path)}#{node}/driver/{path.name}/{name}"
        body=digest("\n".join(source.splitlines()[lo-1:hi]))
        jobs[ip]=dict(task=a+"\n"+path.as_posix(),file=str(path),sha=sha(path),node=node,question=q,
                      uid=secrets.token_hex(4),ref=ref,points=[dict(goal=g,ref=ref,body_hash=body) for g in goals])
    plan=dict(model=MODEL,effort="medium",history_count=len(h),history_sha=sha(AREA/"history.json"),
              software=implementations(),runner=sha(Path(__file__)),cases=jobs,
              design="3 related drivers followed by 1 independent task. Real A once. Same stock, task, question, search and agent. Only supplemental source definitions differ. No content retries.",
              arms=["unchanged","all_called","fixed_return","feedback"],repeats=2,
              criteria="Match the precommitted goals, independently check source delivery/citation and execution. Score risks separately. No reward for an unchanged input or previously answered goal. Merge identical arms before reading; never count shared sessions twice. No automatic promotion.")
    save(AREA/"plan.json",plan)
    (AREA/"plan.sha256").write_text(sha(AREA/"plan.json"))
    print("sealed",len(h),list(jobs),sha(AREA/"plan.json"),flush=True)


def verified():
    plan=read_json(AREA/"plan.json")
    assert sha(AREA/"plan.json")== (AREA/"plan.sha256").read_text().strip()
    assert sha(Path(__file__))==plan["runner"] and not sys.flags.optimize
    return plan


def author(ip):
    plan=verified()
    assert implementations()==plan["software"]
    task=plan["cases"][ip]
    folder=AREA/"authors"/ip
    src=Path(task["file"])
    assert sha(src)==task["sha"]
    node=task["node"]
    with database(folder,task["uid"]) as (sql,cmd):
        cfg=trial_config(folder,sql,cmd,node,config(folder,node,[(src,"driver")]),"author")
        save(folder/"A.json",dict(cfg,resources=[str(src)]))
        (folder/"A.txt").write_text(task["task"],encoding="utf8")
        start=perf_counter()
        output=folder/"A"
        with redirect_stdout(io.StringIO()):
            assert reader(folder,"A",output)==0
        ms=elapsed(start)
        assert read_json(output/"model.json")==dict(actor="author",model=MODEL,effort="medium")
        assert (output/"user.txt").read_text(encoding="utf8")==task["task"]
        thread=model_check(output,"project_files")
        with closing(host.Kernel([*cfg["kernel"],"audit"],folder)) as kernel:
            lookup=kernel.ask("lookup",clues=task["question"])
            stock=kernel.ask("current",node=node,limit=64)
        cards=stock["proposals"]
        assert len(cards)<64 and all(not c.get("version_conflict") for c in cards)
        quotes=provenance({c["source_ref"]:c["proposal"]["quote"] for c in cards},cfg)
        save(folder/"shelf.json",dict(task=task["question"],node=node,lookup=lookup,current=stock))
        phases={r["phase"]:r["elapsed_ms"] for r in events(output,"phases.jsonl")}
        data=dict(ms=ms,thread=thread,post_ms=round(phases["finished"]-phases["agent_returned"],3),
                  submission=sha(output/"submission.json"),shelf=sha(folder/"shelf.json"),stock=quotes,
                  warnings=read_json(output/"result.json")["warnings"])
    data["release"]=read_json(folder/"release.json")
    assert data["release"]==dict(id=task["uid"],returncode=0,removed=True)
    assert sha(src)==task["sha"]
    save(folder/"done.json",data)


def run():
    seal()
    batch=AREA/"authors"
    batch.mkdir()
    start=perf_counter()
    def launch(ip):
        d=batch/ip
        d.mkdir()
        with (d/"worker.log").open("wb") as log:
            p=subprocess.run([sys.executable,"-B","-X","utf8",str(Path(__file__).resolve()),ip],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
        print(ip,p.returncode,flush=True)
        return p.returncode
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=dict(zip(CASES,pool.map(launch,CASES)))
    save(batch/"status.json",dict(ms=elapsed(start),jobs=results))
    assert not any(results.values())


if __name__=="__main__":
    if sys.argv[1:]==["--run"]:
        run()
    else:
        ip=sys.argv[1]
        assert ip in CASES
        try:
            author(ip)
        except Exception:
            (AREA/"authors"/ip/"error.txt").write_text(traceback.format_exc(),encoding="utf8")
            raise
