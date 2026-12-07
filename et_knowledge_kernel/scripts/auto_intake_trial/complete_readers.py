"""Preserve attempted inventory or shell calls; complete every missing paired reader."""
from concurrent.futures import ThreadPoolExecutor
from run import HERE,Path,load,save,sys,subprocess,os

def complete(folder):
    for name in ("B-closed","B-contained"):
        note=folder/name/"isolation.json"
        if note.is_file() and not load(note)["tool_events"]:
            return
    dest=folder/"B-contained"
    with (folder/"contained.stdout").open("wb") as log,(folder/"contained.stderr").open("wb") as err:
        subprocess.run([sys.executable,"-B",str(HERE/"reader.py"),str(folder/"reader-config.json"),
                        str(folder/"B.txt"),str(dest),"--db-only"],env=dict(os.environ,PYTHONIOENCODING="utf8"),
                       stdout=log,stderr=err,check=True)

if __name__=="__main__":
    root=Path(sys.argv[1]).resolve()
    dirs=[p.parent for p in root.glob("*/*/reader-config.json") if p.parent.name in ("baseline","candidate")]
    with ThreadPoolExecutor(max_workers=4) as ex:
        jobs=[ex.submit(complete,p) for p in dirs]
        errors=[]
        for p,j in zip(dirs,jobs):
            try:j.result()
            except Exception as e:errors.append([str(p),repr(e)])
    save(root/"reader-completion.json",errors)
    if errors:raise RuntimeError(errors)
