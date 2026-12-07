"""Run from the project root via postgres-local.sh run. Restarts this project's cluster."""
import argparse
import hashlib
import json
import math
import os
import platform
import queue
import re
import select
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
BIN = LOCAL / "target/release/kernel-cli"
PSQL = LOCAL / "postgres/dist/usr/lib/postgresql/18/bin/psql"
CATALOG = ROOT / "examples/taxonomy.json"
NODES = 128
COUNT = 10_000


def sql(db, query):
    return subprocess.check_output([PSQL, "-XAtq", "-v", "ON_ERROR_STOP=1", "-d", db, "-c", query],
                                   text=True, timeout=60).strip()


class Client:
    def __init__(self, db, taxonomy, actor, timing=True, reviewer=False, policy=None, semantic_reader=False):
        env = dict(os.environ, PGDATABASE=db, ET_KERNEL_TIMING=str(int(timing)), ET_KERNEL_CAN_REVIEW=str(int(reviewer)))
        env["ET_KERNEL_SEMANTIC_READER"] = str(int(semantic_reader))
        if policy is not None:
            env["ET_KERNEL_AUTO_POLICY"] = str(policy)
        command = [BIN, taxonomy, "--postgres", actor]
        self.inbox = None
        self.trace_dir = os.environ.get("ET_KERNEL_TEST_TRACE")
        self.samples = []
        self.actor = actor
        self.db = db
        if os.name == "nt":
            relative = Path(taxonomy).relative_to(ROOT).as_posix()
            trial = [f"ET_KERNEL_TRIAL_ID={env['ET_KERNEL_TRIAL_ID']}"] if env.get("ET_KERNEL_TRIAL_ID") else []
            command = ["wsl", "-d", "Ubuntu", "--", "env", f"ET_KERNEL_PG_INSTANCE={env.get('ET_KERNEL_PG_INSTANCE','stage1')}", *trial, f"ET_KERNEL_DATABASE={db}", f"ET_KERNEL_TIMING={int(timing)}", f"ET_KERNEL_CAN_REVIEW={int(reviewer)}",
                       f"ET_KERNEL_SEMANTIC_READER={int(semantic_reader)}", "bash", "scripts/postgres-local.sh", "agent", relative, actor]
            self.inbox = queue.Queue()
        self.p = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, encoding="utf-8", env=env)

        if self.inbox is not None:
            def drain():
                for line in self.p.stdout:
                    self.inbox.put(line)
                self.inbox.put("")
            self.reader = threading.Thread(target=drain,daemon=True)
            self.reader.start()

    def __enter__(self):
        return self

    def request(self, payload, expect=None):
        start = time.perf_counter_ns()
        self.p.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.p.stdin.flush()
        if self.inbox is not None:
            line = self.inbox.get(timeout=30)
        else:
            if not select.select([self.p.stdout], [], [], 15)[0]:
                raise TimeoutError(f"timeout on {payload['op']}")
            line = self.p.stdout.readline()
        if not line:
            raise RuntimeError(f"kernel exited on {payload['op']}")
        reply = json.loads(line)
        elapsed = (time.perf_counter_ns() - start) / 1_000_000
        if self.trace_dir:
            self.samples.append((payload["op"], elapsed, reply.get("timing", {}), reply.get("error")))
        self.auto_review = reply.get("auto_review")
        self.last_elapsed_ms = elapsed
        if expect:
            assert reply["error"]["code"] == expect, reply
        else:
            assert reply["ok"], reply
        return reply.get("result"), (elapsed, reply.get("timing", {}))

    def ask(self, payload, expect=None):
        return self.request(payload, expect)[0]

    def __exit__(self, *_):
        self.p.stdin.close()
        try:
            self.p.wait(timeout=10)
        finally:
            if self.p.poll() is None:
                self.p.kill()
                self.p.wait()
            if self.inbox is not None:
                self.reader.join(timeout=3)
            self.p.stdout.close()
            if self.trace_dir:
                path = Path(self.trace_dir) / (uuid.uuid4().hex + ".json")
                path.write_text(json.dumps({"actor":self.actor,"database":self.db,"samples":self.samples},
                                           ensure_ascii=False), encoding="utf8")


def pair(key, node="a.uart0.rxwm"):
    text = f"实测 {key}，第四个字节入队后 IRQ=1。"
    return ({"op":"observe", "item":{"id":"o-"+key, "source_ref":f"test/{key}.log#L4", "text":text}},
            {"op":"submit", "proposal":{"id":"p-"+key, "observation":"o-"+key, "node":node,
                                        "claim":f"{key} 中记录了阈值中断。", "quote":text}})


def parallel(tasks):
    barrier = threading.Barrier(len(tasks), timeout=15)
    def run(task):
        barrier.wait()
        return task()
    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        return list(pool.map(run, tasks))


def functionality(db, catalog):
    demo = [json.loads(x) for x in (ROOT/"examples/session.jsonl").read_text().splitlines()]
    authors = ("工程师甲", "工程师乙")
    with Client(db,catalog,authors[0]) as a, Client(db,catalog,authors[1]) as b:
        for op in demo:
            a.ask(op)
        assert len(a.ask(demo[3])) == 4
        assert [x["proposal"]["id"] for x in b.ask(demo[-1])["proposals"]] == ["p-spec"]
        assert len(b.ask(demo[-2])["proposals"]) == 2
        unassigned = a.ask(demo[4])
        assert unassigned["proposals"] == [] and unassigned["observation"]["scope"] is None
        with Client(db,catalog,authors[0]) as retry:
            obs, new = pair("concurrent-retry")
            for request in [obs, new]:
                answers = parallel([lambda:a.ask(request), lambda:retry.ask(request)])
                assert sorted(answers) == ["already_present","created"], answers
        changed = dict(obs, item=dict(obs["item"],text="changed"))
        a.ask(changed,"id_conflict")
        b.ask(obs,"id_conflict")
        a.ask(dict(new,proposal=dict(new["proposal"],claim="changed")), "id_conflict")
        a.ask(dict(new,proposal=dict(new["proposal"],id="bad-quote",quote="not in the original")), "invalid_input")
        def supplement(client, key):
            obs, prop = pair(key)
            prop["proposal"]["link"] = {"relation":"supplements","target":"p-run","reason":"另一份实测记录"}
            client.ask(obs)
            return client.ask(prop)
        assert parallel([lambda:supplement(a,"independent-a"),lambda:supplement(b,"independent-b")]) == ["created","created"]
        independent = [e for e in a.ask(demo[-2])["proposals"] if e["proposal"]["id"].startswith("p-independent")]
        assert {e["contributor"] for e in independent} == set(authors)
        assert len({e["source_ref"] for e in independent}) == 2
        both = [pair("engineer-a"),pair("engineer-b")]
        for (obs, prop), client in zip(both,(a,b)):
            client.ask(obs)
            prop["proposal"]["link"] = {"relation":"supplements","target":"p-run","reason":"独立测量记录"}
            prop["revision"] = {"target":"p-run","base_version":1}
        results = parallel([lambda:a.ask(both[0][1]), lambda:b.ask(both[1][1])])
        assert sorted(r["version_conflict"] for r in results) == [False,True]
        assert sorted(str(r["version"]) for r in results) == ["2","None"]
        for (_, prop), client, original in zip(both,(a,b),results):
            assert client.ask(prop) == dict(original,receipt="already_present")
        history = b.ask({"op":"history","target":"p-run"})
        assert len(history["entries"]) == 3 and history["version"] == 2
        assert history["head"] == both[[r["version_conflict"] for r in results].index(False)][1]["proposal"]["id"]
        assert set(x["contributor"] for x in history["entries"]) == set(authors)
        assert len({x["source_ref"] for x in history["entries"]}) == 3
        for (obs, prop), client in zip(both,(a,b)):
            assert client.ask({"op":"inspect","observation":obs["item"]["id"]})["proposals"][0]["id"] == prop["proposal"]["id"]
        return {"revision_receipts":results, "history":history, "source":a.ask(demo[4]),
                "node_context":a.ask(demo[-2]), "shared_only":a.ask(demo[-1])}


def distribution(values):
    values = sorted(values)
    return {f"p{p}":round(values[math.ceil(len(values)*p/100)-1],3) for p in (50,95,99)}


def summarize(samples):
    result = {"n":len(samples),"client_ms":distribution([s[0] for s in samples])}
    if samples[0][1]:
        for key in ["kernel_us","db_us","db_calls"]:
            result[key] = distribution([s[1][key] for s in samples])
    return result


def node(i):
    return f"load.feature.{i % NODES:03}"


def seed(db, catalog):
    def worker(worker_id):
        obs_stats, prop_stats = [], []
        with Client(db,catalog,f"import-{worker_id}") as c:
            for i in range(worker_id,COUNT,4):
                obs, prop = pair(f"seed-{i:05}",node(i))
                for cmd, stats in [(obs,obs_stats),(prop,prop_stats)]:
                    result, sample = c.request(cmd)
                    assert result == "created"
                    stats.append(sample)
        return obs_stats, prop_stats
    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        parts = list(pool.map(worker,range(4)))
    elapsed = time.perf_counter()-start
    return {"claims":COUNT,"clients":4,"elapsed_s":round(elapsed,3),"claims_per_sec":round(COUNT/elapsed,1),
            "observe":summarize([x for a,_ in parts for x in a]),
            "submit":summarize([x for _,b in parts for x in b])}


def reads(c, n, offset):
    samples = {key:[] for key in ["context","inspect","lookup"]}
    for i in range(n+15):
        k = ((i+offset)*7919) % COUNT
        key = list(samples)[i%3]
        if key == "context":
            request = {"op":key,"node":node(k),"limit":25}
        elif key == "inspect":
            request = {"op":key,"observation":f"o-seed-{k:05}"}
        else:
            request = {"op":key,"clues":node(k),"limit":5}
        result, sample = c.request(request)
        if key == "context":
            assert len(result["proposals"]) == 25
            assert all(x["proposal"]["node"] == node(k) and x["source_ref"] for x in result["proposals"])
        elif key == "inspect":
            assert result["proposals"][0]["id"] == f"p-seed-{k:05}"
        else:
            assert result[0]["node"] == node(k)
        if i >= 15:
            samples[key].append(sample)
    return samples


def benchmark(db,catalog):
    output = {}
    for timing in (False, True):
        with Client(db,catalog,"reader",timing=timing) as c:
            samples = reads(c,750,0)
            output["single_timing_"+str(timing).lower()] = {k:summarize(v) for k,v in samples.items()}
    start_gate = threading.Barrier(4,timeout=15)
    stop = threading.Event()
    def reader(i):
        with Client(db,catalog,f"reader-{i}") as c:
            start_gate.wait()
            return reads(c,600,i*37)
    def writer():
        samples = []
        with Client(db,catalog,"live-writer") as c:
            start_gate.wait()
            while not stop.is_set():
                obs,prop = pair(f"stream-{len(samples):06}",node(len(samples)))
                c.ask(obs)
                result, sample = c.request(prop)
                assert result == "created"
                samples.append(sample)
        return samples
    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        writer_job = pool.submit(writer)
        jobs = [pool.submit(reader,i) for i in range(3)]
        try:
            groups = [j.result() for j in jobs]
        finally:
            stop.set()
        writes = writer_job.result()
    elapsed = time.perf_counter()-start
    assert writes
    output["mixed"] = {k:summarize([s for group in groups for s in group[k]]) for k in groups[0]}
    output["mixed"].update({"readers":3,"writers":1,"elapsed_s":round(elapsed,3),
                            "read_ops_per_sec_including_warmup_and_startup":round((1800+45)/elapsed,1),
                            "concurrent_submits":summarize(writes)})
    return output


def pg_counts(db):
    return json.loads(sql(db,"SELECT json_build_array((SELECT count(*) FROM et_observation),"
                             "(SELECT count(*) FROM et_proposal))"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--auto-default",metavar="FIXTURE",help="test deterministic SDK default adjudication in a new database")
    mode.add_argument("--evolution", metavar="FIXTURE", help="test review lifecycle in a new isolated database")
    mode.add_argument("--windows-client",metavar="TEST_DATABASE", help="measure a Windows agent against a completed run")
    mode.add_argument("--restart-local",action="store_true",
                        help="restart the entire local project cluster during this test")
    args = parser.parse_args()
    if args.auto_default:
        from auto_default_case import run
        run(Path(args.auto_default), Client, sql, parallel, ROOT)
        return
    if args.evolution:
        from evolution_case import run
        run(Path(args.evolution), Client, sql, parallel, ROOT)
        return
    if args.windows_client:
        db = args.windows_client
        if os.name != "nt" or not re.fullmatch(r"et_test_[0-9]{8}_[0-9]{6}_[0-9]{6}",db):
            parser.error("supply a completed local test database from Windows")
        folder = LOCAL/"tests"/db
        path = folder/"report.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        with Client(db,folder/"taxonomy.json","windows-agent") as c:
            samples = reads(c,750,0)
        report["windows_client"] = {"platform":platform.platform(),"warm":True,
                                    "read_timing":{k:summarize(v) for k,v in samples.items()}}
        stage = folder/"report.windows.tmp"
        stage.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        stage.replace(path)
        print(f"PASS {path}")
        return
    db = "et_test_"+datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    folder = LOCAL/"tests"/db
    folder.mkdir(parents=True)
    catalog = folder/"taxonomy.json"
    catalog.write_text(json.dumps(json.loads(CATALOG.read_text()) +
                                  [{"id":node(i),"label":f"合成功能{i}"} for i in range(NODES)],ensure_ascii=False))
    sql("postgres","CREATE DATABASE "+db)
    snapshot = functionality(db,catalog)
    print("Concurrent contributions and idempotency passed; loading 10,000 claims",flush=True)
    inserted = seed(db,catalog)
    sql(db,"ANALYZE et_proposal")
    sql(db,"ANALYZE et_observation")
    before = sql(db,"SELECT pg_postmaster_start_time()")
    counts = pg_counts(db)
    assert counts[1] == COUNT+7 and counts[0] == COUNT+8, counts
    subprocess.run(["bash","scripts/postgres-local.sh","restart"],cwd=ROOT,check=True,timeout=90)
    after = sql(db,"SELECT pg_postmaster_start_time()")
    assert before != after and pg_counts(db) == counts
    with Client(db,catalog,"reader-after-restart") as c:
        for key,cmd in [("history",{"op":"history","target":"p-run"}),
                        ("source",{"op":"inspect","observation":"excerpt"}),
                        ("node_context",{"op":"context","node":"a.uart0.rxwm"}),
                        ("shared_only",{"op":"context","node":"b.uart0.rxwm"})]:
            assert c.ask(cmd) == snapshot[key], key
        first = c.ask({"op":"context","node":node(0),"limit":2})["proposals"]
        second = c.ask({"op":"context","node":node(0),"limit":2,"after":first[-1]["proposal"]["id"]})["proposals"]
        assert first[-1]["proposal"]["id"] < second[0]["proposal"]["id"]
    print("Restart recovery passed; measuring client latency",flush=True)
    bench = benchmark(db,catalog)
    context_sql = (ROOT/"crates/kernel-cli/src/postgres/context.sql").read_text()
    plan = json.loads(sql(db, "PREPARE et_context(jsonb,text,text,boolean,text,jsonb) AS "+context_sql+
                         """; EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) EXECUTE et_context('["load.feature.031"]','','25',false,'','{}')"""))
    (folder/"context-plan.json").write_text(json.dumps(plan,indent=2)+"\n")
    assert "et_proposal_node_id" in json.dumps(plan), "paged context did not use the node index"
    report = {"database":db,"postgres":sql(db,"SHOW server_version"),"machine":platform.uname()._asdict(),
              "binary_sha256":hashlib.sha256(BIN.read_bytes()).hexdigest(),"fsync":sql(db,"SHOW fsync"),
              "synchronous_commit":sql(db,"SHOW synchronous_commit"),"protocol":"local WSL JSONL agent -> kernel -> private Unix socket",
              "postmaster_before":before,"postmaster_after":after,"before_after_counts":counts,
              "functional":snapshot,"seed":inserted,"query_benchmark":bench,"errors":0,"timeouts":0,
              "tested_at_utc":datetime.now(timezone.utc).isoformat()}
    path = folder/"report.json"
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print(f"PASS {path}",flush=True)


if __name__ == "__main__":
    main()
