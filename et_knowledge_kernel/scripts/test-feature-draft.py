"""Check the host's selection against the inputs actually used in one engineering delivery."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"adapters/project"))
from feature_draft import classify_delivery


class FeatureDraft(unittest.TestCase):
    def setUp(self):
        self.plugin = Mock(config={"peripherals":{"chip.ip":"IP"},"source":"svd:sha256:"+"1"*64},
                           routed_peripherals=("IP",))
        self.draft = {"parent":"chip.ip","label":"功能","revision":0}
        self.pin = self.plugin.config["source"]

    def test_only_distinct_credited_source_is_used(self):
        handoff = [
            {"key":"file.svd:1-10","status":"source_citation"},
            {"key":"IP.REG.BIT","receipt":{"id":"one","status":"linked","verification_scope":"svd_field"}},
        ]
        classify_delivery(self.plugin,self.draft,handoff,{})
        chosen, rows = self.plugin.bind_contributed_feature.call_args.args
        self.assertIs(rows,handoff)
        self.assertEqual(chosen["primary_key"],"IP.REG.BIT")
        self.assertEqual(chosen["source_keys"],["IP.REG.BIT"])

    def test_ambiguous_or_out_of_scope_draft_cannot_create(self):
        rows=[dict(key=k,receipt={"id":k,"status":"linked","verification_scope":"svd_field"}) for k in ("X","Y")]
        self.assertEqual(classify_delivery(self.plugin,self.draft,rows,{})["reason"],"ambiguous_primary_receipt")
        other=dict(self.draft,parent="other.ip")
        self.assertEqual(classify_delivery(self.plugin,other,rows,{})["reason"],"parent_outside_task")
        self.plugin.bind_contributed_feature.assert_not_called()

    def test_second_reader_rechecks_the_cited_original_and_preserves_new_receipt(self):
        field="IP.REG.BIT"
        ref=self.pin+"#"+field
        entries={"prior":dict(kind="knowledge",ref=ref,text=field+" | 字段说明 | Original full statement.")}
        handoff=[dict(key="prior",status="reused",ref=ref),dict(key="second",receipt={"id":"b"})]
        self.plugin.request.return_value={"status":"linked","id":"a"}
        classify_delivery(self.plugin,dict(self.draft,primary_key="prior"),handoff,entries)
        self.plugin.request.assert_called_once_with("contribute",source_ref=ref,fact=entries["prior"]["text"])
        chosen, rows=self.plugin.bind_contributed_feature.call_args.args
        self.assertEqual(chosen["source_keys"],["second","prior"])
        self.assertEqual(rows[0]["receipt"]["id"],"a")

    def test_mismatched_prior_or_untrusted_knowledge_id_cannot_bind(self):
        field="IP.REG.BIT"
        ref=self.pin+"#"+field
        short={"prior":dict(kind="knowledge",ref=ref,text="a shortened claim")}
        rows=[dict(key="prior",status="reused",ref=ref)]
        self.assertEqual(classify_delivery(self.plugin,self.draft,rows,short)["status"],"pending")
        self.assertEqual(classify_delivery(self.plugin,dict(self.draft,primary_key="invented"),rows,short)["status"],"pending")
        self.plugin.request.assert_not_called()
        self.plugin.bind_contributed_feature.assert_not_called()

    def test_rechecks_table_citation_only_after_formal_binding(self):
        ref = "manual@sha256:"+"2"*64+"#page=89;row=2"
        claim = "IP.REG.BIT | 读回 1 | enabled"
        entry = dict(kind="knowledge",ref=ref,text=claim,quote="1 enabled; 0 disabled",
                     feature="f",classification_sources=[dict(source_ref=ref,relation="same_verified_fact")])
        rows=[dict(key="old-table",status="reused",ref=ref)]
        self.plugin.request.return_value={"status":"linked","id":"rechecked"}
        classify_delivery(self.plugin,self.draft,rows,{"old-table":entry})
        self.plugin.request.assert_called_once_with("contribute",source_ref=ref,fact=claim)
        self.assertEqual(rows[0]["receipt"]["id"],"rechecked")


if __name__ == "__main__":
    unittest.main()
