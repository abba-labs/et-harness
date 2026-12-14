"""Offline checks using the pinned study. No models, WSL or database needed."""
from copy import deepcopy
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent/"auto_intake_trial"))
from pga_execution_evidence import DOC, TRACE, read, witness, mark
from pga_execution_host import decode


class ExecutionFeedback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report=read(DOC/"results.json")
        cls.plan=cls.report["evidence"]
        cls.trace=read(DOC/TRACE)
        cls.proof=witness(cls.trace,cls.plan)

    def test_preserved_and_recovered(self):
        results=self.report["results"]
        self.assertEqual(results["entry"]["original"]["states"],["missing","missing","missing","linked"])
        self.assertEqual(results["entry"]["decision"]["states"],["missing","missing","linked","linked"])
        self.assertEqual([results[k]["decision"]["feedback"]["paired_score"]
                          for k in ("entry","main_control","main_history")],[1,0,None])
        self.assertIn("displaced",results["main_history"]["decision"]["issues"])
        self.assertFalse(self.report["automatic_release"])

    def test_same_citation_different_claims(self):
        for key,item in self.report["controls"].items():
            with self.subTest(case=key):
                result=mark(item["text"],item["claim"],self.proof)
                self.assertEqual(result["label"],item["mark"])
                self.assertEqual(result["label"]=="stated",key=="correct")
                self.assertEqual(item["synthetic_pair_score"]==1,key=="correct")

    def test_oracle_matters(self):
        item=self.report["controls"]["correct"]
        self.assertEqual(mark(item["text"],item["claim"],None)["label"],"unclear")
        changed=dict(self.proof,flow="returns")
        self.assertEqual(mark(item["text"],item["claim"],changed)["label"],"opposite")
        self.assertEqual(self.report["return_copy_check"],["opposite"]*2)

    def test_no_cross_answer_or_board_promotion(self):
        item=self.report["controls"]["correct"]
        self.assertEqual(mark("unrelated",item["claim"],self.proof)["label"],"unclear")
        missing=dict(item["claim"],board_excerpt="")
        self.assertEqual(mark(item["text"],missing,self.proof)["label"],"unclear")
        self.assertFalse(self.proof["hardware"])

    def test_mismatched_sources(self):
        for field in ("pin","body"):
            plan=deepcopy(self.plan)
            plan["source"][field]+="a"
            with self.assertRaises(ValueError):
                witness(self.trace,plan)

    def test_partial_or_wrong_trace_is_not_rewarded(self):
        for field,wrong in (("raw",""),("observed","returns"),("returned",[])):
            trace=deepcopy(self.trace)
            trace["builds"][0]["runs"][0][field]=wrong
            with self.assertRaises(ValueError):
                witness(trace,self.plan)
        with self.assertRaises(ValueError):
            witness(dict(self.trace,builds=self.trace["builds"][:-1]),self.plan)

    def test_repeated_pc_alone_is_not_a_loop(self):
        raw=b"".join(struct.pack("<QQ",kind,k) for k in range(3) for kind in (1,2))
        raw+=struct.pack("<QQ",3,0x40)*6
        for asm in ("40: add $1,%eax","40: jmp 41","40: jne 40"):
            self.assertEqual(decode(raw,asm,[(64,4,"main")])["observed"],"undetermined")
        self.assertEqual(decode(raw,"40: jmp 40",[(64,4,"main")])["observed"],"idle_loop")

    def test_blocked_call_is_not_a_completed_initialization(self):
        runs=[r for b in self.trace["builds"] if b["variant"]=="blocked_call" for r in b["runs"]]
        self.assertEqual(len(runs),10)
        self.assertTrue(all(r["observed"]=="blocked_in_call" and not r["returned"] for r in runs))


if __name__=="__main__":
    unittest.main()
