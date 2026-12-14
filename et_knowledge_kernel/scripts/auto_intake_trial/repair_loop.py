"""One bounded independent revision. Controls share the initial selector and differ in execution feedback only."""
from repair_generate import LAB,HOME,gen,patch,spec,propose,programs,sample,authorized,ThreadPoolExecutor,PROMPT
from repair_trace import gaps,trace
from repair_read import inputs,sys,Path,lock,locked,sha,digest,read_json,save,index,cap,LIMIT,js,group,run_round
from copy import deepcopy
HERE=LAB/"revision"
NOTE=PROMPT+"""
这次输入的 previous 是系统上一次自己写出的算法。replay 是该算法的实际选择结果，其中若有执行记录，omitted 表示独立运行原始 C 时执行过、交付资料里却没有的同版数值定义。这里只给训练样本的记录。请自己找缺陷，改进检索算法。在从未见过的新任务上，由你写出的程序独立选资料，运行时不会有那道新题的失败查询、执行记录或标准答案。不能将训练样本的专有名称、字段、单词翻译表或取值嵌入算法。"""
def observations():
    records=[]
    for ip in spec()["train"]:
        trace(ip)
        c,s,b,t,o=inputs(ip)
        for k in programs():
            picked,delay=propose(k,c["question"],b,t)
            records.append(dict(ip=ip,parent=k,selected=picked,omitted=gaps(ip,picked),timing=delay))
    return records
def plan():
    p=locked(HERE/"plan.json")
    assert p["code"]==sha(Path(__file__)) and p["prompt"]==NOTE and p["parent"]==sha(HOME/"receipt.json")
    return p
def revise():
    records=observations()
    HERE.mkdir()
    inputs={}
    primary=[r for r in records if r["parent"]=="feedback"]
    if any(r["omitted"] for r in primary):
        for side in ("execution","no_execution"):
            data=sample()
            data["previous"]=read_json(HOME/"feedback/program.json")
            data["replay"]=[{k:v for k,v in r.items() if k in (("selected","omitted") if side=="execution" else ("selected",))} for r in primary]
            d=HERE/side
            (d/"empty").mkdir(parents=True)
            save(d/"input.json",data)
            inputs[side]=sha(d/"input.json")
    lock(HERE/"plan.json",dict(inputs=inputs,prompt=NOTE,observations=records,code=sha(Path(__file__)),parent=sha(HOME/"receipt.json"),
        design="One revision per condition. Same parent, prompts and previous queries. Choose only by observed training coverage and a fresh reader. Freeze before transfer. Never use counts of retrieved documents as truth."))
    with patch.object(gen,"spec",plan),patch.multiple(gen,HOME=HERE,PROMPT=NOTE),ThreadPoolExecutor(max_workers=2) as pool:
        lock(HERE/"receipt.json",dict(zip(inputs,pool.map(gen.generate,inputs))))
def checked():
    p=plan()
    r=locked(HERE/"receipt.json")
    assert set(p["inputs"])==set(r)
    for key,v in r.items():
        d=HERE/key
        assert sha(d/"input.json")==p["inputs"][key]==v["input"] and sha(d/"program.json")==v["program"]
        assert sha(d/"host.jsonl")==v["host"] and gen.model_check(d,None)==v["thread"]
    return r
def select(side,q,b,t):
    if side in programs():return propose(side,q,b,t)
    assert side in checked()
    sys.path.insert(0,str(LAB/"v8"))
    names,cat=index(t)
    with patch.dict(js.__globals__,{"HOME":HERE}):
        values,timing=js(side,q,b,cat)
    assert all(v in names for v in values)
    return cap([names[v] for v in values],t,LIMIT)[0],timing
def training():
    data={}
    for ip in spec()["train"]:
        trace(ip)
        c,s,b,t,o=inputs(ip)
        g=group(ip)
        g["methods"]={}
        g["invalid"]={}
        for side in [*programs(),*checked()]:
            try:
                picked,delay=select(side,c["question"],b,t)
                assert picked==select(side,c["question"],b,t)[0]
            except Exception as e:
                g["invalid"][side]=repr(e)[:240]
                continue
            g["methods"][side]=picked
            g["ms"][side]=delay
        data[ip]=g
    rows=run_round("validation",data)
    scores={}
    for r in rows.values():
        for side in r["methods"]:
            saved=scores.setdefault(side,dict(n=0,passed=0,omitted=0,bytes=0))
            saved["n"]+=1
            saved["passed"]+=int(r["ok"])
            saved["omitted"]+=len(gaps(r["ip"],r["sent"]["symbols"]))
            saved["bytes"]+=r["sent"]["bytes"]
    good=[side for side,rec in scores.items() if rec["passed"]==rec["n"]==len(spec()["train"]) and not rec["omitted"]]
    winner=min(good,key=lambda k:scores[k]["bytes"],default=None)
    lock(HERE/"decision.json",dict(scores=scores,candidate=winner,report=sha(LAB/"validation/report.json"),transfer="research only",production_change=False))
    print(scores,winner,flush=True)
if __name__=="__main__":
    revise()
    training()
