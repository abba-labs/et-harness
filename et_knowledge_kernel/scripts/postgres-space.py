"""Report filesystem allocation and the selected database's logical counts as distinct measures."""
import json
import os
from pathlib import Path
import subprocess
import sys

psql, volume = sys.argv[1], Path(sys.argv[2])
def sql(query):
    return subprocess.check_output([psql, "-XqAt", "-v", "ON_ERROR_STOP=1", "-c", query], text=True).strip()

if Path(sql("SHOW data_directory")).resolve() != (volume/"cluster/data").resolve():
    raise SystemExit("Connected database does not belong to this volume")
usage = os.statvfs(volume)
data = json.loads(sql("""SELECT json_build_object(
    'database',current_database(), 'database_count',(SELECT count(*) FROM pg_database),
    'selected_database_bytes',pg_database_size(current_database()),
    'all_database_bytes',(SELECT sum(pg_database_size(oid)) FROM pg_database),
    'wal_bytes',(SELECT coalesce(sum(size),0) FROM pg_ls_waldir()),
    'server_log_bytes',(SELECT coalesce(sum(size),0) FROM pg_ls_logdir()),
    'app_table_bytes',coalesce(sum(pg_table_size(c.oid)) FILTER (WHERE n.nspname NOT IN ('pg_catalog','information_schema')),0),
    'app_index_bytes',coalesce(sum(pg_indexes_size(c.oid)) FILTER (WHERE n.nspname NOT IN ('pg_catalog','information_schema')),0),
    'selected_system_tables_and_indexes_bytes',coalesce(sum(pg_total_relation_size(c.oid)) FILTER (WHERE n.nspname IN ('pg_catalog','information_schema')),0))
    FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE c.relkind IN ('r','m') AND NOT c.relisshared AND n.nspname NOT LIKE 'pg_toast%'"""))
data.update(volume_used_bytes=(usage.f_blocks-usage.f_bfree)*usage.f_frsize,
            volume_available_bytes=usage.f_bavail*usage.f_frsize)
for table,label in (("et_proposal","candidate_rows"),("et_observation","source_rows"),("et_short_fact","short_fact_keys")):
    exists=sql(f"SELECT to_regclass('{table}') IS NOT NULL")=="t"
    data[label]=int(sql(f"SELECT count(*) FROM {table}")) if exists else 0
print(json.dumps(data))
