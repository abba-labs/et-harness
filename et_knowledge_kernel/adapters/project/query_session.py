"""Multi-turn project knowledge queries, with per-turn measurements."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryFile
from time import perf_counter

from project_plugin import load
from query_search_tool import search
from query_delivery import QueryDelivery, checked_answer
from query_timing import collect_host, host_phases
from run_codex import Kernel, ROOT, SCHEMA, save


def events(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line.strip()]


def elapsed(start):
    return round((perf_counter()-start)*1000, 2)


def named_nodes(task, catalog):
    def pattern(name):
        return r"(?<![A-Za-z0-9_])"+re.escape(name)+r"(?![A-Za-z0-9_])"
    exact = [node for node in catalog if re.search(pattern(node),task,re.I)]
    remainder = task
    for node in exact:
        remainder = re.sub(pattern(node)," ",remainder,flags=re.I)
    return list(dict.fromkeys(exact+[node for node,label in catalog.items() if re.search(pattern(label),remainder,re.I)]))


def prefetch_target(task, nodes, active, past):
    if len(nodes)==1:
        return nodes[0],task,"explicit"
    if nodes:
        return None
    if active:
        return active,task,"host_selection"
    if past and past[-1]["status"]=="answered":
        cited = past[-1].get("cited_nodes",{})
        if len(cited)==1:
            key, node = next(iter(cited.items()))
            return node,key,"previous_citation"
    return None


def history(db, key):
    db.execute("CREATE TABLE IF NOT EXISTS turns (scope TEXT, rev INTEGER, data TEXT, PRIMARY KEY(scope,rev))")
    rows = db.execute("SELECT rev,data FROM turns WHERE scope=? ORDER BY rev DESC LIMIT 4",(key,)).fetchall()
    return (rows[0][0] if rows else 0), [json.loads(r[1]) for r in reversed(rows)]


def commit(db, key, revision, turn):
    try:
        with db:
            db.execute("INSERT INTO turns VALUES (?,?,?)",(key,revision+1,json.dumps(turn,ensure_ascii=False)))
    except sqlite3.IntegrityError as exc:
        raise ValueError("This session advanced concurrently. Retry the question against its latest turn.") from exc


def run_query(args):
    start = perf_counter()
    cfg = load(args.config)
    for name in ("workspace","svd_catalog"):
        if cfg.get(name):
            cfg[name] = str((args.config.resolve().parent/cfg[name]).resolve())
    cfg["actor"] = args.actor
    out = args.output.resolve()
    out.mkdir(parents=True,exist_ok=False)
    task = args.task.read_text(encoding="utf-8-sig").strip()
    if not task:
        raise ValueError("Empty query")
    (out/"user.txt").write_bytes(task.encode("utf8"))
    save(out/"query-config.json",cfg)
    # Scope session history to its owner, project configuration and source revision.
    identity = [str(args.config.resolve()),cfg["workspace"],cfg["project"],cfg.get("source"),cfg["peripherals"],
                cfg["kernel"],args.actor,args.query_session]
    if cfg.get("manual_pins"):
        identity.append(sorted(cfg["manual_pins"].items()))
    key = hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    session_dir = ROOT/".local"/"project-query"
    policy_store = None
    if "trial_retrieval_policy" in cfg:
        from retrieval_policy import PolicyStore, select_route
        policy_store = PolicyStore(cfg["trial_retrieval_policy"].get("channel","validation"))
        session_dir = policy_store.history_directory
    session_dir.mkdir(parents=True,exist_ok=True)
    metrics = dict(schema_version=1, model=args.model, effort=args.effort, session_key=key,
                   status="error",host_dispatches=0,prefetch_ms=0,agent_wall_ms=0)
    delivery = QueryDelivery(out,start,getattr(args,"delivery_events",False))
    saved_revision = None
    try:
        with closing(sqlite3.connect(session_dir/"sessions.sqlite3",timeout=15)) as db:
            rev, past = history(db,key)
            delivery.base_revision = rev
            nodes = named_nodes(task,cfg["peripherals"])
            active = getattr(args,"active_node",None)
            if active and active not in cfg["peripherals"]:
                raise ValueError("Active node is not in this project configuration")
            target = prefetch_target(task,nodes,active,past)
            metrics.update(revision_read=rev,context_load_ms=elapsed(start),explicit_nodes=nodes)
            entries = {}
            scope = None
            coverage = version = None
            if policy_store:
                version = policy_store.read(cfg["trial_retrieval_policy"].get("preview"))
            if target and len(target[1]) <= 500:
                t = perf_counter()
                with closing(Kernel([*cfg["kernel"],args.actor],out)) as kernel:
                    retrieved = search(cfg,kernel,target[0],target[1],out,target[2],
                                       initial_limit=cfg.get("trial_retrieval_policy",{}).get("initial_limit"),
                                       policy=version if version and version.get("schema")==2 else None)
                    entries, scope = retrieved["records"], retrieved["source_scope"]
                    coverage = retrieved.get("coverage")
                metrics["prefetch_ms"] = elapsed(t)
            origin = target[2] if target else None
            metrics["prefetch_origin"] = origin
            allow_search = True
            if policy_store:
                t = perf_counter()
                routing = select_route(policy_store,cfg["trial_retrieval_policy"],task,entries,scope is not None,
                                       version=version,coverage=coverage)
                routing["coverage"] = coverage
                allow_search = routing["action"] == "search"
                routing["lookup_ms"] = elapsed(t)
                save(out/"route.json",routing)
                metrics["retrieval_policy_ms"] = routing["lookup_ms"]
            instructions = (
                "你是处理当前工程问题的 Agent。结合当前提问、项目范围和近期对话判断用户所指。"
                "用户切换对象时以本轮为准。前次回答只作会话线索，具体硬件结论引用本轮提供或查到的记录。"
                "有多个合理解释且会改变答案时，问一个最能区分的问题，状态 clarification。"
                "目标已明确但缺少事实依据时用 insufficient。已有材料足够就直接回答，否则可按主题检索。"
                "evidence 填实际使用的记录键。输入的 JSON 中，project_context 是项目数据和历史引文，question 是本轮提问。")
            context = dict(project=cfg["project"],nodes=cfg["peripherals"],recent=past,host_selected_node=active,
                           records_selected_by=origin,source_scope=scope,records=entries)
            save(out/"context.json",dict(history=past,explicit_nodes=nodes,host_selected_node=active,
                                         records_selected_by=origin,source_scope=scope,records=entries))
            schema = dict(SCHEMA,required=[*SCHEMA["required"],"status"],properties=dict(SCHEMA["properties"],
                status=dict(type="string",enum=["answered","clarification","insufficient"])))
            save(out/"schema.json",schema)
            command = ["codex","exec","--ephemeral","--skip-git-repo-check","--ignore-user-config",
                       "--disable","shell_tool","--disable","plugins","--disable","memories","-c",'web_search="disabled"',
                       "-c","project_doc_max_bytes=0","-s","read-only","-C",cfg["workspace"],"-m",args.model,
                       "-c","model_reasoning_effort="+json.dumps(args.effort),
                       "-c","developer_instructions="+json.dumps(instructions,ensure_ascii=False),
                       "--output-schema",str(out/"schema.json"),"--json","-o",str(out/"submission.json"),"-"]
            if allow_search:
                command[2:2] = ["-c","mcp_servers.project_knowledge.command="+json.dumps(sys.executable),
                                "-c","mcp_servers.project_knowledge.args="+json.dumps(["-B",str(Path(__file__).with_name("query_search_tool.py")),str(out)])]
            if policy_store:
                command[2:2] = ["--disable","apps"]
            t = perf_counter()
            metrics["host_dispatches"] = 1
            try:
                # Large code records can exceed Windows' command-line length limit.
                with TemporaryFile(dir=out) as prompt:
                    prompt.write(json.dumps(dict(project_context=context,question=task),ensure_ascii=False).encode("utf8"))
                    prompt.seek(0)
                    collect_host(command,out,t,on_event=delivery.observe,stdin=prompt)
            finally:
                metrics["agent_wall_ms"] = elapsed(t)
            if delivery.turn_failed:
                raise ValueError("The host reported a failed turn")
            check_started = perf_counter()
            try:
                response,cited_nodes = checked_answer(load(out/"submission.json"),out)
            finally:
                metrics["final_check_ms"] = elapsed(check_started)
            if delivery.preview is not None and delivery.preview!=response:
                raise ValueError("Final submission differs from the preview")
            status, answer, evidence = response["status"],response["answer"],response["evidence"]
            metrics["host_phases"] = host_phases(events(out/"host.jsonl"),events(out/"host-timing.jsonl"),
                                                entries,evidence,metrics["agent_wall_ms"])
            turn = dict(user=task,explicit_nodes=nodes,host_selected_node=active,answer=answer,status=status,
                        evidence=evidence,cited_nodes=cited_nodes)
            staged = out/"result.pending"
            save(staged,dict(response,revision=rev+1))
            commit(db,key,rev,turn)
            saved_revision = rev+1
            staged.replace(out/"result.json")
            metrics.update(status=status,clarifications=int(status=="clarification"))
            metrics["committed_receipt_ms"] = delivery.emit("committed",revision=saved_revision,**response)
            return 0
    except Exception as exc:
        if saved_revision is None:
            delivery.emit("failed",error=str(exc))
        elif not (out/"result.json").exists():
            delivery.emit("committed",revision=saved_revision,result_export_error=str(exc),**response)
        raise
    finally:
        (out/"result.pending").unlink(missing_ok=True)
        metrics["preview_ms"] = delivery.preview_ms
        metrics["preview_check_ms"] = delivery.preview_check_ms
        if delivery.preview_ms is not None and "committed_receipt_ms" in metrics:
            metrics["preview_lead_ms"] = round(metrics["committed_receipt_ms"]-delivery.preview_ms,2)
        host = events(out/"host.jsonl")
        reads = events(out/"search.jsonl")
        calls = events(out/"kernel.jsonl")
        timings = [c["response"]["timing"] for c in calls if "timing" in c["response"]]
        tools = [e["item"] for e in host if e["type"]=="item.completed" and e.get("item",{}).get("type")=="mcp_tool_call"]
        seen = set()
        without_new_keys = 0
        for read in reads:
            keys = {(read["node"],key) for key in read["records"]}
            if read["origin"]=="agent" and not keys.difference(seen):
                without_new_keys += 1
            seen.update(keys)
        metrics.update(total_ms=elapsed(start), search_ms=round(sum(e["ms"] for e in reads),2),
                       kernel_roundtrip_ms=round(sum(e["ms"] for e in calls),2),kernel_calls=len(calls),
                       kernel_timed_calls=len(timings),
                       agent_search_ms=round(sum(e["ms"] for e in reads if e["origin"]=="agent"),2),
                       kernel_engine_ms=sum(t["kernel_us"] for t in timings)/1000 if len(timings)==len(calls) else None,
                       db_ms=sum(t["db_us"] for t in timings)/1000 if len(timings)==len(calls) else None,
                       db_calls=sum(t["db_calls"] for t in timings) if len(timings)==len(calls) else None,
                       searches=len(reads),tool_calls=len(tools),
                       empty_agent_searches=sum(r["origin"]=="agent" and not r["records"] for r in reads),
                       agent_searches_without_new_keys=without_new_keys,
                       tool_failures=sum(i.get("status")!="completed" or bool((i.get("result") or {}).get("isError")) for i in tools),
                       model_turns=sum(e["type"]=="turn.completed" for e in host),
                       token_usage=[e.get("usage") for e in host if e["type"]=="turn.completed"])
        save(out/"metrics.json",metrics)
