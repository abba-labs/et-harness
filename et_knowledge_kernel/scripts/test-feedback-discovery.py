"""Offline tests. All fixtures stay inside this project, no model or PostgreSQL."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"scripts/auto_intake_trial"))
from discover_gaps import first_pass, TESTS
from feedback_discovery import checked_citations, cited_objects, compare, discover, gaps, inventory, version


class Observation(unittest.TestCase):
    def setUp(self):
        self.ref = "code:sha256:"+"a"*64+"#chip.ip/test/case.c/Run"
        self.a = dict(db="db",version="v",time=1,linked={"old"},folder=TESTS/"a",id="a",
                      submitted=set(),candidates={self.ref:dict(kind="function")})
        self.b = dict(db="db",edition="v",group="g",task="Run",time=2,stock=set(),attached=set(),
                      status="insufficient",ids={"old"},reader="b",named={"Run"},node="chip.ip",
                      folder=TESTS/"b",used=set(),macro_refs={})
        self.authors = {("db","chip.ip"):[self.a]}
        self.later = dict(self.b,reader="c",time=3,status="answered",used={self.ref},stock={self.ref})

    def test_first_pass_without_later_answers(self):
        alone=first_pass([self.b],self.authors)
        self.assertEqual(len(alone),1)
        compare([self.b,self.later])
        self.assertEqual(alone,first_pass([self.later,self.b],self.authors))
        self.assertEqual(first_pass([self.later],self.authors),[])

    def test_mismatched_lineage(self):
        for change in [dict(db="db2"),dict(edition="other"),dict(time=0),dict(ids=set())]:
            self.assertFalse(gaps(self.a,dict(self.b,**change)))
        self.assertNotEqual(version({"code_pins":{"a":"v"}},"chip.ip"),
                            version({"code_pins":{"a":"other"}},"chip.ip"))

    def test_present_or_already_attempted(self):
        for k in ("attached","stock"):
            self.assertFalse(gaps(self.a,dict(self.b,**{k:{self.ref}})))
        self.assertFalse(gaps(dict(self.a,submitted={self.ref}),self.b))

    def test_replays_are_not_independent(self):
        rows=[self.b,self.b,self.later,self.later]
        compare(rows)
        lead,=discover(rows,self.authors).values()
        self.assertEqual((lead["first"],lead["consumers"],lead["authors"]),({"b"},{"c"},{"a"}))

    def test_unsupported_comparators(self):
        for change in [dict(time=1),dict(group="new"),dict(reader="b"),dict(reader=None),
                       dict(status="insufficient"),dict(used=set())]:
            compare([self.b,dict(self.later,**change)])
            self.assertEqual(self.b["later"],{})

    def test_old_answered_can_still_be_a_lead(self):
        old=dict(self.b,status="answered")
        self.assertEqual(first_pass([old],self.authors),[])
        compare([old,self.later])
        row,=discover([old],self.authors).values()
        self.assertFalse(row["first"])
        self.assertEqual(row["consumers"],{"c"})

    def test_attachment_does_not_leak_across_parents(self):
        old=dict(self.b,used={"x"})
        compare([old,dict(self.later,used={"x","y"},macro_refs={"x":{"M"},"y":{"N"}})])
        self.assertEqual(old["macro_diff"],{("x","M")})

    def test_bad_receipts(self):
        evidence=dict(evidence=["k"],refs={"k":self.ref})
        seen=dict(records={"k":dict(ref=self.ref)})
        self.assertEqual(checked_citations(evidence,[seen]),{self.ref})
        for trace in [[],[dict(records={"k":dict(ref="wrong")}),seen]]:
            self.assertIsNone(checked_citations(evidence,trace))
        self.assertIsNone(checked_citations(dict(evidence=[],refs={"k":self.ref}),[seen]))

    def test_inventory_requires_closed_page_and_unchanged_cards(self):
        def event(cards,limit=64,**extra):
            return dict(request=dict(op="current",node="x",limit=limit),
                        response=dict(ok=True,result=dict(node=dict(id="x"),proposals=cards,**extra)))
        card=dict(source_ref="F",proposal=dict(id="1",node="x"))
        self.assertEqual(inventory([event([])],"x"),{})
        for logs in [[],[event([card],1)],[event([],has_more=True)],[event([]),event([card])],
                     [event([card,card])],[event([dict(card,version_conflict=True)])],
                     [event([],available_children=["x.1"])]]:
            self.assertIsNone(inventory(logs,"x"))


class Evidence(unittest.TestCase):
    def setUp(self):
        base=ROOT/".local"
        base.mkdir(exist_ok=True)
        tmp=TemporaryDirectory(dir=base)
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"tiny.c"
        self.path.write_bytes(b"void Run(void)\n{\n    Enter();\n}\n")
        self.sha=sha256(self.path.read_bytes()).hexdigest()
        self.cfg=dict(resources=[str(self.path)],code_pins={"chip.ip/test/tiny.c":self.sha})
        self.submitted=dict(answer="Run()",evidence=["Run"])

    def collect(self, intervals, **scope):
        spans=[dict(start=a,end=b,sha256=self.sha) for a,b in intervals]
        return cited_objects(self.cfg,"chip.ip",dict(file_reads={str(self.path):spans},
                              intake_scope=scope),self.submitted)

    def test_reject_partial_and_edited_source(self):
        self.assertEqual(len(self.collect([(1,2),(3,4)])),1)
        self.assertFalse(self.collect([(1,2),(4,4)]))
        self.path.write_bytes(self.path.read_bytes()+b"\n")
        self.assertFalse(self.collect([(1,4)]))

    def test_no_mark_no_intake(self):
        self.assertFalse(self.collect([(1,4)],fact_mark_trial=True,marked=[]))
        self.assertFalse(self.collect([(1,4)],declaration_lookup="function"))
        self.submitted["evidence"]=[]
        self.assertFalse(self.collect([(1,4)]))

    def test_duplicate_roles_and_unregistered_paths(self):
        self.cfg["code_pins"]["chip.ip/driver/tiny.c"]=self.sha
        self.assertFalse(self.collect([(1,4)]))
        self.cfg["resources"]=[]
        self.assertFalse(self.collect([(1,4)]))


if __name__=="__main__":
    unittest.main()
