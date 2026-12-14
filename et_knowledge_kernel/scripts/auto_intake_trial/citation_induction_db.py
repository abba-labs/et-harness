"""Isolated host runs. Supply the standard project test DB, or a private compatible runner."""
from contextlib import contextmanager, redirect_stdout
import io
import os
from pathlib import Path
import secrets
import subprocess
import sys
from types import SimpleNamespace
from time import perf_counter
from unittest.mock import patch

from citation_induction_trial import (EQ_FILES, EQ_TASK, MODEL, ROOT, OUT, SYS, EQ_QUESTION,
    SYS_QUESTION, check, config, read_json, save, sha, apply, resolver)
from manual_prose_replay import check_disk, pg_base, pg_sql, snapshot, replay, host, reader, events
import query_session


@contextmanager
def database(run, uid):
    if "ET_KERNEL_MANAGED_TRIAL" in os.environ:
        check_disk(run)
        def command(name, code, taxonomy):
            return [*pg_base(),"ET_KERNEL_DATABASE="+name,"ET_KERNEL_CODE_DIR="+code,
                    "ET_KERNEL_TIMING=1","bash","scripts/postgres-local.sh","run",
                    ".local/target/release/kernel-cli",taxonomy,"--postgres"]
        yield pg_sql, command
        return
    # Fallback for this machine when the default WSL distribution is unavailable.
    helper = OUT/"runtime/isolated.sh"
    check(helper.exists(), "Start through the disposable PostgreSQL test runner")
    base = ["wsl","-d","Ubuntu-22.04","-u","root","--exec","/bin/bash",helper.relative_to(ROOT).as_posix(),uid]
    def sql(statement):
        return subprocess.check_output([*base,"sql",statement],encoding="utf8").strip()
    def command(name, code, taxonomy):
        return [*base,"kernel",name,code,taxonomy,"--postgres"]
    with (run/"postgres.log").open("wb") as log:
        proc = subprocess.Popen([*base,"hold"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log)
        try:
            check(proc.stdout.readline().strip() == b"ready", "PostgreSQL did not start")
            folder = sql("SHOW data_directory")
            check(folder.endswith("/.local/r/"+uid+"/volume/cluster/data"), folder)
            save(run/"disk.json",dict(id=uid, version=sql("SHOW server_version"), data_directory=folder))
            yield sql, command
        finally:
            proc.communicate(b"stop\n")
            released = not (ROOT/".local/r"/uid).exists()
            save(run/"release.json",dict(id=uid, removed=released, returncode=proc.returncode))
            check(released and proc.returncode == 0, "Temporary volume release failed")


def trial_config(area, sql, command, node, sources, arm):
    name = node.split(".")[-1]+"_"+arm
    check(name.isidentifier(), name)
    sql("CREATE DATABASE "+name)
    taxonomy = area/"taxonomy.json"
    chip, ip = node.split(".")
    save(taxonomy,[dict(id=chip,label=chip.upper()),dict(id=node,parent=chip,label=ip.upper())])
    empty = area/"empty"
    empty.mkdir(exist_ok=True)
    cat = area/"code"
    cfg = dict(project=node,peripherals={node:ip.upper()},source="",workspace=str(empty),resources=[],
               kernel=command(name,cat.relative_to(ROOT).as_posix(),taxonomy.relative_to(ROOT).as_posix()),
               **sources)
    check(snapshot(cfg, area)["proposals"] == [], "Expected fresh trial")
    return cfg


def stock(cfg, area):
    cards = snapshot(cfg,area)["proposals"]
    return {row["source_ref"]:row["proposal"]["quote"] for row in cards}


def submit(area, cfg, author, programs, resources, arm):
    submission = read_json(author/"submission.json")
    path = area/(arm+".json")
    save(path,dict(cfg,resources=resources))
    def candidate(cfg, nodes, keys, reads, digests):
        aliases = resolver(cfg, nodes, submission["answer"], programs)
        return apply(cfg,nodes,keys,reads,digests,aliases)
    target = candidate if programs else host.function_evidence_refs
    with patch.object(host,"function_evidence_refs",target):
        info = replay(path,author,area/arm)
    original = read_json(author/"result.json")["file_reads"]
    result = read_json(area/arm/"result.json")
    check(original == result["file_reads"], "Read receipts changed")
    check(not result["warnings"], result["warnings"])
    calls = [r for r in events(area/arm,"kernel.jsonl") if r["request"]["op"]=="contribute"]
    current = stock(cfg,area)
    for request in (r["request"] for r in calls):
        check(current.get(request["source_ref"]) == request["fact"], "Lost text or version")
    return current, dict(post_ms=info["post_delivery_ms"], refs=sorted(current), writes=len(calls),
                         db_ms=round(sum(r["response"].get("timing",{}).get("db_us",0) for r in calls)/1000,3))


def answer(area, cfg, task, tag):
    out = area/tag
    path = area/(tag+".json")
    save(path,dict({k:v for k,v in cfg.items() if k!="code_catalog"},resources=[]))
    question = area/"question.txt"
    question.write_text(task, encoding="utf8")
    args = SimpleNamespace(config=path,task=question,output=out,actor="consumer",
                           query_session=secrets.token_hex(14),active_node=None,model=MODEL,
                           effort="medium",delivery_events=False)
    with patch.object(query_session,"ROOT",area), redirect_stdout(io.StringIO()):
        query_session.run_query(args)
    metrics = read_json(out/"metrics.json")
    check(metrics["model"]==MODEL and metrics["effort"]=="medium" and not metrics["tool_failures"],
          "Reader configuration or tool failure")
    check(not read_json(out/"context.json")["history"], "Reader has prior history")
    tools = [e["item"] for e in events(out,"host.jsonl") if e.get("type")=="item.completed"]
    check(not any(i["type"] in ("web_search","command_execution","file_change","collab_tool_call")
                  or (i["type"]=="mcp_tool_call" and i["server"]!="project_knowledge") for i in tools),
          "External information")
    result = read_json(out/"result.json")
    hits = {k:v["ref"] for e in events(out,"search.jsonl") for k,v in e["records"].items()}
    check(all(hits.get(k)==v for k,v in result["refs"].items()), "Unseen evidence")
    return dict(status=result["status"],answer=result["answer"],refs=list(result["refs"].values()),
                ms=metrics["total_ms"], search_ms=metrics["search_ms"], calls=metrics["tool_calls"])


def run_one(ip, mode):
    uid = secrets.token_hex(4)
    area = OUT/(ip+"-"+uid)
    area.mkdir()
    print("Trial", area.name, flush=True)
    frozen = read_json(OUT/"protocol.json")
    programs = read_json(OUT/"learning.json")["programs"]
    files = [Path(__file__).with_name(f) for f in ("citation_induction.py","citation_induction_trial.py")]
    for path in [*files,OUT/"learning.json",SYS/"submission.json",SYS/"host.jsonl",*EQ_FILES,
                 *[ROOT/"adapters/project"/p for p in ("run_codex.py","project_files.py","query_session.py","code_sources.py")]]:
        check(sha(path)==frozen["inputs"][path.name], "Changed after freeze: "+path.name)
    summary = dict(arms={},readers={},trial=area.name,model=MODEL,effort="medium")
    def record():
        save(area/"summary.json",summary)
    with database(area, uid) as (sql, command):
        if ip=="sysc":
            node, author, question = "et6801.sysc", SYS, SYS_QUESTION
            resources = list(read_json(author/"result.json")["file_reads"])
            sources = config(area,node,[(Path(f),"driver") for f in resources if f.endswith(".c")])
        else:
            node, author, question = "et6003.eqep", area/"A", EQ_QUESTION
            sources = config(area,node,list(zip(EQ_FILES,["driver","test"])))
            resources = list(map(str,EQ_FILES))
            cfg = trial_config(area,sql,command,node,sources,"author")
            save(area/"A.json",dict(cfg,resources=resources))
            # task_materials requires a named path to expose a file in the isolated host.
            # Preserve the previous attempt and seal the supplied paths before any dispatch.
            task = EQ_TASK+"\n"+"\n".join(p.as_posix() for p in EQ_FILES)
            save(area/"path-only-amendment.json",dict(original=frozen["author"],task=task,
                reason="Without paths the host attached no project_files tool.",
                reader_question=question, criteria=frozen["criteria"]["eqep"]))
            (area/"A.txt").write_text(task,encoding="utf8")
            tick = perf_counter()
            with redirect_stdout(io.StringIO()):
                status = reader(area,"A",author)
            check(status==0, "Author failed")
            response = read_json(author/"result.json")
            check(all(response["file_reads"].get(path) for path in resources), "Mandatory materials not read")
            phases = {e["phase"]:e["elapsed_ms"] for e in events(author,"phases.jsonl")}
            summary["author"] = dict(ms=round((perf_counter()-tick)*1000,2),
                                     post_ms=phases["finished"]-phases["agent_returned"],
                                     refs=sorted(stock(cfg,area)))
            record()
        if ip=="eqep":
            check((author/"user.txt").read_text(encoding="utf8").splitlines()==
                  [frozen["author"],*[p.as_posix() for p in EQ_FILES]], "Changed question")
        check(question == frozen["questions"][int(ip=="eqep")], "Changed reader question")
        configs, stocks = {}, {}
        for arm in frozen["conditions"]:
            cfg = trial_config(area,sql,command,node,sources,arm)
            carry = programs.get(arm,{})
            current, stats = submit(area,cfg,author,carry,resources,arm)
            configs[arm], stocks[arm] = cfg, current
            summary["arms"][arm] = stats
            record()
        check(all(stocks["learned"].get(k)==v for k,v in stocks["baseline"].items()),"Stock regression")
        check(stocks["learned"]==stocks["fixed_two"],"Unexpected difference with equivalent fixed templates")
        if ip=="eqep":
            check(sorted(stocks["baseline"])==summary["author"]["refs"],"Different replay")
        duplicate, extra = submit(area,configs["learned"],author,programs["learned"],resources,"duplicate")
        check(duplicate==stocks["learned"],"Duplicate changed stock")
        summary["duplicate"] = extra
        summary["changed"] = stocks["learned"] != stocks["baseline"]
        record()
        print("Stocks:", {k:len(v) for k,v in stocks.items()},flush=True)
        if mode=="stock":
            return
        for i in range(frozen["readers"]):
            for arm in (["baseline","learned"] if i==0 else ["learned","baseline"]):
                tag = f"B-{arm}-{i+1}"
                summary["readers"][tag] = answer(area,configs[arm],question,tag)
                check(stock(configs[arm],area)==stocks[arm],"Reader changed inventory")
                record()
                print(tag,summary["readers"][tag]["status"],flush=True)


if __name__ == "__main__":
    check(sys.argv[1] in ("sysc","eqep"),"Unknown case")
    run_one(sys.argv[1],sys.argv[2] if len(sys.argv)>2 else "complete")
