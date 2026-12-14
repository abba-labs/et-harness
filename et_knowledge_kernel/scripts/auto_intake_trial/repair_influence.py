"""Diagnostic only. Do not move the primary gate after the experiment has started.
Probe whether a changed literal can affect the requested software result, one at a time.
"""
from repair_trace import LAB,spec,Path,inputs,sha,sys,linux,compile_setup,elapsed,perf_counter,digest,trace,lock,locked,subprocess
def intervene(ip):
    start=perf_counter()
    watched=trace(ip)
    c,s,b,t,o=inputs(ip)
    d=LAB/"checks"/ip/"probe-one"
    wsl,cc=compile_setup(c,d)
    names=watched["executed"]
    src=(d/"reference.c").read_text(encoding="utf8")
    at=src.index("#endif\n")+7
    defs=["static unsigned changed;"]
    for i,k in enumerate(names,1):
        raw="".join(t[k]["tokens"])
        defs.extend(["#undef "+k,
          "#define %s (changed==%dU ? ((%s) ? 0U : 1U) : (changed==%dU ? ((%s)^1U) : (%s)))"%(k,i,raw,i+len(names),raw,raw)])
    src=src[:at]+"\n".join(defs)+"\n"+src[at:]
    orig='scanf("%u%u",&x,&y)==2'
    assert src.count(orig)==1
    src=src.replace(orig,'scanf("%u%u%u",&changed,&x,&y)==3')
    f=d/"contrast.c"
    f.write_text(src,encoding="utf8")
    cases=o["rows"]
    n=len(cases)
    payload="".join("%d %d %d\n"%(i,x[0],x[1] if len(x)>1 else 0) for i in range(1+2*len(names)) for x,y in cases)
    expected=[y for x,y in cases]
    hashes=[]
    for mode in ("-O0","-O2"):
        exe=d/"contrast"
        assert not exe.exists()
        try:
            with (d/("contrast"+mode+".log")).open("wb") as err:
                subprocess.run(cc+[mode,"-fsanitize=undefined","-fno-sanitize-recover=all",linux(f),"-o",linux(exe)],check=True,stderr=err)
            answer=subprocess.check_output(wsl+[linux(exe)],input=payload,encoding="utf8")
        finally:
            exe.unlink(missing_ok=True)
        out=list(map(int,answer.splitlines()))
        assert out[:n]==expected and len(out)==n*(1+2*len(names))
        hashes.append(digest(answer))
    assert hashes[0]==hashes[1]
    witnesses={}
    for i,k in enumerate(names,1):
        rows=[]
        for variant in (i,i+len(names)):
            diff=[(idx,p) for idx,p in enumerate(out[variant*n:(variant+1)*n]) if p!=expected[idx]]
            rows.append(dict(different=len(diff),first=diff[0] if diff else None))
        witnesses[k]=rows
    changed=sorted(k for k,rows in witnesses.items() if any(r["different"] for r in rows))
    result=dict(ip=ip,observed=names,changed=changed,unchanged=sorted(set(names)-set(changed)),cases=n,comparisons=n*len(names)*2,
        hashes=hashes,probes=witnesses,elapsed_ms=elapsed(start),program=sha(f),script=sha(Path(__file__)),coverage=sha(d.parent/"coverage.json"))
    lock(d.parent/"influence.json",result)
    print(ip,len(names),len(changed),result["unchanged"],flush=True)
if __name__=="__main__":
    for ip in spec()["cases"]:intervene(ip)
