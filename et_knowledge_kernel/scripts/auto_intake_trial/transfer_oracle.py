"""Frozen cross-driver equivalence checks: target is software assignment, not physical readback."""
from pathlib import Path
from time import perf_counter
from random import Random
from itertools import product
import subprocess
from transfer_failure import LAB,HAL,IPS,spec,digest,sha,save,lock,locked,elapsed,PLAN
from revise_reference import definitions
from cycle_features import linux

INCLUDES='#include "stm32f4xx_hal_dma.h"\n#include "stm32f4xx_hal_fmpi2c.h"\n#include "stm32f4xx_hal_fmpsmbus.h"\n'
HARNESS=r"""
#include <stdio.h>
int main(void) {
  unsigned old,addr,size,mode,request;
  while(scanf("%u %u %u %u %u",&old,&addr,&size,&mode,&request)==5) {
    FMPI2C_TypeDef a={0}, b={0};
    FMPI2C_HandleTypeDef i={0}; FMPSMBUS_HandleTypeDef s={0};
    i.Instance=&a; s.Instance=&b;
    a.CR2=old; b.CR2=old;
    if (!IS_FMPSMBUS_TRANSFER_MODE(mode) || !IS_FMPSMBUS_TRANSFER_REQUEST(request)) return 2;
    int both=IS_TRANSFER_MODE(mode) && IS_TRANSFER_REQUEST(request);
    if(both) FMPI2C_TransferConfig(&i,addr,size,mode,request);
    FMPSMBUS_TransferConfig(&s,addr,size,mode,request);
    printf("%d %u %u\n",both,(unsigned)a.CR2,(unsigned)b.CR2);
  }
  return 0;
}
"""

def points():
    # Stratify valid HAL parameters. Never infer register readback or a usable bus sequence.
    cases=[]
    rng=Random(sha(PLAN))
    for mode,request in product((0,1<<24,1<<25,1<<26,(1<<26)|(1<<24),(1<<26)|(1<<25)),
                                (0,0x80002000,0x80002400,0x80004000)):
        for old in (0,1<<10,1<<26,0x7ffffff,0x1246800,0x7ffe400):
            for addr,size in [(0x40,1),(0xa0,255),(0x7e,0)]:
                cases.append([old,addr,size,mode,request])
        for _ in range(12):
            cases.append([rng.randrange(1<<27),2*rng.randrange(8,120),rng.randrange(256),mode,request])
    assert len(cases)==len(set(map(tuple,cases)))
    rng.shuffle(cases)
    return cases

def independent(ip,old,addr,size,mode,request):
    fields=0x3ff | 0x6000 | 0x3ff0000
    if request&(1<<31):
        fields |= 1<<10
    if ip==IPS[1]:
        fields |= 1<<26
    new=(addr&1023)|(size<<16)|mode|request
    if ip==IPS[0]:
        new &= 0x7fffffff
    return (old & ~fields)|new

def run():
    t=perf_counter()
    p=spec()
    base=LAB/"probe-one"
    base.mkdir(exist_ok=True)
    (base/"probe.c").write_text(INCLUDES,encoding="utf8")
    body=[]
    for ip in IPS:
        c=p["cases"][ip]
        assert sha(Path(c["file"]))==c["sha"]
        lo,hi=c["span"]
        s="\n".join(Path(c["file"]).read_text(encoding="utf-8-sig").splitlines()[lo-1:hi])
        assert digest(s)==c["points"][0]["body_hash"]
        body.append(s)
    file=base/"reference.c"
    file.write_text(INCLUDES+"\n#define assert_param(x) ((void)0)\n"+"\n".join(body)+"\n"+HARNESS,encoding="utf8")
    dirs=[HAL.parent/"Inc",HAL.parents[1]/"CMSIS/Include",HAL.parents[1]/"CMSIS/Device/ST/STM32F4xx/Include"]
    wsl=["wsl","-d","Ubuntu-22.04","-u","root","--exec","env","TMPDIR="+linux(base)]
    compiler=wsl+["gcc","-std=c11","-DSTM32F446xx","-DUSE_RTOS=0"]+["-I"+linux(d) for d in dirs]
    grid=points()
    data="".join(" ".join(map(str,x))+"\n" for x in grid)
    versions=[]
    for mode in ["-O0","-O2"]:
        exe=base/("binary"+mode)
        assert not exe.exists()
        try:
            with (base/(mode+".log")).open("wb") as log:
                subprocess.run(compiler+[mode,linux(file),"-o",linux(exe)],stderr=log,check=True)
            output=subprocess.check_output(wsl+[linux(exe)],input=data,encoding="utf8")
            versions.append(digest(output))
        finally:
            exe.unlink(missing_ok=True)
    assert versions[0]==versions[1]
    rows={ip:[] for ip in IPS}
    common=[]
    for args,line in zip(grid,output.splitlines(),strict=True):
        both,v1,v2=map(int,line.split())
        if both:
            assert v1==independent(IPS[0],*args)
            rows[IPS[0]].append([args,v1])
            common.append([args,v1,v2])
        assert v2==independent(IPS[1],*args)
        rows[IPS[1]].append([args,v2])
    # Same explicit input, only the actual driver routine differs.
    mismatch=[x for x in common if x[1]!=x[2]]
    assert 0<len(mismatch)<len(common)
    hdrs={path.name:sha(path) for path in [dirs[0]/f"stm32f4xx_hal_{ip}.h" for ip in IPS]+[dirs[2]/"stm32f446xx.h"]}
    lock(LAB/"oracle.json",dict(code=sha(Path(__file__)),source=sha(file),headers=hdrs,ms=elapsed(t),runs=versions,
          rows=rows,common=len(common),different=len(mismatch),xor=sorted(set(v1^v2 for x,v1,v2 in common))))
    print(len(common),len(mismatch),len(grid),flush=True)

def catalog():
    t=perf_counter()
    table=definitions(LAB,"STM32F446xx")
    save(LAB/"definitions/index.json",table)
    lock(LAB/"index.json",dict(ms=elapsed(t),sha=sha(LAB/"definitions/index.json"),count=len(table)))
    print("catalog",len(table),flush=True)
if __name__=="__main__":
    run()
    catalog()
