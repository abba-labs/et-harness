"""Change the engineering question and validation inputs. Preserve the real driver and caller settings."""
from repair_memory import BASE,LAB,trace,inputs,spec,lock,locked,read_json,sha,digest,Path,sys,elapsed,perf_counter,ThreadPoolExecutor,MODEL
from repair_memory import invoke,fetch,PICK,catalog,expand
from repair_source import subprocess,ROOT
from repair_trace import linux,compile_setup,gaps
from unittest.mock import patch
from copy import deepcopy
from random import Random
from statistics import median
import evidence_memory as mem
import repair_read as rr
DIR=LAB/"reuse-serial"
QUESTIONS={
"lptim":("risen","STM32F413 记录了低功耗定时器初始化前的 CFGR 快照。按 HAL_LPTIM_Init 成功路径，写一个独立 Python 函数 risen(old)，返回这次初始化从 0 变为 1 的全部位组成的 uint32 掩码。old 可为任意 uint32。内部计数、内部 APB/低速振荡时钟、软件触发，预分频为 8，输出低极性，周期结束才更新，未列项和两项采样时间均为零。","regs.CFGR","regs.CFGR & ~x"),
"cryp":("delta","STM32F417 配置变更审计，使用 CRYP、CBC 模式的 AES、密钥 256 位、数据类型 8 位，句柄就绪未锁定，HAL_CRYP_SetConfig 调用成功。给一个可独立运行的 Python 函数 delta(old)，传入任意 uint32 的原 CR，返回本次改变的全部位构成的 uint32 掩码，包含双向翻转。","regs.CR","regs.CR ^ x"),
"spdifrx":("rejected","STM32F446 的音频接口在线切换格式。需要独立 Python 函数 rejected(old)，根据调用前的任意 uint32 控制寄存器值，复现 HAL_SPDIFRX_SetDataFormat 的返回状态。句柄有效，要求立体声、MSB 对齐，屏蔽前导类型和奇偶错误，另外两项屏蔽关闭。驱动明确拒绝则返回整数 1，允许则返回 0。允许但寄存器值碰巧相同也算允许。","regs.CR","s==HAL_ERROR ? 1U : 0U"),
"dcmi":("height_bits","STM32F407 抓图窗口检查。给独立 Python 函数 height_bits(w,h)，从直接传给 HAL_DCMI_ConfigCrop 的合法 XSize、YSize 整数，复现成功写入的 CWSIZER 再用它与 w 做按位异或，返回这个 uint32 差异掩码。","regs.CWSIZER","regs.CWSIZER ^ x")}
def sample(ip):
    r=trace(ip)
    c,s,b,t,o=inputs(ip)
    folder=LAB/("read-confirm" if ip=="lptim" else "read-forward")
    rows=locked(folder/"report.json")
    src=(LAB/"checks"/ip/"probe-one/reference.c").read_text(encoding="utf8")
    # The build manifest and call site are available in the fixture, not inferred from a user question.
    scope=dict(project=read_json(LAB/"authors"/ip/"A.json")["project"],source=c["ref"],build=c["chip"]+",USE_RTOS=0",
               survey="driver-numeric-v1",catalog=digest([o["index"],r["added"]]),invocation=digest(src.split("int main(void){",1)[1].split("result=")[0]))
    old=[]
    new=[]
    for v in rows.values():
        if v["ip"]!=ip:continue
        x=dict(scope=mem.scope_id(scope),seen=v["sent"]["target_seen"],passed=v["ok"],sources=v["sent"]["symbols"],id=v["thread"])
        (old if "prior" in v["methods"] else new).append(x)
    return scope,old,new,r["executed"],t
def learn():
    DIR.mkdir()
    policy={}
    for ip in spec()["cases"]:
        a=sample(ip)
        start=perf_counter()
        item=mem.learn(*a)
        policy[ip]=dict(scope=a[0],snapshot=item,expected=mem.identity(item) if item else None,learn_ms=elapsed(start))
    lock(DIR/"manifest.json",dict(policy=policy,implementation=sha(Path(mem.__file__)),script=sha(Path(__file__)),tasks=QUESTIONS,
        parent=[sha(LAB/d/"report.json") for d in ("read-confirm","read-forward")],
        design="Offline second-use study after all four pilot tasks. No new IP claim. Same caller, different requested quantity and disjoint inputs. Reuse verified evidence identities. Two new readers for every unique packet. Old strategy, learned data, fresh neutral selector. Duplicates share answers. No online changes."))
    print("retained",{ip:len(v["snapshot"]["links"]) if v["snapshot"] else 0 for ip,v in policy.items()},flush=True)
def manifest():
    p=locked(DIR/"manifest.json")
    assert p["implementation"]==sha(Path(mem.__file__)) and p["script"]==sha(Path(__file__))
    assert p["parent"]==[sha(LAB/d/"report.json") for d in ("read-confirm","read-forward")]
    return p
def reference(ip):
    p=manifest()
    c,s,b,t,o=inputs(ip)
    fn,task,exp,replacement=p["tasks"][ip]
    d=DIR/ip
    d.mkdir()
    start=perf_counter()
    base=(LAB/"checks"/ip/"probe-one/reference.c").read_text(encoding="utf8")
    assert base.count("result="+exp+";")==1
    f=d/"check.c"
    f.write_text(base.replace("result="+exp+";","result="+replacement+";"),encoding="utf8")
    original={tuple(v) for v,y in o["rows"]}
    rng=Random(sha(DIR/"manifest.json")+ip)
    fresh=set()
    while len(fresh)<512:
        candidate=(rng.randrange(1,4096),rng.randrange(1,2048)) if ip=="dcmi" else (rng.getrandbits(32),)
        if candidate not in original:fresh.add(candidate)
    assert not original&fresh
    points=sorted(fresh)
    payload="".join("%d %d\n"%(p[0],p[1] if len(p)==2 else 0) for p in points)
    wsl,cc=compile_setup(c,d)
    digests=[]
    for mode in ("-O0","-O2"):
        exe=d/"ref"
        assert not exe.exists()
        try:
            with (d/(mode+".log")).open("wb") as err:
                subprocess.run(cc+[mode,linux(f),"-o",linux(exe)],check=True,stderr=err)
            ans=subprocess.check_output(wsl+[linux(exe)],input=payload,encoding="utf8")
            digests.append(digest(ans))
        finally:
            exe.unlink(missing_ok=True)
    assert digests[0]==digests[1]
    values=[[list(q),int(y)] for q,y in zip(points,ans.splitlines(),strict=True)]
    assert len({v for q,v in values})>=2
    lock(d/"reference.json",dict(fn=fn,task=task,program=sha(f),rows=values,digests=digests,ms=elapsed(start)))
def retrieve(ip):
    rec=manifest()["policy"][ip]
    scope,old,new,observed,t=sample(ip)
    assert scope==rec["scope"] and mem.learn(scope,old,new,observed,t)==rec["snapshot"]
    if not rec["snapshot"]:return None,0
    timing=[]
    for _ in range(51):
        start=perf_counter()
        sel=mem.retrieve(rec["snapshot"],rec["expected"],scope,t)
        timing.append(elapsed(start))
    assert sel and not gaps(ip,sel)
    return sel,median(timing)
def prepare(ip):
    trace(ip)
    reference(ip)
    fn,q,_,_=QUESTIONS[ip]
    picks,t=rr.baseline(ip,q)
    selected,ms=retrieve(ip)
    methods=dict(prior=picks["prior"],remember=selected if selected else picks["prior"])
    delay=dict(prior=t,remember_ms=ms,hit=bool(selected))
    if selected:
        d=DIR/ip/"fresh"
        info=dict(catalog(ip),task=q,note="")
        names=invoke(d,PICK,info,"names")
        methods["fresh"],delay["dropped"]=expand(names,info["names"],inputs(ip)[3])
        delay["fresh_ms"]=fetch(d,PICK)["ms"]
    return dict(ip=ip,fn=fn,task=q,methods=methods,timing=delay)
def updated(ip):
    c,s,b,t,o=inputs(ip)
    ref=locked(DIR/ip/"reference.json")
    assert ref["program"]==sha(DIR/ip/"check.c") and ref["task"]==QUESTIONS[ip][1]
    return c,s,b,t,dict(o,rows=ref["rows"])
def run():
    learn()
    ips=list(spec()["cases"])
    for ip in ips:trace(ip)
    # MiniRacer process initialization must stay on one thread. Reader workers run separately.
    groups={ip:prepare(ip) for ip in ips}
    with patch.object(rr,"inputs",updated):
        rows=rr.run_round("transfer-read",groups,copies=2)
    print("finished",len(rows))
if __name__=="__main__":run()
