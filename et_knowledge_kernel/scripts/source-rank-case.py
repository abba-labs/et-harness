"""Replay a bounded, source-ranked question through the normal PostgreSQL JSONL API."""
import argparse
import json
import math
import runpy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

helpers = runpy.run_path(str(Path(__file__).with_name("test-postgres.py")))
Client, sql, project = (helpers[key] for key in ("Client", "sql", "ROOT"))
parser = argparse.ArgumentParser()
parser.add_argument("fixture", type=Path, help="trusted extraction with node, source_ref, quote, value and category")
parser.add_argument("--baseline", action="store_true", help="observe the legacy kernel without a source policy")
args = parser.parse_args()
real = json.loads(args.fixture.read_text(encoding="utf-8"))
node = real.pop("node")
stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
folder = project / ".local/tests" / ("rank_" + stamp)
folder.mkdir(parents=True)
catalog = folder / "taxonomy.json"
catalog.write_text(json.dumps([{"id": node, "label": "UART0 THR access"}, {"id": "parent", "label": "UART", "uses": [node]}]), encoding="utf-8")


def post(client, key, record):
    obs = {"id": "o-" + key, "source_ref": record["source_ref"], "text": record["quote"]}
    proposal = {"id": key, "node": node, "observation": obs["id"], "quote": obs["text"], "claim": record["value"]}
    client.ask({"op": "observe", "item": obs})
    return client.ask({"op": "submit", "proposal": proposal})


def replay(reverse):
    db = f"et_rank_{stamp}_{int(reverse)}"
    sql("postgres", "CREATE DATABASE " + db)
    low = {"source_ref": "fixture:agent-inference", "quote": "THR is always writable.", "value": "always"}
    alt = {"category": "manual", "source_ref": "fixture:synthetic-equal-rank", "quote": "Synthetic opposite condition.", "value": "LCR.DLAB=1"}
    policy = {"op": "set_source_policy", "node": node, "expected_version": 0,
              "policy": {"levels": {"manual": 3}, "sources": [real, alt]}}
    stages = {}
    with Client(db, catalog, "host", reviewer=True) as host, Client(db, catalog, "agent-a") as a, Client(db, catalog, "agent-b") as b:
        def snapshot(name, target=node):
            value = a.ask({"op": "current", "node": target})
            stages[name] = {"response": value, "client_ms": a.last_elapsed_ms}
            return value
        if not args.baseline:
            a.ask(policy, expect="review_forbidden")
            host.ask(policy)
            assert snapshot("empty")["source_answers"][0]["status"] == "unconfirmed"
        sequence = [(a, "inference", low), (b, "manual", real)]
        if reverse:
            sequence.reverse()
        for actor, key, entry in sequence:
            post(actor, key, entry)
            snapshot("after_" + key)
        post(b, "manual", real)
        post(a, "same-manual", real)
        duplicate = snapshot("duplicate")
        shared = snapshot("shared", "parent")
        post(a, "misquote", dict(real, value="always"))
        spoof = snapshot("wrong_value_with_manual_link")
        post(b, "other-source", alt)
        conflict = snapshot("equal_rank")
        if not args.baseline:
            def claims(response):
                return [item["proposal"]["claim"] for item in response["proposals"]]
            first = stages["after_" + sequence[0][1]]["response"]["source_answers"][0]
            assert first["status"] == ("adopted" if reverse else "low_reference"), first
            for result in (duplicate, shared, spoof):
                assert claims(result) == [real["value"]], result
                assert result["source_answers"][0]["confidence"] == "high"
            if reverse:
                assert claims(stages["after_inference"]["response"]) == [real["value"]]
            else:
                assert not claims(stages["after_inference"]["response"])
            assert not claims(conflict)
            state = conflict["source_answers"][0]
            assert state["status"] == "conflict"
            assert {x["value"] for x in state["choices"]} == {real["value"], alt["value"]}
            host.ask(dict(policy, policy={"levels": {"manual": 3}, "sources": [real]}), expect="version_conflict")
            update = dict(policy, expected_version=1, policy={"levels": {"manual": 3}, "sources": [real]})
            host.ask(update)
            assert claims(snapshot("after_policy_change")) == [real["value"]]
            host.ask(update)
            with ThreadPoolExecutor(max_workers=2) as pool:
                official = pool.submit(post, b, "parallel-manual", real)
                note = pool.submit(post, a, "parallel-note", low)
                assert official.result() == note.result() == "created"
            active = snapshot("after_parallel")
            assert claims(active) == [real["value"]]
            winner = active["proposals"][0]["proposal"]["id"]
            assert not a.ask({"op":"current","node":node,"after":winner,"limit":1})["proposals"]
            assert a.ask({"op":"history","target":winner})["current"] == winner
            assert a.ask({"op":"history","target":"inference"})["current"] is None
            assert a.ask({"op":"context","node":node})["source_answers"] == active["source_answers"]
            host.ask({"op":"review","decision":{"id":"manual-override","target":"inference",
                      "chosen":"inference","reason":"fixture","expected_count":1,"expected_review":0}},
                     expect="source_policy_active")
    with Client(db, catalog, "fresh-reader") as reader:
        stages["reopen"] = reader.ask({"op": "current", "node": node})
        if not args.baseline:
            assert claims(stages["reopen"]) == [real["value"]]
            assert stages["reopen"]["source_answers"][0]["policy_version"] == 2
            stages["audit"] = reader.ask({"op": "source_history", "node": node})
            assert any(row["answer"]["status"] == "conflict" for row in stages["audit"])
            latencies = []
            for _ in range(100):
                result, (elapsed, timing) = reader.request({"op":"current","node":node})
                assert claims(result) == [real["value"]] and timing["db_calls"] == 1
                latencies.append(elapsed)
            latencies.sort()
            stages["local_warm_read"] = {"samples":len(latencies),"db_calls":1,
                "p50_ms":latencies[49], "p95_ms":latencies[math.ceil(.95*len(latencies))-1]}
    return {"database": db, "order": [x[1] for x in sequence], "stages": stages}


report = {"baseline": args.baseline, "cases": [replay(False), replay(True)]}
path = folder / "report.json"
path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(path)
