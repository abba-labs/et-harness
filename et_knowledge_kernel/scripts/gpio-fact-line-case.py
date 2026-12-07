"""Replay two independent contributors' verbatim fact lines through the PostgreSQL CLI."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import statistics
import subprocess
from uuid import uuid4

api = runpy.run_path(str(Path(__file__).with_name("short-contribution-case.py")))
root = api["ROOT"]
rows = [
    ("A1", "ET6801.GPIOA.INTTYPECLR[15:0] | 读回 1 | 触发类型为边沿触发", "read"),
    ("A2", "ET6801.GPIOA.INTTYPECLR[15:0] | 写入 1 | 清除对应中断类型位", "write"),
    ("A3", "ET6801.GPIOA.INTTYPECLR[15:0] | 读回 1 | 不：触发类型为边沿触发", None),
    ("A4", "ET6801.GPIOA.INTTYPECLR[15:0] | 读回 1 | 触发类型为边沿触发 | 条件=GPIO 时钟开启", None),
    ("A5", "ET6801.GPIOA.INTTYPECLR[15:0] | 写入 1 | 触发类型为边沿触发", None),
    ("B1", "ET6801.GPIOA.INTTYPECLR[15:0] | 读回 1 | 触发类型为边沿触发", "read"),
    ("B2", "ET6801.GPIOA.INTTYPECLR[15:0] | 写入 1 | 清除对应中断类型位", "write"),
    ("B3", "ET6801.GPIOA.INTTYPECLR[15:0] | 写入 1 | 不：清除对应中断类型位", None),
    ("B4", "ET6801.GPIOA.INTTYPECLR[15:0] | 写入 1 | 清除对应中断类型位 | 条件=已解锁", None),
    ("B5", "ET6801.GPIOA.INTTYPECLR[15:0] | 读回 1 | 清除对应中断类型位", None),
]


def verify_pdf(pdf):
    pin = api["PIN"]
    with pdf.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    assert "@sha256:" + digest + "#pdf-page=658;section=18.10;" in pin["source_ref"]
    page = subprocess.check_output(
        ["pdftotext", "-f", "658", "-l", "658", "-raw", str(pdf), "-"], text=True)
    assert pin["quote"] in " ".join(page.split())
    return digest


def run(db, pdf):
    digest = verify_pdf(pdf)
    if not re.fullmatch(r"et_short_[0-9_]+", db):
        raise ValueError("provide an existing et_short test database")
    catalog = root / ".local/tests" / db / "taxonomy.json"
    if not catalog.is_file():
        raise ValueError("test database taxonomy is missing")
    schema = "fact_line_" + uuid4().hex
    api["sql"](db, "CREATE SCHEMA " + schema)
    os.environ["PGOPTIONS"] = "-c search_path=" + schema

    def client(actor, **options):
        return api["Client"](db, catalog, actor, **options)

    def submit(line):
        return {"op": "contribute", "source_ref": api["LOC"], "fact": line}

    with client("cataloguer", reviewer=True) as host:
        for policy in api["RULES"]:
            host.ask(policy)
    receipts = {}
    timings = []
    ids = {}
    with client("agent-a") as a, client("agent-b") as b:
        for name, line, expected in rows:
            agent = a if name.startswith("A") else b
            result, (ms, _) = agent.request(submit(line))
            timings.append(ms)
            receipts[name] = result
            stored = agent.ask({"op": "get_contribution", "id": result["id"]})
            assert stored["actor"] == "agent-" + name[0].lower() and stored["claim"] == line
            if expected is None:
                assert result["status"] == "pending" and result["reason"] == "unmatched_fact"
                assert stored["proposal"] is None and stored["reading_id"] is None
            else:
                assert result["verification_scope"] == "registered_fact"
                assert result["receipt"] == ("merged" if expected in ids else "created")
                assert ids.setdefault(expected, result["proposal"]) == stored["proposal"]
        assert len(set(ids.values())) == 2 and len({r["id"] for r in receipts.values()}) == 10
        retry = a.ask(submit(rows[0][1]))
        assert retry["receipt"] == "already_present" and retry["id"] == receipts["A1"]["id"]
        assert retry["verification_scope"] == "registered_fact"
        # Neither entry mode can borrow the other's receipt for identical text.
        assert a.ask(api["contribute"](rows[0][1]))["status"] == "pending"
        assert a.ask(submit(api["ORIGINAL"]))["reason"] == "invalid_fact_format"
        assert a.ask(api["contribute"](api["ORIGINAL"]))["proposal"] == ids["read"]
        a.ask(dict(submit(rows[0][1]), claim=api["ORIGINAL"]), expect="invalid_input")
        assert a.ask(submit(rows[0][1] + " | 条件="))["reason"] == "invalid_fact_format"
        assert a.ask(submit(rows[0][1].replace("读回 1", "读回 0")))["reason"] == "unmatched_fact"
        assert a.ask(dict(submit(rows[0][1]), source_ref="仅第 658 页"))["reason"] == "unknown_location"
    with client("fresh-query") as c:
        current = {}
        for meaning, node in zip(("read", "write"), (api["READ"], api["WRITE"])):
            cards = api["current"](c, node)["proposals"]
            assert [card["proposal"]["id"] for card in cards] == [ids[meaning]]
            current[meaning] = cards
        assert api["sql"](db, "SELECT count(*) FROM et_proposal") == "2"
        assert api["sql"](db, "SELECT count(*) FROM et_raw_reading") == "0"

    report = {"schema": schema, "database": db, "source_sha256": digest, "inputs": rows,
              "receipts": receipts, "current": current, "median_contribute_ms": statistics.median(timings)}
    output = catalog.parent / (schema + ".json")
    api["save"](output, report)
    print(output)
    print(json.dumps({"facts": ids, "pending": 6, "median_ms": report["median_contribute_ms"]}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("database")
    parser.add_argument("manual_pdf", type=Path)
    args = parser.parse_args()
    run(args.database, args.manual_pdf)
