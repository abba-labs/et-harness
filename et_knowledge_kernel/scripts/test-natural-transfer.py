"""Negative controls for scoring a blind, same-submission transfer study."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent/"auto_intake_trial"))
from natural_transfer_evidence import compare, ARMS


class TransferChecks(unittest.TestCase):
    def setUp(self):
        self.task = {"points":[{"ref":k} for k in "abcd"]}
        self.rows = [dict(arm=arm, checked=[arm=="learned", True, False, False],
                          hard=[], unsupported=[]) for arm in ARMS for _ in range(2)]

    def credit(self, added=("a",)):
        return compare(self.task,added,self.rows)["credited"]

    def test_repeated_gain(self):
        self.assertEqual([1],self.credit())

    def test_unchanged_stock(self):
        self.assertEqual([],self.credit([]))

    def test_irrelevant_addition(self):
        self.assertEqual([],self.credit(["b"]))

    def test_only_one_reader(self):
        self.rows[-1]["checked"][0] = False
        self.assertEqual([],self.credit())

    def test_offsetting_loss(self):
        self.rows[-1]["checked"][1] = False
        self.assertEqual([],self.credit())

    def test_hard_error(self):
        self.rows[-1]["hard"].append("wrong")
        self.assertEqual([],self.credit())

    def test_unsubstantiated(self):
        self.rows[-1]["unsupported"].append("unverified")
        self.assertEqual([],self.credit())


if __name__=="__main__":
    unittest.main()
