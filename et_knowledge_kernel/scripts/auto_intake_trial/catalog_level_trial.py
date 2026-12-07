"""GPIO catalog compatibility through the existing project host and PostgreSQL."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import hashlib
import os
import statistics
import subprocess
import sys
from time import perf_counter
from uuid import uuid4

from isolated_reader import ROOT
from run_codex import Kernel, load, save

TESTS = ROOT/".local/tests"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

IP = "et6801.gpioa"
FEATURE = "function-17"
FIRST = "GPIOA.INTTYPECLR.INTTYPECLR"
SECOND = "GPIOA.INTPOLCLR.INTPOLCLR"
EXTRA = "GPIOA.OUTENCLR.OUTENCLR"
GROUP = "catalog-group-digital"
PROMPTS = {
    "first": "我要核对 ET6801 GPIOA 的 INTTYPECLR.INTTYPECLR。对应位读回 1 能说明什么？由此能判断上升沿或下降沿吗？请给字段依据。",
    "reuse": "ET6801 GPIOA 的 INTTYPECLR.INTTYPECLR 读到 1，是不是仅凭这一位就能确定具体的边沿方向？请给出处。",
    "new": "对于 ET6801 GPIOA 的 INTPOLCLR.INTPOLCLR，在已选边沿触发的前提下，对应位读回 0 是哪个方向？请给这个字段的依据。",
    "unseen": "ET6801 GPIOA 的 OUTENCLR.OUTENCLR 对应位读回 0 时，表示引脚的信号方向是什么？请给字段依据。",
}


def host(root, tag, task, role="A"):
    folder=root/tag
    folder.mkdir()
    (folder/(role+".json")).write_bytes((root/"project.json").read_bytes())
    (folder/(role+".txt")).write_text(task,encoding="utf8")
    cmd=[sys.executable,"-X","utf8","-B",str(Path(__file__).with_name("isolated_reader.py")),
         str(folder),role,str(folder/"out")]
    with (folder/"stdout.log").open("wb") as log:
        subprocess.run(cmd,stdout=log,stderr=log,env=dict(os.environ,PYTHONUTF8="1"),check=True)
    return load(folder/"out/result.json")


def benchmark(root, command, name):
    folder=root/name
    folder.mkdir()
    result={}
    with closing(Kernel(command,folder)) as k:
        for op, params in [("current",dict(node=IP)),("lookup",dict(clues="ET6801 GPIO 中断"))]:
            samples=[]
            for i in range(105):
                start=perf_counter()
                k.ask(op,**params)
                if i>=5:
                    samples.append((perf_counter()-start)*1000)
            result[op]=dict(samples=len(samples),p50_ms=statistics.median(samples),
                            p95_ms=sorted(samples)[94])
    save(folder/"times.json",result)
    return result


def old_baseline(root):
    cmd=load(root/"project.json")["kernel"]
    old=cmd[:cmd.index("agent")]+["run",".local/target/release/kernel-cli",cmd[-1],"--postgres","timing"]
    return benchmark(root,old,"old-timings")


def prepare(root,source_config):
    cfg=load(source_config)
    root.mkdir()
    (root/"empty").mkdir()
    name="catalog_trial_"+uuid4().hex[:10]
    pg=["wsl","-d","Ubuntu","--","env","ET_KERNEL_PG_INSTANCE=stage1","bash","scripts/postgres-local.sh"]
    subprocess.run([*pg,"psql","-d","postgres","-c","CREATE DATABASE "+name],check=True,capture_output=True)
    nodes=[dict(id="et6801",label="ET6801"),dict(id=IP,parent="et6801",label="GPIOA"),
           dict(id=FEATURE,parent=IP,label="中断类型读回")]
    save(root/"seed.json",nodes)
    cmd=["wsl","-d","Ubuntu","--","env","ET_KERNEL_PG_INSTANCE=stage1","ET_KERNEL_DATABASE="+name,"ET_KERNEL_TIMING=1",
         next(s for s in cfg["kernel"] if s.startswith("ET_KERNEL_SVD_DIR=")),
         "bash","scripts/postgres-local.sh","agent",(root/"seed.json").relative_to(ROOT).as_posix()]
    cfg.update(workspace=str(root/"empty"),resources=[],peripherals={IP:"GPIOA"},kernel=cmd)
    save(root/"project.json",cfg)
    save(root/"freeze.json",dict(prompts=PROMPTS,seed=digest(root/"seed.json"),config=digest(root/"project.json"),
         plugin={p.name:digest(p) for p in (ROOT/"adapters/project").glob("*.py")},
         model="gpt-6.1-terra",effort="medium",database=name))
    host(root,"before",PROMPTS["first"])
    with closing(Kernel(cmd+["audit"],root)) as k:
        save(root/"before.json",k.ask("current",node=IP,limit=64))
    changed=nodes+[dict(id=GROUP,parent="et6801",label="数字外设")]
    changed[1]=dict(changed[1],parent=GROUP)
    save(root/"rewritten-seed.json",changed)
    invalid=cmd[:-1]+[(root/"rewritten-seed.json").relative_to(ROOT).as_posix(),"audit"]
    proc=subprocess.run(invalid,input=b"",capture_output=True)
    save(root/"mismatch.json",dict(rc=proc.returncode,stderr=proc.stderr.decode("utf8",errors="replace")))
    assert proc.returncode and b"catalog_mismatch" in proc.stderr


def session(root, actor, *settings):
    cmd=load(root/"project.json")["kernel"]
    cmd[cmd.index("bash"):cmd.index("bash")]=settings
    return closing(Kernel(cmd+[actor],root))


def rejected(call, code):
    try:
        call()
    except ValueError as err:
        assert err.args[0]["code"]==code, err
        return err.args[0]
    raise AssertionError(f"expected {code}")


def insert(k, revision, group, preview=False):
    return k.ask("insert_catalog_group",expected_revision=revision,group=group,preview=preview)


def groups_trial(root):
    original=load(root/"before.json")["proposals"]
    first=next(c for c in original if c["source_ref"].endswith("#"+FIRST))
    group=dict(id=GROUP,label="数字外设",parent="et6801",children=[IP])
    interrupt=dict(id="interrupt-folder",label="中断",parent=IP,children=[FEATURE])
    results={}
    admin_flag="ET_KERNEL_CATALOG_ADMIN=1"
    with session(root,"admin") as reader, session(root,"maintainer",admin_flag) as editor:
        assert reader.ask("catalog_status")["revision"]==0
        assert reader.ask("current",node=IP)["proposals"]==original
        results["permission"]=rejected(lambda:insert(reader,0,group),"catalog_forbidden")
        policy=load(ROOT/"examples/et6801-gpio-short-policy.json")[0]["policy"]
        source=policy["sources"][0]
        with session(root,"fixture-reviewer","ET_KERNEL_CAN_REVIEW=1") as reviewer:
            reviewer.ask("set_source_policy",node=FEATURE,expected_version=0,policy=policy)
        receipt=reader.ask("contribute",source_ref=source["source_ref"],
            claim="该类型位返回一，表示采用边沿方式；仅凭这一位不能判别边沿方向。")
        feature=reader.ask("current",node=FEATURE)["proposals"]
        assert receipt["status"]=="linked" and len(feature)==1
        results["feature_before"]=feature
        results["preview"]=insert(editor,0,group,True)
        assert results["preview"]["proposals"]["count"]==len(original)+len(feature)
        assert reader.ask("current",node=IP)["node"]["parent"]=="et6801"
        results["inserted"]=insert(editor,0,group)
        assert results["inserted"]["revision"]==1
        assert insert(editor,0,group)["status"]=="already_present"
        assert reader.ask("current",node=IP)["node"]["parent"]==GROUP
        assert reader.ask("current",node=IP)["proposals"]==original
        results["stale"]=rejected(lambda:insert(editor,0,interrupt),"catalog_revision_conflict")
        bad=dict(interrupt,children=[FEATURE,FEATURE])
        results["duplicate_child"]=rejected(lambda:insert(editor,1,bad),"invalid_input")
        assert reader.ask("catalog_status")["revision"]==1
        assert insert(editor,1,interrupt)["revision"]==2
        renamed=dict(interrupt,label="另一个名字")
        results["id_conflict"]=rejected(lambda:insert(editor,2,renamed),"id_conflict")
        browsing=reader.ask("catalog_children",parent=IP)
        assert browsing["revision"]==2 and [n["id"] for n in browsing["children"]]==[interrupt["id"]]
        results["feature_after"]=reader.ask("current",node=FEATURE)
        assert results["feature_after"]["proposals"]==feature
        assert results["feature_after"]["node"]["parent"]==interrupt["id"]
        for parent,child in [("et6801",GROUP),(GROUP,IP),(interrupt["id"],FEATURE)]:
            page=reader.ask("current",node=parent)
            assert not page["proposals"] and child in {c["node"] for c in page["available_children"]}
        results["lookup"]=reader.ask("lookup",clues="ET6801 GPIO 中断")
        assert any(x["node"]==FEATURE and x["path"]==["ET6801","数字外设","GPIOA","中断","中断类型读回"]
                   for x in results["lookup"])
        assert reader.ask("get_contribution",id=first["contribution_id"])["source_ref"]==first["source_ref"]
        bad=dict(interrupt,id="wrong-parent",parent="et6801",children=[FEATURE])
        results["wrong_parent"]=rejected(lambda:insert(editor,2,bad),"invalid_input")
    save(root/"directory.json",results)


def concurrent_trial(root):
    def compete(i):
        with session(root,"maintainer-"+str(i),"ET_KERNEL_CATALOG_ADMIN=1") as editor:
            group=dict(id="empty-"+str(i),label="预留目录"+str(i),parent=GROUP,children=[])
            try:
                return insert(editor,2,group)
            except ValueError as e:
                return e.args[0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(compete,[1,2]))
    assert sum(r.get("status")=="inserted" for r in results)==1
    assert sum(r.get("code")=="catalog_revision_conflict" for r in results)==1
    with session(root,"reopened") as r:
        assert r.ask("catalog_status")["revision"]==3
    return results


def attest(root):
    frozen=load(root/"freeze.json")
    assert digest(root/"seed.json")==frozen["seed"]
    assert digest(root/"project.json")==frozen["config"]
    assert {p.name:digest(p) for p in (ROOT/"adapters/project").glob("*.py")}==frozen["plugin"]
    old=load(root/"before.json")["proposals"]
    reused=load(root/"reuse/out/result.json")
    new=load(root/"new/out/result.json")
    plan=load(root/"new-fact-case.json")
    new_field=plan["first_contribution_field"]
    with session(root,"reopened") as k:
        current=k.ask("current",node=IP,limit=64)["proposals"]
        assert all(c in current for c in old)
        first=next(c for c in old if c["source_ref"].endswith("#"+FIRST))
        assert any(r["status"]=="reused" and r.get("ref")==first["source_ref"] for r in reused["handoff"])
        fresh=load(root/plan["first_contribution_run"]/"out/result.json")
        assert any(r["key"]==new_field and r["status"]=="linked" and r["receipt"]["receipt"]=="created" for r in fresh["handoff"])
        if new_field!=SECOND:
            assert any(r["status"]=="reused" and r.get("ref","").endswith("#"+SECOND) for r in new["handoff"])
            assert "输入" in fresh["answer"]
        assert "下降沿" in new["answer"] and "上升沿" in reused["answer"] and "下降沿" in reused["answer"]
        assert len(current)==len({c["source_ref"] for c in current}) and len(current)>len(old)
        retry=k.ask("contribute",source_ref=first["source_ref"],fact=first["proposal"]["claim"])
        assert retry["proposal"]==first["proposal"]["id"] and k.ask("current",node=IP,limit=64)["proposals"]==current
        save(root/"after.json",current)
    agent_runs={}
    for tag in ["before","reuse","new"]+(["unseen"] if new_field!=SECOND else []):
        role="A" if tag=="before" else "B"
        run=root/tag
        assert digest(run/(role+".json"))==frozen["config"]
        model=load(run/"out/model.json")
        assert model["model"]==frozen["model"] and model["effort"]=="medium"
        phases=[json.loads(line) for line in (run/"out/phases.jsonl").read_text("utf8").splitlines()]
        agent_runs[tag]=dict(**model,elapsed_ms=phases[-1]["elapsed_ms"],result=load(run/"out/result.json"))
    return dict(original_cards=len(old),final_cards=len(current),unchanged_cards=len(old),duplicate_receipt=retry,
                frozen_config_sha256=frozen["config"],database=frozen["database"],agents=agent_runs)


def accept(root):
    known={c["source_ref"].split("#")[-1] for c in load(root/"before.json")["proposals"]}
    field,tag=(SECOND,"new") if SECOND not in known else (EXTRA,"unseen")
    if field in known:
        raise ValueError("Both test fields already contributed. The fixture cannot test first contribution.")
    save(root/"new-fact-case.json",dict(known=sorted(known),first_contribution_field=field,
         first_contribution_run=tag,prompts=PROMPTS))
    groups_trial(root)
    for case in ["reuse","new"]+(["unseen"] if tag=="unseen" else []):
        host(root,case,PROMPTS[case],"B")
    result=attest(root)
    result["concurrent"]=concurrent_trial(root)
    cmd=load(root/"project.json")["kernel"]
    invalid=cmd[:-1]+[(root/"rewritten-seed.json").relative_to(ROOT).as_posix(),"audit"]
    proc=subprocess.run(invalid,input=b"",capture_output=True)
    assert proc.returncode and b"catalog_mismatch" in proc.stderr
    result["mismatched_seed"]=proc.stderr.decode("utf8").strip()
    result["after_times"]=benchmark(root,cmd+["timing"],"new-timings")
    if (root/"old-timings/times.json").exists():
        result["before_times"]=load(root/"old-timings/times.json")
    save(root/"acceptance.json",result)
    print("PASS",root/"acceptance.json")


if __name__=="__main__":
    action=sys.argv[1]
    root=Path(sys.argv[2]).resolve()
    if root==TESTS or not root.is_relative_to(TESTS):
        raise ValueError("choose a project-local trial directory")
    if action=="prepare":
        prepare(root,Path(sys.argv[3]) if len(sys.argv)>3 else TESTS/"mixed-materials-wdg-20261129/native/config.json")
    elif action=="old-baseline":
        old_baseline(root)
    elif action=="accept":
        accept(root)
    else:
        raise SystemExit("unknown action")
