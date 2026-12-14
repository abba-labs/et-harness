"""Offline, low-cost risk retrieval. No rules or prompts are installed by this module."""
import re
from pathlib import Path
from natural_transfer_plan import ROOT, read_json, sha

def letters(text):
    return set(re.findall(r"[\u4e00-\u9fff]",text))

def writes(rows):
    # Only count direct stores, not comparisons or read-modify-write.
    return {"_".join(pair) for row in rows for pair in
            re.findall(r"\b([A-Za-z_]\w*)\s*->\s*([A-Za-z_]\w*)\s*=(?!=)",row["quote"])}

def touch(rows):
    return bool(writes(rows)) or any("__IO" in r["quote"] and re.search(r"(?<![=<>!])=(?!=)",r["quote"])
                                     for r in rows)

def learn():
    positives=[]
    neutral=[]
    pins={}
    for folder in ["feedback-cycle","feedback-cycle-holdout"]:
        base=ROOT/"docs/evidence"/folder
        for f in [base/"catalog.json",base/"results.json"]:
            label=f.relative_to(ROOT).as_posix()
            pins[label]=sha(f)
            assert pins[label]==read_json(base/"checksums.json")[label]
        results=read_json(base/"results.json")
        macros=read_json(base/"catalog.json")["definitions"]
        for task in (results.get("cases") or {"last":results["study"]}).values():
            pair=[b for b in task["readers"] if "all_called" in b["arms"]]
            assert len({b["id"] for b in pair})==len(pair)==2
            if not any(b["hard"] or b["unsupported"] for b in pair):
                neutral.append(letters(task["question"]))
                continue
            if not all(b["hard"] and b["unsupported"] for b in pair):
                continue
            warnings=[" ".join(b["unsupported"]+b["hard"]) for b in pair]
            common=set.intersection(*(set(b["cited_dependencies"]) for b in pair))
            repeated=writes([macros[k] for k in common])
            repeated={reg for reg in repeated if all(re.search(r"\b"+re.escape(reg.split("_")[-1])+r"\b",t) for t in warnings)}
            # Derive intent cues from the overlap with two earlier failures. No vocabulary list.
            if repeated:
                chars=set.intersection(letters(task["question"]),*map(letters,warnings))
                positives.append((repeated,chars))
    experience=[]
    for regs,chars in positives:
        chars={c for c in chars if sum(c in n for n in neutral)<len(neutral)/2}
        bound=max([len(chars & n) for n in neutral]+[0])
        if len(chars)>bound:
            experience.append(dict(fields=sorted(regs),features=sorted(chars),above=bound))
    return dict(inputs=pins,negative_tasks=len(neutral),experiences=experience)

def choose(history,question,definitions):
    risk=False
    similar=False
    register=touch(definitions)
    for exp in history["experiences"]:
        matched=len(letters(question) & set(exp["features"]))>exp["above"]
        similar |= matched
        # A witnessed write matters only with evidence that the question asks about its effects.
        risk |= matched and register
    return dict(none=False,always=True,register=register,history=risk,question=similar)
