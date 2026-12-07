"""Replay archived PDF read_lines requests using a specified reader implementation."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from time import perf_counter
from unittest.mock import patch

import pymupdf


def replay(reader_file, events_file):
    spec = importlib.util.spec_from_file_location("reader_under_test", reader_file)
    reader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reader)
    calls = []
    extractions = 0
    get_text = pymupdf.Page.get_text

    def counted(page, *args, **kwargs):
        nonlocal extractions
        extractions += 1
        return get_text(page, *args, **kwargs)

    with patch.object(pymupdf.Page, "get_text", counted), events_file.open(encoding="utf8") as log:
        for line in log:
            event = json.loads(line)
            item = event.get("item", {})
            args = item.get("arguments", {})
            if (event["type"] != "item.completed" or item.get("tool") != "read_lines"
                    or not isinstance(args, dict) or Path(args.get("path", "")).suffix.lower() != ".pdf"):
                continue
            raw = item["result"]["content"][0]["text"]
            expected = json.loads(raw) if raw.startswith("{") else raw
            previous = extractions
            start = perf_counter()
            try:
                reply = reader.read_lines(args, {args["path"]})
            except ValueError as error:
                reply = str(error)
            elapsed = (perf_counter() - start) * 1000
            # Convert the native line tuples to their protocol representation.
            if json.loads(json.dumps(reply)) != expected:
                raise AssertionError(f"Response differs from the archived receipt for {args}")
            calls.append(dict(args=args, ms=round(elapsed, 3), pages_extracted=extractions-previous,
                              matched=isinstance(reply, dict)))
    if not calls:
        raise ValueError("No archived PDF reads found")
    return dict(reader_sha256=hashlib.sha256(reader_file.read_bytes()).hexdigest(),
                log_sha256=hashlib.sha256(events_file.read_bytes()).hexdigest(),
                calls=calls, ms=sum(c["ms"] for c in calls), pages_extracted=extractions)


if __name__ == "__main__":
    reader_file, events_file, output = map(Path, sys.argv[1:])
    result = replay(reader_file, events_file)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf8")
    print(f"{output.name}: {result['ms']:.1f} ms, {result['pages_extracted']} page extractions")
