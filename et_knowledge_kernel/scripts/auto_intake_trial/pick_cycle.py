"""Select a trial variant using only earlier paired results. Never set a production default."""


def select(report):
    # Reject any changed arm that loses support, adds a hard error, or lacks two clean repeats.
    # Score total checked points, then prefer a smaller supplement and a fixed policy on ties.
    ranked=[]
    scores={}
    for arm in ("unchanged","fixed_return","all_called","feedback"):
        ids=set()
        quality=0
        size=0
        reasons=[]
        gains=0
        wins=0
        changed=0
        for ip,data in report["cases"].items():
            base=[r for r in data["readers"] if "unchanged" in r["arms"]]
            rows=[r for r in data["readers"] if arm in r["arms"]]
            if len(rows)!=2 or len(base)!=2 or any(r["id"] in ids for r in rows) or len({r["id"] for r in rows})!=2:
                raise ValueError("Incomplete or reused observations")
            ids.update(r["id"] for r in rows)
            quality+=sum(sum(r["checked"]) for r in rows)
            size+=sum(r["macro_json_bytes"] for r in rows)
            if rows[0]["shelf"]==base[0]["shelf"]:
                continue
            changed+=1
            if len({r["id"] for r in rows+base})!=4:
                raise ValueError("Nonindependent treatment")
            if any(r["hard"] or r["unsupported"] for r in rows):
                reasons.append([ip,"risk"])
            if not all(r["cited_dependencies"] for r in rows):
                reasons.append([ip,"supplement_not_cited"])
            if {tuple(r["first"]) for r in rows} != {tuple(r["first"]) for r in base}:
                reasons.append([ip,"delivery_changed"])
            old,new=([sum(t) for t in zip(*(r["checked"] for r in group))] for group in (base,rows))
            if len(new)!=len(old) or any(y<x for x,y in zip(old,new)):
                reasons.append([ip,"regression"])
            reproduced=sum(x==0 and y==2 for x,y in zip(old,new))
            gains+=reproduced
            wins+=int(reproduced>0)
        if arm!="unchanged" and wins<2:
            reasons.append(["all","no_replicated_cross_task_gain"])
        scores[arm]=dict(points=quality,extra_payload_bytes=size,changed=changed,winning_tasks=wins,
                         repeated_points=gains,excluded=reasons)
        if not reasons:
            ranked.append((quality,-size,arm!="feedback",arm))
    return dict(selected=max(ranked)[-1],ranking=scores,production=False)
