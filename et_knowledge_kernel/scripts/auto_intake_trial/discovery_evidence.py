"""Verify frozen local evidence and assemble a portable report. Does not launch models."""
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import json
from statistics import median
import sys
from time import perf_counter

from discover_gaps import ROOT, OUT, TESTS, read, digest, scan, first_pass, report
from discovery_replay import replay
from discovery_review import prepare, PROMPT

DOC=ROOT/"docs/evidence/feedback-discovery"


def file_hash(p):
    return sha256(p.read_bytes()).hexdigest()


def verify_survey():
    start=perf_counter()
    status,rows,authors=scan()
    early=first_pass(rows,authors)
    only_failures=[b for b in rows if b["status"]=="insufficient"]
    assert early==first_pass(only_failures,authors)
    assert early==first_pass(reversed(rows),authors)
    assert digest(early)==digest(read(OUT/"early.json"))
    no_readers=first_pass([],authors)
    assert replay(no_readers,learn=True)["proposals"]==[]
    survey=report(status,rows,authors)
    assert digest(survey)==digest(read(OUT/"discovery.json"))
    scan_ms=round((perf_counter()-start)*1000,2)
    experiment=read(OUT/"replay.json")
    assert experiment["source"]==digest(survey)
    freeze=read(OUT/"early-policy.json")
    assert freeze==experiment["initial"] and freeze["early"]==digest(early)
    start=perf_counter()
    learned=replay(early,learn=True)
    assert learned==freeze["learning"]
    learned_ms=round((perf_counter()-start)*1000,2)
    control=experiment["controlled"]
    assert all(not row["false_accepts"] for row in control)
    assert all(row["arms"]["learned"]==row["arms"]["fixed"] for row in control)
    assert len(set(r["node"] for r in control))==len(control)
    for field,value in replay(survey["candidate_records"]).items():
        assert experiment[field]==value
    # For the nominated problem, retrain on each old unsuccessful reader in isolation.
    target,=learned["proposals"]
    run,=[a for a in learned["inputs"] if a["author"]==target["author"]]
    candidate,=[r for r in early if r["ref"] in run["added"]]
    singles=[]
    for _,name in candidate["observations"]:
        single=first_pass([r for r in rows if r["folder"]==TESTS/name],authors)
        step=replay(single,learn=True)
        assert step["proposals"]==[target]
        singles.append(digest(name))
    info=dict(scan_and_check_ms=scan_ms,early_replay_ms=learned_ms,one_reader_at_a_time=singles,
              no_failures_no_program=not replay(first_pass([r for r in rows if r["status"]!="insufficient"],authors),
                                                learn=True)["proposals"],
              proposal=target, added=run["added"], changed_existing=0,
              inventory_groups_with_failure=sum(1 for g in survey["query_differences"] if g["statuses"].get("insufficient")),
              groups_with_mixed_status=sum(len(g["statuses"])>1 for g in survey["query_differences"]))
    return survey,experiment,info


def reviews(survey):
    data=read(OUT/"grading/review.json")
    assert data["prompt"]==digest(PROMPT)
    assert data["source"] in [digest(read(OUT/name)) for name in ("initial-survey.json","discovery.json")
                              if (OUT/name).exists()]
    plans=prepare(OUT/"discovery.json")
    assert len({r["thread"] for r in data["runs"]})==len(plans)==len(data["runs"])
    votes=defaultdict(list)
    for plan,row in zip(plans,data["runs"]):
        assert row["input"]==digest(plan["material"]) and set(row["votes"])==set(plan["ids"].values())
        for k,v in row["votes"].items():
            votes[k].append(v)
    assert set(votes)=={v["id"] for v in survey["candidate_records"]}
    assert all(len(c)==2 for c in votes.values())
    elapsed=[r["seconds"] for r in data["runs"]]
    return votes,dict(model=data["model"],effort=data["effort"],sessions=len(elapsed),
                      median_seconds=median(elapsed),sum_seconds=round(sum(elapsed),3),
                      agreements=sum(c[0]["label"]==c[1]["label"] for c in votes.values()),
                      input_hashes=[r["input"] for r in data["runs"]])


def readers(area,experiment):
    assert area.resolve().parent==ROOT/".local/gap-readers"
    plan,report=read(area/"plan.json"),read(area/"report.json")
    assert report["plan"]==digest(plan) and plan["source"]==digest(experiment["initial"])
    assert plan["rubric"]==digest(read(area/"rubric.json"))
    arms=defaultdict(list)
    checks={}
    for tag,row in report["rows"].items():
        path=area/(tag+".shelf")
        assert digest(read(path))==plan["shelves"][tag]
        answer=read(area/tag/"result.json")
        score=read(area/"grading"/tag/"score.json")
        assert answer["answer"]==row["answer"] and answer["status"]==row["status"]
        assert row["marks"]==[score[f"f{i+1}"]["ok"] for i in range(len(row["marks"]))]
        assert row["supported"]==sum(row["marks"]) and row["arm"]==plan["jobs"][tag]
        assert row["hard"]==score["hard_errors"] and row["unsupported"]==score["unsupported"]
        assert row["target_used"]==(plan["target"] in answer["refs"].values())
        for f in ("metrics.json","result.json","kernel.jsonl","search.jsonl","host.jsonl","context.json"):
            checks[f"{tag}/{f}"]=file_hash(area/tag/f)
        for f in ("score.json","host.jsonl","input.json"):
            checks[f"grading/{tag}/{f}"]=file_hash(area/"grading"/tag/f)
        arms[row["arm"]].append(dict(id=tag,**row))
    assert {k:len(v) for k,v in arms.items()}=={"original":2,"candidate":2}
    before,after=[read(area/(arms[k][0]["id"]+".shelf"))["current"]["proposals"] for k in ("original","candidate")]
    assert after[:-1]==before and after[-1]["source_ref"]==plan["target"]
    return dict(attempt=report["attempt"],threads=report["threads"],task=plan["task"],
                criteria=read(area/"rubric.json")[plan["case"]],arms=dict(arms),
                median_ms={k:median(v["ms"] for v in a) for k,a in arms.items()},checksums=checks)


def main(attempt):
    survey,experiment,info=verify_survey()
    votes,grading=reviews(survey)
    details={r["id"]:r for r in experiment["details"]}
    items=[]
    for r in survey["candidate_records"]:
        x=dict(r)
        x["original_receipts"]=[digest(pair) for pair in x.pop("observations")]
        x["later_receipts"]=[digest(p) for p in x.pop("later_observations")]
        x["review"]=votes[r["id"]]
        x["extractor"]=details[r["id"]]["current"]
        items.append(x)
    metrics={k:v for k,v in survey.items() if not isinstance(v,list)}
    metrics.update(records=len(items),unique_refs=len({x["ref"] for x in items}),
                   topics=len({x["group"] for x in items}),early_topics=len({x["group"] for x in items if x["first"]}),
                   two_direct=sum(all(v["label"]=="direct" for v in x["review"]) for x in items),
                   repeated=sum(x["consumers"]>=2 for x in items),
                   repeated_two_direct=sum(x["consumers"]>=2 and all(v["label"]=="direct" for v in x["review"]) for x in items))
    checks={str(p.relative_to(ROOT)).replace("\\","/"):file_hash(p) for p in
            [ROOT/"adapters/project/feedback_discovery.py",ROOT/"scripts/test-feedback-discovery.py",
             *[Path(__file__).with_name(n+".py") for n in
               ("discover_gaps","discovery_replay","discovery_review","discovery_readers","discovery_evidence",
                "citation_induction","citation_induction_trial")]]}
    results=dict(metrics=metrics,inventory_checks=info,review=grading,candidates=items,controlled=experiment["controlled"],
                 current=experiment["counts"],early_policy=digest(experiment["initial"]),
                 readers=readers(ROOT/".local/gap-readers"/attempt,experiment),implementation=checks)
    print(metrics,info["scan_and_check_ms"],info["early_replay_ms"],results["readers"]["median_ms"])
    DOC.mkdir(parents=True,exist_ok=True)
    (DOC/"results.json").write_text(json.dumps(results,ensure_ascii=False,indent=2)+"\n",encoding="utf8")


if __name__=="__main__":
    main(sys.argv[1])
