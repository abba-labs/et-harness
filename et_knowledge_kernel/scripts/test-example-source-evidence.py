"""Separate evidence for a broad citation from unrelated neighboring C code."""
import hashlib
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"adapters/project"))
from code_sources import cited_code, register
from project_files import file_evidence_refs


class Examples(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=ROOT/".local/tmp")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sources = []

    def add(self,name,text,role="test"):
        path = self.root/name
        path.write_bytes(text.encode())
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self.sources.append(dict(node="chip.ip",kind=role,name=name,path=path,sha256=digest))
        return dict(path=str(path),sha256=digest,start=1,end=len(text.splitlines()))

    def locate(self,answer,receipts):
        catalog = self.root/"index"
        cfg = dict(code_catalog=catalog,code_pins=register(catalog,self.sources))
        return {k.rsplit("/",1)[1] for k,_ in cited_code(cfg,["chip.ip"],answer,receipts)}

    def test_selects_original_guarded_definition_not_caller_or_neighbors(self):
        r=self.add("a.c","// setup\nvoid first(void) { if (ready) { Out(0, &cfg); } }\n"
                   "void second(void) { cfg.pos=INPUT_MUX; cfg.neg=INPUT_REF; }\n"
                   "void unrelated(void) { cfg.x=INPUT_MUX; }\nvoid wrapper(void) { first(); second(); }\n")
        self.assertEqual(self.locate("调用 Out(0, &cfg)。另外选择 INPUT_MUX 及 INPUT_REF。",[r]),
                         {"first","second"})
        self.assertFalse(self.locate("INPUT_MUX\n\nINPUT_REF",[r]))
        self.assertFalse(self.locate("仅有 0 和 cfg",[r]))
        self.assertFalse(self.locate("Out(0, &cfg)",[dict(r,sha256="0"*64)]))

    def test_ambiguous_same_statements_across_files_are_skipped(self):
        body="{ cfg.a = SRC_P; cfg.b = SRC_N; Apply(0); }"
        a=self.add("a.c","// sample\nvoid first(void) "+body+"\n")
        b=self.add("b.c","// alternate\nvoid second(void) "+body+"\n")
        self.assertFalse(self.locate("选择 SRC_P 和 SRC_N，再 Apply(0)。",[a,b]))

    def test_driver_and_example_can_use_the_same_expressions(self):
        body="{ cfg.a = SRC_P; cfg.b = SRC_N; Apply(0); }"
        a=self.add("demo.c","// example\nvoid one(void) "+body+"\n")
        b=self.add("driver.c","// driver\nvoid two(void) "+body+"\n",role="driver")
        self.assertFalse(self.locate("选择 SRC_P 和 SRC_N，再 Apply(0)。",[a,b]))

    def test_continued_line_comment_is_not_an_operation(self):
        r=self.add("example.c","// top\nvoid sample(void) {\n// disabled \\\n"
                   "Apply(0);\n}\n")
        self.assertFalse(self.locate("Apply(0)",[r]))

    def test_ignored_text_conditional_code_and_partial_window(self):
        r=self.add("a.c","// scope\nvoid fn(void) {\n/* Sample(9); */\n"
                   'printf("Sample(9);");\nActual(3);\n}\n#ifdef DEBUG\n'
                   'void debug(void) { Special(1); }\n#endif\n')
        self.assertFalse(self.locate("Sample(9) 与 Special(1)",[r]))
        self.assertFalse(self.locate("Actual(3)",[dict(r,start=1,end=5)]))

    def test_labels_and_noncontiguous_ranges_require_independent_receipts(self):
        ref=self.add("test.c","a\nb\nc\nd\ne\nf\n")
        p=ref["path"]
        reads={p:[dict(ref,start=1,end=2),dict(ref,start=5,end=6)]}
        good=f"R2: {p}:1-2,5-6"
        self.assertEqual([(r["start"],r["end"]) for r in file_evidence_refs([good],reads,{})[good]],[(1,2),(5,6)])
        for label in ("[1] ", "[Appendix2]: "):
            other = label + f"{p}#L1-L2, L5-L6"
            self.assertEqual(file_evidence_refs([other],reads,{})[other],file_evidence_refs([good],reads,{})[good])
        for key in ("R2",f"R2: {p}:1-6",f"R2: {p}:1-2,3-5",f"R2: {p}:5-2"):
            self.assertFalse(file_evidence_refs([key],reads,{}))
        self.assertFalse(file_evidence_refs([good,f"R2: {p}:2"],reads,{}))
        b=self.add("b.c","x\ny\n")
        reads[b["path"]] = [b]
        pair=f"[7] {p}:1-2；{b['path']}:2"
        self.assertEqual([r["path"] for r in file_evidence_refs([pair],reads,{})[pair]],[p,b["path"]])
        self.assertFalse(file_evidence_refs([pair+'-5'],reads,{}))
        Path(p).write_text("changed",encoding="utf8")
        self.assertFalse(file_evidence_refs([good],reads,{}))


if __name__=="__main__":
    unittest.main()
