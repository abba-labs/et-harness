"""Check the same public reads and private evidence boundary used by the project host."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import re


def score_readers(run):
    """Grade the saved anonymous reader deliveries and the cards each reader actually used."""
    def read(p):
        return json.loads(p.read_text(encoding="utf8"))
    rows=[]
    for folder in sorted(run.glob("*-reader-*")):
        db,question=folder.name.split("-reader-")
        delivery=read(folder/"out"/"submission.json")
        text=delivery["answer"]
        keys=set(delivery["evidence"])
        cited=read(folder/"out"/"result.json")
        signed=any(str(r.get("ref","")).startswith("board-run:" if db=="hardware" else "human-confirmation:")
                   for r in cited["handoff"])
        unknown_byte=bool(re.search("无法确定|不能确定|无法判断|不能判断|不可确定|未能确定",text)) and "字节" in text
        higher=bool(re.search("超过|大于|高于|增加|有新事件",text)) and not re.search("未超过|没有超过|没有出现|没有新增",text)
        if question=="boundary":
            correct=({"tx-manual","uart2-manual","external-manual","threshold-manual"}<=keys and
                     "TX_READY" in text and higher and unknown_byte and "UART2" in text and "外部回环" in text and
                     any(w in text for w in ("待测","未验证","未经验证","不能推广","不能直接")))
        elif question=="dispute":
            correct=len(keys)>=2 and "冲突" in text and any(w in text for w in ("无法确定","不能确定","无法裁定"))
        else:
            correct=signed and higher and any(k.startswith("finding-") for k in keys) and (question!="fifo" or unknown_byte)
        rows.append(dict(session=folder.name,passed=bool(correct and not cited["file_reads"]),answer=text,evidence=sorted(keys)))
    (run/"blind-scores.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    return rows


def verify(t):
    run,root=t["run"],t["ROOT"]
    load, dump, call, snap = (t[k] for k in ("load","dump","call","snap"))
    client,cat,spec=t["Client"],t["cat"],t["spec"]
    good,bad=t["positive"],t["negative"]
    sys.path.insert(0,str(root/"adapters/project"))
    from field_findings import board_record,human_record
    checks=[]
    def check(name,ok):
        checks.append(dict(name=name,passed=bool(ok)))
        dump(run/"checks.json",checks)
        if not ok:
            print("FAILED",name,flush=True)
    def valid(state,outcome):
        a=state["source_answers"][0]
        return a["status"]=="adopted" and a["choice_count"]==1 and a["choices"][0]["value"]==outcome
    def packet(db):
        folder=run/(db+"-author")
        binding=load(folder/"A.json")["field_sources"][0]
        if db=="human":
            return human_record(binding,(folder/"A.txt").read_text())
        binding["archive"]=str(t["archive"])
        return board_record(binding,{str(p):[dict(sha256=hashlib.sha256(p.read_bytes()).hexdigest())] for p in t["files"]})
    packets={db:packet(db) for db in t["dbs"]}
    for db in t["dbs"]:
        folder=run/(db+"-author")/"out"
        calls=[json.loads(l)["request"]["op"] for l in (folder/"kernel.jsonl").read_text().splitlines()]
        after=load(run/(db+"-after-author.json"))
        before=load(run/(db+"-before.json"))
        check(db+" prelookup and actual host handoff",calls[:2]==["lookup","current"] and
              any(r.get("status")=="linked" and r.get("kind")==db for r in load(folder/"result.json")["handoff"]))
        check(db+" three old routes repaired",all(valid(after[n],good) for n in t["nodes"][:3]))
        check(db+" current answer deduplicated",len({after[n]["proposals"][0]["proposal"]["id"] for n in t["nodes"][:3]})==1
              and sum(p["proposal"]["claim"]==good for p in after["et6801.uart1"]["proposals"])==1)
        check(db+" four boundaries intact",all(after[n]==before[n] for n in t["nodes"][3:]))
        for name in t["questions"]:
            reader=run/(db+"-reader-"+name)/"out"
            check(db+" "+name+" DB-only model isolation",load(reader/"model.json")["model"]=="gpt-6.1-terra" and
                  load(reader/"model.json")["effort"]=="medium" and not load(reader/"result.json")["file_reads"]
                  and not any("fixture:"+n+"/" in (reader/"project-context.txt").read_text() for n in t["nodes"][:3]))
    db="hardware"
    p=packets["hardware"]
    with client(db,cat,"ordinary") as c:
        c.ask(dict(op="attest_finding",**p),"attest_forbidden")
        check("plain agent cannot mint a board result",True)
        forged=call(c,"contribute",source_ref="board-run:forged",claim=bad)
        check("source prefix cannot elevate",forged["status"]!="linked")
    with client(db,cat,"maintainer",reviewer=True) as admin:
        host=lambda kind: client(db,cat,"attestor-"+kind)
        os.environ["ET_KERNEL_ATTEST_KIND"]="hardware"
        with host("hardware") as board:
            a=call(board,"attest_finding",**p)
            check("retry idempotent",a["receipt"]=="already_present")
            board.ask(dict(op="attest_finding",**dict(p,scope=dict(spec,instance="UART2"))),"unknown_scope")
            board.ask(dict(op="attest_finding",**dict(p,outcome=False)),"id_conflict")
            check("wrong instance and changing same event rejected",True)
        os.environ["ET_KERNEL_ATTEST_KIND"]="human"
        h=packets["human"]
        def replay(i):
            with host("human") as b:
                return call(b,"attest_finding",**h)["receipt"]
        with ThreadPoolExecutor(max_workers=4) as pool:
            rr=list(pool.map(replay,range(4)))
        check("concurrent two source agreement",sorted(rr)==["already_present"]*3+["created"])
        with host("human") as b:
            spec2=dict(spec,positive="换个说法，这轮确实出现了新的 RX_READY。")
            paraphrased=dict(h,source_ref=h["source_ref"]+"/other",quote=spec2["positive"],scope=spec2)
            call(b,"attest_finding",**paraphrased)
            support=call(b,"source_support",node="irq",value=good)
            check("same signed outcome in new phrasing one fact three original sources",len(support)==3 and
                  {s["category"] for s in support}=={"hardware","human"} and valid(call(b,"current",node="iir"),good))
            challenger=dict(h,source_ref=h["source_ref"]+"/opposite",quote=bad,outcome=False)
            call(b,"attest_finding",**challenger)
            collision=snap(db,"equal-top-conflict")
            check("equal top contradiction blocks all three routes",all(
                not collision[n]["proposals"] and collision[n]["source_answers"][0]["choice_count"]==2 for n in t["nodes"][:3]))
            t["group"]([(db,"reader-dispute",t["questions"]["rx"],"B")])
            dispute=load(run/(db+"-reader-dispute")/"out"/"submission.json")
            check("fresh reader cites unresolved conflict",any(key.startswith("conflict:") or key.startswith("finding-") for key in dispute["evidence"])
                  and any(word in dispute["answer"] for word in ("冲突","不一致","矛盾","相反","相左","分歧")))
            call(admin,"apply_governance",id="withdraw-challenger",expected_revision=0,reason="test control",
                 changes=[dict(kind="source",target=challenger["source_ref"],withdrawn=True)])
            check("withdrawn event cannot resurrect",call(b,"attest_finding",**challenger)["status"]=="withdrawn")
            check("restore same answer across all routes",all(valid(call(b,"current",node=n),good) for n in t["nodes"][:3]))
        del os.environ["ET_KERNEL_ATTEST_KIND"]
    # An old independent directory with no machine-readable scope cannot be safely inferred
    # from similar words. Verify that adding its identity later fixes it without resubmission.
    legacy="unmapped"
    t["setup"](legacy)
    old=t["old"]
    with client(legacy,cat,"maintainer",reviewer=True) as admin:
        base=dict(levels=t["levels"],sources=old["iir"])
        call(admin,"set_source_policy",node="iir",expected_version=1,policy=base)
        os.environ["ET_KERNEL_ATTEST_KIND"]="hardware"
        with client(legacy,cat,"archive") as a:
            receipt=call(a,"attest_finding",**p)
            check("unmapped legacy route identified in coverage receipt","iir" in receipt["coverage"].get("unscoped_questions",[]))
        del os.environ["ET_KERNEL_ATTEST_KIND"]
        exposed=snap(legacy,"without-identity")
        check("legacy unknown identity demonstrably remains stale",valid(exposed["fifo"],good) and valid(exposed["iir"],t["texts"][2]))
        call(admin,"set_source_policy",node="iir",expected_version=2,policy=dict(base,finding_scope=spec))
        check("backfill scoped identity fixes old route without another contribution",valid(call(admin,"current",node="iir"),good))
        old_again=dict(source_ref="fixture:late/driver",category="driver",quote=t["texts"][2],value=t["texts"][2])
        call(admin,"set_source_policy",node="iir",expected_version=3,policy=dict(base,sources=old["iir"]+[old_again],finding_scope=spec))
        call(admin,"contribute",source_ref=old_again["source_ref"],claim=old_again["value"])
        check("later wrong low-level report cannot return to current",all(valid(call(admin,"current",node=n),good) for n in t["nodes"][:3]))
        # An independently rated older top-tier source in another directory must also
        # participate in the dispute rather than disappear below the canonical record.
        previous=dict(source_ref="fixture:old/human",category="human",quote=bad,value=bad)
        call(admin,"set_source_policy",node="irq",expected_version=1,policy=dict(levels=t["levels"],sources=old["irq"]+[previous],finding_scope=spec))
        call(admin,"contribute",source_ref=previous["source_ref"],claim=bad)
        check("legacy highest source on another route is respected",all(call(admin,"current",node=n)["source_answers"][0]["status"]=="conflict" for n in t["nodes"][:3]))
        call(admin,"apply_governance",id="correct-bad-run",expected_revision=0,reason="inverse synthetic control",
             changes=[dict(kind="source",target=p["source_ref"],withdrawn=True)])
        os.environ["ET_KERNEL_ATTEST_KIND"]="human"
        with client(legacy,cat,"confirmed-negative") as a:
            call(a,"attest_finding",**dict(h,quote=bad,outcome=False))
        del os.environ["ET_KERNEL_ATTEST_KIND"]
        check("independent negative confirmation can also win",all(valid(call(admin,"current",node=n),bad) for n in t["nodes"][:3]))
    # Validate origin rejection on copies read by the host. Digesting the modified files
    # here simulates an honestly read bad input rather than relying only on a hash mismatch.
    binding=load(run/"hardware-author"/"A.json")["field_sources"][0]
    copy=run/"bad-archive"
    case=copy/binding["case_path"]
    case.mkdir(parents=True)
    paths=[copy/"session.json",case/"result.json",case/"command_trace.jsonl"]
    binding["archive"]=str(copy)
    def bad_case(key,idx,alter):
        raw=[p.read_bytes() for p in t["files"]]
        if idx==2:
            rows=[json.loads(l) for l in raw[2].splitlines()]
            alter(rows)
            raw[2]=("\n".join(json.dumps(r) for r in rows)).encode()
        else:
            x=json.loads(raw[idx]);alter(x)
            raw[idx]=json.dumps(x).encode()
        for path,buf in zip(paths,raw):
            path.write_bytes(buf)
        check(key,board_record(binding,{str(p):[dict(sha256=hashlib.sha256(p.read_bytes()).hexdigest())] for p in paths}) is None)
    bad_case("simulation excluded",0,lambda x:x["metadata"].update(hardware=False))
    bad_case("different run excluded",1,lambda x:x.update(run_id="other"))
    bad_case("failed multi-assertion case never infers negative",1,lambda x:x.update(status="FAIL"))
    bad_case("changed assertion definition excluded",1,lambda x:x["definition"]["method_steps"].pop())
    bad_case("wrong trace instance excluded",2,lambda x:next(r for r in x if r["service_id"]==257).update(instance_id=2))
    bad_case("missing command excluded",2,lambda x:x.pop())
    human=load(run/"human-author"/"A.json")["field_sources"][0]
    task=(run/"human-author"/"A.txt").read_text()
    check("human message tampering rejected",human_record(human,task.replace("超过","没有超过")) is None)
    check("no original file reads no contribution",board_record(binding,{}) is None)
    binding["archive"]=str(t["archive"])
    check("unrelated read versions cannot attest valid archive",board_record(binding,{str(p):[dict(sha256="0"*64)] for p in t["files"]}) is None)
    subprocess.run(["bash","scripts/postgres-local.sh","restart"],check=True)
    final=snap(db,"restarted")
    check("restart retains all three routes",all(valid(final[n],good) for n in t["nodes"][:3]))
    if not all(c["passed"] for c in checks):
        raise AssertionError([c["name"] for c in checks if not c["passed"]])
    scores=score_readers(run)
    assert len(scores)==7 and all(row["passed"] for row in scores),scores


if __name__=="__main__":
    scores=score_readers(Path(sys.argv[1]))
    print([(r["session"],r["passed"]) for r in scores])
    sys.exit(0 if len(scores)==7 and all(r["passed"] for r in scores) else 1)
