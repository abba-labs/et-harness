"""A real PDF example boundary closes the preceding prose without changing line locators."""
from pathlib import Path
import sys
import unittest

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "adapters/project"))
from manual_sources import indexed_page


def example_page(style="bold", indent=138, code=True, repeated=False, complete=True):
    with pymupdf.open() as doc:
        page = doc.new_page()
        def put(x, y, value, font="helv"):
            page.insert_text((x, y), value, fontname=font, fontsize=10)
        put(50, 30, "Peripheral circuits")
        put(55, 70,"7.1 Data transfer")
        put(90, 103, "With a valid transfer grant the result becomes visible.")
        put(90, 117, "During sleep the result is retained instead" + ("." if complete else ","))
        put(90, 144, "Inspecting a transfer", "hebo" if style=="bold" else "helv")
        if style=="mixed":
            put(190, 144, "status", "hebo")
        put(indent, 157, "The following diagnostic captures a sample transfer.")
        put(indent, 169, "Its output is sent to the port.")
        if code:
            put(70, 201, "LOAD RX, [control]", "cour")
            put(70, 213, "STORE RX, [debug]", "cour")
        if repeated:
            put(90, 255, "Inspecting a transfer", "hebo")
        return indexed_page(page)["passages"]


class ExampleLayoutTest(unittest.TestCase):
    def test_attached_example_heading_closes_the_conditional_paragraph(self):
        passages = example_page()
        self.assertEqual(list(passages), ["L6-L7"])
        body = passages["L6-L7"]
        self.assertEqual(body["anchors"], [[6,7]])
        self.assertEqual(body["context"], [4,5])
        self.assertEqual(body["quote"], "7.1 Data transfer\nWith a valid transfer grant the result becomes visible. "
                                       "During sleep the result is retained instead.")

    def test_ambiguous_and_open_boundaries_stay_unpublished(self):
        for settings in ({"style":"regular"}, {"style":"mixed"}, {"indent":90},
                         {"code":False}, {"complete":False}):
            with self.subTest(settings=settings):
                self.assertFalse(example_page(**settings))

    def test_repeated_title_text_alone_cannot_locate_the_split(self):
        self.assertNotIn("L6-L7", example_page(repeated=True))


if __name__ == "__main__":
    unittest.main()
