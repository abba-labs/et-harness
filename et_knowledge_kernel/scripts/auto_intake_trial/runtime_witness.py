"""Experimental runtime context binding. Uses only the captured non-sensitive selector values of a test fixture."""
import re,sys,subprocess
from pathlib import Path
from repair_reuse import DIR,manifest,sample,digest,sha,locked,lock,elapsed,perf_counter,mem,inputs,ROOT,read_json
from repair_trace import compile_setup,linux,FOLDERS
from repair_boundary import ALTER
from repair_guard import recall
from repair_source import LAB
from repair_audit import OUT
BASE=ROOT/".local/runtime-witness"
ARCHIVE=OUT.parent/"runtime-witness"

def fingerprint(fields,values):
    if not fields or not values or len(set(fields))!=len(fields) or set(fields)!=values.keys():return None
    if not all(type(v) is int and 0<=v<2**32 for v in values.values()):return None
    return mem.identity(dict(schema=sorted(fields),values=values))
def seal(entry,fields,values):
    context=fingerprint(fields,values)
    if not context or not entry["expected"] or not entry["snapshot"] or mem.identity(entry["snapshot"])!=entry["expected"]:return None
    return mem.identity([entry["expected"],context])
def runtime_match(pin,fields,current,entry):
    context=fingerprint(fields,current)
    return bool(context and pin and entry.get("expected") and mem.identity([entry["expected"],context])==pin)
def runtime_recall(pin,fields,current,entry,scope,index,folders):
    if not runtime_match(pin,fields,current,entry):return None
    return recall(entry["snapshot"],entry["expected"],scope,index,folders)
def compile_case(ip,verify):
    start=perf_counter()
    c,_,_,_,_=inputs(ip)
    q=locked(DIR/ip/"reference.json")
    target=DIR/ip/"check.c"
    assert sha(target)==q["program"]
    src=target.read_text(encoding="utf8")
    a,b=ALTER[ip]
    caller=src.split("int main(void){",1)[1]
    lines=caller.splitlines()
    pos,=[j for j,z in enumerate(lines) if c["symbol"]+"(" in z]
    setup="\n".join(lines[:pos])
    # In these three fixtures only literal numeric configuration assignments are varied. Do not dump structs or keys.
    assignments=re.findall(r'\b((?:h\.Init|p)(?:\.\w+)+)\s*=\s*(\w+);',setup)
    names=[k for k,value in assignments]
    assert names and len(names)==len(set(names)) and sum(v==a for k,v in assignments)==1
    peek='printf("'+" ".join("%u" for k in names)+' ",'+",".join("(unsigned)"+k for k in names)+");"
    lines.insert(pos,"    "+peek)
    setup2="\n".join(lines).replace("="+a+";","=(y ? "+b+" : "+a+");")
    source=src.split("int main(void){",1)[0]+"int main(void){"+setup2+"\n"
    d=BASE/ip
    f=d/"dynamic.c"
    pin=sha(DIR/ip/"reference.json")
    if not verify:
        d.mkdir()
        f.write_text(source,encoding="utf8")
        wsl,cc=compile_setup(c,d)
        text="".join("%d %d\n"%(x[0],mode) for x,_ in q["rows"] for mode in (0,1))
        hashes=[]
        for mode in ("-O0","-O2"):
            exe=d/"watch"
            assert not exe.exists()
            try:
                with (d/(mode+".log")).open("wb") as log:
                    subprocess.run(cc+[mode,linux(f),"-o",linux(exe)],check=True,stderr=log)
                answer=subprocess.check_output(wsl+[linux(exe)],input=text,encoding="utf8")
                hashes.append(digest(answer))
            finally:
                exe.unlink(missing_ok=True)
        assert hashes[0]==hashes[1]
        lock(d/"run.json",dict(source=sha(f),rows=answer,hashes=hashes,reference=pin,ms=elapsed(start)))
    rec=locked(d/"run.json")
    assert rec["source"]==sha(f) and rec["reference"]==pin and f.read_text(encoding="utf8")==source
    assert rec["hashes"]==[digest(rec["rows"])]*2
    values=[list(map(int,z.split())) for z in rec["rows"].splitlines()]
    assert len(values)==len(q["rows"])*2 and all(len(v)==len(names)+1 for v in values)
    assert [x[-1] for x in values[::2]]==[y for _,y in q["rows"]]
    return names,values,rec
def evaluate(ip,verify):
    fields,values,rec=compile_case(ip,verify)
    scope,_,_,_,index=sample(ip)
    entry=manifest()["policy"][ip]
    assert entry["scope"]==scope
    expected=dict(zip(fields,values[0][:-1],strict=True))
    other=dict(zip(fields,values[1][:-1],strict=True))
    assert len([k for k in fields if expected[k]!=other[k]])==1
    pin=seal(entry,fields,expected)
    assert pin
    assert runtime_recall(pin,fields,expected,entry,scope,index,FOLDERS)
    assert not runtime_recall(pin,fields,other,entry,scope,index,FOLDERS)
    assert not runtime_recall(pin,fields,None,entry,scope,index,FOLDERS)
    assert not runtime_recall(pin,fields,expected,entry,dict(scope,source="different"),index,FOLDERS)
    assert not runtime_match(pin,fields[:-1],expected,entry)
    assert not runtime_match(pin,fields,{k:v for k,v in expected.items() if k!=fields[0]},entry)
    assert not runtime_match(pin,fields,dict(expected,extra=1),entry)
    assert not runtime_match(pin,fields,{**expected,fields[0]:True},entry)
    assert not runtime_match(pin,fields,{**expected,fields[0]:-1},entry)
    assert not runtime_match(pin,fields,{**expected,fields[0]:1<<32},entry)
    assert not runtime_match("0"*64,fields,expected,entry)
    assert not runtime_match(pin,fields,expected,dict(entry,expected=None))
    assert runtime_match(pin,list(reversed(fields)),expected,entry)
    matches=[runtime_match(pin,fields,dict(zip(fields,v[:-1],strict=True)),entry) for v in values]
    assert all(matches[::2]) and not any(matches[1::2])
    diff=sum(a[-1]!=b[-1] for a,b in zip(values[::2],values[1::2],strict=True))
    assert diff==locked(DIR/"boundary.json")["changed"][ip]["different"]
    return dict(ip=ip,script=sha(Path(__file__)),input_record=sha(BASE/ip/"run.json"),program=rec["source"],reference=rec["reference"],
        cases=len(values)//2,fields=fields,changed_keys=[k for k in fields if expected[k]!=other[k]],
        different=diff,same_hits=sum(matches[::2]),different_hits=sum(matches[1::2]),ms=rec["ms"])
if __name__=="__main__":
    assert not sys.flags.optimize
    verify=sys.argv[1:]==["verify"]
    if not verify:BASE.mkdir()
    report={k:evaluate(k,verify) for k in ALTER}
    if not verify:
        ARCHIVE.mkdir()
        lock(ARCHIVE/"evidence.json",report)
    assert report==locked(ARCHIVE/"evidence.json")
    print([(k,v["changed_keys"],v["different"],v["same_hits"],v["different_hits"]) for k,v in report.items()])
