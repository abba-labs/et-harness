"""Offline, scoped feedback signals. No production hooks, policy updates or model calls."""
from feedback_discovery import digest, inventory, lines, query, read


def require(ok, message):
    if not ok:
        raise ValueError(message)


def observe(folder):
    cfg = read(folder/"query-config.json")
    row, reason = query(folder, cfg)
    require(row, reason)
    cards = inventory(lines(folder/"kernel.jsonl"),row["node"])
    stock = {}
    for card in cards.values():
        ref = card["source_ref"]
        proof = card["verification"]
        quote = card["proposal"]["quote"]
        require(ref not in stock and card["knowledge_state"]=="reviewed" and quote, "unverified or duplicate")
        if card.get("verification_scope")=="versioned_code":
            sha, _, loc = ref.partition("#")
            identity, _, symbol = loc.rpartition("/")
            pin = cfg["code_pins"].get(identity)
            require(pin and sha=="code:sha256:"+pin and proof["sha256"]==pin and
                    proof["source_ref"]==ref and proof["symbol"]==symbol and
                    identity.split("/")[0]==row["node"], "unbound code")
        else:
            require(card.get("verification_scope")=="versioned_manual" and
                    any(pin in ref for pin in cfg.get("manual_pins",{}).values()), "unbound source")
        stock[ref] = dict(quote=quote, deps=digest(card.get("macro_definitions",[])),
                          version=card["version"], verification=digest(proof))
    context = read(folder/"context.json")
    first = context["records"]
    logs = list(lines(folder/"search.jsonl"))
    if context.get("records_selected_by") is None:
        require(not first and logs and all(e["origin"]=="agent" for e in logs),"unexpected initial records")
    else:
        require(logs and logs[0]["records"]==first, "prefetch mismatch")
    delivered = {}
    for event in logs:
        for key,rec in event["records"].items():
            ref = rec["ref"]
            require(key in cards and cards[key]["source_ref"]==ref and
                    "".join(stock[ref]["quote"].split()) in "".join(rec["text"].split()), "source delivery mismatch")
            delivered[ref] = rec["text"]
    answer = read(folder/"result.json")
    require(row["used"]==set(answer["refs"].values()), "unconfirmed citation")
    return dict(task=row["task"], edition=row["edition"], reader=row["reader"], stock=stock,
                policy=cfg.get("trial_retrieval_policy") or {}, first=sorted(v["ref"] for v in first.values()),
                answer=answer["answer"], used=sorted(row["used"]), delivered=sorted(delivered))


def pair(before,after):
    """Return treatment set and possible delivery confounds. Never pair on task title alone."""
    rows = before+after
    require(len(before)==len(after) and len(before)>=2,"not enough matched readers")
    require(len({x["reader"] for x in rows})==len(rows) and all(x["reader"] for x in rows),"reused session")
    require(len({(x["task"],x["edition"]) for x in rows})==1,"changed edition or task")
    for arm in (before,after):
        require(all(x["stock"]==arm[0]["stock"] for x in arm),"stock drift within arm")
    old,new = before[0]["stock"],after[0]["stock"]
    require(old.keys()<=new.keys() and all(new[k]==v for k,v in old.items()),"prior stock changed")
    added = sorted(new.keys()-old.keys())
    require(added,"no treatment")
    issues = []
    if len({digest(r["policy"]) for r in rows})>1:
        issues.append("policy_changed")
    if any(set(r["first"])!=set(r["stock"]) for r in rows):
        issues.append("partial_first_page")
    common = set.intersection(*(set(r["first"]) for r in before))
    if any(common-set(r["first"]) for r in after):
        issues.append("displaced")
    return dict(added=added, issues=issues)


def verify_goal(goal, stock):
    """A proposed check must point to an actual, nonempty source line."""
    ref = goal["ref"]
    require(ref in stock and goal["claim"].strip(), "unknown target")
    src = stock[ref]["quote"].splitlines()
    at = goal["line"]
    require(type(at) is int and 1<=at<=len(src) and len(src[at-1].strip())>=4,"invalid source line")
    for dep in goal.get("requires",()):
        require(dep in stock and stock[dep]["quote"].strip(),"missing companion source")
    return src[at-1].strip()


def classify(reader, goal, mark):
    """Separate stating a claim from backing it with the reference being evaluated."""
    label = mark["label"]
    require(label in ("stated","missing","opposite","unclear"),"unrecognized label")
    if label in ("missing","unclear"):
        return label
    excerpts = mark.get("excerpts",[mark.get("excerpt","")])
    if not excerpts or not all(s.strip() and s in reader["answer"] for s in excerpts):
        return "unclear"
    if label=="opposite":
        return label
    support = {goal["ref"], *goal.get("requires",())}
    if not support <= set(reader["used"]) or not support <= set(reader["delivered"]):
        return "stated_elsewhere"
    verify_goal(goal,reader["stock"])
    return "linked"


def outcome(old, new, issues=()):
    """No compensation for wrong answers. Ambiguous, confounded or mixed results stay pending."""
    require(len(old)==len(new) and len(old)>=2,"unpaired observations")
    names={"missing","opposite","unclear","stated_elsewhere","linked"}
    require(set(old+new)<=names,"bad observation")
    if "opposite" in new:
        return "risk"
    if "unclear" in old+new:
        return "uncertain"
    if all(x=="missing" for x in new):
        return "no_gain"
    if set(new)=={"linked"}:
        if set(old)<={"opposite","missing"}:
            return "mixed_delivery" if issues else "gain_signal"
        if set(old)<={"linked","stated_elsewhere"}:
            return "already_stated"
    return "uncertain"


def assess(before, after, goals, grades):
    trial = pair(before,after)
    rows = before+after
    require(all(g["ref"] in trial["added"] for g in goals),"unrelated target")
    require(len(grades)==len(rows) and all(len(m)==len(goals) for m in grades),"missing grade")
    findings = []
    for i,goal in enumerate(goals):
        anchor = verify_goal(goal,after[0]["stock"])
        states = [classify(r,goal,m[i]) for r,m in zip(rows,grades)]
        status = outcome(states[:len(before)],states[len(before):],trial["issues"])
        findings.append(dict(**goal,anchor=anchor,states=states,outcome=status))
    status = {x["outcome"] for x in findings}
    verdict = ("risk" if "risk" in status else "hold" if "uncertain" in status or not findings else
               "mixed_delivery" if "mixed_delivery" in status else "gain_signal" if "gain_signal" in status
               else "no_gain")
    return dict(**trial,findings=findings,verdict=verdict,automatic_release=False)


def feedback(result, *, objective_id=None):
    """Summarize only the specified objective. A generated question is not a reward."""
    state=result["verdict"]
    # An unchanged disagreement can stem from a bad test. A formerly answered
    # point disappearing is never evidence of a harmless tie.
    findings=result["findings"]
    split=lambda f: len(f["states"])//2
    if any(set(f["states"][:split(f)]) & {"stated_elsewhere","linked"} and
           set(f["states"][split(f):]) & {"missing","opposite"} for f in findings):
        state="possible_regression"
    if not objective_id:
        return dict(status="diagnostic_only",observation=state,paired_score=None)
    score=None
    if not result["issues"]:
        if state=="gain_signal":
            score=1
        elif state=="no_gain":
            score=0
    return dict(status="measured" if score is not None else "hold",observation=state,
                objective_id=objective_id,paired_score=score)
