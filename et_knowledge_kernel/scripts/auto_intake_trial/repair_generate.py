"""Propose a new, read-only selector. The generator gets no correct answer, no passing row or test IP."""
from repair_source import LAB,locked,lock,sha,save,read_json,Path,sys,ThreadPoolExecutor,spec
from repair_read import inputs
from unittest.mock import patch
from copy import deepcopy
import induce_program as gen
from induce_blind import js
from utility_forward import index
from induce_blind import cap
from repair_read import LIMIT
PROMPT=gen.PROMPT+"""
目标同时考察最终数值符合原驱动、提供的材料能独立复原关键取值、无关内容少。只改资料的选择，不改变题目或工程师的行为。没有参考答案，没有让你选择的算法列表。算法将在不同函数和器件上运行，不能内置训练样本的专有词或按题打补丁。输入 examples 为样本所在模块部分真实可检索的名字示例，运行时会拿到其他模块的完整索引。"""
HOME=LAB/"induction"
def sample():
    p=spec()
    assert not set(p["train"])&set(p["blind"])
    rows=locked(LAB/"discovery/report.json")
    results=[]
    for i,ip in enumerate(p["train"]):
        c,s,b,t,o=inputs(ip)
        items=sorted(k for k in t if ip in t[k]["file"] or k.startswith(ip.upper()+"_"))
        obs=[dict(id=r["tag"],given=r["sent"]["symbols"],queries=r["sent"]["queries"],status=r["status"],response=r["answer"]) for r in rows.values()
             if r["ip"]==ip and not r["ok"] and r["status"]=="insufficient" and r["sent"]["target_seen"]]
        if obs:
            results.append(dict(id="R"+str(i+1),task=c["question"],given=b,examples=items,trials=obs))
    return dict(cases=results)
def authorized():
    p=locked(HOME/"generation.json")
    assert sha(Path(__file__))==p["code"] and p["instruction"]==PROMPT
    return p
def prepare():
    traces=sample()
    if not traces["cases"]:return False
    masked=deepcopy(traces)
    for c in masked["cases"]:del c["trials"]
    files={}
    for key,data in (("feedback",traces),("no_feedback",masked)):
        d=HOME/key
        (d/"empty").mkdir(parents=True)
        save(d/"input.json",data)
        files[key]=sha(d/"input.json")
    lock(HOME/"generation.json",dict(inputs=files,instruction=PROMPT,code=sha(Path(__file__)),data=sha(LAB/"discovery/report.json"),base=sha(Path(gen.__file__))))
    return True
def run():
    if not prepare():return
    with patch.object(gen,"spec",authorized),patch.multiple(gen,HOME=HOME,PROMPT=PROMPT),ThreadPoolExecutor(max_workers=2) as pool:
        keys=list(authorized()["inputs"])
        lock(HOME/"receipt.json",dict(zip(keys,pool.map(gen.generate,keys))))
def programs():
    p=authorized()
    r=locked(HOME/"receipt.json")
    for key,v in r.items():
        d=HOME/key
        assert sha(d/"input.json")==p["inputs"][key]==v["input"]
        assert sha(d/"program.json")==v["program"] and sha(d/"host.jsonl")==v["host"]
        assert gen.model_check(d,None)==v["thread"]
    return r
def propose(key,q,body,t):
    programs()
    sys.path.insert(0,str(LAB/"v8"))
    names,cat=index(t)
    with patch.dict(js.__globals__,{"HOME":HOME}):
        values,timing=js(key,q,body,cat)
    assert all(v in names for v in values)
    return cap([names[v] for v in values],t,LIMIT)[0],timing
if __name__=="__main__":run()
