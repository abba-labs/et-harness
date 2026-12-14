"""Run one user task through project hooks and a real Codex host."""
import argparse
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
import sys

from project_plugin import ProjectPlugin, context, load, material_preview
from project_files import task_materials, required_materials, audit_reads, file_evidence_refs, answer_svd_citations, answer_file_citations, pdf_field_quotes
from field_evidence import field_evidence, handoff_cited_fields, handoff_selected_bound_fields
from feature_draft import classify_delivery
from code_sources import cited_code, cited_call_sites, function_evidence_refs
from manual_handoff import handoff_manual, manual_context_citations
from fact_answer import direct_base_lookup, source_answer
from coverage_answer import render_test_evidence
from intake_scope import declaration_lookup, definition_choices, split_fact_marks, unused_bound_field

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = {"type":"object", "additionalProperties":False, "required":["answer","evidence"],
          "properties":{"answer":{"type":"string"},"evidence":{"type":"array","items":{"type":"string"}}}}


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2)+"\n", encoding="utf8")


def contribution_scope(cfg, plugin):
    nodes = [node for node, ip in cfg["peripherals"].items() if ip in plugin.routed_peripherals]
    if plugin.routed_peripherals or plugin.group_scopes:
        return nodes, False
    # A task can describe a function without naming its IP. In that case the
    # verified citation itself must resolve to just one registered source.
    return list(cfg["peripherals"]), True


class Kernel:
    def __init__(self, command, folder):
        self.folder = folder
        self.p = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, encoding="utf8")
        self.lines = queue.Queue()
        def drain():
            for line in self.p.stdout:
                self.lines.put(line)
            self.lines.put("")
        self.reader = threading.Thread(target=drain,daemon=True)
        self.reader.start()

    def ask(self, op, **kwargs):
        req = dict(op=op, **kwargs)
        start = time.monotonic()
        self.p.stdin.write(json.dumps(req, ensure_ascii=False)+"\n")
        self.p.stdin.flush()
        try:
            raw = self.lines.get(timeout=30)
        except queue.Empty:
            self.p.kill()
            raise TimeoutError("kernel request timed out: "+op)
        if not raw:
            raise RuntimeError("kernel process closed on "+op)
        reply = json.loads(raw)
        with (self.folder/"kernel.jsonl").open("a",encoding="utf8") as f:
            f.write(json.dumps(dict(request=req, response=reply, ms=(time.monotonic()-start)*1000),
                               ensure_ascii=False)+"\n")
        if not reply.get("ok"):
            raise ValueError(reply.get("error"))
        return reply["result"]

    def close(self):
        try:
            self.p.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()


def run(args, *, feature_draft=None):
    if getattr(args, "query_session", None):
        from query_session import run_query
        return run_query(args)
    cfg = load(args.config)
    base = args.config.resolve().parent
    for name in ("workspace","svd_file","svd_catalog","code_catalog","manual_catalog"):
        if cfg.get(name):
            cfg[name] = str((base/cfg[name]).resolve())
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    task = args.task.read_text(encoding="utf-8-sig").strip()
    (out/"user.txt").write_text(task,encoding="utf8")
    save(out/"model.json",dict(model=args.model,effort=args.effort,actor=args.actor))
    start = time.monotonic()
    def mark(phase):
        with (out/"phases.jsonl").open("a",encoding="utf8") as f:
            f.write(json.dumps(dict(phase=phase,elapsed_ms=(time.monotonic()-start)*1000))+"\n")

    kernel = None
    plugin = None
    try:
        mark("begin")
        warnings = []
        entries = {}
        source_nodes, source_only = [], False
        try:
            kernel = Kernel([*cfg["kernel"],args.actor],out)
            plugin = ProjectPlugin(cfg,kernel.ask)
            entries = plugin.begin(task)
            source_nodes, source_only = contribution_scope(cfg, plugin)
        except (ValueError, RuntimeError, OSError, KeyError) as exc:
            warnings.append(str(exc))
        save(out/"entries.json",entries)
        files, directories = task_materials(task,cfg["workspace"],cfg.get("resources",[]))
        required, required_dirs = required_materials(task,cfg["workspace"],cfg.get("resources",[]))
        instructions = context(cfg,material_preview(cfg,entries,task,required))
        unresolved = [path for path,members in directories.items() if not members and path in required_dirs]
        if directories:
            save(out/"directory-scopes.json",directories)
        options = []
        allowed = []
        if files:
            workspace = Path(cfg["workspace"])
            resources = {(workspace/item).resolve() for item in cfg.get("resources",[])}
            allowed = [f for f in files if Path(f).is_relative_to(workspace) or Path(f) in resources]
            save(out/"named-files.json",files)
        fact_trial = bool(plugin and allowed and os.environ.get("ET_PROJECT_TRIAL_FACT_MARKS") == "1")
        if files and allowed:
            reader = Path(__file__).with_name("project_files.py").resolve()
            svd_context=[]
            if plugin and any(Path(path).suffix.lower()==".svd" for path in allowed):
                settings = [cfg.get("source",""),list(plugin.routed_peripherals)]
                if fact_trial and cfg.get("svd_bindings") and cfg.get("svd_catalog"):
                    settings.append({k: cfg[k] for k in ("source","svd_catalog","svd_bindings")})
                svd_context=["--svd-context",json.dumps(settings)]
            options = ["-c","mcp_servers.project_files.command="+json.dumps(sys.executable),
                       "-c","mcp_servers.project_files.args="+json.dumps(["-B",str(reader),*svd_context,*allowed],ensure_ascii=False)]
            instructions += "\n项目宿主提供 project_files.read_lines，可按文件路径读取原文、搜索并取得行号。"
        if required:
            instructions += "\n本任务明确要求核对的资料："+json.dumps(sorted(required),ensure_ascii=False)
        if fact_trial:
            instructions += ("\n如果答复既有可复用的功能结论，又引用了仅供对照、定位或说明测试范围的材料，"
                             "在 evidence 里给要独立保留的功能依据加 fact: 前缀，沿用原条目标识或文件页行。"
                             "其余依据照常列出。无需重写结论。")
        (out/"project-context.txt").write_text(instructions,encoding="utf8")
        save(out/"schema.json",SCHEMA)
        command = ["codex","exec","--ephemeral","--skip-git-repo-check","-s",args.sandbox,
                   "-C",cfg["workspace"],"-m",args.model,"-c","model_reasoning_effort="+json.dumps(args.effort),
                   "-c","developer_instructions="+json.dumps(instructions,ensure_ascii=False),
                   *options,"--output-schema",str(out/"schema.json"),"--json","-o",str(out/"submission.json"),"-"]
        mark("dispatch")
        with (out/"host.jsonl").open("wb") as events, (out/"host.stderr").open("wb") as err:
            subprocess.run(command, input=task.encode("utf8"), stdout=events, stderr=err,
                           check=True, timeout=360)
        response = load(out/"submission.json")
        mark("agent_returned")
        if (not isinstance(response.get("answer"),str) or not isinstance(response.get("evidence"),list)
                or not all(isinstance(k,str) for k in response["evidence"])):
            raise ValueError("invalid host response")
        pdf_lines = {} if cfg.get("manual_catalog") and cfg.get("manual_pins") else None
        with (out/"host.jsonl").open(encoding="utf8") as stream:
            reads = audit_reads(files,(json.loads(line) for line in stream if line.strip()),pdf_lines)
        retry_files = [f for f in allowed if f in required and not reads[f] and Path(f).is_file()]
        retry_ms = 0
        if retry_files:
            retry_started = time.monotonic()
            retry_task = (task+"\n\n用户要求核对的下列资料还没有阅读回执。请补读这些文件中与问题有关的原文，"
                          "结合已有发现给出完整答复和出处；取不到时说明影响。\n"+
                          "\n".join(retry_files)+"\n首轮草稿和出处（供核对）：\n"+
                          json.dumps(response,ensure_ascii=False))
            retry_cmd=list(command)
            retry_cmd[retry_cmd.index("-o")+1]=str(out/"retry-submission.json")
            with (out/"retry-host.jsonl").open("wb") as log,(out/"retry-host.stderr").open("wb") as err:
                try:
                    subprocess.run(retry_cmd,input=retry_task.encode("utf8"),stdout=log,stderr=err,timeout=360,check=True)
                    revised=load(out/"retry-submission.json")
                    if not isinstance(revised.get("answer"),str) or not isinstance(revised.get("evidence"),list) or not all(
                            isinstance(key,str) for key in revised["evidence"]):
                        raise ValueError("invalid follow-up delivery")
                    with (out/"retry-host.jsonl").open(encoding="utf8") as stream:
                        additional=audit_reads(files,(json.loads(line) for line in stream if line.strip()),pdf_lines)
                    for f in files:
                        reads[f].extend(additional[f])
                    response=revised
                except (ValueError,OSError,subprocess.SubprocessError) as exc:
                    warnings.append("Required material follow-up failed: "+str(exc))
            retry_ms=round((time.monotonic()-retry_started)*1000,2)
        results = []
        digests = {}
        source_refs = []
        marked = None
        if fact_trial:
            response["evidence"], marked = split_fact_marks(response["evidence"])
        marked_refs = []
        answer = response["answer"]
        names_only = declaration_lookup(task)
        references_only = []
        selected = []
        read_objects={}
        if plugin and not names_only:
            from svd_read_objects import selected_source_objects
            try:
                unresolved_keys=[k for k in response["evidence"] if k not in entries and (marked is None or k in marked)]
                read_objects={r["key"]:r for r in selected_source_objects(cfg,plugin,reads,unresolved_keys)}
            except (OSError, ValueError, RuntimeError) as exc:
                warnings.append(str(exc))
        evidence_keys = dict.fromkeys(response["evidence"])
        new_evidence = [key for key in evidence_keys if key not in entries and
                        key not in read_objects and not (plugin and key in plugin.conflict_members)]
        file_refs = file_evidence_refs(new_evidence, reads, digests)
        if plugin and kernel:
            try:
                file_refs.update(function_evidence_refs(cfg,source_nodes,new_evidence,reads,digests))
            except (OSError,ValueError) as exc:
                warnings.append(str(exc))
        for key in evidence_keys:
            if key in read_objects:
                results.append(read_objects[key])
                continue
            if key not in entries and not (plugin and key in plugin.conflict_members):
                if key not in file_refs:
                    results.append(dict(key=key,status="unknown_citation"))
                for ref in file_refs.get(key, ()):
                    results.append(dict(key=key,status="source_citation",**ref))
                    if marked is not None and key in marked and ref not in marked_refs:
                        marked_refs.append(ref)
                    if ref not in source_refs:
                        source_refs.append(ref)
                continue
            selected.append(key)
        evidence_refs = source_refs.copy()
        if any(Path(f).suffix.lower()==".svd" for f in reads):
            for ref in answer_svd_citations(response["answer"],reads,digests):
                if not any(r["path"] == ref["path"] and r["sha256"] == ref["sha256"]
                           and r["start"] <= ref["start"] <= ref["end"] <= r["end"] for r in evidence_refs):
                    evidence_refs.append(ref)
        attributions = field_evidence(cfg, plugin.routed_peripherals if plugin else (), evidence_refs)
        for key in selected:
            try:
                entry = entries.get(key,{})
                if (((names_only or (marked is not None and key not in marked)) and entry.get("kind") == "local")
                        or unused_bound_field(key,entry,answer,attributions)):
                    references_only.append(entries[key]["ref"])
                    results.append(dict(key=key, status="reference_only", ref=entries[key]["ref"]))
                    continue
                results.extend(plugin.finish(entries,[key]))
            except (ValueError, RuntimeError, OSError) as exc:
                results.append(dict(key=key,status="error",error=str(exc)))
        manual_timing = None
        if plugin and kernel and cfg.get("manual_catalog") and cfg.get("manual_pins"):
            started_manual = time.monotonic()
            for ref in answer_file_citations(answer, reads, digests, ".pdf", desktop_paths=True):
                if ref not in source_refs:
                    source_refs.append(ref)
            manual_refs = [r for r in source_refs if "page" in r and "start" in r]
            if manual_refs and not names_only:
                citation_ms = (time.monotonic() - started_manual) * 1000
                added, manual_timing = handoff_manual(cfg, source_nodes, manual_refs, kernel.ask, answer, pdf_lines,
                                                     selected_refs=marked_refs if marked is not None else None)
                results.extend(added)
                manual_timing["citation_ms"] = round(citation_ms, 3)
                manual_timing["host_extra_ms"] = round((time.monotonic() - started_manual) * 1000, 3)
        if not files and results and all(row["status"]=="registered_source" for row in results):
            # These items are already typed peripheral attributes. In a direct
            # lookup the prose need not reproduce any numeric value.
            keys=[row["key"] for row in results]
            _,properties=source_answer("answered",answer,keys,entries,task)
            instances=[key.split("/",1)[0] for key in keys]
            chips={entries[key]["node"].split(".",1)[0] for key in keys}
            if len(chips)==1 and direct_base_lookup(task,next(iter(chips)),instances):
                answer=properties
            else:
                answer+="\n\n登记版本的外设属性\n"+properties
        links = []
        for ref in source_refs:
            path = Path(ref["path"])
            if "page" in ref:
                page = ref["page"]
                lines = f"，页内行 {ref['start']}–{ref['end']}" if "start" in ref else ""
                links.append(f"[{path.name} 第 {page} 页{lines}](<{path.as_posix()}#page={page}>)")
                continue
            target = f"{path.as_posix()}:{ref['start']}"
            span = str(ref["start"]) if ref["start"]==ref["end"] else f"{ref['start']}–{ref['end']}"
            if not (ref["start"]==ref["end"] and target+")" in answer.replace("\\","/")):
                links.append(f"[{path.name} 第 {span} 行](<{target}>)")
        if links:
            answer += "\n\n已核对出处　" + "、".join(links)
        pdf_quotes = pdf_field_quotes(entries,response["evidence"],reads)
        if pdf_quotes:
            answer += "\n\n手册中可逐字核对的字段说明\n" + "\n".join(
                f"- `{r['key']}`　{r['quote']}　[{Path(r['path']).name} 第 {r['page']} 页]"
                f"(<{Path(r['path']).as_posix()}#page={r['page']}>)" for r in pdf_quotes)
        if plugin and kernel and cfg.get("code_pins"):
            code_refs=list(source_refs)
            for suffix in (".c",".h"):
                for r in answer_file_citations(response["answer"],reads,digests,suffix,desktop_paths=True):
                    if r not in code_refs:
                        code_refs.append(r)
            code_candidates = cited_code(cfg,source_nodes,response["answer"],code_refs,source_only=source_only)
            wanted = definition_choices(code_candidates,response["answer"],names_only) if names_only else None
            if marked is not None and not names_only:
                wanted = {ref for ref,_ in cited_code(cfg,source_nodes,response["answer"],marked_refs,source_only=source_only)}
            for locator,quote in code_candidates:
                if wanted is not None and locator not in wanted:
                    references_only.append(locator)
                    results.append(dict(key=locator, status="reference_only", ref=locator))
                    continue
                try:
                    sites=cited_call_sites(cfg,locator,code_candidates,code_refs) if wanted and names_only=="function" else []
                    try:
                        receipt=kernel.ask("contribute",source_ref=locator,fact=quote,**({"call_sites":sites} if sites else {}))
                    except ValueError as exc:
                        detail=exc.args[0] if exc.args else None
                        if not sites or not isinstance(detail,dict) or detail.get("code") not in (
                                "invalid_call_site","unregistered_code_version"):
                            raise
                        # A caller may have changed or become ambiguous after the read.
                        # The kernel still verifies the primary from scratch on this retry.
                        warnings.append("源码调用位置未通过当前版本核对："+str(detail))
                        receipt=kernel.ask("contribute",source_ref=locator,fact=quote)
                    results.append(dict(key=locator,status=receipt["status"],receipt=receipt))
                except (ValueError,RuntimeError,OSError) as exc:
                    results.append(dict(key=locator,status="error",error=str(exc)))
        known_sources = [row for row in results if row["status"] in ("reused","registered_source")]
        if not files and known_sources:
            grounded = render_test_evidence(task,entries,
                [r["key"] for r in results if r["status"] in ("reused","registered_source","conflict")],response["answer"])
            if grounded:
                answer, extra_keys = grounded
                if extra_keys:
                    answer += "\n\n宿主同时核对的同版用例\n" + "\n".join(
                        f"- `{entries[k]['code_span']['symbol']}`　`{entries[k]['ref']}`" for k in extra_keys)
        if known_sources:
            answer += "\n\n本次引用的知识库记录\n" + "\n".join(
                f"- `{row['key']}`　`{row['ref']}`" for row in known_sources
            )
            for row in known_sources:
                manual = entries[row["key"]].get("manual", {})
                if manual.get("example_context"):
                    answer += f"\n- 《{manual['title']}》　" + manual_context_citations(manual["example_context"])
            sites = [site for row in known_sources for site in entries[row["key"]].get("call_sites",[])]
            if sites:
                answer += "\n\n同版本的源码调用位置\n" + "\n".join(
                    f"- `{s['file']}:{s['line']}`　`{s['symbol']}`　`{s['source_ref']}`" for s in sites)
        disputed = [row for row in results if row["status"]=="conflict" and row.get("ref")]
        if disputed:
            answer += "\n\n本次引用的同级冲突记录\n" + "\n".join(
                f"- `{row['key']}`　`{row['ref']}`" for row in disputed
            )
        if plugin and kernel and not names_only:
            results.extend(handoff_cited_fields(cfg,plugin,marked_refs if marked is not None else evidence_refs,
                                                response["answer"],results))
        if plugin and kernel and not names_only:
            handoff_selected_bound_fields(cfg, plugin, attributions, results, marked=marked, marked_refs=marked_refs, reads=reads)
        classification = {}
        if plugin and kernel and cfg.get("field_sources"):
            from field_findings import handoff
            field_results=handoff(cfg,reads,task,Kernel,out)
            results.extend(field_results)
            for record in field_results:
                ruling=record.get("ruling") or {}
                if ruling.get("status")=="adopted":
                    answer+="\n\n本次交接后知识库采纳的结论　"+ruling["choices"][0]["value"]+"　"+record["source_ref"]
                elif ruling.get("status")=="conflict":
                    answer+="\n\n本次交接后，两份最高等级的依据仍有冲突，目前没有采纳唯一结论。"
        if feature_draft is not None:
            try:
                classification["feature_classification"] = (classify_delivery(plugin,feature_draft,results,entries)
                    if plugin and kernel else dict(status="pending", reason="kernel_unavailable"))
            except (ValueError, OSError, RuntimeError) as exc:
                classification["feature_classification"] = dict(status="pending", reason="classification_error",detail=str(exc))
        identified = {row["field"] for row in attributions if row["status"]=="identified"}
        for handoff in results:
            if handoff["status"]=="unknown_citation" and handoff["key"] in identified:
                handoff.update(reason="not_in_initial_entries", identified_from_citation=True)
        notes = []
        for row in attributions:
            location = row.get("origin",row["citation"])
            label = f"{Path(location['path']).name} 第 {location['start']} 行"
            if row["status"] == "identified":
                detail = ("与登记字段原句一致" if row["wording"]=="identical" else "与登记原句不同，引用来自此 IP 文档")
                notes.append(f"{row['field']}（{label}，{detail}）")
            elif row["status"] in ("ambiguous","layout_conflict"):
                reason = "实例或字段不唯一" if row["status"]=="ambiguous" else "寄存器或字段布局不一致"
                notes.append(f"{label}（{reason}）")
        if notes:
            answer += "\n\n字段出处核对\n" + "\n".join("- "+note for note in dict.fromkeys(notes))
        missing = [f for f,ranges in reads.items() if f in required and not ranges]
        if missing:
            warnings.append("Named file reads unverified: " + ", ".join(missing))
            answer += "\n\n下列必读资料缺少阅读回执，依赖这些资料的结论仍待核对："+"、".join(missing)
        if unresolved:
            warnings.append("No project files resolved for named directory: " + ", ".join(unresolved))
            answer += "\n\n以下指定目录未能定位到项目资料：" + "、".join(unresolved)
        if missing or unresolved:
            read_status = "partial" if any(reads.values()) else "unverified"
        else:
            read_status = "verified" if required else ("optional" if files else "not_tracked")
        save(out/"result.json",dict(answer=answer,handoff=results,warnings=warnings,
            named_file_status=read_status,file_reads=reads,source_citations=source_refs,directory_scopes=directories,
            required_files=sorted(required),optional_files=sorted(set(files)-required),missing_required=missing,
            retry_files=retry_files,retry_ms=retry_ms,field_evidence=attributions,pdf_field_quotes=pdf_quotes,
            manual_contribution=manual_timing,
            intake_scope=dict(declaration_lookup=names_only,references_only=references_only,
                               fact_mark_trial=fact_trial, marked=sorted(marked or ())),**classification))
        mark("finished")
        print(answer)
        print(f"Evidence: {out}")
        return 3 if missing or unresolved else 0
    finally:
        if kernel is not None:
            kernel.close()


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("config",type=Path)
    p.add_argument("task",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("--actor",required=True)
    p.add_argument("--feature-draft",type=Path,help="Host-side classification proposal from the directory revision already consulted")
    p.add_argument("--model",required=True)
    p.add_argument("--effort",default="medium")
    p.add_argument("--query-session", help="Project knowledge Q&A session. Reuse the ID for follow-ups.")
    p.add_argument("--delivery-events",action="store_true",help="Stream verified previews and save receipts as JSON lines for a query session.")
    p.add_argument("--active-node", help="Optional current project selection for a knowledge query.")
    p.add_argument("--sandbox",choices=("read-only","workspace-write"),default="read-only")
    args = p.parse_args()
    if args.delivery_events and not args.query_session:
        p.error("--delivery-events requires --query-session")
    if args.query_session and args.feature_draft:
        p.error("--feature-draft belongs to a contribution task")
    sys.exit(run(args,feature_draft=load(args.feature_draft) if args.feature_draft else None))
