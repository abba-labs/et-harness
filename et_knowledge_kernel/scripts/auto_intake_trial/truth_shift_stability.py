"""Diagnostic only. Reassess every split decision pair once with byte-identical blind inputs."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import sys
import truth_shift_judge as judge
from truth_shift_followup import BASE
from truth_shift_results import audit_all
from truth_shift_run import HOME,OUT,TRIAL,save,read_json,digest,sha,model_check

D=HOME/"tie-check"
def prepare():
    data=audit_all()
    D.mkdir()
    work=[]
    ids=[]
    for key,case in data["cases"].items():
        disputed=[i for i,t in enumerate(case["pair"]["transitions"]) if set(t[:2])==set("UC")]
        if not disputed:
            continue
        source=TRIAL if (TRIAL/key).is_dir() else BASE
        (D/key/"judges").mkdir(parents=True)
        (D/key/"empty").mkdir()
        for row in case["rows"]:
            if row["manual"]:
                continue
            tag=row["tag"]
            (D/key/tag).mkdir()
            packet=read_json(source/key/"judges"/tag/"input.json")
            answer=packet.pop("answer")
            assert answer==row["answer"]
            save(D/key/tag/"result.json",dict(answer=answer))
            work.append((key,tag,packet))
            ids.append(dict(key=key,tag=tag,which=disputed))
    save(D/"chosen.json",ids)
    judge.TRIAL=D
    with ThreadPoolExecutor(max_workers=2) as pool:
        completed=list(pool.map(judge.single,work))
    assert len(completed)==len(ids)

def verify():
    ids=read_json(D/"chosen.json")
    checks=[]
    for item in ids:
        key,t=item["key"],item["tag"]
        prev=(TRIAL if (TRIAL/key).is_dir() else BASE)/key/"judges"/t
        repeat=D/key/"judges"/t
        first=read_json(prev/"done.json")
        new=read_json(repeat/"done.json")
        assert new["input"]==first["input"]==sha(prev/"input.json")==sha(repeat/"input.json")
        assert first["prompt"]==new["prompt"]==digest(judge.PROMPT)
        assert new["thread"]==model_check(repeat,None)!=first["thread"]
        assert new["score"]==sha(repeat/"score.json")
        old,after=[read_json(path/"score.json") for path in (prev,repeat)]
        verdicts=[ [y[s]["label"] for s in ["first","second"]] for y in (old,after)]
        checks.append(dict(**item,old=verdicts[0],repeat=verdicts[1],record=new,assessment=after))
    return dict(not_used_for_training=True,checks=checks,changed=sum(r["old"][i]!=r["repeat"][i] for r in checks for i in r["which"]))
if __name__=="__main__":
    if sys.argv[1:]==["--run"]:
        prepare()
        assert not (OUT/"stability.json").exists()
        save(OUT/"stability.json",verify())
    rows=verify()
    assert rows==read_json(OUT/"stability.json")
    print("Changed",rows["changed"],[(r["key"],r["old"],r["repeat"]) for r in rows["checks"]])
