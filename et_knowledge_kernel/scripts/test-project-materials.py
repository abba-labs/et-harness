"""Fast regressions for directory scope and for rendering only provable source lines."""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "adapters/project"))
from project_files import answer_file_citations, audit_reads, read_lines, task_materials, required_materials, verified_citation
import json


class ProjectMaterialsTest(unittest.TestCase):
    def test_named_optional_and_required_materials_are_distinct(self):
        a,b=self.resources
        for task,expected in [
            (f"材料可按需参考。\n`{a}`\n`{b}`",set()),
            (f"请逐一核对下列资料。\n`{a}`\n`{b}`",{a,b}),
            (f"必读 `{a}`，`{b}` 仅供参考",{a}),
            (f"阅读 `{self.folder}/`，`{b}` 可选",{a}),
        ]:
            self.assertEqual(required_materials(task,self.workspace,self.resources)[0],expected)

    def test_compare_list_distinguishes_required_sources_from_reference_material(self):
        a,b=self.resources
        for task,expected in [
            (f"对照所列两份资料，说明参数。\n`{a}`\n`{b}`",{a,b}),
            (f"请对照 `{a}`，`{b}` 仅供参考",{a}),
            (f"按需对照所列两份资料。\n`{a}`\n`{b}`",set()),
            (f"资料供对照。\n`{a}`\n`{b}`",set()),
            (f"以下给出对照实验的资料。\n`{a}`\n`{b}`",set()),
        ]:
            with self.subTest(task=task):
                self.assertEqual(required_materials(task,self.workspace,self.resources)[0],expected)

    def setUp(self):
        temp_dir = ROOT / ".local/tmp"
        temp_dir.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=temp_dir)
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name)
        self.folder = self.workspace / "IP资料 v1"
        self.folder.mkdir()
        self.source = self.folder / "timer.svd"
        self.source.write_bytes(b"first\nsecond\nthird\n")
        self.sibling = self.workspace / "sibling" / self.source.name
        self.sibling.parent.mkdir()
        self.sibling.write_bytes(self.source.read_bytes())
        self.resources = [str(self.source), str(self.sibling)]

    def test_directory_selects_its_declared_members(self):
        files, scopes = task_materials(f"请阅读 '{self.folder}/' 的资料", self.workspace, self.resources)
        self.assertEqual(files, [str(self.source)])
        self.assertEqual(scopes, {str(self.folder): files})

    def test_file_and_expression_have_no_directory_obligation(self):
        files, scopes = task_materials(f"读 '{self.source}' 并解释 \x60a/b\x60", self.workspace, self.resources)
        self.assertEqual(files, [str(self.source)])
        self.assertFalse(scopes)

    def test_unresolved_directory_is_recorded(self):
        folder = self.workspace / "missing"
        self.assertEqual(task_materials(f"读 {folder} 目录", self.workspace, []), ([], {str(folder): []}))

    def test_unquoted_known_path_with_spaces_and_separate_missing_directory(self):
        other = self.workspace / "IP资料"
        task = f"请阅读 {self.source}，然后检查 {other} 目录"
        files, folders = task_materials(task, self.workspace, self.resources)
        self.assertEqual(files, [str(self.source)])
        self.assertEqual(folders, {str(other): []})
        self.assertEqual(task_materials(f"请阅读 {self.source}", self.workspace, self.resources)[1], {})

    def test_citations_require_identity_version_and_coverage(self):
        digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        reads = {str(self.source): [dict(start=i, end=i, sha256=digest) for i in (1, 2)],
                 str(self.sibling): []}
        self.assertIsNone(verified_citation("timer.svd:1", reads, {}))
        self.assertIsNone(verified_citation(f"{self.source}:1-3", reads, {}))
        self.assertEqual(verified_citation(f"{self.source}:1-2", reads, {})["end"], 2)
        self.assertEqual(verified_citation(f"{self.source}#L1-L2",reads,{}),
                         verified_citation(f"{self.source}:1-2",reads,{}))
        self.assertIsNone(verified_citation(f"{self.source}#L1-L3",reads,{}))
        self.source.write_bytes(b"changed\n")
        self.assertIsNone(verified_citation(f"{self.source}:1", reads, {}))

    def test_plain_manual_addresses_are_unique_and_confined_to_the_read_version(self):
        pdf = self.workspace / "DDI0489F_core_guide.pdf"
        pdf.write_bytes(b"original edition")
        sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
        reads = {str(pdf):[dict(sha256=sha, page=p, start=lo, end=hi)
                           for p,lo,hi in ((294,52,56), (62,9,12))]}
        def locate(answer):
            return answer_file_citations(answer, reads, {}, ".pdf")
        direct = verified_citation(f"{pdf}#page=294:L52-L56", reads, {})
        note = "结论（手册第 294 页，6.2.5 节，52–56 行）。"
        self.assertEqual(locate(note), [direct])
        self.assertEqual(locate("[1] DDI0489F PDF，物理第 62 页，第 9–12 行；随后是示例。"),
                         [verified_citation(f"{pdf}#page=62:L9-L12", reads, {})])
        self.assertEqual(locate(f"{note}\n[出处](<{pdf.as_posix()}#page=294:L52-L56>)"), [direct])
        named = "（DDI0489F_core_guide.pdf，第 294 页，52 至 56 行）"
        self.assertEqual(locate(named), [direct])
        for unsupported in (
            "（手册第 294 页）", "（52–56 行）", "（手册第 294 页）。另见 52–56 行",
            "（手册第 294 页）\n（52–56 行）", "（手册第 294 页，别的资料 52–56 行）",
            "（手册第 295 页，52–56 行）", "（手册第 294 页，51–56 行）",
            "（手册第 294 页，56–52 行）", "（手册第 294 页，52–57 行）",
            "（手册第 294 页，63 页，52–56 行）", "（SVD 第 294 页，52–56 行）",
            "（elsewhere.pdf 第 294 页，52–56 行）", "（UNRELATED99 PDF 第 294 页，52–56 行）",
            "（手册印刷第 294 页，52–56 行）", "页码按书内编号（手册第 294 页，52–56 行）。",
            "[（手册第 294 页，52–56 行）](<other.pdf#page=294>)",
        ):
            with self.subTest(unsupported=unsupported):
                self.assertEqual(locate(unsupported), [])
        other = self.workspace / "other.pdf"
        other.write_bytes(b"another manual")
        reads[str(other)] = []
        self.assertEqual(locate(note), [])  # A second named PDF was never read.
        self.assertEqual(locate(named), [direct])
        other_sha = hashlib.sha256(other.read_bytes()).hexdigest()
        reads[str(other)].append(dict(sha256=other_sha, page=294, start=52, end=56))
        self.assertEqual(locate(note), [])
        self.assertEqual(locate(named), [direct])
        reads[str(pdf)].clear()
        self.assertEqual(locate(named), [])
        reads[str(pdf)].append(dict(sha256=sha, page=294, start=52, end=56))
        pdf.write_bytes(b"changed edition")
        self.assertEqual(locate(named), [])

    def test_pdf_read_and_citation_are_physical_page_local_and_content_bound(self):
        import pymupdf
        pdf = self.workspace/"registers.pdf"
        with pymupdf.open() as doc:
            for title in ("CTRL overview", "CTRL field table"):
                page = doc.new_page()
                page.insert_text((40,60),title)
            page.insert_text((40,85),"FIELD_X 1 enables")
            doc.save(pdf)
        files = [str(pdf)]
        args = dict(path=files[0],find="FIELD_X",count=1)
        row = read_lines(args,files)
        self.assertEqual(row["page"],2)
        number = row["start"]
        event = dict(type="item.completed",item=dict(type="mcp_tool_call",server="project_files",
                     tool="read_lines",status="completed",arguments=args,
                     result=dict(content=[dict(type="text",text=json.dumps(row))])))
        reads = audit_reads(files,[event])
        self.assertEqual(verified_citation(row["matched_citation"],reads,{})["start"],number)
        self.assertEqual(verified_citation(f"{pdf}#page=2",reads,{})["page"],2)
        for key in (f"{pdf}#page=1:L{number}", f"{pdf}#page=2:L1-L{number}",f"{pdf}:{number}"):
            self.assertIsNone(verified_citation(key,reads,{}))
        pdf.write_bytes(pdf.read_bytes()+b"\n")
        self.assertIsNone(verified_citation(row["citation"],reads,{}))


if __name__ == "__main__":
    unittest.main()
