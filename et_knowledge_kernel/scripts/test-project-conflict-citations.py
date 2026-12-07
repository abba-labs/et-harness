"""Evidence IDs copied from a displayed conflict must stay attributed to that conflict."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"adapters/project"))
from project_plugin import ProjectPlugin

class Conflicts(unittest.TestCase):
    def setUp(self):
        self.ops=[]
        self.decision=dict(node="a",status="conflict",choices=[dict(id="one",source_ref="doc:1"),
                                                               dict(id="two",source_ref="doc:2")])
        def read(op,**payload):
            self.ops.append(op)
            if op=="lookup":return [dict(node="a")]
            self.assertEqual(op,"current")
            return dict(proposals=[],source_answers=[self.decision])
        self.plugin=ProjectPlugin(dict(peripherals={"a":"IP"}, source="svd:sha256:example"),read)

    def test_member_is_neither_written_nor_reused_as_winner(self):
        entries=self.plugin.begin("IP")
        rows=self.plugin.finish(entries,["one","two","unknown","conflict:a"])
        self.assertEqual([r["status"] for r in rows],["conflict","conflict","unknown_citation","conflict"])
        self.assertEqual([r["ref"] for r in rows[:2]],["doc:1","doc:2"])
        self.assertEqual(self.ops,["lookup","current"])

    def test_hidden_or_prior_conflict_cannot_be_cited(self):
        self.plugin.begin("IP")
        with patch("project_plugin.relevant",return_value={}):
            entries=self.plugin.begin("unrelated")
        self.assertEqual(self.plugin.finish(entries,["one"])[0]["status"],"unknown_citation")

if __name__=="__main__":unittest.main()
