"""Measure automatic contributions after a fixed real answer using paired fresh stores."""
from contextlib import ExitStack
from pathlib import Path
from statistics import median
import json
import os
import subprocess
import sys
from unittest.mock import patch

from isolated_reader import ROOT, host
from manual_prose_holdout import linux, sha
from manual_prose_replay import check_disk, connect_to, events, load, pg_base, pg_sql, replay, save
from code_sources import register as register_code
from manual_sources import register as register_manual


def measure(case, output, version=None):
    run = case / "run"
    cfg = load(run / "A.json")
    if version is None:
        version = load(case.parent / "version.json")
    sources = version["sources"]
    if any(sha(Path(path)) != digest for path,digest in sources.items()):
        raise RuntimeError("The original sources changed")
    out = case / output
    out.mkdir()
    check_disk(out)
    scratch = ROOT / ".local/r" / os.environ["ET_KERNEL_MANAGED_TRIAL"]
    svd_dir, code_dir, manual_dir = [scratch / key for key in ("svd","code","manual")]
    manifest = version.get("source_manifest")
    if manifest:
        pdf, = [Path(item["path"]) for item in manifest if item["role"] == "pdf"]
        svd, = [Path(item["path"]) for item in manifest if item["role"] == "svd"]
        code_files = [(item["role"], Path(item["path"])) for item in manifest if item["role"] in ("driver", "test")]
    else:
        pdf, svd, driver, test = map(Path, sources)
        code_files = [("driver", driver), ("test", test)]
    value = subprocess.check_output([*pg_base(), "ET_KERNEL_SVD_DIR="+svd_dir.relative_to(ROOT).as_posix(),
        "bash", "scripts/postgres-local.sh", "register-svd", linux(svd)], cwd=ROOT, encoding="utf8")
    node = version["node"]
    def scope(path):
        return dict(node=node, path=str(path), name=path.name, sha256=sources[str(path)])
    code_pins = register_code(code_dir, [dict(scope(path),kind=role) for role,path in code_files])
    manual_pins = register_manual(manual_dir, [dict(scope(pdf),title=version["manual_title"],pages=version["manual_chapter_ranges"])])
    if (cfg["source"], cfg["code_pins"], cfg["manual_pins"]) != (json.loads(value)["source"],code_pins,manual_pins):
        raise RuntimeError("Registered versions differ from the first-blind run")
    cfg.update(svd_catalog=str(svd_dir),code_catalog=str(code_dir),manual_catalog=str(manual_dir))
    cfg["kernel"] = [v for v in cfg["kernel"] if not v.startswith(("ET_KERNEL_SVD_DIR=","ET_KERNEL_CODE_DIR="))]
    pos = cfg["kernel"].index("bash")
    cfg["kernel"][pos:pos] = ["ET_KERNEL_SVD_DIR="+svd_dir.relative_to(ROOT).as_posix(),
                              "ET_KERNEL_CODE_DIR="+code_dir.relative_to(ROOT).as_posix()]
    expected = sorted(x["request"]["source_ref"] for x in events(run/"A","kernel.jsonl") if x["request"]["op"]=="contribute")
    rows = []
    for i in range(5):
        current = {}
        for arm in (("off","on") if i%2 == 0 else ("on","off")):
            db = f"cost_{i}_{arm}"
            pg_sql("CREATE DATABASE "+db)
            setting = dict(cfg, kernel=connect_to(cfg,db,manual_dir))
            dest = out / f"pair-{i+1}-{arm}"
            dest.mkdir()
            with ExitStack() as controls:
                if arm=="off":
                    setting.pop("manual_catalog")
                    setting.pop("manual_pins")
                    setting.pop("code_pins")
                    original_finish = host.ProjectPlugin.finish
                    def reuse_only(plugin, entries, keys):
                        reusable = [key for key in keys if key not in entries or entries[key].get("kind") in
                                    ("knowledge","source_property","conflict")]
                        return original_finish(plugin,entries,reusable)
                    controls.enter_context(patch.object(host.ProjectPlugin,"finish",reuse_only))
                    controls.enter_context(patch.object(host,"handoff_cited_fields",return_value=[]))
                    controls.enter_context(patch.object(host,"handoff_selected_bound_fields",return_value=None))
                save(dest/"A.json",setting)
                outcome = replay(dest/"A.json",run/"A",dest/"A")
            writes = [e for e in events(dest/"A","kernel.jsonl") if e["request"]["op"]=="contribute"]
            if sorted(e["request"]["source_ref"] for e in writes) != (expected if arm=="on" else []):
                raise RuntimeError("Paired replay did not reproduce expected contributions")
            current[arm] = dict(post_ms=outcome["post_delivery_ms"], writes=len(writes),
                write_transport_ms=sum(e["ms"] for e in writes),
                write_db_ms=sum(e["response"].get("timing",{}).get("db_us",0) for e in writes)/1000)
        current["difference_ms"] = current["on"]["post_ms"]-current["off"]["post_ms"]
        rows.append(current)
        save(out/"pairs.json",rows)
    save(out/"summary.json",dict(samples=len(rows), contributions=len(expected), live_model_calls=0,
        extra_median_ms=median(r["difference_ms"] for r in rows),
        extra_range_ms=[min(r["difference_ms"] for r in rows),max(r["difference_ms"] for r in rows)],
        write_transport_median_ms=median(r["on"]["write_transport_ms"] for r in rows),
        write_db_median_ms=median(r["on"]["write_db_ms"] for r in rows)))


if __name__ == "__main__":
    case = Path(sys.argv[1]).resolve()
    if case.parents[2] != ROOT/".local/tests" or not case.parents[1].name.startswith("stage2-joint-"):
        raise SystemExit("Expected a case in a sealed stage2-joint-* run")
    output = sys.argv[2] if len(sys.argv)>2 else "cost-all"
    if output not in ("cost-all", "cost-all-v2"):
        raise SystemExit("Expected a new cost-all output directory")
    measure(case,output)
