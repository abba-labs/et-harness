"""Register versioned C sources and locate definitions actually used in a task."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile

from project_files import verified_citation


IDENT = r"[A-Za-z_][A-Za-z_0-9]*"
SIGNATURE = re.compile(r"^[ \t]*(?:(?:"+IDENT+r")[ \t*]+)+("+IDENT+r")\s*\([^;{}]*\)\s*\{",re.M)
MASK = re.compile(r'''/\*.*?(?:\*/|$)|//[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|^[ \t]*\#(?:[^\n]*\\\n)*[^\n]*''',re.S|re.M)
HEADER_TOKENS = re.compile(r'''/\*.*?(?:\*/|$)|//[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*' ''', re.S | re.X)
INTEGER = re.compile(r"(?:0[xX][0-9a-fA-F]+|0[bB][01]+|0[0-7]*|[1-9][0-9]*)(?:[uU](?:ll|LL|[lL])?|(?:ll|LL|[lL])[uU]?)?")
MACRO_INDEX = Path(".indices/header-literals-v1.json")
SOURCE_MACRO_INDEX = Path(".indices/source-literals-v1.json")


def directive_lines(source, allow_guard):
    """Return logical lines, physical spans and the verified outer include guard."""
    # C removes line splices before it recognizes comments and directives.
    logical, physical = [], []
    pieces = []
    for n, line in enumerate(source.split("\n"), 1):
        line = line.replace("??=", "#").replace("??/", "\\")
        if not pieces:
            start = n
        if line.rstrip(" \t").endswith("\\"):
            pieces.append(line.rstrip(" \t")[:-1])
            continue
        logical.append("".join(pieces) + line)
        physical.append((start, n))
        pieces.clear()
    if pieces:
        return [], None
    # Keep strings intact so that literal content cannot become a directive or an integer.
    clean = HEADER_TOKENS.sub(lambda m: re.sub(r"[^\n]", " ", m[0]) if m[0].startswith("/") else m[0],
                              "\n".join(logical))
    lines = [(s.strip(), span) for s, span in zip(clean.split("\n"), physical) if s.strip()]
    if lines and re.fullmatch(r"#\s*pragma\s+once", lines[0][0]):
        lines = lines[1:]
    first_directive = lines[0][0] if lines else ""
    guard = re.fullmatch(r"#\s*ifndef\s+("+IDENT+r")", first_directive)
    if not guard:
        guard = re.fullmatch(r"#\s*if\s*!\s*defined\s*\(\s*("+IDENT+r")\s*\)", first_directive)
    guarded = bool(allow_guard and guard and len(lines) >= 3 and re.fullmatch(r"#\s*define\s+"+guard[1]+r"(?:\s+1)?", lines[1][0])
                   and re.fullmatch(r"#\s*endif", lines[-1][0]))
    return lines, guard[1] if guarded else None


def header_constants(source, *, allow_guard=True):
    """Map unique, unconditional integer-literal macros to their physical source lines."""
    lines, guard = directive_lines(source, allow_guard)
    guarded = bool(guard)
    depth = 0
    seen = Counter()
    constants = {}
    for text, (first, last) in lines:
        directive = re.fullmatch(r"(?:#|%:)\s*(\w+)\b\s*(.*)", text)
        if not directive:
            continue
        op, args = directive.groups()
        if op in ("if", "ifdef", "ifndef"):
            depth += 1
        elif op == "endif":
            depth -= 1
            if depth < 0 or (guarded and depth == 0 and first != lines[-1][1][0]):
                return {}
        elif op in ("else", "elif", "elifdef", "elifndef") and depth <= int(guarded):
            return {}
        elif op == "pragma":
            saved = re.fullmatch(r'(?:push_macro|pop_macro)\s*\(\s*"('+IDENT+r')"\s*\)', args)
            if saved:
                seen[saved[1]] += 1
        elif op in ("define", "undef"):
            name = re.match(IDENT,args)
            if not name:
                continue
            symbol = name[0]
            seen[symbol] += 1
            value = args[name.end():]
            if op != "define" or depth != int(guarded) or not value[:1].isspace():
                continue
            value = value.strip()
            while value.startswith("(") and value.endswith(")"):
                value = value[1:-1].strip()
            if INTEGER.fullmatch(value):
                constants[symbol] = [first, last]
    if guarded:
        constants.pop(guard, None)
    return {s:n for s,n in constants.items() if seen[s] == 1} if depth == 0 else {}


def unconditional_lines(source):
    """Physical lines outside conditional directives, with splices and comments handled."""
    logical, spans, pieces = [], [], []
    for n, line in enumerate(source.split("\n"), 1):
        line = line.replace("??=", "#").replace("??/", "\\")
        if not pieces:
            start = n
        if line.rstrip(" \t").endswith("\\"):
            pieces.append(line.rstrip(" \t")[:-1])
            continue
        logical.append("".join(pieces) + line)
        spans.append((start, n))
        pieces.clear()
    if pieces:
        return set()
    clean = HEADER_TOKENS.sub(lambda m: re.sub(r"[^\n]", " ", m[0]) if m[0].startswith("/") else m[0], "\n".join(logical))
    depth, allowed = 0, set()
    for line, (first, last) in zip(clean.split("\n"), spans):
        directive = re.match(r"\s*(?:#|%:)\s*(\w+)\b", line)
        op = directive[1] if directive else None
        if op in ("if", "ifdef", "ifndef"):
            depth += 1
        elif op == "endif":
            depth -= 1
            if depth < 0:
                return set()
        elif op in ("else", "elif", "elifdef", "elifndef") and depth == 0:
            return set()
        elif depth == 0 and not directive:
            allowed.update(range(first, last + 1))
    return allowed if depth == 0 else set()


def member_macro_uses(lines, spans, answer):
    """Join an explicitly named object member to one unambiguous assignment site."""
    assignments = []
    assignment = re.compile(r"(?<![<>=!+*/%&|^\-])=(?!=)")
    member = re.compile(r"\s*("+IDENT+r")\s*(->|\.)\s*("+IDENT+r")\s*")
    for function, (lo, hi) in spans.items():
        definition = "\n".join(lines[lo-1:hi])
        clean = MASK.sub(" ", definition)
        for statement in re.split(r"[;{}]", clean):
            equals = list(assignment.finditer(statement))
            if len(equals) != 1:
                continue
            lhs = member.fullmatch(statement[:equals[0].start()])
            if not lhs:
                continue
            target = lhs.groups()
            rhs = set(re.findall(IDENT, statement[equals[0].end():]))
            assignments.append((function, target, rhs))
    counts = Counter(target for _, target, _ in assignments)
    uses = {}
    for function, target, rhs in assignments:
        obj, op, field = target
        mentioned = re.search(r"(?<![A-Za-z0-9_])"+re.escape(obj)+r"\s*"+re.escape(op)+r"\s*"+
                              re.escape(field)+r"(?![A-Za-z0-9_])", answer)
        if counts[target] == 1 and mentioned:
            uses.setdefault(function, set()).update(rhs)
    return uses


def function_spans(source):
    """Only index uniquely named, balanced function definitions; never execute the source."""
    clean=MASK.sub(lambda m:re.sub(r"[^\n]"," ",m.group()),source)
    spans=[]
    pos=0
    while (signature:=SIGNATURE.search(clean,pos)):
        level=1
        end=None
        for brace in re.finditer(r"[{}]",clean[signature.end():]):
            level+=1 if brace.group()=="{" else -1
            if not level:
                end=signature.end()+brace.end()
                break
        if end is None:
            break
        name=signature[1]
        first=clean.count("\n",0,signature.start())+1
        last=first+clean.count("\n",signature.start(),end)
        spans.append((name,first,last))
        pos=end
    unique=Counter(n for n,_,_ in spans)
    return {n:[lo,hi] for n,lo,hi in spans if unique[n]==1}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def function_evidence_refs(cfg, nodes, keys, reads, digests):
    """Resolve a pinned function name to the exact file lines the author actually read."""
    requests = {}
    pins = cfg.get("code_pins",{})
    for key in keys:
        prefix, _, location = key.partition("#")
        identity, _, symbol = location.rpartition("/")
        if (identity in pins and prefix == "code:sha256:"+pins[identity]
                and identity.split("/",1)[0] in nodes and re.fullmatch(IDENT,symbol)):
            requests.setdefault(identity,{})[symbol] = key
    if not requests or not cfg.get("code_catalog"):
        return {}
    catalog = Path(cfg["code_catalog"])
    active = read_json(catalog/"active.json")
    # A physical citation passed on to cited_code must identify just one in-scope source.
    identities = Counter((sha,owner.rsplit("/",1)[-1]) for owner,sha in pins.items() if owner.split("/",1)[0] in nodes)
    resolved = {}
    for identity, symbols in requests.items():
        sha = pins[identity]
        name = identity.rsplit("/",1)[-1]
        if active.get(identity)!=sha or identities[sha,name]!=1:
            continue
        paths = [p for p,receipts in reads.items() if Path(p).name==name and
                 any(r.get("sha256")==sha and "page" not in r for r in receipts)]
        if len(paths)!=1:
            continue
        spans = read_json(catalog/sha/(identity+".json"))["functions"]
        for symbol,key in symbols.items():
            if symbol in spans:
                lo,hi = spans[symbol]
                ref = verified_citation(f"{paths[0]}:L{lo}-L{hi}",reads,digests)
                if ref and ref["sha256"]==sha:
                    resolved[key] = [ref]
    return resolved


CALL_INDEX = "direct-calls-v1.json"


def direct_calls(text):
    """Index single-line direct call statements; comments, strings and directives are not calls."""
    clean = MASK.sub(lambda m: re.sub(r"[^\n]"," ",m[0]),text)
    found = {}
    for n,line in enumerate(clean.splitlines(),1):
        call=re.fullmatch(r"\s*("+IDENT+r")\s*\([^;{}]*\)\s*;\s*",line)
        if call:
            found.setdefault(call[1],[]).append(n)
    return found


def cited_call_sites(cfg, primary, candidates, citations):
    """Intersect the printed call line with the author's actual file-range receipts."""
    primary_id, target = primary.rsplit("/",1)
    owner=primary_id.partition("#")[2].split("/")[0]
    sites=[]
    for locator,_ in candidates:
        if locator==primary:
            continue
        pin, _, key=locator.partition("#")
        node,role,name,caller=key.split("/")
        sha=pin.removeprefix("code:sha256:")
        cited=[r for r in citations if "page" not in r and r["sha256"]==sha and Path(r["path"]).name==name]
        if node!=owner or not cited or cfg["code_pins"].get(f"{node}/{role}/{name}")!=sha:
            continue
        folder=Path(cfg["code_catalog"])/sha
        shard=read_json(folder/f"{node}/{role}/{name}.json")
        if caller not in shard["functions"]:
            continue
        # Old registered editions retain their exact original lines. Build the
        # same trusted derivative on first use without asking the user to reindex.
        idx=folder/CALL_INDEX
        if not idx.exists():
            atomic_json(idx,direct_calls("\n".join(shard["lines"])))
        first,last=shard["functions"][caller]
        for line in read_json(idx).get(target,[]):
            if first<=line<=last and any(r["start"]<=line<=r["end"] for r in cited):
                sites.append(dict(source_ref=locator,line=line))
    return sites


def atomic_json(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(mode="w",dir=path.parent,delete=False,encoding="utf8") as f:
        temporary=Path(f.name)
        try:
            json.dump(data,f,ensure_ascii=False)
        except BaseException:
            f.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary,path)
    finally:
        temporary.unlink(missing_ok=True)


def register(catalog, sources):
    """One trusted project manifest lists files, their roles and expected byte hashes."""
    pins={}
    for source in sources:
        path=Path(source["path"])
        node,role,name=(source[k] for k in ("node","kind","name"))
        if role not in ("driver","test") or not all(re.fullmatch(r"[A-Za-z0-9_][\w.-]*",s,re.ASCII) for s in (name,node)):
            raise ValueError("invalid code source identity")
        data=path.read_bytes()
        sha=hashlib.sha256(data).hexdigest()
        if sha!=source["sha256"]:
            raise ValueError("code source differs from its pinned version: "+str(path))
        identity=f"{node}/{role}/{name}"
        if identity in pins:
            raise ValueError("duplicate code source identity: "+identity)
        pins[identity]=sha
        source_text=data.decode("utf-8-sig").replace("\r\n","\n")
        spans=function_spans(source_text)
        shard = dict(node=node,kind=role,name=name,sha256=sha,functions=spans,lines=source_text.split("\n"))
        calls = catalog/sha/CALL_INDEX
        if spans and not calls.exists():
            atomic_json(calls,direct_calls(source_text))
        index = catalog/sha/(MACRO_INDEX if path.suffix.lower() == ".h" else SOURCE_MACRO_INDEX)
        if path.suffix.lower() in (".h", ".c") and not index.exists():
            atomic_json(index,header_constants(source_text, allow_guard=path.suffix.lower() == ".h"))
        atomic_json(catalog/sha/(identity+".json"),shard)
    from code_dependencies import ensure_index
    for node in {identity.split("/")[0] for identity in pins}:
        ensure_index(catalog,pins,node)
    atomic_json(catalog/"active.json",pins)
    return pins


ARG = rf"(?:&?{IDENT}|0[xX][0-9A-Fa-f]+[UuLl]*|\d+[UuLl]*)"
CALL_EXPRESSION = rf"{IDENT}\s*\(\s*{ARG}(?:\s*,\s*{ARG})*\s*\)"
ANSWER_CALL = re.compile(rf"(?<![A-Za-z0-9_])({CALL_EXPRESSION})")
SOURCE_CALL = re.compile(rf"(?<=[;{{}}])\s*({CALL_EXPRESSION})\s*;")
MEMBER_VALUE = re.compile(rf"(?<=[;{{}}])\s*({IDENT}(?:(?:\.|->){IDENT})+)\s*=\s*"
                          r"([A-Z][A-Z0-9]*_[A-Z0-9_]+)\s*;")


def example_functions(files, answer):
    """Locate code operations explicitly used in an answer inside a broad example citation.

    A whole call, or two different named settings on different members in the same
    paragraph, must identify one definition across the cited examples. Return the
    original function, including its guards; never promote the author's prose.
    """
    if not any(identity.split("/")[1] == "test" for identity, *_ in files):
        return set()
    calls, values, eligible = {}, {}, set()
    for identity, _, name, shard, cited in files:
        is_example = identity.split("/")[1] == "test" and Path(name).suffix.lower() == ".c"
        allowed = None
        for symbol, (lo, hi) in shard["functions"].items():
            if not any(r["start"] <= hi and lo <= r["end"] for r in cited):
                continue
            key = (identity, symbol)
            raw = "\n".join(shard["lines"][lo-1:hi])
            source = MASK.sub(" ", re.sub(r"(?:\\|\?\?/)[ \t]*\n","",raw))
            for call in SOURCE_CALL.findall(source):
                if call.split("(",1)[0].strip() in ("if","while","switch","return","sizeof","_Alignof"):
                    continue
                calls.setdefault(re.sub(r"\s+", "", call), set()).add(key)
            values[key] = MEMBER_VALUE.findall(source)
            continued = lo > 1 and shard["lines"][lo-2].rstrip().endswith(("\\","??/"))
            if is_example and not continued and any(r["start"] <= lo and hi <= r["end"] for r in cited):
                if allowed is None:
                    allowed = unconditional_lines("\n".join(shard["lines"]))
                if all(n in allowed for n in range(lo, hi+1)):
                    eligible.add(key)
    matched = set()
    if not eligible:
        return matched
    for call in ANSWER_CALL.findall(answer):
        owners = calls.get(re.sub(r"\s+", "", call), set())
        if len(owners) == 1:
            matched.update(owners)
    for paragraph in re.split(r"\n\s*\n", answer):
        mentioned = set(re.findall(IDENT, paragraph))
        for key in eligible:
            matches = [(m,v) for m,v in values[key] if v in mentioned]
            if len({m for m,_ in matches}) < 2 or len({v for _,v in matches}) < 2:
                continue
            settings = {v for _,v in matches}
            if not any(other != key and settings <= {v for _,v in pairs}
                       for other,pairs in values.items()):
                matched.add(key)
    return matched & eligible


def cited_code(cfg, nodes, answer, refs, *, source_only=False):
    """Join an actual file citation to a uniquely named definition used in the engineering answer."""
    catalog=cfg.get("code_catalog")
    if not catalog or not refs:
        return []
    identifiers=set(re.findall(IDENT,answer))
    results={}
    sources = []
    for identity,sha in cfg.get("code_pins",{}).items():
        node, _, name = identity.split("/")
        if node in nodes:
            sources.append((identity, sha, name))
    registered = Counter((sha, name) for _, sha, name in sources) if source_only else {}
    files = []
    for identity,sha,name in sources:
        if source_only and registered[sha, name] != 1:
            continue
        cited=[r for r in refs if "page" not in r and r["sha256"]==sha and Path(r["path"]).name==name]
        if not cited:
            continue
        shard_path = Path(catalog)/sha/(identity+".json")
        shard=read_json(shard_path)
        files.append((identity,sha,name,shard,cited))
    examples = example_functions(files, answer)
    for identity,sha,name,shard,cited in files:
        spans = shard["functions"]
        if Path(name).suffix.lower() == ".h":
            index = Path(catalog)/sha/MACRO_INDEX
            if not index.exists():
                # Old registrations retain the complete lines of this exact file version.
                atomic_json(index,header_constants("\n".join(shard["lines"])))
            macros = read_json(index)
            for symbol in sorted(identifiers.intersection(macros).difference(spans)):
                first, last = macros[symbol]
                if any(r["start"] <= first and last <= r["end"] for r in cited):
                    results[f"code:sha256:{sha}#{identity}/{symbol}"] = "\n".join(shard["lines"][first-1:last])
        overlap = {s for s,(lo,hi) in spans.items() if any(r["start"]<=hi and lo<=r["end"] for r in cited)}
        selected = {s for s in overlap if s in identifiers or
                    any(spans[s][0]<=r["start"]<=r["end"]<=spans[s][1] for r in cited)}
        # A single explicit reference can cover a test and its callback. Only follow
        # names used in selected code and independently covered by the same citations.
        used = set()
        for symbol in selected:
            lo,hi=spans[symbol]
            definition="\n".join(shard["lines"][lo-1:hi])
            used.update(re.findall(IDENT,MASK.sub(" ",definition)))
        final_selected = selected | (used & overlap) | {s for owner,s in examples if owner==identity}
        for symbol in sorted(final_selected):
            lo,hi=spans[symbol]
            locator=f"code:sha256:{sha}#{identity}/{symbol}"
            quote="\n".join(shard["lines"][lo-1:hi])
            results[locator]=quote
        if Path(name).suffix.lower() == ".c" and final_selected:
            source_text = "\n".join(shard["lines"])
            index = Path(catalog)/sha/SOURCE_MACRO_INDEX
            if not index.exists():
                atomic_json(index, header_constants(source_text, allow_guard=False))
            macros = read_json(index)
            if not macros:
                continue
            allowed = unconditional_lines(source_text)
            member_uses = member_macro_uses(shard["lines"], spans, answer)
            for function in final_selected:
                lo, hi = spans[function]
                # Do not infer dependencies through conditional function bodies.
                if not set(range(lo, hi + 1)) <= allowed:
                    continue
                definition = "\n".join(shard["lines"][lo-1:hi])
                names = set(re.findall(IDENT, MASK.sub(" ", definition)))
                relevant = identifiers | member_uses.get(function, set())
                for symbol in sorted(names.intersection(relevant, macros).difference(spans)):
                    first, last = macros[symbol]
                    if last < lo and any(r["start"] <= first and last <= r["end"] for r in cited):
                        results[f"code:sha256:{sha}#{identity}/{symbol}"] = "\n".join(shard["lines"][first-1:last])
    # Older catalogs retain the pinned source shards. Derive their index when first reused.
    from code_dependencies import ensure_index
    if results and read_json(Path(catalog)/"active.json") == cfg["code_pins"]:
        for node in {ref.partition("#")[2].split("/")[0] for ref in results}:
            ensure_index(Path(catalog),cfg["code_pins"],node)
    return list(results.items())


if __name__=="__main__":
    if len(sys.argv)!=3:
        raise SystemExit("usage: code_sources.py CATALOG TRUSTED_FILE_MANIFEST.json")
    print(json.dumps(register(Path(sys.argv[1]),read_json(Path(sys.argv[2]))),ensure_ascii=False,indent=2))
