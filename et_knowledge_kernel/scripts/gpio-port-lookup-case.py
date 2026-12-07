"""Replay the driver session's real first lookup and exercise chip/port isolation."""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import statistics
from uuid import uuid4

api = runpy.run_path(str(Path(__file__).with_name("test-postgres.py")))
Client, sql, root = (api[k] for k in ("Client", "sql", "ROOT"))


def replay(db, driver_schema, trace, report):
    os.environ["PGOPTIONS"] = "-c search_path=" + driver_schema
    events = [json.loads(line) for line in trace.read_text("utf8").splitlines()]
    queries = [e for e in events if e.get("request", {}).get("op") in ("lookup", "current")]
    first = queries[0]["request"]
    old_cards = queries[-1]["result"]["proposals"]
    assert first["op"] == "lookup" and len(old_cards) == 7
    catalog = root / ".local/tests" / db / "taxonomy.json"
    with Client(db, catalog, "port-lookup-replay") as user:
        paths, (_, metrics) = user.request(first)
        assert [p["path"] for p in paths] == [["ET6801", "GPIOA"]] and metrics["db_calls"] == 1
        second = {"op": "current", "node": paths[0]["node"]}
        cards = user.ask(second)["proposals"]
        assert cards == old_cards
        used = {}
        for reg, effect in (("INTTYPESET", "Sets the interrupt type bit"),
                            ("INTPOLCLR", "Clears the interrupt polarity bit"),
                            ("INTENSET", "Sets the enable bit")):
            card, = [c for c in cards if c["proposal"]["claim"] ==
                     f"ET6801.GPIOA.{reg}[15:0] | 写入 1 | {effect}"]
            used[reg] = card["proposal"]["id"]
        original_question = "ET6801 的某个 GPIO 引脚要配置成下降沿中断，需要设置哪些寄存器位？"
        assert user.ask({"op":"lookup","clues":original_question}) == paths
        samples = [user.request(first)[1][0] for _ in range(100)]
        report["driver"] = dict(previous_queries=len(queries), requests=[first, second],
                                first_result=paths, previous_first=queries[0]["result"],
                                original_question=original_question, same_cards=len(cards),
                                answer_ids=used, db_calls=metrics["db_calls"],
                                median_ms=statistics.median(samples), p95_ms=sorted(samples)[94])
    assert sql(db,"SELECT count(*) FROM et_short_input WHERE actor='port-lookup-replay'") == "0"


def controls(db, folder, report):
    schema = "gpio_lookup_" + uuid4().hex
    sql(db, "CREATE SCHEMA " + schema)
    os.environ["PGOPTIONS"] = "-c search_path=" + schema
    nodes = [{"id": "alpha", "label":"ALPHA"}, {"id":"beta", "label":"BETA"},
             {"id":"alpha.a","label":"GPIOA","parent":"alpha"},
             {"id":"alpha.b","label":"GPIOB","parent":"alpha"},
             {"id":"alpha.b.reg","label":"REG","parent":"alpha.b"},
             {"id":"alpha.c","label":"GPIOC","parent":"alpha"},
             {"id":"alpha.d","label":"GPIOD","parent":"alpha"},
             {"id":"shared","label":"Shared IP"},
             {"id":"alpha.0","label":"GPIO0","parent":"alpha","uses":["shared"]},
             {"id":"alpha.no","label":"GPIOACTIVE","parent":"alpha"},
             {"id":"beta.b","label":"GPIOB","parent":"beta","aliases":["GPIO"]}]
    catalog = folder / "taxonomy.json"
    catalog.write_text(json.dumps(nodes), "utf8")
    results = {}
    with Client(db,catalog,"test-host",reviewer=True) as c:
        def check(name, clues, expected, **options):
            got = c.ask(dict(op="lookup", clues=clues, **options))
            ids = [v["node"] for v in got]
            assert ids == expected, (name, expected, got)
            for node in ids:
                assert c.ask(dict(op="current",node=node))["proposals"]
            results[name] = ids

        check("initially_empty","alpha GPIO",[])
        for node in ("alpha.b.reg","alpha.c","alpha.d","shared","beta.b","alpha.no"):
            obs, prop = api["pair"](node,node)
            c.ask(obs)
            c.ask(prop)
            if node != "alpha.c":
                c.ask(dict(op="review",decision=dict(id="r-"+node, target="p-"+node, chosen="p-"+node,
                      expected_count=1,expected_review=0,reason="synthetic fixture")))
        # An active source policy takes precedence even over an old reviewed card.
        policy = dict(op="set_source_policy", node="alpha.d", expected_version=0,
                      policy=dict(levels={"manual":3}, sources=[]))
        c.ask(policy)
        check("chip_child_and_shared","ALPHA + GPIO",["alpha.0","alpha.b.reg"])
        check("other_chip","BETA GPIO",["beta.b"])
        check("generic_with_specific_port","alpha GPIO GPIOB",["alpha.b.reg"])
        check("empty_explicit_port","alpha GPIO GPIOA",[])
        check("global_paths","gpio",["alpha.0","beta.b","alpha.b.reg"])
        check("limit_after_filter","ALPHA GPIO",["alpha.0"],limit=1)
        check("zero_limit","ALPHA GPIO",[],limit=0)
        check("unknown_chip","CHIP999 GPIO",[])
        exact = c.ask(dict(op="lookup",clues="ALPHA GPIOB"))
        assert "alpha.b" in {p["node"] for p in exact} and "beta.b" not in {p["node"] for p in exact}
        # The observation-based path must still route to an empty taxonomy node.
        c.ask(dict(op="observe",item=dict(id="unseen",source_ref="fixture",text="GPIOA",scope="alpha")))
        dest = c.ask(dict(op="lookup",observation="unseen",clues="GPIO"))
        assert "alpha.a" in {p["node"] for p in dest}
        obs, prop = api["pair"]("alpha.d","alpha.d")
        policy["expected_version"] = 1
        policy["policy"]["sources"] = [dict(source_ref=obs["item"]["source_ref"],
            quote=prop["proposal"]["quote"],value=prop["proposal"]["claim"],category="manual")]
        c.ask(policy)
        check("adopted_policy_visible","ALPHA GPIO GPIOD",["alpha.d"])
    report["controls"] = dict(schema=schema, results=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    parser.add_argument("driver_schema")
    parser.add_argument("previous_query_log", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"et_short_[0-9_]+",args.database) or not re.fullmatch(r"gpio_driver_\w+",args.driver_schema):
        parser.error("use the project driver trial test database and schema")
    folder = root / ".local/tests" / ("gpio-port-lookup-" + uuid4().hex[:12])
    folder.mkdir()
    report = {}
    replay(args.database,args.driver_schema,args.previous_query_log,report)
    controls(args.database,folder,report)
    (folder/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),"utf8")
    print(folder/"report.json")
    print(json.dumps(report["driver"],ensure_ascii=False))
