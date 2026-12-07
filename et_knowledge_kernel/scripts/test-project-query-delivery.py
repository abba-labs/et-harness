"""Exercise the public query flow with a subprocess that emits controlled host faults."""
from contextlib import closing, redirect_stdout
from io import StringIO
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"adapters/project"))
import query_session as host
from query_timing import collect_host
from query_delivery import checked_answer
from fact_answer import writable_control, direct_base_lookup


class DeliveryTest(unittest.TestCase):
    def test_clarification_options_are_not_published_as_supporting_citations(self):
        self.out.mkdir()
        key="IP.REG.FIELD"
        row=dict(node="chip.ip",ref="svd:sha256:"+"a"*64+"#"+key)
        (self.out/"search.jsonl").write_text(json.dumps(dict(records={key:row})),encoding="utf8")
        result,nodes=checked_answer(dict(status="clarification",answer="which?",evidence=[key]),self.out)
        self.assertIn(key,result["answer"])
        self.assertEqual((result["status"],result["evidence"],result["refs"],nodes),("clarification",[],{},{}))

    def test_readonly_status_is_pruned_only_for_a_single_writable_switch(self):
        rows={"ENABLE":{"properties":{"访问属性":"read-write"}},"STATUS":{"properties":{"访问属性":"read-only"}}}
        self.assertEqual(writable_control("是哪个开关？",list(rows),rows),["ENABLE"])
        self.assertIsNone(writable_control("是哪个开关，同时如何看状态？",list(rows),rows))
        rows["OTHER"]={"properties":{"访问属性":"read-write"}}
        self.assertIsNone(writable_control("是哪个开关？",list(rows),rows))

    def test_typed_base_lookup_preserves_additional_engineering_requests(self):
        self.assertTrue(direct_base_lookup("ET6801 上 WDG1 的基地址是什么？","ET6801",["WDG1"]))
        self.assertFalse(direct_base_lookup("ET6801 上 WDG1 的基地址和驱动流程是什么？","ET6801",["WDG1"]))

    def test_literal_field_cannot_be_answered_with_a_sibling(self):
        self.out.mkdir()
        (self.out/"user.txt").write_text("UART0 的 THR.THR 占几位？",encoding="utf8")
        key="UART0.RBR.RBR"
        ref="svd:sha256:"+"a"*64+"#"+key
        rec=dict(ref=ref,node="chip.uart0",properties={"字段说明":"RBR","位宽":"16"})
        (self.out/"search.jsonl").write_text(json.dumps({"records":{key:rec}}),encoding="utf8")
        result,_=checked_answer(dict(status="answered",answer="宽 8 位",evidence=[key]),self.out)
        self.assertEqual((result["status"],result["evidence"]),("insufficient",[]))

    def test_verbatim_field_conditions_survive_and_access_does_not_prove_an_effect(self):
        self.out.mkdir()
        key="IP.CONTROL.FLAG"
        ref="svd:sha256:"+"a"*64+"#"+key
        row=dict(ref=ref,node="chip.ip",properties={"字段说明":"Available only when CLK is enabled.","位偏移":"8"})
        def check():
            (self.out/"search.jsonl").write_text(json.dumps(dict(records={key:row})),encoding="utf8")
            return checked_answer(dict(status="answered",answer="always enabled",evidence=[key]),self.out)[0]
        (self.out/"user.txt").write_text("发生什么变化？",encoding="utf8")
        self.assertIn("only when CLK is enabled",check()["answer"])
        row["properties"]["字段说明"]="FLAG"
        self.assertEqual(check()["status"],"insufficient")

    def setUp(self):
        parent = ROOT/".local/tests"
        parent.mkdir(parents=True,exist_ok=True)
        temp = TemporaryDirectory(dir=parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root/"turn"
        self.cfg = dict(project="project",workspace=str(self.root),peripherals={"chip.ip":"IP"},kernel=[])
        config = self.root/"config.json"
        host.save(config,self.cfg)
        task = self.root/"task.txt"
        task.write_text("这个值怎么选？",encoding="utf8")
        self.args = SimpleNamespace(config=config,task=task,output=self.out,actor="a",query_session="s",
                                    effort="medium",model="fault-fixture",delivery_events=True)
        self.good = dict(status="answered",answer="answer",evidence=["known"])
        self.bad = dict(self.good,evidence=["invented"])
        identity = [str(config),str(self.root),"project",None,self.cfg["peripherals"],[],"a","s"]
        self.key = hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
        self.db = self.root/".local/project-query/sessions.sqlite3"
        self.console = StringIO()

    def run_turn(self,streamed,submitted,*,rc=0,complete=True,receipt=None,failed=False):
        def transport(command,out,start,*,on_event,stdin):
            packet = json.load(stdin)
            self.assertEqual(packet["question"], (out/"user.txt").read_text(encoding="utf8"))
            self.assertEqual(packet["project_context"]["records"], host.load(out/"context.json")["records"])
            host.save(out/"submission.json",submitted)
            records = {"known":dict(node="chip.ip",ref="document#field")}
            (out/"search.jsonl").write_text(json.dumps(dict(origin="agent",node="chip.ip",records=records,ms=1))+"\n")
            messages = [{"type":"turn.started"}]
            for response in streamed:
                messages.append(dict(type="item.completed",item=dict(type="agent_message",text=json.dumps(response))))
            if complete:
                messages.append({"type":"turn.completed"})
            if failed:
                messages.append({"type":"turn.failed"})
            code = "import sys; print(sys.argv[1],flush=True); sys.exit(int(sys.argv[2]))"
            def observe(raw):
                on_event(raw)
                if receipt and json.loads(raw)["type"]=="turn.completed":
                    receipt()
            collect_host([sys.executable,"-c",code,"\n".join(map(json.dumps,messages)),str(rc)],
                         out,start,on_event=observe)
        with patch.object(host,"ROOT",self.root),patch.object(host,"collect_host",transport),redirect_stdout(self.console):
            return host.run_query(self.args)

    def verify(self, states, rev, result):
        trace = host.events(self.out/"delivery.jsonl")
        self.assertEqual([r["state"] for r in trace],states)
        self.assertEqual(trace,[json.loads(line) for line in self.console.getvalue().splitlines()])
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(host.history(db,self.key)[0],rev)
        self.assertEqual((self.out/"result.json").exists(),result)
        self.assertFalse((self.out/"result.pending").exists())
        return trace

    def test_invalid_last_message_is_never_displayed(self):
        with self.assertRaisesRegex(ValueError,"evidence"):
            self.run_turn([self.good,self.bad],self.bad)
        self.verify(["failed"],0,False)

    def test_nonzero_exit_after_verified_preview(self):
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_turn([self.good],self.good,rc=7)
        self.verify(["preview","failed"],0,False)

    def test_changed_final_submission_is_rejected(self):
        with self.assertRaisesRegex(ValueError,"differs"):
            self.run_turn([self.good],dict(self.good,answer="changed"))
        self.verify(["preview","failed"],0,False)

    def test_explicit_failed_turn_beats_successful_process_exit(self):
        with self.assertRaisesRegex(ValueError,"failed turn"):
            self.run_turn([self.good],self.good,failed=True)
        self.verify(["preview","failed"],0,False)

    def test_racing_session_cannot_save_stale_preview(self):
        def winner():
            with closing(sqlite3.connect(self.db)) as db:
                host.commit(db,self.key,0,{"user":"winner"})
        with self.assertRaisesRegex(ValueError,"concurrently"):
            self.run_turn([self.good],self.good,receipt=winner)
        self.verify(["preview","failed"],1,False)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(host.history(db,self.key)[1],[{"user":"winner"}])

    def test_incomplete_stream_falls_back_to_final_file(self):
        self.run_turn([self.good],self.good,complete=False)
        self.verify(["committed"],1,True)

    def test_valid_final_after_unusable_stream(self):
        self.run_turn([self.bad],self.good)
        self.verify(["committed"],1,True)

    def test_export_error_does_not_report_rollback_after_db_commit(self):
        with patch.object(Path,"replace",side_effect=PermissionError("export failure")),self.assertRaises(PermissionError):
            self.run_turn([self.good],self.good)
        trace = self.verify(["preview","committed"],1,False)
        self.assertIn("result_export_error",trace[-1])

    def test_successful_commit_matches_preview(self):
        self.run_turn([self.good],self.good)
        trace = self.verify(["preview","committed"],1,True)
        self.assertEqual(trace[0]["base_revision"],0)
        self.assertEqual(trace[-1]["revision"],1)
        self.assertEqual(trace[0]["refs"],trace[1]["refs"])
        metrics=host.load(self.out/"metrics.json")
        self.assertGreaterEqual(metrics["preview_check_ms"],0)
        self.assertGreaterEqual(metrics["final_check_ms"],0)

    def test_plain_pipe_output_preserves_one_final_answer(self):
        self.args.delivery_events = False
        self.run_turn([self.good],self.good)
        self.assertEqual(self.console.getvalue(),"answer\n")
        self.assertEqual([e["state"] for e in host.events(self.out/"delivery.jsonl")],["preview","committed"])

    def test_legacy_pipe_can_display_committed_unicode_without_retry(self):
        import io
        from contextlib import redirect_stdout
        from query_delivery import QueryDelivery
        raw = io.BytesIO()
        with io.TextIOWrapper(raw,encoding="gbk",newline="\n") as pipe, redirect_stdout(pipe):
            delivery = QueryDelivery(self.out,0)
            delivery.display("committed",{"answer":"计数 2³²"})
            self.assertEqual(raw.getvalue().decode("gbk"),"计数 2\\xb3\\xb2\n")

    def test_interactive_output_labels_preview_and_save(self):
        self.args.delivery_events = False
        with patch.object(self.console,"isatty",return_value=True):
            self.run_turn([self.good],self.good)
        text = self.console.getvalue()
        self.assertLess(text.index("等待保存"),text.index("会话已保存"))
        self.assertEqual(text.count("answer"),1)


if __name__=="__main__":
    unittest.main(verbosity=2)
