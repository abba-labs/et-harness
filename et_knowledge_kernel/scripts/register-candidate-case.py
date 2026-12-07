"""Exercise the public Agent candidate protocol against the GPIO source registration."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import runpy

api = runpy.run_path(str(Path(__file__).with_name("short-contribution-case.py")))
Client, rules, read_node = api["Client"], api["RULES"], api["READ"]
pin = rules[0]["policy"]["sources"][0]
claim = "读取到 1 时，对应引脚选择了边沿触发。"
anchors = {"action": "读取", "value": "1", "effect": "边沿触发"}


def request(raw=claim, *, action=None, value=None, spans=None, **changes):
    fact = dict(pin["intake"]["register"]["fact"], **changes)
    if action is not None:
        fact["action"] = action
    if value is not None:
        fact["value"] = value
    return {
        "op": "contribute", "source_ref": api["LOC"], "claim": raw,
        "candidate": {"coverage": "complete", "fact": fact, "anchors": spans or anchors},
    }


def inspect(c, receipt):
    return c.ask({"op": "get_contribution", "id": receipt["id"]})

def record(task, polarity="affirmed"):
    assert set(task) == {"id", "source_ref", "claim"}
    reading = dict(coverage="complete", polarity=polarity, fact=deepcopy(pin["intake"]["register"]["fact"]), basis=task["claim"])
    return {"op":"record_reading", "id":task["id"], "reading":reading}

def main():
    folder = api["prepare"]()
    db, catalog = folder.name, folder / "taxonomy.json"
    events = {}
    invalid = {
        "wrong action-effect pair": (request("写 1 时，引脚就成了边沿触发。", action="write",
                                          spans={**anchors,"action":"写"}), "unmatched_candidate"),
        "wrong effect": (request(effect="edge_rising_only"), "unmatched_candidate"),
        "wrong field": (request(subject="ET6801.GPIOB.INTTYPECLR[15:0]"), "unmatched_candidate"),
        "wrong value": (request(value=0), "raw_literal_mismatch"),
        "additional condition": (request(conditions=["irq_enabled"]), "unmatched_candidate"),
        "invented span": (request(spans={**anchors, "effect": "手册外的字串"}), "invalid_raw_anchor"),
        "wrong location": ({**request(), "source_ref": "GPIOA p.660 §18.12"}, "unknown_location"),
        "inverted literal": (request("写 1 时对应引脚选择了边沿触发。", spans={**anchors,"action":"写"}), "raw_literal_mismatch"),
        "inverted separated action": (request("我写这个字段的时候，1 表示边沿触发。", spans={**anchors,"action":"写"}), "raw_literal_mismatch"),
    }
    for coverage in ("partial","uncertain"):
        item = request()
        item["candidate"] = {"coverage":coverage, "anchors":None, "fact":None}
        invalid[coverage] = (item, "incomplete_interpretation")
    # This original matches a legacy form. A bad explicit candidate must still be rejected.
    exact = api["ORIGINAL"]
    wrong = request(exact, spans={**anchors, "action":"读回"}, effect="level")
    invalid["no fallback to forms"] = (wrong, "unmatched_candidate")
    with Client(db, catalog, "contributor") as c:
        for name, (item, reason) in invalid.items():
            receipt = c.ask(item)
            assert (receipt["status"], receipt["reason"]) == ("pending",reason), (name,receipt)
            assert inspect(c, receipt)["proposal"] is None
            events[name] = receipt
        assert not api["current"](c,read_node)["proposals"]
        # A faithful interpretation after a pending attempt keeps the original contribution ID.
        good = request()
        answer = c.ask(good)
        assert answer["id"] == events["wrong effect"]["id"] and answer["reason"] == "awaiting_independent_reading"
        assert not api["current"](c,read_node)["proposals"]
        c.ask({"op":"reading_tasks"},expect="reader_forbidden")
        with Client(db,catalog,"blind-reader",semantic_reader=True) as r:
            task, = r.ask({"op":"reading_tasks"})
            r.ask({"op":"get_contribution","id":answer["id"]},expect="blind_session")
            entry = record(task)
            with Client(db,catalog,"contributor",semantic_reader=True) as same:
                assert same.ask({"op":"reading_tasks"}) == []
                same.ask(entry,expect="self_reading")
            with Client(db,catalog,"another-contributor") as other:
                duplicate = other.ask(good)
                assert duplicate["reason"] == "awaiting_independent_reading"
            assert r.ask(entry)["processed"] == 2
            assert r.ask(entry)["receipt"] == "already_present"
            r.ask(record(task,"denied"),expect="reading_conflict")
        answer = c.ask(good)
        assert answer["verification_scope"] == "independent_reading"
        original = inspect(c, answer)
        assert original["claim"] == claim and original["accepted_candidate"]["candidate"] == good["candidate"]
        assert c.ask(good)["receipt"] == "already_present" and inspect(c, answer) == original
        rejected = c.ask(invalid["wrong effect"][0])
        assert rejected["status"] == "candidate_rejected" and inspect(c, answer)["proposal"] == answer["proposal"]
        assert c.ask(invalid["wrong effect"][0]) == rejected
        events.update(corrected=answer, rejected_after_link=rejected)

        old = c.ask(api["contribute"](exact))
        retrofit = request(exact, spans={**anchors,"action":"读回"})
        updated = c.ask(retrofit)
        assert updated["proposal"] == old["proposal"] and updated["id"] == old["id"] and updated["verification_scope"] == "registered_text"
        assert inspect(c, old)["accepted_candidate"]["candidate"] == retrofit["candidate"]
        assert c.ask(retrofit)["receipt"] == "already_present"
        events["legacy_contribution_with_candidate"] = updated

        # Deliberately false raw-to-candidate alignment, despite three genuine raw spans.
        dishonest = request("我读取到 1 时不是边沿触发，是实物已经坏了。")
        queued = c.ask(dishonest)
        assert queued["reason"] == "awaiting_independent_reading"
        with Client(db,catalog,"blind-reader",semantic_reader=True) as r:
            task, = r.ask({"op":"reading_tasks"})
            r.ask(record(task,"denied"))
        link = inspect(c,queued)
        assert link["proposal"] is None and link["reason"] == "reading_denies_effect"
        card, = api["current"](c,read_node)["proposals"]
        assert card["proposal"]["claim"] == pin["value"] and "坏了" not in card["proposal"]["claim"]
        events["known_false_raw_alignment"] = {"request":dishonest,"receipt":link,"published":card["proposal"]["claim"]}

    def race(_):
        with Client(db,catalog,"parallel-contributor") as c:
            item = request("给定引脚读取到 1，触发方式可记作边沿触发。")
            return c.ask(item)
    with ThreadPoolExecutor(max_workers=4) as pool:
        simultaneous = list(pool.map(race, range(4)))
    assert len({r["id"] for r in simultaneous}) == len({r["attempt_id"] for r in simultaneous}) == 1
    with Client(db,catalog,"reader") as b:
        assert len(inspect(b,simultaneous[0])["candidate_attempts"]) == 1
        with Client(db,catalog,"blind-reader",semantic_reader=True) as r:
            task, = r.ask({"op":"reading_tasks"})
            assert r.ask(record(task))["processed"] == 1
        assert inspect(b,simultaneous[0])["proposal"] == answer["proposal"]
        assert b.ask(good)["verification_scope"] == "independent_reading"
    events["concurrent_replay"] = simultaneous

    revised = deepcopy(rules[0])
    revised["expected_version"] = 1
    revised["policy"]["sources"][0]["value"] = "读回 1 对应边沿触发，上升和下降沿共用这一编码。"
    with Client(db,catalog,"cataloguer",reviewer=True) as host:
        host.ask(revised)
    with Client(db,catalog,"contributor") as c:
        next_candidate = request(spans={**anchors,"action":"读取到"})
        receipt = c.ask(next_candidate)
        assert receipt["status"] == "candidate_rejected" and receipt["reason"] == "would_change_existing_fact"
        assert inspect(c,receipt)["proposal"] == answer["proposal"]
        events["prevent_reassignment"] = receipt
    # Synthetic source to test a real precondition on the registered side of the comparison.
    conditional = deepcopy(revised)
    conditional["expected_version"] = 2
    gated = deepcopy(pin)
    gated.update(source_ref="test:conditional-field",quote="With CLK enabled, a 1 denotes edge mode.",
                 value="假设寄存器中，时钟开启且读到 1，表示边沿触发。")
    gated["intake"] = dict(register={"evidence":gated["quote"],
                           "fact":dict(pin["intake"]["register"]["fact"],conditions=["clock_on"])})
    conditional["policy"]["sources"].append(gated)
    with Client(db,catalog,"cataloguer",reviewer=True) as h:
        h.ask(conditional)
    with Client(db,catalog,"condition-test") as c, Client(db,catalog,"condition-reader",semantic_reader=True) as r:
        explicit = request("时钟开启时，读取到 1 表示边沿触发。",conditions=["clock_on"])
        explicit["source_ref"] = gated["source_ref"]
        missing = deepcopy(explicit)
        missing["candidate"]["fact"]["conditions"] = []
        assert c.ask(missing)["reason"] == "unmatched_candidate"
        keep = c.ask(explicit)
        invented = deepcopy(explicit)
        invented["claim"] = claim
        hold = c.ask(invented)
        for task in r.ask({"op":"reading_tasks"}):
            evidence = record(task)
            if task["claim"] == explicit["claim"]:
                evidence["reading"]["fact"]["conditions"] = ["clock_on"]
            r.ask(evidence)
        assert inspect(c,keep)["status"] == "linked"
        assert inspect(c,hold)["reason"] == "reading_conditions_differ"
        events["registered_condition"] = {"correct":inspect(c,keep),"invented":inspect(c,hold)}

        # An intentionally dishonest second interpretation demonstrates correlated failure.
        forged = request("据称读取到 1 并非边沿触发。")
        wait = c.ask(forged)
        task, = r.ask({"op":"reading_tasks"})
        r.ask(record(task))
        false_link = inspect(c,wait)
        assert false_link["status"] == "linked"
        events["both_readings_omit_negation"] = false_link
    api["save"](folder / "candidate-regression.json", events)
    print(folder / "candidate-regression.json")


if __name__ == "__main__":
    main()
