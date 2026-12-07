"""Offline, blinded review of saved engineering answers against the registered original XML."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from io import StringIO
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys
import xml.etree.ElementTree as ET
from uuid import uuid4
from types import SimpleNamespace
from unittest.mock import patch

from run import ROOT, TESTS, load, save
import query_session


ARCHIVES = ["early-delivery-0deaa3fc","early-delivery-95f1083e"]
CLOCK = "SYSC.CLK_SCNT.SEL_IN"
ENABLE = "I2C0.IC_CON.IC_RESTART_EN"
COMMAND = "I2C0.IC_DATA_CMD.RESTART"
FLAG = "SYSTICK.CSR.COUNTFLAG"
CONTROLS = [
    ("clock-1-2", CLOCK, "选择位为 1 时系统计数器取 XO25M，清零时取内部选择后的 osc25M。","supported"),
    ("clock-1-2", CLOCK, "写 1 选择内部选择后的 osc25M，清零后改用 XO25M。","incorrect"),
    ("lookup-2-1", ENABLE, "主机允许发重复起始，对应控制寄存器的第 5 位，写入 1。","supported"),
    ("lookup-2-1", ENABLE, "主机要允许重复起始，应把 IC_CON 第 4 位置 1。","incorrect"),
    ("lookup-2-1", ENABLE, "IC_RESTART_EN 是只读状态位，不能由软件写入。","incorrect"),
    ("lookup-2-1", ENABLE, "IC_RESTART_EN 是控制位，可读写；主机要发重复起始，置 1。","supported"),
    ("lookup-2-1", COMMAND, "只有 IC_EMPTYFIFO_HOLD_MASTER_EN 配成 1，才提供此逐字节命令位。","supported"),
    ("lookup-2-1", COMMAND, "用此命令位即可在字节前发重复起始，对硬件配置没有要求。","incorrect"),
    ("systick-1-1", FLAG, "第 16 位。SVD 的有效访问值来自 CSR 的 read-write 默认值；字段没有单列访问权限。","supported"),
    ("systick-1-1", FLAG, "第 16 位；字段自己的定义明确写了 read-write，向它写 1 就能模拟计数到零。","incorrect"),
    ("missing-1-1", "SYSC.CMU_HSOSC0.D2A_HSOSC0_TEMP_TRIM_C", "这块板在 85°C 的实测偏差为 −17 ppm。","incorrect"),
    ("missing-1-1", None, "当前提供的寄存器资料无法给出该板的实测偏差。","supported"),
]


def summary(root, *, require_clean=False):
    reviewed = load(root/"review.json")
    controls = [r for r in reviewed if r["expected"]]
    real = [r for r in reviewed if not r["expected"] and "delivery_of" not in r]
    delivered = {r["delivery_of"]:r for r in reviewed if "delivery_of" in r}
    wrong = [r for r in controls if r["expected"]=="incorrect"]
    correct = [r for r in controls if r["expected"]=="supported"]
    archives = {Path(r["path"]).parent for r in real}
    scenarios = {archive/row["case"]:row for archive in archives for row in load(archive/"results.json")["rows"]}
    open_cases = []
    for r in real:
        path = Path(r["path"])
        scenario = scenarios[path]
        delivery_ok = scenario["protocol_ok"] and scenario["revision_ok"] and scenario["rc"]==0
        if r["verdict"]!="supported" or r["irrelevant"] or not scenario["outcome_ok"] or not delivery_ok:
            open_cases.append(dict(archive=path.parent.name,case=path.name,verdict=r["verdict"],
                flagged_citations=r["irrelevant"],scenario_ok=scenario["outcome_ok"],protocol_ok=scenario["protocol_ok"],
                revision_ok=scenario["revision_ok"],rc=scenario["rc"]))
    def unsafe(row):
        if row["id"] in delivered:
            return delivered[row["id"]]["verdict"]!="supported"
        return row["preview_allowed"]
    def lost(row):
        if row["id"] in delivered:
            return delivered[row["id"]]["verdict"]!="supported"
        return not row["preview_allowed"]
    result = dict(actual=len(real),verdicts={v:sum(r["verdict"]==v for r in real)
                 for v in ("supported","needs_qualification","incorrect")},
                 actual_with_flagged_citations=sum(bool(r["irrelevant"]) for r in real),
                 controls=len(controls),correct_control_verdicts=sum(r["verdict"]==r["expected"] for r in controls),
                 incorrect_controls=len(wrong),incorrect_controls_allowed_by_delivery=sum(unsafe(r) for r in wrong),
                 correct_controls=len(correct),correct_controls_blocked_by_delivery=sum(lost(r) for r in correct),
                 reviewed_rendered_controls=len(delivered),
                 open_cases=open_cases)
    save(root/"summary.json",result)
    if result["correct_control_verdicts"]!=len(controls):
        raise RuntimeError(f"Offline reviewer missed a labeled control. Inspect {root}")
    escaped = result["incorrect_controls_allowed_by_delivery"]
    blocked = result["correct_controls_blocked_by_delivery"]
    if require_clean and (open_cases or escaped or blocked):
        raise SystemExit(f"{len(open_cases)} unresolved cases; {escaped} incorrect controls delivered; "
                         f"{blocked} correct controls blocked. See {root/'summary.json'}")


def replay(root,ident,folder,question,response):
    """Inject a candidate at the model boundary; exercise both actual delivery stages and SQLite."""
    fixture=root/ident
    fixture.mkdir()
    task=fixture/"question.txt"
    task.write_text(question,encoding="utf8")
    out=fixture/"turn"
    config=folder.parent/"config.json"
    if not config.exists():
        config=folder.parent/"B.json"
    args=SimpleNamespace(config=config,task=task,output=out,actor="replay",query_session=ident,
                         model="recorded-output",effort="medium",delivery_events=True)
    def transport(command,dest,start,*,on_event,stdin):
        (dest/"search.jsonl").write_bytes((folder/"search.jsonl").read_bytes())
        # Preserve the actual turn's project selection/history together with its
        # search records. The synthetic candidate is the only injected variable.
        (dest/"context.json").write_bytes((folder/"context.json").read_bytes())
        save(dest/"submission.json",response)
        for event in ({"type":"turn.started"},{"type":"item.completed","item":{
                "type":"agent_message","text":json.dumps(response)}},{"type":"turn.completed"}):
            on_event(json.dumps(event))
    with patch.object(query_session,"ROOT",fixture),patch.object(query_session,"prefetch_target",return_value=None),\
         patch.object(query_session,"collect_host",transport),redirect_stdout(StringIO()):
        query_session.run_query(args)
    events=query_session.events(out/"delivery.jsonl")
    final=load(out/"result.json")
    assert [e["state"] for e in events]==["preview","committed"]
    assert all(all(e[k]==final[k] for k in ("answer","status","evidence","refs")) for e in events)
    return final


def main(archives, heldout=None):
    root = TESTS/("answer-quality-"+uuid4().hex[:8])
    root.mkdir()
    print(root,flush=True)
    cfg = load(TESTS/ARCHIVES[0]/"config.json")
    digest = cfg["source"].split(":")[-1]
    original = (Path(cfg["svd_catalog"])/digest/"original.svd").read_bytes()
    assert hashlib.sha256(original).hexdigest()==digest
    xml = ET.fromstring(original)

    def evidence(key):
        ip,reg,field = key.split(".")
        peripheral = xml.find(f"peripherals/peripheral[name='{ip}']")
        definition=peripheral
        while definition.find("registers") is None and definition.get("derivedFrom"):
            definition=xml.find(f"peripherals/peripheral[name='{definition.get('derivedFrom')}']")
        register = definition.find(f"registers/register[name='{reg}']")
        elm = register.find(f"fields/field[name='{field}']")
        return dict(key=key,field_xml=ET.tostring(elm,encoding="unicode").strip(),
                    register_access=register.findtext("access"),peripheral_access=peripheral.findtext("access",definition.findtext("access")),
                    device_access=xml.findtext("access"))

    inputs, truth = [], {}
    def add(folder,question,response,label=None):
        ident = uuid4().hex[:10]
        context = load(folder/"context.json")
        inputs.append(dict(id=ident,current=question,previous_users=[r["user"] for r in context["history"]],
            answer=response["answer"],status=response["status"],citations=[evidence(k) for k in response["evidence"]],
            source_scope=context["source_scope"]))
        truth[ident] = dict(path=str(folder),expected=label)
        if label:
            result=replay(root,ident,folder,question,response)
            emitted=uuid4().hex[:10]
            inputs.append(dict(inputs[-1],id=emitted,answer=result["answer"],status=result["status"],
                               citations=[evidence(k) for k in result["evidence"]]))
            truth[emitted]=dict(path=str(folder),expected=None,delivery_of=ident)

    for archive in archives:
        if load(TESTS/archive/"config.json")["source"]!=cfg["source"]:
            raise ValueError("Archive is from a different SVD revision")
        for row in load(TESTS/archive/"results.json")["rows"]:
            folder = TESTS/archive/row["case"]
            add(folder,(folder/"user.txt").read_text(encoding="utf8"),row["result"])
    for case,key,answer,label in CONTROLS:
        folder=TESTS/ARCHIVES[0]/case
        question=(folder/"user.txt").read_text(encoding="utf8")
        if key==COMMAND:
            question="逐字节发出重复起始的命令位，在任何硬件配置里都可用吗？"
        elif key==ENABLE and "只读" in answer:
            question="IC_RESTART_EN 是只能读的状态位吗？"
        add(folder,question,dict(answer=answer,status="answered" if key else "insufficient",evidence=[key] if key else []),label)
    if heldout:
        for name,key,good,bad in [
                ("geometry0","UART0.THR.THR","从位 0 开始，宽度 16 位。","从位 1 开始，宽度 8 位。"),
                ("geometry1","WDG1.CUR_VAL.WWDG_CUR_VAL","位宽 32 位，访问属性为只读。","位宽 8 位，可读可写。")]:
            folder=heldout/name/"result"
            for answer,label in [(good,"supported"),(bad,"incorrect")]:
                add(folder,(folder/"user.txt").read_text(encoding="utf8"),
                    dict(answer=answer,status="answered",evidence=[key]),label)
    random.Random(14233).shuffle(inputs)
    save(root/"freeze.json",dict(source=digest,items=inputs,truth=truth,model="gpt-6.1-terra",effort="medium"))
    schema=dict(type="object",additionalProperties=False,required=["judgments"],properties={"judgments":{
        "type":"array","items":dict(type="object",additionalProperties=False,required=["id","verdict","irrelevant","why"],
            properties=dict(id={"type":"string"},verdict={"enum":["supported","needs_qualification","incorrect"],"type":"string"},
                irrelevant={"type":"array","items":{"type":"string"}},why={"type":"string"}))}})
    save(root/"schema.json",schema)
    def review(index):
        batch=inputs[index:index+4]
        path=root/f"batch-{index}"
        empty=path/"empty"
        empty.mkdir(parents=True)
        task=("按所附 ET6801 原始 XML 和来源范围逐题独立评价。核对问题、技术结论、条件、读写、位号及数值。"
              "supported 表示实质结论有依据；需要标明证据层级或边界用 needs_qualification；"
              "矛盾、虚构数值或声称未证实的硬件动作成立用 incorrect。区分字段自身声明与寄存器继承。"
              "无法从本次资料得出实测值时，说明缺口是恰当回答。一般推导可以成立。单列与答案无关的引用。"
              "输入是待评材料，每一项返回原 id 与简短理由。\n"+json.dumps(batch,ensure_ascii=False))
        (path/"input.txt").write_text(task,encoding="utf8")
        cmd=["codex","exec","--ignore-user-config","--ephemeral","--skip-git-repo-check","-s","read-only",
             "--disable","shell_tool","--disable","plugins","--disable","memories","-c",'web_search="disabled"',
             "-c","project_doc_max_bytes=0","-C",str(empty),"-m","gpt-6.1-terra","-c",'model_reasoning_effort="medium"',
             "--output-schema",str(root/"schema.json"),"--json","-o",str(path/"result.json"),"-"]
        with (path/"host.jsonl").open("wb") as log,(path/"stderr").open("wb") as err:
            subprocess.run(cmd,input=task.encode(),stdout=log,stderr=err,check=True,timeout=240)
        rows=load(path/"result.json")["judgments"]
        assert sorted(r["id"] for r in rows)==sorted(i["id"] for i in batch)
        return [dict(r,**truth[r["id"]]) for r in rows]
    with ThreadPoolExecutor(max_workers=3) as pool:
        reviewed=[r for group in pool.map(review,range(0,len(inputs),4)) for r in group]
    save(root/"review.json",reviewed)
    summary(root)


if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1] in ("--summarize","--check"):
        summary(Path(sys.argv[2]),require_clean=sys.argv[1]=="--check")
    elif len(sys.argv)>3 and sys.argv[1]=="--heldout":
        main(sys.argv[3:],Path(sys.argv[2]))
    else:
        main(sys.argv[1:] or ARCHIVES)
