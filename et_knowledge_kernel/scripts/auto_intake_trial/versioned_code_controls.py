"""Exercise version changes, evidence integrity, deduplication and recovery on real WDG sources."""
from contextlib import closing
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from phase2_sources import CASES, materials
from run import ROOT, Kernel, digest, load, save
from code_sources import register
from project_files import pdf_field_quotes


def run(root):
    out = root/("version-controls-"+uuid4().hex[:8])
    out.mkdir()
    source = root/"wdg/approved"
    cfg = load(source/"A.json")
    material = load(source/"after-A.json")["proposals"]
    original = next(c for c in material if c.get("verification",{}).get("symbol")=="WDG_enableWatchdogInHalt")
    ref, fact = original["source_ref"],original["proposal"]["quote"]
    node = original["proposal"]["node"]
    sources = [dict(node=node,kind=kind,name=p.name,sha256=digest(p),path=str(p))
               for kind,p in zip(("driver","test"),materials(CASES["wdg"])[2:])]
    catalog = out/"registry"
    register(catalog,sources)
    pg = load(root/"pg.json")
    db = "code_"+uuid4().hex[:12]
    command = [("ET_KERNEL_DATABASE="+db if s.startswith("ET_KERNEL_DATABASE=") else
                "ET_KERNEL_CODE_DIR="+catalog.relative_to(ROOT).as_posix() if s.startswith("ET_KERNEL_CODE_DIR=") else s)
               for s in cfg["kernel"]]
    def session(who):
        return closing(Kernel([*command,who],out))
    def current(k):
        return k.ask("current",node=node,limit=1)["proposals"]
    def rejected(k,locator,line,reason):
        try:
            k.ask("contribute",source_ref=locator,fact=line)
        except ValueError as exc:
            return reason in str(exc)
        return False
    def pg_run(*args):
        subprocess.run([*pg,*args],check=True,capture_output=True)
    checks = {}
    pg_run("start")
    try:
        pg_run("psql","-d","postgres","-c","CREATE DATABASE "+db)
        with session("engineer-A") as a, session("engineer-B") as b:
            checks["empty"] = not current(b)
            receipt=a.ask("contribute",source_ref=ref,fact=fact)
            repeat=a.ask("contribute",source_ref=ref,fact=fact)
            other=b.ask("contribute",source_ref=ref,fact=fact)
            checks["idempotent_across_actors"] = (repeat["proposal"]==other["proposal"]==receipt["proposal"]
                                                  and len(b.ask("current",node=node)["proposals"])==1)
            altered=b.ask("contribute",source_ref=ref,fact=fact+" /* board pass */")
            checks["changed_quote_quarantined"] = (not altered.get("proposal") and current(b)[0]["proposal"]["quote"]==fact)
            checks["wrong_role_rejected"] = rejected(b,ref.replace("/driver/","/test/"),fact,"unregistered_code_version")
            checks["wrong_field_rejected"] = rejected(b,ref+"Bogus",fact,"invalid_code_reference")
            local = out/sources[0]["name"]
            local.write_bytes(Path(sources[0]["path"]).read_bytes()+b"\n/* version transition control */\n")
            new_sha = digest(local)
            register(catalog,[dict(sources[0],path=str(local),sha256=new_sha),sources[1]])
            checks["live_session_drops_inactive"] = not current(b)
            checks["old_replay_rejected"] = rejected(a,ref,fact,"unregistered_code_version")
            new_ref = ref.replace(sources[0]["sha256"],new_sha)
            a.ask("contribute",source_ref=new_ref,fact=fact)
            checks["pagination_returns_active"] = [r["source_ref"] for r in current(b)]==[new_ref]
            checks["history_retained"] = {r["source_ref"] for r in b.ask("context",node=node)["proposals"]}=={ref,new_ref}
        pg_run("restart")
        with session("independent-reader") as b:
            card=current(b)[0]
            checks["postgres_restart"] = (card["source_ref"]==new_ref and card["verification_scope"]=="versioned_code"
                                          and card["proposal"]["quote"]==fact and card["verification"]["start"]>0)
        answer=load(source/"A/result.json")
        pdf, pages = next((k,v) for k,v in answer["file_reads"].items() if k.endswith(".pdf"))
        entries=load(source/"A/entries.json")
        used=load(source/"A/submission.json")["evidence"]
        checks["pdf_rows_located"] = {r["key"] for r in pdf_field_quotes(entries,used,{pdf:pages})}=={
            "WDG0.CTRL.HALT_EN","WDG0.CTRL.RST_EN"}
        checks["previous_page_not_proof"] = not pdf_field_quotes(entries,used,{pdf:[dict(p,page=1395) for p in pages]})
        checks["other_pdf_hash_not_proof"] = not pdf_field_quotes(entries,used,{pdf:[dict(p,sha256="0"*64) for p in pages]})
    finally:
        pg_run("stop")
        save(out/"summary.json",dict(checks=checks,passed=all(checks.values()) and len(checks)==13))
    print(out,flush=True)
    if not load(out/"summary.json")["passed"]:
        raise SystemExit("versioned source control failed")


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve())
