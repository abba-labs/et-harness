"""Index original register rows, without interpreting bit values or effects."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile


def build(pdf, digest, chip, ip):
    # Hash and extract the same immutable bytes, even if the source path is replaced.
    data = pdf.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("manual SHA-256 does not match")
    raw = subprocess.run(["pdftotext", "-raw", "-", "-"], input=data,
                         stdout=subprocess.PIPE, check=True).stdout.decode("utf8")
    rows = {}
    for page, body in enumerate(raw.split("\f"), 1):
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        if not lines or not re.fullmatch(re.escape(chip) + r" \d+ " + re.escape(ip), lines[0]):
            continue
        start = None
        for pos, line in enumerate(lines):
            heading = re.match(r"^(\d+\.\d+)\s+(.+)$", line)
            if not heading:
                continue
            if start:
                section, register, begin = start
                table = lines[begin:pos]
                fields = [(i, m) for i, entry in enumerate(table)
                          if (m := re.fullmatch(r"(\d+(?::\d+)?)\s+" + re.escape(register) + r"\s+RW", entry))]
                if len(fields) == 1:
                    i, match = fields[0]
                    field = register + "[" + match[1] + "]"
                    ref = f"{chip}/{pdf.name}@sha256:{digest}#pdf-page={page};section={section};{ip}.{field}"
                    rows[ref] = dict(scope=f"{chip}.{ip}".lower(),
                                     subject=f"{chip}.{ip}.{field}", text=" ".join(table[i+1:]))
            start = (heading[1], heading[2], pos+1) if re.fullmatch(r"[A-Z][A-Z0-9_]*", heading[2]) else None
        # A section reaching a page boundary may have more text on the next page.
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("pdf", "sha256", "chip", "ip", "output"):
        p.add_argument(arg)
    args = p.parse_args()
    rows = build(Path(args.pdf), args.sha256, args.chip, args.ip)
    if not rows:
        p.error("no complete register rows in the specified chapter")
    output = Path(args.output)
    with tempfile.NamedTemporaryFile("w", dir=output.parent, delete=False, encoding="utf8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)
    Path(f.name).replace(output)
    print(f"Indexed {len(rows)} source rows")
