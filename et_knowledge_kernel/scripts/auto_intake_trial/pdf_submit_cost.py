"""Time a recorded, already-selected PDF fact through the normal project plugin."""
from contextlib import closing
from pathlib import Path
import statistics
import subprocess
import sys
from time import perf_counter
from uuid import uuid4

from isolated_reader import ROOT
from project_plugin import ProjectPlugin
from run_codex import Kernel, load, save


def measure(recorded, output):
    cfg = load(recorded/"A.json")
    entries = load(recorded/"out/entries.json")
    keys = load(recorded/"out/submission.json")["evidence"]
    assert len(keys) == 1
    entry = entries[keys[0]]
    node, group = entry["node"], entry["group"]
    trial = uuid4().hex[:8]
    settings = ["ET_KERNEL_PG_INSTANCE=intake", "ET_KERNEL_TRIAL_ID="+trial]
    pg = ["wsl", "-d", "Ubuntu", "--", "env", *settings, "bash", "scripts/postgres-local.sh"]
    subprocess.run([*pg, "start"], check=True)
    results = []
    try:
        for index in range(5):
            schema = f"submit_{index}"
            subprocess.run([*pg, "psql", "-d", "et_kernel", "-c", "CREATE SCHEMA "+schema],
                           check=True, capture_output=True)
            cmd = [s for s in cfg["kernel"] if not s.startswith("ET_KERNEL_DATABASE=")]
            pos = cmd.index("bash")
            cmd[pos:pos] = [*settings, "PGOPTIONS=-c search_path="+schema]
            cmd[-1] = "examples/et6801-gpio-shared-feature.json"
            with closing(Kernel(cmd+["submit-replay"],output)) as kernel:
                assert not kernel.ask("current", node=node, group=group)["proposals"]
                plugin = ProjectPlugin(cfg, kernel.ask)
                times = {}
                for expected in ("created", "already_present"):
                    start = perf_counter()
                    receipt = plugin.finish(entries, keys)[0]["receipt"]
                    times[expected] = (perf_counter()-start)*1000
                    assert receipt["receipt"] == expected, receipt
                card, = kernel.ask("current", node=node, group=group)["proposals"]
                assert card["source_ref"] == entry["ref"]
                results.append(dict(schema=schema, proposal=card["proposal"]["id"], ms=times))
        report = dict(trial=trial, rows=results, samples=len(results), source_ref=entry["ref"],
                      first_median_ms=statistics.median(r["ms"]["created"] for r in results),
                      repeat_median_ms=statistics.median(r["ms"]["already_present"] for r in results),
                      scope="One previously selected, indexed PDF table entry. Timed ProjectPlugin.finish to receipt, with the DB connection ready. Excludes model time, PDF reading, indexing and full-task overhead.")
        save(output/"gpio-submit-cost.json",report)
        print(report["first_median_ms"],report["repeat_median_ms"])
    finally:
        subprocess.run([*pg, "stop"],check=True)


if __name__ == "__main__":
    source, output = [Path(s).resolve() for s in sys.argv[1:]]
    if not output.is_relative_to(ROOT/".local/tests"):
        raise ValueError("Choose a project test directory")
    measure(source, output)
