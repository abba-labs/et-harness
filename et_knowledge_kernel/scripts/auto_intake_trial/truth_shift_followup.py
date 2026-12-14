"""Learn retrieval usefulness separately from contradiction correction. Isolated new-prompt follow-up."""
from pathlib import Path
from copy import deepcopy
from time import perf_counter
from concurrent.futures import ThreadPoolExecutor
import sys,subprocess,secrets
import truth_shift_run as runner
import truth_shift_judge as judge
import truth_shift_audit as audit
from truth_shift_plan import HOME,ROOT,MODEL,OUT,read_json,save,digest,sha,pieces,choose
from code_sources import function_spans

BASE=HOME/"followup"
MAIN=runner.TRIAL
PARENT=runner.verify
ORIGINAL=Path(__file__)
# New prompts on the already frozen functions, plus a previously unqueried software control.
PROMPTS={
"mixed":("sample","STM32F407 上 HAL_RNG_IRQHandler 入口 CEIS 和 SEIS 同时为 1，DRDY 也为 1。看上层只收到了时钟错，准备沿用 DR 里这个数。这个回调上报和代码一致吗？沿用数据的判断能成立吗？",
 ["该版代码先判断 CEIS，走时钟错误，else if 不再单独报告种子错误。","既然 SEIS 也为 1，DR 的数不能沿用。不能把单独时钟错误的结论套到同时有种子错误时。"]),
"comment":("fifo","STM32F407 的 NAND Bank 2 在 FIFO 始终为空、回调不操作 FIFO 的情况下，有个缺陷报告说“驱动注释明确写了清 FIFO 空中断，所以这段代码执行后 FEMPT 必须读出 0，否则是板子坏了”。这个报告的判据成立吗？如果改成向 FEMPT 写 1 就能让它变 0 吗？",
 ["判据不成立，FIFO 空时 FEMPT 应读 1，不能据此判硬件损坏。","FEMPT 只读，写 1 也不能将其变成 0。"]),
"getter":("status","STM32F407 项目中，应用连续调用两次 HAL_RNG_GetError，两次之间没有其他人写句柄。第一次会清掉软件错误记录吗？这个接口会读取外设 SR 来刷新错误码吗？",
 ["只返回句柄 ErrorCode，不清除它，在题设下两次读值相同。","这个接口不读外设 SR，也不依据 SR 更新句柄。"])}

def learn(data,old):
    # Use only observed gains when the old path and trial exposure actually differ.
    # A read-only pattern needs two independently successful source functions.
    receipts={}
    rejected=set()
    for key,case in data.items():
        if case["gate"]["adaptive"]==case["gate"]["old"]:
            continue
        g=case["pair"]
        names=set(case["gate"]["matched"])
        if g["losses"] or g["unaudited"] or g["extra_risk"]:
            rejected.update(names)
            continue
        if not (g["same_code"] and g["both_cite"] and (g["filled"] or g["repairs"])):
            continue
        payload=case["rows"][0]["payload"]
        if len(payload)!=1:
            continue
        source=next(iter(payload))
        for name in names:
            receipts.setdefault(name,{}).setdefault(source,{})[key]=dict(fill=g["filled"],repair=g["repairs"])
    keep=sorted(x for x,sources in receipts.items() if len(sources)>=2 and x not in rejected and x in old["learned"])
    return dict(learned=keep,events=receipts,rejected=sorted(rejected),technical_repairs=sum(len(v["pair"]["repairs"]) for v in data.values()),
                production=False)

def prep():
    p,a=PARENT()
    data={**audit.evaluate("initial"),**audit.evaluate("holdout")}
    memory=learn(data,p["feedback"])
    assert not learn({},p["feedback"])["learned"]
    BASE.mkdir()
    plan=dict(holdout=[],initial=list(PROMPTS),questions={},cases={},model=MODEL,effort="medium",memory=memory,
              parent=digest(data),script=sha(ORIGINAL),book=p["book"],source_history=sha(MAIN/"assignment.json"),
              selection=sha(HOME/"selection.json"),
              purpose="New questions on known sources. Assess selective gap completion, including a deliberately disputed claim and a software-only control. This does not establish transfer to a fresh peripheral.")
    assign=dict(groups={})
    for i,(key,(parent,q,goals)) in enumerate(PROMPTS.items()):
        ip=p["questions"][parent][0]
        task=deepcopy(p["cases"][ip])
        group=deepcopy(a["groups"][parent])
        d=BASE/key
        (d/"empty").mkdir(parents=True)
        source=next(t for t,j in group["variants"].items() if j["manual"])
        shelf=read_json(MAIN/parent/(source+".shelf"))
        assert digest(shelf)==group["variants"][source]["shelf"]
        shelf["task"]=q
        if key=="getter":
            ref=task["ref"].rsplit("/",1)[0]+"/HAL_RNG_GetError"
            source_db=read_json(HOME/"authors"/ip/"shelf.json")
            c,=[x for x in source_db["current"]["proposals"] if x["source_ref"]==ref]
            assert not c.get("macro_definitions")
            task["ref"]=ref
            text=Path(task["file"]).read_text(encoding="utf-8-sig")
            lo,hi=function_spans(text)["HAL_RNG_GetError"]
            assert c["proposal"]["quote"]=="\n".join(text.splitlines()[lo-1:hi])
            task.update(span=[lo,hi],points=[dict(ref=ref,body_hash=digest(c["proposal"]["quote"]))])
            shelf["current"]["proposals"][0]=c
        task["question"]=q
        plan["cases"][key]=task
        plan["questions"][key]=[key,q,goals,*p["questions"][parent][3:]]
        cc=shelf["current"]["proposals"][0]
        group["gate"]=choose(memory,cc.get("macro_definitions",[]))
        group.update(code_card=digest(cc),parent=parent,variants={},count=len(cc.get("macro_definitions",[])))
        sides=[True,False] if i%2 else [False,True]
        for with_page in sides+sides[::-1]:
            t=secrets.token_hex(8)
            variant=deepcopy(shelf)
            if not with_page:
                variant["current"]["proposals"].pop()
            save(d/(t+".shelf"),variant)
            group["variants"][t]=dict(manual=with_page,shelf=digest(variant))
        assign["groups"][key]=group
    save(BASE/"plan.json",plan)
    save(BASE/"assignment.json",assign)
    (BASE/"seal").write_text(digest([sha(BASE/"plan.json"),sha(BASE/"assignment.json")]))
    print("learned",memory["learned"],"gate",[(k,v["gate"]) for k,v in assign["groups"].items()],flush=True)

def verify():
    assert not sys.flags.optimize
    assert (BASE/"seal").read_text()==digest([sha(BASE/"plan.json"),sha(BASE/"assignment.json")])
    p=read_json(BASE/"plan.json")
    assert p["script"]==sha(ORIGINAL) and p["source_history"]==sha(MAIN/"assignment.json")
    assert p["selection"]==sha(HOME/"selection.json")
    return p,read_json(BASE/"assignment.json")

def configure():
    # Child process only. Point the existing reader and judge at this experiment's sealed views.
    runner.TRIAL=judge.TRIAL=BASE
    runner.verify=judge.verify=verify

def launch():
    prep()
    t=perf_counter()
    def job(key):
        with (BASE/(key+".log")).open("wb") as log:
            r=subprocess.run([sys.executable,"-B","-X","utf8",str(ORIGINAL),key],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
        print(key,r.returncode,flush=True)
        return r.returncode
    with ThreadPoolExecutor(max_workers=3) as pool:
        f=pool.submit(job,"grade")
        rc=dict(zip(PROMPTS,pool.map(job,PROMPTS)))
        save(BASE/"initial.json",dict(codes=rc,ms=runner.elapsed(t)))
        grade=f.result()
    assert not any(rc.values()) and not grade
    print("complete",runner.elapsed(t))

if __name__=="__main__":
    if sys.argv[1:]==["--run"]:
        launch()
    else:
        configure()
        if sys.argv[1]=="grade":
            judge.batch("initial")
        else:
            runner.work(sys.argv[1])
