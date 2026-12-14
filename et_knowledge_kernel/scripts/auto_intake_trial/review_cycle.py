"""Verify read-only rollback of a failed shadow variant. No production hook."""
from pathlib import Path
from tempfile import TemporaryDirectory
from holdout_cycle import ROOT,AREA,read_json,sha,save,digest,select
from feedback_ledger import EvidenceLog
from feedback_credit import choose

OUT=ROOT/"docs/evidence/feedback-cycle-suspension.json"


def exercise():
    previous=read_json(ROOT/"docs/evidence/feedback-cycle/results.json")
    tested=read_json(ROOT/"docs/evidence/feedback-cycle-holdout/results.json")
    sealed=read_json(AREA/"plan.json")["cases"]["pwr"]
    choice=select(previous)["selected"]
    assert choice==tested["choice"]["selected"]
    summary=tested["study"]["choices"][choice]
    current=summary["attribution"]
    controller=digest([choice,tested["choice"]["selector"],tested["choice"]["history"]])
    scope=digest([sealed["node"],sealed["sha"],sealed["question"],sealed["points"]])
    old=previous["sequential"]["receipts"]
    assert all(x["action"]!=controller for x in old)
    with TemporaryDirectory(dir=ROOT/".local") as tmp:
        path=Path(tmp)/"study.sqlite"
        db=EvidenceLog(path)
        for event in old:
            assert db.record(event["action"],event["scope"],event["record"])
        prior=db.state()
        assert db.record(controller,tested["choice"]["history"],dict(status="reproduced",proposal=choice))
        trial_options={choice:controller}
        assert choose(db.state(),trial_options)=={choice}
        assert db.record(controller,scope,current)
        reopened=EvidenceLog(path)
        assert not reopened.record(controller,scope,current)
        remaining=choose(reopened.state(),trial_options)
        protected=all(reopened.state()[k]==v for k,v in prior.items())
        assert current["status"]=="suspend" and not remaining and protected
        baseline=read_json(AREA/"authors/pwr/shelf.json")
        assignment=read_json(AREA/"readers/assignment.json")["cases"]["pwr"]["jobs"]
        fallback=next(iter(remaining),"unchanged")
        observed={item["shelf"] for item in assignment.values() if fallback in item["arms"]}
        assert observed=={digest(baseline)}
        return dict(selected=choice,repeated_gain=summary["repeated_gain"],risk=summary["risk"],
                    result=current["status"],after_restart=fallback,snapshot=observed.pop(),
                    prior_unchanged=protected,events=reopened.history(),automatic_release=False)


if __name__=="__main__":
    import sys
    assert not sys.flags.optimize
    event=exercise()
    if sys.argv[1:]==["--save"]:
        assert not OUT.exists()
        save(OUT,event)
    else:
        assert read_json(OUT)==event
    print(event["selected"],event["result"],event["after_restart"],event["prior_unchanged"])
