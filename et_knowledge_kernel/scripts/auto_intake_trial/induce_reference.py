"""Compile the unmodified driver function and score positive and deliberately wrong controls."""
from induce_program import HOME, HAL, locked, lock, spec, sha, digest, PLAN, elapsed
from pathlib import Path
from time import perf_counter
from cycle_features import linux
from random import Random
import subprocess

HEADERS='#include "stm32f4xx_hal_dma.h"\n#include "stm32f4xx_hal_sd.h"\n'
MAIN=r"""
#include <stdio.h>
int main(void) {
    unsigned typ, x, y;
    while (scanf("%u %u %u", &typ,&x,&y)==3) {
        SD_HandleTypeDef handle={0};
        HAL_SD_CardCSDTypeDef desc={0};
        handle.SdCard.CardType = typ ? CARD_SDHC_SDXC : CARD_SDSC;
        handle.CSD[1]=x;
        handle.CSD[2]=y;
        if (HAL_SD_GetCardCSD(&handle, &desc)!=HAL_OK) return 1;
        printf("%u %u\n",(unsigned)handle.SdCard.CardType,(unsigned)handle.SdCard.LogBlockNbr);
    }
    return 0;
}
"""
def domain():
    rand=Random(sha(PLAN))
    test=[]
    for size in [0,1,3,4,1023,1024,4095,*[rand.randrange(4096) for _ in range(50)]]:
        for mul,b in ((0,9),(3,10),(7,11),(rand.randrange(8),rand.randrange(9,12))):
            x=(rand.getrandbits(32)&~0xf03ff)|(size>>2)|(b<<16)
            y=(rand.getrandbits(32)&~0xc0038000)|((size&3)<<30)|(mul<<15)
            test.append((0,x,y,(size+1)*(1<<(mul+2))*(1<<(b-9))))
    for size in [0,1,0xffff,0x10000,0x3ffffe,0x3fffff,*[rand.randrange(1<<22) for _ in range(222)]]:
        x=(rand.getrandbits(32)&~0x3f)|(size>>16)
        y=(rand.getrandbits(16))|((size&65535)<<16)
        test.append((1,x,y,((size+1)*1024)&0xffffffff))
    assert len(test)==len(set(test))
    rand.shuffle(test)
    return test

def run():
    p=spec()
    t=perf_counter()
    case=p["cases"]["sd"]
    lo,hi=case["span"]
    src=Path(case["file"])
    assert sha(src)==case["sha"]
    body="\n".join(src.read_text(encoding="utf-8-sig").splitlines()[lo-1:hi])
    assert digest(body)==case["points"][0]["body_hash"]
    base=HOME/"probe-one"
    base.mkdir(exist_ok=True)
    (base/"probe.c").write_text(HEADERS,encoding="utf8")
    source=base/"reference.c"
    source.write_text(HEADERS+body+"\n"+MAIN,encoding="utf8")
    grid=domain()
    stream="".join(f"{typ} {x} {y}\n" for typ,x,y,_ in grid)
    dirs=[HAL.parent/"Inc",HAL.parents[1]/"CMSIS/Include",HAL.parents[1]/"CMSIS/Device/ST/STM32F4xx/Include"]
    wsl=["wsl","-d","Ubuntu-22.04","-u","root","--exec","env","TMPDIR="+linux(base)]
    cmd=wsl+["gcc","-std=c11","-DSTM32F407xx","-DUSE_RTOS=0"]+["-I"+linux(d) for d in dirs]
    runs=[]
    for flag in ["-O0","-O2"]:
        exe=base/("ref"+flag)
        assert not exe.exists()
        try:
            with (base/(flag+".log")).open("wb") as log:
                subprocess.run(cmd+[flag,linux(source),"-o",linux(exe)],stderr=log,check=True)
            t1=perf_counter()
            out=subprocess.check_output(wsl+[linux(exe)],input=stream,encoding="utf8")
            runs.append(dict(optimization=flag,digest=digest(out),ms=elapsed(t1)))
        finally:
            exe.unlink(missing_ok=True)
    assert runs[0]["digest"]==runs[1]["digest"]
    vocab={}
    rows=dict(raw=[],known=[])
    for row,line in zip(grid,out.splitlines(),strict=True):
        branch,x,y,expect=row
        code,actual=map(int,line.split())
        assert expect==actual and vocab.setdefault(branch,code)==code
        rows["raw"].append([[code,x,y],actual])
        if branch:
            rows["known"].append([[x,y],actual])
    assert len(set(vocab.values()))==2
    errors={"swap_card_type":0,"drop_upper_bits":0,"no_uint32_wrap":0,"drop_multiplier":0}
    for (c,x,y),v in rows["raw"]:
        low=((((x&1023)<<2)|(y>>30))+1)*(1<<(((y>>15)&7)+2))*((1<<((x>>16)&15))//512)&0xffffffff
        high=((((x&63)<<16)|(y>>16))+1)*1024
        assert (low if c==vocab[0] else high&0xffffffff)==v
        errors["swap_card_type"]+=v!=(high&0xffffffff if c==vocab[0] else low)
        errors["drop_upper_bits"]+=c==vocab[1] and v!=((y>>16)+1)*1024
        errors["no_uint32_wrap"]+=c==vocab[1] and v!=high
        errors["drop_multiplier"]+=c==vocab[0] and v!=(((x&1023)<<2)|(y>>30))+1
    assert all(errors.values())
    lock(HOME/"oracle.json",dict(probe=sha(source),source=sha(src),span=[lo,hi],body=digest(body),
        headers={f.name:sha(f) for f in (dirs[0]/"stm32f4xx_hal_sd.h",dirs[0]/"stm32f4xx_ll_sdmmc.h",dirs[2]/"stm32f407xx.h")},
        program=sha(Path(__file__)),runs=runs,ms=elapsed(t),negative=errors,rows=rows))
    print({k:len(v) for k,v in rows.items()},errors)

if __name__=="__main__":
    run()
