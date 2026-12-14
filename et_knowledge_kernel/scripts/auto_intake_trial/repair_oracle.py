"""Reproduce driver writes, independently of the reader, with two builds on a host register image."""
from repair_source import LAB,spec,HAL,sha,digest,save,lock,locked,Path,subprocess,sys,perf_counter,elapsed
from cycle_features import linux
from revise_reference import definitions
from random import Random

HEAD='#include "stm32f4xx_hal_dma.h"\n#include "stm32f4xx_hal_%s.h"\n#include <stdio.h>\n#ifndef assert_param\n#define assert_param(x) ((void)0)\n#endif\n'
PRE={"lptim":"void HAL_LPTIM_MspInit(LPTIM_HandleTypeDef *unused) {}"}
PROBE={
 "lptim":"""LPTIM_TypeDef regs={0}; LPTIM_HandleTypeDef h={0}; h.Instance=&regs;
    regs.CFGR=x; h.Init.Clock.Source=LPTIM_CLOCKSOURCE_APBCLOCK_LPOSC;
    h.Init.CounterSource=LPTIM_COUNTERSOURCE_INTERNAL; h.Init.Trigger.Source=LPTIM_TRIGSOURCE_SOFTWARE;
    h.Init.Clock.Prescaler=LPTIM_PRESCALER_DIV8; h.Init.OutputPolarity=LPTIM_OUTPUTPOLARITY_LOW;
    h.Init.UpdateMode=LPTIM_UPDATE_ENDOFPERIOD;
    if(HAL_LPTIM_Init(&h)!=HAL_OK) return 7;
    result=regs.CFGR;""",
 "cryp":"""CRYP_TypeDef regs={0}; CRYP_HandleTypeDef h={0}; CRYP_ConfigTypeDef p={0}; h.Instance=&regs;
    regs.CR=x; h.State=HAL_CRYP_STATE_READY; h.Lock=HAL_UNLOCKED;
    p.Algorithm=CRYP_AES_CBC; p.KeySize=CRYP_KEYSIZE_256B; p.DataType=CRYP_DATATYPE_8B;
    if(HAL_CRYP_SetConfig(&h,&p)!=HAL_OK) return 8;
    result=regs.CR;""",
 "spdifrx":"""SPDIFRX_TypeDef regs={0}; SPDIFRX_HandleTypeDef h={0}; SPDIFRX_SetDataFormatTypeDef p={0}; h.Instance=&regs;
    regs.CR=x; p.DataFormat=SPDIFRX_DATAFORMAT_MSB; p.StereoMode=SPDIFRX_STEREOMODE_ENABLE;
    p.PreambleTypeMask=SPDIFRX_PREAMBLETYPEMASK_ON; p.ParityErrorMask=SPDIFRX_PARITYERRORMASK_ON;
    HAL_StatusTypeDef s=HAL_SPDIFRX_SetDataFormat(&h,p);
    if(s!=HAL_OK && (s!=HAL_ERROR || regs.CR!=x)) return 9;
    result=regs.CR;""",
 "dcmi":"""DCMI_TypeDef regs={0}; DCMI_HandleTypeDef h={0}; h.Instance=&regs; h.Lock=HAL_UNLOCKED;
    if(HAL_DCMI_ConfigCrop(&h,0,0,x,y)!=HAL_OK) return 10;
    result=regs.CWSIZER;"""}
MAIN="""
int main(void){
    _Static_assert(sizeof(unsigned)==4, "32 bit inputs");
    unsigned x,y,result;
    while(scanf("%%u%%u",&x,&y)==2) {
        %s
        printf("%%u\\n",result);
    }
    return 0;
}
"""
def vectors(ip,seed):
    rng=Random(seed)
    if ip=="dcmi":
        samples={(a,b) for a in [1,2,3,255,1023,2047,4095] for b in [1,3,31,511,1023,2047]}
        while len(samples)<384:samples.add((rng.randrange(1,4096),rng.randrange(1,2048)))
    else:
        samples={(n,0) for n in [0,0xffffffff,0xaaaaaaaa,0x55555555,*range(256),*(1<<i for i in range(32)),*(0xffffffff^(1<<i) for i in range(32))]}
        while len(samples)<640:samples.add((rng.getrandbits(32),0))
    return sorted(samples)
def compile_ref(ip,case):
    start=perf_counter()
    src=Path(case["file"])
    lo,hi=case["span"]
    body="\n".join(src.read_text(encoding="utf-8-sig").splitlines()[lo-1:hi])
    assert sha(src)==case["sha"] and digest(body)==case["points"][0]["body_hash"]
    base=LAB/"checks"/ip
    d=base/"probe-one"
    d.mkdir(parents=True,exist_ok=True)
    assert not (base/"oracle.json").exists()
    (d/"probe.c").write_text(HEAD%ip,encoding="utf8")
    file=d/"reference.c"
    pre=PRE.get(ip,"")
    if ip=="cryp":
        pre,=[x for x in src.read_text(encoding="utf-8-sig").splitlines() if x.startswith("#define") and "CRYP_PHASE_READY" in x]
    file.write_text(HEAD%ip+pre+"\n"+body+"\n"+MAIN%PROBE[ip],encoding="utf8")
    folders=[HAL.parent/"Inc",HAL.parents[1]/"CMSIS/Include",HAL.parents[1]/"CMSIS/Device/ST/STM32F4xx/Include"]
    wsl=["wsl","-d","Ubuntu-22.04","-u","root","--exec","env","TMPDIR="+linux(d)]
    cc=wsl+["gcc","-std=c11","-D"+case["chip"],"-DUSE_RTOS=0"]+["-I"+linux(p) for p in folders]
    values=vectors(ip,sha(LAB/"plan.json")+ip)
    data="".join("%d %d\n"%v for v in values)
    digests=[]
    for mode in ("-O0","-O2"):
        exe=d/("driver"+mode)
        assert not exe.exists()
        try:
            with (d/(mode+".log")).open("wb") as log:
                subprocess.run(cc+[mode,linux(file),"-o",linux(exe)],stderr=log,check=True)
            ans=subprocess.check_output(wsl+[linux(exe)],input=data,encoding="utf8")
            digests.append(digest(ans))
        finally:
            exe.unlink(missing_ok=True)
    assert digests[0]==digests[1]
    rows=[[[a,b] if ip=="dcmi" else [a],int(y)] for (a,b),y in zip(values,ans.splitlines(),strict=True)]
    assert len(set(y for _,y in rows))>1
    t=perf_counter()
    table=definitions(base,case["chip"])
    save(base/"definitions/index.json",table)
    lock(base/"oracle.json",dict(rows=rows,digests=digests,source=sha(file),index=sha(base/"definitions/index.json"),
       script=sha(Path(__file__)),chip=case["chip"],headers={str(p):sha(p) for p in [folders[0]/("stm32f4xx_hal_"+ip+".h"),folders[-1]/(case["chip"].lower()+".h")]},
       index_ms=elapsed(t),total_ms=elapsed(start)))
    print(ip,len(rows),len(table),flush=True)

if __name__=="__main__":
    for ip,c in spec()["cases"].items():
        if (LAB/"checks"/ip/"oracle.json").exists():continue
        try:compile_ref(ip,c)
        except subprocess.CalledProcessError:
            log=LAB/"checks"/ip/"probe-one/-O0.log"
            print(ip,[x[:190] for x in log.read_text(encoding="utf8",errors="replace").splitlines() if "error:" in x][:4],flush=True)
            if not log.read_bytes():raise
