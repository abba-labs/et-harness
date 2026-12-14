"""Offline regression. Never use reader self-scores or refresh archived grades."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent/"auto_intake_trial"))
from cycle_author import ROOT,read_json,digest
from feedback_credit import measure,remember,choose
from feedback_ledger import EvidenceLog,attribute
from tempfile import TemporaryDirectory


def value(before,after,**extra):
    return measure(before,after,**dict(dict(added=True,authenticated=True,delivered=True,relevant=True),**extra))


def row(k,marks,hard=(),unsupported=()):
    return dict(id=k,checked=list(marks),hard=hard,unsupported=unsupported)


def replay():
    base=ROOT/"docs/evidence"
    result={}
    case=read_json(base/"demand-recovery/results.json")["cases"]["dcmi"]
    obs=case["readers"]
    event=case["comparison"]
    extra=case["signal"]["refs"]
    wanted=read_json(base/"demand-recovery/protocol.json")["cases"]["dcmi"]["points"]
    old,new=(case["arms"][k]["stock"] for k in ("baseline","repair"))
    good=[r for r in obs if r["arm"]=="repair"]
    result["dcmi"]=value([r for r in obs if r["arm"]=="baseline"],good,
        added=bool(extra),authenticated=old.items()<=new.items() and all(new.get(p["ref"])==p["body_hash"] for p in wanted),
        delivered=all(all(r["exact_evidence"]) for r in good),relevant=set(extra)=={p["ref"] for p in wanted},
        confounds=event["delivery"]["issues"])
    pga=read_json(base/"pga-execution/results.json")
    assert pga["proof"]["requires_return"] and pga["proof"]["flow"]=="idle_loop"
    for key,p in pga["results"].items():
        evidence=p["readers"]
        rows=[row(r["reader"],[r["used"] and r["claim"]["flow"]==pga["proof"]["flow"]]) for r in evidence]
        result["pga_"+key]=value(rows[:2],rows[2:],delivered=all(r["used"] for r in evidence[2:]),confounds=p["decision"]["issues"])
    arms=read_json(base/"feedback-discovery/results.json")["readers"]["arms"]
    old,new=([row(x["id"],x["marks"],x["hard"],x["unsupported"]) for x in arms[k]] for k in ("original","candidate"))
    result["clock"]=value(old,new,delivered=all(x["target_used"] for x in arms["candidate"]))
    return result


class Historical(unittest.TestCase):
    def test_archive(self):
        r=replay()
        self.assertEqual((r["dcmi"]["evidence"],r["dcmi"]["repeated_gain"],r["dcmi"]["risk"]["unsupported"],r["dcmi"]["decision"]),
                         ("delivered",[1,2,3,4],1,"hold"))
        self.assertEqual(r["pga_entry"]["decision"],"candidate")
        self.assertEqual(r["pga_main_control"]["decision"],"no_gain")
        self.assertEqual(r["pga_main_history"]["decision"],"hold")
        self.assertEqual(r["clock"]["repeated_gain"],[1,2,3])

    def setUp(self):
        self.old=[row(k,[False,True]) for k in ("oa","ob")]
        self.new=[row(k,[True,True]) for k in ("na","nb")]

    def test_weak_or_failed_evidence(self):
        for k in ("authenticated","relevant","added","delivered"):
            self.assertNotEqual("candidate",value(self.old,self.new,**{k:False})["decision"])
    def test_risk_does_not_erase_gain(self):
        self.new[0]["unsupported"]=["extra"]
        x=value(self.old,self.new)
        self.assertEqual(x["decision"],"hold")
        self.assertEqual(x["repeated_gain"],[1])
        self.assertFalse(x["automatic_release"])
    def test_no_tradeoff(self):
        self.new[0]["checked"][1]=False
        x=value(self.old,self.new)
        self.assertEqual((x["lost"],x["decision"]),([2],"reject"))
    def test_hard(self):
        self.new[1]["hard"]=["bad"]
        self.assertEqual(value(self.old,self.new)["decision"],"reject")
    def test_reader_reuse(self):
        with self.assertRaises(ValueError):value(self.old,self.old)
    def test_incomplete(self):
        with self.assertRaises(ValueError):value(self.old,self.new[:1])
    def test_unknown(self):
        self.new[0]["checked"][0]=None
        with self.assertRaises(ValueError):value(self.old,self.new)
    def test_partial(self):
        self.new[0]["checked"][0]=False
        self.assertEqual(value(self.old,self.new)["decision"],"hold")
    def test_memory_and_version(self):
        for failures,pins in ((0,{"X":"V"}),(1,{}),(1,{"X":"V","Y":"W"})):
            self.assertEqual(remember({},event="e",verified=pins,failures=failures),{})
        m=remember({},event="e",verified={"X":"V"},failures=1)
        self.assertEqual(m,remember(m,event="e",verified={"X":"V"},failures=1))
        self.assertEqual(choose(m,{"X":"W"}),set())
        self.assertEqual(choose(m,{"X":"V","Y":"W"}),{"X"})
        m["V"]["enabled"]=False
        self.assertFalse(choose(m,{"X":"V"}))


class Ledger(unittest.TestCase):
    def test_restart_and_duplicate(self):
        with TemporaryDirectory(dir=ROOT/".local") as d:
            path=Path(d)/"test.sqlite"
            log=EvidenceLog(path)
            initial=dict(status="reproduced")
            self.assertTrue(log.record("key","evt",initial))
            self.assertEqual(EvidenceLog(path).state(),remember({},event="evt",verified={"item":"key"},failures=1))
            self.assertFalse(EvidenceLog(path).record("key","evt",initial))
            self.assertEqual(len(log.history()),1)
            with self.assertRaises(ValueError):
                log.record("key","evt",dict(status="suspend"))
            self.assertTrue(log.state()["key"]["enabled"])
            self.assertTrue(log.record("key","evt2",dict(status="suspend")))
            self.assertFalse(EvidenceLog(path).record("key","evt",initial))
            self.assertFalse(log.state()["key"]["enabled"])

    def test_attribution(self):
        before=[dict(row(k,[False]),shelf="before",visible_dependencies=[]) for k in ("B1","B2")]
        after=[dict(row(k,[True]),shelf="after",cited_dependencies=["x"]) for k in ("A1","A2")]
        result=value(before,after)
        def check(required,changes):
            return attribute(result,[required],changes,before,after)["status"]
        self.assertEqual(check(["x"],["x"]),"retain")
        self.assertEqual(check(["x"],["x","y"]),"hold")
        self.assertEqual(check(["y"],["y"]),"hold")
        after[0]["cited_dependencies"]=[]
        self.assertEqual(check(["x"],["x"]),"hold")
        after[0]["shelf"]="before"
        with self.assertRaises(ValueError):
            check(["x"],["x"])


if __name__=="__main__":
    unittest.main()
