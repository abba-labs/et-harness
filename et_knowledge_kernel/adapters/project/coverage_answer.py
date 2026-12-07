"""Render a bounded, database-only question about what an SDK functional test proves."""
import re

from code_sources import IDENT, MASK


MEMBER = rf"(?:{IDENT})(?:->|\.){IDENT}"
NUMBER = r"(?:0[xX][0-9A-Fa-f]+|[0-9]+)[uUlL]*"
WRITE = re.compile(rf"\b({MEMBER})\s*=(?!=)\s*([^;\n]+?);")
CALL = re.compile(rf"({IDENT})\s*\((.*)\)\s*;")
CHECK = re.compile(r"(?:^|_)(?:check|assert|expect|require)(?:_|$)", re.I)
MACRO = re.compile(rf"(SET_BIT|CLEAR_BIT|WRITE_REG)\(\s*({MEMBER})\s*,\s*({IDENT}|{NUMBER})\s*\);")


def body(row):
    return row["text"].partition("\n")[2].partition("{")[2].rpartition("}")[0]


def bit_range(row):
    layout = row.get("layout", {})
    offset, width = layout.get("bitOffset"), layout.get("bitWidth")
    if type(offset) is int and type(width) is int and 0 <= offset < 64 and 0 < width <= 64-offset:
        return offset,width
    return None


def hardware_text(row):
    layout = bit_range(row)
    if not layout:
        return row["text"]
    offset,width = layout
    location = f"bit {offset}" if width==1 else f"bits [{offset+width-1}:{offset}]"
    return f"{row['text']}（{location}）"


def observation(row):
    """Report literal observations in one straight-line test, without interpreting hardware effects."""
    source = body(row)
    if not source or re.search(r"^\s*#", source, re.M):
        return None
    clean = MASK.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), source)
    if re.search(r"[{}?:]|\b(?:if|switch|while|for|goto|return|do)\b", clean):
        return None
    writes, checks, calls = {}, [], {}
    lines = source.splitlines()
    for i, raw in enumerate(clean.splitlines()):
        line = raw.strip()
        if m := WRITE.fullmatch(line):
            writes.setdefault(m[1], []).append(m[2].strip())
        if m := CALL.fullmatch(line):
            name, args = m.groups()
            calls[name] = line[:-1]
            if CHECK.search(name):
                comment = lines[i-1].strip() if i else ""
                checks.append((name, args, comment[2:].strip() if comment.startswith("//") else ""))
    if not (writes and checks):
        return None
    readback = {member: bool(re.search(re.escape(member)+r"(?!\w|\s*=(?!=))", clean)) for member in writes}
    return dict(writes=writes, checks=checks, calls=calls, readback=readback)


def driver_text(row):
    """Compact only understood statements and guards. Preserve unrecognised bodies intact."""
    source = body(row).strip()
    guard = ""
    out = []
    statements = [line.strip() for line in source.splitlines() if line.strip()]
    for index,s in enumerate(statements):
        if s in ("{","}"):
            if s=="{" and (not index or not (statements[index-1].startswith("if") or statements[index-1]=="else")):
                return row["text"]
            if s=="}":
                guard = ""
            continue
        if requirement := re.fullmatch(r"assert_param\((.+)\);",s):
            out.append(f"{guard}参数检查 `{requirement[1]}`")
            continue
        if branch := re.fullmatch(r"if\s*\(([^()]+)\)",s):
            if guard or statements[index+1:index+2]!=["{"]:
                return row["text"]
            guard = "当 `"+branch[1]+"` 时，"
        elif s=="else":
            if statements[index+1:index+2]!=["{"]:
                return row["text"]
            guard="在对应的 else 分支，"
        elif match := MACRO.fullmatch(s):
            op, target, value = match.groups()
            verb = {"SET_BIT":"置位","CLEAR_BIT":"清位","WRITE_REG":"写入"}[op]
            out.append(f"{guard}对 `{target}` {verb} `{value}`")
        else:
            return row["text"]
    return "；".join(out) if out else row["text"]


def render_test_evidence(task, entries, evidence, draft=""):
    """Return a source-bounded engineering answer, or None for other kinds of tasks."""
    if not (re.search(r"测试|用例|\btests?\b", task, re.I) and
            re.search(r"判断|判据|证明|核验|验证|检查|依据|\b(?:evidence|prove|verify|check)\b",task,re.I)):
        return None
    selected = {k:entries[k] for k in evidence if k in entries}
    cases = {k:obs for k,r in entries.items() if r.get("code_span") and "/test/" in r["ref"]
             and (obs:=observation(r))}
    opaque = {}
    for k,r in selected.items():
        if k in cases or not r.get("code_span") or "/test/" not in r["ref"]:
            continue
        clean=MASK.sub(" ",body(r))
        targets=tuple(dict.fromkeys(m[1] for m in WRITE.finditer(clean)))
        if targets and any(CHECK.search(name) for name in re.findall(rf"\b({IDENT})\s*\(",clean)):
            opaque[k]=targets
    if not (cases.keys() & selected.keys() or opaque):
        return None
    drivers = {r["code_span"]["symbol"]:r for r in selected.values() if r.get("code_span") and "/driver/" in r["ref"]}
    specs = [r for r in selected.values() if not r.get("code_span")]
    anchors = {r["ref"].partition("#")[2].replace(".","_")+"_Msk" for r in specs
               if r.get("ref","").startswith("svd:") and "#" in r["ref"]}
    switches = {name for name,r in drivers.items() if anchors.intersection(re.findall(IDENT,body(r)))}
    used = {k:cases[k] for k in selected if k in cases}
    # Another visible test of a cited field is separately attributable when it
    # exercises a different cited driver on the same test source and register.
    for k,obs in cases.items():
        if k not in used and any(entries[k]["ref"].rpartition("/")[0]==entries[j]["ref"].rpartition("/")[0]
            and obs["writes"]==prior["writes"] and switches.intersection(obs["calls"])-prior["calls"].keys()
            and switches.intersection(prior["calls"])-obs["calls"].keys() for j,prior in list(used.items())):
            used[k]=obs
    lines = [f"- `{name}`：{driver_text(row)}。" for name,row in drivers.items()]
    sections = ["版本化驱动的控制操作\n"+"\n".join(lines)] if lines else []
    tests = []
    mentioned=set(re.findall(IDENT, draft))
    for k in sorted(used,key=lambda key: entries[key]["code_span"]["start"]):
        row, obs = entries[k],used[k]
        details = [f"向 `{target}` 写 "+"、".join(f"`{value}`" for value in values)
                   for target,values in obs["writes"].items()]
        for name,call in obs["calls"].items():
            if not CHECK.search(name) and (name in switches or name in mentioned or
                    re.fullmatch(rf"{IDENT}\(\s*{NUMBER}\s*\)",call)):
                details.append(f"调用 `{call}`")
        for name,args,comment in obs["checks"]:
            if comment:
                details.append("检查前的源码注释为“"+comment+"”")
            constants = [v.strip() for v in args.split(",")]
            same = (name.upper().endswith("_EQ") and len(constants)==2 and constants[0]==constants[1]
                    and re.fullmatch(NUMBER+r"|true|false",constants[0],re.I))
            details.append(f"`{name}({args})`"+(" 比较两个相同常量，恒为真，无法检测硬件状态" if same else " 是源码中实际写下的检查"))
        for target,read in obs["readback"].items():
            if not read:
                details.append(f"函数正文未直接回读 `{target}`")
        span=row["code_span"]
        tests.append(f"- `{span['symbol']}`（{span['file']} 第 {span['start']}–{span['end']} 行）："+"。".join(details)+"。")
    if tests:
        sections.append("测试实际使用的判据\n"+"\n".join(tests))
    for k,r in selected.items():
        if r.get("code_span") and "/test/" in r["ref"] and k not in used:
            sections.append("已引用用例的完整版本源码（保留控制流程和检查条件）\n"+r["text"])
    for targets in opaque.values():
        sections.append("源码中 "+ "、".join(f"`{t}`" for t in targets)
            +" 的赋值须结合上述控制流程。该段源码只能证明存在这些写操作，其硬件作用和实际执行结果仍需独立证据。")
    if specs:
        sections.append("独立引用的资料\n"+"\n".join("- "+hardware_text(r) for r in specs))
    for target in dict.fromkeys(t for obs in used.values() for t in obs["writes"]):
        owner,member=re.split(r"->|\.",target)
        register=owner+"."+member
        matched=[r for r in specs if r.get("ref","").partition("#")[2].startswith(register+".") or
                 (r.get("manual") and re.search(r"\b"+re.escape(owner)+r"(?:\.|->)"+re.escape(member)+r"\b",r["text"]))]
        if not matched:
            sections.append(f"对 `{target}` 能确认的是代码写入。写后寄存器状态及其硬件作用待确认，当前引用缺少该寄存器的独立规格。")
        else:
            fields=[]
            for row in matched:
                layout=bit_range(row)
                if not layout or not row["ref"].startswith("svd:"):
                    continue
                offset,width=layout
                field=row["ref"].partition("#")[2]
                for literal in dict.fromkeys(v for obs in used.values() for v in obs["writes"].get(target,())):
                    if not re.fullmatch(NUMBER,literal):
                        continue
                    value=literal.rstrip("uUlL")
                    base=16 if value.lower().startswith("0x") else 8 if value.startswith("0") else 10
                    if base==8 and not re.fullmatch(r"[0-7]+",value):
                        continue
                    written=(int(value,base)>>offset)&((1<<width)-1)
                    fields.append(f"写值 `{literal}` 在 `{field}` 的位段取值为 {written}。")
            sections.append("".join(fields)+f"`{target}` 写后的硬件作用须以所引同一寄存器的规格原句为准，其中未说明的作用仍待确认。")
    sections.append("这些测试函数是版本源码。要确认板上实际发生了什么，还需要相应的执行回执或现场观测。")
    return "\n\n".join(sections), [k for k in used if k not in selected]
