"""Offline receipt log for an experiment. No production database or live policy hook."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3

from feedback_discovery import digest


class EvidenceLog:
    """One immutable observation per source version and objective within a trial."""

    def __init__(self,path):
        self.path=Path(path)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS observation (
                id INTEGER PRIMARY KEY, action TEXT NOT NULL, scope TEXT NOT NULL,
                body TEXT NOT NULL, UNIQUE(action,scope))""")

    def record(self,action,scope,body):
        if not action or not scope or not isinstance(body,dict) or not body.get("status"):
            raise ValueError("Incomplete observation")
        content=json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
        with closing(sqlite3.connect(self.path,timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior=db.execute("SELECT body FROM observation WHERE action=? AND scope=?",(action,scope)).fetchone()
            if prior is not None:
                if prior[0]!=content:
                    raise ValueError("Same observation has conflicting content")
                return False
            db.execute("INSERT INTO observation(action,scope,body) VALUES(?,?,?)",(action,scope,content))
            return True

    def history(self):
        with closing(sqlite3.connect(self.path)) as db:
            return [dict(action=a,scope=s,record=json.loads(x)) for a,s,x in
                    db.execute("SELECT action,scope,body FROM observation ORDER BY id")]

    def state(self):
        state={}
        for row in self.history():
            record=row["record"]
            e=state.setdefault(row["action"],dict(events=[],enabled=False))
            if record["status"]=="reproduced":
                if not e["events"]:
                    e["enabled"]=True
                e["events"].append(row["scope"])
            else:
                e.setdefault("observations",{})[row["scope"]]=record["status"]
                if record["status"]=="suspend":
                    e["enabled"]=False
        return state


def attribute(comparison,objective_dependencies,changes,before,after):
    """A changed bundle is one treatment. Never credit individual members of a mixed bundle."""
    if not objective_dependencies or len(objective_dependencies)!=len(comparison["counts"]):
        raise ValueError("Missing objective mapping")
    if len(before)!=len(after) or len(before)<2:
        raise ValueError("Missing repeat")
    same=before+after
    if len({x["id"] for x in same})!=len(same) or len({x["shelf"] for x in same})!=2:
        raise ValueError("Shared or unpaired observations")
    if any(len({x["shelf"] for x in side})!=1 for side in (before,after)):
        raise ValueError("Within-group drift")
    if any(len(x["checked"])!=len(objective_dependencies) for x in same):
        raise ValueError("Objective width changed")
    attached=set(changes)
    supported=[]
    for i in comparison["repeated_gain"]:
        needed=set(objective_dependencies[i-1])
        if (needed and needed==attached and
            all(needed<=set(r["cited_dependencies"]) and r["checked"][i-1] for r in after) and
            all(not r["checked"][i-1] and not needed.intersection(r["visible_dependencies"]) for r in before)):
            supported.append(i)
    risk=comparison["risk"]
    # A hard error or regression suspends this bundle in the sandbox. It does not prove
    # which definition caused the failure. A warning never cancels a factual gain.
    if risk["hard"] or comparison["lost"]:
        status="suspend"
    elif comparison["decision"]=="candidate" and supported:
        status="retain"
    elif comparison["decision"]=="no_gain":
        status="neutral"
    else:
        status="hold"
    return dict(status=status,verified_points=supported,additional_risk=risk,loss=comparison["lost"],
                context_digest=digest(sorted(attached)),published=False)
