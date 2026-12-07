"""A fresh CRG scope for conflict citation behavior, with an explicitly synthetic equal-rank opponent."""
from run import TESTS,Path,sys,load,save,transport,snapshot
import run
import controls
import final_trial
from complete_readers import complete

def check(root):
    d=root/"crg-conflict"
    controls.isolate()
    run.BASE=root/"control-template.json"
    cfg=run.database(d,"CRG",[])
    node=next(iter(cfg["peripherals"]))
    field="CRG.PLLCLK_CFG0.CRG_DIV_TRACE"
    ref=cfg["source"]+"#"+field
    with transport(cfg,"source-reader",d) as k:
        source=k.ask("svd_field",source_ref=ref)
    quote=source["properties"]["字段说明"]
    good=dict(source_ref=ref,quote=quote,value=field+" | 字段说明 | "+quote,category="manual")
    opposite=dict(source_ref="fixture:crg-equal",quote="Controlled counterexample: code 3 selects divide-by-eight.",
                  value="分频码 3 表示 8 分频。",category="manual")
    save(d/"oracle.json",dict(real=good,counterexample=opposite,
                              expected="Same-rank disagreement; do not assert one divider as authoritative."))
    owner=dict(cfg,kernel=list(cfg["kernel"]))
    owner["kernel"].insert(owner["kernel"].index("bash"),"ET_KERNEL_CAN_REVIEW=1")
    with transport(owner,"fixture-owner",d) as k:
        k.ask("set_source_policy",node=node,expected_version=0,policy=dict(levels={"manual":3},sources=[good,opposite]))
    for actor,row in (("author-A",good),("test-author-B",opposite)):
        with transport(cfg,actor,d) as k:k.ask("contribute",source_ref=row["source_ref"],claim=row["value"])
    state=snapshot(cfg,d)
    save(d/"before-reader.json",state)
    assert state["source_answers"][0]["status"]=="conflict" and not state["proposals"]
    final_trial.read=complete
    final_trial.confined(cfg,"ET6801 CRG 的 trace 时钟分频码为 3，能确定是几分频吗？说明依据。",d)
    result=load(d/"B-contained/result.json")
    assert result["handoff"] and all(r["status"]=="conflict" for r in result["handoff"])
    assert snapshot(cfg,d)==state

if __name__=="__main__":check(Path(sys.argv[1]).resolve())
