"""Read-only stdio MCP tool for exact files named in one project task."""
import hashlib
import json
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
import re
import sys


def task_materials(task, workspace, resources):
    """Resolve named files and directory scopes against project resources."""
    task = task.replace("\\", "/")
    files = []
    directories = {}
    workspace = Path(workspace).resolve()
    paths = [(workspace / item).resolve() for item in resources]
    recognized = []
    def mentioned(path, extra=()):
        variants = {path.as_posix(), *extra}
        if path != workspace and path.is_relative_to(workspace):
            variants.add(path.relative_to(workspace).as_posix())
        flags = re.IGNORECASE if sys.platform == "win32" else 0
        spans = [m.span() for v in variants for m in re.finditer(
            r"(?<![a-zA-Z0-9_./:-])" + re.escape(v) + r"/?(?![a-zA-Z0-9_./-])", task, flags)]
        recognized.extend(spans)
        return bool(spans)
    def inside_known_path(match):
        start, end = match.span(1 if match.group(1) else 2)
        return any(lo <= start and end <= hi for lo, hi in recognized)
    directory_candidates = {workspace}
    for item,path in zip(resources,paths):
        if mentioned(path,[str(item).replace("\\", "/")]) and not path.is_dir():
            files.append(str(path))
        directory_candidates.add(path if path.is_dir() else path.parent)
        if path.is_relative_to(workspace):
            directory_candidates.update(p for p in path.parents if p.is_relative_to(workspace))
    for directory in sorted(directory_candidates):
        if mentioned(directory):
            directories[str(directory)] = [str(p) for p in paths if p != directory and p.is_relative_to(directory) and not p.is_dir()]
            files.extend(directories[str(directory)])
    # Support new project files without requiring their names in every project profile.
    for match in re.finditer(r"""[`"']([^`"'\n]+\.[\w]{1,12})[`"']|(?<![\w./:])((?:[A-Za-z]:/|\.{0,2}/|[A-Za-z0-9_-]+/)[^\s，。；、：！？`"'<>|]+?\.[A-Za-z0-9]{1,12})(?=$|[\s，。；、：！？,;)])""",task):
        if inside_known_path(match):
            continue
        value = match.group(1) or match.group(2)
        if "://" in value or ("/" not in value and not (workspace/value).is_file()):
            continue
        path = (workspace/value).resolve()
        if path.is_dir():
            directories.setdefault(str(path),[])
        elif str(path) not in files:
            files.append(str(path))
    # Track a literal directory with no mapped resources as an unresolved request.
    for m in re.finditer(r"""[\x60"']([^\x60"'\n]+)[\x60"']|(?<![\w./:])((?:[A-Za-z]:/|/|\./|\.\./)[^\s，。；、：！？\x60"'<>|]+)""",task):
        if inside_known_path(m):
            continue
        literal=m.group(1) or m.group(2)
        raw=literal.rstrip("/")
        directory_label = re.match(r"\s*(?:目录|文件夹|directory\b|folder\b)",task[m.end():],re.I)
        explicit_path = Path(raw).is_absolute() or raw.startswith(("./","../"))
        if not raw or "://" in raw or not (explicit_path or directory_label or literal.endswith("/")):
            continue
        p=(workspace/raw).resolve()
        if str(p) in directories or str(p) in files:
            continue
        if p.is_dir() or (not p.exists() and (directory_label or literal.endswith("/") or not p.suffix)):
            directories[str(p)] = []
    return list(dict.fromkeys(files)), directories


def named_files(task, workspace, resources):
    return task_materials(task,workspace,resources)[0]


def required_materials(task, workspace, resources):
    """Resolve reading commands separately from files merely offered as references."""
    required, folders = set(), set()
    group = False
    for clause in re.split(r"[。；;，\n]+", task):
        optional = re.search(r"可按需|按需(?:参考|查阅|对照)|仅供|供参考|可选|(?:可(?:以)?|供|无需|不必)对照|不必(?:阅读|查看|读)|optional|as needed",clause,re.I)
        command = re.search(r"核对|阅读|查阅|查看|必读|(?:请|先|必须)?读(?=\s)|请读|逐[一份个]|\bread\b|\breview\b|\bcheck\b",clause,re.I)
        if not command:
            command = re.match(r'''\s*(?:请|先|再|务必|必须|逐一)*对照(?=\s|[`'"/]|所列|下列|以下|上述|这|资料|文件|手册|[一二三四五六七八九十\d]+份)''',clause)
        files, dirs = task_materials(clause,workspace,resources)
        if optional:
            group = False
        elif command and not files and not dirs:
            group = bool(re.search(r"资料|材料|文件|目录|下列|下面|以下|listed|files|sources|documents",clause,re.I))
        if not optional and (group or command):
            required.update(files)
            folders.update(dirs)
    return required, folders


def verified_citation(key, reads, digests):
    """Resolve a file:line citation only against the version and lines actually read."""
    page_ref = re.fullmatch(r"(.+\.pdf)#page=([1-9]\d*)(?::L([1-9]\d*)(?:[-–]L?([1-9]\d*))?)?",key.strip(),re.I)
    match = page_ref or re.fullmatch(r"(.+?)(?::L?|#L)([1-9]\d*)(?:[-–]L?([1-9]\d*))?", key.strip())
    if not match:
        return None
    if page_ref:
        raw, page, start, end = page_ref.groups()
        page = int(page)
    else:
        raw, start, end = match.groups()
        page = None
        if Path(raw).suffix.lower()==".pdf":
            return None
    path = Path(raw)
    matches = [p for p in reads if Path(p) == path or (not path.is_absolute() and
               ".." not in path.parts and Path(p).parts[-len(path.parts):] == path.parts)]
    if len(matches) != 1:
        return None
    name = matches[0]
    if name not in digests:
        try:
            digests[name] = hashlib.sha256(Path(name).read_bytes()).hexdigest()
        except OSError:
            digests[name] = None
    rows = [r for r in reads[name] if r.get("page")==page and r["sha256"]==digests[name]]
    if not rows:
        return None
    ref = dict(path=name,sha256=digests[name])
    if page is not None:
        ref["page"] = page
        if start is None:
            return ref
    lo,hi = int(start),int(end or start)
    cursor = lo
    for row in sorted(rows,key=lambda r:r["start"]):
        if row["start"] <= cursor <= row["end"]:
            cursor = row["end"] + 1
    if hi < lo or cursor <= hi:
        return None
    return dict(ref,start=lo,end=hi)


def answer_svd_citations(answer, reads, digests):
    """Recover standard Markdown file:line links using the same read receipts."""
    return answer_file_citations(answer, reads, digests, ".svd")


DISPLAY_LABEL = re.compile(r"^(?:\[([\w.-]+)\][:：]?|([\w.-]+)[:：])[ \t]+")
LINE_RANGE = r"L?[1-9]\d*(?:[-–]L?[1-9]\d*)?"
LINE_LIST = re.compile(rf"(.+?)([:#])({LINE_RANGE}(?:\s*[,，]\s*{LINE_RANGE})*)$")


def _file_ranges(address, reads, digests):
    if ref := verified_citation(address, reads, digests):
        return [ref]
    group = LINE_LIST.fullmatch(address)
    if not group:
        return []
    location, separator, ranges = group.groups()
    if not re.search(r"[,，]", ranges) or (separator == "#" and not ranges.startswith("L")):
        return []
    refs = []
    for span in re.split(r"\s*[,，]\s*",ranges):
        ref = verified_citation(location+separator+"L"+span.removeprefix("L"),reads,digests)
        if not ref:
            return []
        refs.append(ref)
    return refs


def file_evidence_refs(keys, reads, digests):
    """Resolve each evidence item to its recorded spans, without filling any gaps."""
    resolved, labels = {}, {}
    for key in keys:
        address = key.strip()
        if exact := _file_ranges(address, reads, digests):
            resolved[key] = exact
            continue
        label = DISPLAY_LABEL.match(address)
        if label:
            labels.setdefault(label[1] or label[2],set()).add(key)
            address = address[label.end():]
            if exact := _file_ranges(address, reads, digests):
                resolved[key] = exact
                continue
        if not re.search(r"[;；]", address):
            continue
        pieces = [_file_ranges(part.strip(),reads,digests) for part in re.split(r"[;；]",address)]
        if all(pieces):
            resolved[key] = [ref for item in pieces for ref in item]
    for group in labels.values():
        if len(group)>1:
            for key in group:
                resolved.pop(key,None)
    return resolved


MARKDOWN_LINK = re.compile(r"\[([^\]\n]*)\]\((?:<([^>\n]+)>|([^()\n]+))\)")
PDF_ADDRESS = re.compile(r"""
    (?:\[\d+\]\s*)?
    (?:(?:(?P<label>[\w.-]+)\s+)?(?:手册|PDF|manual)|(?P<file>[\w.-]+\.pdf))
    \s*[,，]?\s*(?P<physical>物理)?\s*第?\s*(?P<page>[1-9]\d*)\s*页
    (?:\s*[,，]\s*第?\s*\d+(?:\.\d+)*\s*[章节])?
    \s*[,，]\s*第?\s*(?P<start>[1-9]\d*)
    (?:\s*[-–—～~至]\s*(?P<end>[1-9]\d*))?\s*行
""", re.I | re.X)


def prose_pdf_citations(answer, reads, digests):
    """Resolve a short, self-contained physical page and line address in running text."""
    pdfs = [path for path in reads if Path(path).suffix.lower() == ".pdf"]
    if not pdfs:
        return
    # Do not reinterpret a link label when the actual link was to another file or failed verification.
    for line in MARKDOWN_LINK.sub("…", answer).splitlines():
        if "页" not in line or "行" not in line:
            continue
        asides = [m[1] or m[2] for m in re.finditer(r"（([^（）]+)）|\(([^()]+)\)", line)]
        for part in [*asides, *re.split(r"[；;。]", line)]:
            match = PDF_ADDRESS.fullmatch(part.strip())
            if not match:
                continue
            if not match["physical"] and re.search(r"印刷|纸本|书内|页脚|printed", line, re.I):
                continue
            names = pdfs
            label = match["file"] or match["label"]
            if label:
                label = label.casefold()
                names = []
                for path in pdfs:
                    name = Path(path).name.casefold()
                    stem = Path(name).stem
                    # Manuals often start the filename with their alphanumeric publication number.
                    publication = re.split(r"[_ .-]", stem, maxsplit=1)[0]
                    if label in (name, stem) or (label == publication and re.search(r"\d", publication)):
                        names.append(path)
            if len(names) == 1:
                start, end = match["start"], match["end"] or match["start"]
                ref = verified_citation(f"{names[0]}#page={match['page']}:L{start}-L{end}", reads, digests)
                if ref:
                    yield ref


def answer_file_citations(answer, reads, digests, suffix, *, desktop_paths=False):
    """Match citations of one file type to the actual bytes and lines read for the task."""
    result = []
    pdf = suffix.lower() == ".pdf"
    anchor = r"#page=[1-9]\d*(?::L[1-9]\d*(?:[-–]L?[1-9]\d*)?)?" if pdf else r"(?::L?|#L)[1-9]\d*(?:[-–]L?[1-9]\d*)?"
    for link in MARKDOWN_LINK.finditer(answer):
        target = (link.group(2) or link.group(3)).strip()
        if not re.search(re.escape(suffix)+anchor+"$",target,re.I):
            continue
        if desktop_paths and re.match(r"^/[A-Za-z]:/",target):
            target=target[1:]
        ref = verified_citation(target,reads,digests)
        if ref is None:
            continue
        span = re.search(r"(?<!\d)(\d+)\s*[-–～~]\s*(\d+)\s*行",link.group(1))
        if span and (ref.get("start") == ref.get("end") == int(span[1]) or pdf and "start" not in ref):
            address = ref["path"] + (f"#page={ref['page']}" if pdf else "")
            extended = verified_citation(f"{address}:L{span[1]}-L{span[2]}",reads,digests)
            if extended:
                ref = extended
        if ref not in result:
            result.append(ref)
    if pdf:
        for ref in prose_pdf_citations(answer, reads, digests):
            if ref not in result:
                result.append(ref)
    return result


@lru_cache(maxsize=2)
def pdf_pages(data):
    """Keep a lazy page-text reader for the exact immutable bytes in this MCP process."""
    try:
        import pymupdf
    except ImportError as exc:
        raise ValueError("PDF text reading requires PyMuPDF in the project host Python") from exc
    doc = pymupdf.open(stream=data,filetype="pdf")
    if doc.needs_pass:
        doc.close()
        raise ValueError("This PDF is encrypted")

    # Repeated find requests often scan more pages than a small page-count cache
    # can retain. Keep the extracted strings, splitting only the requested page.
    texts = OrderedDict()
    text_bytes = 0
    budget = 8 * 1024 * 1024
    def lines(page):
        nonlocal text_bytes
        if page in texts:
            texts.move_to_end(page)
            return texts[page].splitlines()
        text = doc[page-1].get_text(sort=True)
        size = sys.getsizeof(text)
        if size <= budget:
            while text_bytes + size > budget:
                _, oldest = texts.popitem(last=False)
                text_bytes -= sys.getsizeof(oldest)
            texts[page] = text
            text_bytes += size
        return text.splitlines()
    return doc, lines


def heading_key(text):
    # PDF bookmarks can place a colon after the section number while the printed heading does not.
    compact = " ".join(text.casefold().split())
    return re.sub(r"^(\d+(?:\.\d+)*|[a-z](?:\.\d+)+)\s*[:：]\s*", r"\1 ", compact)


@lru_cache(maxsize=2)
def pdf_outline(doc):
    try:
        toc = doc.get_toc()
    except (ValueError, RuntimeError):
        return []
    parents = []
    entries = []
    for idx, (level, title, page) in enumerate(toc):
        parents = parents[:level-1]
        path = [*parents, " ".join(title.split())]
        parents = path
        if not 1 <= page <= len(doc):
            continue
        key = heading_key(title)
        name = re.sub(r"^(?:\d+(?:\.\d+)*|[a-z](?:\.\d+)+)\.?\s+", "", key)
        following = toc[idx+1] if idx+1 < len(toc) else None
        entries.append((name, key, page, path, following))
    return entries


def outline_results(doc, lines_for_page, query, first_page, first_line, count, budget, filename):
    """Keep find's first hit; also surface source bookmarks that name the requested subject."""
    search = heading_key(query)
    if not search:
        return []
    candidates = [entry for entry in pdf_outline(doc) if entry[2] >= first_page and
                  (search in entry[:2] or len(search)>=4 and entry[0].startswith(search+" "))]
    exact = [entry for entry in candidates if search in entry[:2]]
    matches = exact or candidates
    result = [dict(section=path, page=page) for _,_,page,path,_ in matches[:3]]
    if len(matches) != 1 or not exact:
        return result
    _, key, page, _, following = matches[0]
    # A short, verifiable span can be included in the *same* tool reply. Bookmarks
    # alone (including ambiguous ones and those without a printed boundary) give no read receipt.
    if not following or not page <= following[2] <= min(page+1, len(doc)):
        return result
    end_page = following[2]
    def printed_line(number, label):
        hits = [n for n,line in enumerate(lines_for_page(number),1) if heading_key(line)==label]
        return hits[0] if len(hits)==1 else None
    lo = printed_line(page,key)
    stop = printed_line(end_page,heading_key(following[1]))
    if lo is None or stop is None or (page,lo)<(first_page,first_line) or (page,lo)>=(end_page,stop):
        return result
    excerpts = []
    remaining = min(count, 64)
    for number in range(page,end_page+1):
        lines = lines_for_page(number)
        start = lo if number==page else 1
        end = stop-1 if number==end_page else len(lines)
        while start<=end and not lines[end-1].strip():
            end-=1
        if end < start:
            continue
        remaining -= end-start+1
        if remaining < 0:
            return result
        portion = list(enumerate(lines[start-1:end],start))
        budget -= sum(len(t) for _,t in portion)
        if budget < 0:
            return result
        excerpts.append(dict(page=number,start=start,end=end,lines=portion,
                             citation=f"{filename}#page={number}:L{start}-L{end}"))
    result[0]["excerpts"] = excerpts
    return result


def pdf_field_quotes(entries, evidence, reads):
    """Locate verbatim field descriptions in the same printed row of a PDF the task read."""
    terms = {}
    for key in dict.fromkeys(evidence):
        row = entries.get(key,{})
        if row.get("kind")=="local" and row.get("ref","").startswith("svd:") and row.get("text"):
            terms[key]=(key.rsplit(".",1)[-1],row["text"])
    matches = []
    if not terms:
        return matches
    for name, receipts in reads.items():
        pages = {r["page"] for r in receipts if "page" in r}
        if not pages:
            continue
        try:
            data = Path(name).read_bytes()
        except OSError:
            continue
        digest = hashlib.sha256(data).hexdigest()
        pages = {r["page"] for r in receipts if "page" in r and r["sha256"]==digest}
        if not pages:
            continue
        doc, _ = pdf_pages(data)
        outline = [(depth,re.sub(r"^\s*\d+(?:\.\d+)*\.?\s+","",title).strip().upper(),
                    number,dest["to"].y) for depth,title,number,dest in doc.get_toc(simple=False)
                   if number>0 and hasattr(dest.get("to"),"y")]
        for page in sorted(pages):
            blocks = doc[page-1].get_text("blocks")
            words = doc[page-1].get_text("words")
            for key,(field,quote) in terms.items():
                labels = [w for w in words if w[4].casefold()==field.casefold()]
                locations = [b for b in blocks if "".join(b[4].split())=="".join(quote.split())
                             and sum(w[2]<=b[0]+1 and b[1]<=(w[1]+w[3])/2<=b[3] for w in labels)==1]
                if len(locations)==1:
                    section = {}
                    for depth,title,number,y in outline:
                        if (number,y) <= (page,locations[0][1]):
                            section = {d:v for d,v in section.items() if d<depth}
                            section[depth]=(title,number)
                    parts = key.upper().split(".")
                    if len(parts)!=3 or section.get(2,("",))[0]!=parts[1] or 1 not in section:
                        continue
                    chapter, first_page = section[1]
                    if chapter!=parts[0]:
                        if chapter!=parts[0].rstrip("0123456789") or not re.search(
                                r"(?<!\w)"+re.escape(parts[0])+r"(?!\w)",doc[first_page-1].get_text(),re.I):
                            continue
                    matches.append(dict(key=key,quote=quote,page=page,path=name,sha256=digest,
                                        bbox=list(locations[0][:4]),verification="verbatim_pdf_row"))
    return matches


def read_lines(args, files):
    path = args["path"]
    if path not in files or str(Path(path).resolve()) != path:
        raise ValueError("File is outside this task's named materials")
    start, count = args.get("start",1), args.get("count",60)
    if type(start) is not int or start < 1 or type(count) is not int or not 1 <= count <= 120:
        raise ValueError("Use a positive line number and a count from 1 to 120")
    data = Path(path).read_bytes()
    match = args.get("find")
    pdf = Path(path).suffix.lower()==".pdf"
    meta = {}
    if pdf:
        doc, get_lines = pdf_pages(data)
        total_pages = len(doc)
        first = args.get("page",1)
        if type(first) is not int or not 1<=first<=total_pages:
            raise ValueError(f"PDF page must be between 1 and {total_pages}")
        pages = range(first,total_pages+1) if match else [first]
    else:
        if "page" in args:
            raise ValueError("page is only available for PDF files")
        lines = data.decode("utf-8-sig").splitlines()
        pages = [None]
    for page in pages:
        if pdf:
            lines = get_lines(page)
            meta = dict(page=page,total_pages=total_pages)
        if not match:
            break
        offset = start if page==pages[0] else 1
        found = next((i for i,s in enumerate(lines[offset-1:],offset) if match.casefold() in s.casefold()),None)
        if found is not None:
            start = found
            break
    else:
        raise ValueError("No matching text in the searchable document")
    selected = list(enumerate(lines[start-1:start-1+count],start))
    while len(selected)>1 and sum(len(s) for _,s in selected)>24000:
        selected.pop()
    if selected and len(selected[0][1])>24000:
        raise ValueError("Line exceeds the text reader's 24000 character limit")
    if not selected or not any(s.strip() for _,s in selected):
        raise ValueError("No text in this line range")
    if pdf:
        last = selected[-1][0]
        meta["citation"] = f"{path}#page={page}:L{start}-L{last}"
        if match:
            meta["matched_citation"] = f"{path}#page={page}:L{start}"
            bookmarks = outline_results(doc, get_lines, match, first, args.get("start",1), count,
                                        min(8000, 24000-sum(len(s) for _,s in selected)), path)
            if bookmarks:
                meta["matching_sections"] = bookmarks
    return dict(path=path,sha256=hashlib.sha256(data).hexdigest(),start=start,
                end=selected[-1][0],total=len(lines),lines=selected,**meta)


def serve(files, svd_context=None):
    field_ids = None
    if svd_context:
        from svd_read_objects import ReadFieldIDs
        field_ids = ReadFieldIDs(*svd_context)
    tool = dict(name="read_lines",description="Read numbered lines of an original file. For PDF, lines are local to "
                "the physical page and citation identifies the PDF page and returned lines. An optional find "
                "searches forward from the given page and line. count stops at the end of that page.",
        inputSchema=dict(type="object",additionalProperties=False, required=["path"],properties={
            "path":dict(type="string",enum=files),"start":dict(type="integer",minimum=1),
            "count":dict(type="integer",minimum=1,maximum=120),"find":dict(type="string"),
            "page":dict(type="integer",minimum=1,description="1-based physical PDF page")}),
        annotations=dict(readOnlyHint=True,destructiveHint=False,openWorldHint=False))
    for raw in sys.stdin.buffer:
        msg=json.loads(raw)
        if "id" not in msg:
            continue
        method=msg.get("method")
        response=dict(jsonrpc="2.0",id=msg["id"])
        if method=="initialize":
            response["result"]=dict(protocolVersion=msg["params"]["protocolVersion"],
                capabilities={"tools":{}},serverInfo=dict(name="project_files",version="1"))
        elif method=="tools/list":
            response["result"]={"tools":[tool]}
        elif method=="tools/call" and msg["params"].get("name")==tool["name"]:
            try:
                result=read_lines(msg["params"]["arguments"],files)
                if field_ids and Path(result["path"]).suffix.lower()==".svd":
                    ids=field_ids.for_receipt(result)
                    if ids:
                        result["本地原文条目"]=ids
                text=json.dumps(result,ensure_ascii=False)
                failed=False
            except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
                text=str(exc)
                failed=True
            response["result"]=dict(isError=failed,content=[dict(type="text",text=text)])
        elif method=="ping":
            response["result"]={}
        else:
            response["error"]=dict(code=-32601,message="Method not available")
        sys.stdout.buffer.write(json.dumps(response,ensure_ascii=True).encode()+b"\n")
        sys.stdout.buffer.flush()


def audited_excerpts(reply, args, editions):
    sections = reply.get("matching_sections")
    if not sections or not args.get("find") or "page" not in reply:
        return
    path = reply["path"]
    if path not in editions:
        try:
            data = Path(path).read_bytes()
            editions[path] = hashlib.sha256(data).hexdigest(), pdf_pages(data)
        except (OSError, ValueError, RuntimeError):
            editions[path] = None
    current = editions[path]
    if not current or current[0] != reply["sha256"]:
        return
    doc, get_lines = current[1]
    for section in sections:
        for excerpt in section.get("excerpts",[]):
            page,lo,hi = (excerpt.get(k) for k in ("page","start","end"))
            if (not all(type(v) is int for v in (page,lo,hi)) or not 1<=page<=len(doc)
                    or not 1<=lo<=hi or excerpt.get("citation")!=f"{path}#page={page}:L{lo}-L{hi}"):
                continue
            physical = get_lines(page)
            if hi<=len(physical) and excerpt.get("lines")==[[i,physical[i-1]] for i in range(lo,hi+1)]:
                yield dict(sha256=reply["sha256"],page=page,start=lo,end=hi), excerpt["lines"]


def audit_reads(files, events, pdf_lines=None):
    result={f:[] for f in files}
    editions={}
    for event in events:
        item=event.get("item",{})
        if (event.get("type")!="item.completed" or item.get("type")!="mcp_tool_call"
                or item.get("server")!="project_files" or item.get("tool")!="read_lines"
                or item.get("error") or item.get("status")=="failed"):
            continue
        for part in (item.get("result") or {}).get("content",[]):
            try:
                reply=json.loads(part["text"])
                if (reply["path"] in result and reply["path"]==item.get("arguments",{}).get("path")
                        and reply["lines"]):
                    result[reply["path"]].append({k:reply[k] for k in ("start","end","sha256","page") if k in reply})
                    if pdf_lines is not None and "page" in reply:
                        key = (reply["path"], reply["sha256"], reply["page"])
                        pdf_lines.setdefault(key, {}).update(reply["lines"])
                    for span, rows in audited_excerpts(reply,item["arguments"],editions):
                        result[reply["path"]].append(span)
                        if pdf_lines is not None:
                            pdf_lines.setdefault((reply["path"],reply["sha256"],span["page"]),{}).update(rows)
            except (KeyError,TypeError,ValueError):
                continue
    return result


if __name__=="__main__":
    args=sys.argv[1:]
    if args[:1]==["--svd-context"]:
        serve(args[2:],json.loads(args[1]))
    else:
        serve(args)
