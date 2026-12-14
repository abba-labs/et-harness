"""Execute extracted SDK PVD handler against memory-backed EXTI registers."""
from pathlib import Path
import hashlib, json, re, subprocess, tempfile, time

ROOT=Path(__file__).resolve().parents[2]
HAL=Path('E:/SVN/Software/ET5601/FPGA验证/STM32_Project/5601_FPGAVerify/Drivers/STM32F4xx_HAL_Driver/Src')
OUT=ROOT/'.local/holdout-pvd-proof'
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def wsl(p): return '/mnt/'+p.drive[0].lower()+p.as_posix()[2:]
C=r'''
#include <stdio.h>
#include <assert.h>
#include "stm32f4xx_hal_pwr.h"
static EXTI_TypeDef regs;
#undef EXTI
#define EXTI (&regs)
static unsigned calls, callback_pr;
void HAL_PWR_PVDCallback(void) { calls++; callback_pr=EXTI->PR; }
FUNCTION
int main(void) {
  unsigned other=1U<<3, pvd=PWR_EXTI_LINE_PVD;
  unsigned initial[]={other,pvd,other|pvd};
  for (unsigned i=0;i<3;i++) {
    regs.PR=initial[i]; calls=0; callback_pr=0;
    HAL_PWR_PVD_IRQHandler();
    printf("%u,%u,%u,%u,%u\n",i,initial[i],calls,callback_pr,(unsigned)regs.PR);
    assert(calls==(i!=0));
    assert(callback_pr==(i?initial[i]:0));
    assert(regs.PR==(i?pvd:other));
  }
  return 0;
}
'''
def main():
    OUT.mkdir(parents=True,exist_ok=True)
    src=HAL/'stm32f4xx_hal_pwr.c'; s=src.read_text(encoding='utf-8-sig')
    m=re.search(r'^void\s+HAL_PWR_PVD_IRQHandler\s*\(void\)\s*\{',s,re.M); assert m
    end=m.end(); depth=1
    while depth:
        depth+=(s[end]=='{')-(s[end]=='}'); end+=1
    body=s[m.start():end]; span=[s.count('\n',0,m.start())+1,s.count('\n',0,end)+1]
    program=OUT/'probe.c'; program.write_text(C.replace('FUNCTION',body),encoding='utf8')
    hal=HAL.parent/'Inc'; cmsis=HAL.parents[1]/'CMSIS'; sdk=HAL.parents[2]
    folders=[hal,cmsis/'Include',cmsis/'Device/ST/STM32F4xx/Include',sdk/'Core/Inc']
    headers=[hal/'stm32f4xx_hal_pwr.h',hal/'stm32f4xx_hal_def.h',folders[2]/'stm32f407xx.h',folders[3]/'stm32f4xx_hal_conf.h']
    prefix=['wsl','-d','Ubuntu-22.04','-u','root','--exec']; version=subprocess.check_output(prefix+['gcc','--version'],encoding='utf8').splitlines()[0]
    runs=[]
    for opt in ('-O0','-O2'):
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            tmp=Path(tmp); env=prefix+['env','TMPDIR='+wsl(tmp)]
            cmd=env+['gcc','-std=c11',opt,'-DSTM32F407xx','-DUSE_RTOS=0','-Wno-int-to-pointer-cast']+['-I'+wsl(f) for f in folders]+[wsl(program),'-o',wsl(tmp/'probe')]
            t=time.perf_counter(); build=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf8'); compiled=time.perf_counter()
            (OUT/('compile'+opt+'.log')).write_text(build.stdout,encoding='utf8'); build.check_returncode()
            run=subprocess.run(env+[wsl(tmp/'probe')],capture_output=True,text=True,encoding='utf8'); done=time.perf_counter(); run.check_returncode()
            rows=run.stdout.splitlines(); assert len(rows)==3
            runs.append({'optimization':opt,'compile_with_wsl_launch_ms':round((compiled-t)*1000,3),'execution_with_wsl_launch_ms':round((done-compiled)*1000,3),'rows':rows})
    assert runs[0]['rows']==runs[1]['rows']
    result={'scope':'Actual extracted handler and SDK headers; host memory EXTI substitute, callback records PR. A memory assignment stores the written value and does NOT model hardware W1C; final memory PR is evidence of the value written, not hardware pending flags. No real hardware or interrupt concurrency.', 'settings':['STM32F407xx','USE_RTOS=0','-std=c11'],'gcc':version,'source':{'file':str(src),'sha256':sha(src),'span':span,'body_sha256':hashlib.sha256(body.encode()).hexdigest()},'headers_sha256':{str(p):sha(p) for p in headers},'program_sha256':sha(program),'columns':'case (0 other only, 1 PVD only, 2 both), initial_PR, callback_count, PR_read_in_callback (0 if absent), final_memory_PR', 'runs':runs}
    (OUT/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__': main()
