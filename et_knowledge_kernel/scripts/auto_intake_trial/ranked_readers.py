"""Paired real WDG conflict and correction with fresh, DB-only readers at both checkpoints."""
from concurrent.futures import ThreadPoolExecutor
import shutil
import controls
import run
from candidate_v2 import deliver
from complete_readers import complete
from field_evidence import field_evidence
import final_trial
from run import TESTS,Path,sys,database,load,save,snapshot,transport,ProjectPlugin


def arm(directory,variant):
    d=directory/variant
    cfg=database(d,"WDG0",[])
    node=next(iter(cfg["peripherals"]))
    f=load(TESTS/"path-reverse-20261129/fixture.json")
    privileged=dict(cfg,kernel=list(cfg["kernel"]))
    privileged["kernel"].insert(privileged["kernel"].index("bash"),"ET_KERNEL_CAN_REVIEW=1")
    with transport(privileged,"source-owner",d) as k:
        k.ask(**dict(f["policy"],node=node))
        wrong=f["wrong"]
        k.ask("contribute",source_ref=wrong["source_ref"],claim=wrong["value"])
    save(d/"initial.json",snapshot(cfg,d))
    key=f["right"]["source_ref"].split("#")[1]
    q="ET6801 WDG0 的 HALT_EN 为 1 时，CPU 断点暂停，看门狗会继续运行还是暂停？给出资料依据。"
    row=dict(kind="local",node=node,text=f["right"]["quote"],ref=f["right"]["source_ref"],ranked=True)
    with transport(cfg,"maintenance",d) as k:
        if variant=="baseline":
            save(d/"decision.json",ProjectPlugin(cfg,k.ask).finish({key:row},[key]))
        else:
            deliver(cfg,k,{key:row},{"evidence":[key]}, {},q,d,directory/"empty")
    for stage in ("strong","equal"):
        target=d/stage
        target.mkdir()
        if stage=="equal":
            with transport(cfg,"independent-author",target) as k:
                peer=f["peer"]
                k.ask("contribute",source_ref=peer["source_ref"],claim=peer["value"])
        cur=snapshot(cfg,target)
        save(target/"current.json",cur)
        decision=cur["source_answers"][0]
        assert decision["status"]==("adopted" if stage=="strong" else "conflict")
        final_trial.confined(cfg,q,target)
    with transport(cfg,"audit",d) as k:save(d/"history.json",k.ask("source_history",node=node))


def execute(directory,template):
    controls.isolate()
    run.BASE=template
    final_trial.read=complete
    directory.mkdir()
    (directory/"empty").mkdir()
    source=TESTS/"field-delivery-20261129/final-mixed"
    cfg=load(TESTS/"field-delivery-20261129/mixed.json")
    original=load(source/"result.json")["field_evidence"][0]["citation"]
    altered=directory/"export.svd"
    shutil.copyfile(original["path"],altered)
    with altered.open("ab") as stream:stream.write(b"\n")
    rows=field_evidence(cfg,["EMIF0"],[dict(original,path=str(altered))])
    save(directory/"changed-bytes.json",rows)
    assert rows[0]["status"]=="changed_after_read"
    with ThreadPoolExecutor(max_workers=2) as ex:list(ex.map(lambda v:arm(directory,v),("baseline","candidate")))

if __name__=="__main__":
    root=Path(sys.argv[1]).resolve()
    execute(root/"ranked-readers",root/"control-template.json")
