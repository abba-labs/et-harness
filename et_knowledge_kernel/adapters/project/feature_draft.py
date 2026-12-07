"""Connect a host's existing feature proposal to the evidence accepted for this delivery."""


def classify_delivery(plugin, draft, handoff, entries):
    # Only the project host supplies the draft. Model evidence strings cannot grant
    # permissions, choose another actor's input, or advance the catalog revision.
    if not isinstance(draft, dict):
        raise ValueError("Expected a feature draft object")
    parent = draft.get("parent")
    if (not isinstance(parent, str) or parent not in plugin.config["peripherals"]
            or plugin.config["peripherals"][parent] not in plugin.routed_peripherals):
        return dict(status="pending", reason="parent_outside_task")
    label, revision = draft.get("label"), draft.get("revision")
    if not isinstance(label, str) or not label.strip() or type(revision) is not int or revision < 0:
        raise ValueError("Expected a feature label and the revision seen during classification")
    if any(draft.get(key) is not None and not isinstance(draft[key], str) for key in ("primary_key","target")):
        raise ValueError("Expected a feature or receipt key")
    if "source_keys" in draft and (not isinstance(draft["source_keys"],list)
                                    or any(not isinstance(k,str) for k in draft["source_keys"])):
        raise ValueError("Expected source receipt keys for this delivery")
    receipts = {r["key"]:r["receipt"] for r in handoff if r.get("receipt", {}).get("id")}
    used = {r["key"]:entries[r["key"]] for r in handoff
            if r.get("status")=="reused" and r["key"] in entries
            and entries[r["key"]].get("kind")=="knowledge" and entries[r["key"]].get("ref")==r.get("ref")}
    primary = draft.get("primary_key")
    if primary is None:
        witnessed = [k for k, r in receipts.items() if r.get("status")=="linked"
                     and r.get("verification_scope") in ("svd_field","manual_table_entry")]
        choices = list(dict.fromkeys([*witnessed,*used])) or list(receipts)
        if len(choices) != 1:
            return dict(status="pending", reason="ambiguous_primary_receipt" if choices else "no_contribution_receipt")
        primary = choices[0]
    if primary in used and primary not in receipts:
        row = used[primary]
        prefix, _, field = row["ref"].partition("#")
        fact = row.get("text", "")
        pinned_field = (prefix.startswith("svd:sha256:") and prefix==plugin.config.get("source")
                        and field and fact.startswith(field+" | 字段说明 | "))
        known_table = (row.get("feature") and row.get("quote") and "@sha256:" in prefix
                       and any(s.get("source_ref")==row["ref"] and s.get("relation")=="same_verified_fact"
                               for s in row.get("classification_sources",[])))
        if not (pinned_field or known_table):
            return dict(status="pending", reason="existing_fact_requires_verified_input")
        # Recheck the exact stored fact under this actor. No new source or new
        # measurement is inferred from a second reader of the original.
        receipt = plugin.request("contribute", source_ref=row["ref"], fact=fact)
        if receipt.get("status")!="linked" or not receipt.get("id"):
            return dict(status="pending", reason="existing_fact_not_current", receipt=receipt)
        next(r for r in handoff if r.get("key")==primary and r.get("status")=="reused")["receipt"] = receipt
        receipts[primary] = receipt
    if primary not in receipts:
        return dict(status="pending", reason="no_contribution_receipt")
    # An unselected secondary source can itself be a separate fact. The kernel
    # records it separately unless both inputs actually prove the same fact.
    selected = dict(draft, primary_key=primary)
    selected.setdefault("source_keys", list(receipts))
    return plugin.bind_contributed_feature(selected, handoff)
