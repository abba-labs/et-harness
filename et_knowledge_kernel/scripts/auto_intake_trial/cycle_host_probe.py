"""Offline host probe: extracted, unmodified HAL function bodies and SDK headers."""
from pathlib import Path
import hashlib, json, re, subprocess, tempfile, time, sys

ROOT = Path(__file__).resolve().parents[2]
HAL = Path('E:/SVN/Software/ET5601/FPGA验证/STM32_Project/5601_FPGAVerify/Drivers/STM32F4xx_HAL_Driver/Src')
assert sys.argv[1:] in ([], ['--size-one'], ['--busy-null']), 'usage: cycle_host_probe.py [--size-one|--busy-null]'
BUSY_NULL = sys.argv[1:] == ['--busy-null']
SIZE_ONE = sys.argv[1:] in (['--size-one'], ['--busy-null'])
OUT = ROOT / ('.local/feedback-cycle/probe-busy-null' if BUSY_NULL else '.local/feedback-cycle/probe-one' if SIZE_ONE else '.local/feedback-cycle/probe')

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def wsl(p): return '/mnt/' + p.drive[0].lower() + p.as_posix()[2:]
def extract(p, name):
    s = p.read_text(encoding='utf-8-sig')
    m = re.search(r'^HAL_StatusTypeDef\s+' + name + r'\s*\([^;]*?\)\s*\{', s, re.M)
    assert m
    start, depth, end = m.start(), 1, m.end()
    while depth:
        depth += (s[end] == '{') - (s[end] == '}')
        end += 1
    body = s[start:end]
    return body, [s.count('\n', 0, start)+1, s.count('\n', 0, end)+1]

C = r'''
#include <stdio.h>
#include <assert.h>
#include "stm32f4xx_hal_dma.h"
#include "stm32f4xx_hal_usart.h"
#include "stm32f4xx_hal_smartcard.h"
#include "stm32f4xx_hal_hcd.h"
#include "stm32f4xx_hal_iwdg.h"
static int calls;
HAL_StatusTypeDef USB_StopHost(USB_OTG_GlobalTypeDef *p) { (void)p; calls++; return HAL_ERROR; }
FUNCTIONS
int main(void) {
  for(int b=0;b<2;b++) {
    USART_TypeDef r={0}; USART_HandleTypeDef h={0}; h.Instance=&r; h.Lock=b; r.CR3=USART_CR3_DMAT|USART_CR3_DMAR;
    unsigned st=HAL_USART_DMAPause(&h);
    printf("usart,%d,%u,%u,%u,%u\n",b,st,(unsigned)h.Lock,!!(r.CR3&USART_CR3_DMAT),!!(r.CR3&USART_CR3_DMAR));
    assert(st==(b?HAL_BUSY:HAL_OK) && h.Lock==b && !!(r.CR3&USART_CR3_DMAT)==b && (r.CR3&USART_CR3_DMAR));
  }
  for(int k=0;k<3;k++) for(int b=0;b<2;b++) {
    USART_TypeDef r={0}; SMARTCARD_HandleTypeDef h={0}; unsigned char data[3]={0};
    h.Instance=&r; h.Lock=b; h.RxState=k==2?HAL_SMARTCARD_STATE_BUSY_RX:HAL_SMARTCARD_STATE_READY; h.ErrorCode=123;
    unsigned st=HAL_SMARTCARD_Receive_IT(&h,k==1?NULL:data,3);
    printf("smartcard,%d,%d,%u,%u,%u,%u,%u,%u,%u,%u\n",k,b,st,(unsigned)h.Lock,(unsigned)h.RxState,(unsigned)h.RxXferSize,(unsigned)h.RxXferCount,(unsigned)h.ErrorCode,(unsigned)r.CR1,(unsigned)r.CR3);
    int success=(k==0 && !b);
    assert(st==(k==1?HAL_ERROR:(k==2||b?HAL_BUSY:HAL_OK)) && h.Lock==b);
    assert(h.RxState==(success||k==2?HAL_SMARTCARD_STATE_BUSY_RX:HAL_SMARTCARD_STATE_READY));
    assert(h.pRxBuffPtr==(success?data:NULL) && h.RxXferSize==(success?3:0) && h.RxXferCount==(success?3:0));
    assert(h.ErrorCode==(success?HAL_SMARTCARD_ERROR_NONE:123));
    assert(!!(r.CR1 & USART_CR1_RXNEIE)==success && !!(r.CR1 & USART_CR1_PEIE)==success && !!(r.CR3 & USART_CR3_EIE)==success);
  }
  for(int b=0;b<2;b++) {
    USB_OTG_GlobalTypeDef r={0}; HCD_HandleTypeDef h={0}; h.Instance=&r; h.Lock=b; calls=0;
    unsigned st=HAL_HCD_Stop(&h);
    printf("hcd,%d,%u,%u,%d\n",b,st,(unsigned)h.Lock,calls);
    assert(st==(b?HAL_BUSY:HAL_OK) && h.Lock==b && calls==!b);
  }
  IWDG_TypeDef r={0}; IWDG_HandleTypeDef h={0}; h.Instance=&r;
  unsigned st=HAL_IWDG_Refresh(&h);
  printf("iwdg,%u,%u\n",st,(unsigned)r.KR);
  assert(st==HAL_OK && r.KR==IWDG_KEY_RELOAD);
  return 0;
}
'''

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    names={'usart':'HAL_USART_DMAPause','smartcard':'HAL_SMARTCARD_Receive_IT','hcd':'HAL_HCD_Stop','iwdg':'HAL_IWDG_Refresh'}
    funcs=[]; sources={}
    for ip,name in names.items():
        p=HAL/('stm32f4xx_hal_'+ip+'.c'); body,span=extract(p,name); funcs.append(body)
        sources[name]={'file':str(p),'file_sha256':sha(p),'span':span,'body_sha256':hashlib.sha256(body.encode()).hexdigest()}
    code = C
    if SIZE_ONE:
        code = code.replace('unsigned char data[3]={0}', 'unsigned char data[1]={0}')
        code = code.replace('k==1?NULL:data,3)', 'k==1?NULL:data,1)')
        code = code.replace('(success?3:0)', '(success?1:0)')
    if BUSY_NULL:
        code = code.replace('k==1?NULL:data,1)', 'k>=1?NULL:data,1)')
    program=OUT/'probe.c'; program.write_text(code.replace('FUNCTIONS','\n\n'.join(funcs)),encoding='utf8')
    hal=HAL.parent/'Inc'; cmsis=HAL.parents[1]/'CMSIS'; sdk=HAL.parents[2]
    folders=[hal,cmsis/'Include',cmsis/'Device/ST/STM32F4xx/Include',sdk/'Core/Inc']
    headers=[hal/('stm32f4xx_hal_'+x+'.h') for x in ('def','dma','usart','smartcard','hcd','iwdg')]+[folders[2]/'stm32f407xx.h',folders[3]/'stm32f4xx_hal_conf.h']
    prefix=['wsl','-d','Ubuntu-22.04','-u','root','--exec']
    version=subprocess.check_output(prefix+['gcc','--version'],encoding='utf8').splitlines()[0]
    runs=[]
    for opt in ('-O0','-O2'):
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            tmp=Path(tmp); env=prefix+['env','TMPDIR='+wsl(tmp)]
            cmd=env+['gcc','-std=c11',opt,'-DSTM32F407xx','-DUSE_RTOS=0','-Wno-int-to-pointer-cast']+['-I'+wsl(x) for x in folders]+[wsl(program),'-o',wsl(tmp/'probe')]
            t=time.perf_counter(); comp=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf8'); tc=time.perf_counter()
            (OUT/('compile'+opt+'.log')).write_text(comp.stdout,encoding='utf8'); comp.check_returncode()
            run=subprocess.run(env+[wsl(tmp/'probe')],capture_output=True,text=True,encoding='utf8'); tr=time.perf_counter(); run.check_returncode()
            rows=run.stdout.splitlines(); assert len(rows)==11
            runs.append({'optimization':opt,'compile_with_wsl_launch_ms':round((tc-t)*1000,3),'execution_with_wsl_launch_ms':round((tr-tc)*1000,3),'rows':rows})
    assert runs[0]['rows']==runs[1]['rows']
    result={'scope':'Offline GCC host execution with extracted SDK functions and real SDK headers; memory-backed register structures, not hardware. USB_StopHost is a counting stub returning HAL_ERROR. IWDG has no lock field. Not a concurrency, interrupt, hardware or target compiler test.', 'gcc':version,'settings':['STM32F407xx','USE_RTOS=0','-std=c11'],'sources':sources,'headers_sha256':{str(p):sha(p) for p in headers},'program_sha256':sha(program),'columns':{'usart':'initial_lock,status,final_lock,DMAT,DMAR','smartcard':'case (0 ready valid,1 ready NULL,2 busy '+('NULL' if BUSY_NULL else 'valid')+'),initial_lock,status,final_lock,RxState,RxXferSize,RxXferCount,ErrorCode,CR1,CR3','hcd':'initial_lock,status,final_lock,stub_calls','iwdg':'status,KR'},'status_values':{'HAL_OK':0,'HAL_ERROR':1,'HAL_BUSY':2},'runs':runs}
    (OUT/'results.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n',encoding='utf8')
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__': main()
