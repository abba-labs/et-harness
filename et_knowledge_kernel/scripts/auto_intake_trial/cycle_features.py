"""Derive source-level supplements from active, uniquely pinned, compiler-checked definitions.
This is an offline experiment. No kernel writes or modifications to the query host.
"""
from pathlib import Path
from time import perf_counter
from copy import deepcopy
import subprocess
import re
from collections import defaultdict

from cycle_author import AREA,ROOT,HAL,save,sha,read_json,digest,verified
from code_sources import directive_lines, IDENT, MASK
from code_dependencies import TOKEN
from feedback_credit import remember, choose

DOC=ROOT/"docs/evidence/demand-recovery"


def linux(p):
    return "/mnt/"+p.drive[0].lower()+p.as_posix()[2:]


def headers():
    """Use -dD line markers and -dM active macros from the same host build."""
    folders=[HAL.parent/"Inc",HAL.parents[1]/"CMSIS/Include",HAL.parents[1]/"CMSIS/Device/ST/STM32F4xx/Include"]
    source=AREA/"probe-one/probe.c"
    dest=AREA/"definitions"
    dest.mkdir(exist_ok=True)
    command=["wsl","-d","Ubuntu-22.04","-u","root","--exec","env","TMPDIR="+linux(dest),"gcc",
             "-E","-std=c11","-DSTM32F407xx","-DUSE_RTOS=0"]+["-I"+linux(f) for f in folders]
    def read(flag):
        return subprocess.check_output(command+[flag,linux(source)],encoding="utf8",errors="replace")
    all_lines=read("-dD")
    active=set(read("-dM").splitlines())
    src=None
    owners=defaultdict(list)
    for line in all_lines.splitlines():
        marker=re.match(r'^# \d+ "([^"]+)"',line)
        if marker:
            src=marker[1]
            continue
        if src and line.startswith("#define ") and line in active:
            match=re.match(r"#define ("+IDENT+")",line)
            if match:
                owners[Path(src).name].append((match[1],line,src))
    tables=defaultdict(list)
    for header,symbols in owners.items():
        paths=[f/header for f in folders if (f/header).is_file()]
        if len(paths)!=1:
            continue
        file,=paths
        file_hash=sha(file)
        code=file.read_text(encoding="utf-8-sig")
        lines=code.splitlines()
        physical=defaultdict(list)
        for logical,(lo,hi) in directive_lines(code,True)[0]:
            t=TOKEN.findall(logical)
            if t[:2]==["#","define"] and len(t)>=3:
                physical[t[2]].append((lo,hi,t))
        for name,definition,location in symbols:
            if location!=linux(file) or len(physical[name])!=1:
                continue
            lo,hi,original=physical[name][0]
            if original!=TOKEN.findall(definition):
                continue
            quote="\n".join(lines[lo-1:hi])
            tables[name].append(dict(file=file.name,sha=file_hash,symbol=name,start=lo,end=hi,quote=quote,
                                     tokens=original[3:],callable=definition.startswith("#define "+name+"(")))
    return {k:v[0] for k,v in tables.items() if len(v)==1}


def definitions(quote,table):
    t=TOKEN.findall(MASK.sub(" ",quote))
    direct={k for k,n in zip(t,t[1:]) if k in table and table[k]["callable"] and n=="("}
    return direct


def deps(roots,table):
    stack=list(roots)
    found=set()
    while stack:
        sym=stack.pop()
        if sym in found:
            continue
        found.add(sym)
        if len(found)>64:
            raise ValueError("Unbounded macro closure")
        for k in table[sym]["tokens"]:
            if k in table and k not in found:
                stack.append(k)
    return sorted(found)


def identity(row):
    return digest([row[k] for k in ("file","sha","symbol","start","end","quote")])


def derive(table):
    """Use DCMI only. No reference to new questions, new answers or the names of new IPs."""
    old=read_json(DOC/"results.json")["cases"]["dcmi"]
    execution=read_json(DOC/"probes.json")["execution"]
    bad=[b for b in old["readers"] if b["arm"]=="repair" and (b["unsupported"] or b["hard"])]
    warnings="\n".join(reason for b in bad for reason in b["unsupported"]+b["hard"])
    active=set(re.findall(IDENT,warnings)) & table.keys()
    cases=execution["runs"]
    assert len(cases)>=2 and all(x["rows"]==cases[0]["rows"] for x in cases)
    # Require a witnessed change of status when only the lock input changes.
    outcomes=defaultdict(dict)
    for line in cases[0]["rows"]:
        state,lock,status,*_=map(int,line.split())
        outcomes[state][lock]=status
    changed={x[1] for x in outcomes.values() if set(x)=={0,1} and x[0]!=x[1]}
    historical=read_json(DOC/"protocol.json")["cases"]["dcmi"]
    file=Path(historical["file"])
    assert sha(file)==execution["driver"]==historical["sha"]
    first,last=execution["span"]
    body="\n".join(file.read_text(encoding="utf-8-sig").splitlines()[first-1:last])
    assert digest(body)==execution["resume"]
    eligible={}
    for k in active & definitions(body,table):
        row=table[k]
        if row["sha"]!=execution["dependencies"].get(row["file"]):
            continue
        names=re.findall(r"\breturn\s+("+IDENT+r")\s*;",row["quote"])
        header=(HAL.parent/"Inc"/row["file"]).read_text(encoding="utf-8-sig")
        vals={int(v,0) for n in names for v in re.findall(r"\b"+re.escape(n)+r"\s*=\s*(0x[0-9a-fA-F]+|\d+)U?\b",header)}
        if vals and vals==changed:
            eligible[k]=identity(row)
    memory=remember({},event=sha(DOC/"probes.json"),verified=eligible,failures=len(bad))
    return dict(active=sorted(active),changed=sorted(changed),memory=memory,source=sha(DOC/"results.json"),
                counterexample=sha(DOC/"probes.json"),function_body=digest(body))


def bundle(original,task,table,arm,memory):
    shelf=deepcopy(original)
    pins={}
    for card in shelf["current"]["proposals"]:
        text=card["proposal"]["quote"]
        options=definitions(text,table)
        fixed={k for k in options if "return" in table[k]["tokens"]}
        if arm=="feedback":
            roots=choose(memory,{k:identity(table[k]) for k in options})
        elif arm=="unchanged":
            roots=set()
        elif arm=="fixed_return":
            roots=fixed
        elif arm=="all_called":
            roots=options
        else:
            raise ValueError(arm)
        for key in deps(roots,table):
            row=table[key]
            owner=task["node"]+"/driver/"+row["file"]
            pins[owner]=row["sha"]
            ref=f'code:sha256:{row["sha"]}#{owner}/{key}'
            extra={k:row[k] for k in ("file","symbol","start","end","quote")}
            extra["source_ref"]=ref
            extra["build"]="STM32F407xx, USE_RTOS=0"
            if not any(x["source_ref"]==ref for x in card.get("macro_definitions",[])):
                card.setdefault("macro_definitions",[]).append(extra)
    return shelf,pins
