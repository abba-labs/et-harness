"""Describe the explicit execution paths in a versioned, bounded C function."""
import re

from code_sources import IDENT, MASK


def _condition(expr):
    match = re.fullmatch(r"([\w.>\-]+)\s*(<|!=|==|>)\s*([\w.>\-]+)", expr)
    if match:
        verb = {"<": "小于", ">": "大于", "==": "等于", "!=": "不等于"}[match[2]]
        return f"`{match[1]}` {verb} `{match[3]}`"
    if re.fullmatch(r"!\s*(?:[A-Za-z_]\w*|\((?:[^()]*|[A-Za-z_]\w*\([^()]*\))\))", expr):
        return f"`{expr[1:].strip()}` 不成立"
    return f"`{expr}` 成立"


def _statement(stmt):
    ret = re.fullmatch(r"return\s+([^;]+)", stmt)
    if ret:
        return "返回 `" + ret[1] + "`", True
    call = re.fullmatch(rf"({IDENT})\s*\((.*)\)", stmt)
    if call:
        name, args = call.groups()
        op = {"CLEAR_BIT": "清零", "SET_BIT": "置位", "WRITE_REG": "写入"}
        if name in op and (pair := re.fullmatch(r"([\w.>\-]+)\s*,\s*([\w.>\-]+)", args)):
            return f"对 `{pair[1]}` 的操作为{op[name]} `{pair[2]}`", False
        return f"调用 `{stmt}`", False
    assignment = re.fullmatch(rf"(?:{IDENT}\s+)*([\w.>\-]+)\s*=(?!=)\s*(.+)", stmt)
    if assignment:
        return f"将 `{assignment[1]}` 设为 `{assignment[2]}`", False
    raise ValueError("unsupported statement")


def code_flow(row):
    """Use only braced if/else and simple statements. Preserve the source on abstention."""
    span = row.get("code_span")
    ref = str(row.get("ref", ""))
    if not span or not ref.startswith("code:sha256:") or row.get("kind") != "knowledge":
        return None
    source = row["text"].partition("\n")[2]
    if re.search(r"^\s*#|\\\r?\n|[\"']", source, re.M):
        return None
    source = MASK.sub(" ", source).strip()
    head, brace, source = source.partition("{")
    if not brace or not source.endswith("}") or not re.search(
            rf"\b{re.escape(span['symbol'])}\s*\([^{{}};]*\)\s*$", head):
        return None
    guards, actions = [], []
    last_closed = None
    closed_function = False
    # The delimiter belongs to its preceding token. Every character must be consumed.
    for m in re.finditer(r"([^{};]*)([{};])", source, re.S):
        stmt, delimiter = " ".join(m[1].split()), m[2]
        if delimiter == "{":
            branch = re.fullmatch(r"if\s*\((.*)\)", stmt)
            if branch:
                guards.append(_condition(branch[1]))
            elif stmt == "else" and last_closed is not None:
                guards.append("前一条件（" + last_closed + "）不满足")
            else:
                return None
            last_closed = None
        elif delimiter == "}":
            if stmt:
                return None
            if not guards:
                closed_function = True
                if m.end() != len(source):
                    return None
            last_closed = guards.pop() if guards else None
        else:
            last_closed = None
            if re.search(r"\b(?:if|else|for|while|do|switch|case|goto|break|continue|asm|sizeof)\b|[?:]|&&|\|\||,(?![^()]*\))", stmt):
                return None
            try:
                action, ends = _statement(stmt)
            except ValueError:
                return None
            actions.append((tuple(guards), action, ends))
    if not closed_function or guards or not actions or len(actions) > 28:
        return None
    lines = []
    for idx, (scope, action, ends) in enumerate(actions):
        suffix = ""
        if ends and scope and idx + 1 < len(actions):
            suffix = "，从该分支直接退出，跳过后续步骤"
            # Identify a later explicit reversal of an earlier step that dominates
            # this return. Describe the skipped operation, never a measured effect.
            clears = [a for cond, a, _ in actions[:idx] if not cond and "的操作为清零 " in a]
            restores = [a for _, a, _ in actions[idx + 1:] if "的操作为置位 " in a]
            for early in clears:
                if early.replace("为清零 ", "为置位 ") in restores:
                    suffix += "，此前清零的 " + early.split("的操作为清零 ")[1] + " 在此路径未执行后面的置位恢复"
        prefix = "当" + " 且 ".join(scope) + "时，" if scope else ""
        lines.append(f"{idx + 1}. {prefix}{action}{suffix}。")
    origin = "测试源码" if "/test/" in ref else "驱动源码"
    return (f"{origin} `{span['symbol']}`（{span['file']} 第 {span['start']}–{span['end']} 行），"
            "按执行顺序\n" + "\n".join(lines) + "\n这些是该版本的代码行为，板上执行结果需要运行记录。")
