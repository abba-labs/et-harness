"""Frozen one-IP forward test. Only the retrieval string can change between readers."""
from pathlib import Path
from time import perf_counter
from random import Random
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import sys,subprocess,secrets
from transfer_replay import (PATH,IP,FUNCTION,spec,ROOT,HAL,MODEL,simulate_one,route,lock,locked,save,
                             read_json,sha,digest,elapsed,POOL,EXP,OUT)
from transfer_readers import model_check,discovery_readers,answer,score
from induce_audit import delivery
from cycle_features import linux

D=PATH/"authors"/IP
B=PATH/"blind"
CODE=r"""
#include <stdio.h>
int main(void) {
    DFSDM_Channel_TypeDef regs = {0};
    DFSDM_Channel_HandleTypeDef channel = {0};
    channel.Instance=&regs;
    unsigned x;
    while (scanf("%u",&x)==1) {
        regs.CHWDATAR=x;
        printf("%d\n",(int)HAL_DFSDM_ChannelGetAwdValue(&channel));
    }
    return 0;
}
"""

def oracle(c):
    t=perf_counter()
    base=PATH/"probe-one"
    base.mkdir(exist_ok=True)
    lo,hi=c["span"]
    source="\n".join(Path(c["file"]).read_text(encoding="utf-8-sig").splitlines()[lo-1:hi])
    assert digest(source)==c["points"][0]["body_hash"]
    file=base/"reference.c"
    file.write_text('#include "stm32f4xx_hal_dma.h"\n#include "stm32f4xx_hal_dfsdm.h"\n'+source+"\n"+CODE,encoding="utf8")
    dirs=[HAL.parent/"Inc",HAL.parents[1]/"CMSIS/Include",HAL.parents[1]/"CMSIS/Device/ST/STM32F4xx/Include"]
    wsl=["wsl","-d","Ubuntu-22.04","-u","root","--exec","env","TMPDIR="+linux(base)]
    compiler=wsl+["gcc","-std=c11","-DSTM32F413xx","-DUSE_RTOS=0"]+["-I"+linux(d) for d in dirs]
    rng=Random(sha(PATH/"plan.json"))
    params=[(x<<16)+y for x in (0,1,0x8000,0xffff) for y in (0,1,0x7ffe,0x7fff,0x8000,0x8001,0xfffe,0xffff)]
    params.extend(rng.randrange(1<<32) for i in range(480))
    data="".join(str(x)+"\n" for x in params)
    results=[]
    for mode in ("-O0","-O2"):
        exe=base/("binary"+mode)
        assert not exe.exists()
        try:
            with (base/(mode+".log")).open("wb") as log:
                subprocess.run(compiler+[mode,linux(file),"-o",linux(exe)],stderr=log,check=True)
            output=subprocess.check_output(wsl+[linux(exe)],input=data,encoding="utf8")
            results.append(digest(output))
        finally:
            exe.unlink(missing_ok=True)
    assert results[0]==results[1]
    rows=[[[x],int(y)] for x,y in zip(params,output.splitlines(),strict=True)]
    assert len(set(params))==512 and all(y==(x[0]+32768)%65536-32768 for x,y in rows)
    return dict(source=sha(file),runs=results,rows=rows,ms=elapsed(t),headers={p.name:sha(p) for p in
              [dirs[0]/"stm32f4xx_hal_dfsdm.h",dirs[-1]/"stm32f413xx.h"]})

def seal():
    c=spec()["cases"][IP]
    assert not B.exists() and sha(Path(c["file"]))==c["sha"]
    info=read_json(D/"done.json")
    shelf=read_json(D/"shelf.json")
    assert info["thread"]==model_check(D/"A","project_files")
    assert info["release"]==dict(id=c["uid"],removed=True,returncode=0) and not (ROOT/".local/r"/c["uid"]).exists()
    assert info["shelf"]==sha(D/"shelf.json") and info["submission"]==sha(D/"A/submission.json")
    assert shelf["task"]==c["question"] and info["stock"][c["ref"]]==c["points"][0]["body_hash"]
    a=read_json(D/"A.json")
    cfg={k:a[k] for k in ("peripherals","source","code_pins","project")}
    reference=oracle(c)
    B.mkdir()
    lock(B/"oracle.json",reference)
    programs=dict(original="original",prefix="prefix",**locked(PATH/"choices.json")["selected"])
    opts={k:simulate_one(m,shelf,cfg) for k,m in programs.items()}
    seed=secrets.token_hex(8)
    groups={}
    for name in reversed(programs):
        groups.setdefault(opts[name]["payload"],[]).append(name)
    order=list(groups.values())
    Random(seed).shuffle(order)
    jobs={secrets.token_hex(7):v for v in order+order[::-1]}
    lock(B/"jobs.json",dict(sha=sha(Path(__file__)),seed=seed,programs=programs,methods=opts,shelf=sha(D/"shelf.json"),
         jobs=jobs,cfg=cfg,oracle=sha(B/"oracle.json")))
    print("packet groups",len(order),"jobs",len(jobs),flush=True)

def run(tag):
    c=spec()["cases"][IP]
    g=locked(B/"jobs.json")
    assert sha(Path(__file__))==g["sha"] and sha(D/"shelf.json")==g["shelf"] and g["oracle"]==sha(B/"oracle.json")
    folder=B/tag
    (folder/"empty").mkdir(parents=True)
    cfg=dict(g["cfg"],workspace=str(folder/"empty"),kernel=[sys.executable,"-B",str(Path(discovery_readers.__file__).resolve()),"--serve",str(D/"shelf.json")])
    previous=route.qs.prefetch_target
    group=g["jobs"][tag]
    program=g["programs"][group[0]]
    root=EXP
    method=program
    if "-" in program:
        pair,method=program.split("-")
        root=EXP if pair=="pair0" else POOL/pair
    def choose(text,nodes,active,past):
        return route.adapt(method,text,previous(text,nodes,active,past),cfg["peripherals"])
    with patch.object(route,"EXP",root),patch.object(route.qs,"prefetch_target",choose):
        row=answer(folder,cfg,c["question"],"reader")
    box=folder/"reader"
    thread=model_check(box,"project_knowledge")
    first=read_json(box/"context.json")
    assert all(digest([first["records"],first["source_scope"],first["records_selected_by"]])==g["methods"][m]["payload"] for m in group)
    lock(folder/"completed.json",dict(thread=thread,**row))

def audit():
    g=locked(B/"jobs.json")
    assert sha(Path(__file__))==g["sha"] and sha(D/"shelf.json")==g["shelf"] and g["oracle"]==sha(B/"oracle.json")
    c=spec()["cases"][IP]
    info=read_json(D/"done.json")
    result=locked(B/"oracle.json")
    rows=[]
    for tag,group in g["jobs"].items():
        folder=B/tag/"reader"
        r=locked(B/tag/"completed.json")
        m=read_json(folder/"metrics.json")
        assert m["model"]==MODEL and m["effort"]=="medium" and not m["tool_failures"]
        assert model_check(folder,"project_knowledge")==r["thread"]
        j=read_json(folder/"result.json")
        assert j["answer"]==r["answer"] and list(j["refs"].values())==r["refs"] and r["ms"]==m["total_ms"]
        sent=delivery(folder,read_json(D/"shelf.json"),c["ref"],{})
        assert r["calls"]==sent["calls"] and all(sent["first"]==g["methods"][alias]["ids"] for alias in group)
        t=perf_counter()
        check=score(r["answer"],"dfsdm_awd",result["rows"])
        rows.append(dict(**r,tag=tag,sent=sent,methods=group,invoked=group[0],score=check,score_ms=elapsed(t),
            supported=c["ref"] in r["refs"] and sent["target_seen"] and check["label"]=="pass",
            target_first=FUNCTION in sent["first"],prefetch_ms=m["prefetch_ms"],proofs={f:sha(folder/f) for f in
            ["result.json","host.jsonl","context.json","submission.json","metrics.json","search.jsonl"] if (folder/f).is_file()}))
    threads=[info["thread"]]+[r["thread"] for r in rows]+[r["thread"] for f in ["readers","validation","repeat"] for r in
       (read_json(OUT/"readers.json") if f=="readers" else read_json(OUT/"validation.json")["fresh"] if f=="validation" else read_json(OUT/"repeat.json")["programs"].values())]
    threads.extend(m["author"]["thread"] for m in read_json(OUT/"batches.json")["metadata"].values())
    assert len(set(threads))==len(threads)==40+len(rows)
    record=dict(plan=spec(),author=info,choices=locked(PATH/"choices.json"),job={k:v for k,v in g.items() if k!="cfg"},
            status=locked(B/"status.json"),oracle=result,readers=rows,sessions=len(threads))
    save(OUT/"holdout.json",record)
    for r in rows:
        print(r["methods"],r["target_first"],r["score"]["label"],r["supported"],r["calls"],r["ms"])

if __name__=="__main__":
    if sys.argv[1:]==["audit"]:
        audit()
    elif len(sys.argv)>1:
        run(sys.argv[1])
    else:
        seal()
        def worker(tag):
            with (B/(tag+".log")).open("wb") as log:
                return subprocess.run([sys.executable,"-B","-X","utf8",__file__,tag],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT).returncode
        t=perf_counter()
        jobs=locked(B/"jobs.json")["jobs"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            codes=dict(zip(jobs,pool.map(worker,jobs)))
        lock(B/"status.json",dict(ms=elapsed(t),codes=codes))
        assert not any(codes.values())
        audit()
