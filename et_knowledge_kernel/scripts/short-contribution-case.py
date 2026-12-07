"""PostgreSQL regression and live two-agent fixture for the public contribute request."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import runpy
import statistics
import subprocess

api = runpy.run_path(str(Path(__file__).with_name("test-postgres.py")))
ROOT, Client, sql = (api[k] for k in ("ROOT", "Client", "sql"))
POLICY = ROOT / "examples/et6801-gpio-short-policy.json"
RULES = json.loads(POLICY.read_text("utf8"))
READ, WRITE = [p["node"] for p in RULES]
PIN = RULES[0]["policy"]["sources"][0]
LOC = PIN["intake"]["aliases"][0]
ORIGINAL = "GPIOA 的 INTTYPECLR 某个引脚位读回 1 表明该引脚选择了边沿触发，单凭此位无法区分上升沿与下降沿。"
PARAPHRASE = "该类型位返回一，表示采用边沿方式；仅凭这一位不能判别边沿方向。"
WRITE_ONE = "向 GPIOA 的 INTTYPECLR 目标位写入 1 会清除对应的中断类型位。"

def save(path, data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf8")

def contribute(claim, source=LOC):
    return {"op":"contribute","source_ref":source,"claim":claim}

def current(c, node):
    return c.ask({"op":"current","node":node})

def prepare(rules=None):
    rules = RULES if rules is None else rules
    stamp=datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    db="et_short_"+stamp
    folder=ROOT/".local/tests"/db
    folder.mkdir(parents=True)
    sql("postgres","CREATE DATABASE "+db)
    taxonomy=[
        {"id":"et6801","label":"ET6801"},
        {"id":"et6801.gpioa","label":"GPIOA","parent":"et6801"},
        {"id":"et6801.gpioa.inttypeclr","label":"INTTYPECLR","parent":"et6801.gpioa"},
        {"id":READ,"label":"中断类型读回","parent":"et6801.gpioa.inttypeclr","aliases":["INTTYPECLR","读回"]},
        {"id":WRITE,"label":"清除类型位的写入","parent":"et6801.gpioa.inttypeclr","aliases":["INTTYPECLR","写入"]}]
    save(folder/"taxonomy.json",taxonomy)
    applied=json.dumps(rules,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode("utf8")
    manifest={"database":db,"policy_sha256":hashlib.sha256(POLICY.read_bytes()).hexdigest(),
              "applied_rules_sha256":hashlib.sha256(applied).hexdigest(),"operations":[]}
    with Client(db,folder/"taxonomy.json","cataloguer",reviewer=True) as c:
        for p in rules:
            result=c.ask(p)
            assert not current(c,p["node"])["proposals"]
            manifest["operations"].append({"op":p["op"],"node":p["node"],"receipt":result})
    save(folder/"setup.json",manifest)
    return folder

def run(folder):
    db=folder.name
    catalog=folder/"taxonomy.json"
    events={}
    with Client(db,catalog,"a") as a, Client(db,catalog,"b") as b:
        a.ask({"op":"contribute","source_ref":LOC,"claim":" "},expect="invalid_input")
        first=a.ask(contribute(ORIGINAL))
        assert first["receipt"]=="created" and first["node"]==READ
        answer=current(b,READ)["proposals"]
        assert len(answer)==1 and answer[0]["contributor"]=="a" and answer[0]["contribution_id"]==first["id"]
        assert b.ask({"op":"get_contribution","id":first["id"]})["claim"]==ORIGINAL
        assert not current(b,WRITE)["proposals"]
        retry=a.ask(contribute(ORIGINAL))
        assert retry["id"]==first["id"] and retry["receipt"]=="already_present"
        alias=PIN["intake"]["aliases"][1]
        same=b.ask(contribute(PARAPHRASE,alias))
        assert same["receipt"]=="merged" and same["proposal"]==first["proposal"] and same["id"]!=first["id"]
        assert b.ask({"op":"get_contribution","id":same["id"]})["claim"]==PARAPHRASE
        assert current(b,READ)["proposals"]==answer
        prefix_form="查看 GPIOA.INTTYPECLR，若对应位为一，可知该引脚采用边沿方式；究竟是上升沿还是下降沿，单看该位无法判断。"
        assert b.ask(contribute(prefix_form))["proposal"]==first["proposal"]
        negatives=["对 ET6801 GPIOA 的 INTTYPECLR 目标位写 1 会设为边沿触发。","该位读回 1 会清除对应的中断类型位。",
                   "目标位读回 0 表示边沿触发。","目标位读回 1 表示电平触发。","该位读回 1 不表示边沿触发。",
                   "该位读回 1 表示边沿触发，且硬件已经触发中断。","某位为 1。",
                   "GPIOB 的 INTTYPECLR 目标位读回 1 表示边沿触发。","该位读回 1 表示边沿触发，表示一定是上升沿。",
                   "该位读回 1 表示边沿触发；该位写 1 会清除对应的中断类型位。",
                   prefix_form.replace("查看","写入"),prefix_form.replace("为一","为零"),
                   prefix_form.replace("无法判断","可以判断"),prefix_form.replace("若对应位","若另一 GPIO 的对应位")]
        events["pending"]=[]
        for claim in negatives:
            receipt=b.ask(contribute(claim))
            assert receipt["status"]=="pending" and receipt["reason"]=="unmatched_claim"
            raw=b.ask({"op":"get_contribution","id":receipt["id"]})
            assert raw["claim"]==claim and raw["proposal"] is None
            events["pending"].append(raw)
        assert current(b,READ)["proposals"]==answer and not current(b,WRITE)["proposals"]
        unknown=a.ask(contribute(ORIGINAL,"仅第 658 页"))
        assert unknown["reason"]=="unknown_location"
        assert a.ask(contribute(ORIGINAL,"仅第 658 页"))==unknown
        events.update(first=first,second=same,retry=retry,unknown=unknown)

    def race(i):
        with Client(db,catalog,"writer-"+str(i)) as c:
            return c.ask(contribute(WRITE_ONE))
    with ThreadPoolExecutor(max_workers=5) as pool:
        race_receipts=list(pool.map(race,range(5)))
    assert len({r["proposal"] for r in race_receipts})==1
    assert sorted(r["receipt"] for r in race_receipts)==["created"]+["merged"]*4
    events["concurrent_write"]=race_receipts
    with Client(db,catalog,"fresh") as fresh:
        assert current(fresh,READ)["proposals"]==answer
        writes=current(fresh,WRITE)["proposals"]
        assert len(writes)==1 and writes[0]["proposal"]["id"]!=first["proposal"]
        assert writes[0]["proposal"]["claim"]==RULES[1]["policy"]["sources"][0]["value"]
        assert sql(db,"SELECT count(*) FROM et_short_fact")=="2"
        assert sql(db,"SELECT count(*) FROM et_proposal")=="2"
        before=fresh.ask({"op":"source_history","node":READ})
        fresh.ask(contribute(PARAPHRASE))
        assert fresh.ask({"op":"source_history","node":READ})==before
        timings=[fresh.request({"op":"current","node":READ})[1] for _ in range(100)]
        samples=sorted(ms for ms,_ in timings)
        events["read_latency"]={"calls":100,"median_ms":statistics.median(samples),"p95_ms":samples[94],
                                 "db_roundtrips":sorted({r["db_calls"] for _,r in timings})}
        fresh.ask(RULES[0],expect="review_forbidden")
    # Exercise ambiguity and retry on a changed catalog after the main test.
    from copy import deepcopy
    with Client(db,catalog,"cataloguer",reviewer=True) as host, Client(db,catalog,"late") as late:
        policy=deepcopy(RULES[1]);policy["expected_version"]=1
        base=policy["policy"]["sources"][0]
        base["intake"]["aliases"].append("先前缺失的位置")
        pending=late.ask(contribute(WRITE_ONE,"先前缺失的位置"))
        assert pending["reason"]=="unknown_location"
        host.ask(policy)
        solved=late.ask(contribute(WRITE_ONE,"先前缺失的位置"))
        assert pending["id"]==solved["id"] and solved["receipt"]=="merged"
        policy["expected_version"]=2
        other=deepcopy(base);other["source_ref"]="synthetic:other-edition"
        policy["policy"]["sources"].append(other)
        host.ask(policy)
        ambiguous=late.ask(contribute(PARAPHRASE))
        assert ambiguous["reason"]=="ambiguous_location"
        policy["expected_version"]=3
        policy["policy"]["sources"].pop()
        base["intake"]["forms"]=deepcopy(PIN["intake"]["forms"])
        host.ask(policy)
        ambiguous_meaning=late.ask(contribute(PARAPHRASE))
        assert ambiguous_meaning["reason"]=="ambiguous_claim"
        events.update(retry_after_registration=solved,ambiguous_source=ambiguous,ambiguous_meaning=ambiguous_meaning)
    save(folder/"regression.json",events)

def migrate_v3(folder):
    # Seed the old schema directly; the new entry point must upgrade and reuse this exact fact.
    db=folder.name+"_v3"
    sql("postgres","CREATE DATABASE "+db)
    schema=ROOT/"crates/kernel-cli/src/postgres"
    for name in ("schema.sql","review-schema.sql","source-schema.sql"):
        sql(db,(schema/name).read_text("utf8"))
    nodes=json.loads((folder/"taxonomy.json").read_text("utf8"))
    for n in nodes:
        for key,default in (("parent",None),("aliases",[]),("uses",[])):
            n.setdefault(key,default)
    old_pin={k:v for k,v in PIN.items() if k!="intake"}
    policy={"levels":{"manual":3},"sources":[old_pin]}
    obs={"id":"old-obs","text":PIN["quote"],"source_ref":PIN["source_ref"],"scope":READ}
    proposal={"id":"old-proposal","observation":"old-obs","node":READ,"claim":PIN["value"],"quote":PIN["quote"]}
    cmd=[str(api["PSQL"]),"-Xq","-d",db,"-v","ON_ERROR_STOP=1"]
    stored=dict(node=READ,policy_version=1,status="adopted",confidence="high",choice_count=1,
                choices=[dict(old_pin,id=proposal["id"])])
    for k,v in {"nodes":sorted(nodes,key=lambda n:n["id"]),"policy":policy,"obs":obs,"prop":proposal,"answer":stored}.items():
        cmd.extend(["-v",k+"="+json.dumps(v,ensure_ascii=False)])
    subprocess.run(cmd+["-f","-"],text=True,check=True,input="""
        INSERT INTO et_catalog VALUES(true,3,:'nodes'::jsonb);
        INSERT INTO et_source_question(node,version,policy,answer) VALUES(:'prop'::jsonb->>'node',1,:'policy'::jsonb,:'answer'::jsonb);
        INSERT INTO et_observation(id,body,actor) VALUES('old-obs',:'obs'::jsonb,'legacy');
        INSERT INTO et_proposal(id,body,actor,root_id,seen_version,version)
            VALUES('old-proposal',:'prop'::jsonb,'legacy','old-proposal',0,1);
    """)
    with Client(db,folder/"taxonomy.json","migrated-reader") as c:
        before=current(c,READ)["proposals"]
        merged=c.ask(contribute(PIN["value"],PIN["source_ref"]))
        assert merged["receipt"]=="merged" and merged["proposal"]=="old-proposal"
        after=current(c,READ)["proposals"]
        assert before[0]["proposal"]==after[0]["proposal"]==proposal
        assert after[0]["contributor"]=="legacy" and after[0]["contribution_id"]==merged["id"]
        assert sql(db,"SELECT schema_version FROM et_catalog")=="14"
        assert sql(db,"SELECT count(*) FROM et_proposal")=="1"
    save(folder/"migration.json",dict(database=db,version=14,receipt=merged,proposals=1))

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--prepare-only",action="store_true")
    args=parser.parse_args()
    folder=prepare()
    if not args.prepare_only:
        run(folder)
        migrate_v3(folder)
    print(folder,flush=True)
