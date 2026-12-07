"""Reconstruct one old A inventory on a disposable volume and run both B routes."""

import argparse
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts/auto_intake_trial"), str(ROOT / "adapters/project")]

import manual_prose_holdout as suite
import query_session as query


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=("mau_sincos", "emif1_command"))
    args = parser.parse_args()
    source = ROOT / ".local/tests/stage2-closeout-purpose-20261201/runs" / args.case
    original = source / "run"
    recorded_author = source / "derived-unmarked"
    base = ROOT / ".local/tests/retrieval-feedback-20261204/training" / args.case
    base.mkdir(parents=True, exist_ok=False)  # Never overwrite archived results.
    out = base / "rebuild"
    out.mkdir()
    for name in ("A.txt", "B.txt", "grading-only.json", "freeze.json"):
        shutil.copyfile(original / name, out / name)
    version = suite.load(out / "freeze.json")
    visible = suite.load(original / "A.json")["resources"]

    def run_query(rebuilt):
        query.ROOT = base
        options = SimpleNamespace(
            config=rebuilt / "B.json",
            task=rebuilt / "B.txt",
            output=base / "query-session",
            actor="consumer",
            query_session="training-fresh",
            active_node=None,
            model="gpt-6.1-terra",
            effort="medium",
            delivery_events=False,
        )
        query.run_query(options)

    with patch.multiple(suite, IP=version["ip"], NODE=version["node"], observe=run_query):
        suite.run(
            out,
            recorded_author=recorded_author,
            source_manifest=version["source_manifest"],
            visible_resources=visible,
            measure_manual=False,
        )


if __name__ == "__main__":
    main()
