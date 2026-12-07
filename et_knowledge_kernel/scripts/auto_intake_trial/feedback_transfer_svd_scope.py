"""Setup-only recovery for a whole-device SVD containing an unsupported unrelated override."""
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

import feedback_transfer_coresc as trial


def recover():
    trial.verify()
    source=trial.SOURCES[0]
    data=source.read_bytes()
    region,=re.finditer(rb"<peripherals>.*?</peripherals>",data,re.S)
    blocks=list(re.finditer(rb"<peripheral(?:\s[^>]*)?>.*?</peripheral>",region[0],re.S))
    match,=[m for m in blocks if ET.fromstring(m[0]).findtext("name")=="CORE_SC"]
    assert len(blocks)==len(ET.fromstring(data).findall("peripherals/peripheral"))
    assert ET.fromstring(match[0]).get("derivedFrom") is None
    directory=trial.OUT/"svd-scope"
    directory.mkdir(exist_ok=True)
    path=directory/"ET6001.CORE_SC.svd"
    component=data[:region.start()]+b"<peripherals>\n"+match[0]+b"\n</peripherals>"+data[region.end():]
    if path.exists():
        assert path.read_bytes()==component
    else:
        path.write_bytes(component)
    nodes=ET.fromstring(component).findall("peripherals/peripheral")
    for node in nodes:
        node.tail=None
    assert component.count(match[0])==1 and data.count(match[0])==1
    assert len(nodes)==1 and ET.tostring(nodes[0])==ET.tostring(ET.fromstring(match[0]))
    prompt=(trial.OUT/"A.txt").read_text(encoding="utf8")
    assert prompt.count(str(source))==1
    new_prompt=prompt.replace(str(source),str(path))
    (directory/"A.txt").write_text(new_prompt,encoding="utf8")
    trial.save(directory/"addendum.json",dict(cause="AHB_DMAC1 unsupported peripheral override; no A or B dispatched",
        original=str(source),original_sha=trial.sha(source),slice_sha=trial.sha(path),
        component_byte_start=region.start()+match.start(),component_byte_end_exclusive=region.start()+match.end(),
        byte_identical_component=True,field_count=len(nodes[0].findall(".//field")),
        prompt_change="Only the path to the SVD snapshot in A's materials changed. B inputs, all rules and software are frozen.",
        adjusted_A_sha=trial.sha(directory/"A.txt"),runner_sha=trial.sha(Path(__file__)),at=trial.datetime.now(trial.timezone.utc).isoformat()))
    original_reader=trial.reader
    def using_slice(folder,role,dest):
        assert role=="A"
        (folder/"A.txt").write_bytes((directory/"A.txt").read_bytes())
        return original_reader(folder,role,dest)
    trial.reader=using_slice
    trial.SOURCES=[path,*trial.SOURCES[1:]]
    trial.experiment()


if __name__=="__main__":
    recover()
