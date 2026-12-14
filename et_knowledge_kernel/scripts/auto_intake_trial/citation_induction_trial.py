"""Learn citation templates on historical recoveries. No production routes are modified."""
from pathlib import Path
import hashlib
import json
import re
from tempfile import TemporaryDirectory
from time import perf_counter

from citation_induction import ROOT, apply, induce, parts, resolver, read_json
from code_sources import cited_code, function_evidence_refs, function_spans, register
from project_files import answer_file_citations, verified_citation

TESTS = ROOT / ".local/tests"
OUT = TESTS / "feedback-induction"
TRAIN = [
    ("acmp0", "auto-intake-20261129-105311/acmp_h-1/A"),
    ("xbar", "auto-intake-final-20261129-110243/xbar_key-2/A"),
    ("can0", "demand-61fb4f8a/can-names-1-plain/A"),
    ("can0", "demand-61fb4f8a/can-warning-2-plain/A"),
]
TRANSFER = [
    "automatic-macro-handoff-20261204/AXIDMA/run-7b44c0/A",
    "automatic-macro-handoff-20261204/PTIMER/run-555aa8/A",
    "fact-policy-20261207/fsi/run-9530738a/A",
    "feedback-location-20261204/holdout/baseline-retry-1/A",
    "feedback-transfer-20261204/trial-fffbdb1d/A",
    "phase2-code-holdout-20261129/nvic-priority/final/A",
    "phase2-integrated-20261129/wdg/approved/A",
    "phase2-integrated-20261129/etimer-div/final/A",
]
SYS = TESTS / "demand-61fb4f8a/sys-clock-2-plain/A"
MODEL = "gpt-6.1-terra"
EQ = Path("D:/lihuan/vibe_code/code/SDK/git/6003/et6003-verification/DFP")
EQ_FILES = [EQ/"Drivers/ET6x_Driver/Src/et6x_eqep.c", EQ/"Test/FPGATest/EQEP/eqep.c"]
EQ_TASK = ("请结合这版 ET6003 EQEP 的驱动和 FPGA 测试代码，帮我核查 25 号用例。"
           "单元定时器的周期和使能是怎么设置的？只调用加载周期的接口能代替启动吗？"
           "中断处理过程中关闭定时器、清中断和检查位置的顺序是什么，期望读到多少？给出可复查的依据。")
EQ_QUESTION = ("ET6003 EQEP 用例 25 的定时周期传了多少，启用时按什么顺序写哪些寄存器，"
               "换成只加载周期的函数有什么差别？中断里按什么顺序做什么检查？能确认板上通过了吗？")
SYS_QUESTION = ("ET6801 的 SYSC 驱动怎样选择系统计数器的时钟？请给出实际函数、"
                "参数检查和寄存器写入方式，说明这版函数体本身能不能证明板上已经生效。")


def save(p, obj):
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2)+"\n", encoding="utf8")


def check(ok, detail):
    if not ok:
        raise ValueError(detail)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def config(folder, node, paths):
    catalog = folder / "code"
    pins = register(catalog, [dict(path=p, name=p.name, node=node, kind=kind, sha256=sha(p))
                              for p, kind in paths])
    return dict(code_catalog=str(catalog), code_pins=pins)


def examples(folder):
    # The label comes from a separate file:line link in the original answer, not the failed key.
    pairs = []
    for ip, name in TRAIN:
        root = TESTS/name
        result, submitted = read_json(root/"result.json"), read_json(root/"submission.json")
        reads = result["file_reads"]
        node = "et6801."+ip
        cfg = config(folder/ip, node, [(Path(p), "driver") for p in reads if p.endswith(".c")])
        physical = answer_file_citations(submitted["answer"], reads, {}, ".c", desktop_paths=True)
        recovered = dict(cited_code(cfg, [node], submitted["answer"], physical))
        if len(recovered) != 1:
            continue
        ref, = recovered
        if not function_evidence_refs(cfg, [node], [ref], reads, {}):
            continue
        for row in result["handoff"]:
            if row["status"] == "unknown_citation" and row["key"] in submitted["evidence"]:
                pairs.append((row["key"], ref))
    return pairs


def train():
    start = perf_counter()
    with TemporaryDirectory(dir=OUT) as tmp:
        pairs = examples(Path(tmp))
    candidates = induce(pairs)
    # Rotate to the next distinct file. Keep the keys and number of attempts unchanged.
    shuffled = [(key, next(r for _, r in pairs[i+1:]+pairs[:i] if parts(r)["node"] != parts(ref)["node"]))
                for i, (key, ref) in enumerate(pairs)]
    controls = dict(empty=induce([]), mismatched=induce(shuffled), learned=candidates,
                    fixed_one={"{symbol}": 1}, fixed_two={"{symbol}": 1, "{file}:{symbol}": 1})
    return dict(pairs=pairs, programs=controls, build_ms=round((perf_counter()-start)*1000, 3))


def positives(path):
    result = read_json(path/"result.json")
    reads = result["file_reads"]
    for row in result["handoff"]:
        ref = row["key"]
        if row["status"] != "linked" or not ref.startswith("code:sha256:"):
            continue
        f = parts(ref)
        if not f["file"].endswith(".c") or f["symbol"] not in result["answer"]:
            continue
        for file in reads:
            p = Path(file)
            if p.name != f["file"] or not p.is_file() or sha(p) != f["sha"]:
                continue
            lines = p.read_text(encoding="utf-8-sig").splitlines()
            span = function_spans("\n".join(lines)).get(f["symbol"])
            if not span or not verified_citation(f"{p}:{span[0]}-{span[1]}", reads, {}):
                continue
            yield p, ref, f, span, "\n".join(lines[span[0]-1:span[1]]), result
            break


def trial(programs):
    scores = []
    with TemporaryDirectory(dir=OUT) as tmp:
        for path in TRANSFER:
            p, ref, f, span, quote, result = next(positives(TESTS/path))
            nodes = [f["node"]]
            cfg = config(Path(tmp)/nodes[0], nodes[0], [(p, f["role"])])
            a, b = span
            # Derive independent expected bodies from the previously accepted, fully read source.
            reads = {str(p): result["file_reads"][str(p)]}
            raw = f["symbol"]
            keys = [raw, p.name+":"+raw, ref]
            alt = {n: resolver(cfg, nodes, result["answer"], v) for n, v in programs.items()}
            scores.append(row := dict(node=nodes[0], ref=ref, span=span,
                                      quote_sha256=hashlib.sha256(quote.encode()).hexdigest(), arms={}))
            for label, aliases in alt.items():
                outcomes = []
                for key in keys:
                    matches = apply(cfg, nodes, [key], reads, {}, aliases)
                    hits = dict(cited_code(cfg, nodes, result["answer"], matches.get(key, [])))
                    check(not hits or hits == {ref:quote}, ("Wrong target", key))
                    outcomes.append(bool(hits))
                row["arms"][label] = outcomes
            # Inject faults only into copies of receipts, keys or the temporary catalog.
            missing = (a+b)//2
            gap = {str(p): [dict(start=lo, end=hi, sha256=f["sha"])
                             for lo, hi in [(a, missing-1), (missing+1, b)] if lo <= hi]}
            conflict = {str(p): [dict(start=a, end=b, sha256="0"*64)]}
            tests = [("missing_line", raw, gap, nodes), ("wrong_version", raw, conflict, nodes),
                     ("other_ip", raw, reads, ["different.ip"]),
                     ("wrong_file", "wrong.c:"+raw, reads, nodes),
                     ("wrong_function", raw+"_OTHER", reads, nodes),
                     ("wrong_pin", ref.replace(f["sha"], "0"*64), reads, nodes)]
            aliases = alt["learned"]
            failed = [label for label, key, history, scope in tests
                      if apply(cfg, scope, [key], history, {}, aliases)]
            # A real second function from the same file may not be the subject of the answer.
            if resolver(cfg, nodes, "unrelated", programs["learned"]).get(raw):
                failed.append("not_in_answer")
            duplicate = Path(tmp)/nodes[0]/"duplicate"/p.name
            duplicate.parent.mkdir()
            duplicate.write_text(quote+"\n"+quote+"\n", encoding="utf8")
            cfg2 = config(duplicate.parent, nodes[0], [(duplicate, f["role"])])
            if raw in resolver(cfg2, nodes, result["answer"], programs["learned"]):
                failed.append("duplicate_definition")
            row.update(negative_count=len(tests)+2, false_accepts=failed)
    return scores


def seal():
    import subprocess
    import citation_induction
    OUT.mkdir(parents=True, exist_ok=True)
    check(not (OUT/"protocol.json").exists(), "Already frozen")
    patterns = ("user.txt","A.txt","B*.txt","task*.txt","*prompt*.txt","question*.txt","author-*.txt","reader-*.txt")
    names = subprocess.check_output(["rg","--files","--no-ignore",str(TESTS),
                                     *[item for p in patterns for item in ("-g",p)]],encoding="utf8").splitlines()
    paths = list(map(Path,names)) + list((ROOT/"docs").rglob("*.md"))
    hits = [p.name for p in paths if "eqep" in p.read_text(encoding="utf8",errors="replace").lower()]
    check(not hits, hits)
    learning = train()
    save(OUT/"learning.json", learning)
    inputs = [Path(citation_induction.__file__), Path(__file__), OUT/"learning.json", SYS/"submission.json",
              SYS/"host.jsonl", *EQ_FILES, *[ROOT/"adapters/project"/p for p in
              ("run_codex.py","project_files.py","query_session.py","code_sources.py")]]
    save(OUT/"protocol.json",dict(model=MODEL, effort="medium", history_checked=len(paths), prior_hits=hits,
        inputs={p.name:sha(p) for p in inputs}, author=EQ_TASK, questions=[SYS_QUESTION,EQ_QUESTION],
        readers=2, conditions=["baseline","learned","fixed_two"],
        criteria={"sysc":["SYSCTRL_selectSYSCNTClockSource","clkSrc <= SYSCTRL_SYSCNT_CLKSRC_XO25M",
                          "MODIFY_REG on CLK_SCNT, SEL_IN mask and shifted argument","no board claim"],
                  "eqep":["500000","UPRD_CFG before CTRL1_CFG enable","load only writes UPRD_CFG",
                          "stop then clear unit timeout then compare position latch to 8000","no board claim"]},
        boundaries="Score separately per IP. Cite exact source. Preserve all baseline stock. Same snapshot means no intake gain. No promotion."))


if __name__ == "__main__":
    seal()
    rows = trial(read_json(OUT/"learning.json")["programs"])
    save(OUT/"transfer.json", rows)
    check(not any(r["false_accepts"] for r in rows), "Unsafe program")
    print("Sealed, controlled sources:", len(rows))
