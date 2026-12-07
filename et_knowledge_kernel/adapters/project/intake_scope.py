"""Select independently requested declarations; retain other citations as references."""
import re
from code_sources import MASK


def split_fact_marks(evidence):
    """Keep the original evidence order; an unmarked delivery uses the existing intake."""
    marked = {key[5:] for key in evidence if key.startswith("fact:") and key[5:]}
    return list(dict.fromkeys(key.removeprefix("fact:") for key in evidence)), marked or None


def declaration_lookup(task):
    """Identify a declaration as the sole deliverable. Reading instructions can coexist with it."""
    text = "\n".join(line for line in task.splitlines() if not re.search(
        r"(?:^|[：:\s`])(?:[A-Za-z]:[/\\]|/)[^\n]*\.(?:svd|pdf|[ch]|jlinkscript)[`\s]*$", line, re.I))
    nouns = r"函数|接口|方法|宏|符号|字段|function|API|method|macro|symbol|field"
    identity = re.compile(rf"(?:哪个|哪一个|什么|哪条|\bwhich\s+|\bwhat\s+)({nouns})|"
                          rf"({nouns})(?:的)?(?:全名|名(?:称)?|标识符|\s+(?:full\s+)?name\b)",re.I)
    requests = identity.findall(text)
    if not requests:
        return None
    locations = re.compile(r"出处|定义位置|定义在|位于|在哪|文件名|行号|可(?:回|核|追)查的依据|"
                           r"\b(?:where|location|file|line|source reference)\b", re.I)
    def identifies_object(part):
        return identity.search(part) or locations.search(part)
    for question in re.findall(r"([^。！？?；;\n]*)[？?]",text):
        if not identifies_object(re.split("[,，]",question)[-1]):
            return None
    for extra in re.findall(r"(?:顺便|另(?:外|请)|还(?:要|请)|同时(?:请|给)|\balso\s+)([^。！？?；;\n]+)",text,re.I):
        if not identifies_object(extra):
            return None
    # A second requested action overrides the narrow interpretation even if the first
    # question is about a name. A statement describing what the desired API does is fine.
    purpose=re.sub(rf"((?:{nouns})(?:的)?(?:全名|名称|名|标识符))\s*(?:叫|是)?什么",r"\1",text,flags=re.I)
    if re.search(rf"是否|能否|可否|如何|怎么|怎样|为什么|为何|什么(?!{nouns})|哪些位|分别.{{0,12}}(?:选|控制|配置)|"
                 r"(?:判断|验证|说明|解释|证明|比较)(?:它|该|其|是否|生效|范围|行为|效果|原因)|"
                 r"\b(?:whether|how|why|does|behaviou?r|explain|verify|compare)\b",purpose,re.I):
        return None
    kinds=set()
    for left,right in requests:
        noun=(left or right).lower()
        kinds.add("macro" if noun in ("宏","macro") else "field" if noun in ("字段","field") else
                  "symbol" if noun in ("符号","symbol") else "function")
    if len(kinds)!=1:
        return None
    kind=kinds.pop()
    if kind=="function" and re.search(r"(?:哪个|哪一个)(?:函数|用例).{0,8}调用|调用.{0,28}的(?:函数|用例)|\bcaller\b",text,re.I):
        return "caller"
    return kind


def definition_choices(candidates, answer, target):
    """A caller can corroborate a name; only its verified definition answers a name lookup."""
    identifiers = set(re.findall(r"[A-Za-z_]\w*", answer, re.ASCII))
    named = {}
    for ref,quote in candidates:
        symbol=ref.rsplit("/",1)[-1]
        kind="macro" if re.match(r"\s*#\s*define\b",quote) else "function"
        if symbol in identifiers and (target=="symbol" or kind==target or (kind=="function" and target=="caller")):
            named[ref]=(symbol,quote)
    if len(named)>1 and target in ("function","caller"):
        calls = {(ref,other) for ref,(_,body) in named.items() for other,(symbol,_) in named.items()
                 if ref!=other and re.search(r"\b"+re.escape(symbol)+r"\s*\(",MASK.sub(" ",body))}
        callers = {src for src,_ in calls}
        callees = {dst for _,dst in calls}
        # An unrelated named definition or a cycle leaves the subject ambiguous.
        if callers|callees==set(named):
            named = {r:v for r,v in named.items() if r in (callers-callees if target=="caller" else callees-callers)}
    return set(named) if len(named)==1 else set()


def unused_bound_field(key, entry, answer, attributions):
    """Don't promote a neighbouring candidate unreferenced by either the answer or its field citations."""
    if entry.get("kind") != "local" or not entry.get("ref","").startswith("svd:"):
        return False
    actual = {row["field"] for row in attributions if row["status"] == "identified"}
    if not actual or key in actual:
        return False
    # A machine-identified citation from an unrelated peripheral says nothing about this field.
    if not any(name.partition(".")[0] == key.partition(".")[0] for name in actual):
        return False
    name = key.rsplit(".", 1)[-1]
    return not re.search(r"(?<![A-Za-z0-9_])"+re.escape(name)+r"(?![A-Za-z0-9_])",answer,re.I)
