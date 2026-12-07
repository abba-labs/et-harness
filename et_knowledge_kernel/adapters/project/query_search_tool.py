"""Read-only project query tool. The host supplies the allowed taxonomy nodes."""
from contextlib import ExitStack
import json
from pathlib import Path
import sys
from time import perf_counter

from project_plugin import load
from registered_search import RegisteredSearch
from run_codex import Kernel


def source_scope(node, current, catalog_configured):
    # current is the unfiltered first page. A full page does not establish a total.
    count = len(current["proposals"])
    decisions = len(current.get("source_answers", []))
    sources = []
    if count or decisions:
        sources.append("内核当前知识卡或来源裁决")
    if catalog_configured:
        sources.append("项目版本绑定的 SVD 寄存器字段定义及说明")
    scope = dict(node=node, sources=sources, current_cards_returned=count, current_page_limit=64,
                 source_decisions_returned=decisions)
    if "available_children" in current:
        scope["available_children"] = current["available_children"]
    if not count and not decisions and not current.get("available_children") and catalog_configured:
        scope["description"] = ("本节点只挂载了芯片 SVD 寄存器规格，检索对象是芯片设计定义。"
                                "当前没有独立的项目实测记录或工程文档来源。换关键词会在同一份字段定义中重新查找。")
    return scope


def search(config, kernel, node, query, out, origin, *, initial_limit=None, policy=None):
    if not isinstance(node,str) or not 1 <= len(node) <= 500 or not isinstance(query, str) or not 1 <= len(query.strip()) <= 500:
        raise ValueError("Select a listed node and supply a short search topic")
    started = perf_counter()
    cached = {}

    def request(op, **args):
        key = (op, tuple(sorted(args.items())))
        if key not in cached:
            cached[key] = kernel.ask(op, **args)
        return cached[key]

    store = RegisteredSearch(dict(config, svd_file=None), request)
    store.prefetch_policy = policy
    records = store.begin_nodes(query, [node])
    groups = getattr(store, "group_scopes", [])
    features = store.feature_scopes
    fields = store.registered_rows(query,store.material_nodes) if config.get("svd_catalog") and not groups and store.material_nodes else {}
    for key, row in fields.items():
        records[key] = {k: row[k] for k in ("node", "ref", "text", "properties", "property_sources", "update") if k in row}
    if groups:
        scope=dict(node=node,groups=groups,current_cards_returned=sum(g["current_cards_returned"] for g in groups),
                   sources=list(dict.fromkeys(row["ref"] for row in records.values())))
    elif features and not store.material_nodes:
        verified_scopes=[source_scope(f,request("current",node=f,limit=64),False) for f in features]
        scope=dict(node=node,features=features,current_cards_returned=sum(s["current_cards_returned"] for s in verified_scopes),
                   sources=list(dict.fromkeys(src for s in verified_scopes for src in s["sources"])))
    else:
        scope = source_scope(node,request("current",node=node,limit=64),bool(config.get("svd_catalog")))
        if features:
            scope["features"]=features
    if any(row.get("kind")=="source_property" for row in records.values()):
        scope["sources"].append("已登记整芯片 SVD 的外设实例属性")
    if initial_limit is not None:
        if origin == "agent" or type(initial_limit) is not int or not 1 <= initial_limit <= 64:
            raise ValueError("Invalid initial delivery limit")
        records = dict(list(records.items())[:initial_limit])
    result = dict(source_scope=scope,records=records)
    coverage = None
    if policy and policy.get("schema")==2:
        missing = store.candidate_keys - records.keys()
        current = request("current",node=node,limit=64)
        bounded = (list(config["peripherals"])==[node] and not groups and not features
                   and not config.get("svd_catalog") and not config.get("source","").startswith("svd:")
                   and not current.get("available_children") and not current.get("source_answers")
                   and len(current["proposals"])<64)
        ids = {c["proposal"]["id"] for c in current["proposals"]}
        complete = bounded and ids==set(records)==store.candidate_keys
        coverage = dict(has_more=True if missing else False if complete else None,
                        ip=config["peripherals"].get(node,""),chip=node.partition(".")[0],
                        missing_candidates=len(missing),prefetch=store.prefetch_receipt,known_names=store.known_targets,
                        target_features=policy.get("target_features") or 1)
        result["coverage"] = coverage
    event = dict(node=node, query=query, origin=origin, **result, ms=(perf_counter()-started)*1000)
    with (out/"search.jsonl").open("a", encoding="utf8") as log:
        log.write(json.dumps(event, ensure_ascii=False)+"\n")
    return result


def serve(out):
    cfg = load(out/"query-config.json")
    tool = dict(name="search", description="在一个项目节点查询正式知识和已登记的字段原文。query 可填主题、字段或关键词。",
                annotations=dict(readOnlyHint=True,destructiveHint=False,openWorldHint=False),
                inputSchema=dict(type="object", additionalProperties=False, required=["node","query"], properties={
                    "node":dict(type="string", description="项目 IP 或该 IP 下已绑定的功能编号。项目 IP："+", ".join(cfg["peripherals"])),
                    "query":dict(type="string")}))
    with ExitStack() as resources:
        kernel = None
        for line in sys.stdin.buffer:
            msg = json.loads(line)
            if "id" not in msg:
                continue
            reply = dict(jsonrpc="2.0", id=msg["id"])
            method = msg.get("method")
            if method == "initialize":
                reply["result"] = dict(protocolVersion=msg["params"]["protocolVersion"], capabilities={"tools":{}},
                                       serverInfo=dict(name="project_knowledge", version="1"))
            elif method == "tools/list":
                reply["result"] = dict(tools=[tool])
            elif method == "tools/call" and msg["params"]["name"] == "search":
                try:
                    if kernel is None:
                        kernel = Kernel([*cfg["kernel"],cfg["actor"]],out)
                        resources.callback(kernel.close)
                    rows = search(cfg,kernel,**msg["params"]["arguments"],out=out,origin="agent")
                    result = json.dumps(rows, ensure_ascii=False)
                    error = False
                except (KeyError, TypeError, ValueError, OSError, RuntimeError, TimeoutError) as exc:
                    result, error = str(exc), True
                reply["result"] = dict(content=[dict(type="text",text=result)],isError=error)
            elif method == "ping":
                reply["result"] = {}
            else:
                reply["error"] = dict(code=-32601, message="Method unavailable")
            print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    serve(Path(sys.argv[1]).resolve())
