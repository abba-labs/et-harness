"""Ablate access to already-read driver lines when a user asks about cross-file symbols."""
import hashlib
import sys
from pathlib import Path

from latency_warm import Server
from property_mixed import TASKS
from property_trial import OLD, select_batch
from run import load, save
from project_files import answer_file_citations


def excerpts(result, answer=None):
    snippets={}
    citations=list(result["source_citations"])
    if answer:
        citations.extend(answer_file_citations(answer,result["file_reads"],{},".c",desktop_paths=True))
    for cite in citations:
        path=Path(cite["path"])
        if path.suffix.lower()!=".c":continue
        data=path.read_bytes()
        if hashlib.sha256(data).hexdigest()!=cite["sha256"]:continue
        lines=data.decode("utf-8-sig").splitlines()
        for receipt in result["file_reads"].get(str(path),[]):
            if receipt["sha256"]!=cite["sha256"] or not (receipt["start"]<=cite["start"]<=cite["end"]<=receipt["end"]):
                continue
            for n in range(max(receipt["start"],cite["start"]-1),min(len(lines),receipt["end"],cite["end"]+1)+1):
                snippets[f"{path.name}:{n}"]=lines[n-1]
    return snippets


def main(root):
    dest=root/"source-context"
    (dest/"empty").mkdir(parents=True)
    old_evidence=load(root/"fixed-evidence/freeze.json")["evidence"]
    def task(question,rows,author,expected):
        return dict(question=question,rows=rows,code=excerpts(load(author/"result.json")),expected=expected)
    items={name:task(q,old_evidence,OLD/"joint-1-signal/A",expected) for name,(q,expected) in TASKS.items()}
    for name in ("clb-index","clb-permission","dflash-index","dflash-bytes"):
        x=load(root/"offers"/(name+"-1")/"input.json")
        oracle=load(root/"freeze.json")["cases"][name]["core"]
        items[name]=task(x["question"],x["rows"],root/(name+"-1-plain")/"A",oracle)
    assert items["names"]["code"]
    save(dest/"freeze.json",items)
    server=Server(dest)
    out=[]
    try:
        for rep in (1,2):
            for i,names in enumerate((("names","both"),("frequency","watermark"),
                                     ("clb-index","clb-permission"),("dflash-index","dflash-bytes"))):
                group=[]
                for n in names:
                    t=items[n]
                    group.append((n,dict(rows=t["rows"],question={"用户任务":t["question"],"已核对的驱动原文":t["code"]})))
                folder=dest/f"{rep}-{i}"
                choices=select_batch(server,dest,folder,group,"properties")
                for n,picks in choices.items():
                    got=sorted(picks["description"])
                    out.append(dict(task=n,repeat=rep,got=got,expected=items[n]["expected"],exact=set(got)==set(items[n]["expected"])))
                save(dest/"score.json",out)
    finally:server.close()


if __name__=="__main__":main(Path(sys.argv[1]).resolve())
