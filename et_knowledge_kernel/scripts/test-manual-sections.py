"""Check multi-page identity, citation boundaries and shared-catalog registration."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "adapters/project"))
from manual_sources import cited_passages, register
from manual_sections import page_endings


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


class ManualSectionTests(unittest.TestCase):
    def test_next_page_can_confirm_a_last_section_without_publishing_the_next_page(self):
        page = ["Reference guide", "6.1 Transfer", "", "6.1 Transfer", "", "6.1.2 Timing",
                "", "An active transfer waits for both sinks.", "", "Copyright 2025", "42"]
        following = ["Reference guide", "6.2 Control", "", "6.2 Control", "", "Control is independent."]
        outline = [(2,"6.1.2 Timing",42),(1,"6.2 Control",43)]
        def closure(next_page):
            return page_endings({42:page}, outline, lambda number: next_page if number==43 else [])
        self.assertEqual(closure(following),{42:(6,8)})
        self.assertEqual(closure(following[:3]+["Unless the output is disabled."]+following[3:]),{})
        self.assertEqual(closure([]),{})

    def setUp(self):
        temporary = TemporaryDirectory(dir=ROOT / ".local/tmp")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.catalog = self.folder / "index"
        self.path = self.folder / "guide.pdf"
        pages = [
            ["6.1 Transfer interval", "A transfer begins on the next edge."],
            ["During standby the pending transfer is lost.", "6.2 Route control",
             "The number of external routes depends on the selected configuration."],
            ["Table 31 Channel assignments", "Bits    Name    Function",
             "[7]    Route7    Enable channel seven."],
            ["Table 31 Channel assignments (continued)", "Bits    Name    Function",
             "[6]    Route6    Enable channel six.", "The reset value is zero.",
             "6.3 Independent clock", "Only the input clock selects the baud rate.",
             "6.4 Other mode", "Never enable the regulator in this mode."],
        ]
        self.lines = {}
        with pymupdf.open() as doc:
            for number, content in enumerate(pages, 1):
                page = doc.new_page()
                page.insert_text((60,40), "Peripheral Guide", fontsize=9)
                for row, text in enumerate(content):
                    page.insert_text((60,90+row*33), text, fontsize=10)
                page.insert_text((60,790), f"Copyright 2025 Component Vendor {number}", fontsize=8)
                self.lines[number] = page.get_text(sort=True).splitlines()
            doc.set_toc([[1, "6.1 Transfer interval", 1], [1, "6.2 Route control", 2],
                         [1, "6.3 Independent clock", 4], [1, "6.4 Other mode", 4]])
            doc.save(self.path)
        self.sha = hashlib.sha256(self.path.read_bytes()).hexdigest()

    def source(self, node, pages):
        return dict(node=node, name="guide.pdf", path=self.path, sha256=self.sha, pages=pages)

    def line(self, page, phrase):
        return next(i for i,text in enumerate(self.lines[page],1) if phrase in text)

    def cite(self, pins, node, page, first, last=None):
        row = dict(path=str(self.path), sha256=self.sha, page=page,
                   start=first, end=first if last is None else last)
        return cited_passages(self.catalog, pins, [node], [row])

    def test_complete_text_and_verified_margins(self):
        pins = register(self.catalog,[self.source("chip.port",[[1,4]])])
        begin = self.line(1, "6.1 Transfer")
        body = self.line(1, "A transfer")
        end = self.line(2, "standby")
        [(locator, quote)] = self.cite(pins,"chip.port",1,body,len(self.lines[1]))
        self.assertIn("+p2-",locator)
        self.assertIn("next edge.",quote)
        self.assertIn("pending transfer is lost.",quote)
        self.assertNotIn("Guide",quote)
        self.assertNotIn("6.2",quote)
        self.assertEqual(self.cite(pins,"chip.port",2,1,end),[(locator,quote)])
        self.assertFalse(self.cite(pins,"chip.port",1,begin))
        self.assertFalse(self.cite(pins,"chip.port",2,1,self.line(2,"6.2 Route")))

    def test_table_carries_configuration_and_independent_section_survives(self):
        pins = register(self.catalog,[self.source("chip.port",[[1,4]])])
        [(locator, quote)] = self.cite(pins,"chip.port",4,self.line(4,"Route6"))
        self.assertIn("+p3-",locator)
        self.assertIn("+p4-",locator)
        self.assertIn("depends on the selected configuration.",quote)
        self.assertIn("Table 31 Channel assignments",quote)
        self.assertNotIn("baud rate",quote)
        for phrase in ("(continued)", "Bits"):
            self.assertFalse(self.cite(pins,"chip.port",4,self.line(4,phrase)))
        [(single, _)] = self.cite(pins,"chip.port",4,self.line(4,"baud rate"))
        self.assertNotIn("+",single)

    def test_shared_page_independent_of_scope_order(self):
        broad = self.source("chip.port",[[1,4]])
        narrow = self.source("chip.other",[[4,4]])
        catalogs = []
        for n, sources in enumerate(([broad,narrow],[narrow,broad])):
            self.catalog = self.folder / str(n)
            pins = register(self.catalog,sources)
            self.assertEqual(len(self.cite(pins,"chip.port",4,self.line(4,"Route6"))),1)
            self.assertFalse(self.cite(pins,"chip.other",4,self.line(4,"Route6")))
            catalogs.append(read(self.catalog/"active.json"))
        self.assertEqual(catalogs[0],catalogs[1])
        self.assertFalse(catalogs[0]["chip.other/manual/guide.pdf"]["bundles"])

    def test_shrunk_scope_cannot_publish_old_continuation(self):
        source = self.source("chip.port",[[1,4]])
        register(self.catalog,[source])
        source["pages"] = [[1,2],[4,4]]
        pins = register(self.catalog,[source])
        self.assertFalse(self.cite(pins,"chip.port",4,self.line(4,"Route6")))
        self.assertEqual(len(self.cite(pins,"chip.port",2,self.line(2,"standby"))),1)

    def test_reregistration_preserves_retired_bare_locations(self):
        src=self.source("chip.port",[[1,4]])
        pins=register(self.catalog,[src])
        first=read(self.catalog/"active.json")[next(iter(pins))]
        self.assertTrue(any(k.startswith("p4-") for k in first["retired"]))
        register(self.catalog,[src])
        self.assertEqual(first,read(self.catalog/"active.json")[next(iter(pins))])


if __name__ == "__main__":
    unittest.main()
