"""Read-only usage signals from committed project query receipts."""
import argparse
import json
from pathlib import Path
import re


def later_cited(searches, result):
    """Return pinned sources first retrieved by the agent, then cited in the delivered answer."""
    initial = set()
    later = {}
    for event in searches:
        for key, row in event["records"].items():
            ref = row.get("ref", "")
            if event["origin"] == "agent":
                later.setdefault(key,set()).add(ref)
            else:
                initial.add(ref)
    refs = set()
    for key in result.get("evidence",[]):
        ref = result.get("refs",{}).get(key,"")
        if (re.fullmatch(r"(?:code|manual|svd):sha256:[0-9a-f]{64}#.+",ref)
                and ref not in initial and later.get(key)=={ref}):
            refs.add(ref)
    return sorted(refs)


def read_receipt(folder):
    answer = json.loads((folder/"result.json").read_text(encoding="utf8"))
    log = folder/"search.jsonl"
    searches = [json.loads(s) for s in log.read_text(encoding="utf8").splitlines() if s] if log.exists() else []
    return dict(later_cited=later_cited(searches,answer))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query_folder",type=Path)
    print(json.dumps(read_receipt(parser.parse_args().query_folder),ensure_ascii=False))
