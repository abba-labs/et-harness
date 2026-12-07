"""Regression checks for complete terminal examples and the unused local source window."""
from pathlib import Path
import sys
import unittest

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"adapters/project"))
from manual_examples import example_statement, full_example_selected, terminal_example, title_confirms_part
from project_plugin import add_named_sources


class TerminalExampleTests(unittest.TestCase):
    def setUp(self):
        self.doc = pymupdf.open()
        self.addCleanup(self.doc.close)
        header = "ZX4932 Configuration Guide"
        for body in (["Contents"], ["2.3 Trigger example", "void configure(void)", "{", "Setup(&item);"],
                     ["item.source = MUX_SIGNAL_BLUE;", "item.destination = MUX_SIGNAL_GREEN;",
                      "Apply(&item);", "}", "Only when the input is stable."]):
            page = self.doc.new_page()
            page.insert_text((50, 36), header)
            for i, line in enumerate(body):
                page.insert_text((50, 90+i*22), line)
            page.insert_text((50, 795), "Copyright Device Vendor")
        self.doc.set_toc([[1, "1 Contents", 1], [1, "2.3 Trigger example", 2]])
        self.pages = {p: self.doc[p-1].get_text(sort=True).splitlines() for p in (2, 3)}

    def example(self):
        return terminal_example(self.pages, self.doc.get_toc(), self.doc)

    def test_exact_references_keep_condition_and_edition(self):
        parts, fragments, meta = self.example()
        self.assertEqual(parts[0][0], 2)
        self.assertIn("Only when the input is stable.", fragments[-1])
        self.assertTrue(title_confirms_part("ZX4932 guide AN0003", meta["part"]))
        self.assertFalse(title_confirms_part("ZX4932 and ZX4933", meta["part"]))
        receipts = [dict(path="guide.pdf", sha256="digest", page=p, start=lo, end=hi)
                    for p,lo,hi in meta["required"]]
        seen = {("guide.pdf", "digest", p):dict(enumerate(lines, 1)) for p,lines in self.pages.items()}
        def selected(refs):
            return full_example_selected(meta, refs, "SIGNAL_BLUE and SIGNAL_GREEN", seen, "guide.pdf", "digest")
        self.assertTrue(selected(receipts))
        self.assertFalse(selected(receipts[:-1]))
        receipts[-1]["end"] -= 1
        self.assertFalse(selected(receipts))

    def test_nonlayout_drawing_cannot_substitute_for_body_text(self):
        self.doc[2].draw_line((80, 315), (180, 360))
        self.assertIsNone(self.example())

    def test_single_assignment_survives_without_unread_context(self):
        parts, fragments, meta = self.example()
        page = 3
        line = next(i for i, text in enumerate(self.pages[page], 1) if "MUX_SIGNAL_BLUE" in text)
        value = self.pages[page][line-1].strip()
        key = ("guide.pdf", "digest", page)
        receipt = dict(path=key[0], sha256=key[1], page=page, start=line, end=line)
        seen = {(key[0], key[1], p): dict(enumerate(lines, 1)) for p, lines in self.pages.items()}

        def select(ref, observed):
            return example_statement(meta, parts, fragments, [ref], "用了蓝色信号", observed, *key[:2])

        self.assertEqual(select(receipt, seen), ((page, line, value), [[page, line, line]]))
        self.assertEqual(select(receipt, {key: {line: value}}), ((page, line, value), []))
        self.assertIsNone(select(receipt, {key: {line: "item.source = OTHER;"}}))
        self.assertIsNone(select(dict(receipt, sha256="other-edition"), seen))
        self.assertIsNone(select(dict(receipt, path="other.pdf"), seen))

    def test_only_a_unique_whole_named_definition_can_use_spare_capacity(self):
        row = dict(text="Only when the input is stable.", code_span={"symbol":"configure"})
        cases = [("configure", [("a",row)], 60, True), ("reconfigure", [("a",row)], 60, False),
                 ("configure", [("a",row),("b",row)], 60, False), ("configure", [("a",row)], 5, False)]
        for task, rows, budget, allowed in cases:
            with self.subTest(task=task, budget=budget, rows=len(rows)):
                selected = {"manual": {"text":"Do not arm until ready."}}
                add_named_sources(selected, rows, task, 2, budget)
                self.assertEqual(selected.get("a"), row if allowed else None)
                self.assertEqual(selected["manual"]["text"], "Do not arm until ready.")


if __name__ == "__main__":
    unittest.main()
