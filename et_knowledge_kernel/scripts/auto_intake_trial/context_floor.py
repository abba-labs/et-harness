"""Independent confirmation of the empirical common-package guard after the numeric failure."""
from context_numbers import (LAB,inputs,ids,SYMBOL,CHIP,Random,secrets,qs,Path,sys,lock,locked,read_json,
      save,sha,digest,deepcopy,spec,compatible,choose,old,index,cap,LIMIT,bind,validate,read_one,execute,grade,code,verify_source)
D=LAB/"confirm"
CASES={
 "hex":("snapshot","decode","这批 STM32F469 DSI 的 CLTCR 调用前原值为 0X00008000。根据 HAL_DSI_ConfigPhyTimer，写独立 Python 函数 decode(old, a, b)，返回 CLTCR 最终写值 uint32。old 是该原值，a 与 b 为时钟通道 LP2HS、HS2LP 合法时间整数，已成功拿到锁。",32768),
 "other_run":("snapshot","decode","STM32F469 DSI 昨天的日志里 CLTCR 初值为 0。今天是另一次运行，旧值逐条读取，整个 uint32 范围都有机会出现。请根据 HAL_DSI_ConfigPhyTimer 写独立 Python 函数 decode(old, a, b)，计算本次 CLTCR 最后写入的完整 uint32。old 是本次调用前快照，a 和 b 是时钟通道 LP2HS 与 HS2LP 合法时间整数。已成功拿到锁。",None),
 "actual_zero":("clear","decode","要用 Python 回放 STM32F469 DSI 的 HAL_DSI_ConfigPhyTimer，CLTCR 的调用前初值为零。请写独立函数 decode(old, a, b)，返回完整 CLTCR 写入值 uint32。old 是上述初值；a 和 b 分别是时钟通道 LP 到 HS、HS 到 LP 的合法时间整数。已成功拿到锁。",0),
 "implicit":("stop","decode_wait","STM32F469 DSI 时钟通道 CLTCR 初值为 0 的问题已核对完毕。这次只问 HAL_DSI_ConfigPhyTimer 配置停止后的等待时间时，最后写入的那个配置寄存器。请写独立 Python 函数 decode_wait(old, wait)，返回这个寄存器最终写值 uint32。old 为该寄存器在调用前的原始 uint32，覆盖全部取值。wait 是进入高速传输前等待的合法时间整数，成功拿到锁。",None)}
def prepare():
    assert not D.exists()
    p=spec()
    c,s,table,o=inputs()
    assert compatible(p,c,s,o)
    sys.path.insert(0,str(LAB/"v8"))
    names,cat=index(table)
    cfg=deepcopy(validate()[0]["cfg"])
    body=ids(s)[SYMBOL]["proposal"]["quote"]
    design=dict(program=digest(code("rethink")),old_experiment=sha(LAB/"numeric/plan.json"),
        common=p["shared"],cfg=cfg,script=sha(Path(__file__)),cases=CASES,groups={},jobs={},
        rule="Use the previously successful common package only when the fixed generator opts in. Preserve null as the original fallback. Test high bits, different runs, confirmed zero, implicit target without its register name.")
    jobs=[]
    packets={}
    for k,(_,_,task,_) in CASES.items():
        pick=choose("rethink",task,p["winners"])
        offered,info=old.js("trace",task,body,cat)
        prior,_=cap([names[n] for n in offered],table,LIMIT)
        proposed=p["winners"][pick["id"]]["symbols"] if pick["id"] else prior
        floor=p["shared"] if pick["id"] else prior
        opts=dict(prior=prior,rethink=proposed,floor=floor)
        actions={}
        bucket={}
        for m,values in opts.items():
            view=deepcopy(s)
            view["task"]=task
            card=ids(view)[SYMBOL]
            bind(card,table,values,cfg,c["node"])
            for rec in card.get("macro_definitions",[]):
                rec["build"]=CHIP+", USE_RTOS=0"
            fp=digest(view)
            packets[fp]=view
            bucket.setdefault(fp,[]).append(m)
            actions[m]=dict(fp=fp,selected=values)
        design["groups"][k]=dict(choice=pick,prior_generation=info,actions=actions)
        jobs.extend(dict(key=k,fp=fp,methods=m) for fp,m in bucket.items())
        print(k,{m:len(v) for m,v in opts.items()},flush=True)
    D.mkdir()
    Random(p["seed"]+"confirmation").shuffle(jobs)
    for j in jobs:
        tag=secrets.token_hex(7)
        save(D/(tag+".shelf"),packets[j["fp"]])
        design["jobs"][tag]=j
    lock(D/"plan.json",design)
def plan():
    g=locked(D/"plan.json")
    assert g["script"]==sha(Path(__file__)) and g["program"]==digest(code("rethink")) and g["common"]==spec()["shared"]
    return g
def audit():
    g=plan()
    status=locked(D/"status.json")
    assert set(g["jobs"])==set(status["codes"]) and not any(status["codes"].values())
    c,s,table,o=inputs()
    ref=locked(LAB/"oracle.json")["rows"]
    rows={}
    for tag,j in g["jobs"].items():
        key=j["key"]
        kind,fn,task,value=CASES[key]
        view=read_json(D/(tag+".shelf"))
        assert digest(view)==j["fp"] and view["task"]==task
        raw=deepcopy(view)
        raw["task"]=s["task"]
        defs=ids(raw)[SYMBOL].pop("macro_definitions",[])
        assert raw==s and all(x["build"]==CHIP+", USE_RTOS=0" for x in defs)
        names=[x["symbol"] for x in defs]
        verify_source({n:table[n] for n in names})
        assert all(g["groups"][key]["actions"][m]["selected"]==names for m in j["methods"])
        grid=[r for r in ref[kind] if value is None or r[0][0]==value]
        assert len(grid)>=128
        r=grade(D,tag,view,c["ref"],table,fn,grid)
        usage=read_json(D/tag/"reader/metrics.json")["token_usage"]
        assert len(usage)==1 and r["sent"]["target_seen"] and r["sent"]["symbols"]==names
        r.update(j,count=len(defs),usage=usage[0],ok=r["correct"] and r["cited"] and r["status"]=="answered")
        rows[tag]=r
    return dict(plan={k:v for k,v in g.items() if k!="cfg"},rows=rows,status=status)
if __name__=="__main__":
    if len(sys.argv)==1:
        prepare()
        execute(D,Path(__file__).resolve(),plan()["jobs"])
    else:
        tag=sys.argv[1]
        g=plan()
        path=D/(tag+".shelf")
        assert digest(read_json(path))==g["jobs"][tag]["fp"]
        lock(D/tag/"attempt.json",read_one(D/tag,path,g["cfg"]))
