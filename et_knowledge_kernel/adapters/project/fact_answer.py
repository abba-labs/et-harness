"""Render registered SVD facts from this turn's source records."""
import re
from code_flow_answer import code_flow


def direct_base_lookup(question, chip, instances):
    """Replace the entire engineering answer only when the task consists of a scalar lookup."""
    rest=question.casefold()
    for name in sorted({chip,*instances},key=len,reverse=True):
        if name:
            rest=rest.replace(name.casefold()," ")
    if not re.search(r"基址|地址|address",rest):
        return False
    rest=re.sub(r"外设|模块|实例|芯片|映射到|基地址|基址|地址|哪个|多少|什么|给出|我问|查询|请问|请|的|是|在|上|中|为|到|是多少|\b(?:what|is|the|base|address|of|for|give)\b"," ",rest)
    return not re.search(r"\w",rest)


def requires_measurement(question):
    return bool(re.search(r"(?:板[上级]|这块板|实测|测得).{0,32}(?:实测|多少\s*(?:ppm|[度伏瓦赫秒])|测得|实测值|测量结果)",question,re.I))


def explicitly_requested_fields(question, evidence, records):
    """A literal register.field in a property lookup constrains the cited field identity."""
    if not evidence or not re.search(r"位宽|几位|哪一位|位偏移|访问属性|访问权限|bit\s*(?:offset|width)",question,re.I):
        return None
    if not all(str(records[k].get("ref","")).startswith("svd:sha256:") for k in evidence):
        return None
    identifiers=re.findall(r"[A-Za-z_]\w*(?:\[\d+\])?(?:\.[A-Za-z_]\w*(?:\[\d+\])?)+",question,re.ASCII)
    node_names={r["node"].casefold() for r in records.values()}
    wanted=[s.casefold() for s in identifiers if s.casefold() not in node_names]
    if not wanted:
        return None
    chosen=[]
    for name in wanted:
        matches=[k for k in evidence if (field:=records[k]["ref"].partition("#")[2].casefold())==name or field.endswith("."+name)]
        if len(matches)!=1:
            return []
        chosen.extend(matches)
    return list(dict.fromkeys(chosen))


def writable_control(question,evidence,records):
    """For a single switch lookup, hardware status bits cannot identify the writable switch."""
    if (not re.search(r"(?:哪个|哪一|哪项).{0,8}(?:开关|使能位|控制位)",question)
            or re.search(r"以及|同时|并说明|分别|哪几个",question)):
        return None
    access=[records[k].get("properties",{}).get("访问属性") for k in evidence]
    writable=[k for k,a in zip(evidence,access) if a in ("read-write","write-only","write","read-writeOnce","writeOnce")]
    if len(writable)==1 and all(a in ("read-only","read") or k in writable for k,a in zip(evidence,access)):
        return writable
    return None


def field_summary(key, row, include_description):
    props = row.get("properties", {})
    if "baseAddress" in props:
        return f"{key}　模块基址 {props['baseAddress']}"
    parts = []
    if "位偏移" in props:
        parts.append(f"位偏移 {props['位偏移']}")
    if "位宽" in props:
        parts.append(f"位宽 {props['位宽']}")
    if "访问属性" in props:
        origin = row.get("property_sources", {}).get("访问属性", "本轮只返回了有效值")
        parts.append(f"访问属性 {props['访问属性']}（{origin}）")
    summary = key + ("　" + "，".join(parts) if parts else "")
    description = props.get("字段说明") or row.get("text")
    if description and (include_description or not parts):
        summary += "\n" + " ".join(description.split())
    return summary


def source_answer(status, answer, evidence, records, question, *, explain_code=False):
    if status == "clarification":
        return status, "请明确要查询的芯片外设、寄存器或字段。" if evidence else answer
    measurement = requires_measurement(question)
    if status == "insufficient" and not evidence:
        return status, "现有资料没有提供回答该问题所需的证据。" if not measurement else "缺少这块板在指定工况下的实测记录。"
    selected = [records[key] for key in evidence]
    if not any(str(row.get("ref", "")).startswith("svd:sha256:") for row in selected):
        return status, answer
    spec_only = all(str(row.get("ref","")).startswith("svd:sha256:") and not row.get("update")
                    and "confidence" not in row for row in selected)
    if measurement and spec_only:
        return "insufficient", "引用资料是芯片设计规格。缺少这块板在指定工况下的实测记录，无法给出实测结果。"
    # Preserve the entire source description (including conditions and enumerations)
    # for behavioral questions. Short geometry-only queries need just the attributes.
    geometry = re.search(r"位宽|几位|哪一位|位偏移|访问属性|访问权限|几比特|只读|可写|bit\s*(?:width|offset)", question, re.I)
    behavior = re.search(r"能否|能不能|是否|条件|效果|发生|表示|含义|为什么", question)
    access_only = re.search(r"是否(?:为|是)?(?:只读|可写|可读写)",question)
    if spec_only and all("baseAddress" not in row.get("properties",{}) and
            row.get("properties",{}).get("字段说明","").strip().casefold() in ("", key.rsplit(".",1)[-1].casefold())
            for key,row in zip(evidence,selected)) and (not geometry or (behavior and not access_only)):
        status="insufficient"
    lines = []
    for key,row in zip(evidence,selected):
        if row.get("update"):
            decision = row["update"]
            lines.append(key+"　"+decision["status"]+"\n"+"\n".join(
                f"{c['source_ref']}　{c['value']}　{c['quote']}" for c in decision["current"]))
        elif row.get("kind")=="conflict":
            lines.append("来源冲突　"+row["text"])
        elif row.get("confidence") is not None:
            lines.append(key+"　"+row["text"]+"\n"+row.get("quote",""))
        elif str(row.get("ref","")).startswith("svd:sha256:"):
            lines.append(field_summary(key,row,not geometry or behavior))
        elif explain_code and (summary := code_flow(row)):
            lines.append(key+"　"+summary)
        else:
            lines.append(key+"　"+row["text"])
    if status == "insufficient":
        lines.insert(0,"现有证据不能确定所问的结果。可核对的记录如下。")
    return status, "\n\n".join(lines)
