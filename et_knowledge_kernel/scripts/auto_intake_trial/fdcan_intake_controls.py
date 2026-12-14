"""Negative controls at the public contribution entry; all writes use a disposable volume."""
from pathlib import Path
import json
import os

from fdcan_function_intake import ARCHIVE, AUTHOR, HOST, OUT, ROOT, load, prior, save, snapshot
from manual_prose_replay import replay
from project_files import read_lines


def read_event(path,start,count):
    args=dict(path=str(path),start=start,count=count)
    data=read_lines(args,{str(path)})
    return dict(type="item.completed",item=dict(type="mcp_tool_call",server="project_files",tool="read_lines",
                arguments=args,result=dict(content=[dict(type="text",text=json.dumps(data))])))


def main():
    run=OUT/("controls-"+os.environ["ET_KERNEL_MANAGED_TRIAL"])
    run.mkdir()
    cfg,_=prior.setup(run,ARCHIVE.name)
    before=load(ARCHIVE/"inventory.json")
    scratch=ROOT/".local/r"/os.environ["ET_KERNEL_MANAGED_TRIAL"]
    author=dict(cfg,resources=list(map(str,prior.SOURCES)),code_catalog=str(scratch/"code"))
    results=[]
    def exercise(label,config,question,answer,key,events):
        area=run/label
        area.mkdir()
        (area/"user.txt").write_text(question,encoding="utf8")
        save(area/"config.json",config)
        save(area/"submission.json",dict(answer=answer,evidence=[key]))
        (area/"host.jsonl").write_text("".join(json.dumps(e,ensure_ascii=False)+"\n" for e in events),encoding="utf8")
        replay(area/"config.json",area,area/"A")
        result=load(area/"A/result.json")
        writes=[r for r in HOST.read_lines(area/"A/kernel.jsonl") if r["request"]["op"]=="contribute"]
        assert not writes and result["handoff"]==[dict(key=key,status="unknown_citation")]
        assert snapshot(cfg,run)["proposals"]==before
        results.append(dict(control=label,unresolved=key,contributions=len(writes),stock_unchanged=True))

    original=load(AUTHOR/"submission.json")
    question=(AUTHOR/"user.txt").read_text(encoding="utf8")
    target=next(k for k in original["evidence"] if k.endswith("/FDCAN_EnterPowerDownMode"))
    events=HOST.read_lines(AUTHOR/"host.jsonl")
    exercise("wrong-version",author,question,original["answer"],"code:sha256:"+"0"*64+"#"+target.split("#")[1],events)
    driver=prior.SOURCES[1]
    digest,_,identity=target.removeprefix("code:sha256:").partition("#")
    owner,symbol=identity.rsplit("/",1)
    lo,hi=load(scratch/"code"/digest/(owner+".json"))["functions"][symbol]
    missing=(lo+hi)//2
    # Use the real file tool and leave exactly one unread line within the function body.
    partial=[read_event(driver,lo,missing-lo),read_event(driver,missing+1,hi-missing)]
    exercise("interior-line-unread",author,question,original["answer"],target,partial)

    directory=scratch/"ambiguous"
    directory.mkdir()
    src=directory/"variant.c"
    src.write_text("#if BOARD_A\nint read_flag(void) {return 1;}\n#else\nint read_flag(void) {return 0;}\n#endif\n",encoding="utf8")
    digest=HOST.sha(src)
    catalog=directory/"code"
    pins=HOST.register(catalog,[dict(node=prior.NODE,kind="driver",name=src.name,path=src,sha256=digest)])
    config=dict(cfg,resources=[str(src)],code_catalog=str(catalog),code_pins=pins,
                kernel=["ET_KERNEL_CODE_DIR="+catalog.relative_to(ROOT).as_posix() if a.startswith("ET_KERNEL_CODE_DIR=") else a for a in cfg["kernel"]])
    key=f"code:sha256:{digest}#{prior.NODE}/driver/{src.name}/read_flag"
    exercise("two-definitions-in-pinned-file",config,f"请分析 ET6001 FDCAN 这份驱动的实现。\n{src}",
             "read_flag 取值依赖编译分支。",key,[read_event(src,1,5)])
    save(run/"results.json",results)
    print([(r["control"],r["contributions"]) for r in results],flush=True)


if __name__=="__main__":
    main()
