"""Offline fact-level diagnosis. It does not write knowledge or change a policy."""
import re


def physical_coverage(wanted, receipt):
    digest = wanted.get("sha256")
    lo, hi = wanted.get("start"), wanted.get("end")
    if (not isinstance(digest,str) or not re.fullmatch("[0-9a-f]{64}",digest)
            or type(lo) is not int or type(hi) is not int or not 0 < lo <= hi):
        return None
    spans = sorted((p["start"],p["end"]) for p in receipt.get("physical_refs",[])
                   if p.get("sha256")==digest and p.get("page")==wanted.get("page")
                   and type(p.get("start")) is int and type(p.get("end")) is int
                   and 0 < p["start"] <= p["end"])
    for start, end in spans:
        if start > lo:
            break
        lo = max(lo,end+1)
        if lo > hi:
            return True
    return False if receipt.get("physical_refs_complete") is True else None


def locate(case, meanings):
    ref, obs = case["reference"], case["observations"]
    source = ref["source"]
    causes, details = [], []

    def record(cause, detail):
        if cause and cause not in causes:
            causes.append(cause)
        details.append(detail)

    def contains(stage):
        item = obs[stage]
        if not item["available"]:
            return None
        if source is not None and source in item["refs"]:
            return True
        if ref.get("physical_ref"):
            return physical_coverage(ref["physical_ref"],item)
        return False if source is not None else None

    def meaning(stage):
        return meanings.get(stage, "unknown") if obs[stage]["available"] else "unknown"

    inventory, first, later = map(contains, ("inventory", "b_first", "b_later"))
    draft, final = meaning("b_draft"), meaning("b_final")
    if source is None and not ref.get("physical_ref"):
        stock = obs["inventory"]
        scopes = stock.get("verification_scopes", {})
        docs_only = (set(scopes)==set(stock["refs"]) and
                     all(s in ("versioned_manual","versioned_code","svd_field") for s in scopes.values()))
        limit = (ref["role"] == "board_record" and ref.get("locator") is None
                 and stock["available"] and docs_only)
        record("source_absence" if limit else "undetermined",
               "本题的独立参照和本次库存均未提供相应板测记录。" if limit else "尚无足够的来源标识用于追踪。")
        if final == "opposite":
            record("answer", "最终答复与已知的证据边界相反。")
    elif inventory is False:
        submitted = contains("a_submitted")
        if submitted is True:
            record("storage", "提交清单含该出处，查询时的库存清单缺少它。")
        elif submitted is False and (contains("a_citations") or
                any(key in obs["a_citations"]["refs"] for key in ref.get("citation_aliases", ())) or
                meaning("a_citations") == "supported"):
            record("authoring", "A 的回执可关联该事实，提交清单缺少它。")
        else:
            record("undetermined", "库存缺少该出处，但现有记录无法确定它停在哪一步。")
    elif inventory is True:
        if first is False:
            record(None if later is True else "retrieval", "库存中有该出处。"+(
                "补查后才送达。" if later is True else "首批缺少该出处。"))
        elif first is None and later is not True:
            record("undetermined", "缺少首批送达记录。")
        if (first is True or later is True) and final in ("absent", "opposite"):
            record("answer", "草稿已说明该事实，最终答复丢失或反转了它。" if draft == "supported"
                   else "出处已送达，最终答复仍缺少该事实或与它相反。")
        if final == "opposite" and "answer" not in causes:
            record("answer", "最终答复与封存事实相反。")
    else:
        record("undetermined", "库存回执缺失。")
    if final == "unknown" and (first or later or not causes):
        record("undetermined", "无法核对最终陈述。")
    if not details:
        details.append("出处与最终陈述均可核对，本事实无需调整。")
    steps = {"authoring":"追踪 A 的引用到提交入口", "storage":"核对写入回执和库存快照",
             "retrieval":"对照首批结果和补查", "answer":"对照草稿和最终交付",
             "source_absence":"保留证据边界", "undetermined":"补齐缺失的回执或来源位置"}
    return dict(id=case["id"], causes=causes, details=details, next_checks=[steps[c] for c in causes],
                draft=draft, final=final, inventory=inventory, first=first, later=later)
