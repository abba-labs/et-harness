"""Host-only C control-flow test. Invoked via WSL on Windows. No device or DB access."""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import statistics
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT/".local/feedback-effect/execution"
ENTRY_SHA = "f8b6034810b2021952711c64b6664315d219f21ff511268987593ebe509a15e5"
NAMES = ["XBAR_AcmpOut2OPXB","PGA_gain_2_init","ACMP_PGA_cDAC_input_init"]
# No editing or instrumentation inside the entry function. The host samples the
# interrupted PC, not the address of the signal handler. TIMEOUT is never PASS.
OBSERVER = r"""
#define _GNU_SOURCE
#include <signal.h>
#include <stdint.h>
#include <unistd.h>
#include <sys/time.h>
#include <ucontext.h>
static volatile sig_atomic_t ticks;
static void emit(uint64_t kind, uint64_t value) {
    const uint64_t event[2] = {kind, value};
    if (write(STDOUT_FILENO,event,sizeof event) != (ssize_t)sizeof event) _exit(88);
}
static void sample(int sig, siginfo_t *info, void *ctx) {
    emit(3,(uint64_t)((ucontext_t *)ctx)->uc_mcontext.gregs[REG_RIP]);
    if (++ticks == 6) _exit(0);
}
__attribute__((constructor)) static void start(void) {
    struct sigaction sa = {0};
    sa.sa_sigaction = sample;
    sa.sa_flags = SA_SIGINFO | SA_RESTART;
    sigemptyset(&sa.sa_mask);
    struct itimerval interval = {{0,2000},{0,2000}};
    if (sigaction(SIGALRM,&sa,0) || setitimer(ITIMER_REAL,&interval,0)) _exit(89);
}
__attribute__((destructor)) static void completed(void) { emit(4,0); }
"""


def check(value, why):
    if not value:
        raise ValueError(why)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def elapsed(start):
    return round((perf_counter()-start)*1000,3)


def command(cwd, args, timeout=20):
    return subprocess.run(args,cwd=cwd,env=dict(os.environ,TMPDIR=str(cwd),LC_ALL="C"),check=True,
                          timeout=timeout,stdout=subprocess.PIPE).stdout


def decode(raw, disassembly, symbols):
    calls=[]
    returned=[]
    pcs=[]
    finished=False
    for kind,n in struct.iter_unpack("<QQ",raw):
        if kind==1:
            calls.append(NAMES[n])
        elif kind==2:
            returned.append(NAMES[n])
        elif kind==3:
            pcs.append(n)
        elif kind==4:
            finished=True
        else:
            raise ValueError("unrecognized trace")
    # Confirm an unconditional one-instruction cycle at the exact sampled address.
    loops={int(a,16) for a,b in re.findall(r"^\s*([0-9a-f]+):\s+jmp\s+([0-9a-f]+)\b",disassembly,re.M)
           if int(a,16)==int(b,16)}
    last=pcs[-4:]
    stable=len(last)==4 and len(set(last))==1 and last[0] in loops
    owner=None
    if stable:
        owner,=[name for start,size,name in symbols if start<=last[0]<start+size]
    outcome="undetermined"
    if calls==returned==NAMES:
        if finished and not stable:
            outcome="returns"
        elif stable and owner=="main" and not finished:
            outcome="idle_loop"
    elif stable and not finished and calls==[NAMES[0]] and not returned and owner==NAMES[0]:
        outcome="blocked_in_call"
    return dict(called=calls,returned=returned,pc=[hex(i) for i in pcs],exited_normally=finished,
                self_branch_owner=owner,observed=outcome)


def run_binary(folder,src,variant,opt):
    body=src["body"]
    if variant=="return_copy":
        body=body.replace("while (1);","return 0;")
        check(body!=src["body"],"missing mutation")
    prefix="".join(f"extern void {n}(void);\n" for n in NAMES)
    (folder/"entry.c").write_text(prefix+f'#line {src["first"]} "pinned-main.c"\n'+body+"\n")
    stubs=OBSERVER
    for idx,name in enumerate(NAMES):
        exit_path="for (;;) {}" if idx==0 and variant=="blocked_call" else f"emit(2,{idx});"
        stubs+=f"void {name}(void) {{ emit(1,{idx}); {exit_path} }}\n"
    (folder/"observe.c").write_text(stubs)
    args=["gcc","-std=c11","-g","-O"+str(opt),"-no-pie","-fno-pie","-Wall","-Werror",
          "entry.c","observe.c","-o","sample"]
    start=perf_counter()
    command(folder,args)
    compile_ms=elapsed(start)
    start=perf_counter()
    dis=command(folder,["objdump","-d","--no-show-raw-insn","sample"]).decode()
    nm=command(folder,["nm","-S","--defined-only","sample"]).decode()
    symbols=[(int(a,16),int(b,16),n) for a,b,n in
             re.findall(r"^([0-9a-f]+) ([0-9a-f]+) [Tt] (\w+)$",nm,re.M)]
    inspection_ms=elapsed(start)
    runs=[]
    for _ in range(5):
        start=perf_counter()
        raw=command(folder,["./sample"],timeout=3)
        duration=elapsed(start)
        events=decode(raw,dis,symbols)
        runs.append(dict(**events,run_ms=duration,raw=raw.hex()))
    pcs=sorted({r["pc"][-1] for r in runs if r["pc"]})
    locations={pc:command(folder,["addr2line","-f","-e","sample",pc]).decode().strip().splitlines() for pc in pcs}
    locations={k:[a,b.split("/")[-1]] for k,(a,b) in locations.items()}
    return dict(variant=variant,optimization=opt,body_sha=sha(body.encode()),binary_sha=sha((folder/"sample").read_bytes()),
                compile_ms=compile_ms,inspection_ms=inspection_ms,command=args,locations=locations,
                main_asm=dis.split("<main>:\n",1)[1].split("\n\n",1)[0],
                median_ms=statistics.median(r["run_ms"] for r in runs),runs=runs)


def execute():
    check(platform.machine()=="x86_64" and sys.platform=="linux","requires Linux x86-64")
    started=perf_counter()
    raw=(OUT/"frozen.json").read_bytes()
    src=json.loads(raw)["source"]
    check(sha(src["body"].encode())==ENTRY_SHA and src["calls"]==NAMES and src["first"]==158,
          "refusing a different program")
    with TemporaryDirectory(dir=OUT,prefix="host-") as d:
        folder=Path(d)
        compiler=command(folder,["gcc","--version"]).decode().splitlines()[0]
        builds=[run_binary(folder,src,variant,opt) for opt in (0,2)
                for variant in ("original","return_copy","blocked_call")]
    report=dict(manifest_sha=sha(raw),host=platform.machine(),compiler=compiler,builds=builds,inner_ms=elapsed(started))
    print(json.dumps(report,ensure_ascii=True))


def launch():
    started=perf_counter()
    script=str(Path(__file__).resolve().relative_to(ROOT)).replace("\\","/")
    cmd=(["wsl.exe","-d","Ubuntu-22.04","--exec","/usr/bin/python3","-B"]
         if sys.platform=="win32" else [sys.executable,"-B"])
    data=json.loads(subprocess.check_output(cmd+[script,"--worker"],cwd=ROOT,timeout=90))
    data["wall_ms"]=elapsed(started)
    path=OUT/("trace-"+sha(json.dumps(data).encode())[:12]+".json")
    path.write_text(json.dumps(data,indent=2)+"\n",encoding="utf8")
    print(path.name,data["wall_ms"],data["inner_ms"])
    for b in data["builds"]:
        print(b["variant"],b["optimization"],b["locations"],[r["observed"] for r in b["runs"]],b["median_ms"])


if __name__=="__main__":
    if "--worker" in sys.argv:
        execute()
    else:
        launch()
