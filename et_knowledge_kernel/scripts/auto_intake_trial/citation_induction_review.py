"""Read-only acceptance review of the archived trial. No live database access."""
from collections import Counter
from pathlib import Path
from statistics import median
from time import perf_counter
import sys

from citation_induction_trial import OUT, ROOT, SYS, apply, check, read_json, resolver, save, sha
from code_sources import function_evidence_refs
from manual_prose_replay import events


def validate_stock(area, arm):
    trace = events(area/arm, "kernel.jsonl")
    facts = {}
    for event in trace:
        req = event["request"]
        if req["op"] == "contribute":
            receipt = event["response"]["result"]
            check(receipt["verification_scope"]=="versioned_code", "Wrong knowledge kind")
            facts[req["source_ref"]] = req["fact"]
    return facts


def summarize(area, programs):
    summary = read_json(area/"summary.json")
    check(read_json(area/"release.json")["removed"], "Unreleased disk")
    stocks = {a:validate_stock(area,a) for a in ("baseline","fixed_two","learned","duplicate")}
    check(stocks["learned"] == stocks["fixed_two"] == stocks["duplicate"], "Stock mismatch")
    check(stocks["baseline"].items() <= stocks["learned"].items(), "Prior evidence lost")
    original = SYS if area.name.startswith("sysc") else area/"A"
    answer = read_json(original/"submission.json")
    reads = read_json(original/"result.json")["file_reads"]
    cfg = read_json(area/"learned.json")
    nodes = list(cfg["peripherals"])
    # Pair both paths on the same keys, digest cache starts empty on each invocation.
    durations = {"learned":[], "baseline":[]}
    for i in range(21):
        for arm in (["baseline","learned"] if i%2 else ["learned","baseline"]):
            start = perf_counter()
            if arm == "baseline":
                function_evidence_refs(cfg,nodes,answer["evidence"],reads,{})
            else:
                aliases = resolver(cfg,nodes,answer["answer"],programs)
                apply(cfg,nodes,answer["evidence"],reads,{},aliases)
            if i:
                durations[arm].append((perf_counter()-start)*1000)
    scores = read_json(area/"scores.json")
    grades = {}
    for tag, reader in summary["readers"].items():
        arm = tag.split("-")[1]
        grade = scores[tag]
        check(all(ref in stocks[arm] for ref in reader["refs"]),"Wrong provenance")
        check(read_json(area/tag/"result.json")["answer"]==read_json(area/"grading"/tag/"input.json")["answer"],
              "Mismatch between grading and delivered text")
        grades[tag] = dict(**grade, total_ms=reader["ms"],search_ms=reader["search_ms"],
                           tool_calls=reader["calls"],refs=reader["refs"],answer=reader["answer"])
    result = dict(trial=area.name, release=read_json(area/"release.json"), author=summary.get("author"),
                  arms=summary["arms"], repeated_write=summary["duplicate"], grades=grades,
                  delta=sorted(stocks["learned"].keys()-stocks["baseline"].keys()),
                  fixed_same_content=True, preprocessor_ms={k:round(median(v),3) for k,v in durations.items()},
                  paired_extra_ms=round(median(a-b for a,b in zip(durations["learned"],durations["baseline"])),3))
    if original == SYS:
        # Additional control after the blind run. Remove the specific parameter check from the read log.
        ref, = result["delta"]
        symbol = ref.rsplit("/",1)[1]
        spans = apply(cfg,nodes,[symbol],reads,{},aliases)
        hit, = spans[symbol]
        source = Path(hit["path"])
        check(sha(source)==hit["sha256"],"Changed source")
        lines = source.read_text(encoding="utf-8-sig").splitlines()
        n, = [i for i in range(hit["start"],hit["end"]+1) if "assert_param" in lines[i-1]]
        partial = {str(source):[dict(start=a,end=b,sha256=hit["sha256"])
                                for a,b in [(hit["start"],n-1),(n+1,hit["end"])]]}
        check(not apply(cfg,nodes,[symbol],partial,{},aliases),"Incomplete condition accepted")
        check(stocks["learned"][ref]=="\n".join(lines[hit["start"]-1:hit["end"]]), "Wrong quotation")
        result["condition_control"] = dict(missing_line=n, rejected=True, original=[hit["start"],hit["end"]])
    return result


def review(sysc, eqep):
    protocol = read_json(OUT/"protocol.json")
    learned = read_json(OUT/"learning.json")
    check(sha(OUT/"learning.json")==protocol["inputs"]["learning.json"], "Unsealed candidate")
    transfer = read_json(OUT/"transfer.json")
    groups = Counter()
    for r in transfer:
        check(not r["false_accepts"], "False acceptance")
        for arm, marks in r["arms"].items():
            check(marks[2], "Lost an existing canonical reference")
            groups[arm] += sum(marks[:2])
    cases = [summarize(OUT/name, learned["programs"]["learned"]) for name in (sysc,eqep)]
    new = cases[1]
    # An unchanged input or an exact match with a static competitor cannot establish a learning advantage.
    verdict = "unproven" if not new["delta"] or new["fixed_same_content"] else "needs_review"
    return dict(protocol=protocol,learning=learned,controlled=dict(ip_count=len(transfer),
                equivalent_keys=2*len(transfer), recovered=dict(groups), original_preserved=True,
                negative_cases=sum(x["negative_count"] for x in transfer), false_accepts=0),
                cases=cases,new_ip_advantage=verdict)


if __name__=="__main__":
    result = review(*sys.argv[1:])
    save(OUT/"review.json",result)
    print(result["controlled"])
    for case in result["cases"]:
        print(case["trial"],case["preprocessor_ms"],case["paired_extra_ms"],len(case["delta"]))
