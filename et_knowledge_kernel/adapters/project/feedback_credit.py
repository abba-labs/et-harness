"""Offline measurements only. Neither risk flags nor evidence utility publish a policy."""
from copy import deepcopy


def remember(state, *, event, verified, failures):
    """Only an independently reproduced failure can activate a trial action."""
    out=deepcopy(state)
    if failures and len(verified)==1:
        identity,=verified.values()
        out.setdefault(identity,dict(events=[],enabled=True))
        if event not in out[identity]["events"]:
            out[identity]["events"].append(event)
    return out


def choose(state,options):
    return {k for k,v in options.items() if state.get(v,{}).get("enabled") is True}


def measure(before,after,*,added,authenticated,delivered,relevant,confounds=()):
    """Track evidence, improvement and risk independently. A single positive cannot cancel a loss."""
    if len(before)!=len(after) or len(before)<2:
        raise ValueError("Require independent paired repeats")
    rows=before+after
    if len({r["id"] for r in rows})!=len(rows) or not all(r["id"] for r in rows):
        raise ValueError("Repeated reader")
    if len({len(r["checked"]) for r in rows})!=1 or not rows[0]["checked"]:
        raise ValueError("Mismatched objectives")
    if any(type(x) is not bool for r in rows for x in r["checked"]):
        raise ValueError("Unknown correctness")
    changes=list(zip(*(list(map(sum,zip(*(r["checked"] for r in g)))) for g in (before,after))))
    n=len(before)
    gained=[i for i,(x,y) in enumerate(changes,1) if not x and y==n]
    lost=[i for i,(x,y) in enumerate(changes,1) if x>y]
    mixed=[i for i,(x,y) in enumerate(changes,1) if x<y and i not in gained]
    risk={k:sum(bool(r[k]) for r in after) for k in ("hard","unsupported")}
    evidence="unchanged" if not added else ("unverified" if not authenticated else
              "unrelated" if not relevant else "undelivered" if not delivered else "delivered")
    if lost or risk["hard"] or evidence in ("unverified","unrelated"):
        disposition="reject"
    elif risk["unsupported"] or confounds or mixed or evidence!="delivered":
        disposition="hold"
    else:
        disposition="candidate" if gained else "no_gain"
    return dict(evidence=evidence,counts=changes,repeated_gain=gained,lost=lost,mixed=mixed,
                risk=risk,confounds=list(confounds),decision=disposition,automatic_release=False)
