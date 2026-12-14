"""Offline quality gates for truth shift trials. Does not start a database or an agent."""
import unittest,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent/"auto_intake_trial"))
from truth_shift_audit import score_pair,select
from truth_shift_followup import learn
from truth_shift_plan import train,choose
from truth_shift_run import verify,page,manual_card

def rows(b="W",a="C",source="f"):
    return [dict(tag=i,thread=i,manual=bool(i//2),payload={source:"hash"},manual_seen=i>=2,manual_cited=i>=2,
            code_cited=True,labels=[b if i<2 else a,"C"],unverified_wrong=[],extras=[]) for i in range(4)]
def sample(rs):
    return dict(rows=rs,pair=score_pair(rs),gate=dict(adaptive=True,old=False,matched=["TEST"]))
OLD=dict(learned=["TEST"])

class Truth(unittest.TestCase):
    def test_actual_repair(self):
        g=sample(rows())
        self.assertEqual(g["pair"]["repairs"],[1])
        self.assertEqual(select({"q":g})["choice"],"adaptive")
    def test_unknown_does_not_inflate_repair(self):
        g=sample(rows("U"))
        self.assertEqual(g["pair"]["filled"],[1])
        self.assertEqual(g["pair"]["repairs"],[])
        self.assertEqual(select({"q":g})["choice"],"old")
    def test_correct_before(self):
        g=sample(rows("C"))
        self.assertEqual(g["pair"]["retained"],[1,2])
        self.assertEqual(g["pair"]["repairs"],[])
    def test_harm(self):
        a=sample(rows("C","W"))
        self.assertEqual(a["pair"]["reversals"],[1])
        self.assertEqual(select({"gain":sample(rows()),"risk":a})["choice"],"old")
    def test_wrong_to_unknown(self):
        self.assertFalse(score_pair(rows("W","U"))["repairs"])
    def test_independent(self):
        r=rows()
        r[-1]["thread"]=r[0]["thread"]
        with self.assertRaises(AssertionError):
            score_pair(r)
    def test_uncited_not_accepted(self):
        for field in ("manual_seen","manual_cited","code_cited"):
            r=rows()
            r[-1][field]=False
            self.assertFalse(score_pair(r)["repairs"])
    def test_confounds(self):
        for field,value in (("extras",["contradiction"]),("unverified_wrong",["first"]),("payload",{"f":"moved"})):
            r=rows()
            r[2][field]=value
            self.assertFalse(score_pair(r)["repairs"])
    def test_noisy_pair(self):
        r=rows()
        r[0]["labels"][0]="U"
        self.assertFalse(score_pair(r)["repairs"])
    def test_repeat_and_scope(self):
        a=sample(rows("U"))
        b=sample(rows("U",source="z"))
        self.assertFalse(learn({"a":a,"again":a},OLD)["learned"])
        out=learn({"a":a,"b":b},OLD)
        self.assertEqual(out["learned"],["TEST"])
        self.assertEqual(out["technical_repairs"],0)
        self.assertFalse(out["production"])
        self.assertFalse(learn({"a":a,"b":b,"c":sample(rows("C","W"))},OLD)["learned"])
    def test_cold_start(self):
        self.assertFalse(train(dict(cases={}),dict(tasks={}))["learned"])
        self.assertFalse(choose(dict(learned=[]),[])["adaptive"])
    def test_version_and_owner(self):
        p,_=verify()
        c,pins=page(p,"edge")
        node=p["cases"]["nand"]["node"]
        self.assertIsNotNone(manual_card(c,node,pins))
        self.assertIsNone(manual_card(c,node,{k:"0"*64 for k in pins}))
        self.assertIsNone(manual_card(c,"another.node",pins))
        c["verification"]["segments"]=c["verification"]["segments"][:-1]
        self.assertIsNone(manual_card(c,node,pins))
if __name__=="__main__":
    unittest.main()
