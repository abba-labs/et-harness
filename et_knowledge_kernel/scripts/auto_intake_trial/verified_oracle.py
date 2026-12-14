"""Hidden vectors and reference checks for offline register-calculation tasks only."""
from pathlib import Path
from itertools import product
from time import perf_counter
import subprocess
from verified_reward_plan import HOME, TASKS, HAL, spec, save, sha, digest
from cycle_features import linux
from natural_transfer_run import elapsed

# Use the original definitions, including integer promotions, field masks and carries.
HEADERS = "".join('#include "stm32f4xx_hal_'+ip+'.h"\n' for ip in ["dma",*TASKS])
PROBE = HEADERS + r"""
#include <stdio.h>
int main(void) {
    unsigned id, p, r, b;
    while (scanf("%u%u%u%u",&id,&p,&r,&b)==4) {
        uint32_t x = 0;
        switch(id) {
        case 0: x=b ? UART_BRR_SAMPLING8(p,r) : UART_BRR_SAMPLING16(p,r); break;
        case 1: x=I2C_SPEED(p,r,b ? I2C_DUTYCYCLE_16_9 : I2C_DUTYCYCLE_2); break;
        case 2: x=SMBUS_SPEED_STANDARD(p,r); break;
        case 3: x=USART_BRR(p,r); break;
        default: return 1;
        }
        printf("%u\n",(unsigned)x);
    }
    return 0;
}
"""
ORDER = ["uart","i2c","smbus","usart"]

def domain(ip):
    # Keep divisors representable and clocks within APB limits. These are software inputs.
    if ip in ("uart","usart"):
        for p,r,b in product((8,12,16,21,24,36,42,48,72,84),
                             (2400,4800,9217,9260,9600,19200,38400,57600,74880,115200,230400,256000,460800,921600,1000000,2000000),
                             (False,True) if ip=="uart" else (True,)):
            p *= 1000000
            if (8 if b else 16)*r <= p <= (32767 if b else 65535)*r:
                yield [p,r,b] if ip=="uart" else [p,r]
    else:
        for p,r,b in product((4,8,12,16,21,24,36,42),
                             (10000,33333,50000,75000,99999,100000,100001,123456,200000,333333,400000),
                             (False,True) if ip=="i2c" else (False,)):
            if ip=="smbus" and r>100000 or r<=100000 and b:
                continue
            yield [p*1000000,r,b] if ip=="i2c" else [p*1000000,r]

def independent(ip,p,r,b=True,mutation=None):
    """Independent integer transliteration, with four families of plausible mistakes."""
    if ip in ("uart","usart"):
        n=8 if b else 16
        if mutation=="ideal":
            d=(2*p+r)//(2*r)
            return (d//n)*16+d%n
        scaled=p*100//(n*r)
        whole,frac=divmod(scaled,100)
        bits=(frac*n+(0 if mutation=="truncate" else 50))//100
        if mutation=="drop_carry":
            bits%=n
        return 16*whole+(bits//n)*16+bits%n
    if ip=="smbus":
        return max(4,(p+(2*r-1 if mutation=="ceil" else r if mutation=="nearest" else 0))//(2*r))
    fast=r>100000 if mutation!="threshold" else r>=100000
    k=(25 if b and mutation!="ratio" else 3) if fast else 2
    v=(p+(0 if mutation=="floor" else k*r-1))//(k*r)
    return v | 0x8000 | (0x4000 if b else 0) if fast else max(4,v)

def controls(ip,rows):
    names={"uart":["truncate","drop_carry","ideal"],"usart":["truncate","drop_carry","ideal"],
           "i2c":["floor","ratio","threshold"],"smbus":["ceil","nearest"]}[ip]
    assert all(independent(ip,*args)==value for args,value in rows)
    sample=next((args,value) for args,value in rows if args[:2]==[16000000,9600 if ip in ("uart","usart") else 100000])
    tests={}
    for name in names:
        def check(args):
            return independent(ip,*args,mutation=name)
        fails=[dict(inputs=args,expected=value,actual=check(args)) for args,value in rows if value!=check(args)]
        tests[name]=dict(nominal_missed=check(sample[0])==sample[1],misses=len(fails),first=fails[0] if fails else None)
    return dict(nominal=sample,positive=len(rows),mutants=tests)

def build():
    spec()
    t=perf_counter()
    base=HOME/"probe-one"
    base.mkdir(exist_ok=True)
    src=base/"probe.c"
    src.write_text(HEADERS,encoding="utf8")
    code=base/"oracle.c"
    code.write_text(PROBE,encoding="utf8")
    dirs=[HAL.parent/"Inc",HAL.parents[1]/"CMSIS/Include",HAL.parents[1]/"CMSIS/Device/ST/STM32F4xx/Include"]
    wsl=["wsl","-d","Ubuntu-22.04","-u","root","--exec","env","TMPDIR="+linux(base)]
    cmd=wsl+["gcc","-std=c11","-DSTM32F407xx","-DUSE_RTOS=0"]+["-I"+linux(d) for d in dirs]
    grid=[(ip,x) for ip in ORDER for x in domain(ip)]
    buf="".join(f"{ORDER.index(ip)} {x[0]} {x[1]} {int(x[2]) if len(x)>2 else 0}\n" for ip,x in grid)
    runs=[]
    table={}
    for opt in ("-O0","-O2"):
        exe=base/("oracle"+opt)
        args=cmd+[opt,linux(code),"-o",linux(exe)]
        with (base/(opt+".log")).open("wb") as f:
            subprocess.run(args,stderr=f,check=True)
        start=perf_counter()
        text=subprocess.check_output(wsl+[linux(exe)],input=buf,encoding="utf8")
        runs.append(dict(cmd=args,ms=elapsed(start),binary=sha(exe),result=digest(text)))
        values=list(map(int,text.splitlines()))
        assert len(values)==len(grid)
        table={ip:[[x,v] for (key,x),v in zip(grid,values) if key==ip] for ip in ORDER}
        exe.unlink()
    assert runs[0]["result"]==runs[1]["result"]
    tests={ip:controls(ip,rows) for ip,rows in table.items()}
    assert all(m["misses"] for v in tests.values() for m in v["mutants"].values())
    result=dict(source=sha(code),compiler=subprocess.check_output(wsl+["gcc","--version"],encoding="utf8").splitlines()[0],
                headers={f.name:sha(f) for f in [dirs[0]/("stm32f4xx_hal_"+ip+".h") for ip in ORDER]+[dirs[-1]/"stm32f407xx.h"]},
                runs=runs,checks=tests,rows=table,total_ms=elapsed(t))
    assert not (HOME/"oracle.json").exists()
    save(HOME/"oracle.json",result)
    print([(ip,d["positive"],{k:v["misses"] for k,v in d["mutants"].items()}) for ip,d in tests.items()])

if __name__=="__main__":
    build()
