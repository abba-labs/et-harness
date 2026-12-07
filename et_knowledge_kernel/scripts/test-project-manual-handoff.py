"""Check that verified citations enter the handoff, and readers see only their version."""
import hashlib
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"adapters/project"))
from project_files import answer_file_citations
from project_plugin import ProjectPlugin, context
from query_search_tool import search
from manual_sources import document_key, match_wide_citation
from code_sources import atomic_json
from manual_handoff import handoff_manual
from run_codex import contribution_scope


class ManualHandoffTest(unittest.TestCase):
    def test_unverified_supplement_can_leave_a_separately_verified_assignment(self):
        cfg = dict(manual_catalog="catalog", manual_pins={})
        def select(*args, example_contexts):
            example_contexts["prepared"] = {"source_ref": "section"}
            return [("prepared", "item.source = BLUE;")]

        calls = []
        def verify(op, **payload):
            calls.append(payload)
            if "manual_context" in payload:
                raise ValueError({"code": "invalid_manual_context"})
            return {"status": "linked"}

        with patch("manual_sources.cited_passages", side_effect=select):
            rows, timing = handoff_manual(cfg, [], [], verify)
        self.assertEqual(timing["submissions"], 2)
        self.assertEqual(calls[1], {"source_ref": "prepared", "fact": "item.source = BLUE;"})
        self.assertEqual(rows[0]["status"], "linked")
        self.assertEqual(rows[0]["context_error"], "invalid_manual_context")

    def test_stable_manual_identity_from_a_display_name(self):
        from urllib.parse import unquote
        name = "AN0002 前后级保护 #1.pdf"
        self.assertEqual(unquote(document_key(name)), name)
        self.assertNotIn("#", document_key(name))
        self.assertNotEqual(document_key("Guide#1.pdf"), document_key("Guide%231.pdf"))
        self.assertEqual(document_key("guide_1.pdf"), "guide_1.pdf")
        for bad in ("../guide.pdf", "a\\b.pdf", "a\nb.pdf", ".", ".."):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                document_key(bad)

    def test_unrouted_citation_requires_a_unique_pinned_owner_for_the_page(self):
        with TemporaryDirectory(dir=ROOT/".local/tmp") as folder:
            catalog = Path(folder)
            sha = "a"*64
            page = 18
            quote = "When enabled, wait until the clock is stable."
            passage = dict(start=3, end=4, context=[], anchors=[[3,4]], quote=quote)
            atomic_json(catalog/sha/"p18.json", dict(sha256=sha, page=page, passages={"3-4":passage}))
            unit = "chip.unit/manual/manual.pdf"
            other = "chip.other/manual/manual.pdf"
            active = {unit:dict(sha256=sha, pages=[[16,20]]), other:dict(sha256=sha, pages=[[21,29]])}
            atomic_json(catalog/"active.json", active)
            cfg = dict(peripherals={"chip.unit":"UNIT", "chip.other":"OTHER"},
                       manual_catalog=catalog, manual_pins={unit:sha, other:sha})
            plugin = ProjectPlugin(cfg, None)
            ref = dict(path="manual.pdf", sha256=sha, page=page, start=3, end=4)
            def publish(refs):
                nodes, _ = contribution_scope(cfg, plugin)
                rows, _ = handoff_manual(cfg, nodes, refs, lambda op, **params: dict(status="stored"))
                return [row["ref"] for row in rows]
            self.assertEqual(publish([ref]), [f"manual:sha256:{sha}#{unit}/p18-L3-L4"])
            self.assertFalse(publish([]))
            self.assertFalse(publish([dict(ref, page=15)]))
            self.assertFalse(publish([dict(ref, sha256="0"*64)]))
            plugin.routed_peripherals = ("OTHER",)
            self.assertFalse(publish([ref]))
            plugin.routed_peripherals = ()
            plugin.group_scopes = [dict(group="UNIT0")]
            self.assertFalse(publish([ref]))
            plugin.group_scopes = []
            active[other]["pages"] = [[18,29]]
            atomic_json(catalog/"active.json", active)
            self.assertFalse(publish([ref]))

    def test_broad_citation_uses_only_unique_evidence_in_the_delivered_range(self):
        blocks = [dict(start=2,end=3),dict(start=5,end=5)]
        lines = {1:"Modes",2:"Under a valid clock, ALPHA and BETA preserve the captured state.",
                 3:"Unless sleep is active, a transfer is started.",4:"Other case",
                 5:"GAMMA and DELTA use the fast clock.",6:"Clock status register: COUNTER."}
        def locate(answer, start=1, end=6, source=lines):
            return match_wide_citation(blocks,dict(start=start,end=end),answer,source)
        self.assertEqual(locate("这次要核对 ALPHA 和 BETA。"),blocks[0])
        self.assertEqual(locate('手册说 “preserve the captured state” 。'),blocks[0])
        for text in ("先核对 ALPHA。", "ALPHA 需要核对。BETA 也要查。", "ALPHA 和 COUNTER",
                     "ALPHA、BETA。另一项是 GAMMA、DELTA。", "见 D:/src/ALPHA/BETA.h"):
            self.assertIsNone(locate(text))
        self.assertIsNone(locate("ALPHA 和 BETA",start=3))
        self.assertIsNone(locate("ALPHA 和 BETA",source=lines | {6:"appendix ALPHA BETA"}))
        self.assertIsNone(locate("ALPHA 和 BETA",source={i:s for i,s in lines.items() if i!=3}))

    def test_pdf_markdown_span_is_bound_to_delivered_lines_and_version(self):
        with TemporaryDirectory(dir=ROOT/".local/tmp") as folder:
            path = Path(folder)/"manual.pdf"
            path.write_bytes(b"frozen document")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            reads = {str(path):[dict(sha256=digest, page=18, start=5, end=14)]}
            address = path.as_posix()
            via_link = answer_file_citations(f"[手册，第 7–11 行](<{address}#page=18>)", reads, {}, ".pdf")
            explicit = answer_file_citations(f"[手册](<{address}#page=18:L7-L11>)", reads, {}, ".pdf")
            self.assertEqual(via_link, explicit)
            self.assertEqual([(r["page"], r["start"], r["end"]) for r in explicit], [(18, 7, 11)])
            outside_read = f"[手册](<{address}#page=18:L7-L16>)"
            self.assertEqual(answer_file_citations(outside_read, reads, {}, ".pdf"), [])
            path.write_bytes(b"another edition")
            self.assertEqual(answer_file_citations(f"[出处](<{address}#page=18:L7-L11>)", reads, {}, ".pdf"), [])

    def test_fileless_reader_sees_its_pinned_original_in_both_read_paths(self):
        node = "example.unit"
        identity = node + "/manual/manual.pdf"
        sha = "f" * 64
        locator = "manual:sha256:" + sha + "#" + identity + "/p18-L7-L11"
        quote = "Only when a transfer is armed will the timer start."
        card = dict(source_ref=locator, verification_scope="versioned_manual",
                    knowledge_state="reviewed", version=1,
                    verification=dict(title="Example Design Manual",context_lines=[4,5]),
                    proposal=dict(id="a", node=node, quote=quote, claim="manual excerpt"))
        class Store:
            def ask(self, op, **args):
                if op == "lookup":
                    return []
                assert op == "current"
                return {"proposals":[card]}
        cfg = dict(project="sample",peripherals={node:"UNIT"},manual_pins={identity:sha})
        entries = ProjectPlugin(cfg, Store().ask).begin_nodes("timer", [node])
        self.assertIn(quote, entries["a"]["text"])
        self.assertIn("Example Design Manual", entries["a"]["text"])
        self.assertIn("上下文第 4–5 行", entries["a"]["text"])
        self.assertIn(locator, context(cfg, entries))
        with TemporaryDirectory(dir=ROOT/".local/tmp") as folder:
            self.assertEqual(search(cfg, Store(), node, "timer", Path(folder), "agent")["records"], entries)
        for changed in ({identity:"e"*64}, {}, {identity.replace(node,"another.node"):sha}):
            self.assertFalse(ProjectPlugin(dict(cfg, manual_pins=changed), Store().ask).begin_nodes("timer", [node]))
        card["version_conflict"] = True
        self.assertFalse(ProjectPlugin(cfg, Store().ask).begin_nodes("timer", [node]))

    def test_composite_card_keeps_each_page_and_rejects_mismatched_proof(self):
        from manual_handoff import manual_card
        identity = "chip.port/manual/design.pdf"
        digest = "e"*64
        segments = [[8,3,5],[9,4,8]]
        ref = f"manual:sha256:{digest}#{identity}/p8-L3-L5+p9-L4-L8"
        card = dict(source_ref=ref,knowledge_state="reviewed",version=1,
                    verification=dict(file="Design manual",segments=segments),
                    proposal=dict(quote="Condition.\nException."))
        def render():
            return manual_card(card,"chip.port",{identity:digest})
        shown=render()
        self.assertEqual(shown["manual"]["segments"],segments)
        self.assertIn("第 8 页，正文第 3–5 行",shown["text"])
        self.assertIn("第 9 页，正文第 4–8 行",shown["text"])
        self.assertIn("Condition.\nException.",shown["text"])
        card["verification"]["segments"] = [[8,3,5]]
        self.assertIsNone(render())


if __name__ == "__main__":
    unittest.main()
