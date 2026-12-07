"""The display of uncommitted SVD excerpts must not change what an author can cite."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"adapters/project"))
from project_plugin import material_preview


class MaterialPreviewTests(unittest.TestCase):
    def setUp(self):
        self.path = str(Path(__file__).resolve().with_name("controller.svd"))
        self.cfg = dict(svd_file=self.path, source="svd:sha256:test")
        refs = {"CTRL.MODE.ENABLE": "模式开关", "CTRL.RESULT.DATA": "虚拟通道的结果",
                "CTRL.SEQ.INTERRUPT": "当前中断状态"}
        self.entries = {key: dict(kind="local", ref=self.cfg["source"]+"#"+key, text=desc)
                        for key,desc in refs.items()}
        self.entries.update(saved=dict(kind="knowledge"), conflict=dict(kind="conflict"),
                            group=dict(kind="local", group="instances", ref=self.cfg["source"]+"#shared"))

    def test_narrows_only_uncommitted_excerpts_and_preserves_other_requests(self):
        found = material_preview(self.cfg, self.entries, "请核实 MODE，同时查虚拟通道的结果。", [self.path])
        self.assertEqual(set(found), {"CTRL.MODE.ENABLE", "CTRL.RESULT.DATA", "saved", "conflict", "group"})
        self.assertIn("CTRL.SEQ.INTERRUPT", self.entries)

    def test_abstract_question_or_optional_source_preserves_the_original_window(self):
        for task, required in (("哪些状态需要检查？", [self.path]), ("核实 MODE", [])):
            self.assertIs(material_preview(self.cfg, self.entries, task, required), self.entries)


if __name__ == "__main__":
    unittest.main()
