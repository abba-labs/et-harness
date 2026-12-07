"""Locate complete, printed configuration examples in the final bookmarked section."""
import re


WORD = r"[A-Za-z_][A-Za-z_0-9]*"
CALL = re.compile(rf"\s*({WORD})\s*\(\s*&\s*({WORD})\s*\)\s*;\s*")
MEMBER = re.compile(rf"\s*({WORD})\.({WORD})\s*=\s*({WORD}|0[xX][a-fA-F\d]+|\d+)\s*;\s*")
DEVICE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]{2,}\d{3,}[A-Za-z]?(?![A-Za-z0-9_])")
FOOTER = re.compile(r"^\s*(?:copyright|©|版权所有)", re.I)
FUNCTION = re.compile(rf"\b(?:static\s+)?void\s+{WORD}\s*\(\s*void\s*\)\s*\{{([^{{}}]*)\}}", re.S)


def title_confirms_part(title, part):
    # Edition titles may also carry a document number. Other parts in the
    # printed device family would leave the edition's applicability ambiguous.
    ids = DEVICE.findall(title)
    family = re.match(r"[A-Za-z]+", part)[0]
    return bool(ids and ids[0] == part and {i for i in ids if re.match(r"[A-Za-z]+", i)[0] == family} == {part})


def configuration_values(body):
    """Find one unambiguous init, field assignments and commit on the same object."""
    clean = re.sub(r"/\*.*?\*/|//[^\n]*", lambda m: "\n"*m[0].count("\n"), body, flags=re.S)
    functions = FUNCTION.findall(clean)
    if len(functions) != 1 or re.search(r"\b(?:if|switch|for|while|goto|return)\b|^[ \t]*#", clean, re.M):
        return []
    lines = functions[0].splitlines()
    blocks = []
    for i, line in enumerate(lines):
        start = CALL.fullmatch(line)
        if not start:
            continue
        fields = {}
        j = i+1
        while j < len(lines):
            member = MEMBER.fullmatch(lines[j])
            if not member or member[1] != start[2] or member[2] in fields:
                break
            fields[member[2]] = member[3]
            j += 1
        end = CALL.fullmatch(lines[j]) if j < len(lines) else None
        if end and end[2] == start[2] and end[1] != start[1] and len(fields) >= 2:
            blocks.append(list(fields.values()))
    return blocks[0] if len(blocks) == 1 else []


def simple_print_layout(page, header, furniture):
    """Reject body images and non-layout graphics. Cover artwork can repeat as a watermark."""
    blocks = page.get_text("blocks", sort=True)
    if not blocks or "".join(blocks[0][4].split()) != "".join(header.split()):
        return False
    if any(image["bbox"][3] > blocks[0][3] for image in page.get_image_info()):
        return False
    for shape in page.get_drawings():
        if str((shape["items"], shape["color"], shape["fill"])) in furniture:
            continue
        if len(shape["items"]) != 1:
            return False
        item = shape["items"][0]
        if item[0] == "re" and shape["fill"] and len(set(shape["fill"])) == 1:
            continue
        if item[0] == "l" and (item[1].x == item[2].x or item[1].y == item[2].y):
            continue
        return False
    return True


def terminal_example(pages, outline, pdf):
    if not outline:
        return None
    _, title, first = outline[-1]
    number, sep, name = title.strip().partition(" ")
    if not sep or not re.fullmatch(r"\d+(?:\.\d+)+", number) or not 1 < first < len(pdf):
        return None
    folios = range(first, len(pdf)+1)
    if not all(p in pages for p in folios):
        return None
    parts, required, fragments, body, headers = [], [], [], [], []
    compact = lambda s: "".join(s.split()).casefold()
    for p in folios:
        lines = pages[p]
        indexes = [i for i, line in enumerate(lines, 1) if line.strip()]
        if len(indexes) < 4 or not FOOTER.match(lines[indexes[-1]-1]):
            return None
        header, begin, end = indexes[0], indexes[1], indexes[-2]
        headers.append(lines[header-1].strip())
        if p == first and compact(lines[begin-1]) not in (compact(number+name), compact(name+number)):
            return None
        lo = header if p == first else begin
        parts.append([p, lo, end])
        required.append([p, begin, end])
        fragments.append("\n".join(s.strip() for s in lines[lo-1:end]).strip())
        body.extend(lines[begin-1:end])
    devices = set(DEVICE.findall(headers[0]))
    if len(set(headers)) != 1 or len(devices) != 1 or len("\n".join(fragments)) > 24000:
        return None
    if any(re.match(r"^\s*(?:图|表|figure|table)\s*\d", s, re.I) for s in body):
        return None
    values = configuration_values("\n".join(body))
    if not values:
        return None
    furniture = {str((s["items"], s["color"], s["fill"])) for s in pdf[0].get_drawings()}
    if not all(simple_print_layout(pdf[p-1], headers[0], furniture) for p in folios):
        return None
    return parts, fragments, dict(required=required, values=values, part=devices.pop())


def full_example_selected(meta, refs, answer, observed, path, digest):
    for page, lo, hi in meta["required"]:
        if not any(r.get("path") == path and r.get("sha256") == digest and r.get("page") == page
                   and type(r.get("start")) is int and type(r.get("end")) is int
                   and r["start"] <= lo <= hi <= r["end"] for r in refs):
            return False
        seen = (observed or {}).get((path, digest, page), {})
        if not all(i in seen for i in range(lo, hi+1)):
            return False
    for line in answer.splitlines():
        # Identifiers only locate an already cited whole section; the author never supplies its text.
        tokens = {w for w in re.findall(WORD, line) if "_" in w and len(w) >= 5}
        hits = {w: {v for v in meta["values"] if v == w or v.endswith("_"+w)} for w in tokens}
        if len({next(iter(values)) for values in hits.values() if len(values) == 1}) >= 2:
            return True
    return False


def example_statement(meta, parts, fragments, refs, answer, observed, path, digest):
    """Pick a directly used assignment first. Independently establish any readable context."""
    lines = {}
    for (page, start, end), fragment in zip(parts, fragments, strict=True):
        body = fragment.split("\n")
        if len(body) != end - start + 1:
            return None
        lines.update(((page, start + i), line) for i, line in enumerate(body))

    receipts = [r for r in refs if r.get("path") == path and r.get("sha256") == digest
                and all(type(r.get(k)) is int for k in ("page", "start", "end"))]
    cited = {(p, i) for p, i in lines
             if any(r["page"] == p and r["start"] <= i <= r["end"] for r in receipts)}
    seen = set()
    for (p, i), text in lines.items():
        received = (observed or {}).get((path, digest, p), {}).get(i)
        if received is not None and received.strip() == text.strip():
            seen.add((p, i))
    terms = set(re.findall(WORD, answer))
    statements = {}
    for pos, line in lines.items():
        assignment = MEMBER.fullmatch(line)
        if assignment and assignment[3] in meta["values"]:
            statements.setdefault(assignment[3], []).append(pos)
    primary = None
    for value in meta["values"]:
        positions = statements.get(value, [])
        if len(positions) != 1 or positions[0] not in cited or positions[0] not in seen:
            continue
        page, line = positions[0]
        precise = any(r["page"] == page and r["start"] == line == r["end"] for r in receipts)
        if precise or any(value == t or ("_" in t and len(t) >= 5 and value.endswith("_" + t))
                          for t in terms):
            primary = (page, line, lines[page, line])
            break
    if primary is None:
        return None

    # The title/introduction identifies this example. Its continuation contains
    # the applied configuration and consequences. Every added line must be seen.
    primary_page, primary_line, _ = primary
    exact_statement = any(r["page"] == primary_page and r["start"] == primary_line == r["end"]
                          for r in receipts)
    approved = False
    if len(seen) == len(lines):
        required = meta["required"]
        approved = exact_statement or full_example_selected(meta, receipts, answer, observed, path, digest)
        if not approved and len(required) > 1:
            (page, start, end), *rest = required
            declarations = [i for i in range(start, end + 1)
                            if re.fullmatch(rf"\s*(?:static\s+)?void\s+{WORD}\s*\(\s*void\s*\)\s*\{{?\s*", lines[page, i])]
            if len(declarations) == 1:
                intro = [i for i in range(start, declarations[0]) if lines[page, i].strip()]
                if len(intro) >= 2:
                    pointer = dict(meta, required=[[page, start, intro[-1]], *rest])
                    approved = full_example_selected(pointer, receipts, answer, observed, path, digest)
    ranges = []
    if approved:
        for page, line in sorted(cited):
            separate = exact_statement and page == primary_page and line in (primary_line, primary_line+1)
            if ranges and not separate and ranges[-1][0] == page and ranges[-1][2] + 1 == line:
                ranges[-1][2] = line
            else:
                ranges.append([page, line, line])
    return primary, ranges
