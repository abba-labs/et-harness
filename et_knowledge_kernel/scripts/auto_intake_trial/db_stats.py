"""Export PostgreSQL row-change counters by table, alongside logical contribution receipts."""
import json
from pathlib import Path
import subprocess
import sys
from run import load,save

def measure(folder):
    cfg=load(folder/"config.json")
    command=cfg["kernel"]
    db=next(s.split("=",1)[1] for s in command if s.startswith("ET_KERNEL_DATABASE="))
    query=("SELECT coalesce(json_object_agg(relname,json_build_object('inserts',n_tup_ins,'updates',n_tup_upd,"
           "'deletes',n_tup_del)), '{}'::json) FROM pg_stat_user_tables WHERE schemaname='public'")
    data=subprocess.check_output([*command[:command.index("agent")],"psql","-At","-d",db,"-c",query])
    return dict(database=db,tables=json.loads(data))

def collect(root):
    folders=sorted(p.parent for p in root.glob("*/*/after.json") if p.parent.name in ("baseline","candidate"))
    counts=[measure(folder) for folder in folders]
    save(root/"postgres-writes.json",{p.relative_to(root).as_posix():c for p,c in zip(folders,counts)})

if __name__=="__main__":
    for arg in sys.argv[1:]: collect(Path(arg).resolve())
