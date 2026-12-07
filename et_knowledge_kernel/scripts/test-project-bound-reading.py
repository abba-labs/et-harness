"""Access scope and evidence delivery for features bound at runtime."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"adapters/project"))
from project_plugin import ProjectPlugin, context
from query_search_tool import search


class BoundFeatureTest(unittest.TestCase):
    def setUp(self):
        self.ip="chip.ctrl"
        self.feature="bound-feature-p8"
        self.other="outside.clock"
        self.cfg=dict(project="example",peripherals={self.ip:"CTRL"},source="svd:sha256:"+"a"*64)
        self.candidate=dict(node=self.feature,feature_parent=self.ip,matched=["named use"])
        self.ref="Manual@sha256:"+"b"*64+"#page=7;table=99"
        self.confirmed=[dict(source_ref=self.ref,actor="a",relation="same_verified_fact"),
                        dict(source_ref=self.ref+"-second",actor="b",relation="same_verified_fact")]
        self.card=dict(proposal=dict(node=self.ip,id="p8",claim="CTRL.OUT | 写入 1 | enable",quote="Complete table"),
                       verification_scope="manual_table_entry",knowledge_state="reviewed",version=1,
                       version_conflict=False,source_ref=self.ref,classification_sources=self.confirmed,
                       verification=dict(source_ref=self.ref,evidence="Complete table",subject="CTRL.OUT",
                                         action="write",value=1,effect="enable"),
                       unverified_support=[dict(source_ref="unconfirmed-source",relation="support_pending")])
        self.extra=dict(proposal=dict(node=self.ip,id="neighbor",claim="unrelated field",quote="unrelated"),
                        verification_scope="svd_field",knowledge_state="reviewed",source_ref=self.cfg["source"]+"#CTRL.X.Y",
                        version_conflict=False,version=1)
        self.ops=[]

    def ask(self,op,**args):
        self.ops.append((op,args))
        if op=="lookup":
            if args["clues"] in ("named use",self.feature):
                return [self.candidate]
            if args["clues"]=="CTRL named use":
                return [dict(node=self.ip),self.candidate,dict(node="bound-feature-y",feature_parent=self.other)]
            if args["clues"]=="bound-feature-y":
                return [dict(node="bound-feature-y",feature_parent=self.other)]
            return []
        if op=="svd_field":
            return dict(active=True)
        if op=="current" and args["node"]==self.ip:
            return dict(proposals=[dict(self.card,feature=self.feature,feature_label="named use",feature_parent=self.ip),self.extra])
        self.assertEqual((op,args["node"]),("current",self.feature))
        return dict(node=dict(id=self.feature,label="named use"),feature_parent=self.ip,proposals=[self.card,self.extra])

    def test_parent_reads_new_feature_and_confirmed_sources(self):
        rows=ProjectPlugin(self.cfg,self.ask).begin_nodes("show all",[self.ip])
        row=rows["p8"]
        self.assertEqual(row["feature"],self.feature)
        self.assertEqual(row["classification_sources"],self.confirmed)
        self.assertEqual(row["pending_source_count"],1)
        self.assertIn("neighbor",rows)
        text=context(self.cfg,rows)
        self.assertIn("Complete table",text)
        self.assertIn(self.ref+"-second",text)
        self.assertNotIn("unconfirmed-source",text)

    def test_feature_lookup_restricts_to_bound_subject(self):
        plugin=ProjectPlugin(self.cfg,self.ask)
        records=plugin.begin("named use")
        self.assertEqual(set(records),{"p8"})
        self.assertEqual(plugin.routed_peripherals,("CTRL",))
        self.assertEqual(records["p8"]["feature_parent"],self.ip)
        folder=ROOT/".local/tmp"
        folder.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(dir=folder) as temp:
            for node,topic in ((self.ip,"named use"),(self.feature,"when to enable")):
                # A feature search must not search even a configured catalogue of other fields.
                result=search(dict(self.cfg,svd_catalog=str(Path(temp)/"unused")),self,node,topic,Path(temp),"agent")
                self.assertEqual(set(result["records"]),{"p8"})
                self.assertEqual(result["source_scope"]["features"],{self.feature:self.ip})
            for invalid in ("bound-feature-y","bound-feature-fake","unregistered"):
                with self.assertRaises(ValueError):
                    search(self.cfg,self,invalid,"any",Path(temp),"agent")
        self.assertTrue(all(args["node"]==self.feature for op,args in self.ops if op=="current"))

    def test_named_ip_and_feature_preserve_parent_facts(self):
        rows = ProjectPlugin(self.cfg,self.ask).begin("CTRL named use")
        self.assertEqual(set(rows),{"neighbor","p8"})
        self.assertEqual(rows["p8"]["node"],self.feature)
        self.assertEqual(rows["neighbor"]["node"],self.ip)
        self.assertEqual({args["node"] for op,args in self.ops if op=="current"},{self.ip,self.feature})

    def test_bound_svd_keeps_source_wording_and_requires_the_project_pin(self):
        from fact_answer import source_answer
        self.ref=self.cfg["source"]+"#CTRL.MODE.SET"
        self.card.update(source_ref=self.ref,verification_scope="svd_field")
        self.card["proposal"].update(quote="Only after a clock change, write 1.",claim="CTRL.MODE.SET | 字段说明 | Only after a clock change, write 1.")
        rows=ProjectPlugin(self.cfg,self.ask).begin("named use")
        status,answer=source_answer("answered","write 1",["p8"],rows,"操作生效的条件是什么？")
        self.assertEqual(status,"answered")
        self.assertIn("Only after a clock change",answer)
        cfg=dict(self.cfg,source="svd:sha256:"+"c"*64)
        self.assertEqual(ProjectPlugin(cfg,self.ask).begin("named use"),{})

    def test_unconfirmed_table_and_scope_change_are_hidden(self):
        self.card["verification"]["evidence"]="different"
        self.assertEqual(ProjectPlugin(self.cfg,self.ask).begin("named use"),{})
        self.card["verification"]["evidence"]="Complete table"
        self.card["classification_sources"]=[dict(source_ref=self.ref,relation="support_pending")]
        self.assertEqual(ProjectPlugin(self.cfg,self.ask).begin("named use"),{})
        def moved(op,**args):
            reply=self.ask(op,**args)
            if op=="current":reply["feature_parent"]=self.other
            return reply
        with self.assertRaises(ValueError):
            ProjectPlugin(self.cfg,moved).begin("named use")


if __name__=="__main__":
    unittest.main()
