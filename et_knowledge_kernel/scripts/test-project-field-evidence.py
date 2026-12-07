"""Attribution through the same registrar, version pins and receipts used by the project host."""
import hashlib
from pathlib import Path
import runpy
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "adapters/project"))
from field_evidence import cited_chip_fields, field_evidence, handoff_cited_fields
from project_plugin import ProjectPlugin
from project_files import answer_svd_citations
from svd_read_objects import ReadFieldIDs
from intake_scope import split_fact_marks

register = runpy.run_path(str(ROOT / "scripts/register-svd.py"))["register"]
XML = """<device><name>CHIP</name><peripherals>
<peripheral><name>IP0</name><access>read-write</access><registers>
<register><name>CTRL</name><addressOffset>4</addressOffset><fields>
<field><name>ON</name><description>Enable
when set.</description><bitOffset>0</bitOffset><bitWidth>1</bitWidth></field>
</fields></register>
<register><dim>2</dim><dimIncrement>4</dimIncrement><name>CH[%s]</name><addressOffset>8</addressOffset><fields>
<field><name>V</name><description>Channel value.</description><bitOffset>0</bitOffset><bitWidth>8</bitWidth></field>
</fields></register></registers></peripheral></peripherals></device>"""


class FieldEvidenceTest(unittest.TestCase):
    def setUp(self):
        parent = ROOT / ".local/tmp"
        parent.mkdir(exist_ok=True, parents=True)
        tmp = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(tmp.cleanup)
        directory = Path(tmp.name)
        chip = directory / "chip.svd"
        chip.write_text(XML, encoding="utf8")
        self.catalog = directory / "catalog"
        registration = register(chip, self.catalog)
        self.source = registration["source"]
        self.ip = directory / "ip.svd"
        self.config = dict(source=self.source, svd_catalog=self.catalog, svd_bindings={})
        self.pin(XML)

    def pin(self, xml):
        self.ip.write_text(xml, encoding="utf8")
        self.sha = hashlib.sha256(self.ip.read_bytes()).hexdigest()
        self.config["svd_bindings"][self.sha] = dict(version=self.source.split(":")[-1], instances=["IP0"])

    def recover(self, start, end, instances=("IP0",)):
        ref = dict(path=str(self.ip),sha256=self.sha,start=start,end=end)
        result = field_evidence(self.config, instances, [ref])
        self.assertEqual(len(result), 1)
        return result[0]

    def test_multiline_quote_requires_whole_description(self):
        self.assertEqual(self.recover(4,4)["status"], "no_complete_description")
        row = self.recover(4,5)
        self.assertEqual((row["field"],row["wording"]), ("IP0.CTRL.ON","identical"))
        self.assertEqual(row["origin"]["quote"], "Enable\nwhen set.")

    def test_ip_excerpt_displays_the_registered_name_but_not_unread_or_retired_fields(self):
        self.pin(XML.replace("<name>CTRL</name>","<name>CFG_CTRL</name>"))
        reader = ReadFieldIDs(self.source, ["IP0"], self.config)
        receipt = dict(path=str(self.ip), sha256=self.sha, start=4, end=5)
        self.assertEqual(reader.for_receipt(receipt), [{"id":"IP0.CTRL.ON"}])
        self.assertEqual(reader.for_receipt(dict(receipt, end=4)), [])
        self.assertEqual(reader.for_receipt(dict(receipt, sha256="f"*64)), [])
        (self.catalog/"active/CHIP").write_text("0"*64,encoding="utf8")
        self.assertEqual(reader.for_receipt(receipt), [])

    def test_optional_fact_marks_do_not_duplicate_or_reclassify_ordinary_evidence(self):
        self.assertEqual(split_fact_marks(["a", "file.c:1"]), (["a", "file.c:1"], None))
        self.assertEqual(split_fact_marks(["a", "fact:a", "file.c:1", "fact:doc.pdf#page=2:L4"]),
                         (["a", "file.c:1", "doc.pdf#page=2:L4"], {"a", "doc.pdf#page=2:L4"}))

    def test_opposite_wording_retains_both_quotes(self):
        self.pin(XML.replace("Enable\nwhen set.", "Disable\nwhen set."))
        row = self.recover(4,5)
        self.assertEqual(row["wording"], "different")
        self.assertEqual(row["origin"]["quote"], "Disable\nwhen set.")
        self.assertEqual(row["registered_quote"], "Enable\nwhen set.")
        self.assertEqual(row["registered_ref"], self.source+"#IP0.CTRL.ON")

    def test_address_mismatch_and_unselected_array(self):
        self.pin(XML.replace("<addressOffset>4", "<addressOffset>12"))
        row = self.recover(4,5)
        self.assertEqual(row["status"], "layout_conflict")
        self.assertNotIn("registered_ref", row)
        self.assertEqual(self.recover(8,8)["status"], "ambiguous")

    def test_binding_version_and_receipt_gates(self):
        self.assertEqual(self.recover(4,5,("IP1",))["status"],"unresolved_instance")
        pointer = self.catalog / "active/CHIP"
        pointer.unlink()
        pointer.write_text("0"*64,encoding="utf8")
        self.assertEqual(self.recover(4,5)["status"],"inactive_version")
        self.ip.write_text(XML+"\n",encoding="utf8")
        self.assertEqual(self.recover(4,5)["status"],"changed_after_read")
        self.config["svd_bindings"].clear()
        self.assertEqual(self.recover(4,5)["status"],"unbound_version")

    def test_answer_link_cannot_expand_beyond_verified_lines(self):
        answer = f"[ip.svd 第 4–5 行](<{self.ip.as_posix()}:4>)"
        reads = {str(self.ip):[dict(start=4,end=4,sha256=self.sha)]}
        self.assertEqual(answer_svd_citations(answer, reads, {})[0]["end"],4)
        self.assertEqual(answer_svd_citations(answer.replace(":4>", ":6>"), reads, {}),[])
        reads[str(self.ip)][0]["end"] = 5
        self.assertEqual(answer_svd_citations(answer, reads, {})[0]["end"],5)

    def test_no_bindings_preserves_legacy_path(self):
        self.assertEqual(field_evidence({},(),[dict(path="missing.svd")]),[])

    def submit_chip(self, answer, spans, *, existing=(), selected=("IP0",)):
        cfg = dict(source=self.source, peripherals={"chip.ip":"IP0"})
        submitted = []
        def request(op, **args):
            self.assertEqual(op, "contribute")
            submitted.append(args)
            return {"status":"accepted"}
        plugin = ProjectPlugin(cfg,request)
        plugin.routed_peripherals = selected
        refs = [dict(path=str(self.ip),sha256=self.source.rsplit(":",1)[1],start=a,end=b) for a,b in spans]
        return handoff_cited_fields(cfg,plugin,refs,answer,existing), submitted

    def test_chip_field_citation_saves_full_source_without_question_assumptions(self):
        for answer, spans in (("操作 IP0.CTRL.ON。",[(3,6)]),
                              ("Operate CTRL.ON.",[(3,6)]),
                              ("操作该位即可。",[(4,5)])):
            with self.subTest(answer=answer):
                rows, calls = self.submit_chip(answer+" 用户推测每次复位都需要重复。",spans)
                self.assertEqual(len(calls),1)
                self.assertEqual(calls[0]["fact"],"IP0.CTRL.ON | 字段说明 | Enable\nwhen set.")
                self.assertEqual(rows[0]["origin"],dict(path=str(self.ip),sha256=self.sha,start=4,end=5))

    def test_chip_citation_needs_complete_unambiguous_field_and_the_read_version(self):
        for answer, spans in (("IP0.CTRL.ON",[(4,4)]), ("请操作这个开关。",[(3,6)]),
                              ("IP0.CTRL.NOT_THIS",[(4,5)]), ("IP1.CTRL.ON",[(4,5)]),
                              ("已完成",[(8,8)]), ("CTRL.ON",[(8,8)])):
            with self.subTest(answer=answer,spans=spans):
                self.assertEqual(self.submit_chip(answer,spans),([],[]))
        self.assertEqual(self.submit_chip("IP0.CTRL.ON",[(4,5)],selected=()),([],[]))
        rows,calls=self.submit_chip("IP0.CTRL.ON",[(4,5),(4,5)])
        self.assertEqual(len(rows),1)
        self.assertEqual(len(calls),1)
        self.assertEqual(self.submit_chip("IP0.CTRL.ON",[(4,5)],existing=rows),([],[]))
        self.ip.write_text(XML.replace("when set.", "without a condition."),encoding="utf8")
        self.assertEqual(self.submit_chip("IP0.CTRL.ON",[(4,5)]),([],[]))

    def test_chip_quotation_does_not_require_layout_or_accept_whole_minified_file(self):
        alternate = XML.replace("<bitOffset>0</bitOffset><bitWidth>1</bitWidth>","<bitRange>[0:0]</bitRange>")
        pairs = dict(cited_chip_fields(alternate.encode(),{"IP0":"chip.ip"},[(4,5)],"该位生效。"))
        self.assertEqual(pairs["IP0.CTRL.ON"].description,"Enable\nwhen set.")
        compact = XML.replace("\n","").encode()
        self.assertFalse(dict(cited_chip_fields(compact,{"IP0":"chip.ip"},[(1,1)],"按条件生效。")))


if __name__ == "__main__":
    unittest.main()
