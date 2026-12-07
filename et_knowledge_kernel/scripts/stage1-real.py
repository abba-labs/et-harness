"""Check real SVD receipts across an actual restart of the isolated stage-one instance."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import xml.etree.ElementTree as ET
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
TEST = runpy.run_path(str(ROOT / "scripts/test-postgres.py"))
Client, sql, summarize = TEST["Client"], TEST["sql"], TEST["summarize"]
NODE = "et6801.adc"
FIELD = "ADCA.VC_OVF_CLR.SARC_VC_OVF_CLR"
ACTORS = ("engineer-A", "engineer-B")


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def new_db():
    db = "stage1_real_" + uuid4().hex[:16]
    sql("postgres", "CREATE DATABASE " + db)
    return db


def submission(field, text, ref):
    return dict(op="contribute", source_ref=ref+"#"+field, fact=f"{field} | 字段说明 | {text}")


def snapshot(db, catalog, receipts, request):
    with Client(db, catalog, "independent-reader") as c:
        cards = c.ask(dict(op="current", node=NODE))["proposals"]
        assert len(cards) == 1
        card = cards[0]
        assert card["proposal"]["claim"] == request["fact"]
        assert card["source_ref"] == request["source_ref"]
        assert card["verification_scope"] == "svd_field"
        assert card["proposal"]["quote"] == request["fact"].split(" | ",2)[2]
        assert card["contributor"] == ACTORS[0] and card["version"] == 1
        assert card["contribution_id"] == receipts[0]["id"]
        records = [c.ask(dict(op="get_contribution", id=r["id"])) for r in receipts]
        for actor, record, receipt in zip(ACTORS,records,receipts):
            assert record["actor"] == actor and record["id"] == receipt["id"]
            assert record["source_ref"] == request["source_ref"] and record["claim"] == request["fact"]
            assert record["proposal"] == card["proposal"]["id"] == receipt["proposal"]
            assert record["status"] == "linked"
        history = c.ask(dict(op="history",target=card["proposal"]["id"]))
        assert history["version"] == 1
        indexed = c.ask(dict(op="svd_field",source_ref=request["source_ref"]))
        assert indexed["active"] and indexed["properties"]["字段说明"] == card["proposal"]["quote"]
    counts = json.loads(sql(db, "SELECT json_build_array((SELECT count(*) FROM et_observation),"
        "(SELECT count(*) FROM et_proposal),(SELECT count(*) FROM et_short_input))"))
    assert counts == [1,1,2]
    return dict(card=card, records=records, history=history, index=indexed, counts=counts)


def recover(catalog, req, path):
    db = new_db()
    receipts = []
    with Client(db,catalog,ACTORS[0]) as a:
        assert not a.ask(dict(op="current",node=NODE))["proposals"]
        first = a.ask(req)
        assert first["status"] == "linked" and first["receipt"] == "created"
        receipts.append(first)
    with Client(db,catalog,ACTORS[0]) as retry:
        again = retry.ask(req)
        assert again["receipt"] == "already_present" and again["id"] == first["id"]
    with Client(db,catalog,ACTORS[1]) as b:
        merged = b.ask(req)
        assert merged["receipt"] == "merged" and merged["id"] != first["id"]
        receipts.append(merged)
    before = snapshot(db,catalog,receipts,req)
    start = sql(db,"SELECT pg_postmaster_start_time()")
    subprocess.run(["bash","scripts/postgres-local.sh","restart"],cwd=ROOT,check=True)
    end = sql(db,"SELECT pg_postmaster_start_time()")
    assert end != start
    after = snapshot(db,catalog,receipts,req)
    assert before == after
    save(path,dict(db=db,request=req,receipts=receipts,retry=again,before=before,after=after,
                   postmaster_before=start,postmaster_after=end))
    return db


def measure(catalog, fields, prefix, path):
    db = new_db()
    samples = {k:[] for k in ("new_contribute","retry_contribute","current","get_contribution")}
    cards = []
    with Client(db,catalog,"timed-contributor") as c:
        c.ask(dict(op="current",node=NODE))  # warm connection and initialize catalog
        for field,desc in fields:
            req = submission(field,desc,prefix)
            result, timing = c.request(req)
            assert result["receipt"] == "created"
            samples["new_contribute"].append(timing)
            retry, timing = c.request(req)
            assert retry["id"] == result["id"] and retry["receipt"] == "already_present"
            samples["retry_contribute"].append(timing)
            cards.append((field,result["id"],result["proposal"]))
    with Client(db,catalog,"timed-reader") as c:
        for field,cid,pid in cards * 3:
            res,timing = c.request(dict(op="current",node=NODE,query=field))
            assert any(p["proposal"]["id"]==pid for p in res["proposals"])
            samples["current"].append(timing)
            res,timing = c.request(dict(op="get_contribution",id=cid))
            assert res["proposal"]==pid
            samples["get_contribution"].append(timing)
    report = {k:summarize(v) for k,v in samples.items()}
    save(path,dict(db=db,fields=len(fields),metrics=report,samples=samples))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("svd",type=Path)
    parser.add_argument("output",type=Path)
    args = parser.parse_args()
    test_id = os.environ.get("ET_KERNEL_TRIAL_ID")
    state = ROOT/".local/r"/test_id/"stage1" if test_id else ROOT/".local/pg-stage1"
    if (os.environ.get("ET_KERNEL_PG_INSTANCE")!="stage1" or sql("postgres","SHOW port")!="55433"
        or Path(sql("postgres","SHOW data_directory")) != state/"volume/cluster/data"):
        raise RuntimeError("stage-one instance required for restart tests")
    out = args.output.resolve()
    out.mkdir(parents=True,exist_ok=True)
    os.environ["ET_KERNEL_SVD_DIR"] = str(out/"svd-catalog")
    raw = args.svd.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    catalog = out/"taxonomy.json"
    save(catalog,[dict(id="et6801",label="ET6801"),dict(id=NODE,label="ADC",parent="et6801",aliases=["ADCA"])])
    record = json.loads(subprocess.check_output(["bash","scripts/postgres-local.sh","register-svd",args.svd],cwd=ROOT))
    assert record["device"] == "ET6801" and record["active"] and record["source"] == "svd:sha256:"+digest
    peripheral = ET.fromstring(raw).find("peripherals/peripheral[name='ADCA']/registers")
    fields = {}
    for reg in peripheral.findall("register"):
        for f in reg.findall("fields/field"):
            name = "ADCA."+reg.findtext("name")+"."+f.findtext("name")
            desc = (f.findtext("description") or "").strip()
            if desc and "%" not in name:
                fields[name] = desc
    req = submission(FIELD,fields[FIELD],record["source"])
    runs = [recover(catalog,req,out/f"recovery-{i}.json") for i in (1,2)]
    metrics = measure(catalog,list(fields.items())[:32],record["source"],out/"real-timing.json")
    assert min(v["n"] for v in metrics.values()) >= 32
    save(out/"real-summary.json",dict(databases=runs,registration=record,field=FIELD,svd=str(args.svd),metrics=metrics))
    print("PASS real recovery, clean replay and SVD timings:", out)


if __name__=="__main__":
    main()
