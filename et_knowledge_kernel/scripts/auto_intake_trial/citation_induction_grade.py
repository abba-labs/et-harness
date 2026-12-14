"""Grade the frozen criteria with no arm, score, experiment context or other tasks in the model input."""
from concurrent.futures import ThreadPoolExecutor
from random import Random
import sys

from citation_induction_trial import OUT, read_json, save, check
import feedback_transfer_coresc as grading


def grade(area):
    protocol = read_json(OUT/"protocol.json")
    summary = read_json(area/"summary.json")
    ip = area.name.split("-")[0]
    criteria = protocol["criteria"][ip]
    question = protocol["questions"][int(ip=="eqep")]
    check((area/"question.txt").read_text(encoding="utf8") == question, "Question drift")
    jobs = sorted(summary["readers"])
    check(len(jobs) == 2*protocol["readers"], "Incomplete pairs")
    Random(2039).shuffle(jobs)
    grading.OUT = area
    (area/"grading/empty").mkdir(exist_ok=True,parents=True)
    (area/(ip+".txt")).write_text(question, encoding="utf8")
    save(area/"rubric.json",{ip:criteria})

    def review(tag):
        score_file = area/"grading"/tag/"score.json"
        result = (read_json(score_file) if score_file.exists() else
                  grading.judge(area,dict(id=tag,case=ip)))
        check(all(e["item"]["type"] in ("error","reasoning","agent_message")
                  for e in grading.read_lines(score_file.parent/"host.jsonl") if e["type"]=="item.completed"),
              "Grader used tools")
        marks = [result[f"f{i+1}"]["ok"] for i in range(len(criteria))]
        return dict(marks=marks, supported=sum(marks), hard=result["hard_errors"],
                    unsupported=result["unsupported"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        scores = dict(zip(jobs,pool.map(review,jobs)))
    save(area/"scores.json", scores)
    print(ip,scores,flush=True)


if __name__=="__main__":
    for name in sys.argv[1:]:
        grade(OUT/name)
