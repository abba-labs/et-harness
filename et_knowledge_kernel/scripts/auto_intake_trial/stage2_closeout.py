"""Freeze real engineering papers and run each independent A/B pair on its own test volume."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import re
import shutil
from unittest.mock import patch

import manual_prose_holdout as suite
from stage2_joint import observe
from stage2_joint_cost import measure


def release():
    files = {suite.ROOT / name for name in ("Cargo.toml", "Cargo.lock")}
    for folder, suffixes in (("adapters/project", {".py"}), ("crates", {".rs", ".toml", ".sql"}),
                             ("scripts/auto_intake_trial", {".py"})):
        files.update(p for p in (suite.ROOT / folder).rglob("*") if p.suffix in suffixes and p.is_file())
    files.update(suite.ROOT / "scripts" / name for name in (
        "postgres-local.sh", "postgres-test-volume.sh", "register-svd.py",
    ))
    files.add(suite.ROOT / ".local/target/release/kernel-cli")
    return {p.relative_to(suite.ROOT).as_posix(): suite.sha(p) for p in sorted(files)}


def cases(folder):
    data = suite.load(folder / "exams" / "manifest.json")
    rows = data["cases"] if isinstance(data, dict) else data
    index = {row["id"]: row for row in rows}
    if len(rows) != len(index) or any(not re.fullmatch("[a-z0-9_-]+", name) for name in index):
        raise ValueError("Duplicate or invalid case ID")
    return index


def packet_files(folder, rows):
    paths = {folder / "exams" / "manifest.json"}
    hashes = {}
    for row in rows.values():
        paths.update(Path(row[key]) for key in ("A", "B", "grade_path"))
        for item in row["resources"] + row.get("visible_resources", []):
            path = Path(item["path"])
            if path not in hashes:
                hashes[path] = suite.sha(path)
            if hashes[path] != item["sha256"]:
                raise ValueError(f"Source pin changed: {path}")
            paths.add(path)
    return {str(p): hashes[p] if p in hashes else suite.sha(p) for p in sorted(paths)}


def execute(folder, case, row, regression=None):
    original = folder / "runs" / case / "run"
    out = original if regression is None else original.parent / regression
    out.mkdir(parents=True)
    for key, dest in (("A","A.txt"), ("B","B.txt"), ("grade_path","grading-only.json")):
        shutil.copyfile(row[key], out / dest)
    ranges = row["manual_pages"]
    manifest = row["resources"]
    if any(item["role"] not in {"pdf", "svd", "driver", "test"} for item in manifest):
        raise ValueError("Unknown registered source role")
    version = dict(ip=row["ip"], node=row.get("node", "et6801." + row["ip"].lower()),
                   source_manifest=manifest, sources={str(Path(i["path"])):i["sha256"] for i in manifest},
                   manual_title=row["manual_title"], manual_chapter_ranges=ranges, manual_chapter_pages=ranges[0],
                   input_sha256={name:suite.sha(out/name) for name in ("A.txt","B.txt","grading-only.json")})
    suite.save(out / "freeze.json", version)
    visible = [str(Path(item["path"])) for item in row.get("visible_resources", manifest)]
    with patch.multiple(suite, IP=version["ip"], NODE=version["node"], observe=observe):
        suite.run(out, recorded_author=original if regression else None, source_manifest=manifest,
                  visible_resources=visible, measure_manual=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("action", choices=("seal", "run", "cost", "regression"))
    parser.add_argument("case", nargs="?")
    parser.add_argument("--tag")
    args = parser.parse_args()
    folder = args.folder.resolve()
    if folder.parent != suite.TESTS or not folder.name.startswith("stage2-closeout-"):
        parser.error("Use a project-local stage2-closeout-* directory")
    rows = cases(folder)
    lock = folder / "release-and-exams.json"
    fingerprints = dict(files=release(), papers=packet_files(folder, rows))
    if args.action == "seal":
        if lock.exists():
            parser.error("This release has already been sealed")
        suite.save(lock, dict(utc=datetime.now(timezone.utc).isoformat(), **fingerprints))
        return
    saved = suite.load(lock)
    if saved["papers"] != fingerprints["papers"] or (args.action != "regression" and saved["files"] != fingerprints["files"]):
        raise RuntimeError("Release or exam input changed after freeze")
    if args.case not in rows:
        parser.error("Choose a frozen case")
    if args.action == "regression":
        if not args.tag or not re.fullmatch("regression-[a-z0-9-]+", args.tag):
            parser.error("Supply a new regression-* tag")
        execute(folder, args.case, rows[args.case], args.tag)
    elif args.action == "run":
        execute(folder, args.case, rows[args.case])
    else:
        case = folder / "runs" / args.case
        measure(case, "cost-all", suite.load(case / "run" / "freeze.json"))


if __name__ == "__main__":
    main()
