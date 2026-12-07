"""ET6001 RTC frozen author and disposable-store reconstruction."""

from pathlib import Path
import os
import json
import subprocess
import hashlib
import time
from isolated_reader import ROOT, reader
from manual_prose_replay import check_disk, pg_base, pg_sql, connect_to, replay, snapshot, save, load
from manual_prose_holdout import linux
from code_sources import register as register_code
from manual_sources import register as register_manual

ARCHIVE = ROOT / ".local/tests/retrieval-feedback-20261204/holdout"
NODE = "et6001.rtc"


def setup(workdir):
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    check_disk(workdir)
    record = load(ARCHIVE / "freeze.json")
    sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    if any(sha(p) != v for p, v in record["sources"].items()) or any(
        sha(ARCHIVE / p) != v for p, v in record["inputs"].items()
    ):
        raise ValueError("frozen inputs changed")
    pdf, svd, driver, test = map(Path, record["sources"])
    trial = os.environ["ET_KERNEL_MANAGED_TRIAL"]
    scratch = ROOT / ".local/r" / trial
    svds, code, manual = [scratch / x for x in ("rtc-svd", "rtc-code", "rtc-manual")]
    rel = lambda p: p.relative_to(ROOT).as_posix()
    start = time.perf_counter()
    svdrec = json.loads(
        subprocess.check_output(
            [
                *pg_base(),
                "ET_KERNEL_SVD_DIR=" + rel(svds),
                "bash",
                "scripts/postgres-local.sh",
                "register-svd",
                linux(svd),
            ],
            cwd=ROOT,
            encoding="utf8",
        )
    )
    s_ms = (time.perf_counter() - start) * 1000
    start = time.perf_counter()
    pins = register_code(
        code,
        [
            dict(node=NODE, kind=k, name=p.name, path=str(p), sha256=sha(p))
            for k, p in [("driver", driver), ("test", test)]
        ],
    )
    c_ms = (time.perf_counter() - start) * 1000
    start = time.perf_counter()
    mpins = register_manual(
        manual,
        [
            dict(
                node=NODE,
                name=pdf.name,
                path=str(pdf),
                sha256=sha(pdf),
                pages=[[5, 14]],
                title="ET6001 RTC 固件库使用指南 V1.0",
            )
        ],
    )
    save(
        workdir / "registration.json",
        dict(
            svd=svdrec,
            svd_ms=s_ms,
            code_ms=c_ms,
            manual_ms=(time.perf_counter() - start) * 1000,
            code_pins=pins,
            manual_pins=mpins,
        ),
    )
    save(
        workdir / "taxonomy.json",
        [dict(id="et6001", label="ET6001"), dict(id=NODE, label="RTC", parent="et6001")],
    )
    import uuid

    db = "rtc_" + uuid.uuid4().hex[:12]
    pg_sql("CREATE DATABASE " + db)
    (workdir / "empty").mkdir(exist_ok=True)
    (workdir / "consumer-empty").mkdir(exist_ok=True)
    kernel = [
        *pg_base(),
        "ET_KERNEL_SVD_DIR=" + rel(svds),
        "ET_KERNEL_CODE_DIR=" + rel(code),
        "ET_KERNEL_TIMING=1",
        "bash",
        "scripts/postgres-local.sh",
        "agent",
        rel(workdir / "taxonomy.json"),
    ]
    a = dict(
        project="ET6001 RTC 软件维护",
        peripherals={NODE: "RTC"},
        source=svdrec["source"],
        workspace=str(workdir / "empty"),
        resources=list(map(str, [pdf, svd, driver, test])),
        kernel=kernel,
        svd_file=str(svd),
        svd_catalog=str(svds),
        code_pins=pins,
        code_catalog=str(code),
        manual_pins=mpins,
        manual_catalog=str(manual),
    )
    a["kernel"] = connect_to(a, db, manual)
    b = dict(a, workspace=str(workdir / "consumer-empty"), resources=[])
    for k in ("svd_catalog", "svd_file", "code_catalog", "manual_catalog"):
        b.pop(k, None)
    save(workdir / "A.json", a)
    save(workdir / "B.json", b)
    before = snapshot(a, workdir)
    save(workdir / "before.json", before)
    if before["proposals"]:
        raise ValueError("not empty")
    return a


def with_consumer(workdir, callback):
    workdir = Path(workdir)
    a = setup(workdir)
    source = ARCHIVE / "author" / "A"
    replay(workdir / "A.json", source, workdir / "A-replay")
    save(workdir / "after-A.json", snapshot(a, workdir))
    return callback(workdir / "B.json")


def author():
    out = ARCHIVE / "author"
    a = setup(out)
    (out / "A.txt").write_bytes((ARCHIVE / "A.txt").read_bytes())
    ret = reader(out, "A", out / "A")
    save(out / "exit.json", dict(exit=ret))
    save(out / "after-A.json", snapshot(a, out))
    if ret:
        raise RuntimeError("author failed; see archived artifacts")


if __name__ == "__main__":
    author()
