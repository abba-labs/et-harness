"""Identify conservative two-page, bordered API tables using printed geometry."""
import re

def compact(s):
    return re.sub(r"\s+", "", s)


def unique_line(lines, text):
    target = compact(text)
    hits = [i for i, line in enumerate(lines, 1) if compact(line) == target]
    return hits[0] if target and len(hits) == 1 else None


def cell_lines(page, table, lines, first, last, y_end):
    """Prove every character in the selected lines belongs to a printed cell.

    Match complete extracted text fragments, not approximate text lengths. A
    missing, repeated, merged or geometrically ambiguous fragment is rejected.
    """
    cells = [c for row in table.rows if row.bbox[1] < y_end for c in row.cells
             if c is not None and c[1] < y_end and c[3] <= y_end + .1]
    fragments = []
    for block in page.get_text('rawdict')['blocks']:
        for line in block.get('lines', []):
            chars = [c for span in line['spans'] for c in span['chars'] if not c['c'].isspace()]
            if not chars:
                continue
            def inside(c):
                x = (c['bbox'][0]+c['bbox'][2])/2
                y = (c['bbox'][1]+c['bbox'][3])/2
                return any(x0 <= x <= x1 and y0 <= y <= y1 for x0,y0,x1,y1 in cells)
            membership = [inside(c) for c in chars]
            if any(membership) and not all(membership):
                return False
            if all(membership):
                fragments.append(compact(''.join(c['c'] for c in chars)))
    if not fragments:
        return False
    unused = set(range(len(fragments)))
    for line in lines[first-1:last]:
        text = compact(line)
        if not text:
            continue
        choices = []
        def visit(pos, selected):
            if len(choices) > 1:
                return
            if pos == len(text):
                choices.append(selected)
                return
            seen = set()
            for i in sorted(unused.difference(selected)):
                value = fragments[i]
                if value and value not in seen and text.startswith(value, pos):
                    seen.add(value)
                    visit(pos+len(value), selected+[i])
        visit(0, [])
        if len(choices) != 1:
            return False
        unused.difference_update(choices[0])
    return not unused


def api_table_bundles(pdf, pages, scopes):
    """Yield only a bordered table whose continuation and end are unambiguous.

    The opening row names an API, its next row contains the same prototype,
    and the full-width next section on the following page repeats that name.
    Both page fragments must subsequently be checked against read receipts.
    """
    import pymupdf
    if hasattr(pymupdf, "no_recommend_layout"):
        pymupdf.no_recommend_layout()
    for p in sorted(pages):
        q = p + 1
        if q not in pages or not any(lo <= p < q <= hi for lo, hi in scopes):
            continue
        a, b = pdf[p-1], pdf[q-1]
        first, second = pages[p], pages[q]
        a_heads = [s.strip() for s in first if s.strip()]
        b_heads = [s.strip() for s in second if s.strip()]
        if not a_heads or not b_heads or a_heads[0] != b_heads[0]:
            continue
        if not any(re.search(r"\b[A-Za-z][A-Za-z0-9_]*_[A-Za-z0-9_]+\s*\(", s) for s in first):
            continue
        tables_a, tables_b = a.find_tables().tables, b.find_tables().tables
        matches = []
        for ta in tables_a:
            if len(ta.rows) < 3 or ta.bbox[3] < a.rect.height * .85:
                continue
            row0 = a.get_textbox(pymupdf.Rect(ta.rows[0].bbox))
            row1 = a.get_textbox(pymupdf.Rect(ta.rows[1].bbox))
            names = re.findall(r"\b[A-Za-z][A-Za-z0-9_]*_[A-Za-z0-9_]+\b", row0)
            if len(names) != 1 or not re.search(r"\b" + re.escape(names[0]) + r"\s*\(", row1):
                continue
            start = unique_line(first, row0)
            if not start:
                continue
            for tb in tables_b:
                if tb.bbox[1] > b.rect.height * .12 or any(abs(ta.bbox[i]-tb.bbox[i]) > 2 for i in (0,2)):
                    continue
                barriers = [row for row in tb.rows if len([c for c in row.cells if c is not None]) == 1
                            and row.bbox[2]-row.bbox[0] >= .95*(tb.bbox[2]-tb.bbox[0])]
                if not barriers:
                    continue
                barrier = b.get_textbox(pymupdf.Rect(barriers[0].bbox))
                stop = unique_line(second, barrier)
                if not stop or not re.search(r'(?<![A-Za-z0-9_])' + re.escape(names[0]) +
                                             r'(?![A-Za-z0-9_])', barrier):
                    continue
                start_second = next((i for i,s in enumerate(second,1) if i > 1 and s.strip()), None)
                end_second = stop-1
                while end_second and not second[end_second-1].strip():
                    end_second -= 1
                if not start_second or start_second > end_second:
                    continue
                # The one admissible endpoint is the one that accounts for every
                # glyph in the table cells, including a short final qualification.
                ends = [end for end in range(start, len(first)+1) if first[end-1].strip()
                        and cell_lines(a, ta, first, start, end, ta.bbox[3])]
                if len(ends) != 1 or not cell_lines(b, tb, second, start_second, end_second,
                                                    barriers[0].bbox[1]):
                    continue
                end_first = ends[0]
                matches.append(([p,start,end_first],[q,start_second,end_second]))
        if len(matches) == 1:
            parts = list(matches[0])
            fragments = [" ".join(" ".join(pages[n][lo-1:hi]).split()) for n,lo,hi in parts]
            yield parts, fragments
