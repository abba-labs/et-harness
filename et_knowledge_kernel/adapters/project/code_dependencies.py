"""Index source-level macro uses in a pinned C file and its registered quoted includes."""
from collections import Counter, defaultdict
from pathlib import Path
import re

from code_sources import IDENT, atomic_json, directive_lines, read_json


TOKEN = re.compile(r'''(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[A-Za-z_]\w*|\.?\d[\w.]*|\#\#|\S)''', re.ASCII)


def parse_file(shard):
    lines, guard = directive_lines("\n".join(shard["lines"]), shard["name"].lower().endswith(".h"))
    definitions, includes, body, seen = {}, [], [], Counter()
    depth = 0
    for line, (start, end) in lines:
        directive = re.match(r"(?:#|%:)\s*(\w+)\b\s*(.*)", line)
        if not directive:
            if depth == bool(guard):
                body.append((start, end, line))
            continue
        op, args = directive.groups()
        if op in {"if", "ifdef", "ifndef"}:
            depth += 1
        elif op == "endif":
            depth -= 1
            if depth < 0 or (guard and depth == 0 and start != lines[-1][1][0]):
                return {}, [], [], seen
        elif op in {"else", "elif", "elifdef", "elifndef"} and depth <= bool(guard):
            return {}, [], [], seen
        elif op == "include":
            match = re.fullmatch(r'"([^"/\\]+\.h)"', args)
            if match:
                includes.append((start, match[1], depth == bool(guard)))
        elif op == "pragma":
            match = re.fullmatch(r'(?:push_macro|pop_macro)\s*\(\s*"('+IDENT+r')"\s*\)', args)
            if match:
                seen[match[1]] += 1
        elif op in {"define", "undef"}:
            match = re.match(IDENT, args)
            if not match:
                continue
            name = match[0]
            seen[name] += 1
            if op != "define" or depth != bool(guard) or name == guard:
                continue
            value = args[match.end():]
            params = None
            if value.startswith("("):
                formal = re.match(r"\(([^()]*)\)", value)
                if not formal:
                    continue
                params = [p.strip() for p in formal[1].split(",")] if formal[1].strip() else []
                if any(not re.fullmatch(IDENT,p) for p in params):
                    continue
                value = value[formal.end():]
            definitions[name] = (start, end, params, TOKEN.findall(value))
    if depth:
        return {}, [], [], seen
    return definitions, includes, body, seen


def arguments(tokens, opening):
    depth, values = 1, [[]]
    for i in range(opening + 1, len(tokens)):
        token = tokens[i]
        if token == ")":
            depth -= 1
            if not depth:
                return values, i + 1
        if token == "," and depth == 1:
            values.append([])
        else:
            values[-1].append(token)
        if token == "(":
            depth += 1
    return None, opening + 1


def dependencies(tokens, visible):
    found = set()
    remaining = 100_000

    class ExpansionLimit(Exception):
        pass

    def walk(words, active):
        nonlocal remaining
        remaining -= len(words)
        if remaining < 0 or len(active) >= 128:
            raise ExpansionLimit
        pos = 0
        while pos < len(words):
            name = words[pos]
            pos += 1
            if name not in visible or name in active:
                continue
            ref, params, replacement = visible[name]
            if params is not None:
                if words[pos:pos+1] != ["("]:
                    continue
                actual, end = arguments(words, pos)
                if actual == [[]] and not params:
                    actual = []
                if actual is None or len(actual) != len(params):
                    continue
                pos = end
                subst = dict(zip(params, actual))
                # A stringized or pasted token is not an ordinary macro expansion.
                expanded = []
                for i, token in enumerate(replacement):
                    if token in {"#", "##"} or (i and replacement[i-1] in {"#", "##"}) or replacement[i+1:i+2] == ["##"]:
                        continue
                    values = subst.get(token, [token])
                    if len(expanded) + len(values) > remaining:
                        raise ExpansionLimit
                    expanded.extend(values)
            else:
                expanded = replacement
            found.add(ref)
            # An object-like macro can name a function-like macro invoked at the use site.
            if len(expanded) == 1 and expanded[0] in visible and words[pos:pos+1] == ["("]:
                actual, end = arguments(words, pos)
                if actual is not None:
                    expanded = expanded + words[pos:end]
                    pos = end
            walk(expanded, active | {name})
    try:
        walk(tokens, set())
    except ExpansionLimit:
        # An extreme expansion stays unresolved, without preventing the function contribution.
        return []
    return sorted(found)


def ensure_index(catalog, pins, node):
    path = catalog/(node+".macro-uses-v1.json")
    scope = {k:v for k,v in pins.items() if k.split("/")[0] == node}
    if path.exists() and read_json(path)["pins"] == scope:
        return
    files, by_name = {}, defaultdict(list)
    for identity, sha in scope.items():
        shard = read_json(catalog/sha/(identity+".json"))
        files[identity] = (shard, *parse_file(shard))
        by_name[shard["name"]].append(identity)
    uses, definitions = {}, {}
    for identity, (shard, _, _, body, _) in files.items():
        starts = {first for first, _, _ in body}
        for function, (lo, hi) in shard["functions"].items():
            # Keep conditions on a definition or individual lines from being lost.
            if lo not in starts:
                continue
            counted, visible, visited = Counter(), {}, set()

            def include(owner, before, certain):
                if (owner,certain) in visited:
                    return
                visited.add((owner,certain))
                _, macros, children, _, seen = files[owner]
                counted.update(seen)
                for line, name, unconditional in children:
                    if line >= before:
                        continue
                    matches = by_name[name]
                    for child in matches:
                        include(child, float("inf"), certain and unconditional and len(matches)==1)
                if not certain:
                    return
                for name, (first,last,params,replacement) in macros.items():
                    if last < before:
                        ref = f"code:sha256:{scope[owner]}#{owner}/{name}"
                        visible[name] = (ref,params,replacement)
                        definitions[ref] = dict(file=files[owner][0]["name"],symbol=name,start=first,end=last,
                            quote="\n".join(files[owner][0]["lines"][first-1:last]))
            include(identity,lo,True)
            visible = {name:value for name,value in visible.items() if counted[name] == 1}
            # Tokenize each contiguous range independently across preprocessor branches.
            groups, group, prev = [], [], None
            for first,last,line in body:
                if not lo <= first <= last <= hi:
                    continue
                if prev is not None and re.search(r"(?m)^\s*(?:#|%:)", "\n".join(shard["lines"][prev:first-1])):
                    groups.append(group)
                    group = []
                group.extend(TOKEN.findall(line))
                prev = last
            groups.append(group)
            refs = sorted(set().union(*(dependencies(tokens,visible) for tokens in groups)))
            if refs:
                uses[f"code:sha256:{scope[identity]}#{identity}/{function}"] = refs
    needed = {ref for refs in uses.values() for ref in refs}
    atomic_json(path,dict(pins=scope,functions=uses,definitions={r:definitions[r] for r in sorted(needed)}))
