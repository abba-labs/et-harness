"""Index a printed, bookmarked section when its boundary crosses a page break."""
from collections import defaultdict
import re


SECTION = re.compile(r"^(\d+(?:\.\d+)+)\s*(?::\s*|\s+)(.+)$")
TABLE = re.compile(r"^(?:Table|表)\s*(\d+(?:[.\-–]\d+)*)\s+(.+)$", re.I)
CONTINUATION = re.compile(r"\s*[(（](?:continued|续(?:表)?)[）)]\s*$", re.I)
FOOTER = re.compile(r"copyright|©|all rights reserved", re.I)


def compact(text):
    return " ".join(text.split())


def title(text):
    match = SECTION.fullmatch(compact(text))
    return (match[1], match[2].casefold()) if match else None


def table(text):
    match = TABLE.fullmatch(compact(text))
    if not match:
        return None
    continued = CONTINUATION.search(match[2])
    return (match[1], CONTINUATION.sub("", match[2]).strip().casefold()), bool(continued)


def continued_tables(lines):
    """Suppress the whole continued table, including repeated column headings."""
    for n, line in enumerate(lines, 1):
        caption = table(line)
        if caption and caption[1]:
            end = next((m for m in range(n+1,len(lines)+1)
                        if title(lines[m-1]) or table(lines[m-1])), len(lines)+1)
            yield n, end-1


def printed_title(lines, label):
    hits = [i for i, line in enumerate(lines, 1) if title(line) == label]
    # A running header can repeat exactly the same title. Never select between duplicates.
    return hits[0] if len(hits) == 1 else None


def content_end(lines):
    rows = [i for i,l in enumerate(lines,1) if l.strip()]
    if not rows:
        return 0
    for n in rows[-3:]:
        if FOOTER.search(lines[n-1]):
            # An annotation after the folio may still qualify the preceding text.
            following = [lines[i-1].strip() for i in rows if i > n]
            if all(re.fullmatch(r"(?:non[- ]?)?confidential|public|[\d\s\-–/]+", s, re.I)
                   for s in following):
                return n-1
            return 0
    return rows[-1]-1 if re.fullmatch(r"[\d\s\-–/]+",lines[rows[-1]-1].strip()) else rows[-1]


def head_block(lines):
    nonempty = [i for i,l in enumerate(lines,1) if l.strip()]
    if not nonempty:
        return ()
    first = nonempty[0]
    last = first
    while last < len(lines) and lines[last].strip():
        last += 1
    return tuple(compact(line) for line in lines[first-1:last])


def page_endings(pages, outline, read_lines):
    """Verify a leaf ends at the foot of its page, using only the next title as a boundary."""
    result = {}
    for (level, name, start), (next_level, next_name, end) in zip(outline, outline[1:]):
        if start not in pages or end != start+1 or level < next_level:
            continue
        lines = pages[start]
        heading, following = title(name), title(next_name)
        if not heading or not following:
            continue
        first = printed_title(lines, heading)
        last = content_end(lines)
        if not first or last <= first or not any(s.strip() for s in lines[last:]):
            continue
        while last > first and not lines[last-1].strip():
            last -= 1
        next_lines = pages[end] if end in pages else read_lines(end)
        header, next_header = head_block(lines), head_block(next_lines)
        if (len(header) < 2 or header[:-1] != next_header[:-1] or not title(header[-1])
                or title(next_header[-1]) != following):
            continue
        # In this layout the running section name is repeated at the start of the body.
        # Any text before the next printed title might qualify the current page.
        body = [s for s in lines if s.strip()][len(header):]
        next_body = [s for s in next_lines if s.strip()][len(next_header):]
        if (body and title(body[0]) == title(header[-1]) and next_body
                and title(next_body[0]) == following and printed_title(next_body, following) == 1):
            result[start] = (first, last)
    return result


def parts_for(pages, start, end, heading, following):
    first_line = printed_title(pages[start], heading)
    boundary = printed_title(pages[end], following)
    if not first_line or not boundary:
        return []
    # Compare running headers against the trusted leading margin of the start page.
    # Other layouts remain unjoined if a header cannot be distinguished from prose.
    header = head_block(pages[start])
    if not header or first_line <= len(header):
        return []
    parts = []
    for page in range(start, end+1):
        lines = pages[page]
        if head_block(lines) != header:
            return []
        lo = first_line if page == start else next(i for i,l in enumerate(lines,1) if l.strip()) + len(header)
        hi = boundary-1 if page == end else content_end(lines)
        while lo <= hi and not lines[lo-1].strip():
            lo += 1
        while lo <= hi and not lines[hi-1].strip():
            hi -= 1
        if lo > hi or any(title(l) for l in lines[lo if page==start else lo-1:hi]):
            return []
        parts.append([page,lo,hi])
    return parts


def section_bundles(pages, outline, scopes):
    """Return ordered source fragments and anchors eligible to identify each bundle."""
    for (level, name, start), (next_level, next_name, end) in zip(outline, outline[1:]):
        before, after = title(name), title(next_name)
        if (not before or not after or level < next_level or start >= end or
            not any(lo <= start and end <= hi for lo,hi in scopes)):
            continue
        parts = parts_for(pages,start,end,before,after)
        if not parts:
            continue
        fragments = [compact(" ".join(pages[p][lo-1:hi])) for p,lo,hi in parts]
        if sum(len(f)+1 for f in fragments)>24000 or not re.search(r"[.!?。！？][’”')\]]?$",fragments[-1]):
            continue
        captions = []
        for page,lo,hi in parts:
            for i in range(lo,hi+1):
                value = table(pages[page][i-1])
                if value:
                    captions.append((page,i,*value))
        anchors = defaultdict(list)
        if captions:
            # A numbered, identically named table must begin within this leaf and continue
            # at a later page. An unpaired caption cannot inherit the leaf's qualifications.
            originals = {}
            for p, i, identity, continued in captions:
                if not continued:
                    if identity in originals:
                        break
                    originals[identity] = p
                elif identity not in originals or originals[identity] >= p:
                    break
                else:
                    hi = next(part[2] for part in parts if part[0]==p)
                    hi = min([j-1 for q,j,*_ in captions if q==p and j>i] or [hi])
                    nonempty = [j for j in range(i+1,hi+1) if pages[p][j-1].strip()]
                    if len(nonempty)>1:
                        # Skip the repeated column-heading line; only table data identifies this unit.
                        anchors[p].append([nonempty[1],nonempty[-1]])
            else:
                if anchors:
                    yield parts, fragments, anchors
            continue
        if any(re.search(r"^(?:Figure|图)\s*\d", pages[p][i-1].strip(), re.I)
               for p,lo,hi in parts for i in range(lo,hi+1)):
            continue
        for p,lo,hi in parts:
            body = [i for i in range(lo + (p==start),hi+1) if pages[p][i-1].strip()]
            if body:
                anchors[p].append([body[0],body[-1]])
        if len(anchors)==len(parts):
            yield parts, fragments, anchors
