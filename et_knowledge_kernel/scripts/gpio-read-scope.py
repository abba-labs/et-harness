"""Blind readback pilot. Separate the operation, trigger class and observability of direction."""
import hashlib
import json
import math
from pathlib import Path
import re
import runpy
import time
import unicodedata

old = runpy.run_path(str(Path(__file__).with_name("gpio-contrast-check.py")))
base = old["base"]
ROOT = base["ROOT"]
OUT = ROOT / ".local/pilots/gpio-read-scope"
EXAMPLE = "读回 1 表示边沿触发，但看不出方向"
OP = re.compile(r"读|回传|返回|read|回显|回送|取值")
ONE = re.compile(r"(?<![0-9])1(?![0-9])|一(?=[时表，,即])|置位|0x1")
EDGE = re.compile(r"边[沿缘]|沿触发|edge|跳变")
AXIS = re.compile(r"方向|极性|上升|下降|升沿|降沿|哪.{0,3}沿|正沿|负沿|rising|falling|direction|polarity")
LIMIT = re.compile(r"(?:不[能可]|无法|无从|不能据此).{0,8}(?:分|判|认|定|知|看)|(?:不|未)(?:区分|指定|指明|给出|说明|编码|记录|包含|体现)|没.{0,5}(?:给|说|分|指|告诉|记录)|未知|不明|未定|另查|另看|另找|另读|另行|要查|得查|都有可能|二者皆可|均有可能|两者皆可|分辨不了|区分不了|分不出|分不清|看不出|看不清|分不开")
DENY = re.compile(r"不|无|未|没有|没|错|否|相反|非|排除|推翻|不能|有误|拒绝|撤回|质疑|误判|待定|存疑|[?？]")
EXTRA = re.compile(r"额外|例外|除外|除了|除非|才|仅当|仅限|仅对|限于|须|前提|条件|先行|使能|时钟|屏蔽|滤波|去抖|消抖|同步|门控|复位|自测|上拉|下拉|锁定|解锁|阈值|掩码|配置位|挂起|旁路|直通|采样窗|电源|上电|维护|测试态|调试态|休眠|中断开关|只适用|只对|仅在|只在|特定|版本|写入|写回|write|clock|enable|unless|except|masked|only if")
TYPE = "该读值说明配置的是边沿触发。"
DIRECTION = "单看该位不能判定触发方向。"
LITERALS = (base["COMMON"] + base["READ"] + """
当 若 如果 那么 时 时候 此时 但 但是 而 不过 至于 至于是 具体 到底 究竟 对应着
触发类型 类型信息 显示的是 表示的是 取的是 读的是 反映的是 设置成 选用的是 判为 判作 判成 归入
通路 端口 中断方式 引脚中断 判别 分辨 判断不出 分不清 无从区分 分辨不出 无法判别
区分不开 区分不出 分不开 单靠 仅靠 光靠 单从 光从 单凭 只凭 只靠 就这
未知 不明 没有给出 没有提供 不能确认 无从得知 还得另查 另查 另看 上下沿 升沿 降沿
或是 抑或 还是 到底是 信息 表示的是 标志 标明 选的是 判定为 这表明 这意味着 这说明 即为 此值
各自 同样 都 均 两者 二者 两种 均可 可能是 也可能是 任一 正沿 负沿 正边沿 负边沿
沿触发 沿型 边沿式 edge-trigger rising falling direction polarity either
""").lower().split()

def lexical_cover(text):
    reachable = {0}
    for i in range(len(text)):
        if i not in reachable:
            continue
        if text[i].isspace() or text[i] in "。.:“”‘’、-":
            reachable.add(i+1)
        for word in LITERALS:
            if text.startswith(word,i):
                reachable.add(i+len(word))
    return len(text) in reachable

def verify_source():
    src=json.loads((base["HERE"].parent/"gpio-manual-check/source-policy.json").read_text("utf8"))
    with Path("E:/SVN/Software/ET6801/03 参考资料/寄存器文档/et6801_reg.pdf").open("rb") as f:
        assert hashlib.file_digest(f,"sha256").hexdigest()==src["sha256"]=="d0d0ae0365dc481661c07a8abf61b4daafcea11fc7e3dc8ed57a74e6848f9727"
    assert src["page"]==658 and src["section"]=="18.10" and "Read back 0 For LOW or HIGH level. 1 For falling edge or rising edge." in src["row"]

def check(model, claim, location):
    if location != base["LOC"]:
        return dict(accept=False,reason="unknown_source")
    text=unicodedata.normalize("NFKC",claim).lower().strip()
    if EXTRA.search(text) or re.search(r"gpiob|inttypeset|(?<![a-z0-9])0(?!x1)|[?？]|(?:配置|设定|切换|初始化|完成).{0,8}(?:以后|之后|之前|后方|后再|后读)|(?:触发|产生|发生)了?一次|触发了中断",text):
        return dict(accept=False,reason="scope_or_operand")
    if not (OP.search(text) and ONE.search(text) and EDGE.search(text)):
        return dict(accept=False,reason="incomplete_readback")
    # Do not discard subordinate clauses, headers, or trailing exceptions.
    clauses=[s.strip() for s in re.split(r"[，,;；。！!\n]+|但是|然而|不过|但",text) if s.strip()]
    roles=[]
    for s in clauses:
        directional=bool(AXIS.search(s))
        if directional:
            if EDGE.search(s) and DENY.search(s) and not re.search(r"但|不过|然而",s):
                return dict(accept=False,reason="ambiguous_negation_scope",clause=s)
            if not LIMIT.search(s) and not (re.search("或|还是|either",s) and re.search("上升|rising",s) and re.search("下降|falling",s)):
                return dict(accept=False,reason="direction_may_be_asserted",clause=s)
            if re.search(r"并非不|不是不|并非无|不是没|不能不|不可能不|并不是没|不再|一定是|必定是|肯定是|恰好是|就是上升|就是下降",s):
                return dict(accept=False,reason="direction_polarity",clause=s)
            if EDGE.search(s) and DENY.search(s):
                head=re.split(r"但|不过|然而",s,1)[0]
                if DENY.search(head):
                    return dict(accept=False,reason="core_denied",clause=s)
            roles.append("direction")
        elif DENY.search(s):
            return dict(accept=False,reason="core_denied_or_uncertain",clause=s)
        elif EDGE.search(s):
            roles.append("type")
        elif OP.search(s) or ONE.search(s):
            roles.append("observation")
        else:
            return dict(accept=False,reason="unexplained_clause",clause=s)
    if "type" not in roles:
        return dict(accept=False,reason="missing_independent_type_assertion")
    scores=[]
    source=base["REFS"]["read"][1]
    for s,role in zip(clauses,roles):
        if lexical_cover(s):
            scores.append(dict(role=role,method="vocabulary"))
            continue
        # Require source support for the entire unfamiliar clause, and positive evidence
        # for its designated role. A direction clause must not double as a type assertion.
        hyp={"direction":DIRECTION,"type":TYPE,"observation":"对应位的读数是 1。"}[role]
        support=max(model.score(source,s),model.score(hyp,s))
        entail=model.score(s,hyp)
        scores.append(dict(role=role,method="semantic",support=support,entail=entail))
        if support<.30 or entail<.30 or math.sqrt(support*entail)<.50:
            return dict(accept=False,reason="unresolved_clause",clause=s,roles=scores)
    return dict(accept=True,reason="source_roles_match",roles=scores)

def run():
    verify_source()
    model=base["NLI"]()
    out={}
    for row in json.loads((OUT/"inputs.json").read_text("utf8")):
        raw=row["claim"]
        start=time.perf_counter()
        result=check(model,raw,row["source_ref"])
        result["ms"]=(time.perf_counter()-start)*1000
        pairs=[(model.score(raw,r),model.score(r,raw)) for r in base["REFS"]["read"]]
        against=max(model.score(raw,base["FOILS"]["read"]),model.score(raw,old["PROBES"]["read"]))
        result["old"]=any(min(f,r)>=.35 and math.sqrt(f*r)>=.55 and f-against>=.25 for f,r in pairs)
        out[row["id"]]=result
    (OUT/"predictions.json").write_text(json.dumps(out,ensure_ascii=False,indent=2),"utf8")

if __name__=="__main__":
    run()
