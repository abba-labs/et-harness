"""Retrospective recovery of an exact published field. Never substitute a model answer, assign reward or infer causes."""
from et_signal_check import D,OUT,LOCAL,locked,lock,sha,Path,sys,read_json,verify_claim,dataset,evaluate
from time import perf_counter
from statistics import median
def align(examples):
    # To discover a single copyable field require variation and agreement. No preselected column.
    if len(set(value for _,value in examples))<2:return None
    columns=set.intersection(*({k for k,x in source.items() if x==value} for source,value in examples))
    return next(iter(columns)) if len(columns)==1 else None
def supplemental(path,packet,row):
    if not path:return None
    value=packet.get(path)
    if value not in ("PASS","FAIL","SKIP") or value!=row["status"]:return None
    if value!="SKIP" and verify_claim(row,dict(run=row["run"],case_run=row["case_run"],seal=row["seal"],status=value))!="verified":
        return None
    return dict(observation=value,origin="published_record",seal=row["seal"],credit=False)
def replay():
    raw=locked(OUT/"readers.json")
    assert raw==evaluate()
    groups=dataset()
    out={}
    for key,test in raw["rows"].items():
        examples=[]
        for tag,r in raw["rows"].items():
            if r["group"]==test["group"]:continue
            packets=read_json(D/tag/"input.json")
            for i,item in r["reported"].items():
                if item["judgement"]=="verified":
                    examples.append((packets[i],item["observed"][0]))
        packets=read_json(D/key/"input.json")
        path=align(examples)
        if path:
            assert align([(dict(src,duplicate=value),value) for src,value in examples]) is None
            renamed=[({("_alternate" if k==path else k):v for k,v in src.items()},value) for src,value in examples]
            assert align(renamed)=="_alternate"
        start=perf_counter()
        for rep in range(100):
            facts={}
            for i,item in test["reported"].items():
                if item["judgement"]!="abstained":continue
                row=groups[test["group"]][i]
                facts[i]=supplemental(path,packets[i],row)
        cost=round((perf_counter()-start)*10,5)
        for i,f in facts.items():
            if not f:continue
            row=groups[test["group"]][i]
            assert not f["credit"] and f["observation"]==row["status"]
            assert not supplemental(path,{path:"FAIL" if row["status"]!="FAIL" else "PASS"},row)
            assert not supplemental(path,{},row)
        out[key]=dict(group=test["group"],mode=test["mode"],examples=len(examples),mapping=path,facts=facts,ms_per_group=cost)
    return dict(origin=sha(OUT/"readers.json"),script=sha(Path(__file__)),results=out)
if __name__=="__main__":
    assert not sys.flags.optimize
    r=replay()
    if sys.argv[1:]!=["verify"]:lock(OUT/"supplement.json",r)
    stored=locked(OUT/"supplement.json")
    for x in [r,stored]:
        for row in x["results"].values():row.pop("ms_per_group")
    assert r==stored
    print([(v["group"],v["mode"],v["mapping"],sum(bool(k) for k in v["facts"].values())) for v in r["results"].values()])
