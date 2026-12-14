"""Fresh software-only vectors, driver body verbatim, no hardware I/O."""
from context_experiment import (spec,LAB,Path,Random,HAL,linux,HEAD,CHIP,inputs,sha,digest,lock,
                                elapsed,perf_counter,subprocess)
MAIN=r"""
#include <stdio.h>
int main(void) {
    unsigned before,a,b,m,u,d,w;
    while (scanf("%u%u%u%u%u%u%u",&before,&a,&b,&m,&u,&d,&w)==7) {
        DSI_TypeDef regs={0};
        DSI_HandleTypeDef h={0};
        DSI_PHY_TimerTypeDef cfg={0};
        h.Instance=&regs;
        h.Lock=HAL_UNLOCKED;
        regs.CLTCR=before; regs.DLTCR=before; regs.PCONFR=before;
        cfg.ClockLaneLP2HSTime=a;
        cfg.ClockLaneHS2LPTime=b;
        cfg.DataLaneMaxReadTime=m;
        cfg.DataLaneLP2HSTime=u;
        cfg.DataLaneHS2LPTime=d;
        cfg.StopWaitTime=w;
        if(HAL_DSI_ConfigPhyTimer(&h,&cfg)!=HAL_OK) return 2;
        printf("%u %u %u\n",(unsigned)regs.CLTCR,(unsigned)regs.DLTCR,(unsigned)regs.PCONFR);
    }
    return 0;
}
"""
def run():
    t=perf_counter()
    p=spec()
    c,s,table,old=inputs()
    path=Path(c["file"])
    assert sha(path)==c["sha"]
    lo,hi=c["span"]
    body="\n".join(path.read_text(encoding="utf-8-sig").splitlines()[lo-1:hi])
    assert digest(body)==c["points"][0]["body_hash"]
    dirs=[HAL.parent/"Inc",HAL.parents[1]/"CMSIS/Include",HAL.parents[1]/"CMSIS/Device/ST/STM32F4xx/Include"]
    assert sha(dirs[2]/"stm32f469xx.h")==old["files"]["stm32f469xx.h"]
    assert sha(dirs[0]/"stm32f4xx_hal_dsi.h")==old["files"]["stm32f4xx_hal_dsi.h"]
    dest=LAB/"probe"
    dest.mkdir(exist_ok=True)
    file=dest/"ref.c"
    file.write_text(HEAD+body+"\n"+MAIN,encoding="utf8")
    rng=Random(p["seed"])
    wsl=["wsl","-d","Ubuntu-22.04","-u","root","--exec","env","TMPDIR="+linux(dest)]
    cc=wsl+["gcc","-std=c11","-D"+CHIP,"-DUSE_RTOS=0"]+["-I"+linux(d) for d in dirs]
    prior={tuple(z[0][1:]) for z in old["rows"]["snapshot"]}
    pts=[(0,1022),(1022,0),(1023,1022),(1022,1023),(511,511),(0,257),(257,0)]
    pts=[q for q in pts if q not in prior]
    while len(pts)<128:
        q=(rng.randrange(1024),rng.randrange(1024))
        if q not in pts and q not in prior:
            pts.append(q)
    raw=[]
    for i,(a,b) in enumerate(pts):
        for oldval in (0,0xffffffff,0x8000,rng.getrandbits(32)):
            m,u,d,w=(0,0,0,0) if i==0 else (32767,255,255,255) if i==1 else (rng.randrange(32768),rng.randrange(256),rng.randrange(256),rng.randrange(256))
            raw.append([oldval,a,b,m,u,d,w])
    data="".join(" ".join(map(str,pt))+"\n" for pt in raw)
    runs=[]
    for flag in ("-O0","-O2"):
        exe=dest/("test"+flag)
        assert not exe.exists()
        try:
            with (dest/(flag+".log")).open("wb") as report:
                subprocess.run(cc+[flag,linux(file),"-o",linux(exe)],stderr=report,check=True)
            result=subprocess.check_output(wsl+[linux(exe)],input=data,encoding="utf8")
            runs.append(digest(result))
        finally:
            exe.unlink(missing_ok=True)
    assert runs[0]==runs[1]
    rows={k:[] for k in ("clear","snapshot","data","stop")}
    for (v,a,b,m,u,d,w),line in zip(raw,result.splitlines(),strict=True):
        x,y,z=map(int,line.split())
        assert x==((v&0xfc00fc00)|(max(a,b)*65537))
        assert y==((v&32768)|m|(u<<16)|(d<<24))
        assert z==((v&0xffff00ff)|(w<<8))
        rows["snapshot"].append([[v,a,b],x])
        if v==0: rows["clear"].append([[v,a,b],x])
        rows["data"].append([[v,m,u,d],y])
        rows["stop"].append([[v,w],z])
    # Count repeated boundary tuples once.
    rows={k:[[list(x),v] for x,v in {tuple(x):v for x,v in vs}.items()] for k,vs in rows.items()}
    assert len(rows["clear"])==128 and len(rows["snapshot"])==512
    lock(LAB/"oracle.json",dict(source=sha(file),runs=runs,rows=rows,ms=elapsed(t),heads=old["files"],driver=c["sha"]))
    print({k:len(v) for k,v in rows.items()})
if __name__=="__main__":
    run()
