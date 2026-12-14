"""Pure offline controls for candidate effect assessment."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"adapters/project"))
from feedback_effect import pair, outcome, classify, assess, verify_goal, feedback


class Impact(unittest.TestCase):
    def setUp(self):
        rows=[dict(reader=f"r{i}",edition="v",task="q",stock={"A":{"quote":"A();"}},first=["A"],
                   used=[],delivered=["A"],policy={},answer="No evidence") for i in range(4)]
        self.old,self.new=rows[:2],rows[2:]
        for r in self.new:
            r.update(first=["A","B"],delivered=["A","B"],used=["B"],answer="Returns 5")
            r["stock"]["B"]={"quote":"return 5;"}
        self.goal=dict(ref="B",line=1,claim="returns 5")
        self.hit=dict(label="stated",excerpt="Returns 5")
        self.grades=[[dict(label="missing",excerpt="")] for _ in self.old]+[[self.hit] for _ in self.new]

    def evaluate(self):
        return assess(self.old,self.new,[self.goal],self.grades)

    def test_positive_in_two_runs_is_only_a_signal(self):
        self.assertEqual(self.evaluate()["verdict"],"gain_signal")
        self.assertFalse(self.evaluate()["automatic_release"])
        self.assertIsNone(feedback(self.evaluate())["paired_score"])
        self.assertEqual(feedback(self.evaluate(),objective_id="frozen")["paired_score"],1)

    def test_lost_point_cannot_look_like_a_tie(self):
        for r in self.old:
            r["answer"]="Returns 5"
        self.grades=self.grades[2:]+self.grades[:2]
        summary=feedback(self.evaluate(),objective_id="frozen")
        self.assertEqual(summary["observation"],"possible_regression")
        self.assertIsNone(summary["paired_score"])

    def test_no_change_vs_uncontrolled(self):
        self.grades=self.grades[:2]*2
        self.assertEqual(feedback(self.evaluate(),objective_id="frozen")["paired_score"],0)
        self.new[0]["first"]=["B"]
        self.assertIsNone(feedback(self.evaluate(),objective_id="frozen")["paired_score"])

    def test_citation_alone(self):
        for r in self.new:
            r["answer"]="I read B"
        self.assertEqual(self.evaluate()["verdict"],"hold")
        self.grades=self.grades[:2]*2
        self.assertEqual(self.evaluate()["verdict"],"no_gain")

    def test_other_source_is_not_incremental(self):
        for r in self.old:
            r["answer"]="Returns 5"
        self.grades=self.grades[2:]*2
        self.assertEqual(self.evaluate()["verdict"],"no_gain")

    def test_reader_saw_but_did_not_cite(self):
        self.new[1]["used"]=[]
        self.assertEqual(self.evaluate()["verdict"],"hold")

    def test_missing_companion_reference(self):
        self.goal["requires"]=["A"]
        self.assertEqual(self.evaluate()["verdict"],"hold")
        for r in self.new:
            r["used"].append("A")
        self.assertEqual(self.evaluate()["verdict"],"gain_signal")
        self.goal["requires"]=["unbound"]
        with self.assertRaises(ValueError):
            self.evaluate()

    def test_no_duplicated_session_or_unpaired_observations(self):
        with self.assertRaises(ValueError):
            pair(self.old,self.new[:1])
        self.new[1]["reader"]=self.old[0]["reader"]
        with self.assertRaises(ValueError):
            self.evaluate()

    def test_edition_or_question_changed(self):
        for key in ("task","edition"):
            modified=deepcopy(self.new)
            for r in modified:
                r[key]+="x"
            with self.assertRaises(ValueError):
                pair(self.old,modified)

    def test_existing_card_changed_or_removed(self):
        for r in self.new:
            r["stock"]["A"]["quote"]="different"
        with self.assertRaises(ValueError):
            self.evaluate()
        for r in self.new:
            del r["stock"]["A"]
        with self.assertRaises(ValueError):
            self.evaluate()

    def test_displaced_or_changed_policy(self):
        self.new[0]["first"]=["B"]
        self.assertIn("displaced",self.evaluate()["issues"])
        self.assertEqual(self.evaluate()["verdict"],"mixed_delivery")
        self.new[0]["first"]=["A","B"]
        self.new[0]["policy"]={"preview":"v2"}
        self.assertEqual(self.evaluate()["verdict"],"mixed_delivery")

    def test_no_validated_anchor_no_score(self):
        for line in (0,-1,2,True):
            with self.assertRaises(ValueError):
                verify_goal(dict(self.goal,line=line),self.new[0]["stock"])
        self.assertEqual(classify(self.new[0],self.goal,dict(label="stated",excerpt="invented")),"unclear")

    def test_every_selected_sentence_must_belong_to_the_same_answer(self):
        a=self.new[0]
        a["answer"]="Returns 5. Details follow."
        for evidence,want in [(["Returns 5.","Details follow."],"linked"),
                              (["Returns 5.","invented"],"unclear"),([],"unclear")]:
            self.assertEqual(classify(a,self.goal,dict(label="stated",excerpts=evidence)),want)

    def test_regression_never_compensated(self):
        self.assertEqual(outcome(["missing"]*2,["linked","opposite"]),"risk")
        self.assertEqual(outcome(["missing"]*2,["linked","unclear"]),"uncertain")

    def test_incomplete_review_and_empty_goals(self):
        with self.assertRaises(ValueError):
            assess(self.old,self.new,[self.goal],self.grades[:-1])
        self.assertEqual(assess(self.old,self.new,[],[[]]*4)["verdict"],"hold")


if __name__=="__main__":
    unittest.main()
