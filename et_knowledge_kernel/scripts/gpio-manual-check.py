"""Compile the two GPIO table entries into a conservative, raw-only pilot intake policy.

Run with local Python and PyMuPDF. No input utterances or model interpretations are used.
The bilingual vocabulary below translates semantic roles; slot order must consume the whole claim.
"""
from copy import deepcopy
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sys

import fitz

ROOT = Path(__file__).resolve().parents[1]
PILOT = ROOT / ".local/pilots/gpio-manual-check"
PDF = Path("E:/SVN/Software/ET6801/03 参考资料/寄存器文档/et6801_reg.pdf")
DIGEST = "d0d0ae0365dc481661c07a8abf61b4daafcea11fc7e3dc8ed57a74e6848f9727"
FIELD = ["", "该位", "这一位", "此位", "目标位", "对应位", "某位", "对应的位", "的目标位", "对应位的值"]
REGISTER = ["", "INTTYPECLR", "GPIOA.INTTYPECLR", "GPIOA 的 INTTYPECLR", "ET6801 GPIOA.INTTYPECLR"]
READ = ["读回", "读取到", "读到", "读出", "读为", "返回", "回读", "读回值为", "读数为", "读出的值为"]
WRITE = ["写", "写入"]
MEANS = ["表示", "说明", "代表", "表明", "意味着", "即表示", "就是", "为", "是", "时表示"]
EDGE = ["边沿触发", "边沿触发模式", "边沿触发方式", "边沿方式", "边沿型中断", "边沿中断", "边沿模式"]
CLEAR = ["清除", "清零", "清掉", "清空", "复位"]
TYPE_BIT = ["中断类型位", "类型位", "中断类型配置位"]
ONE = ["1", "一", "0x1"]
COMMA = ["", ","]
TARGET = ["", "该引脚", "对应引脚", "该管脚", "该引脚的中断", "该中断", "中断"]
CONFIG = ["", "为", "采用", "配置为", "使用", "选择了", "属于", "是"]

def english(slots):
    # The existing matcher strips whitespace at slot boundaries. Keep complete English words separated.
    sentences = {"".join(parts) for parts in product(*slots)}
    return [sorted(sentences | {s.lower() for s in sentences}), ["","."]]

def forms(action):
    if action == "read":
        cn = [REGISTER, FIELD, READ, ONE, COMMA, MEANS, TARGET, CONFIG, EDGE]
        return [cn,
                cn + [[",",";"],["","仅凭该位","单凭此位","单看这一位"],
                      ["无法区分","不能区分"],["上升沿和下降沿","上升沿或下降沿","边沿方向"]],
                english([["Reading 1","Reading a 1","A readback of 1","A read value of 1","Readback of 1","Readback 1","Read 1"],
                 ["", " from GPIOA.INTTYPECLR", " from INTTYPECLR"],[" indicates "," means "," denotes "],
                 ["edge triggering","edge-triggered mode","edge-triggered operation","an edge-triggered interrupt","edge trigger mode"]])]
    return [
        [["","向","对","往"],REGISTER,FIELD,WRITE,ONE,COMMA,["","会","将","即可","时会","可","会将"],
         CLEAR,["","该","对应","对应的","该引脚的","该位对应的"],TYPE_BIT],
        english([["Writing 1","Writing a 1","Write 1","A write of 1"],[""," to GPIOA.INTTYPECLR"," to INTTYPECLR"," to the bit"," to the target bit"],
         [" clears "," clears the "," clears the corresponding "," clears the associated "],["interrupt type bit","interrupt-type bit","type bit"]])]


def build(path):
    data = path.read_bytes()
    if sha256(data).hexdigest() != DIGEST:
        raise ValueError("unrecognized manual fingerprint")
    with fitz.open(stream=data, filetype="pdf") as doc:
        blocks = [" ".join(b[4].split()) for b in doc[657].get_text("blocks")]
    start, end = blocks.index("18.10 INTTYPECLR"), blocks.index("18.11 INTPOLSET")
    rows = blocks[start:end]
    field = rows.index("15:0 INTTYPECLR RW")
    quote = rows[field + 1]
    write = "Write 1 Clears the interrupt type bit."
    read = "Read back 0 For LOW or HIGH level. 1 For falling edge or rising edge."
    if quote != f"Interrupt type clear [15:0]: {write} 0 No effect. {read}":
        raise ValueError("unsupported layout or technical content")
    base = json.loads((ROOT/"examples/et6801-gpio-short-policy.json").read_text("utf8"))
    policies = deepcopy(base)
    for rule in policies:
        pin, = rule["policy"]["sources"]
        registered = pin["intake"].pop("register")
        action = registered["fact"]["action"]
        expected = {"read": (read,"edge_either"), "write": (write,"clear_type_bit")}[action]
        if registered["evidence"] != expected[0] or quote != pin["quote"] or DIGEST not in pin["source_ref"]:
            raise ValueError("source registration differs from the original PDF")
        if registered["fact"] != dict(subject="ET6801.GPIOA.INTTYPECLR[15:0]",action=action,
                                       value=1,effect=expected[1],conditions=[]):
            raise ValueError("untranslated fact")
        pin["intake"]["forms"] = forms(action)
    return dict(sha256=DIGEST,page=658,section="18.10",row=quote,policy=policies)


if __name__ == "__main__":
    output = build(Path(sys.argv[1]) if len(sys.argv)>1 else PDF)
    PILOT.mkdir(parents=True,exist_ok=True)
    (PILOT/"source-policy.json").write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding="utf8")
