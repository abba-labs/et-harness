"""Run under scripts/postgres-local.sh test. Check v8 upgrade and joint feature contributions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import json
import os
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "adapters/project"))
from run_codex import Kernel


def main():
    trial = os.environ["ET_KERNEL_MANAGED_TRIAL"]
    shell = ["bash", "scripts/postgres-local.sh"]

    def sql(query):
        result = subprocess.run([*shell, "psql", "-XAtq"], input=query, cwd=ROOT,
                                text=True, capture_output=True, check=True)
        return result.stdout.strip()

    assert f"/.local/r/{trial}/" in sql("SHOW data_directory")
    out = ROOT / ".local/tests" / ("binding-regression-" + trial)
    out.mkdir()
    seed = out / "taxonomy.json"
    nodes = [dict(id="chip", label="chip", parent=None, aliases=[], uses=[]),
             dict(id="chip.ip", label="IP", parent="chip", aliases=[], uses=[])]
    seed.write_text(json.dumps(nodes), encoding="utf8")
    schemas = ROOT / "crates/kernel-cli/src/postgres"
    ordered = ["schema.sql", "review-schema.sql", "source-schema.sql", "short-schema.sql",
               "candidate-schema.sql", "reading-schema.sql", "catalog-schema.sql", "feature-schema.sql"]
    sql("CREATE SCHEMA upgrade_fixture; ALTER DATABASE et_kernel SET search_path=upgrade_fixture")
    sql(";\n".join((schemas / name).read_text() for name in ordered))
    sql("INSERT INTO et_catalog VALUES(true,8,'" + json.dumps(nodes) + "'::jsonb)")
    # Two laboratory locations in one test edition deliberately repeat a typed entry.
    # Production handoffs and the real multi-IP source files have a separate archived replay.
    rows = out / "manual-rows.json"
    edition = "test-fixture@sha256:" + "a"*64
    refs = [edition+"#one", edition+"#two"]
    subject = "chip.IP.CTRL[0:0]"
    text = "Mode [0:0]: Write 1 Enable. 0 Disable. Read back 0 Disabled. 1 Enabled."
    rows.write_text(json.dumps({r:dict(subject=subject, scope="chip.ip",text=text) for r in refs}),encoding="utf8")

    def session(actor, admin=True):
        log = out / actor
        log.mkdir(exist_ok=True)
        args = ["env", "ET_KERNEL_CATALOG_ADMIN="+str(int(admin)), "ET_KERNEL_MANUAL_ROWS="+str(rows),
                *shell, "agent", str(seed), actor]
        return closing(Kernel(args, log))

    barrier = threading.Barrier(2, timeout=30)

    def submit(index):
        with session("writer"+str(index)) as k:
            seen = k.ask("catalog_status")["revision"]
            receipt = k.ask("contribute", source_ref=refs[index], fact=subject+" | 读回 1 | Enabled")
            barrier.wait()
            args = dict(parent="chip.ip", label=["观察状态","状态读回"][index],
                        input_id=receipt["id"], expected_revision=seen)
            first = k.ask("bind_feature", **args)
            assert k.ask("bind_feature", **args)["status"]=="reused"
            return first

    with ThreadPoolExecutor(max_workers=2) as pool:
        pair = list(pool.map(submit, [0,1]))
    assert sorted(x["status"] for x in pair)==["created","reused"]
    feature, = {r["feature"] for r in pair}
    assert sql("SELECT schema_version FROM et_catalog")=="14"
    with session("second") as k:
        before = k.ask("current",node=feature)["proposals"]
        assert len(before)==1 and {s["source_ref"] for s in before[0]["classification_sources"]}==set(refs)
        assert len(k.ask("current",node="chip.ip")["proposals"])==1
        assert len(k.ask("context",node="chip.ip")["proposals"])==2
        write = k.ask("contribute",source_ref=refs[0],fact=subject+" | 写入 1 | Enable")
        args = dict(parent="chip.ip",label="another phrase",input_id=write["id"],expected_revision=0)
        pending = k.ask("bind_feature",**args)
        assert pending["status"]=="pending" and k.ask("get_contribution",id=write["id"])["classification"]
        assert k.ask("bind_feature",target=feature,**args)["status"]=="attached"
        current=k.ask("current",node=feature)["proposals"]
        assert len(current)==2 and len({c["proposal"]["id"] for c in current})==2
        target = next(c for c in current if "写入" in c["proposal"]["claim"])
        assert len(target["classification_sources"])==1
        bad=k.ask("contribute",source_ref=refs[0],fact=subject+" | 读回 1 | Disabled")
        assert k.ask("bind_feature",target=feature,**dict(args,input_id=bad["id"]))["status"]=="pending"
    with session("ordinary",False) as k:
        try:
            k.ask("bind_feature", **args)
        except ValueError as exc:
            assert exc.args[0]["code"]=="catalog_forbidden"
        else:
            raise AssertionError("ordinary actor changed a feature")
        assert len(k.ask("current",node=feature)["proposals"])==2
    print("PASS v8 upgrade, two concurrent references, idempotent retry, distinct action, pending, and permission",out)


if __name__=="__main__":
    main()
