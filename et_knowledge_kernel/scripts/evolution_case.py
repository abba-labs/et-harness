"""Exercise contribution, retrieval and adjudication through independent kernel processes."""
import json
import subprocess
from datetime import datetime, timezone


def run(fixture, Client, sql, parallel, root):
    case = json.loads(fixture.read_text(encoding="utf-8"))
    db = "et_evolution_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    folder = root / ".local/tests" / db
    folder.mkdir()
    catalog = folder / "taxonomy.json"
    catalog.write_text(json.dumps(case["taxonomy"], ensure_ascii=False))
    sql("postgres", "CREATE DATABASE "+db)
    # Exercise an actual v1 schema upgrade, including an observation serialized before source_context existed.
    sql(db, (root/"crates/kernel-cli/src/postgres/schema.sql").read_text())
    canonical = sorted(case["taxonomy"], key=lambda n:n["id"])
    legacy = {"id":"legacy","text":"Historical fixture.","scope":None,"source_ref":"test:v1"}
    psql = root/".local/postgres/dist/usr/lib/postgresql/18/bin/psql"
    subprocess.run([psql,"-Xq","-d",db,"-v","ON_ERROR_STOP=1","-v","nodes="+json.dumps(canonical),
                    "-v","item="+json.dumps(legacy),"-f","-"], text=True, check=True,
                   input="INSERT INTO et_catalog VALUES(true,1,:'nodes'::jsonb);\n"
                         "INSERT INTO et_observation(id,actor,body) VALUES('legacy','old-agent',:'item'::jsonb);\n")
    report = {"database":db,"fixture":case,"stages":[],"checks":[]}
    def client(actor, reviewer=False):
        return Client(db,catalog,actor,reviewer=reviewer)
    def observe(c,item):
        return c.ask({"op":"observe","item":item})
    def history(c):
        return c.ask({"op":"history","target":"original"})
    def snapshot(label):
        # A new read process knows only the question and catalog. It obtains IDs from its own lookup.
        with client("fresh-reader") as c:
            matches = c.ask({"op":"lookup","clues":case["question"],"limit":5})
            node = matches[0]["node"]
            assert node == case["node"]
            views = {op:c.ask({"op":op,"node":node})["proposals"] for op in ("context","current")}
            for row in views["context"]:
                p = row["proposal"]
                obs = c.ask({"op":"inspect","observation":p["observation"]})["observation"]
                assert row["source_ref"] == obs["source_ref"] and p["quote"] in obs["text"]
        report["stages"].append(dict(stage=label,**views))
        return ({r["proposal"]["id"]:r["knowledge_state"] for r in views["context"]},
                [r["proposal"]["id"] for r in views["current"]])
    def proposal(key, item, claim, target=None):
        p = {"id":key,"node":case["node"],"observation":item["id"],"quote":item["text"],"claim":claim}
        if target:
            p["link"] = {"target":target,"relation":"conflicts","reason":case["conflict_reason"]}
        return {"op":"submit","proposal":p}
    def decision(key, chosen, count, generation, reason):
        return {"op":"review","decision":{"id":key,"target":"original","chosen":chosen,
                "expected_count":count,"expected_review":generation,"reason":reason}}
    old, new = case["example"],case["definition"]
    correction = proposal("correction",new,case["correct_claim"],"original")
    with client("contributor") as c, client("simulated-reviewer",True) as reviewer:
        assert c.ask({"op":"inspect","observation":"legacy"})["observation"] == legacy
        with client("old-agent") as legacy_client:
            assert observe(legacy_client,legacy) == "already_present"
        assert sql(db,"SELECT schema_version FROM et_catalog") == "14"
        report["checks"].append("v1 migration and stable replay")
        assert observe(c,old) == "created"
        c.ask(proposal("original",old,case["injected_error"]))
        assert snapshot("仅提交错误草稿") == ({"original":"draft"},[])
        wrong = decision("test-incorrect-review","original",1,0,"仅限演练，模拟过去误采纳了把个例推广为默认值的结论")
        c.ask(wrong,"review_forbidden")
        reviewer.ask(wrong)
        assert snapshot("模拟旧错误已采纳") == ({"original":"reviewed"},["original"])
        observe(c,new)
        raw = c.ask({"op":"lookup","clues":new["text"],"limit":5})
        with_location = c.ask({"op":"lookup","observation":new["id"],"limit":5})
        assert case["node"] not in [m["node"] for m in raw]
        assert with_location[0]["node"] == case["node"]
        # Metadata can aid retrieval but must not pass as a verbatim source quote.
        fabricated = dict(correction,proposal=dict(correction["proposal"],quote=new["source_context"]))
        c.ask(fabricated,"invalid_input")
        assert snapshot("新证据已收录但未提交纠正主张") == ({"original":"reviewed"},["original"])
        report["lookup"] = {"raw":raw,"with_source_context":with_location}
        c.ask(correction)
        assert c.ask(correction) == "already_present"
        assert snapshot("纠正已贡献，待复核") == ({"original":"contested","correction":"contested"},[])
        reviewer.ask(decision("stale","original",1,1,"依据过期快照"),"stale_review")
        reviewer.ask(decision("invalid-target","unknown",2,1,"候选不在本组"),"invalid_input")
        h = history(c)
        assert (h["contribution_count"],h["review_version"],h["current"]) == (2,1,None)
        def compete(i):
            req = decision("accept-"+str(i),"correction",2,1,case["review_reason"])
            with client("test-reviewer-"+str(i),True) as r:
                # Raw response permits either ordering in this race.
                r.p.stdin.write(json.dumps(req)+"\n")
                r.p.stdin.flush()
                result = json.loads(r.p.stdout.readline())
            return i,req,result
        attempts = parallel([lambda:compete(1), lambda:compete(2)])
        accepted = [a for a in attempts if a[2]["ok"]]
        assert len(accepted)==1 and [a[2]["error"]["code"] for a in attempts if not a[2]["ok"]]==["stale_review"]
        i,req,_ = accepted[0]
        with client("test-reviewer-"+str(i),True) as r:
            assert r.ask(req)["receipt"]=="already_present"
            r.ask(dict(req,decision=dict(req["decision"],reason="修改已记录的裁决")),"id_conflict")
        assert snapshot("复核采纳修正") == ({"correction":"reviewed"},["correction"])
        assert history(c)["entries"][0]["knowledge_state"] == "superseded"
        # A new challenge reopens the question without bringing back an archived answer.
        retry = proposal("repeat-error",old,case["injected_error"],"correction")
        c.ask(retry)
        assert snapshot("又收到相反意见") == ({"correction":"contested","repeat-error":"contested"},[])
        keep = decision("reject-repeat","correction",3,2,"核对来源，后来的意见重复了对测试配置的误读，保留已有修正")
        reviewer.ask(keep)
        assert reviewer.ask(keep)["receipt"] == "already_present"
        assert snapshot("复核驳回重复错误") == ({"correction":"reviewed"},["correction"])
        for op in ("context","current"):
            result = c.ask({"op":op,"node":case["shared_node"],"limit":1,"after":""})
            assert [row["proposal"]["id"] for row in result["proposals"]] == ["correction"]
        assert c.ask({"op":"inspect","observation":old["id"]})["observation"]["text"] == old["text"]
    with client("audit-reader") as c:
        report["final_history"] = h = history(c)
        assert h["head"]=="repeat-error" and h["current"]=="correction" and len(h["reviews"])==3
        assert [r["decision"]["chosen"] for r in h["reviews"]] == ["original","correction","correction"]
        assert all(r["source_ref"] and r["quote"] and r["reviewer"] for r in h["reviews"])
    report["checks"] += ["source context improves lookup without becoming evidence", "latest submission cannot publish itself",
                         "standalone conflict contribution joins same-node target family","unauthorized, stale and invalid review rejected",
                         "concurrent review and idempotency","shared context and pagination exclude superseded items",
                         "new readers, immutable originals and audit trail"]
    report["database_version"]=sql(db,"show server_version")
    (folder/"evolution-report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
    print("PASS", folder/"evolution-report.json", flush=True)
