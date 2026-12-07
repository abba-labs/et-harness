"""Access declaration provenance, including migration of immutable field snapshots."""
from pathlib import Path
import json
import runpy
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"adapters/project"))
from registered_search import RegisteredSearch

register = runpy.run_path(str(ROOT/"scripts/register-svd.py"))["register"]
XML = """<device><name>CHIP</name><access>read-only</access><peripherals>
<peripheral><name>MOD0</name><access>read-write</access><registers>
 <cluster><name>B</name><access>write-only</access><register><name>R</name><fields>
  <field><name>FLAG</name><description>event flag</description></field>
  <field><name>OTHER</name><description>other event</description><access>read-only</access></field>
 </fields></register></cluster>
 <register><name>A</name><access>read-only</access><fields><field><name>VALUE</name><description>value</description></field></fields></register>
 <register><name>C</name><fields><field><name>N</name><description>number</description></field></fields></register>
</registers></peripheral><peripheral derivedFrom="MOD0"><name>MOD1</name></peripheral>
<peripheral><name>DEV</name><registers><register><name>D</name><fields>
 <field><name>F</name><description>default</description></field></fields></register></registers></peripheral>
</peripherals></device>"""


class OriginsTest(unittest.TestCase):
    def test_effective_values_and_declaration_levels(self):
        parent = ROOT/".local/tests"
        parent.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(dir=parent) as tmp:
            base = Path(tmp)
            source,catalog = base/"chip.svd",base/"catalog"
            source.write_text(XML,encoding="utf8")
            receipt = register(source,catalog)
            digest = receipt["source"].split(":")[-1]
            index = catalog/"access-origins-v1"/digest
            self.assertEqual(json.loads((index/"0.json").read_text()),{
                "B.R.FLAG":"cluster","B.R.OTHER":"field","A.VALUE":"register","C.N":"peripheral"})
            self.assertEqual(json.loads((index/"1.json").read_text()),{"D.F":"device"})
            legacy = base/"legacy"
            shutil.copytree(catalog/digest,legacy/digest)
            shutil.copytree(catalog/"active",legacy/"active")
            shard = legacy/digest/"0.json"
            original = shard.read_bytes()
            props = json.loads(original)["B.R.FLAG"]
            self.assertEqual(props["访问属性"],"write-only")
            config = {"source":receipt["source"],"svd_catalog":str(legacy),"peripherals":{"n":"MOD1"}}
            def request(op,**kwargs):
                if op=="current":
                    return {"proposals":[]}
                field = kwargs["source_ref"].split("#")[1].split(".",1)[1]
                return {"active":True,"properties":json.loads(original)[field]}
            def flag():
                return RegisteredSearch(config,request).registered_rows("B.R.FLAG",["n"])["MOD1.B.R.FLAG"]
            self.assertIn("未登记",flag()["property_sources"]["访问属性"])
            self.assertEqual(register(source,legacy),receipt)
            self.assertEqual(register(source,legacy),receipt)
            self.assertEqual(shard.read_bytes(),original)
            self.assertEqual(flag()["properties"],props)
            self.assertEqual(flag()["property_sources"]["访问属性"],"字段继承寄存器组的声明")


if __name__=="__main__":
    unittest.main()
