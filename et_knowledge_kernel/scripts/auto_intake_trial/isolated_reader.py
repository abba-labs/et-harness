"""Run the public project host in a fresh, source-limited Terra session."""
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/"adapters/project"))
import run_codex as host


def reader(folder, role, dest):
    args=SimpleNamespace(config=folder/(role+".json"), task=folder/(role+".txt"), output=dest,
                         actor="author" if role=="A" else "consumer", model="gpt-6.1-terra",effort="medium",
                         sandbox="read-only",query_session=None)
    native=subprocess.run
    def isolated(cmd,**opts):
        flags=["--ignore-user-config","--disable","shell_tool","--disable","memories","--disable","plugins","--disable","apps",
               "-c",'web_search="disabled"',"-c","project_doc_max_bytes=0"]
        return native(cmd[:2]+flags+cmd[2:],**opts)
    with patch.object(host.subprocess,"run",isolated):
        return host.run(args)


if __name__=="__main__":
    sys.exit(reader(Path(sys.argv[1]),sys.argv[2],Path(sys.argv[3])))
