"""Publish a cited manual passage without changing the engineering agent's response."""
import re
from time import perf_counter


def handoff_manual(cfg, nodes, refs, request, answer="", pdf_lines=None, *, selected_refs=None):
    started = perf_counter()
    from manual_sources import cited_passages
    rows = []
    submissions = 0
    contexts = {}
    try:
        passages = cited_passages(cfg["manual_catalog"], cfg["manual_pins"], nodes, refs, answer, pdf_lines,
                                  example_contexts=contexts)
    except (OSError, ValueError, KeyError) as exc:
        passages = []
        rows.append(dict(status="error", key="manual_catalog", error=str(exc)))
    selected = perf_counter()
    for locator, text in passages:
        if selected_refs is not None:
            edition, _, key = locator.partition("#")
            parts = re.findall(r"p(\d+)-L(\d+)-L(\d+)", key.rsplit("/",1)[-1])
            if not any(edition == "manual:sha256:" + r["sha256"] and r.get("page") == int(p)
                       and "start" in r and r["start"] <= int(hi) and r["end"] >= int(lo)
                       for p,lo,hi in parts for r in selected_refs):
                rows.append(dict(key=locator, ref=locator, status="reference_only"))
                continue
        submissions += 1
        try:
            payload = dict(source_ref=locator, fact=text)
            detail = {}
            if locator in contexts:
                try:
                    receipt = request("contribute", **payload, manual_context=contexts[locator])
                except ValueError as exc:
                    problem = exc.args[0] if exc.args else None
                    if not isinstance(problem, dict) or problem.get("code") != "invalid_manual_context":
                        raise
                    # Let the kernel recheck the directly quoted line on its own.
                    detail["context_error"] = problem["code"]
                    submissions += 1
                    receipt = request("contribute", **payload)
            else:
                receipt = request("contribute", **payload)
            rows.append(dict(key=locator, ref=locator, status=receipt["status"], receipt=receipt, **detail))
        except (ValueError, RuntimeError, OSError) as exc:
            rows.append(dict(key=locator, status="error", error=str(exc)))
    finished = perf_counter()
    timing = dict(select_ms=round((selected-started)*1000, 3),
                  submit_ms=round((finished-selected)*1000, 3),
                  total_ms=round((finished-started)*1000, 3),
                  submissions=submissions, additional_model_calls=0)
    return rows, timing


def manual_context_citations(context):
    def location(ranges):
        return "、".join(f"第 {p} 页 {lo}–{hi} 行" for p, lo, hi in ranges) or "无"

    return (f"原投稿直接引用 {location(context['cited'])}。"
            f"系统从投稿者读过的同版同一示例补入 {location(context['supplemented'])}。")


def manual_card(card, node, pins):
    """Deliver the pinned document's wording with a human-readable, portable location."""
    if card.get("knowledge_state") != "reviewed" or card.get("version_conflict"):
        return None
    ref = card["source_ref"]
    prefix, _, key = ref.partition("#")
    identity, _, span = key.rpartition("/")
    digest = pins.get(identity)
    owner, _, filename = identity.partition("/manual/")
    if not digest or prefix != "manual:sha256:" + digest or owner != node or not filename:
        return None
    proof = card.get("verification", {})
    segments = []
    for piece in span.split("+"):
        match = re.fullmatch(r"p([1-9][0-9]{0,5})-L([1-9][0-9]*)-L([1-9][0-9]*)", piece)
        if not match:
            return None
        page, start, end = map(int, match.groups())
        if end < start or (segments and (page,start) <= (segments[-1][0],segments[-1][2])):
            return None
        segments.append([page,start,end])
    if len(segments) > 1 and (proof.get("segments") != segments or segments[0][0] == segments[-1][0]):
        return None
    page, start, end = segments[0]
    title = proof.get("title") or proof.get("file") or filename
    manual = dict(file=filename, title=title, sha256=digest, page=page, start=start, end=end)
    location = "、".join(f"第 {p} 页，正文第 {lo}–{hi} 行" for p,lo,hi in segments)
    if len(segments) > 1:
        manual["segments"] = segments
    if proof.get("context_lines"):
        first, last = proof["context_lines"]
        manual["context_lines"] = [first, last]
        location += f"；同页上下文第 {first}–{last} 行"
    quote = card["proposal"]["quote"]
    text = f"手册说明 · {title} · PDF {location}\n{quote}"
    if proof.get("direct_assignment"):
        text = f"此版本手册的示例赋值 · {title} · A 直接引用 {location}\n{quote}"
        manual["direct"] = segments
        context = card.get("manual_context")
        if context and context["source_ref"].rpartition("/")[0] == ref.rpartition("/")[0]:
            manual["example_context"] = {k: context[k] for k in ("source_ref", "input_id", "cited", "supplemented")}
            text += "\n" + manual_context_citations(context) + "\n下列为该示例的完整正文，页间略去重复页眉、页脚和空行。\n"
            numbered = iter(context["quote"].split("\n"))
            for p, lo, hi in context["read"]:
                text += f"第 {p} 页\n" + "\n".join(
                    f"{i} {next(numbered)}" for i in range(lo, hi+1)) + "\n"
    return dict(kind="knowledge", node=node, ref=ref, text=text, version=card["version"],
                manual=manual)
