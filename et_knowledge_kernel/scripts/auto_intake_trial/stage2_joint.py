"""Seal four independent exams, then run each against its own disposable database."""
from collections import Counter
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

import manual_prose_holdout as suite
from manual_prose_replay import events, replay, snapshot
import manual_sources


CASE_NAMES = ("ip1/name", "ip1/technical", "ip2/manual", "ip2/boundary")
PAPERS = ("A.txt", "B.txt", "grading-only.json")
load, save, sha = suite.load, suite.save, suite.sha


def sealed_files(base):
    paths = [base / name / paper for name in CASE_NAMES for paper in PAPERS]
    paths += [base / ip / "version.json" for ip in ("ip1", "ip2")]
    paths += [base / "release.json"]
    return {p.relative_to(base).as_posix(): sha(p) for p in paths}


def latest_submission(run):
    return load(next(p for p in (run / "retry-submission.json", run / "submission.json") if p.is_file()))


def role_metrics(folder):
    phases = {e["phase"]: e["elapsed_ms"] for e in events(folder, "phases.jsonl")}
    result = load(folder / "result.json")
    calls = events(folder, "kernel.jsonl")
    entries = load(folder / "entries.json")
    evidence = latest_submission(folder).get("evidence", [])
    transcripts = [folder / name for name in ("host.jsonl", "retry-host.jsonl") if (folder / name).exists()]
    threads = []
    actions = []
    for transcript in transcripts:
        for e in events(folder, transcript.name):
            if e.get("type") == "thread.started":
                threads.append(e["thread_id"])
            item = e.get("item", {})
            if e.get("type") == "item.completed" and item.get("type") in ("mcp_tool_call", "command_execution", "web_search"):
                actions.append({k:item[k] for k in ("type", "server", "tool", "status") if k in item})
    writes = [c for c in calls if c["request"]["op"] == "contribute"]
    return dict(model=load(folder / "model.json"), threads=threads, tool_calls=actions,
                phases_ms=phases, task_ms=phases["finished"],
                agent_wall_ms=phases["agent_returned"]-phases["dispatch"],
                after_agent_ms=phases["finished"]-phases["agent_returned"],
                first_kernel_ops=[c["request"]["op"] for c in calls[:8]],
                files_read=[k for k,v in result["file_reads"].items() if v],
                card_refs_supplied=[v["ref"] for v in entries.values()],
                evidence_used={str(k):entries[k]["ref"] for k in evidence if k in entries},
                submitted_evidence=evidence, source_citations=result["source_citations"],
                writes=[dict(ref=c["request"].get("source_ref"), receipt=c["response"].get("result",{}).get("receipt"),
                             db_us=c["response"].get("timing",{}).get("db_us")) for c in writes],
                manual_hook=result.get("manual_contribution"))


def inventory(state):
    return Counter((c["source_ref"], c["proposal"]["quote"]) for c in state["proposals"])


def observe(out):
    a,b = (role_metrics(out / role) for role in ("A", "B"))
    before, after, consumed = (load(out / (name+".json")) for name in ("before", "after-A", "after-B"))
    observed = dict(A=a, B=b, separate_sessions=bool(a["threads"] and b["threads"]) and
                    set(a["threads"]).isdisjoint(b["threads"]), records_before=len(before["proposals"]),
                    records_after=len(after["proposals"]), unchanged_by_B=consumed==after,
                    records=[dict(ref=c["source_ref"], quote=c["proposal"]["quote"]) for c in after["proposals"]])
    save(out / "observations.json", observed)
    replay(out / "A.json", out / "A", out / "repeat-author")
    repeated = snapshot(load(out / "A.json"), out)
    save(out / "after-repeat.json", repeated)
    observed["stable_on_repeat"] = inventory(repeated) == inventory(after)
    observed["records_after_repeat"] = len(repeated["proposals"])
    save(out / "observations.json", observed)


def run(base, case, regression=None):
    if case not in CASE_NAMES or load(base / "exam-lock.json") != sealed_files(base):
        raise ValueError("Exam inputs do not match the previously sealed packet")
    release = load(base/"release.json")
    if not regression and any(sha(suite.ROOT / name) != digest for name, digest in release["files"].items()):
        raise ValueError("The production release changed after the exam was sealed")
    packet = base / case
    version = load(packet.parent / "version.json")
    out = packet / (regression or "run")
    out.mkdir()
    for name in PAPERS:
        shutil.copyfile(packet / name, out / name)
    ranges = version["manual_chapter_ranges"]
    save(out / "freeze.json", dict(version, manual_chapter_pages=ranges[0],
         input_sha256={name:sha(out / name) for name in PAPERS}))
    register = manual_sources.register
    def register_manual(destination, scopes):
        return register(destination, [dict(scope, pages=ranges, title=version["manual_title"]) for scope in scopes])
    with patch.object(manual_sources, "register", register_manual), patch.multiple(
        suite, IP=version["ip"], NODE=version["node"], inputs=lambda:list(map(Path,version["sources"])), observe=observe
    ):
        suite.run(out, recorded_author=packet / "run" if regression else None)


if __name__ == "__main__":
    base = Path(sys.argv[1]).resolve()
    if base.parent != suite.TESTS or not base.name.startswith("stage2-joint-"):
        raise SystemExit("Expected a project-local stage2-joint-* exam directory")
    if sys.argv[2] == "seal":
        lock = base / "exam-lock.json"
        if lock.exists():
            raise SystemExit("Exam already sealed")
        save(lock, sealed_files(base))
    else:
        if len(sys.argv) > 3 and (len(sys.argv)!=4 or not suite.re.fullmatch("regression(?:-[a-z0-9]+)*",sys.argv[3])):
            raise SystemExit("Optional final argument: regression or a named regression-*")
        run(base, sys.argv[2], regression=sys.argv[3] if len(sys.argv)>3 else None)
