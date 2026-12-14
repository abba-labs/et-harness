"""Replay on common citations of repeated, independently executable task variants."""
import sys,secrets
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from transfer_repeat import ROOT as POOL
from transfer_route import TEST,EXP,LAB,IPS,OUT,verified,simulate,locked,lock,save,sha,digest,read_json,elapsed
from transfer_failure import ROOT,HAL,MODEL,history,trial,implementations,author,function_spans
import transfer_route as route

PATH=LAB/"holdout"
IP="dfsdm"
FUNCTION="HAL_DFSDM_ChannelGetAwdValue"

def simulate_one(program,shelf,cfg):
    if program in ("original","prefix"):
        return simulate(program,shelf["task"],shelf,cfg)
    pair,mode=program.split("-")
    with patch.object(route,"EXP",EXP if pair=="pair0" else POOL/pair):
        return simulate(mode,shelf["task"],shelf,cfg)

def replay():
    t=perf_counter()
    plan=verified()
    validation=read_json(OUT/"validation.json")
    receipt=read_json(OUT/"readers.json")
    library=read_json(OUT/"repeat.json")["programs"]
    records={}
    grouped={}
    for k,g in plan["groups"].items():
        rows=[r for r in validation["fresh"] if r["case"]==k and "original" in r["equivalent"]]+[r for r in receipt if r["arm"]==k]
        assert len(rows)>=2 and all(r["supported"] and r["calls"] and not r["sent"]["first"] for r in rows)
        # Same exact test inputs/outputs, same code stock. Incidental references may vary with the background.
        grid=locked((route.SD if k in ("head","tail") else LAB)/"oracle.json")["rows"]
        tests=grid["raw"] if "raw" in grid else grid[IPS[1]]
        key=digest([tests,read_json(TEST/k/"stock.json")["current"]])
        grouped[k]=(key,rows)
    for k,g in plan["groups"].items():
        s=read_json(TEST/k/"stock.json")
        assert digest(s)==g["shelf"]
        key,rows=grouped[k]
        refs=set.intersection(*(set(r["refs"]) for group,items in grouped.values() if group==key for r in items))
        assert len(refs)==1
        ref=next(iter(refs))
        assert sum(c["source_ref"]==ref for c in s["current"]["proposals"])==1
        name=ref.rsplit("/",1)[-1]
        assert sum(c["source_ref"].endswith("/"+name) for c in s["current"]["proposals"])==1
        checks={}
        for program in ["original","prefix",*library]:
            z=simulate_one(program,s,g["cfg"])
            checks[program]=dict(z,hit=name in z["ids"])
        records[k]=dict(ref=ref,group=key,receipts={r["tag"]:r["refs"] for r in rows},checks=checks)
    def rank(program):
        z=[v["checks"][program] for v in records.values()]
        return [-sum(t["hit"] for t in z),sum(len(t["query"] or "") for t in z),library[program]["program"]]
    ranking={name:rank(name) for name in library}
    selected={side:min((n for n in library if n.endswith("-"+side)),key=rank) for side in ("feedback","control")}
    result=dict(data=records,ranking=ranking,selected=selected,ms=elapsed(t),validation=sha(OUT/"validation.json"),
                programs=sha(OUT/"repeat.json"),algorithm=sha(Path(__file__)),
                objective="Maximize first hits on the single shared citation across independently passing answers for identical test vectors and stock, then fewer query characters, then hash. Development only. Initial single-reference assumption failed because two answers cited background as well.")
    lock(PATH/"choices.json",result)
    print("choices",selected,"validation",[(k,-v[0]) for k,v in ranking.items()],flush=True)

def seal():
    PATH.mkdir(exist_ok=True)
    assert not list(PATH.iterdir())
    replay()
    h=history()
    for f in list(trial.glob("blind/*/*/user.txt"))+list((ROOT/"docs").glob("*.md")):
        h[str(f)]=f.read_text(encoding="utf8").lower()
    assert not any(IP in v for v in h.values())
    save(PATH/"history.json",{k:digest(v) for k,v in h.items()})
    f=HAL/("stm32f4xx_hal_"+IP+".c")
    text=f.read_text(encoding="utf-8-sig")
    span=function_spans(text)
    def quote(symbol):
        a,b=span[symbol]
        return "\n".join(text.splitlines()[a-1:b])
    node="stm32f4."+IP
    ref=f"code:sha256:{sha(f)}#{node}/driver/{f.name}/{FUNCTION}"
    bg=quote("HAL_DFSDM_FilterRegularStart")+"\n\n"+quote("HAL_DFSDM_FilterGetRegularValue")
    fence=chr(96)*3
    q="下面是目前 STM32F413 的 DFSDM 常规采集路径。\n"+fence+"c\n"+bg+"\n"+fence+"\n\n现在要查旁路的看门狗读数。请用独立 Python 函数 dfsdm_awd(raw) 复算这版 HAL_DFSDM_ChannelGetAwdValue 的返回值。raw 是日志里完整的 CHWDATAR 原始 uint32 快照，结果要和驱动在二补码平台上的整数值一致。"
    task="我在整理 STM32F413 的 DFSDM 采集日志。对照这版驱动，常规采样怎样启动、怎样读值？注入采样、极值、转换时间和通道的模拟看门狗读数各自从哪里来，返回时怎样处理数值？重点核对有符号数，方便后续排查负数日志。\n"+f.as_posix()
    case=dict(symbol=FUNCTION,file=str(f),sha=sha(f),node=node,ref=ref,span=span[FUNCTION],uid=secrets.token_hex(4),
          question=q,task=task,points=[dict(body_hash=digest(quote(FUNCTION)),ref=ref)])
    lock(PATH/"plan.json",dict(cases={IP:case},history=len(h),history_sha=sha(PATH/"history.json"),
         choices=sha(PATH/"choices.json"),software=implementations(),model=MODEL,effort="medium",
         description="New driver. No new rules. Actual background code + question. Original, prefix, selected with and without traces. Same packet from same stock shares 2 runs. No changes if the target was omitted."))
    print("sealed",len(h),"texts",flush=True)

def spec():
    p=locked(PATH/"plan.json")
    assert p["choices"]==sha(PATH/"choices.json")
    choices=locked(PATH/"choices.json")
    assert choices["algorithm"]==sha(Path(__file__)) and choices["programs"]==sha(OUT/"repeat.json") and choices["validation"]==sha(OUT/"validation.json")
    return p

if __name__=="__main__":
    seal()
    (PATH/"authors"/IP).mkdir(parents=True)
    author.AREA=PATH
    author.verified=spec
    author.author(IP)
    print(read_json(PATH/"authors"/IP/"done.json")["ms"])
