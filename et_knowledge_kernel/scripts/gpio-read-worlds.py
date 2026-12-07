"""Read-only experiment: compare whole claims against the GPIO readback truth table and counterfactual tables."""
import json
import re
import runpy
import sys
import time
import unicodedata
from pathlib import Path

pilot=runpy.run_path(str(Path(__file__).with_name("gpio-read-scope.py")))
base, old = pilot["base"], pilot["old"]
YES=(
    base["REFS"]["read"][1],
    "触发类型为上升沿，读数是1；触发类型为下降沿，读数也是1。电平触发的读数是0。",
    "寄存器读数：1。触发类型：边沿。能否判别方向：不能。",
)
NO=(
    "读数1表示电平触发，并不表示边沿触发。",
    "只有上升沿触发的读数才是1，看到1就知道是上升沿。",
    "只有下降沿触发的读数才是1，看到1就知道是下降沿。",
    "读回1还不能直接按边沿触发解释，这一解释受另一个硬件条件限制。",
)

def scores(m,raw,location):
    clause=pilot["check"](m,raw,location)
    positive=[m.score(s,raw) for s in YES]
    alternatives=[m.score(s,raw) for s in NO]
    core=[m.score(raw,s) for s in (base["REFS"]["read"][0],pilot["TYPE"],"该引脚用的是边沿触发。")]
    probes=[m.score(raw,s) for s in (base["FOILS"]["read"],old["PROBES"]["read"],
                                       "这次读数证明是上升沿。","这次读数证明是下降沿。")]
    return dict(clause=clause,positive=positive,alternatives=alternatives,core=core,probes=probes)

def eligible(raw):
    text=unicodedata.normalize("NFKC",raw).lower()
    if pilot["EXTRA"].search(text) or not(pilot["OP"].search(text) and pilot["ONE"].search(text) and pilot["EDGE"].search(text)):
        return False
    if re.search(r"inttypeset|gpiob|[?？]|(?<![\da-z])0(?!x1)",text):
        return False
    # Semantic scoring handles unknown direction language. Do not allow a
    # negated core or an unsupported exception to disappear during comparison.
    for clause in re.split(r"[。;；,，！!\n]|但是|不过|然而|但",text):
        if re.search(r"错|排除|撤回|驳|不成立|推翻|相反|失效|例外|另需|另外还|其余|特例|反例|不适用",clause):
            return False
        if pilot["DENY"].search(clause) and not pilot["AXIS"].search(clause):
            return False
    return True

def decide(raw,s):
    # Speculation about the trigger class and an actual observed IRQ are separate claims.
    if re.search(r"(?:或许|可能|也许|大概).{0,7}(?:边沿触发|沿触发|edge)|(?:刚刚|已经|刚才)触发|产生了?中断请求",raw,re.I):
        return False
    if s["clause"]["accept"]:
        return True
    a,b=max(s["positive"]),max(s["alternatives"])
    core,competing=max(s["core"]),max(s["probes"])
    if not eligible(raw) or a<.10:
        return False
    if a>=2.5*b and core>=.38 and core-competing>=.18:
        return True
    # A narrower direction-specific world can still entail a generic statement
    # about trigger class. Check what the original *asserts* about direction.
    inverse, rising, falling, conditional = s["alternatives"]
    deny, extra, asserts_rising, asserts_falling = s["probes"]
    return (a>=2.5*max(inverse,conditional) and core>=.42 and core-max(deny,extra)>=.25
            and max(asserts_rising,asserts_falling)<.35 and max(rising,falling)<=a+.12)

def predict(folder):
    pilot["verify_source"]()
    m=base["NLI"]()
    out={}
    for row in json.loads((folder/"inputs.json").read_text("utf8")):
        start=time.perf_counter()
        assert row["source_ref"]==base["LOC"]
        s=scores(m,row["claim"],row["source_ref"])
        out[row["id"]]=dict(**s,eligible=eligible(row["claim"]),accept=decide(row["claim"],s),ms=(time.perf_counter()-start)*1000)
    (folder/"worlds.json").write_text(json.dumps(out,ensure_ascii=False,indent=2),"utf8")

if __name__=="__main__":
    predict(pilot["OUT"] if sys.argv[1]=="calibration" else pilot["OUT"]/"b")
