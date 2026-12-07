"""Verify a source-level scalar default. Input is supplied by the kernel, never executed."""
import hashlib
import json
import re
import signal
import stat
import sys
from pathlib import Path

MAX_BYTES = 1024 * 1024
IDENT = r"[A-Za-z_][A-Za-z_0-9]*"
INTEGER = r"(?:0[xX][0-9A-Fa-f]+|0|[1-9][0-9]*)[uU]?"
COMMENTS_AND_LITERALS = re.compile(r'''/\*.*?(?:\*/|$)|//[^\n]*|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*' ''', re.S | re.X)


class Pending(Exception):
    pass


def number(token):
    if len(token) > 16 or not re.fullmatch(INTEGER, token):
        raise Pending("unsupported_value")
    n = int(token.rstrip("Uu"), 0)
    if n > 0xffffffff:
        raise Pending("unsupported_value")
    return n


def pinned_source(rule):
    path = Path(rule["source_path"])
    if not stat.S_ISREG(path.stat().st_mode):
        raise Pending("source_unavailable")
    with path.open("rb") as f:
        data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise Pending("source_too_large")
    digest = hashlib.sha256(data).hexdigest()
    if digest != rule["sha256"].lower():
        raise Pending("source_version_mismatch")
    return data.decode("utf-8-sig").replace("\r\n", "\n")


def source_assignment(rule, source):
    # Escaped newlines and alternate directive/bracket spellings are outside this grammar.
    if re.search(r"\\[ \t]*\n|\?\?|%:|<%|%>|\r", source):
        raise Pending("unsupported_source_syntax")

    def mask(match):
        s = match.group()
        if s.startswith("/*") and not s.endswith("*/"):
            raise Pending("unsupported_source_syntax")
        return re.sub(r"[^\n]", " ", s) if s.startswith("/") else "@"

    clean = COMMENTS_AND_LITERALS.sub(mask, source)
    fun, typ, arg, field = (rule[k] for k in ("function","parameter_type","parameter","field"))
    if len(re.findall(rf"\b{fun}\s*\([^;{{}}]*\)\s*\{{",clean)) != 1:
        raise Pending("function_not_unique")
    sig = re.search(rf"^(?:static[ \t]+)?void[ \t]+{fun}[ \t]*\([ \t]*{typ}[ \t]*\*[ \t]*{arg}[ \t]*\)[ \t]*\n?[ \t]*\{{", clean, re.M)
    if not sig:
        raise Pending("function_signature_mismatch")
    before = clean[:sig.start()]
    directives = re.findall(r"^\s*#\s*(if|ifdef|ifndef|endif)\b", before, re.M)
    if sum(-1 if d=="endif" else 1 for d in directives) or before.count("{") != before.count("}"):
        raise Pending("conditional_or_nested_function")
    if re.search(rf"^\s*#\s*define\s+(?:{fun}|{field}|{arg}|{typ})\b", clean, re.M):
        raise Pending("macro_dependent_source")
    end = re.search(r"^[ \t]*\}[ \t]*(?:\n|$)",clean[sig.end():],re.M)
    if not end:
        raise Pending("unsupported_function_body")
    body = clean[sig.end():sig.end()+end.start()]
    pattern = rf"[ \t]*{arg}[ \t]*->[ \t]*({IDENT})[ \t]*=[ \t]*({INTEGER}|{IDENT})[ \t]*;[ \t]*"
    matches = []
    first_line = clean.count("\n",0,sig.end())+1
    raw_lines = source.split("\n")
    for i,line in enumerate(body.split("\n"),first_line):
        if not line.strip():
            continue
        assign = re.fullmatch(pattern,line)
        if not assign:
            raise Pending("unsupported_function_body")
        if assign[1] == field:
            matches.append((number(assign[2]), i, raw_lines[i-1].strip()))
    if len(matches) != 1:
        raise Pending("field_assignment_not_unique")
    value, line, quote = matches[0]
    return {"kind":"sdk_u32_default_v1","rule":rule["id"],"sha256":rule["sha256"].lower(),
            "function":fun,"parameter_type":typ,"field":field,"node":rule["node"],"root":rule["root"],
            "source_ref":f"{rule['source_ref']} # L{line}", "line":line,"quote":quote,"value":value}


def verify(rule, candidates):
    source = pinned_source(rule)
    proof = source_assignment(rule, source)
    proof["rule_sha256"] = hashlib.sha256(json.dumps(rule,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    snapshots = {rule["source_ref"]:source.split("\n")}
    pins = {s["source_ref"]:s for s in rule["supporting_sources"]}
    checked_versions = {rule["source_ref"]:proof["sha256"]}
    winners = []
    for p in candidates:
        claims = []
        for form in rule["claim_forms"]:
            pre, post = form.split("{value}")
            match = re.fullmatch(re.escape(pre)+f"({INTEGER})"+re.escape(post),p["claim"])
            if match:
                claims.append(number(match[1]))
        if len(set(claims)) != 1:
            raise Pending("claim_scope_or_wording_unrecognized")
        ref, sep, loc = p["source_ref"].rpartition(" # L")
        if not sep or not re.fullmatch(r"[1-9][0-9]{0,7}",loc) or (ref not in pins and ref not in snapshots):
            raise Pending("candidate_source_not_pinned")
        if ref not in snapshots:
            snapshots[ref] = pinned_source(pins[ref]).split("\n")
            checked_versions[ref] = pins[ref]["sha256"].lower()
        lines = snapshots[ref]
        if int(loc)>len(lines) or lines[int(loc)-1].strip()!=p["quote"] or p["text"].strip()!=p["quote"]:
            raise Pending("candidate_quote_mismatch")
        if (claims[0] == proof["value"] and p["source_ref"] == proof["source_ref"]
                and p["quote"] == proof["quote"] and p["text"].strip() == proof["quote"]):
            winners.append(p["id"])
    if len(winners) != 1:
        raise Pending("no_unique_source_backed_candidate")
    proof["evidence_versions"] = checked_versions
    return {"status":"verified","chosen":winners[0],"proof":proof}


if __name__ == "__main__":
    def timeout(_signum, _frame):
        raise Pending("verification_timeout")

    signal.signal(signal.SIGALRM, timeout)
    try:
        signal.setitimer(signal.ITIMER_REAL, 3.0)
        request = json.load(sys.stdin)
        result = verify(request["rule"],request["candidates"])
    except Pending as e:
        result = {"status":"pending","reason":str(e)}
    except (OSError, UnicodeError):
        result = {"status":"pending","reason":"source_unavailable"}
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    print(json.dumps(result,ensure_ascii=True))
