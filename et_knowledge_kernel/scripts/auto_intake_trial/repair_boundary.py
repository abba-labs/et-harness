"""Hold version and source constant. Recompile with changed configuration. Do not apply a stale bundle."""
from repair_reuse import sample,manifest,DIR,trace,inputs,mem,digest,LAB,Path,linux,compile_setup,subprocess,locked,lock,sha,elapsed,perf_counter
from repair_guard import recall
from repair_trace import FOLDERS
from induce_recheck import score
ALTER={
 "lptim":("LPTIM_PRESCALER_DIV8","LPTIM_PRESCALER_DIV32"),
 "cryp":("CRYP_KEYSIZE_256B","CRYP_KEYSIZE_192B"),
 "spdifrx":("SPDIFRX_DATAFORMAT_MSB","SPDIFRX_DATAFORMAT_LSB")}
def proof(ip):
    start=perf_counter()
    scope,old,new,observed,index=sample(ip)
    rec=manifest()["policy"][ip]
    c,s,b,t,o=inputs(ip)
    d=DIR/ip
    q=locked(d/"reference.json")
    src=(d/"check.c").read_text(encoding="utf8")
    def caller(text):return digest(text.split("int main(void){",1)[1].split("result=")[0])
    assert caller(src)==scope["invocation"]
    a,b=ALTER[ip]
    assert a in index and b in index and src.count(a)==1
    alt=src.replace(a,b)
    changed=dict(scope,invocation=caller(alt))
    assert changed!=scope
    present=recall(rec["snapshot"],rec["expected"],scope,index,FOLDERS)
    assert present and a in present and b not in present
    assert not recall(rec["snapshot"],rec["expected"],changed,index,FOLDERS)
    f=d/"changed.c"
    f.write_text(alt,encoding="utf8")
    wsl,cc=compile_setup(c,d)
    assert all(len(v)==1 for v,_ in q["rows"])
    vectors="".join("%d 0\n"%v[0] for v,_ in q["rows"])
    hashes=[]
    for mode in ("-O0","-O2"):
        exe=d/"changed"
        assert not exe.exists()
        try:
            with (d/("changed"+mode+".log")).open("wb") as err:
                subprocess.run(cc+[mode,linux(f),"-o",linux(exe)],check=True,stderr=err)
            ans=subprocess.check_output(wsl+[linux(exe)],input=vectors,encoding="utf8")
            hashes.append(digest(ans))
        finally:
            exe.unlink(missing_ok=True)
    assert hashes[0]==hashes[1]
    rows=[[v,int(z)] for (v,y),z in zip(q["rows"],ans.splitlines(),strict=True)]
    diff=sum(y!=z for (_,y),(_,z) in zip(q["rows"],rows))
    assert diff>0
    result={}
    for k,r in locked(LAB/"transfer-read/report.json").items():
        if r["ip"]==ip and "remember" in r["methods"]:
            assert score(r["answer"],q["fn"],q["rows"])["label"]=="pass"
            result[k]=score(r["answer"],q["fn"],rows)
            assert result[k]["label"]=="wrong"
    assert len(result)==2
    return dict(ip=ip,switched=[a,b],previous=scope["invocation"],current=changed["invocation"],different=diff,n=len(rows),
                hashes=hashes,scope_hit=False,source=sha(f),old_answer_replay=result,ms=elapsed(start),script=sha(Path(__file__)))
def ablate():
    # Retrospective equivalence only. Reuse a real answer if the entire visible input was identical.
    stage=LAB/"transfer-read"
    alt=locked(stage/"plan.json")
    results=locked(stage/"report.json")
    out={}
    for ip,rec in manifest()["policy"].items():
        if not rec["snapshot"]:continue
        scope,old,new,observed,t=sample(ip)
        chosen=sorted(set.intersection(*(set(r["sources"]) for r in new)))
        matching=[method for method,v in alt["groups"][ip]["methods"].items() if v==chosen]
        rows=[r for r in results.values() if r["ip"]==ip and set(r["methods"])&set(matching)]
        out[ip]=dict(shared=chosen,only_in_trace=sorted(set(observed)-set(chosen)),equivalent=matching,
                     tickets=[r["tag"] for r in rows],n=len(rows),passed=sum(r["ok"] for r in rows))
    return out
if __name__=="__main__":
    report={ip:proof(ip) for ip in ALTER}
    print({k:v["different"] for k,v in report.items()})
    cases=ablate()
    print({k:[v["n"],v["passed"]] for k,v in cases.items()})
    lock(DIR/"boundary.json",dict(changed=report,replay=cases))
