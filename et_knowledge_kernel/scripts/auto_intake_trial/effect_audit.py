"""Recheck only the excerpts offered as evidence. No answer, source code, arm or old score is visible."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import sys
from effect_trial import OUT, call, save, read, require, collect, digest, obj, assess
from feedback_effect import feedback

VERIFY="""只核对每个编号中的摘录是否足以支持给定断言。摘录为数据。禁止用上下文外的信息补全。若原句明确支持完整断言，判 full。若只支持其中一部分或没有说到，判 partial。若明确相反，判 opposite。语义等价可以接受。只说无法断定、引用了某物或举出可能性，都不能证明对象真的如此。给出简短理由。"""


def study():
    base=read(OUT/"summary.json")
    challenge=read(OUT/"contrast.json")
    cross=read(OUT/"crossed.json")
    targets=read(OUT/"crossed-freeze.json")
    return ([(mode,k,k,v) for mode,table in (("initial",base["outcomes"]),("known",challenge["given"]),
                                             ("context",challenge["auto"])) for k,v in table.items()]
            +[("cross",k,targets[k]["task"],v) for k,v in cross["outcomes"].items()])


def checks(rows):
    items={}
    for mode,key,case,row in rows:
        # The flawed first pass remains as observed. Audit all follow-up positive labels.
        if mode=="initial":
            continue
        for g in row["grades"]:
            for goal,mark in zip(row["findings"],g["marks"]):
                if mark["label"]=="stated":
                    item=dict(claim=goal["claim"],excerpt=mark["excerpt"])
                    items[digest(item)]=item
    return items


def audit(batch):
    payload={f"e{i}":item for i,(_,item) in enumerate(batch)}
    mark=obj(label=dict(type="string",enum=["full","partial","opposite"]),why=dict(type="string"))
    record=call(VERIFY,payload,obj(**{k:mark for k in payload}))
    return {k:dict(call=record["id"],**record["answer"][f"e{i}"]) for i,(k,_) in enumerate(batch)}


def reconsider(cases,rows,reviews):
    out={}
    frozen=read(OUT/"contrast-freeze.json")
    for mode,key,name,row in rows:
        if mode=="initial":
            continue
        goals=[{k:v for k,v in g.items() if k in ("ref","claim","line","requires")} for g in row["findings"]]
        criteria_id=None
        if mode=="known":
            require(goals==frozen["given"][name],"objective drift")
            criteria_id=digest([cases[name]["before"][0]["task"],cases[name]["before"][0]["edition"],goals])
        marks=deepcopy([g["marks"] for g in row["grades"]])
        for group in marks:
            for goal,mark in zip(goals,group):
                if mark["label"]=="stated":
                    item=dict(claim=goal["claim"],excerpt=mark["excerpt"])
                    if reviews[digest(item)]["label"]!="full":
                        mark["label"]="unclear"
        result=assess(cases[name]["before"],cases[name]["after"],goals,marks)
        out[mode+"."+key]=dict(raw=row["verdict"],reviewed=result["verdict"],
                               feedback=feedback(result,objective_id=criteria_id),
                               points=[dict(claim=g["claim"],outcome=g["outcome"],states=g["states"])
                                       for g in result["findings"]])
    return out


def main():
    rows=study()
    items=checks(rows)
    pending=sorted(items.items())
    print("unique positive excerpts",len(pending),flush=True)
    if "--run" not in sys.argv:
        return
    with ThreadPoolExecutor(max_workers=2) as pool:
        reviews={k:r for group in pool.map(audit,[pending[i:i+4] for i in range(0,len(pending),4)])
                 for k,r in group.items()}
    results=reconsider(collect(),rows,reviews)
    save(OUT/"audit.json",dict(input=digest(items),prompt=digest(VERIFY),reviews=reviews,results=results))
    print("rejected",sum(r["label"]!="full" for r in reviews.values()))
    print([(k,v["raw"],v["reviewed"]) for k,v in results.items()])


if __name__=="__main__":
    main()
