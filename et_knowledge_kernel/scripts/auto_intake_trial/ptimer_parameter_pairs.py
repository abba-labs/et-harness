"""Isolated reader experiment. No change to the project plugin or production intake."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from itertools import permutations
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from time import perf_counter
import json
import os
import secrets
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"adapters/project"))
from manual_prose_replay import check_disk, pg_base
from project_plugin import relevant
import query_search_tool
import query_session
from retrieval_policy import PolicyStore, json_sql
from run_codex import save

ARCHIVE = ROOT/".local/tests/functional-source-handoff-20261204/holdout"
ALL = ("function_only","both","macros_first")
NODE = "et6001.ptimer"
SCOPE = dict(node=NODE,sources=["内核当前知识卡和版本化源码"])


def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def lines(p):
    return [json.loads(line) for line in p.read_text(encoding="utf8").splitlines() if line]


def digest(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def sql(statement):
    # psql is bound to the disposable disk, never the developer's primary database.
    cmd = [*pg_base(),"bash","scripts/postgres-local.sh","psql","-XqAt","-v","ON_ERROR_STOP=1",
           "-d","et_kernel","-f","-"]
    return subprocess.run(cmd,input=statement,encoding="utf8",cwd=ROOT,capture_output=True,check=True).stdout.strip()


def materials():
    frozen = read(ARCHIVE/"freeze.json")
    prev = ARCHIVE/"diagnostic-reference"
    stock = read(prev/"after-A.json")["proposals"]
    seen = {}
    for path in sorted(prev.glob("B-*/search.jsonl")):
        for event in lines(path):
            seen.update(event["records"])
    records = {}
    for card in stock:
        key = card["proposal"]["id"]
        row = seen[key]
        assert row["ref"] == card["source_ref"] and row["text"].endswith(
            "\n".join(s.strip() for s in card["proposal"]["quote"].splitlines() if s.strip()))
        records[key] = row
    assert len(records)==11
    source, = [Path(path) for path in frozen["sources"] if Path(path).name=="et6x_ptimer.c"]
    raw = source.read_bytes()
    sha = sha256(raw).hexdigest()
    assert frozen["sources"][str(source)]==sha
    excerpt="\n".join(raw.decode("utf-8-sig").splitlines()[39:46])
    assert excerpt.count("#define")==4
    assert not any("#define MAX_PRESCALER_VALUE" in r["text"] for r in records.values())
    macro_ref=f"source:sha256:{sha}#et6x_ptimer.c:L40-L46"
    macro_key="short-"+str(uuid.uuid5(uuid.NAMESPACE_URL,macro_ref))
    macro=dict(kind="knowledge",node=NODE,ref=macro_ref,
               text="此版本 C 源文件 | et6x_ptimer.c 第 40–46 行\n"+excerpt,version=1)
    return records,macro_key,macro


class SnapshotReader:
    def __init__(self,*args):
        pass

    def close(self):
        pass


def catalog(table):
    if table not in ("with_defs","without_defs"):
        raise ValueError("Unknown trial inventory")
    data = sql("BEGIN READ ONLY; SELECT json_agg(json_build_array(k,record) ORDER BY seq)"
               f" FROM ptimer_pair.{table}; COMMIT;")
    return dict(json.loads(data))


def search(cfg, unused_kernel, node, query, out, origin, **kwargs):
    if node!=NODE or not isinstance(query,str) or not 1<=len(query.strip())<=500:
        raise ValueError("Unknown node or empty query")
    clock=perf_counter()
    fixture=cfg["paired_input"]
    records=catalog(fixture["table"])
    db_ms=(perf_counter()-clock)*1000
    if origin=="agent":
        batch=relevant(list(records.items()),query,12,4000)
    else:
        batch={k:r for k,r in records.items() if k!=fixture["omit_first"]}
    result=dict(source_scope=SCOPE,records=batch)
    with (out/"search.jsonl").open("a",encoding="utf8") as log:
        log.write(json.dumps(dict(node=node,query=query,origin=origin,**result,db_ms=round(db_ms,3),
                                 ms=(perf_counter()-clock)*1000),ensure_ascii=False)+"\n")
    return result


def reader(run, block, arm):
    label=f"b{block}-{arm}"
    folder=run/label
    proto=read(run/"protocol.json")
    cfg=dict(project="ET6001 PTIMER 软件维护",peripherals={NODE:"PTIMER"},source="",
             workspace=str(run/"empty"),resources=[],kernel=[],
             paired_input=dict(trial=os.environ["ET_KERNEL_MANAGED_TRIAL"],
                               table="without_defs" if arm=="function_only" else "with_defs",
                               omit_first=proto["init"] if arm=="macros_first" else None),
             trial_retrieval_policy={"preview":proto["route"]})
    cfgfile=run/(label+".json")
    save(cfgfile,cfg)
    args=SimpleNamespace(config=cfgfile,task=run/"question.txt",output=folder,actor="consumer",
                         query_session=secrets.token_hex(12),active_node=None,model="gpt-6.1-terra",
                         effort="medium",delivery_events=False)
    native=query_session.collect_host
    def with_snapshot_tool(cmd,*args,**kwargs):
        key="mcp_servers.project_knowledge.args="
        index=next(i for i,v in enumerate(cmd) if v.startswith(key))
        cmd[index]=key+json.dumps(["-B",str(Path(__file__).resolve()),"serve",str(folder)])
        return native(cmd,*args,**kwargs)
    with patch.object(query_session,"search",search), patch.object(query_session,"Kernel",SnapshotReader), \
         patch.object(query_session,"collect_host",with_snapshot_tool):
        query_session.run_query(args)


def check_result(folder):
    ctx=read(folder/"context.json")
    metrics=read(folder/"metrics.json")
    events=lines(folder/"host.jsonl")
    items=[e["item"] for e in events if e["type"]=="item.completed"]
    calls=[i for i in items if i["type"]=="mcp_tool_call" and i.get("server")=="project_knowledge"]
    outside=[i for i in items if i["type"] in ("web_search","command_execution","file_change","collab_tool_call")
             or (i["type"]=="mcp_tool_call" and i.get("server")!="project_knowledge")]
    searches=lines(folder/"search.jsonl")
    assert not ctx["history"] and searches[0]["records"]==ctx["records"]
    available={k:r for entry in searches for k,r in entry["records"].items()}
    answer=read(folder/"result.json")
    assert all(available[k]["ref"]==answer["refs"][k] for k in answer["evidence"])
    return dict(answer=answer["answer"],cited_sources={k:available[k] for k in answer["evidence"]},
                valid=not outside,outside=[(i["type"],i.get("server"),i.get("tool")) for i in outside],
                agent_searches=len(searches)-1,search_attempts=len(calls),
                search_errors=[i.get("error") or i.get("result") for i in calls
                               if i.get("error") or (i.get("result") or {}).get("isError")],
                first_keys=list(ctx["records"]),received=list(available),
                search_events=[{k:e[k] for k in ("origin","query","db_ms","ms")} for e in searches],
                elapsed_ms=metrics["total_ms"],model_ms=metrics["agent_wall_ms"],prefetch_ms=metrics["prefetch_ms"],
                check_ms=metrics["final_check_ms"],token_usage=metrics["token_usage"])


def run_one(run, block, arm):
    name=f"b{block}-{arm}"
    start=perf_counter()
    with (run/(name+".stdout")).open("wb") as stdout,(run/(name+".stderr")).open("wb") as stderr:
        p=subprocess.run([sys.executable,"-B","-X","utf8",str(Path(__file__).resolve()),
                          "reader",str(run),str(block),arm],stdout=stdout,stderr=stderr)
    summary=check_result(run/name) if p.returncode==0 else dict(valid=False,error=p.returncode)
    save(run/(name+"-summary.json"),dict(**summary,wall_ms=(perf_counter()-start)*1000))
    print(name,p.returncode,summary["valid"],flush=True)


def experiment(run):
    run.mkdir(parents=True,exist_ok=False)
    (run/"empty").mkdir()
    check_disk(run)
    base,mkey,macro=materials()
    init,=[k for k,r in base.items() if r["ref"].endswith("/PTIM_Init")]
    source=ARCHIVE/"B-limits.txt"
    (run/"question.txt").write_bytes(source.read_bytes())
    rubric=read(ARCHIVE/"grading-only.json")["limits"]
    save(run/"rubric.json",rubric)
    policy=PolicyStore()
    policy.initialize()
    forced=dict(actions={"ordinary":"search","source_gap":"search"})
    route=digest(forced)
    policy.sql("INSERT INTO retrieval_trial.versions VALUES ('"+route+"',"+json_sql(forced)+") ON CONFLICT DO NOTHING")
    payload=[dict(seq=i,k=k,record=r) for i,(k,r) in enumerate(base.items())]
    sql("BEGIN; CREATE SCHEMA ptimer_pair; CREATE TABLE ptimer_pair.without_defs(seq int UNIQUE,k text PRIMARY KEY,record jsonb);"
        " INSERT INTO ptimer_pair.without_defs SELECT * FROM jsonb_to_recordset("+json_sql(payload)+
        ") AS t(seq int,k text,record jsonb); CREATE TABLE ptimer_pair.with_defs AS TABLE ptimer_pair.without_defs;"
        " INSERT INTO ptimer_pair.with_defs VALUES (11,'"+mkey+"',"+json_sql(macro)+"); COMMIT;")
    stocks={t:catalog(t) for t in ("without_defs","with_defs")}
    assert stocks["without_defs"]==base and stocks["with_defs"]==dict(base,**{mkey:macro})
    save(run/"inventories.json",stocks)
    # Exercise the real stdio server from the empty reader workspace before any reader sees the task.
    probe=run/"transport-probe"
    probe.mkdir()
    save(probe/"query-config.json",dict(peripherals={NODE:"PTIMER"},kernel=[],actor="consumer",
         paired_input=dict(table="with_defs",trial=os.environ["ET_KERNEL_MANAGED_TRIAL"])))
    request=dict(jsonrpc="2.0",id=1,method="tools/call",
                 params=dict(name="search",arguments=dict(node=NODE,query="PTIM_Init")))
    output=subprocess.run([sys.executable,"-B","-X","utf8",str(Path(__file__).resolve()),"serve",str(probe)],
                          cwd=run/"empty",input=json.dumps(request)+"\n",capture_output=True,encoding="utf8",check=True)
    response=json.loads(output.stdout)
    assert not response["result"]["isError"] and lines(probe/"search.jsonl")
    probe_records=json.loads(response["result"]["content"][0]["text"])["records"]
    assert probe_records and all(stocks["with_defs"][k]==v for k,v in probe_records.items())
    save(probe/"response.json", response)
    orders=list(permutations(ALL))
    save(run/"protocol.json",dict(question_sha=sha256(source.read_bytes()).hexdigest(),rubric_sha=digest(rubric),
         init=init,macro=mkey,macro_source=macro["ref"],orders=orders,route=route,
         database_sha={k:digest(v) for k,v in stocks.items()},model="gpt-6.1-terra",effort="medium",
         scoring="Four pre-existing binary criteria, blinded to arm. All first attempts, no replacements. "
         "Any external tool attempt invalid. Compare matched valid blocks. Report independent outcomes too.",
         model_input="Unchanged query_session instructions, original question, empty history and workspace. "
         "Same database-only optional search and ranker. Initial batch forced for this experiment only."))
    def block(i):
        for arm in orders[i]:
            run_one(run,i+1,arm)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(block,range(len(orders))))
    assert {t:digest(catalog(t)) for t in stocks}==read(run/"protocol.json")["database_sha"]
    for i in range(1,7):
        batches={arm:read(run/f"b{i}-{arm}"/"context.json")["records"] for arm in ALL}
        assert batches["both"]==stocks["with_defs"] and batches["function_only"]==base
        assert batches["macros_first"]=={k:r for k,r in batches["both"].items() if k!=init}
    save(run/"postcheck.json",dict(inventory_unchanged=True,all_18_first_batches_exact=True))


if __name__=="__main__":
    mode=sys.argv[1]
    path=Path(sys.argv[2]).resolve()
    if mode=="serve":
        os.environ["ET_KERNEL_MANAGED_TRIAL"]=read(path/"query-config.json")["paired_input"]["trial"]
        query_search_tool.search=search
        query_search_tool.Kernel=SnapshotReader
        query_search_tool.serve(path)
    elif mode=="reader":
        reader(path,int(sys.argv[3]),sys.argv[4])
    elif mode=="run":
        experiment(path)
