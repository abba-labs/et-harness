"""First contribution from the indexed GPIO manual. Use an existing project test database."""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
from uuid import uuid4

api = runpy.run_path(str(Path(__file__).with_name("test-postgres.py")))
root, client, sql = (api[k] for k in ("ROOT", "Client", "sql"))
node = "et6801.gpioa"
fact = "ET6801.GPIOA.INTPOLCLR[15:0] | 写入 1 | Clears the interrupt polarity bit."
locator = ("ET6801/et6801_reg.pdf@sha256:d0d0ae0365dc481661c07a8abf61b4daafcea11fc7e3dc8ed57a74e6848f9727"
           "#pdf-page=659;section=18.12;GPIOA.INTPOLCLR[15:0]")


def run(db, index):
    catalog = root / ".local/tests" / db / "taxonomy.json"
    if not re.fullmatch(r"et_short_[0-9_]+", db) or not catalog.is_file():
        raise ValueError("requires existing short-intake test database and taxonomy")
    schema = "first_gpio_" + uuid4().hex
    sql(db, "CREATE SCHEMA " + schema)
    os.environ["PGOPTIONS"] = "-c search_path=" + schema
    os.environ["ET_KERNEL_MANUAL_ROWS"] = str(index.resolve())
    request = {"op": "contribute", "source_ref": locator, "fact": fact}
    query = {"op": "current", "node": node}
    with client(db, catalog, "A") as a:
        before = a.ask(query)
        assert before["proposals"] == []
        for table in ("et_proposal", "et_source_question", "et_short_route", "et_short_fact"):
            assert sql(db, "SELECT count(*) FROM " + table) == "0"
        # Try wrong rows first, so they cannot benefit from the intended answer.
        controls = []
        for wrong in (fact.replace("写入", "读回"), fact.replace("写入 1", "写入 0"),
                      fact.replace("Clears", "Does not clear"), fact + " | 条件=已解锁",
                      fact.replace("INTPOLCLR", "INTPOLSET")):
            r = a.ask(dict(request, fact=wrong))
            assert r["status"] == "pending", r
            controls.append(r)
        wrong_page = a.ask(dict(request, source_ref=locator.replace("659", "658")))
        assert wrong_page["reason"] == "unknown_location"
        assert not a.ask(query)["proposals"]
        first, (write_ms, _) = a.request(request)
        assert first["receipt"] == "created" and first["verification_scope"] == "manual_table_entry"
        assert a.ask(request)["receipt"] == "already_present"
    # Query from a new ordinary connection without the source index, locator, or A's ID.
    del os.environ["ET_KERNEL_MANUAL_ROWS"]
    with client(db, catalog, "B-query") as b:
        candidates = b.ask({"op": "lookup", "clues": "ET6801 GPIOA INTPOLCLR"})
        scope = next(item["node"] for item in candidates if item["node"] == node)
        answer, (read_ms, _) = b.request(dict(query, node=scope))
        card, = answer["proposals"]
        assert card["proposal"]["id"] == first["proposal"] and card["contributor"] == "A"
        assert card["source_ref"] == locator and card["verification_scope"] == "manual_table_entry"
        assert card["proposal"]["claim"] == fact.rstrip(".")
    counts = {t: int(sql(db, "SELECT count(*) FROM " + t))
              for t in ("et_proposal", "et_observation", "et_short_fact", "et_source_question", "et_short_route")}
    assert list(counts.values()) == [1, 1, 1, 0, 0]
    assert sql(db, "SELECT count(*) FROM et_short_input WHERE actor='B-query'") == "0"
    report = dict(database=db, schema=schema, request=request, before=before, first=first,
                  query=answer, counts=counts, negative_controls=controls + [wrong_page],
                  first_ms=write_ms, current_ms=read_ms)
    output = index.parent / (schema + ".json")
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")
    print(output)
    print(schema, first["proposal"], write_ms, read_ms)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("database")
    p.add_argument("index", type=Path)
    args = p.parse_args()
    run(args.database, args.index)
