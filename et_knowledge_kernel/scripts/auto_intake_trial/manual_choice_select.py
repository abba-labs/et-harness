"""Offline selection on paired outcomes and separate stability checks. Not a production route."""
from itertools import combinations
from statistics import mean, median

def complete(row):
    return all(row["checked"]) and not row["unsupported"] and not row["hard"] and row["status"]=="answered"

def outcomes(readers):
    return dict(answers=len(readers),supported=sum(sum(x['checked']) for x in readers),
                full=sum(complete(x) for x in readers),risk=sum(bool(x['hard'] or x['unsupported']) for x in readers),
                hard=sum(bool(x['hard']) for x in readers),manual_seen=sum(x["manual_seen"] for x in readers),
                manual_cited=sum(x["manual_cited"] for x in readers),bytes=sum(x["manual_bytes"] for x in readers),
                median_ms=median(x["ms"] for x in readers),search_ms=median(x['search_ms'] for x in readers),
                calls=sum(x["tools"] for x in readers),input_tokens=sum(x["tokens"] for x in readers))

def paired(rows):
    arms=[[x for x in rows if x["manual"]==toggle] for toggle in (False,True)]
    assert len(rows)==len({x['id'] for x in rows})==4 and all(len(arm)==2 for arm in arms)
    old,new=[outcomes(g) for g in arms]
    both=[list(map(sum,zip(*(x["checked"] for x in arm)))) for arm in arms]
    lost=[i+1 for i,(u,v) in enumerate(zip(*both)) if u>v]
    harmed=bool(lost or new["risk"]>old["risk"] or new["full"]<old["full"])
    gain=(not harmed and new["full"]==new["manual_cited"]==2 and not old["full"])
    return dict(code=old, manual=new, lost=lost, feedback="avoid" if harmed else ("retain" if gain else "unproven"))

def score(keys,bykey,chosen):
    return outcomes([r for key in keys for r in bykey[key]["readers"] if r["manual"]==(key in chosen)])

def select(keys,bykey,variants):
    """Ground decisions in witnessed task-specific utility. Never promote an unstable text trigger."""
    choices={}
    ranking=[]
    for arm in ("none","always","register","history","question"):
        chosen=[key for key in keys if bykey[key]["gate"][arm]]
        result=score(keys,bykey,chosen)
        flags=[]
        for key in keys:
            vote=bykey[key]["paired"]["feedback"]
            predictions=[x["gate"][arm] for x in variants if x["key"]==key]+[key in chosen]
            if vote=="avoid" and any(predictions): flags.append([key,"exposed_to_harm"])
            if vote=="retain" and not all(predictions): flags.append([key,"missed_repeatable_benefit"])
        choices[arm]=dict(give=chosen,outcome=result,blocked=flags)
        if not flags:
            ranking.append((result["full"],-result["risk"],result["supported"],-result["bytes"],-len(chosen),
                            arm in ("register","always","none"),arm))
    n=len(choices["history"]["give"])
    matched=[score(keys,bykey,s) for s in combinations(keys,n)]
    return dict(options=choices,preferred=max(ranking)[-1] if ranking else "hold",
                same_count=dict(k=n,subsets=len(matched),mean_full=mean(s["full"] for s in matched),
                                best_full=max(s["full"] for s in matched),mean_bytes=mean(s["bytes"] for s in matched)),
                production=False)
