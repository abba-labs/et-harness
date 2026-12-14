"""Opt-in offline evidence memory. No agent instructions, guesses about versions, or saved answers."""
from hashlib import sha256
import json

def identity(data):
    return sha256(json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()

def scope_id(scope):
    required={"source","build","catalog","invocation","survey","project"}
    if required!=scope.keys() or not all(isinstance(v,str) and v.strip() for v in scope.values()):
        return None
    return identity(scope)

def learn(scope,old,alternative,observed,version_index,*,limit=48,budget=4000):
    """Data are independently audited outcomes for a single workload. A new pack still needs a separate trial."""
    key=scope_id(scope)
    if not key or not observed or not old or not alternative:
        return None
    if any(r["scope"]!=key or not r["seen"] for r in [*old,*alternative]):
        return None
    if not any(not r["passed"] for r in old) or not all(r["passed"] for r in alternative):
        return None
    if len({r["id"] for r in alternative})<2 or len({r["id"] for r in old+alternative})!=len(old+alternative):
        return None
    # Retain source IDs, not the task solution. Never omit a dependency observed by the independent runner.
    common=set.intersection(*(set(r["sources"]) for r in alternative))
    delivered=set().union(*(r["sources"] for r in old+alternative))
    names=sorted(common|set(observed))
    if not set(names)<=delivered & version_index.keys() or len(names)>limit:
        return None
    if sum(len(version_index[n]["quote"]) for n in names)>budget:
        return None
    payload=dict(scope=key,links={k:identity(version_index[k]) for k in names},
                 origin=identity([old,alternative,sorted(observed)]))
    return payload

def retrieve(snapshot,expected,scope,version_index):
    """expected comes from the independently frozen manifest. A miss falls back to the unmodified reader."""
    if not expected or not snapshot or identity(snapshot)!=expected or snapshot.get("scope")!=scope_id(scope):
        return None
    links=snapshot["links"]
    if not links or any(k not in version_index or identity(version_index[k])!=v for k,v in links.items()):
        return None
    return sorted(links)

def assess(pairs):
    """Reject any regression. Preserve evidence without claiming a gain for a tie."""
    if not pairs or any(not x["qualified"] for x in pairs):return "inconclusive"
    if any(x["baseline"] and not x["candidate"] or x["incorrect"] for x in pairs):return "reject"
    if not all(x["candidate"] for x in pairs):return "inconclusive"
    return "improved" if any(not x["baseline"] for x in pairs) else "tie"
