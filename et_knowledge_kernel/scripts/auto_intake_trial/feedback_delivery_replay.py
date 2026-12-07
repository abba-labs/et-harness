"""Replay unchanged B submissions against the actual query delivery entry point."""
import hashlib
import json
from pathlib import Path
from time import perf_counter
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "adapters/project"))
from query_delivery import checked_answer


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def main(archive, out):
    blind, key, metrics = [], {}, []
    for name, rel in (("narrow","controls/narrow-new"), ("direct","evaluation/r1-direct-old"),
                      ("contextual","evaluation/r1-contextual-old")):
        old = archive / rel
        draft = read(old/"submission.json")
        question = (old/"user.txt").read_text(encoding="utf8")
        source = {}
        for line in (old/"search.jsonl").read_text(encoding="utf8").splitlines():
            source.update(json.loads(line)["records"])
        before = read(old/"result.json")
        started = perf_counter()
        after, _ = checked_answer(draft, old, explain_code=True)
        elapsed = 1000*(perf_counter()-started)
        if before["evidence"] != after["evidence"] or before["refs"] != after["refs"]:
            raise ValueError("material changed during paired delivery")
        for arm, row in (("old",before), ("new",after)):
            ident = hashlib.sha256((name + arm + "trial").encode()).hexdigest()[:12]
            key[ident] = [name,arm]
            blind.append(dict(id=ident, question=question, answer=row["answer"],
                         sources=[source[k] for k in row["evidence"]]))
        # Keep question, source and all citations. Deliberately corrupt the assertion.
        for wrong in ("不论回调是否为空都会调用回调。","已通过板上实测。",
                      "时间过早仍会恢复使能并返回成功。","对状态位写 1 即可清除。"):
            edited = dict(draft, answer=wrong)
            guarded, _ = checked_answer(edited,old,explain_code=True)
            if guarded != after:
                raise ValueError(f"unverified draft escaped in {name}: {wrong}")
        metrics.append(dict(case=name, elapsed_ms=round(elapsed,3), preserved_refs=True,
                            rejected_four_bad_drafts=True))
    (out/"delivery-blind.jsonl").write_text("\n".join(json.dumps(r,ensure_ascii=False)
                    for r in sorted(blind,key=lambda row:row["id"]))+"\n",encoding="utf8")
    for file, data in (("delivery-key",key),("delivery-metrics",metrics)):
        (out/(file+".json")).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")


if __name__ == "__main__":
    main(*(Path(s).resolve() for s in sys.argv[1:]))
