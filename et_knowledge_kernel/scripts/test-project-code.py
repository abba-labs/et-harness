"""Regressions for source selection and bounded context used in versioned code handoffs."""
from pathlib import Path
import hashlib
import json
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"adapters/project"))
from code_sources import MACRO_INDEX, SOURCE_MACRO_INDEX, cited_code, function_evidence_refs, function_spans, header_constants, register
from project_plugin import ProjectPlugin, relevant
from run_codex import contribution_scope
from intake_scope import declaration_lookup, definition_choices


class CodeSourcesTest(unittest.TestCase):
    def test_first_function_reference_requires_unique_body_and_complete_pinned_reads(self):
        with tempfile.TemporaryDirectory(dir=ROOT/".local/tmp") as tmp:
            path=Path(tmp)/"driver.c"
            path.write_text("int sample(void) {\n return 42;\n}\n#if X\nint dup(void) {return 0;}\n"
                            "#else\nint dup(void) {return 1;}\n#endif\n",encoding="utf8")
            sha=hashlib.sha256(path.read_bytes()).hexdigest()
            identity="chip.ip/driver/driver.c"
            catalog=Path(tmp)/"registered"
            pins=register(catalog,[dict(node="chip.ip",kind="driver",name=path.name,path=path,sha256=sha)])
            cfg=dict(code_pins=pins,code_catalog=str(catalog))
            prefix=f"code:sha256:{sha}#{identity}/"
            key=prefix+"sample"
            def resolve(keys, ranges, nodes=("chip.ip",)):
                reads={str(path):[dict(sha256=sha,start=a,end=b) for a,b in ranges]}
                return function_evidence_refs(cfg,nodes,keys,reads,{})
            found=resolve([key],[(3,3),(1,2)])
            self.assertEqual(found,{key:[dict(path=str(path),sha256=sha,start=1,end=3)]})
            self.assertEqual([k for k,_ in cited_code(cfg,["chip.ip"],"sample",found[key])],[key])
            for case,keys,ranges in [
                    ("wrong version",[key.replace(sha,"0"*64)],[(1,8)]),
                    ("wrong owner",[key.replace("chip.ip","other.ip")],[(1,8)]),
                    ("ambiguous conditional definitions",[prefix+"dup"],[(1,8)]),
                    ("unqualified name",["sample"],[(1,8)]),
                    ("one unread line",[key],[(1,1),(3,8)])]:
                with self.subTest(case=case):
                    self.assertEqual(resolve(keys,ranges),{})
            cfg["code_pins"]={**pins,"chip.other/driver/driver.c":sha}
            self.assertEqual(resolve([key],[(1,8)],("chip.ip","chip.other")),{})
            cfg["code_pins"]=pins
            path.write_text("int sample(void) {return 0;}\n",encoding="utf8")
            self.assertEqual(resolve([key],[(1,8)]),{})

    def test_dependencies_follow_pinned_includes_and_use_only_expanded_tokens(self):
        with tempfile.TemporaryDirectory(dir=ROOT/".local/tmp") as temp:
            folder=Path(temp)
            sources={"chip.h": '#ifndef CHIP_H\n#define CHIP_H\n#include "constants.h"\n'
                       '#define CHECK(x) ((x) <= LIMIT)\n#endif\n',
                     "constants.h": "#define LIMIT 17U\n#define UNUSED 9U\n",
                     "other.h": "#define OTHER 7\n",
                     "driver.c": '#include "chip.h"\n#define FIRST(x,y) x\n#define STR(x) #x\n'
                       '#define MIXED 1\n#undef MIXED\n#define MIXED 2\n#define FN(x) (x)\n'
                       'int sample(int x) {\n// UNUSED\nchar *s = "UNUSED";\nSTR(UNUSED);\n'
                       '#if BOARD\nuse(UNUSED);\n#endif\n'
                       'return FIRST(CHECK(x),UNUSED) + MIXED + AFTER + OTHER;\n}\n'
                       '#define AFTER 3\nvoid different(void) { use(UNUSED); }\n'}
            manifest=[]
            for name,source in sources.items():
                p=folder/name
                p.write_text(source,encoding="utf8")
                manifest.append(dict(node="chip.ip",kind="driver",name=name,path=p,sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
            catalog=folder/"catalog"
            register(catalog,manifest)
            data=json.loads((catalog/"chip.ip.macro-uses-v1.json").read_text(encoding="utf8"))
            def names(symbol):
                refs=next(refs for owner,refs in data["functions"].items() if owner.endswith("/"+symbol))
                return {r.rsplit("/",1)[1] for r in refs}
            self.assertEqual(names("sample"),{"FIRST","CHECK","LIMIT","STR"})
            self.assertEqual(names("different"),{"UNUSED"})
            self.assertTrue(all("other.h" not in r for r in data["definitions"]))

    def test_name_lookup_keeps_the_definition_and_distinguishes_a_caller_query(self):
        target = "code:sha256:version#chip.ip/driver/demo.c/enable"
        caller = "code:sha256:version#chip.ip/test/tests.c/probe"
        sources = [(target, "void enable(void) { REG = 1; }"), (caller, "void probe(void) { enable(); }")]
        answer = "enable 在 probe 中调用。"
        self.assertEqual(declaration_lookup("打开这个功能，用哪个函数？"), "function")
        self.assertIsNone(declaration_lookup("用哪个函数？这个函数会改几位？"))
        self.assertEqual(definition_choices(sources,answer,"function"), {target})
        self.assertEqual(definition_choices(sources,answer,"caller"), {caller})

    def test_unique_header_literals_and_preprocessor_boundaries(self):
        source = ("#pragma once\n#if !defined(SDK_H)\n#define SDK_H 1\n"
                  "#define ADDRESS ((0x40702000UL)) /* literal */\n#define FLAGS \\\n  012U\n"
                  "#ifdef CONFIG\n#define MAYBE 1\n#endif\n#define OLD 3\n#undef OLD\n"
                  "#define DUP 4\n#define DUP 4\n#define FN(x) 5\n#define ALIAS ADDRESS\n"
                  "#define EXPR (1+3)\n#define STRING 4 \"str\"\n"
                  "// ignored \\\n#define HIDDEN 9\n#define LAST 0\n#endif\n")
        self.assertEqual(header_constants(source), {"ADDRESS":[4,4], "FLAGS":[5,6], "LAST":[20,20]})

    def test_ambiguous_header_changes(self):
        for source in ("#if A\n#define K 1\n#else\n#define K 2\n#endif",
                       "#ifdef H\n#define K 3\n#endif",
                       "#ifndef H\n#define H\n#else\n#define K 4\n#endif",
                       "#define K 4\n#pragma pop_macro(\"K\")",
                       "#define K 4\n%:undef K",
                       "#define K 4\n#u"+ "\\\n" + "ndef K",
                       "/*\n#define K 4\n*/", "#define K 0x12 lU"):
            with self.subTest(source=source):
                self.assertNotIn("K",header_constants(source))

    def test_header_requires_cited_version_symbol_and_full_declaration(self):
        with tempfile.TemporaryDirectory(dir=ROOT/".local/tmp") as temp:
            folder = Path(temp)
            path = folder/"chip.h"
            path.write_bytes(b"#define BANK 0xffUL\n#define MODE "+b"\\\n"+b" 7U\n#define AUX 12\n")
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            catalog = folder/"catalog"
            pins = register(catalog,[dict(node="chip.ip",kind="driver",name=path.name,path=path,sha256=sha)])
            config = dict(code_catalog=catalog,code_pins=pins)
            shard = catalog/sha/"chip.ip/driver/chip.h.json"
            self.assertNotIn("integer_macros", json.loads(shard.read_text(encoding="utf8")))
            index = catalog/sha/MACRO_INDEX
            index.unlink()  # Historical registrations had only their versioned source lines.
            ref = dict(path=str(path),sha256=sha,start=1,end=2)
            def found(answer, **overrides):
                return [k.rsplit("/",1)[1] for k,_ in cited_code(config,["chip.ip"],answer,[dict(ref,**overrides)])]
            self.assertEqual(found("BANK and MODE"),["BANK"])
            self.assertEqual(found("BANK and MODE",end=4),["BANK","MODE"])
            self.assertFalse(found("only MODE",end=1))
            self.assertFalse(found("BANK",sha256="0"*64))
            self.assertFalse(found("BANK",path=str(folder/"other.h")))
            self.assertEqual(json.loads(index.read_text(encoding="utf8"))["BANK"], [1,1])

    def test_cited_callback_and_driver(self):
        text=("static void callback(void) { /* } */ }\nvoid execute(void) { callback(); }\n"
              'void unrelated(void) { puts("callback"); }\n')
        with tempfile.TemporaryDirectory(dir=ROOT/".local/tmp") as temp:
            folder=Path(temp)
            path=folder/"test.c"
            path.write_bytes(text.encode())
            sha=hashlib.sha256(path.read_bytes()).hexdigest()
            pins=register(folder/"catalog",[dict(node="chip.ip",kind="test",name="test.c",path=path,sha256=sha)])
            cfg=dict(code_pins=pins,code_catalog=folder/"catalog")
            ref=dict(path=str(path),sha256=sha,start=1,end=3)
            found=lambda answer,r: {key.rsplit("/",1)[-1] for key,_ in cited_code(cfg,["chip.ip"],answer,[r])}
            self.assertEqual(found("execute",ref),{"execute","callback"})
            self.assertEqual(found("unrelated",ref),{"unrelated"})
            self.assertEqual(found("调用方清了标志",dict(ref,start=1,end=1)),{"callback"})
            self.assertFalse(found("execute",dict(ref,sha256="0"*64)))
            self.assertFalse(cited_code(cfg,["other.ip"],"execute",[ref]))

    def test_c_file_constants_require_cited_same_file_unconditional_use(self):
        source = ("#define USED 0x3U\n#define UNUSED 9\n#define DUP 1\n#define DUP 2\n"
                  "#if OPTION\n#define CONDITIONAL 4\n#endif\n"
                  "void run(void) { int x = USED + DUP + CONDITIONAL; }\n"
                  "#if OPTION\nvoid conditional(void) { int x = USED; }\n#endif\n"
                  "void prior(void) { int x = LATER; }\n#define LATER 3\n")
        with tempfile.TemporaryDirectory(dir=ROOT/".local/tmp") as temp:
            folder=Path(temp); path=folder/"driver.c"; path.write_text(source,encoding="utf8")
            sha=hashlib.sha256(path.read_bytes()).hexdigest()
            catalog=folder/"catalog"
            pins=register(catalog,[dict(node="chip.ip",kind="driver",name=path.name,path=path,sha256=sha)])
            cfg=dict(code_pins=pins,code_catalog=catalog)
            ref=dict(path=str(path),sha256=sha,start=1,end=13)
            def found(answer, refs):
                return {k.rsplit("/",1)[1]:v for k,v in cited_code(cfg,["chip.ip"],answer,refs)}
            self.assertEqual(set(found("run USED",[ref])),{"run","USED"})
            self.assertEqual(found("run USED",[ref])["USED"],"#define USED 0x3U")
            self.assertEqual(set(found("run",[ref])),{"run"})
            self.assertEqual(set(found("run",[dict(ref,start=8,end=8)])),{"run"})
            self.assertEqual(set(found("conditional",[ref])),{"conditional"})
            self.assertEqual(set(found("prior",[ref])),{"prior"})
            self.assertFalse(found("USED",[dict(ref,start=1,end=1)]))
            self.assertFalse(found("run",[dict(ref,path=str(folder/"other.c"))]))
            (catalog/sha/SOURCE_MACRO_INDEX).unlink()
            self.assertEqual(set(found("run USED",[ref])),{"run","USED"})
            self.assertEqual(json.loads((catalog/sha/SOURCE_MACRO_INDEX).read_text(encoding="utf8"))["USED"],[1,1])
            self.assertNotIn("K",header_constants("#ifndef H\n#define H\n#define K 1\n#endif\n",allow_guard=False))

    def test_c_constants_follow_exact_unique_mentioned_member_assignments(self):
        source = ("#define FIRST 1\n#define SECOND 2\n#define THIRD 3\n#define SHARED 4\n"
                  "void one(void) { p->wanted = FIRST; p->other = SECOND; }\n"
                  "void two(void) { q->wanted = THIRD; p->shared = SHARED; }\n"
                  "void three(void) { p->shared = FIRST; }\n")
        with tempfile.TemporaryDirectory(dir=ROOT/".local/tmp") as temp:
            folder=Path(temp); path=folder/"driver.c"; path.write_text(source,encoding="utf8")
            sha=hashlib.sha256(path.read_bytes()).hexdigest(); catalog=folder/"catalog"
            pins=register(catalog,[dict(node="chip.ip",kind="driver",name=path.name,path=path,sha256=sha)])
            cfg=dict(code_pins=pins,code_catalog=catalog)
            refs=[dict(path=str(path),sha256=sha,start=1,end=7)]
            def found(answer):
                return {k.rsplit("/",1)[1] for k,_ in cited_code(cfg,["chip.ip"],answer,refs)}
            self.assertEqual(found("one two p->wanted"),{"one","two","FIRST"})
            self.assertEqual(found("one two q->wanted"),{"one","two","THIRD"})
            self.assertEqual(found("one two p->other"),{"one","two","SECOND"})
            self.assertEqual(found("one two p->shared"),{"one","two"})
            self.assertEqual(found("one two wanted"),{"one","two"})
            self.assertEqual(found("one two SECOND"),{"one","two","SECOND"})

    def test_duplicate_preprocessor_definitions_with_same_name_are_ambiguous(self):
        self.assertEqual(function_spans("#if A\nvoid op(void){}\n#else\nvoid op(void){}\n#endif\n"),{})

    def test_source_only_routing_requires_one_pinned_code_identity(self):
        with tempfile.TemporaryDirectory(dir=ROOT/".local/tmp") as temp:
            folder = Path(temp)
            path = folder/"driver.c"
            path.write_bytes(b"void run(void) { start(); }\n")
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            manifest = dict(kind="driver", name=path.name, path=path, sha256=sha)
            cfg = dict(code_catalog=folder/"catalog", peripherals={"chip.a":"A", "chip.b":"B"})
            ref = dict(path=str(path), sha256=sha, start=1, end=1)
            plugin = ProjectPlugin(cfg, None)
            def locate(refs):
                nodes, source_only = contribution_scope(cfg, plugin)
                return [key for key, _ in cited_code(cfg, nodes, "run", refs, source_only=source_only)]
            cfg["code_pins"] = register(cfg["code_catalog"], [dict(manifest, node="chip.a")])
            self.assertEqual(locate([ref]), [f"code:sha256:{sha}#chip.a/driver/driver.c/run"])
            self.assertFalse(locate([]))
            self.assertFalse(locate([dict(ref, path="other.c")]))
            self.assertFalse(locate([dict(ref, sha256="0"*64)]))
            plugin.routed_peripherals = ("B",)
            self.assertFalse(locate([ref]))
            plugin.routed_peripherals = ()
            plugin.group_scopes = [dict(group="A0")]
            self.assertFalse(locate([ref]))
            plugin.group_scopes = []
            cfg["code_pins"] = register(cfg["code_catalog"], [dict(manifest, node=node) for node in cfg["peripherals"]])
            self.assertFalse(locate([ref]))
            plugin.routed_peripherals = ("B",)
            self.assertEqual(locate([ref]), [f"code:sha256:{sha}#chip.b/driver/driver.c/run"])

    def test_qualified_symbol_routing_requires_a_unique_project_scope(self):
        seen=[]
        def request(op,**params):
            if op=="lookup":
                return []
            seen.append(params["node"])
            return {"proposals":[]}
        cfg={"peripherals":{"chip.unit":"UNIT"}}
        plugin=ProjectPlugin(cfg,request)
        plugin.begin("UNIT_3 做了什么？")
        self.assertEqual(seen,["chip.unit"])
        seen.clear()
        plugin.begin("SUBUNIT_3")
        self.assertFalse(seen)
        cfg["peripherals"]["other.unit"]="UNIT"
        plugin.begin("UNIT_3")
        self.assertFalse(seen)

    def test_case_suffix_does_not_consume_space_for_an_unrelated_numeric_match(self):
        def row(key,text):
            return key,dict(ref="code:sha256:abc#n/driver/f.c/"+key,text=text)
        rows=[row("a","void UNIT_3(void) { handle(); }"),row("b","void helper(void){ return 3; }"+" "*100),
              row("c","void handle(void){ clear(); }"),row("d","void clear(void){ REG=1; }")]
        selected=relevant(rows,"UNIT_3 的中断处理",12,170)
        self.assertEqual(set(selected),{"a","c","d"})


if __name__=="__main__":
    unittest.main()
