"""Regression tests for bounded code explanations and stage receipt reconciliation."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"adapters/project"))
from code_flow_answer import code_flow
from feedback_attribution import locate, physical_coverage


def function(body):
    return dict(kind="knowledge",ref="code:sha256:fixture#unit/test/unit.c/handle",
                code_span=dict(symbol="handle",file="unit.c",start=1,end=5),
                text="Versioned code\nvoid handle(void) {"+body+"}")


class FlowTests(unittest.TestCase):
    def test_branch_guard_and_return(self):
        example = function("CLEAR_BIT(A->R, F); if (!ok) {return ERR;} SET_BIT(A->R, F); return OK;")
        summary = code_flow(example)
        self.assertIn("`ok` 不成立",summary)
        self.assertIn("在此路径未执行后面的置位恢复",summary)
        self.assertIn("板上执行结果需要运行记录",summary)

    def test_negation_does_not_reverse_outer_logic(self):
        summary = code_flow(function("if (!a && b) {call();} done();"))
        self.assertIn("`!a && b` 成立",summary)
        self.assertNotIn("不成立",summary)

    def test_absent_or_unsupported_structure_retains_source(self):
        for body in ("if (ok) call();","while (ok) {call();}","if (ok) {call();",
                     "#if OK\ncall();\n#endif","switch (n) {case 1: break;}"):
            self.assertIsNone(code_flow(function(body)))

    def test_path_exit_does_not_invent_reenable_for_other_bits(self):
        summary = code_flow(function("CLEAR_BIT(A->R, F); if (bad) {return ERR;} SET_BIT(A->R, G);"))
        self.assertNotIn("置位恢复",summary)


class ReceiptTests(unittest.TestCase):
    def test_version_page_interval_and_partial_records(self):
        def span(lo,hi,sha="a",page=3):
            return dict(sha256=sha*64,page=page,start=lo,end=hi)
        wanted = span(5,10)
        def seen(*spans,complete=True):
            return physical_coverage(wanted, dict(physical_refs=list(spans),physical_refs_complete=complete))
        self.assertIs(seen(span(4,8),span(9,11)),True)
        self.assertIs(seen(span(4,8),span(10,11)),False)
        self.assertIs(seen(span(5,10,page=4),span(5,10,sha="f")),False)
        self.assertIsNone(seen(span(5,8),complete=False))

    def test_unregistered_source_and_recovered_lookup(self):
        case = dict(id="anon", reference=dict(source="src",role="test",locator="x"), observations={
            k:dict(available=True,refs=refs,texts=[]) for k,refs in
            (("a_citations",["src"]),("a_submitted",["src"]),("inventory",["src"]),
             ("b_first",[]),("b_later",["src"]),("b_draft",[]),("b_final",[]))})
        results = locate(case,{"b_draft":"supported","b_final":"absent"})
        self.assertEqual(results["causes"],["answer"])
        self.assertTrue(results["later"])
        case["reference"]["source"] = None
        self.assertEqual(locate(case,{})["causes"],["undetermined"])
        case["reference"].update(role="board_record",locator=None)
        stock=case["observations"]["inventory"]
        self.assertEqual(locate(case,{})["causes"],["undetermined"])
        stock["verification_scopes"]={"src":"versioned_code"}
        self.assertEqual(locate(case,{})["causes"],["source_absence"])
        stock["verification_scopes"]["src"]="board_observation"
        self.assertEqual(locate(case,{})["causes"],["undetermined"])


if __name__=="__main__":
    unittest.main()
