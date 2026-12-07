"""Exercise the fixed-version default verifier via the normal PostgreSQL JSONL entry point."""
import copy
import hashlib
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+"\n",encoding="utf-8")


def policy_rule(case):
    def pinned(item):
        ref = item["source_ref"].rsplit(" # L",1)[0]
        path = subprocess.check_output(["wslpath","-u",ref],text=True).strip()
        return {"source_path":path,"source_ref":ref,"sha256":case["hashes"][item["source_ref"]].lower()}
    return {"id":"crc-u32-seed","root":"original","node":case["node"],**pinned(case["definition"]),
            "function":"CRC_initConfigStruct","parameter_type":"CRC_ConfigParams","parameter":"config","field":"initialValue",
            "claim_forms":["ET6801 SDK 的 CRC 初始化函数默认将初始种子设置为 {value}。",
                           "该版本 ET6801 SDK 的 CRC_initConfigStruct 将配置结构体的 initialValue 默认设为 {value}。"],
            "supporting_sources":[pinned(case["example"])]}


def submit(c, root_id, case, suffix, item, claim, target=None):
    obs = dict(item,id=root_id+"-obs-"+suffix)
    c.ask({"op":"observe","item":obs})
    proposal = {"id":root_id if target is None else root_id+"-"+suffix, "node":case["node"],
                "quote":obs["text"],"observation":obs["id"],"claim":claim}
    if target is not None:
        proposal["link"]={"target":target,"relation":"conflicts","reason":case["conflict_reason"]}
    req = {"op":"submit","proposal":proposal}
    c.ask(req)
    return req


def fetch(c, op, case):
    matches = c.ask({"op":"lookup","clues":case["question"]})
    assert matches[0]["node"]==case["node"]
    return c.ask({"op":op,"node":matches[0]["node"]})["proposals"]


def run(fixture, Client, sql, parallel, project):
    case=json.loads(fixture.read_text(encoding="utf-8"))
    stamp=datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    db="et_auto_"+stamp
    checks_db="et_rule_checks_"+stamp
    folder=project/".local/tests"/db
    folder.mkdir(parents=True)
    catalog=folder/"taxonomy.json"
    write(catalog,case["taxonomy"])
    rule=policy_rule(case)
    policy=Path(os.environ["ET_KERNEL_PG_STATE"])/"policies"/(db+".json")
    policy.parent.mkdir(exist_ok=True)
    write(policy,{"database":db,"rules":[rule]})
    write(folder/"policy.json",{"database":db,"rules":[rule]})
    sql("postgres","CREATE DATABASE "+db)
    def client(name,reviewer=False):
        return Client(db,catalog,name,reviewer=reviewer,policy=policy)
    def history(c):
        return c.ask({"op":"history","target":"original"})
    with client("sdk-agent") as c,client("fixture-old-review",True) as old:
        submit(c,"original",case,"old",case["example"],case["injected_error"])
        decision={"id":"simulate-old-error","target":"original","chosen":"original","expected_count":1,"expected_review":0,
                  "reason":"隔离测试，模拟曾经误采纳了测试用例中的 0U"}
        old.ask({"op":"review","decision":decision})
        before=fetch(c,"current",case)
        assert [p["proposal"]["claim"] for p in before]==[case["injected_error"]]
        req=submit(c,"original",case,"fix",case["definition"],case["correct_claim"],"original")
        automatic=c.auto_review
        correction_ms=round(c.last_elapsed_ms,3)
        assert automatic and automatic["status"]=="adopted",automatic
        assert automatic["verification"]["value"]==0xFFFFFFFF
        assert c.ask(req)=="already_present" and len(history(c)["reviews"])==2
        c.ask({"op":"review","decision":decision},"review_forbidden")
        assert c.ask({"op":"recheck","target":"original"})["reason"]=="not_contested"
    with client("new-read-session") as reader:
        after=fetch(reader,"current",case)
        assert len(after)==1 and after[0]["proposal"]["claim"]==case["correct_claim"]
        assert after[0]["verification"]==automatic["verification"]
        assert fetch(reader,"context",case)==after
    with client("another-agent") as c:
        submit(c,"original",case,"repeat",case["example"],case["injected_error"],"original-fix")
        assert c.auto_review["chosen"]=="original-fix"
        audit=history(c)
        assert [r["reviewer"] for r in audit["reviews"]]==["fixture-old-review","kernel/source-default","kernel/source-default"]
        assert all("verification" in r["decision"] for r in audit["reviews"][1:])
        assert audit["current"]=="original-fix"
    report={"database":db,"policy":str(folder/"policy.json"),"old_output":before,"new_output":after,"automatic":automatic,"correction_ms":correction_ms,"history":audit}
    with client("dependency-maintainer",True) as maintainer:
        prior=fetch(maintainer,"current",case)
        ref=rule["supporting_sources"][0]["source_ref"]
        def availability(name,revision,withdrawn):
            return maintainer.ask(dict(op="apply_governance",id=name,expected_revision=revision,reason=name,
                changes=[dict(kind="source",target=ref,withdrawn=withdrawn)]))
        removed=availability("retire-supporting-file",0,True)
        assert removed["affected_nodes"]==[case["node"]]
        assert not fetch(maintainer,"current",case) and history(maintainer)["current"] is None
        restored=availability("restore-supporting-file",1,False)
        assert fetch(maintainer,"current",case)==prior
        report["supporting_file_governance"]=[removed,restored]
    print("Automatic correction and replay passed",flush=True)

    sql("postgres","CREATE DATABASE "+checks_db)
    rules=[]
    requests=[]
    for key,reason in [
        ("different-hash","source_version_mismatch"),("missing-source","source_unavailable"),
        ("different-source","candidate_source_not_pinned"),("forged-quote","candidate_quote_mismatch"),
        ("extra-meaning","claim_scope_or_wording_unrecognized"),("no-winner","no_unique_source_backed_candidate"),
        ("two-winners","no_unique_source_backed_candidate"),("conditional","unsupported_function_body"),
        ("reassigned","field_assignment_not_unique"),("disabled","conditional_or_nested_function"),
        ("literal-change","adopted"),("racing","adopted"),("drift-recovery","source_version_mismatch")]:
        rule_id="case-"+key
        policy_case=copy.deepcopy(rule)
        policy_case.update(id=rule_id,root=rule_id)
        evidence=dict(case["definition"])
        claim=case["correct_claim"]
        if key=="different-hash":
            policy_case["sha256"]="0"*64
        elif key=="missing-source":
            policy_case["source_path"]=str(folder/"absent.c")
        elif key=="different-source":
            evidence["source_ref"]="other-sdk.c # L82"
        elif key=="forged-quote":
            evidence["text"]="config->initialValue = 0xFFFFFFFFU; /* not in this file */"
        elif key=="extra-meaning":
            claim+="芯片复位后也必然具有同一数值。"
        elif key=="no-winner":
            claim=claim.replace("0xFFFFFFFFU","12")
        elif key in {"conditional","reassigned","disabled","literal-change","drift-recovery"}:
            path=folder/(key+".c")
            signature=case["definition"]["source_context"]
            assignment="config->initialValue = 0x35U;"
            lines=[signature,"{",assignment,"}"]
            if key=="conditional": lines.insert(2,"if (config->mode)")
            if key=="reassigned": lines.insert(3,"config->initialValue = 0x36U;")
            if key=="disabled": lines=["#if 0",*lines,"#endif"]
            raw=("\n".join(lines)+"\n").encode()
            path.write_bytes(raw)
            policy_case.update(source_path=str(path),source_ref="synthetic/"+path.name,sha256=hashlib.sha256(raw).hexdigest())
            evidence.update(text=assignment,source_ref=policy_case["source_ref"]+f" # L{lines.index(assignment)+1}")
            if key=="drift-recovery":
                pristine=raw
                path.write_bytes(raw.replace(b"0x35U",b"0x36U"))
            claim=claim.replace("0xFFFFFFFFU","0x35U")
        rules.append(policy_case)
        requests.append((key,rule_id,reason,evidence,claim))
    test_policy=folder/"checks-policy.json"
    write(test_policy,{"database":checks_db,"rules":rules})
    # Seed ordinary unresolved contributions without rules, then exercise rechecks as independent clients.
    with Client(checks_db,catalog,"fixture-contributor") as c:
        for key,rid,reason,evidence,claim in requests:
            submit(c,rid,case,"old",case["example"],case["injected_error"])
            if key!="drift-recovery":
                submit(c,rid,case,"fix",evidence,claim,rid)
            if key=="two-winners":
                submit(c,rid,case,"another-fix",evidence,claim,rid)
        assert fetch(c,"current",case)==[]
    def check_root(rid):
        with Client(checks_db,catalog,"ordinary-client",policy=test_policy) as c:
            return c.ask({"op":"recheck","target":rid})
    report["checks"]={}
    with Client(checks_db,catalog,"audit",policy=test_policy) as c:
        for key,rid,reason,evidence,claim in requests:
            if key=="drift-recovery":
                submit(c,rid,case,"fix",evidence,claim,rid)
                assert c.auto_review["reason"]==reason
            if key=="racing":
                results=parallel([lambda:check_root(rid),lambda:check_root(rid)])
                assert sorted(v["status"] for v in results)==["adopted","not_applicable"],results
                verdict=next(v for v in results if v["status"]=="adopted")
            else:
                verdict=c.ask({"op":"recheck","target":rid})
            h=c.ask({"op":"history","target":rid})
            if reason=="adopted":
                assert verdict["status"]=="adopted" and len(h["reviews"])==1,verdict
                if key=="literal-change":
                    assert verdict["verification"]["value"]==53
            else:
                assert verdict=={"status":"pending","reason":reason},(key,verdict)
                assert not h["reviews"] and h["current"] is None
                assert all(p["knowledge_state"]=="contested" for p in h["entries"])
            report["checks"][key]=verdict
        drift=next(r for r in rules if r["id"]=="case-drift-recovery")
        Path(drift["source_path"]).write_bytes(pristine)
        resumed=c.ask({"op":"recheck","target":drift["root"]})
        assert resumed["status"]=="adopted" and resumed["verification"]["value"]==53
        report["recovered_after_source_restored"]=resumed
        assert c.ask({"op":"recheck","target":"unbound"})["reason"]=="no_configured_rule"
        c.ask({"op":"recheck","target":requests[0][1],"source_path":"/arbitrary.c"},"invalid_request")
    report["checks_database"]=checks_db
    write(folder/"auto-review-report.json",report)
    print("PASS",folder/"auto-review-report.json",flush=True)
