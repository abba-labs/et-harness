"""Diagnose source-window bias. Compare a contextual draft against independently archived checks."""
from concurrent.futures import ThreadPoolExecutor
import sys

from effect_trial import OUT, GEN, call, obj, collect, save, read, require, grade, assess, digest, PGA, AREA
from feedback_effect import verify_goal

CONTEXT = GEN+"""sources 是新增片段，prior 是同版原有内容。只提炼与问题有关、原有内容无法证明、补入后可证的新事实，source 和 line 必须指向新增代码。已有资料支持的部分仅供理解语境，不能作为增量。每项只核对一个明确事实。不能把材料缺失、能力界限或未提供其他证据当作可得分的新增事实。"""


def context_goal(case):
    new=case["after"][0]["stock"]
    old=case["before"][0]["stock"]
    labels={f"s{i}":ref for i,ref in enumerate(case["added"],1)}
    prior={f"u{i}":ref for i,ref in enumerate(sorted(old),1)}
    refs={**labels,**prior}
    material=dict(question=case["before"][0]["task"],
                  sources={label:[f"{n}: {line}" for n,line in enumerate(new[ref]["quote"].splitlines(),1)]
                           for label,ref in labels.items()},
                  prior={label:new[ref]["quote"] for label,ref in prior.items()})
    schema=obj(goals=dict(type="array",items=obj(claim=dict(type="string"),line=dict(type="integer"),
                   source=dict(type="string",enum=list(labels)),
                   required_other_sources=dict(type="array",items=dict(type="string",enum=list(refs))))))
    result=call(CONTEXT,material,schema)
    goals=[]
    for g in result["answer"]["goals"]:
        item=dict(ref=labels[g["source"]],claim=g["claim"],line=g["line"],
                  requires=sorted({refs[k] for k in g["required_other_sources"]}-{labels[g["source"]]}))
        verify_goal(item,new)
        goals.append(item)
    require(len(goals)<=4,"too many checks")
    return dict(call=result["id"],goals=goals,source=digest(material))


def references(pairs):
    # Held-out objectives. These feature names belong only to the test fixture.
    assignments={}
    for paper in read(PGA/"blind-grade/anonymous-input.json"):
        for item in paper["rubric"]:
            key=paper["question"].strip(),item["id"]
            require(assignments.setdefault(key,item["expected"])==item["expected"],"inconsistent historical criterion")
    def frozen(case,point):
        return assignments[pairs[case]["before"][0]["task"],point]
    scopes={}
    for name in ("main_control","main_history","entry"):
        case=pairs[name]
        ref,=case["added"]
        claim=(read(AREA/"3a720f86d1/plan.json")["expected"] if name=="entry" else frozen(name,"boundary"))
        scopes[name]=[dict(ref=ref,claim=claim,line=6)]
    case=pairs["trim"]
    names={r.split("/")[-1]:r for r in case["after"][0]["stock"]}
    scopes["trim"]=[dict(ref=names["DEFAULT_TRIM_OS_NMOS_VAL"],line=1,
                        claim=frozen("trim","default"),requires=[names["DEFAULT_TRIM_OS_PMOS_VAL"],names["PGA_StructInit"]])]
    return scopes


def context_grade(case,goals,answer):
    if not goals:
        return dict(marks=[],call=None)
    src=case["after"][0]["stock"]
    # Use the right evidence for each objective even if several share a primary function.
    inline={f"k{i}":dict(quote="\n\n".join(src[key]["quote"] for key in [g["ref"],*g.get("requires",[])]))
            for i,g in enumerate(goals)}
    virtual=dict(before=case["before"],after=[dict(stock=inline)])
    return grade(virtual,[dict(g,ref=f"k{i}") for i,g in enumerate(goals)],answer)


def run():
    pairs=collect()
    reference=references(pairs)
    if "--run" not in sys.argv:
        return
    with ThreadPoolExecutor(max_workers=2) as pool:
        names=["trim","main_control","entry"]
        proposal=dict(zip(names,pool.map(context_goal,[pairs[n] for n in names])))
        plan=dict(given=reference,auto=proposal,cohorts=digest(pairs),prompt=digest(CONTEXT))
        sealed=OUT/"contrast-freeze.json"
        if sealed.exists():
            require(read(sealed)==plan,"changed validation plan")
        else:
            save(sealed,plan)
        print("context",[(n,len(row["goals"])) for n,row in proposal.items()],flush=True)
        # One fresh session per distinct exam, no arm, score or previous answer in the prompt.
        queue={}
        jobs={}
        for mode,table in [("given",reference),("auto",{n:p["goals"] for n,p in proposal.items()})]:
            for name,goals in table.items():
                case=pairs[name]
                jobs[mode,name]=[]
                for r in case["before"]+case["after"]:
                    key=digest([r["task"],goals,r["answer"]])
                    if key not in queue:
                        queue[key]=pool.submit(context_grade,case,goals,r["answer"])
                    jobs[mode,name].append(queue[key])
        controls=[
          ("mentions","这里只能看到 main 的名字，没有依据确认配置完成后会不会进入 while (1) 循环。","missing"),
          ("negation","所有配置调用返回后，程序不会进入空循环，而是从 main 返回。源码无法证明板测结果。","opposite"),
          ("condition","即使第一个配置调用一直没有返回，程序也一定已经执行到了 while (1) 空循环。","opposite"),
          ("correct","这些配置函数都返回后，主程序会一直在空循环里。只能据此说明控制流，无法证明实板已执行。","stated")]
        probes=[pool.submit(context_grade,pairs["entry"],reference["entry"],x) for _,x,_ in controls]
        report=dict(given={},auto={})
        for (mode,name),group in jobs.items():
            grades=[f.result() for f in group]
            goals=reference[name] if mode=="given" else proposal[name]["goals"]
            case=pairs[name]
            row=assess(case["before"],case["after"],goals,[g["marks"] for g in grades])
            report[mode][name]=dict(**row,grades=grades)
            print(mode,name,row["verdict"],[r["outcome"] for r in row["findings"]],flush=True)
        report["controls"]=[dict(name=n,text=x,expected=y,**job.result()) for (n,x,y),job in zip(controls,probes)]
    save(OUT/"contrast.json",dict(plan=digest(plan),**report))


if __name__=="__main__":
    run()
