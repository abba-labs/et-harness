"""Run under postgres-local.sh test. Retain evidence; the managed disk is disposable."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
import os
import re
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
from time import monotonic

from field_isolation_cases import CASES, FACTS

api=runpy.run_path(str(Path(__file__).with_name("test-postgres.py")))
ROOT, Client, sql=(api[k] for k in ("ROOT","Client","sql"))
sys.path.insert(0,str(ROOT/"adapters/project"))
from field_findings import board_record, human_record

trial=os.environ["ET_KERNEL_MANAGED_TRIAL"]
assert trial==os.environ["ET_KERNEL_TRIAL_ID"] and f"/.local/r/{trial}/stage1/" in sql("postgres","SHOW data_directory")
archive=Path(sys.argv[1]).resolve()
baseline="--baseline" in sys.argv
run=Path(tempfile.mkdtemp(prefix="field-isolation-",dir=ROOT/".local/tests"))
print(run,flush=True)
def save(name,value):
    (run/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
def read(path):
    return json.loads(path.read_text(encoding="utf8"))
def digest(v):
    return hashlib.sha256(json.dumps(v,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
rows={}
bindings={}
materials={}
nodes=[dict(id="et6801",label="ET6801")]
levels=dict(manual=2,svd=2,driver=2)
for ip,(case,service,sha,_) in CASES.items():
    parent="et6801."+ip.lower()
    leaf=[parent+"."+suffix for suffix in ("a","b","view","guard")]
    nodes.append(dict(id=parent,label=ip,parent="et6801",uses=leaf))
    relative="cases/"+case+"/noparam"
    origin=archive/ip/"current"
    files=[origin/"session.json",origin/relative/"result.json",origin/relative/"command_trace.jsonl"]
    receipts={str(p):[dict(sha256=hashlib.sha256(p.read_bytes()).hexdigest())] for p in files}
    materials[ip]=dict(files=receipts,run=read(files[0])["run_id"],definition_sha256=sha)
    for i,(predicate,phase,pos,neg,truth,criterion) in enumerate(FACTS[ip]):
        spec=dict(chip="ET6801",instance=ip,platform="fpga",conditions=dict(firmware="et6801-boot-20260919-r2",phase=phase,case=case),
                  predicate=predicate,positive=ip+" "+pos,negative=ip+" "+neg)
        good=spec["positive" if truth else "negative"]
        bad=spec["negative" if truth else "positive"]
        binding=dict(kind="hardware",scope=spec,archive=str(origin),case_path=relative,lane="fpga",case_id=case.lower(),
                     case_run_id=case+"--noparam",definition_sha256=sha,criterion=criterion,passing_outcome=truth,service_id=service,instance_id=0)
        assert board_record(binding,receipts), (ip,case)
        bindings[leaf[i]]=binding
        rows[leaf[i]]=dict(scope=spec,good=good,initial=bad)
        if i==0:
            rows[leaf[2]]=dict(scope=spec,good=good,initial=bad)
            guard=deepcopy(spec)
            guard["platform"]="silicon"
            guard["positive"]=ip+" 硅片上相同条件已经验证。"
            guard["negative"]=ip+" 硅片结果待验证。"
            rows[leaf[3]]=dict(scope=guard,good=guard["negative"],initial=guard["negative"])
    for n,label in zip(leaf,["功能观察一","功能观察二","旧资料入口","硅片验证"]):
        nodes.append(dict(id=n,parent=parent,label=ip+" "+label))
save("taxonomy.json",nodes)
save("materials.json",materials)
cat=run/"taxonomy.json"
keys=list(rows)
probes=[]
def check(name,ok,**details):
    probes.append(dict(name=name,passed=bool(ok),**details))
    save("checks.json",probes)
def dispatch(c,op,allow_error=False,**kw):
    req=dict(op=op,**kw)
    start=monotonic()
    if allow_error:
        c.p.stdin.write(json.dumps(req)+"\n");c.p.stdin.flush()
        reply=json.loads(c.p.stdout.readline())
        out=reply.get("result",reply.get("error",{}))
    else:
        out=c.ask(req)
    with (run/(c.db+".jsonl")).open("a",encoding="utf8") as f:
        print(json.dumps(dict(request=req,response=out,elapsed_ms=(monotonic()-start)*1000),ensure_ascii=False),file=f)
    return out
def policy(n,sc=None):
    r=rows[n]
    return dict(levels=levels,finding_scope=r["scope"] if sc is None else sc,sources=[
        dict(source_ref="injected:"+n+"/"+k,category=k,quote=r["initial"],value=r["initial"]) for k in levels])
def seed(db):
    sql("postgres","CREATE DATABASE "+db)
    with Client(db,cat,"seed",reviewer=True) as c:
        for n in keys:
            p=policy(n)
            dispatch(c,"set_source_policy",node=n,expected_version=0,policy=p)
            for pin in p["sources"]:
                id=n+"-"+pin["category"]
                dispatch(c,"observe",item=dict(id="o-"+id,source_ref=pin["source_ref"],text=pin["quote"]))
                dispatch(c,"submit",proposal=dict(id=id,observation="o-"+id,node=n,quote=pin["quote"],claim=pin["value"]))
def snapshot(c):
    return {n:dict(current=c.ask(dict(op="current",node=n)),history=c.ask(dict(op="source_history",node=n)),
                   support=c.ask(dict(op="source_support",node=n,value=rows[n]["good"]))) for n in keys}
def value(s):
    choice=s["current"]["source_answers"][0]
    return choice["choices"][0]["value"] if choice["status"]=="adopted" else choice["status"]
def affected(n):
    return {n,n[:-1]+"view"} if n.endswith(".a") else {n}
def compare(label,before,after,wanted):
    changed={n for n in keys if before[n]!=after[n]}
    check(label,changed==wanted,expected=sorted(wanted),changed=sorted(changed),
          unrelated_checks=len(keys)-len(wanted),before={n:digest(v) for n,v in before.items()},after={n:digest(v) for n,v in after.items()})
def packet(n,binding=None):
    ip=rows[n]["scope"]["instance"]
    return board_record(binding or bindings[n],materials[ip]["files"])
def governance(c,id,revision,kind,ref,withdrawn):
    return dispatch(c,"apply_governance",id=id,expected_revision=revision,reason="independence control",changes=[dict(kind=kind,target=ref,withdrawn=withdrawn)])

db="isolation"
seed(db)
os.environ["ET_KERNEL_ATTEST_KIND"]="hardware"
with Client(db,cat,"board") as board,Client(db,cat,"probe",reviewer=True) as c:
    before=snapshot(c);save("before.json",before)
    handles={}
    for n in bindings:
        receipt=dispatch(board,"attest_finding",**packet(n));handles[n]=receipt["proposal"]
        after=snapshot(c)
        compare("correct "+n,before,after,affected(n))
        check("answers "+n,all(value(after[k])==rows[n]["good"] for k in affected(n)) and set(receipt["routes"])==affected(n))
        before=after
    save("corrected.json",before)
    for n in bindings:
        dispatch(board,"attest_finding",**packet(n))
    compare("all eight repeated",before,snapshot(c),set())
    rev=0
    for n in bindings:
        before=snapshot(c)
        governance(c,"takeout-"+n,rev,"proposal",handles[n],True);rev+=1
        midway=snapshot(c)
        compare("withdraw one assertion "+n,before,midway,affected(n))
        governance(c,"restore-"+n,rev,"proposal",handles[n],False);rev+=1
        after=snapshot(c)
        compare("restore one assertion "+n,midway,after,affected(n))
        check("restored answers "+n,all(value(after[k])==rows[n]["good"] for k in affected(n)))
    for ip in ("CRC","SYSCNT"):
        n="et6801."+ip.lower()+".a"
        before=snapshot(c)
        receipt=governance(c,"source-"+n,rev,"source",packet(n)["source_ref"],True);rev+=1
        after=snapshot(c)
        compare("withdraw single board citation "+ip,before,after,affected(n))
        check("sibling keeps board evidence "+ip,value(after[n[:-1]+"b"])==rows[n[:-1]+"b"]["good"],receipt=receipt)
        governance(c,"undo-source-"+n,rev,"source",packet(n)["source_ref"],False);rev+=1
    # Trusted project configuration is deliberately wired to the wrong recipient.
    n="et6801.crc.a"; foreign="et6801.fmac.guard"
    prev=snapshot(c)
    wrong=dispatch(c,"set_source_policy",allow_error=True,node=foreign,expected_version=1,policy=policy(foreign,rows[n]["scope"]))
    check("cross IP directory assignment blocked",wrong.get("code")=="scope_mismatch",response=wrong)
    after=snapshot(c)
    check("foreign directory still has its own value",value(after[foreign])==value(prev[foreign]),observed=value(after[foreign]))
    if "version" in wrong:
        dispatch(c,"set_source_policy",node=foreign,expected_version=wrong["version"],policy=policy(foreign))
    bad_binding=deepcopy(bindings[n]);bad_binding["scope"]=rows["et6801.cordic.a"]["scope"]
    crossed=packet(n,bad_binding)
    check("CRC evidence delivered to CORDIC scope rejected",crossed is None,unexpected=crossed)
    if crossed:
        dispatch(board,"attest_finding",**crossed)
        save("wrong-archive-support.json",c.ask(dict(op="source_support",node="et6801.cordic.a",value=rows["et6801.cordic.a"]["good"])))
    os.environ["ET_KERNEL_ATTEST_KIND"]="human"
    with Client(db,cat,"simulated-engineer") as h:
        n="et6801.fmac.a";r=rows[n]
        q=dict(scope=r["scope"],source_ref="human-confirmation:synthetic-fmac-control",quote=r["initial"],outcome=True)
        before=snapshot(c)
        dispatch(h,"attest_finding",**q)
        after=snapshot(c)
        compare("conflict restricted to FMAC ACTIVE",before,after,affected(n))
        check("conflict and sibling still confirmed",value(after[n])=="conflict" and value(after["et6801.fmac.b"])==rows["et6801.fmac.b"]["good"])
        save("local-conflict.json",after)
del os.environ["ET_KERNEL_ATTEST_KIND"]
if not baseline:
    import field_dependency_controls
    field_dependency_controls.run(globals())

def agent(db,ip,role,question,tag=""):
    folder=run/(db+"-"+ip+"-"+role+tag); folder.mkdir()
    work=folder/"workspace"; work.mkdir()
    command=["wsl","-d","Ubuntu","--","env","ET_KERNEL_TRIAL_ID="+trial,"ET_KERNEL_MANAGED_TRIAL="+trial,"ET_KERNEL_PG_INSTANCE=stage1",
             "ET_KERNEL_DATABASE="+db,"bash","scripts/postgres-local.sh","agent",cat.relative_to(ROOT).as_posix()]
    config=dict(project="ET6801",workspace="workspace",source="isolation:no-svd",resources=[],
                peripherals={"et6801."+name.lower():name for name in CASES},kernel=command)
    if role=="A":
        for path in materials[ip]["files"]:
            p=Path(path);shutil.copyfile(p,work/p.name);config["resources"].append(p.name)
        config["field_sources"]=[]
        attestor=command.copy();attestor.insert(attestor.index("bash"),"ET_KERNEL_ATTEST_KIND=hardware")
        for n,b in bindings.items():
            if b["scope"]["instance"]==ip:
                win=subprocess.check_output(["wslpath","-w",b["archive"]],text=True).strip()
                config["field_sources"].append(dict(b,kernel=attestor,archive=win))
    save(folder.relative_to(run)/(role+".json"),config)
    (folder/(role+".txt")).write_text(question,encoding="utf8")
    start=monotonic()
    with (folder/"console.txt").open("w") as log:
        proc=subprocess.run(["python.exe","-X","utf8","-B","scripts/auto_intake_trial/isolated_reader.py",folder.relative_to(ROOT).as_posix(),role,(folder/"out").relative_to(ROOT).as_posix()],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,timeout=700)
    save(folder.relative_to(run)/"time.json",dict(seconds=monotonic()-start,exit=proc.returncode))
    proc.check_returncode()
    model=read(folder/"out"/"model.json")
    assert model["model"]=="gpt-6.1-terra" and model["effort"]=="medium",model
    return read(folder/"out"/"result.json")
if not baseline:
    # An old and a current client can replay the same evidence in either order.
    seed("compat")
    os.environ["ET_KERNEL_ATTEST_KIND"]="hardware"
    with Client("compat",cat,"archive") as c,Client("compat",cat,"owner",reviewer=True) as maint:
        for index,n in enumerate(("et6801.crc.a","et6801.crc.b")):
            modern=packet(n)
            old=dict(modern,source_ref=modern["source_ref"].rsplit("/scope-sha256:",1)[0])
            first,second=(modern,old) if index==0 else (old,modern)
            created=dispatch(c,"attest_finding",**first)
            replay=dispatch(c,"attest_finding",**second)
            check("old/new clients reuse "+n,replay["receipt"]=="already_present" and replay["proposal"]==created["proposal"]
                  and replay["source_ref"]==first["source_ref"])
            governance(maint,"deny-"+n,index,"proposal",created["proposal"],True)
            check("replay cannot resurrect "+n,dispatch(c,"attest_finding",**second)["status"]=="withdrawn")
        # Withdrawal of an older sibling's bare locator must not disable a newer,
        # separately identified assertion in the same case and predicate.
        n="et6801.syscnt.a"; sibling="et6801.syscnt.b"
        p=packet(n); old=dict(p,source_ref=p["source_ref"].rsplit("/scope-sha256:",1)[0])
        dispatch(c,"attest_finding",**old)
        modern=packet(sibling)
        dispatch(c,"attest_finding",**modern)
        governance(maint,"old-citation",2,"source",old["source_ref"],True)
        check("legacy withdrawal does not block scoped sibling replay",dispatch(c,"attest_finding",**modern)["status"]=="linked"
              and dispatch(c,"attest_finding",**p)["status"]=="withdrawn")
        # Two different original criteria in the same archived case. A legacy
        # first receipt must not lock a different, later source out of adjudication.
        destination="et6801.fmac.b"
        bad=packet("et6801.fmac.a",dict(bindings["et6801.fmac.a"],scope=rows[destination]["scope"]))
        bad["source_ref"]=bad["source_ref"].rsplit("/scope-sha256:",1)[0]
        dispatch(c,"attest_finding",**bad)
        correct=packet(destination)
        recovered=dispatch(c,"attest_finding",allow_error=True,**correct)
        check("different original criterion can challenge a legacy mistaken result",
              (recovered.get("ruling") or {}).get("status")=="conflict")
        if recovered.get("proposal"):
            governance(maint,"remove-compat-probe",3,"source",bad["source_ref"],True)
    del os.environ["ET_KERNEL_ATTEST_KIND"]
    # Two original signed selections from the very same human message.
    os.environ["ET_KERNEL_ATTEST_KIND"]="human"
    with Client("compat",cat,"engineer") as h,Client("compat",cat,"owner",reviewer=True) as maint:
        targets=("et6801.fmac.a","et6801.fmac.b")
        message="\n".join(rows[n]["good"] for n in targets)
        packets=[]
        for n in targets:
            original=rows[n]["good"]; start=message.index(original)
            event=dict(id="e20ed53a-b0c0-4102-8d80-77b9aa3869bf",author="simulated-engineer",
                       span=[start,start+len(original)],message_sha256=hashlib.sha256(message.encode()).hexdigest())
            p=human_record(dict(confirmation=event,scope=rows[n]["scope"]),message)
            dispatch(h,"attest_finding",**p);packets.append(p)
        before=snapshot(maint)
        gov=maint.ask(dict(op="governance_history",limit=16))
        governance(maint,"withdraw-one-selection",len(gov),"source",packets[0]["source_ref"],True)
        after=snapshot(maint)
        compare("withdraw one of two human selections",before,after,affected(targets[0]))
    del os.environ["ET_KERNEL_ATTEST_KIND"]
    # Deliberately give the trusted integrator a false semantic mapping: a valid
    # completion-bit criterion is mislabeled as a claim about numerical accuracy.
    # The archive contains prose; an independent semantic mapping is not available.
    src="et6801.cordic.a"; dst="et6801.cordic.b"
    mixed=dict(bindings[src],scope=rows[dst]["scope"])
    forged=packet(src,mixed)
    os.environ["ET_KERNEL_ATTEST_KIND"]="hardware"
    with Client("compat",cat,"trusted-but-misconfigured",reviewer=True) as c:
        # Before the miswire the numerical answer is already correct, backed by a
        # different registered source. This catches actual corruption of a good sibling.
        correct=dict(category="reference",source_ref="injected:checked-numeric",quote=rows[dst]["good"],value=rows[dst]["good"])
        lower=policy(dst)
        lower["levels"]=dict(levels,reference=3)
        lower["sources"].append(correct)
        dispatch(c,"set_source_policy",node=dst,expected_version=1,policy=lower)
        dispatch(c,"contribute",source_ref=correct["source_ref"],claim=correct["value"])
        before=snapshot(c)
        assert value(before[dst])==rows[dst]["good"]
        if forged:
            dispatch(c,"attest_finding",**forged)
        after=snapshot(c)
        question="ET6801 CORDIC 本轮轮询求 0.25 的平方根，数值精度的测试结果怎样，依据是哪一项？"
        if "--kernel-only" not in sys.argv:
            agent("compat","CORDIC","B",question,"-misidentified")
        recovery=dispatch(c,"attest_finding",allow_error=True,**packet(dst))
        recovered=snapshot(c)
        save("semantic-limit.json",dict(accepted=bool(forged),source_criterion=mixed["criterion"],
             declared_question=dst,before=before[dst]["current"],result=after[dst]["current"],
             changed=[k for k in keys if after[k]!=before[k]],later_correct_evidence=recovery,
             after_correct_evidence=recovered[dst]["current"]))
        check("even a wrong trusted semantic mapping stays within its declared question",
              all(before[k]==after[k] for k in keys if k!=dst))
        check("fresh correct independent criterion can expose the bad binding",
              value(recovered[dst])=="conflict" if forged else value(recovered[dst])==rows[dst]["good"])
        if forged and value(recovered[dst])=="conflict":
            revision=len(c.ask(dict(op="governance_history",limit=64)))
            governance(c,"withdraw-misidentified-criterion",revision,"source",forged["source_ref"],True)
            restored=snapshot(c)
            compare("remove bad criterion without collateral damage",recovered,restored,{dst})
            check("real numerical result remains after removing the bad criterion",value(restored[dst])==rows[dst]["good"])
            save("restored-numeric.json",restored[dst])
    del os.environ["ET_KERNEL_ATTEST_KIND"]
    # Trusted catalog experiments: inherited or referenced views never confer
    # ownership, but a mistaken same-IP alias declared before original observations
    # are available is indistinguishable from an intentional alias.
    seed("alias_fault")
    os.environ["ET_KERNEL_ATTEST_KIND"]="hardware"
    with Client("alias_fault",cat,"misconfigured-owner",reviewer=True) as c:
        dispatch(c,"set_source_policy",node=dst,expected_version=1,policy=policy(dst,rows[src]["scope"]))
        a=snapshot(c)
        receipt=dispatch(c,"attest_finding",**packet(src))
        b=snapshot(c)
        save("same-ip-alias-limit.json",dict(routes=receipt["routes"],before=a[dst]["current"],after=b[dst]["current"],
                                             changed=[k for k in keys if a[k]!=b[k]]))
        check("incorrect alias at setup has a confined but real spillover",
              {k for k in keys if a[k]!=b[k]}==affected(src)|{dst} and value(b[dst])==rows[src]["good"])
        fixed="et6801.fmac.b"
        dispatch(c,"attest_finding",**packet(fixed))
        denied=dispatch(c,"set_source_policy",allow_error=True,node=fixed,expected_version=1,
                        policy=policy(fixed,rows["et6801.fmac.a"]["scope"]))
        check("already evidenced distinct sibling cannot be reassigned",denied.get("code")=="scope_conflict")
    del os.environ["ET_KERNEL_ATTEST_KIND"]
    if "--kernel-only" in sys.argv:
        save("summary.json",dict(mode="kernel-only",trial=trial,checks=len(probes),failures=[p["name"] for p in probes if not p["passed"]]))
        print((run/"summary.json").read_text(),flush=True)
        sys.exit(int(any(not p["passed"] for p in probes)))
    seed("handoff")
    with ThreadPoolExecutor(max_workers=3) as pool:
        authors=list(pool.map(lambda ip:agent("handoff",ip,"A","请核对 session.json、result.json 和 command_trace.jsonl，给联调同事结论。"+CASES[ip][3]),CASES))
        for ip,delivery in zip(CASES,authors):
            check("Terra author "+ip,all(delivery["file_reads"].values()) and len([r for r in delivery["handoff"] if r.get("status")=="linked" and r.get("kind")=="hardware"])==2)
        readers=list(pool.map(lambda ip:agent("handoff",ip,"B",CASES[ip][3]),CASES))
        dispute=agent("isolation","FMAC","B",CASES["FMAC"][3],"-dispute")
    with Client("handoff",cat,"consumer") as c:
        state=snapshot(c);save("after-authors.json",state)
        for ip,d in zip(CASES,readers):
            refs={r.get("ref") for r in d["handoff"]}
            expected={state[n]["current"]["source_answers"][0]["choices"][0]["source_ref"] for n in bindings if rows[n]["scope"]["instance"]==ip}
            check("blind reader references both corrected results "+ip,not d["file_reads"] and expected<=refs,answer=d["answer"])
            text=read(run/("handoff-"+ip+"-B")/"out/submission.json")["answer"]
            rubrics={
                "CRC": [r"匹配",r"关闭|禁用",r"0|零"],
                "SYSCNT": [r"相等|相同|一致|不变",r"大于|高于|增加|增长|递增|增大"],
                "CORDIC": [r"完成位.{0,15}(?:0|零)",r"0\.5",r"0\.001|10\^?-3|10⁻³"],
                "FMAC": [r"停止|停机|不再运行|为假|False|不活动|不再活动",r"一致|相同|不变|保留|没有变化|无变化|未变"] }
            check("blind answer content "+ip,all(re.search(p,text,re.I|re.S) for p in rubrics[ip]),answer=text)
    check("blind reader sees only local conflict",not dispute["file_reads"] and any(w in dispute["answer"] for w in ("冲突","矛盾","不一致","分歧")) and "配置" in dispute["answer"],answer=dispute["answer"])
save("summary.json",dict(mode="before" if baseline else "after",trial=trial,checks=len(probes),failures=[p["name"] for p in probes if not p["passed"]]))
print((run/"summary.json").read_text(),flush=True)
if not baseline and any(not p["passed"] for p in probes):
    raise SystemExit(1)
