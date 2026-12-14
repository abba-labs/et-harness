"""Separate checks after the blind study. Do not alter a reader, database or sealed grade."""
from pathlib import Path
import json
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter

from demand_plan import AREA,HAL,ROOT,sha,read_json,save,digest
from demand_recovery import locate
from project_files import file_evidence_refs

OUT=ROOT/"docs/evidence/demand-recovery"
BUILD=ROOT/".local/transfer-proof"


def stress(plan):
    """Give the locator each expected name on its own, hiding only that name in memory."""
    runs=[]
    study=read_json(OUT/"results.json")
    for ip,task in plan["cases"].items():
        if task["source"]!="new":
            continue
        path=AREA/"blind"/ip
        cfg=read_json(path/"A.json")
        result=read_json(path/"A/result.json")
        sub=read_json(path/"A/submission.json")
        reads=result["file_reads"]
        spans=[r for group in file_evidence_refs(sub["evidence"],reads,{}).values() for r in group if r in result["source_citations"]]
        stock=study["cases"][ip]["arms"]["baseline"]["stock"]
        for ref in sorted(set(p["ref"] for p in task["points"])):
            assert ref in stock
            name=ref.rsplit("/",1)[-1]
            def probe(symbol,exclude=()):
                return locate(cfg,task["node"],{symbol},set(exclude),result["intake_scope"],reads,spans)
            t=perf_counter()
            hits=probe(name,set(stock)-{ref})
            ms=(perf_counter()-t)*1000
            assert not probe(name,stock) and not probe(name+"X")
            runs.append(dict(ip=ip,name=name,ms=round(ms,4),exact=hits==[ref],unrelated=list(set(hits)-{ref})))
    return runs


C=r'''
#include <stdio.h>
#include "stm32f4xx_hal_dma.h"
#include "stm32f4xx_hal_dcmi.h"

FUNCTION

int main(void) {
    HAL_DCMI_StateTypeDef states[] = {HAL_DCMI_STATE_READY,HAL_DCMI_STATE_SUSPENDED,HAL_DCMI_STATE_BUSY};
    for (unsigned n=0;n<3;++n) {
        for (unsigned busy=0;busy<2;++busy) {
            DCMI_TypeDef regs={0};
            DCMI_HandleTypeDef h={0};
            h.Instance=&regs;
            h.State=states[n];
            h.Lock=busy ? HAL_LOCKED : HAL_UNLOCKED;
            HAL_StatusTypeDef status=HAL_DCMI_Resume(&h);
            printf("%u %u %u %u %u %u\n",n,busy,(unsigned)status,(unsigned)h.State,
                   (unsigned)!!(regs.CR&DCMI_CR_CAPTURE),(unsigned)h.Lock);
            if(status!=(busy ? HAL_BUSY : HAL_OK) ||
               h.State!=((!busy && n==1) ? HAL_DCMI_STATE_BUSY : states[n]) ||
               !!(regs.CR&DCMI_CR_CAPTURE)!=(!busy && n==1) ||
               h.Lock!=(busy ? HAL_LOCKED : HAL_UNLOCKED)) return 2;
        }
    }
    return 0;
}
'''


def wsl(p):
    return "/mnt/"+p.drive[0].lower()+p.as_posix()[2:]


def execute(plan):
    source=plan["cases"]["dcmi"]
    point=source["points"][-1]
    file=Path(source["file"])
    assert file==HAL/"stm32f4xx_hal_dcmi.c" and sha(file)==source["sha"]
    start,end=point["span"]
    body="\n".join(file.read_text(encoding="utf-8-sig").splitlines()[start-1:end])
    assert digest(body)==point["body_hash"] and "HAL_DCMI_Resume" in body
    hal=HAL.parent/"Inc"
    cmsis=HAL.parents[1]/"CMSIS"
    sdk=HAL.parents[2]
    folders=[hal,cmsis/"Include",cmsis/"Device/ST/STM32F4xx/Include",sdk/"Core/Inc"]
    header=hal/"stm32f4xx_hal_def.h"
    config=sdk/"Core/Inc/stm32f4xx_hal_conf.h"
    project=sdk/"MDK-ARM/5601_FPGAVerify.uvprojx"
    assert "STM32F407IGTx" in project.read_text(encoding="utf-8-sig")
    assert "/* #define HAL_DCMI_MODULE_ENABLED */" in config.read_text(encoding="utf-8-sig")
    program=BUILD/"resume.c"
    program.write_text(C.replace("FUNCTION",body),encoding="utf8")
    results=[]
    for opt in ("-O0","-O2"):
        with TemporaryDirectory(dir=BUILD) as tmp:
            folder=Path(tmp)
            args=["wsl","-d","Ubuntu-22.04","-u","root","--exec","env","TMPDIR="+wsl(folder)]
            log=BUILD/("compile"+opt+".log")
            t=perf_counter()
            cc=args+["gcc","-std=c11",opt,"-DSTM32F407xx","-DUSE_RTOS=0","-Wno-int-to-pointer-cast"]+[
                "-I"+wsl(f) for f in folders]+[wsl(program),"-o",wsl(folder/"resume")]
            with log.open("wb") as out:
                subprocess.run(cc,stdout=out,stderr=subprocess.STDOUT,check=True)
            compiled=perf_counter()
            raw=subprocess.check_output(args+[wsl(folder/"resume")],encoding="utf8")
            elapsed=perf_counter()
            assert len(raw.strip().splitlines())==6
            results.append(dict(optimization=opt,compile_with_launch_ms=round((compiled-t)*1000,3),
                                execution_with_launch_ms=round((elapsed-compiled)*1000,3),rows=raw.splitlines(),log_sha=sha(log)))
    assert results[0]["rows"]==results[1]["rows"]
    return dict(driver=sha(file),resume=point["body_hash"],span=point["span"],test_program=sha(program),
                dependencies={f.name:sha(f) for f in (header,config,project,hal/"stm32f4xx_hal_dcmi.h",folders[2]/"stm32f407xx.h")},
                settings="Host gcc, STM32F407xx types, USE_RTOS=0, in-memory registers. DCMI module disabled in example project's config.",
                columns="initial 0=READY 1=SUSPENDED 2=BUSY, locked, return, final state, capture, final lock",runs=results)


if __name__=="__main__":
    import sys
    assert not sys.flags.optimize
    BUILD.mkdir(exist_ok=True)
    plan=read_json(AREA/"protocol.json")
    probe=dict(structural=stress(plan),execution=execute(plan))
    if "--save" in sys.argv:
        assert not (OUT/"probes.json").exists()
        save(OUT/"probes.json",probe)
    print(probe["execution"]["runs"][0]["rows"],sum(x["exact"] for x in probe["structural"]))
