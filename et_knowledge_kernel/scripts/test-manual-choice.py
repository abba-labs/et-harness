"""Offline experiment invariants. No model, database or external file is modified."""
from pathlib import Path
import sys,unittest
sys.path.insert(0,str(Path(__file__).parent/"auto_intake_trial"))
from manual_choice_policy import touch, learn, choose
from manual_choice_select import paired,select
from manual_choice_run import excerpt, verify, DATA
from manual_choice_plan import PROOF, read_json
from manual_handoff import manual_card

def samples():
    return [dict(id=str(i),manual=i>=2,checked=[True,True,i>=2,i>=2],status="answered",
                 hard=[],unsupported=[],manual_seen=i>=2,manual_cited=i>=2,manual_bytes=610 if i>=2 else 0,
                 tools=1,search_ms=4,ms=250,tokens=450) for i in range(4)]

class Guards(unittest.TestCase):
    def test_two_required(self):
        rows=samples()
        self.assertEqual(paired(rows)["feedback"],"retain")
        rows[2]["manual_cited"]=False
        self.assertEqual(paired(rows)["feedback"],"unproven")
    def test_safety_before_points(self):
        for k in ["hard","unsupported"]:
            rows=samples()
            rows[2][k]=["unverified extra"]
            self.assertEqual(paired(rows)["feedback"],"avoid")
    def test_lost_supported_fact(self):
        rows=samples()
        rows[2]["checked"][0]=False
        self.assertEqual(paired(rows)["feedback"],"avoid")
    def test_no_gain(self):
        rows=samples()
        for r in rows:
            r["checked"]=[True]*4
        self.assertEqual(paired(rows)["feedback"],"unproven")
    def test_independence(self):
        rows=samples()
        rows[2]["id"]=rows[0]["id"]
        with self.assertRaises(AssertionError):
            paired(rows)
    def test_unstable_trigger(self):
        rows=samples()
        gate=dict(none=False,always=True,register=True,history=True,question=True)
        record=dict(test=dict(readers=rows,paired=paired(rows),gate=gate))
        variants=[dict(key="test",gate=dict(gate,history=False,question=False))]
        vote=select(["test"],record,variants)
        self.assertTrue(vote["options"]["history"]["blocked"])
        self.assertNotIn(vote["preferred"],("history","question","none"))
        self.assertFalse(vote["production"])
    def test_ro_store(self):
        self.assertFalse(touch([{"quote":"#define TEST() (DEV->PR == 1)"}]))
        self.assertFalse(touch([{"quote":"#define TEST(x) (DEV->PR |= (x))"}]))
        self.assertTrue(touch([{"quote":"#define TEST(x) (DEV->PR = (x))"}]))
        self.assertTrue(touch([{"quote":"#define TEST(x) (*(__IO uint8_t *) REGISTER_ADDR = (x))"}]))
    def test_no_training_no_trigger(self):
        self.assertFalse(choose({"experiences":[]},"read", [{"quote":"DEV->SR = 3U;"}])["history"])
    def test_archived_positive(self):
        self.assertEqual(learn(),verify()[1]["training"])
    def test_wrong_source_closed(self):
        _,pre,_=verify()
        node="stm32f4.rcc"
        c,pins=excerpt(DATA,node,pre["book"])
        self.assertTrue(manual_card(c,node,pins))
        c["version_conflict"]=True
        self.assertIsNone(manual_card(c,node,pins))
        with self.assertRaises(AssertionError):
            excerpt(DATA,node,dict(pre["book"],sha256="0"*64))
if __name__=="__main__":
    unittest.main()
