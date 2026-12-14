"""One independent post-selection SDK comparison on fresh inputs, never fed back into selection."""
from random import Random
from time import perf_counter
import subprocess
from verified_reward_plan import HOME, sha, save, read_json, digest
from verified_oracle import ORDER, domain, independent, linux, elapsed
from verified_reward_run import lock, locked, verify

def generate(ip,seed):
    r=Random(seed+ip)
    initial={tuple(row) for row in domain(ip)}
    tests=[]
    for _ in range(5000):
        if ip in ("uart","usart"):
            p=r.choice([8,12,16,18,21,24,32,36,42,48,72,84])*1000000
            flag=ip=="usart" or bool(r.getrandbits(1))
            rate=r.randint(max(9600,p//30000+1),min(2500000,p//(8 if flag else 16)))
            row=[p,rate,flag] if ip=="uart" else [p,rate]
        else:
            p=r.choice([4,8,10,12,16,18,21,24,32,36,42])*1000000
            rate=r.randint(10000,400000 if ip=="i2c" else 100000)
            row=[p,rate,bool(r.getrandbits(1))] if ip=="i2c" else [p,rate]
        if tuple(row) not in initial and row not in tests:
            tests.append(row)
        if len(tests)==256:
            return tests
    raise AssertionError("not enough distinct inputs")

def run():
    verify()
    t=perf_counter()
    locked(HOME/"fallback/selection.json")
    seed=sha(HOME/"fallback/selection.json")
    grid=[(ip,row) for ip in ORDER for row in generate(ip,seed)]
    data=read_json(HOME/"oracle.json")
    source=HOME/"probe-one/oracle.c"
    assert sha(source)==data["source"]
    exe=source.parent/"verify-fresh"
    cmd=data["runs"][0]["cmd"][:-1]+[linux(exe)]
    assert cmd[-2]=="-o" and cmd[-3]==linux(source) and not exe.exists()
    with (exe.parent/"fresh.log").open("wb") as log:
        subprocess.run(cmd,stderr=log,check=True)
    try:
        text="".join(f"{ORDER.index(ip)} {x[0]} {x[1]} {int(x[2]) if len(x)>2 else 0}\n" for ip,x in grid)
        result=subprocess.check_output(cmd[:6]+[linux(exe)],input=text,encoding="utf8")
    finally:
        exe.unlink(missing_ok=True)
    values=list(map(int,result.splitlines()))
    assert len(values)==len(grid)
    assert all(independent(ip,*x)==y for (ip,x),y in zip(grid,values))
    rows={ip:[[x,y] for (key,x),y in zip(grid,values) if key==ip] for ip in ORDER}
    lock(HOME/"extra.json",dict(seed=seed,ms=elapsed(t),rows=rows,source=sha(source),result=digest(result)))
    print({k:len(v) for k,v in rows.items()})

if __name__=="__main__":
    run()
