"""Build a trusted, page-local index from a project's pinned PDF originals."""
import hashlib
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from code_sources import atomic_json, read_json
from manual_examples import example_statement, full_example_selected, terminal_example, title_confirms_part
from manual_sections import continued_tables, page_endings, section_bundles, table
from manual_tables import api_table_bundles


IDENTITY = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")


def document_key(name):
    """Encode a display basename for a locator without including the host's directory."""
    if not name or name in (".", "..") or not name.isprintable() or "/" in name or "\\" in name:
        raise ValueError("Invalid manual basename")
    return quote(name, safe="._-")
END = re.compile(r"""[.!?。！？](?:[”’"')\]]+)?$""")
NUMBERED_HEADING = re.compile(r"^\d+(?:\.\d+)+\s+\S")
PRINTED_LABEL = re.compile(r"^([^\s].{0,65}?)\s{4,}(\S.*)$")
LAYOUT_INTRO = re.compile(r"The following (?:figure|table) (?:shows|lists|illustrates) "
                          r"the (?:(?:bit|field|register) )?(?:assignments|layout|fields)\.", re.I)


def joined(lines, first, last):
    return " ".join(" ".join(lines[first-1:last]).split())


def heading(lines, first, last):
    value = joined(lines, first, last)
    return first == last and not re.fullmatch(r"[\s\d\-/–]+", value) and (NUMBERED_HEADING.match(value) or
        (len(value) <= 100 and not END.search(value) and not value.endswith((",", "，", ":", "：", ";", "；"))
         and not PRINTED_LABEL.match(lines[first-1].strip())))


@dataclass(frozen=True)
class PrintedLine:
    x: float
    size: float
    bold: bool
    fixed_pitch: bool


def print_styles(page, wanted):
    """Join the page reader's lines to actual PDF glyphs, ignoring artificial column spaces."""
    baselines = defaultdict(list)
    for block in page.get_text("rawdict", flags=3)["blocks"]:  # text and spaces, no images
        for line in block.get("lines", []):
            if tuple(line["dir"]) == (1, 0):
                for span in line["spans"]:
                    baselines[round(span["origin"][1])].append(span)
    result = {}
    for spans in baselines.values():
        spans.sort(key=lambda s: s["origin"][0])
        glyphs = [c for s in spans for c in s["chars"] if c["c"].strip()]
        text = "".join(c["c"] for c in glyphs)
        if text not in wanted:
            continue
        # Repeated lines and superimposed columns cannot locate a unique printed line.
        if text in result:
            result[text] = None
            continue
        widths = [c["bbox"][2]-c["bbox"][0] for c in glyphs if c["c"].isascii() and c["c"].isalnum()]
        fixed = (len({c["c"] for c in glyphs if c["c"].isascii() and c["c"].isalnum()}) >= 4 and
                 min(widths) > 0 and max(widths) <= 1.04 * min(widths))
        result[text] = PrintedLine(spans[0]["origin"][0], spans[0]["size"],
                                   all(s["flags"] & 16 for s in spans), fixed)
    return result


def split_example_headings(page, lines, blocks):
    """Separate an attached inset-example heading from its explanatory prose.

    Require the preceding prose margin, a bold full line, indented normal text,
    and a following multi-line fixed-pitch example. Emphasis alone cannot split
    a paragraph from a later qualification. Keep the original page line numbers.
    """
    candidates = []
    for i in range(1, len(blocks)-1):
        first, last = blocks[i]
        code, code_end = blocks[i+1]
        before = blocks[i-1][1]
        if (first < last and code < code_end and heading(lines, first, first)
                and END.search(lines[before-1].strip()) and END.search(lines[last-1].strip())):
            candidates.append((first, [before, first, first+1, code, code+1]))
    if not candidates or not hasattr(page, "get_textpage"):
        return blocks
    keys = {n:"".join(lines[n-1].split()) for _, group in candidates for n in group}
    styles = print_styles(page, set(keys.values()))
    split = set()
    for first, group in candidates:
        aligned = [styles.get(keys[n]) for n in group]
        if None in aligned:
            continue
        before, title, body, code, following = aligned
        if (not before.bold and title.bold and not body.bold
                and abs(title.x-before.x) <= title.size * .5 and body.x-title.x >= title.size
                and code.fixed_pitch and following.fixed_pitch):
            split.add(first)
    result = []
    for first, last in blocks:
        if first in split:
            result.append([first, first])
            first += 1
        result.append([first, last])
    return result


def page_end_prose(lines, blocks):
    """Do not infer table or column relationships when closing at a page edge."""
    for lo, hi in blocks:
        for i in range(lo,hi+1):
            row = lines[i-1]
            text = row.strip()
            if table(text) or re.match(r"^(?:Figure|图)\s*\d",text,re.I):
                return False
            label = PRINTED_LABEL.match(text)
            if label:
                # A short lead-in may sit beside its hanging paragraph; keep both together.
                # Independent side-by-side rows or text returning left are ambiguous.
                indent = len(row)-len(row.lstrip())
                if (i != lo or lo == hi or len(label[1].split())>8 or re.search(r"[.?!。！？,:：;；]",label[1])
                        or any(len(s)-len(s.lstrip()) <= indent for s in lines[lo:hi])):
                    return False
    return True


def property_rows(lines, blocks):
    """Locate a closed two-column property list followed by its separate figure/table introduction."""
    for pos in range(2, len(blocks)-1):
        lo, hi = blocks[pos]
        intro = blocks[pos-1]
        next_block = joined(lines, *blocks[pos+1])
        if not joined(lines, *intro).endswith((":", "：")) or not LAYOUT_INTRO.fullmatch(next_block):
            continue
        # Keep the numbered subject and short lead-in. Another heading, table or
        # unclosed prose between them makes the subject ambiguous.
        head = pos-2
        while head >= 0 and not NUMBERED_HEADING.match(joined(lines, *blocks[head])):
            if blocks[head][0] != blocks[head][1] or not END.search(joined(lines, *blocks[head])):
                break
            head -= 1
        if head < 0 or blocks[head][0] != blocks[head][1] or not NUMBERED_HEADING.match(joined(lines, *blocks[head])):
            continue
        start_col = len(lines[lo-1])-len(lines[lo-1].lstrip())
        labels = []
        for i in range(lo, hi+1):
            line = lines[i-1]
            if len(line)-len(line.lstrip()) > start_col+2:
                continue
            cell = PRINTED_LABEL.fullmatch(line.strip())
            if not cell or not re.fullmatch(r"[A-Za-z][A-Za-z -]*", cell[1]):
                labels = []
                break
            labels.append(i)
        if len(labels) < 2 or labels[0] != lo:
            continue
        for first, stop in zip(labels, [*labels[1:], hi+1]):
            yield first, stop-1, [blocks[head][0], intro[1]]


def indexed_page(page, lines=None, page_ending=None):
    """Keep complete local sections or clearly separated labelled rows, with their lead-in.

    Read receipts use PyMuPDF's sorted physical-page lines. An unbounded continuation,
    an isolated heading, and an unclosed sentence do not define a publishable passage.
    """
    if lines is None:
        lines = page.get_text(sort=True).splitlines()
    nonempty = [i for i, line in enumerate(lines, 1) if line.strip()]
    blocks = []
    for i in nonempty:
        if blocks and i == blocks[-1][1]+1:
            blocks[-1][1] = i
        else:
            blocks.append([i, i])
    blocks = split_example_headings(page, lines, blocks)
    passages = {}

    def add(first, last, context, anchors):
        if not END.search(lines[last-1].strip()):
            return
        excerpt = joined(lines, first, last)
        if not excerpt or len(excerpt) > 24000:
            return
        prefix = joined(lines, *context) if context else ""
        if len(prefix) + len(excerpt) > 24000:
            return
        passages[f"L{first}-L{last}"] = dict(start=first, end=last, anchors=anchors,
            context=context, quote=prefix+"\n"+excerpt if prefix else excerpt)

    # Block boundaries retain the line numbers in the file-reading tool.
    # A section must begin on this page. Common running headers at the very top alone
    # cannot authorize a continuation from the preceding page.
    headings = [(i, lo, hi) for i, (lo, hi) in enumerate(blocks)
                if heading(lines, lo, hi) and (i > 0 or NUMBERED_HEADING.match(lines[lo-1].strip()))]
    for n, (block_i, head, _) in enumerate(headings):
        next_i = headings[n+1][0] if n+1 < len(headings) else len(blocks)
        # At the page edge a running footer or folio cannot close a section.
        # A numbered next section is a boundary even if its body starts on the next page.
        closed = next_i < len(blocks) and (next_i < len(blocks)-1
            or NUMBERED_HEADING.match(joined(lines, *blocks[next_i])))
        body = blocks[block_i+1:next_i]
        if not body:
            continue
        # Discard printed page footers. An unfinished final body is not safe to cut
        # at a page boundary, even if it contains an earlier completed sentence.
        while body and (body[-1][0] > 1 and
                        (re.search(r"copyright|©|all rights reserved", joined(lines, *body[-1]), re.I)
                         or re.fullmatch(r"[\s\d\-/–]+", joined(lines, *body[-1])))):
            body.pop()
        if not body:
            continue
        if not closed and page_ending == (head, body[-1][1]):
            if not page_end_prose(lines,body):
                continue
            closed = True
        labelled = []
        for lo, hi in body:
            labels = []
            for i in range(lo, hi+1):
                match = PRINTED_LABEL.match(lines[i-1].strip())
                if match and not re.search(r"[.?!。！？,:：;；]", match[1]) and len(match[1].split()) <= 8:
                    labels.append(i)
            # At least two separate rows establish that the wide gap is a label column.
            if len(labels) >= 2 and labels[0] == lo:
                labelled.append((lo, hi, labels))
        if labelled:
            # A trailing paragraph can qualify more than one labelled alternative.
            # Its scope cannot be inferred from the column geometry alone.
            if (not closed or len(labelled) != 1 or labelled[0][:2] != tuple(body[-1])
                    or not END.search(lines[body[-1][1]-1].strip())):
                continue
            for lo, hi, labels in labelled:
                def indent(i):
                    return len(lines[i-1])-len(lines[i-1].lstrip())
                # A line returning to the label column can be a common exception
                # after the last row even if the extractor inserted no blank line.
                label_indent = max(indent(i) for i in labels)
                if any(indent(i) <= label_indent for i in range(lo, hi+1) if i not in labels):
                    continue
                for row, first in enumerate(labels):
                    last = labels[row+1]-1 if row+1 < len(labels) else hi
                    add(first, last, [head, lo-1], [[first, last]])
        elif closed:
            # Consecutive prose paragraphs under one heading share scope. Keep them
            # together so an adjacent restriction or exception is available to B.
            lo, hi = body[0][0], body[-1][1]
            if not END.search(lines[hi-1].strip()):
                continue
            add(lo, hi, [head, lo-1], body)
    for first, last, context in property_rows(lines, blocks):
        if not any(p["start"] <= first and last <= p["end"] for p in passages.values()):
            add(first, last, context, [[first, last]])
            if row := passages.get(f"L{first}-L{last}"):
                row["labelled_property"] = True
    continued = list(continued_tables(lines))
    retired = [key for key,p in passages.items()
               if any(lo <= p["end"] and (p["context"] or [p["start"]])[0] <= hi
                      for lo,hi in continued)]
    for key in retired:
        del passages[key]
    return dict(passages=passages, retired=retired) if retired else dict(passages=passages)


def register(catalog, sources):
    """Replace the active scope manifest only after all pinned originals have indexed."""
    import pymupdf
    catalog = Path(catalog)
    active_path = catalog/"active.json"
    previous = read_json(active_path) if active_path.exists() else {}
    active = {}
    editions = {}
    for source in sources:
        node, name, digest = (source[key] for key in ("node", "name", "sha256"))
        if not IDENTITY.fullmatch(node) or not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Invalid manual source identity or digest")
        identity = f"{node}/manual/{document_key(name)}"
        if identity in active:
            raise ValueError("Duplicate manual source identity: "+identity)
        data = Path(source["path"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Original manual differs from registered version")
        ranges = source["pages"]
        active[identity] = dict(sha256=digest, title=source.get("title") or name, pages=ranges)
        if digest not in editions:
            editions[digest] = (data, [])
        editions[digest][1].append(identity)

    # Shards belong to an edition. Index shared pages once; authorization stays per IP.
    for digest, (data, identities) in editions.items():
        scopes = [r for identity in identities for r in active[identity]["pages"]]
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            if (any(not active[i]["pages"] for i in identities) or
                any(len(r)!=2 or any(type(v) is not int for v in r)
                    or not 1<=r[0]<=r[1]<=len(pdf) for r in scopes)):
                raise ValueError("Invalid physical page range for manual source")
            pages,shards = {},{}
            for p in sorted({p for lo,hi in scopes for p in range(lo,hi+1)}):
                pages[p] = pdf[p-1].get_text(sort=True).splitlines()
            outline = pdf.get_toc()
            def boundary_lines(p):
                return pdf[p-1].get_text(sort=True).splitlines() if 1 <= p <= len(pdf) else []
            endings = page_endings(pages, outline, boundary_lines)
            for p, lines in pages.items():
                shards[p] = dict(sha256=digest, page=p, **indexed_page(pdf[p-1],lines,endings.get(p)))
            allowed = {identity:[] for identity in identities}
            for parts,fragments,anchors in section_bundles(pages,outline,scopes):
                key = "+".join(f"p{p}-L{lo}-L{hi}" for p,lo,hi in parts)
                first,last = parts[0][0],parts[-1][0]
                shards[first].setdefault("bundles",{})[key] = parts
                for (p,lo,hi),fragment in zip(parts,fragments):
                    shards[p].setdefault("fragments",{})[f"L{lo}-L{hi}"] = fragment
                    if anchors.get(p):
                        shards[p].setdefault("references",{})[key] = dict(
                            start=lo,end=hi,context=None,anchors=anchors[p],
                            # Only running margins and whitespace were removed across these edges.
                            bounds=[lo if p==first else 1, hi if p==last else len(pages[p])])
                for i in identities:
                    if any(lo<=first and last<=hi for lo,hi in active[i]["pages"]):
                        allowed[i].append(key)
            for parts, fragments in api_table_bundles(pdf, pages, scopes):
                key = "+".join(f"p{p}-L{lo}-L{hi}" for p,lo,hi in parts)
                first, last = parts[0][0], parts[-1][0]
                if key in shards[first].get("bundles", {}):
                    continue
                shards[first].setdefault("bundles", {})[key] = parts
                for (p,lo,hi), fragment in zip(parts, fragments):
                    shards[p].setdefault("fragments", {})[f"L{lo}-L{hi}"] = fragment
                    shards[p].setdefault("references", {})[key] = dict(
                        start=lo, end=hi, context=None, anchors=[[lo,hi]],
                        bounds=[lo,hi], require_full_read=True)
                for i in identities:
                    if any(lo <= first <= last <= hi for lo,hi in active[i]["pages"]):
                        allowed[i].append(key)
            example = terminal_example(pages, outline, pdf)
            if example:
                parts, fragments, metadata = example
                first, last = parts[0][0], parts[-1][0]
                key = "+".join(f"p{p}-L{lo}-L{hi}" for p,lo,hi in parts)
                owners = [i for i in identities if title_confirms_part(active[i]["title"], metadata["part"])
                          and any(lo <= first <= last <= hi for lo,hi in active[i]["pages"])]
                if owners and key not in shards[first].get("bundles", {}):
                    shards[first].setdefault("bundles", {})[key] = parts
                    shards[last].setdefault("examples", {})[key] = metadata
                    for (p,lo,hi), fragment in zip(parts, fragments):
                        shards[p].setdefault("fragments", {})[f"L{lo}-L{hi}"] = fragment
                    for i in owners:
                        allowed[i].append(key)
            for p,shard in shards.items():
                dest = catalog/digest/f"p{p}.json"
                retired = set(shard.get("retired",[]))
                if dest.exists():
                    prior = read_json(dest)
                    retired.update(prior.get("retired",[]))
                    retired.update(prior.get("passages",{}).keys()-shard["passages"].keys())
                if retired:
                    shard["retired"] = sorted(retired - shard["passages"].keys())
                atomic_json(dest,shard)
            for i in identities:
                pin = active[i]
                prior = previous.get(i,{})
                retired = set(prior.get("retired",[])) if prior.get("sha256")==digest else set()
                for p,shard in shards.items():
                    if any(lo<=p<=hi for lo,hi in pin["pages"]):
                        retired.update(f"p{p}-{k}" for k in shard.get("retired",[]))
                pin.update(bundles=sorted(allowed[i]),retired=sorted(retired))
    atomic_json(active_path, active)
    return {key: value["sha256"] for key, value in active.items()}


SYMBOL = re.compile(r"(?<![A-Za-z0-9_])[A-Z][A-Z0-9_]+(?:\.[A-Z][A-Z0-9_]*)*(?![A-Za-z0-9_])")
SENTENCE = re.compile(r"[。！？\n]+|(?<=[.!?])\s+")
QUOTED = re.compile(r'"([^"\n]+)"|“([^”\n]+)”|「([^」\n]+)」')


def match_wide_citation(passages, ref, answer, observed):
    """Locate a quoted fragment or co-occurring identifiers inside an actually read span.

    Check uniqueness against all cited lines, including non-publishable tables and
    headings. Only the stored, complete passage can subsequently go to the kernel.
    """
    first, last = ref["start"], ref["end"]
    if not answer or not all(i in observed for i in range(first, last+1)):
        return None
    lines = {i:observed[i] for i in range(first, last+1)}
    plain = " ".join(" ".join(lines.values()).split())
    quotes = []
    for match in QUOTED.finditer(answer):
        phrase = " ".join(match[match.lastindex].split())
        if len(phrase) >= 18 and plain.count(phrase) == 1:
            quotes.append(phrase)
    # Only a co-occurrence within one sentence may resolve a broad citation.
    # Digits alone, ordinary words and identifiers in source-file paths add no evidence.
    prose = re.sub(r"(?:[A-Za-z]:[\\/]|https?://)\S+", " ", answer)
    answer_terms = [set(SYMBOL.findall(s)) for s in SENTENCE.split(prose)]
    occurrences = {}
    for i, line in lines.items():
        for term in SYMBOL.findall(line):
            occurrences.setdefault(term, set()).add(i)
    selected = []
    for p in passages:
        lo, hi = p["start"], p["end"]
        if not first <= lo <= hi <= last:
            continue
        body = " ".join(" ".join(lines[i] for i in range(lo,hi+1)).split())
        if any(phrase in body for phrase in quotes):
            selected.append(p)
            continue
        local = {term for term, hits in occurrences.items() if lo <= min(hits) and max(hits) <= hi}
        for sentence in SENTENCE.split(body):
            available = local.intersection(SYMBOL.findall(sentence))
            # A fully-qualified register.field is independently identifying if
            # it occurs only in this passage throughout the observed citation.
            if any(len(hit:=available & used) >= 2 or
                   (p.get("labelled_property") and any("." in term for term in hit)) for used in answer_terms):
                selected.append(p)
                break
    return selected[0] if len(selected) == 1 else None


def cited_passages(catalog, pins, nodes, refs, answer="", pdf_lines=None, *, example_contexts=None):
    """Map verified file receipts to one unambiguous whole source passage per citation."""
    catalog = Path(catalog)
    active = read_json(catalog/"active.json")
    cache = {}
    found = {}
    def page_shard(digest, page):
        key = digest, page
        if key not in cache:
            cache[key] = read_json(catalog/digest/f"p{page}.json")
        shard = cache[key]
        if shard["sha256"] != digest or shard["page"] != page:
            raise ValueError("Manual page identity does not match the active version")
        return shard
    for ref in refs:
        page, start, end = (ref.get(k) for k in ("page", "start", "end"))
        if not all(type(v) is int for v in (page, start, end)) or not (page > 0 and 1 <= start <= end):
            continue
        digest = ref.get("sha256")
        matches = [ident for ident, entry in active.items()
                   if ident.partition("/")[0] in nodes and entry["sha256"] == digest == pins.get(ident)
                   and any(first <= page <= last for first, last in entry["pages"])]
        if len(matches) != 1:
            continue
        shard = page_shard(digest,page)
        pin = active[matches[0]]
        links = [dict(piece, bundle=key) for key,piece in shard.get("references",{}).items()
                 if key in pin.get("bundles",[]) and
                 any(lo<=end and start<=hi for lo,hi in piece["anchors"])]
        passages = [p for key,p in shard["passages"].items()
                    if f"p{page}-{key}" not in pin.get("retired",[]) and
                    any(lo <= end and start <= hi for lo, hi in p["anchors"]) and
                    not any(b["start"]<=p["start"] and p["end"]<=b["end"] for b in links)]
        passages.extend(links)
        p = passages[0] if len(passages) == 1 else None
        bounds = (p.get("bounds") or [p["context"][0] if p["context"] else p["start"],p["end"]]) if p else None
        if not p or start < bounds[0] or end > bounds[1]:
            observed = (pdf_lines or {}).get((ref.get("path"), digest, page), {})
            p = match_wide_citation(passages, ref, answer, observed)
        if not passages:
            for key, meta in shard.get("examples", {}).items():
                if key not in pin.get("bundles", []) or not title_confirms_part(pin["title"], meta["part"]):
                    continue
                first = int(key.partition("-")[0][1:])
                parts = page_shard(digest, first)["bundles"][key]
                fragments = [page_shard(digest, n)["fragments"][f"L{lo}-L{hi}"] for n,lo,hi in parts]
                match = example_statement(meta, parts, fragments, refs, answer, pdf_lines, ref["path"], digest)
                if match:
                    (n, line, text), cited = match
                    prefix = f"manual:sha256:{digest}#{matches[0]}/"
                    locator = f"{prefix}p{n}-L{line}-L{line}"
                    found[locator] = text
                    if cited and example_contexts is not None:
                        example_contexts[locator] = dict(source_ref=prefix + key, cited=cited, read=parts)
                    continue
                if full_example_selected(meta, refs, answer, pdf_lines, ref.get("path"), digest):
                    p = {"bundle": key}
        if p:
            if "bundle" in p:
                location = p["bundle"]
                first = int(location.partition("-")[0][1:])
                parts = page_shard(digest,first)["bundles"][location]
                if not any(lo<=parts[0][0]<=parts[-1][0]<=hi for lo,hi in pin["pages"]):
                    continue
                if p.get("require_full_read") and any(
                    not all(i in (pdf_lines or {}).get((ref.get("path"), digest, n), {})
                            for i in range(lo,hi+1)) for n,lo,hi in parts):
                    continue
                quote = "\n".join(page_shard(digest,n)["fragments"][f"L{lo}-L{hi}"] for n,lo,hi in parts)
            else:
                location = f"p{page}-L{p['start']}-L{p['end']}"
                quote = p["quote"]
            found[f"manual:sha256:{digest}#{matches[0]}/{location}"] = quote
    return list(found.items())


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: manual_sources.py MANIFEST.json CATALOG_DIR")
    manifest = Path(sys.argv[1]).resolve()
    sources = read_json(manifest)
    for source in sources:
        source["path"] = manifest.parent / source["path"]
    print(json.dumps(register(Path(sys.argv[2]), sources), ensure_ascii=False))
