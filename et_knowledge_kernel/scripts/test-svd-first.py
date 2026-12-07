"""Run via postgres-local.sh run with an existing test database and ET6801 SVD."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET

root = Path(__file__).resolve().parents[1]
api = runpy.run_path(str(root / "scripts/test-postgres.py"))
db, filename = sys.argv[1:]
source = Path(filename)
run = "svd_" + uuid.uuid4().hex[:12]
out = root / ".local/tests/svd-first" / run
out.mkdir(parents=True)
os.environ["ET_KERNEL_SVD_DIR"] = str(out / "catalog")
report = {"schema": run, "database": db, "events": []}


def register(path):
    return json.loads(subprocess.check_output(["bash", "scripts/postgres-local.sh", "register-svd", path]))


def request(client, actor, op, **kwargs):
    result, (ms, timing) = client.request(dict(op=op, **kwargs))
    report["events"].append(dict(actor=actor, op=op, request=kwargs, result=result, ms=ms, timing=timing))
    return result


original = source.read_bytes()
xml = ET.fromstring(original)
first = register(source)
assert first["active"] and first["source"] == "svd:sha256:" + hashlib.sha256(original).hexdigest()
copy = out / "another-workspace" / source.name
copy.parent.mkdir()
shutil.copyfile(source, copy)
assert register(copy) == first
changed = out / "changed" / source.name
changed.parent.mkdir()
target = xml.find("peripherals/peripheral[name='SRPWM0']/registers/register[name='TB_CTL']/fields/field[name='TB_1DIR']/description")
before = target.text.encode()
assert before.count(b"1\xef\xbc\x9aUP") == 1
changed.write_bytes(original.replace(before, before.replace(b"1\xef\xbc\x9aUP", b"1\xef\xbc\x9aDOWN"), 1))
second = register(changed)
assert not second["active"] and first["source"] != second["source"]
report["registration"] = {"original": first, "different_directory": first, "changed_copy": second}

taxonomy = out / "taxonomy.json"
taxonomy.write_text(json.dumps([dict(id="et6801", label="ET6801"),
    dict(id="et6801.adc", label="ADC", parent="et6801", aliases=["ADCA"]),
    dict(id="et6801.srpwm", label="SRPWM", parent="et6801", aliases=["SRPWM0"])]))
api["sql"](db, "CREATE SCHEMA " + run)
os.environ["PGOPTIONS"] = "-c search_path=" + run
cases = [("et6801.adc", "ADCA.EOC_STS.EOC_ALM_VCNUM", "该域表示产生延时处理冲突的虚拟通道编号。"),
         ("et6801.srpwm", "SRPWM0.TB_CTL.TB_1DIR", "0：DOWN计数 1：UP计数。")]
expected = {}
with api["Client"](db, taxonomy, "A") as a:
    for node, field, shortened in cases:
        p, r, f = field.split(".")
        raw = xml.find(f"peripherals/peripheral[name='{p}']/registers/register[name='{r}']/fields/field[name='{f}']")
        desc = raw.findtext("description").strip()
        ref = first["source"] + "#" + field
        assert request(a, "A", "current", node=node)["proposals"] == []
        inspected = request(a, "A", "svd_field", source_ref=ref)
        assert inspected["properties"]["字段说明"] == desc
        fact = field + " | 字段说明 | " + desc
        good = request(a, "A", "contribute", source_ref=ref, fact=fact)
        assert good["receipt"] == "created" and good["verification_scope"] == "svd_field"
        expected[node] = good["proposal"]
        for key, value in [("字段说明", shortened), ("访问属性", "write-only"), ("位宽", "999")]:
            bad = request(a, "A", "contribute", source_ref=ref, fact=f"{field} | {key} | {value}")
            assert bad["reason"] == "unverified_svd_property" and bad["status"] == "pending"
        staged = second["source"] + "#" + field
        changed_field = request(a, "A", "svd_field", source_ref=staged)
        if field.endswith("TB_1DIR"):
            assert "1：DOWN" in changed_field["properties"]["字段说明"]
        wrong = request(a, "A", "contribute", source_ref=staged,
                        fact=field + " | 字段说明 | " + changed_field["properties"]["字段说明"])
        assert wrong["status"] == "pending" and wrong["reason"] == "svd_version_not_active"
        missing = request(a, "A", "contribute", source_ref=ref + "_MISSING", fact=fact)
        assert missing["status"] == "pending" and missing["reason"] == "unknown_svd_field"
with api["Client"](db, taxonomy, "B") as b:
    for node, field, _ in cases:
        hits = request(b, "B", "lookup", clues="ET6801 " + field.split(".")[0])
        assert node in [hit["node"] for hit in hits]
        card, = request(b, "B", "current", node=node)["proposals"]
        assert card["proposal"]["id"] == expected[node]
    assert api["sql"](db, "SELECT count(*) FROM et_short_input WHERE actor='B'") == "0"
with api["Client"](db, taxonomy, "C") as c:
    for node, field, _ in cases:
        ref = first["source"] + "#" + field
        desc = request(c, "C", "svd_field", source_ref=ref)["properties"]["字段说明"]
        duplicate = request(c, "C", "contribute", source_ref=ref, fact=field + "|字段说明|" + desc)
        assert duplicate["receipt"] == "merged" and duplicate["proposal"] == expected[node]
assert api["sql"](db, "SELECT count(*) FROM et_source_question") == "0"
assert api["sql"](db, "SELECT count(*) FROM et_proposal") == "2"
report["proposals"] = expected
report["consumer_submissions"] = 0
(out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
print(out / "report.json")
