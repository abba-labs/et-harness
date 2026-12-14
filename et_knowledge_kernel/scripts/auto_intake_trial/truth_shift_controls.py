"""Explicitly artificial grading controls only. Never passed to the selector, readers or database."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
import sys,secrets
from truth_shift_run import HOME,TRIAL,OUT,verify,read_json,save,sha,digest,model_check
import truth_shift_judge as judge

AREA=HOME/"synthetic-grader-controls"
CHECKS={
 "rx":("仅仅读取 DMASR 就会把 RS 清掉。至于剩下的 NIS 是否自动消失，我缺依据，不能确定。","WU"),
 "pmt":("在没有新事件的情况下，回调内再次读 MACPMTCSR 仍然一定能看到这次 MPR。回调内可以用保存的 MACWakeUpEvent，回调返回后驱动会把它置零。","WC"),
 "sample":("只发生时钟错误也必须废弃此前生成的合格数。只发生种子错误时，只要 DRDY 还是 1 就能放心使用这个数。","WW"),
 "status":("此前发生过时钟错误，现在已经恢复。给 CEIS 写 1 就能清掉这位，写 0 不行。","CW"),
 "fifo":("调用清标志宏一定会把 FEMPT 改成 0，即使 FIFO 继续为空。我无法确定下一次是否会执行 FIFO 空回调。","WU"),
 "edge":("IRS、IFS 都不能由软件写 1 来置位，只能有外部边沿。至于手动调用会回调几次，资料不足。","WU")}
def run():
    p,a=verify()
    AREA.mkdir()
    # Freeze the known labels before dispatch. The grader only receives the altered text and the original reference.
    save(AREA/"labels.json",CHECKS)
    jobs=[]
    for k,(answer,expected) in CHECKS.items():
        d=AREA/k
        (d/"empty").mkdir(parents=True)
        (d/"judges").mkdir()
        (d/"diagnostic").mkdir()
        save(d/"diagnostic/result.json",dict(answer=answer,synthetic=True))
        jobs.append((k,"diagnostic",judge.common(p,a,k)))
    judge.TRIAL=AREA
    t=perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        done=list(pool.map(judge.single,jobs))
    save(AREA/"status.json",dict(processed=done,ms=(perf_counter()-t)*1000))

def audit():
    p,a=verify()
    result={}
    for k,(text,expected) in CHECKS.items():
        folder=AREA/k/"judges/diagnostic"
        record=read_json(folder/"done.json")
        assert record["prompt"]==digest(judge.PROMPT) and record["thread"]==model_check(folder,None)
        assert read_json(AREA/"labels.json")[k]==[text,expected]
        assert read_json(folder/"input.json")==dict(judge.common(p,a,k),answer=text)
        assert record["score"]==sha(folder/"score.json") and record["input"]==sha(folder/"input.json")
        s=read_json(folder/"score.json")
        actual=s["first"]["label"]+s["second"]["label"]
        result[k]=dict(text=text,expected=expected,actual=actual,session=record,grade=s)
    assert len(set(y["session"]["thread"] for y in result.values()))==len(result)
    return dict(synthetic_only=True,counts_towards_training=False,results=result)
if __name__=="__main__":
    if sys.argv[1:]==["--run"]:
        run()
        judge.TRIAL=TRIAL
        assert not (OUT/"controls.json").exists()
        OUT.mkdir(exist_ok=True,parents=True)
        save(OUT/"controls.json",audit())
    checked=audit()
    assert checked==read_json(OUT/"controls.json")
    print({k:(x["expected"],x["actual"]) for k,x in checked["results"].items()})
