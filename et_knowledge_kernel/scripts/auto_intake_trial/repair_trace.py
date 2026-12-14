"""Instrument actual numeric header constants observed in the C harness. Never exposed to test readers."""
from repair_read import LAB,inputs,spec,sha,digest,save,lock,locked,read_json,Path,sys,perf_counter,elapsed,cf,verify_source
from repair_source import HAL,subprocess,re
from repair_oracle import linux
import collections
from functools import lru_cache
FOLDERS=[HAL.parent/"Inc",HAL.parents[1]/"CMSIS/Include",HAL.parents[1]/"CMSIS/Device/ST/STM32F4xx/Include"]
def compile_setup(c,d):
    wsl=["wsl","-d","Ubuntu-22.04","-u","root","--exec","env","TMPDIR="+linux(d)]
    return wsl,wsl+["gcc","-std=c11","-D"+c["chip"],"-DUSE_RTOS=0"]+["-I"+linux(p) for p in FOLDERS]
def resolve(c,d,table):
    """Use the line marker of the active definition, additionally matching -dM and the literal original."""
    _,cc=compile_setup(c,d)
    def pp(flag):
        return subprocess.check_output(cc+["-E",flag,linux(d/"probe.c")],encoding="utf-8",errors="replace").splitlines()
    active=set(pp("-dM"))
    h=FOLDERS[0]/("stm32f4xx_hal_"+Path(c["file"]).stem.split("_hal_")[-1]+".h")
    original=h.read_text(encoding="utf-8-sig").splitlines()
    loc=None
    lineno=0
    seen=collections.defaultdict(list)
    for line in pp("-dD"):
        marker=re.match(r'^# (\d+) "([^"]+)"',line)
        if marker:
            lineno=int(marker[1])
            loc=marker[2]
            continue
        if loc==linux(h) and line in active and line.startswith("#define "):
            match=re.match(r"#define ([A-Za-z_]\w*)\s+(\S.*)",line)
            if match and match[1] not in table and 0<lineno<=len(original):
                text=original[lineno-1]
                tokens=cf.TOKEN.findall(line)
                if cf.TOKEN.findall(text)==tokens and not text.rstrip().endswith("\\"):
                    key=match[1]
                    seen[key].append(dict(file=h.name,sha=sha(h),symbol=key,start=lineno,end=lineno,
                                    quote=text,tokens=tokens[3:],callable=False))
        lineno+=1
    return {k:v[0] for k,v in seen.items() if len(v)==1}

def numeric(source,table):
    """Recognise the integer expression subset used by the register probes; no pointer-like macros."""
    known={}
    def scalar(k,stack):
        if k in known:return known[k]
        if k in stack or len(stack)>=32:return False
        info=table[k]
        if info["callable"] or not info["tokens"]:return False
        for token in info["tokens"]:
            if re.fullmatch(r"(?:0x[\da-fA-F]+|\d+)[uUlL]*|u?int(?:8|16|32|64)_t|[&()~^|+\-<>]",token):continue
            if token not in table or not scalar(token,stack|{k}):return False
        known[k]=True
        return True
    roots=set(cf.TOKEN.findall(cf.MASK.sub(" ",source))) & table.keys()
    for k in roots:scalar(k,set())
    return sorted(known)
def probe(ip):
    t0=perf_counter()
    c,s,body,t,o=inputs(ip)
    d=LAB/"checks"/ip/"probe-one"
    src=(d/"reference.c").read_text(encoding="utf8")
    ext=resolve(c,d,t)
    verify_source(ext)
    tab=dict(t,**ext)
    code=src[src.index("#endif\n")+7:]
    names=numeric(code,tab)
    verify_source({k:tab[k] for k in names})
    prefix=["static unsigned used[%d];"%len(names),"static void mark(unsigned i) { used[i]=1; }"]
    for i,k in enumerate(names):
        value="".join(tab[k]["tokens"])
        prefix+=["#undef "+k,"#define "+k+" (mark("+str(i)+"), ("+value+"))"]
    program=src[:len(src)-len(code)]+"\n".join(prefix)+"\n"+code
    end=program.rindex("return 0;")
    program=program[:end]+('for(unsigned i=0;i<%d;i++) if(used[i]) fprintf(stderr,"%%u\\n",i);\n'%len(names))+program[end:]
    f=d/"instrumented.c"
    f.write_text(program,encoding="utf8")
    wsl,cc=compile_setup(c,d)
    a="".join("%d %d\n"%(x[0],x[-1] if len(x)>1 else 0) for x,y in o["rows"])
    results=[]
    for mode in ("-O0","-O2"):
        exe=d/"watch"
        assert not exe.exists()
        try:
            with (d/("watch"+mode+".log")).open("wb") as err:
                subprocess.run(cc+[mode,linux(f),"-o",linux(exe)],check=True,stderr=err)
            run=subprocess.run(wsl+[linux(exe)],check=True,capture_output=True,input=a,encoding="utf8")
            assert digest(run.stdout)==o["digests"][0]==o["digests"][1]
            results.append([names[int(v)] for v in run.stderr.splitlines()])
        finally:
            exe.unlink(missing_ok=True)
    assert results[0] and results[0]==results[1]
    r=dict(ip=ip,ms=elapsed(t0),added=ext,names=names,executed=results[0],instrumented=sha(f),oracle=sha(d.parent/"oracle.json"),
           script=sha(Path(__file__)),raw_size=sum(len(tab[k]["quote"]) for k in results[0]))
    lock(d.parent/"coverage.json",r)
    print(ip,"active-only additions",len(ext),"used",len(r["executed"]),r["raw_size"],r["executed"],flush=True)
@lru_cache(None)
def trace(ip):
    p=LAB/"checks"/ip
    r=locked(p/"coverage.json")
    assert r["script"]==sha(Path(__file__)) and sha(p/"oracle.json")==r["oracle"] and sha(p/"probe-one/instrumented.c")==r["instrumented"]
    c,s,b,table,o=inputs(ip)
    verify_source(r["added"])
    table.update(r["added"])
    verify_source({k:table[k] for k in r["executed"]})
    return r
def gaps(ip,sel):
    return sorted(set(trace(ip)["executed"])-set(sel))
if __name__=="__main__":
    for ip in spec()["cases"]:probe(ip)
