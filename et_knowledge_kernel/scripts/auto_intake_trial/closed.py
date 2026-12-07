"""Repeat readers with the original question and tool-free host, preserving first attempts."""
from concurrent.futures import ThreadPoolExecutor
from run import HERE, Path, load, os, save, subprocess, sys

def read(folder):
    out=folder/"B-closed"
    if (out/"isolation.json").exists():
        assert not load(out/"isolation.json")["tool_events"]
        return
    with (folder/"closed.stdout").open("wb") as log,(folder/"closed.stderr").open("wb") as err:
        subprocess.run([sys.executable,"-B",str(HERE/"reader.py"),str(folder/"reader-config.json"),
                        str(folder/"B.txt"),str(out)],env=dict(os.environ,PYTHONIOENCODING="utf-8"),
                       stdout=log,stderr=err,check=True)

if __name__=="__main__":
    root=Path(sys.argv[1]).resolve()
    folders=[p.parent for p in root.rglob("reader-config.json")]
    with ThreadPoolExecutor(max_workers=4) as ex:list(ex.map(read,folders))
