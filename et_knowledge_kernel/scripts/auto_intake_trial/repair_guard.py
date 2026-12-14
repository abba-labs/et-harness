"""Fail closed on missing or changed evidence. Recheck each originating header once per request."""
from hashlib import sha256

def resolve(records,folders):
    files={}
    for name,rec in records.items():
        if name!=rec["symbol"] or not rec["file"] or any(c in rec["file"] for c in ("/","\\",":")):
            return False
        files.setdefault(rec["file"],[]).append(rec)
    if not files:return False
    try:
        for filename,refs in files.items():
            candidates=[d/filename for d in folders if (d/filename).is_file() and (d/filename).resolve().parent==d.resolve()]
            if len(candidates)!=1:return False
            raw=candidates[0].read_bytes()
            key=sha256(raw).hexdigest()
            if any(r["sha"]!=key for r in refs):return False
            lines=raw.decode("utf-8-sig").splitlines()
            for r in refs:
                a,b=r["start"],r["end"]
                if not 1<=a<=b<=len(lines) or lines[a-1:b]!=r["quote"].splitlines():
                    return False
    except (UnicodeError,OSError):
        return False
    return True

def recall(snapshot,digest,scope,index,folders):
    from evidence_memory import retrieve
    names=retrieve(snapshot,digest,scope,index)
    if not names or not resolve({k:index[k] for k in names},folders):return None
    return names
