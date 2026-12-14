"""Predeclare a new same-edition question, vary only the added source, run the real B host."""
from pathlib import Path
from hashlib import sha256
import secrets
import sys

from discover_gaps import ROOT, TESTS, digest, read
from citation_induction_db import answer, events, save
import discovery_readers

AREA=ROOT/".local/feedback-effect"
QUESTION="评审 ET6001 的 PGA 示例入口。配置步骤执行完后，程序接下来会做什么？请说明源码依据和能确认的范围。"
PGA=TESTS/"functional-source-handoff-20261204/pga"


def prepare(area, pilot=None, original=False):
    where=PGA/"new/B-example-1"
    configs=[read(path/"query-config.json") for path in (where,PGA/"main-control/B-example-1")]
    cfg={k:configs[0][k] for k in ("project","peripherals","source","manual_pins","code_pins")}
    assert all(cfg[k]==configs[1][k] for k in cfg)
    lookup=next(e["response"]["result"] for e in events(where,"kernel.jsonl") if e["request"]["op"]=="lookup")
    shelves=[next(e["response"]["result"] for e in events(path,"kernel.jsonl") if e["request"]["op"]=="current")
             for path in (where,PGA/"main-control/B-example-1")]
    before,after=[{p["source_ref"]:p for p in s["proposals"]} for s in shelves]
    assert before.keys() < after.keys() and all(p["proposal"]["quote"]==after[k]["proposal"]["quote"] for k,p in before.items())
    added,=after.keys()-before.keys()
    excluded=[]
    if pilot:
        pilot_plan=read(pilot/"plan.json")
        visible=[]
        for tag,arm in pilot_plan["jobs"].items():
            if (pilot/tag/"context.json").exists():
                shelf=read(pilot/(tag+".shelf"))
                assert digest(shelf)==pilot_plan["shelves"][tag]
                assert {x["source_ref"] for x in shelf["current"]["proposals"]}==set((before,after)[arm])
                visible.append({v["ref"] for v in read(pilot/tag/"context.json")["records"].values()})
        assert len(visible)>=2
        excluded=sorted(before.keys()-set.intersection(*visible))
        before={k:v for k,v in before.items() if k not in excluded}
    question=(where/"user.txt").read_text(encoding="utf-8-sig").strip() if original else QUESTION
    card=after[added]
    pin,key=added.split("#")
    owner,symbol=key.rsplit("/",1)
    assert cfg["code_pins"][owner]==pin.split(":")[-1] and symbol=="main"
    source=read(PGA/"main-control/A.json")
    file,=[Path(f) for f in source["resources"] if Path(f).name==owner.split("/")[-1]]
    assert sha256(file.read_bytes()).hexdigest()==cfg["code_pins"][owner]
    assert card["proposal"]["quote"] in file.read_text(encoding="utf-8-sig")
    jobs={secrets.token_hex(6):n for n in (0,1,1,0)}
    plan=dict(question=question,model="gpt-6.1-terra",effort="medium",jobs=jobs,config=cfg,
              pilot=pilot.name if pilot else None,excluded=excluded,
              expected="按源程序，配置调用均返回后停在 while (1) 空循环；不能当作板上执行证据。",
              target=added,shelves={},node=shelves[0]["node"]["id"])
    for tag,arm in jobs.items():
        current=dict(shelves[0],proposals=list(before.values())+([card] if arm else []))
        shelf=dict(lookup=lookup,task=question,node=plan["node"],current=current)
        save(area/(tag+".shelf"),shelf)
        plan["shelves"][tag]=digest(shelf)
    save(area/"plan.json",plan)
    return plan


def run(original):
    area=AREA/secrets.token_hex(5)
    (area/"empty").mkdir(parents=True)
    pilot=AREA/sys.argv[sys.argv.index("--pilot")+1] if "--pilot" in sys.argv else None
    if pilot and pilot.resolve().parent != AREA:
        raise ValueError("Invalid pilot location")
    plan=prepare(area,pilot,original)
    print("sealed",area.name,digest(plan),flush=True)
    if "--run" not in sys.argv:
        return
    rows={}
    for tag,n in plan["jobs"].items():
        path=area/(tag+".shelf")
        cfg=dict(plan["config"],workspace=str(area/"empty"),
                 kernel=[sys.executable,"-B",str(Path(discovery_readers.__file__).resolve()),"--serve",str(path)])
        response=answer(area,cfg,plan["question"],tag)
        assert digest(read(path))==plan["shelves"][tag]
        refs={r["source_ref"] for r in read(path)["current"]["proposals"]}
        assert refs=={v["ref"] for v in read(area/tag/"context.json")["records"].values()}
        rows[tag]=response
        print(tag,response["status"],round(response["ms"]),flush=True)
    assert digest(read(area/"plan.json"))==digest(plan)
    save(area/"readers.json",dict(plan=digest(plan),rows=rows))


if __name__=="__main__":
    run(False)
    if "--both" in sys.argv:
        run(True)
