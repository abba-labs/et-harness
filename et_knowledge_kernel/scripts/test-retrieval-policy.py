"""Regression tests for trial-only learning, projections of source coverage, and policy deployment."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "adapters/project"))
from retrieval_policy import BASE, PolicyStore, learn, observe_context, select_route
from project_plugin import linked_callees, prefetch_callees
from query_search_tool import search
from query_feedback import later_cited


def sample(name, direct_ok, search_ok, *, hard=False):
    return dict(
        case_id=name,
        context="source_gap",
        direct_ok=direct_ok,
        search_ok=search_ok,
        search_hard=hard,
        evidence={"observation": name},
    )


class Learning(unittest.TestCase):
    def test_source_type_comes_from_provenance(self):
        task = "结合驱动和测试代码判断"
        entries = {"a": {"ref": "code:sha256:abc#chip.ip/driver/file.c/f", "text": "测试代码"}}
        self.assertEqual(observe_context(task, entries)["context"], "source_gap")
        entries["b"] = {"ref": "code:sha256:xyz#chip.ip/test/test.c/g"}
        self.assertEqual(observe_context(task, entries)["context"], "ordinary")

    def test_single_win_unknowns_or_duplicates_cannot_promote(self):
        first = sample("one", False, True)
        rows = [first, sample("unknown", None, False)]
        self.assertEqual(learn(rows)["actions"]["source_gap"], "search")
        self.assertEqual(learn(rows)["comparison"]["source_gap"]["unknown"], 2)
        with self.assertRaises(ValueError):
            learn([first, first])

    def test_paired_facts_change_prefetch_without_charging_upstream_misses(self):
        miss=dict(id="known",inventory=True,first=False,later=False,final="absent",causes=["retrieval"])
        hit=dict(miss,later=True,final="supported",cited=True,causes=[])
        def pair(name,a,b):
            return dict(id=name,direct=dict(a,id=name),search=dict(b,id=name),relation="direct_callee")
        missing=dict(miss,inventory=False,causes=["authoring"])
        facts=[pair("known",miss,hit),pair("not-stored",missing,missing),
               pair("uncited",miss,dict(hit,cited=False))]
        case=dict(case_id="old-case",context="target_gap",facts=facts,evidence="paired receipt",
                  search_hard=False,direct_hard=False)
        model=learn([case])
        self.assertEqual(model["callee_slots"]["target_gap"],2)
        self.assertEqual(model["comparison"]["target_gap"],dict(pairs=1,unknown=1,excluded=1,
            fact_wins=1,fact_losses=0,callee_winning_cases=1,hard=0))
        for change in (dict(search_hard=True),dict(facts=facts+[pair("lost",hit,miss)])):
            self.assertEqual(learn([dict(case,**change)])["callee_slots"]["target_gap"],0)
        self.assertEqual(learn([])["actions"],dict(ordinary="search",source_gap="search",
            target_gap="search",inventory_exhausted="direct"))

    def test_definition_coverage_and_unknown_inventory(self):
        row=dict(ref="code:sha256:x#chip.ip/test/t.c/list",code_span=dict(symbol="list"),
                 text="case_7();")
        scope=dict(ip="MOD",chip="ET6001",has_more=True)
        self.assertEqual(observe_context("ET6001 MOD 用例7",{"x":row},scope)["context"],"target_gap")
        self.assertEqual(observe_context("ET6001 MOD",{"x":row},scope)["context"],"ordinary")
        self.assertEqual(observe_context("case_7",{"x":row},dict(scope,has_more=None))["context"],"ordinary")
        self.assertEqual(observe_context("case_7",{"x":row},dict(scope,has_more=False))["context"],"inventory_exhausted")
        self.assertEqual(observe_context("RTL ENABLE",{},scope)["context"],"ordinary")
        self.assertEqual(observe_context("RTL ENABLE",{},dict(scope,target_features=1))["context"],"target_gap")
        self.assertEqual(observe_context("RTL ENABLE",{},dict(scope,known_names=["enable"]))["missing_targets"],["enable"])
        self.assertEqual(observe_context("initClock()",{},scope)["context"],"target_gap")

    def test_later_cited_requires_committed_pin_and_excludes_first_batch_aliases(self):
        ref="code:sha256:"+"a"*64+"#chip.ip/driver/f.c/f"
        new=ref+"2"
        events=[dict(origin="explicit",records={"a":{"ref":ref}}),
                dict(origin="agent",records={"alias":{"ref":ref},"b":{"ref":new},"c":{"ref":new+"x"}})]
        delivered=dict(evidence=["alias","b","c"],refs={"alias":ref,"b":new,"c":new})
        self.assertEqual(later_cited(events,delivered),[new])
        self.assertEqual(later_cited(events,dict(evidence=[],refs={})),[])

    def test_direct_callees_preserve_callers_pins_and_input_budget(self):
        def code(symbol,body,node="n",file="t.c"):
            return dict(node=node,ref="code:sha256:pin#"+node+"/driver/"+file+"/"+symbol,
                        code_span={"symbol":symbol},text="void "+symbol+"(){"+body+"}")
        first={"a":code("run","CHECK(helper()); /* decoy(); */"),"noise":code("unused"," "*60)}
        rows=list(first.items())+[("b",code("helper","")),("c",code("decoy","")),
                                  ("other",code("helper","","other"))]
        self.assertEqual(linked_callees(first,rows),{"a":["b"]})
        self.assertEqual(list(prefetch_callees(first,rows,"run",2)),["a","b"])
        self.assertEqual(prefetch_callees(first,rows+[("dup",code("helper","","n","u.c"))],"run",2),first)

    def test_exhaustion_requires_exact_ids_and_a_closed_scope(self):
        # Small stand-alone cards exercise the real entry builder, not mock coverage counts.
        pin="a"*64
        def card(i):
            ref="code:sha256:"+pin+"#chip.ip/driver/f.c/f"+str(i)
            return dict(source_ref=ref,knowledge_state="reviewed",verification_scope="versioned_code",
                        proposal=dict(id=str(i),node="chip.ip",claim="function",quote="void f"+str(i)+"(){}"),
                        version=1)
        class Kernel:
            def ask(self,op,**args):
                if op=="lookup":
                    return []
                if op=="current":
                    return page
                raise AssertionError(op)
        cfg=dict(peripherals={"chip.ip":"IP"},source="",code_pins={"chip.ip/driver/f.c":pin})
        policy=dict(schema=2,callee_slots={})
        with TemporaryDirectory(dir=ROOT/".local") as td:
            def remainder(config=cfg,limit=None):
                return search(config,Kernel(),"chip.ip","driver review",Path(td),"explicit",
                              initial_limit=limit,policy=policy)["coverage"]["has_more"]
            page=dict(proposals=[card(1),card(2)])
            self.assertIs(remainder(),False)
            self.assertIs(remainder(limit=1),True)
            self.assertIsNone(remainder(dict(cfg,source="svd:sha256:"+pin)))
            page["available_children"]=["chip.ip.extra"]
            self.assertIsNone(remainder())
            page.pop("available_children")
            page["proposals"][0]["version_conflict"]=True
            self.assertIsNone(remainder())
            page["proposals"]=[card(i) for i in range(64)]
            self.assertIsNot(remainder(),False)

    def test_policy_off_the_managed_volume_is_rejected(self):
        with patch.dict(os.environ, {"ET_KERNEL_MANAGED_TRIAL": ""}):
            with self.assertRaises(ValueError):
                PolicyStore()


@unittest.skipUnless(
    os.environ.get("ET_KERNEL_MANAGED_TRIAL"), "requires a disposable PostgreSQL volume"
)
class Deployment(unittest.TestCase):
    def test_rejection_concurrency_and_rollback(self):
        store = PolicyStore()
        store.initialize()
        rows = [sample("one", False, True), sample("two", False, False)]
        key, _ = store.register(rows)
        self.assertEqual(store.register(rows)[0], key)
        with self.assertRaises(ValueError):
            store.transition(0, key, dict(receipt="failed-receipt", passed=False))
        self.assertEqual(store.read()["active"], BASE)
        self.assertTrue(select_route(store, dict(preview=key), "根据驱动", {}, True)["shadow"])
        self.assertEqual(select_route(store, {}, "目标不清楚", {}, False)["action"], "search")

        def promote():
            try:
                return store.transition(0, key, dict(receipt="test-fixture", passed=True))
            except ValueError:
                return None

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(list(pool.map(lambda _: promote(), range(2))), [1, None])
        self.assertEqual(store.read()["active"], key)
        self.assertEqual(store.transition(1, BASE, dict(receipt="test-rollback"), rollback=True), 2)
        self.assertEqual(store.read()["active"], BASE)
        self.assertEqual(PolicyStore("rehearsal").read()["generation"], 0)


if __name__ == "__main__":
    unittest.main()
