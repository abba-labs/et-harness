"""Find keeps its first hit and can deliver a uniquely titled PDF section in the same response."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"adapters/project"))
from project_files import audit_reads, read_lines, verified_citation


class OutlineSearch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT/".local/tmp")
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name, "guide.pdf").resolve())
        self.build()

    def build(self, *, duplicate=False, bookmarks=True, printed=True):
        with pymupdf.open() as doc:
            pages = [
                ["Introduction", "Later sections describe the detection sequence."],
                ["1 Device", "1.1 "+("Detection sequence" if printed else "First heading"), "Enable the diagnostic."],
                ["Only one input may be active.", "1.2 Recovery", "Restart the receiver."],
                ["2 Second device", "2.1 Detection sequence", "Another procedure applies."],
            ]
            for texts in pages:
                page = doc.new_page()
                for i, text in enumerate(texts):
                    page.insert_text((50,60+14*i),text)
            if bookmarks:
                toc = [[1,"1 : Device",2], [2,"1.1 : Detection sequence",2], [2,"1.2 : Recovery",3]]
                if duplicate:
                    toc += [[1,"2 : Second device",4],[2,"2.1 : Detection sequence",4]]
                doc.set_toc(toc)
            Path(self.path).write_bytes(doc.tobytes())

    def find(self, **options):
        args = dict(path=self.path,find="detection sequence",count=30)
        args.update(options)
        return read_lines(args,[self.path])

    def audited(self, reply):
        item=dict(type="mcp_tool_call",server="project_files",tool="read_lines",
                  arguments=dict(path=self.path,find="detection sequence"),
                  result=dict(content=[dict(type="text",text=json.dumps(reply))]))
        return audit_reads([self.path],[dict(type="item.completed",item=item)])

    def test_returned_lines_are_evidence(self):
        reply=self.find()
        self.assertEqual(reply["page"],1)
        section,=reply["matching_sections"]
        self.assertEqual(section["section"],["1 : Device","1.1 : Detection sequence"])
        excerpts=section["excerpts"]
        self.assertEqual([e["page"] for e in excerpts],[2,3])
        self.assertIn("Only one input",excerpts[1]["lines"][0][1])
        self.assertFalse(any("1.2 Recovery" in s for e in excerpts for _,s in e["lines"]))
        reads=self.audited(reply)
        for e in excerpts:
            found = verified_citation(e["citation"],reads,{})
            self.assertEqual((found["page"],found["start"],found["end"]),(e["page"],e["start"],e["end"]))

    def test_no_evidence_for_missing_ambiguous_or_short_response(self):
        self.assertNotIn("excerpts", self.find(count=1)["matching_sections"][0])
        self.assertNotIn("excerpts", self.find(find="detection")["matching_sections"][0])
        self.build(duplicate=True)
        suggestions=self.find()["matching_sections"]
        self.assertEqual(len(suggestions),2)
        self.assertTrue(all("excerpts" not in s for s in suggestions))
        self.assertFalse(verified_citation(self.path+"#page=3:L1",self.audited(self.find()),{}))
        self.build(printed=False)
        self.assertNotIn("excerpts",self.find()["matching_sections"][0])
        self.build(bookmarks=False)
        self.assertNotIn("matching_sections",self.find())

    def test_evidence_rejects_forged_or_out_of_bounds_excerpts(self):
        result=self.find()
        for mode in ("same_location_wrong_text","bad_line","different_file","outside_page","missing_row","different_edition"):
            with self.subTest(mode=mode):
                reply=deepcopy(result)
                x=reply["matching_sections"][0]["excerpts"][1]
                if mode=="same_location_wrong_text":
                    x["lines"]=[(x["start"],"All inputs may be active.")]
                elif mode=="bad_line":
                    x["start"]=x["end"]=999
                    x["lines"]=[(999,"Only one input may be active.")]
                    x["citation"]=self.path+"#page=3:L999-L999"
                elif mode=="different_file":
                    x["citation"]=self.path+"else.pdf#page=3:L1-L1"
                elif mode=="outside_page":
                    x["page"]=20
                elif mode=="missing_row":
                    x["lines"]=[]
                else:
                    reply["sha256"]="1"*64
                self.assertNotIn(3,[r["page"] for r in self.audited(reply)[self.path]])


if __name__=="__main__":
    unittest.main(verbosity=2)
