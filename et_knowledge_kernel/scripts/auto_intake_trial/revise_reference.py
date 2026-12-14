"""Driver-only oracle using the exact STM32F446xx build and a host-side register snapshot."""
from time import perf_counter
from pathlib import Path
from random import Random
from types import SimpleNamespace
from unittest.mock import patch
import subprocess
import cycle_features as f
from cycle_features import linux
from revise_trial import LAB,IP,HAL,PLAN,sha,spec,digest,lock,elapsed

HEAD='#include "stm32f4xx_hal_cec.h"\n'
MAIN=r"""
#include <stdio.h>
int main(void) {
    unsigned before,addr;
    while (scanf("%u%u",&before,&addr)==2) {
        CEC_TypeDef regs={0};
        CEC_HandleTypeDef ctx={0};
        ctx.gState=HAL_CEC_STATE_READY;
        ctx.RxState=HAL_CEC_STATE_READY;
        ctx.Lock=HAL_UNLOCKED;
        ctx.Instance=&regs;
        regs.CFGR=before;
        if (!IS_CEC_OWN_ADDRESS(addr)) return 2;
        if (HAL_CEC_SetDeviceAddress(&ctx,(uint16_t)addr)!=HAL_OK) return 3;
        printf("%u\n",(unsigned)regs.CFGR);
    }
    return 0;
}
"""

def definitions(folder,chip):
    cmds=[]
    def output(cmd,**kw):
        assert "-DSTM32F407xx" in cmd
        cmd=["-D"+chip if v=="-DSTM32F407xx" else v for v in cmd]
        cmds.append(cmd)
        return subprocess.check_output(cmd,**kw)
    with patch.object(f,"AREA",folder),patch.object(f,"subprocess",SimpleNamespace(check_output=output)):
        table=f.headers()
    assert len(cmds)==2
    return table

def grid():
    prng=Random(sha(PLAN))
    snapshots=[0,0xffffffff,0x80000000,0x7fff0000,0x01234567,0xfffeffff,0x8001abce,0xabcdef01]
    addresses=[1,2,8,0x101,0x4000,0x7fff]
    rows=[(before,own) for before in snapshots for own in [0,*addresses]]
    rows.extend((prng.getrandbits(32),0 if i%4==0 else prng.randint(1,32767)) for i in range(256))
    prng.shuffle(rows)
    assert len(rows)==len(set(rows))
    return rows

def main():
    t=perf_counter()
    case=spec()["cases"][IP]
    folder=LAB/"probe-one"
    folder.mkdir(exist_ok=True)
    path=Path(case["file"])
    assert sha(path)==case["sha"]
    a,b=case["span"]
    src="\n".join(path.read_text(encoding="utf-8-sig").splitlines()[a-1:b])
    assert digest(src)==case["points"][0]["body_hash"]
    (folder/"probe.c").write_text(HEAD,encoding="utf8")
    c=folder/"reference.c"
    c.write_text(HEAD+"#include <assert.h>\n#define assert_param(x) assert(x)\n"+src+"\n"+MAIN,encoding="utf8")
    dirs=[HAL.parent/"Inc",HAL.parents[1]/"CMSIS/Include",HAL.parents[1]/"CMSIS/Device/ST/STM32F4xx/Include"]
    wsl=["wsl","-d","Ubuntu-22.04","-u","root","--exec","env","TMPDIR="+linux(folder)]
    compiler=wsl+["gcc","-std=c11","-DSTM32F446xx","-DUSE_RTOS=0"]+["-I"+linux(d) for d in dirs]
    rows=grid()
    data="".join(f"{x} {y}\n" for x,y in rows)
    versions=[]
    for mode in ["-O0","-O2"]:
        exe=folder/("binary"+mode)
        assert not exe.exists()
        try:
            with (folder/(mode+".log")).open("wb") as f1:
                subprocess.run(compiler+[mode,linux(c),"-o",linux(exe)],stderr=f1,check=True)
            out=subprocess.check_output(wsl+[linux(exe)],input=data,encoding="utf8")
            versions.append(digest(out))
        finally:
            exe.unlink(missing_ok=True)
    assert versions[0]==versions[1]
    general,add=[],[]
    mutants=dict(overwrite_old=0,drop_bit31=0,clear_nothing=0,shift15=0)
    for (before,addr),v in zip(rows,map(int,out.splitlines()),strict=True):
        assert v==(before | (addr<<16) if addr else before & 0x8000ffff)
        general.append([[before,addr],v])
        if addr:
            add.append([[before,addr],v])
        mutants["overwrite_old"]+=int(v!=((before&0x8000ffff)|(addr<<16)))
        mutants["drop_bit31"]+=int(not addr and v!=(before&65535))
        mutants["clear_nothing"]+=int(not addr and v!=before)
        mutants["shift15"]+=int(bool(addr) and v!=(before|(addr<<15)))
    assert all(mutants.values())
    lock(LAB/"oracle.json",dict(code=sha(Path(__file__)),body=digest(src),harness=sha(c),flags=["STM32F446xx","USE_RTOS=0"],
         consistency=versions,headers={d.name:sha(d) for d in (dirs[0]/"stm32f4xx_hal_cec.h",dirs[2]/"stm32f446xx.h")},
         ms=elapsed(t),mutants=mutants,rows=dict(general=general,add=add)))
    print(len(general),len(add),mutants)
if __name__=="__main__":
    main()
