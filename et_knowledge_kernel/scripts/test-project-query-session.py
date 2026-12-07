"""Regression checks for scope selection, history isolation and concurrent writes."""
from pathlib import Path
import json
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"adapters/project"))
from query_session import history, commit, named_nodes, prefetch_target
from query_search_tool import source_scope
from query_timing import collect_host, host_phases
from registered_search import hits


class QuerySessionTest(unittest.TestCase):
    def test_large_query_context_uses_stdin_with_original_question_preserved(self):
        parent = Path(__file__).resolve().parents[1]/".local"/"tests"
        parent.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(dir=parent) as tmp:
            out = Path(tmp)
            question = "字段怎么写？"
            (out/"user.txt").write_text(question,encoding="utf8")
            packet = json.dumps(dict(project_context={"records":"寄存器"*24000},question=question),ensure_ascii=False).encode("utf8")
            payload = out/"input"
            payload.write_bytes(packet)
            with payload.open("rb") as source:
                collect_host([sys.executable,"-c","import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"],
                             out,perf_counter(),stdin=source)
            self.assertEqual((out/"host.jsonl").read_bytes(),packet)
            self.assertEqual((out/"user.txt").read_text(encoding="utf8"),question)

    def test_timed_host_preserves_payload_and_failed_exit(self):
        parent = Path(__file__).resolve().parents[1]/".local"/"tests"
        parent.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(dir=parent) as tmp:
            out = Path(tmp)
            body = '{"name":"字段"}\n\n{"done":true}\n'.encode()
            (out/"user.txt").write_bytes(body)
            proc = [sys.executable,"-c","import sys; sys.stdout.buffer.write(sys.stdin.buffer.read()); sys.exit(7)"]
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                collect_host(proc,out,perf_counter())
            self.assertEqual(failure.exception.returncode,7)
            self.assertEqual((out/"host.jsonl").read_bytes(),body)
            marks = [json.loads(s) for s in (out/"host-timing.jsonl").read_text().splitlines()]
            self.assertEqual([row["line"] for row in marks],[0,2])
            self.assertLessEqual(marks[0]["ms"],marks[1]["ms"])

    def test_overlapping_queries_are_one_group(self):
        def tool(phase, key, records=None):
            item = dict(id=key,server="project_knowledge",tool="search")
            if records is not None:
                item["result"] = dict(content=[dict(type="text",text=json.dumps({"records":records}))])
            return {"type":"item."+phase,"item":item}
        final = {"type":"item.completed","item":{"type":"agent_message"}}
        host = [tool("started","a"),tool("started","b"),tool("completed","b",{"field":{}}),
                tool("completed","a",{}),final]
        times = [{"ms":n} for n in (10,12,20,24,54)]
        result = host_phases(host,times,{},["field"])
        self.assertEqual((result["first_tool_start_ms"],result["search_groups"]),(10,1))
        self.assertEqual((result["cited_evidence_ready_ms"],result["evidence_to_final_ms"]),(20,34))
        self.assertEqual(host_phases(host,times,{"field":{}},["field"])["cited_evidence_ready_ms"],0)
        self.assertIsNone(host_phases(host,times,{},[])["cited_evidence_ready_ms"])
        self.assertEqual(host_phases(host,times[:1],{},[]),{"timing_status":"incomplete_event_trace"})

    def test_common_field_name_survives_but_common_prose_does_not(self):
        parent = Path(__file__).resolve().parents[1]/".local"/"tests"
        parent.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(dir=parent) as tmp:
            catalog = Path(tmp)
            digest = "a"*64
            version = catalog/digest
            version.mkdir()
            (catalog/"active").mkdir()
            (catalog/"active"/"CHIP").write_text(digest)
            (version/"index.json").write_text(json.dumps({"device":"CHIP","peripherals":{"BLOCK":1}}))
            names = ["CTRL.MODE","CFG.RUN_MODE"]+[f"R{i}.STATE" for i in range(12)]
            rows = {name:{"字段说明":"mode recorded when idle"} for name in names}
            (version/"1.json").write_text(json.dumps(rows))
            config = dict(source="svd:sha256:"+digest,svd_catalog=tmp,peripherals={"chip.block":"BLOCK"})
            def keys(query):
                return [row[1] for row in hits(config,query,["chip.block"])]
            self.assertEqual(keys("mode"),["BLOCK.CTRL.MODE","BLOCK.CFG.RUN_MODE"])
            self.assertEqual(keys("idle"),[])
            (catalog/"active"/"CHIP").write_text("b"*64)
            self.assertEqual(keys("mode"),[])

    def test_empty_node_describes_only_configured_sources(self):
        current = {"proposals":[],"available_children":[{"node":"chip.ip.child","label":"child"}]}
        scope = source_scope("chip.ip",current,False)
        self.assertEqual(scope["sources"],[])
        self.assertEqual(scope["available_children"],current["available_children"])
        self.assertNotIn("description",scope)
        self.assertEqual(source_scope("chip.ip",current,True)["current_cards_returned"],0)

    def test_cards_or_decisions_keep_source_scope_open(self):
        for current in ({"proposals":[{}]*64}, {"proposals":[],"source_answers":[{}]}):
            scope = source_scope("chip.ip",current,True)
            self.assertEqual(len(scope["sources"]),2)
            self.assertNotIn("description",scope)
            self.assertEqual(scope["current_cards_returned"],len(current["proposals"]))

    def test_exact_nodes(self):
        catalog = {"chip.adc":"ADC","chip.adc1":"ADC1","chip.adc10":"ADC10"}
        self.assertEqual(named_nodes("查看adc10吧",catalog),["chip.adc10"])
        self.assertEqual(named_nodes("ADC 和 ADC1",catalog),["chip.adc","chip.adc1"])
        self.assertEqual(named_nodes("read_adc1",catalog),[])

    def test_same_label_across_chips(self):
        catalog = {"a.uart":"UART","b.uart":"UART"}
        self.assertEqual(set(named_nodes("UART",catalog)),set(catalog))
        self.assertEqual(named_nodes("a.uart",catalog),["a.uart"])

    def test_router_precedence(self):
        past = [dict(status="answered",cited_nodes={"old.field":"old"})]
        self.assertEqual(prefetch_target("q",[],None,past),("old","old.field","previous_citation"))
        self.assertEqual(prefetch_target("q",[],"host",past),("host","q","host_selection"))
        self.assertEqual(prefetch_target("q",["new"],"host",past),("new","q","explicit"))
        self.assertIsNone(prefetch_target("q",["a","b"],"host",past))
        self.assertIsNone(prefetch_target("q",[],None,[dict(status="clarification")]))

    def test_stale_turn_cannot_overwrite(self):
        with sqlite3.connect(":memory:") as db:
            self.assertEqual(history(db,"A"),(0,[]))
            commit(db,"A",0,{"user":"first"})
            with self.assertRaisesRegex(ValueError,"concurrently"):
                commit(db,"A",0,{"user":"stale"})
            self.assertEqual(history(db,"A"),(1,[{"user":"first"}]))
            self.assertEqual(history(db,"B"),(0,[]))

    def test_recent_window_order(self):
        with sqlite3.connect(":memory:") as db:
            history(db,"A")
            for i in range(6):
                commit(db,"A",i,i)
            self.assertEqual(history(db,"A"),(6,[2,3,4,5]))


if __name__=="__main__":
    unittest.main()
