"""Secondary analysis of completed natural transfers. No grading inputs and no policy publication."""
from time import perf_counter
from unittest.mock import patch
from collections import defaultdict
from pathlib import Path
import sys

from natural_transfer_evidence import trial, BATCH, OUT, sha, read_json, save, digest
from feedback_discovery import author, query, discover
import discovery_replay


def replay_completed():
    start = perf_counter()
    assert all(v["code"]==0 for v in read_json(BATCH/"status.json")["runs"].values())
    authors = defaultdict(list)
    readers = []
    per_ip = {}
    for ip in read_json(BATCH/"jobs.json"):
        area = BATCH/ip
        assert (area/"complete.json").exists()
        cfg = read_json(area/"learned.json")
        node, = cfg["peripherals"]
        row = author(area/"learned",cfg,node)
        assert row
        authors[(row["db"],node)].append(row)
        hashes = set()
        for config in area.glob("*/query-config.json"):
            reader,why = query(config.parent,read_json(config))
            assert reader,why
            hashes.add(digest(list(read_json(config.parent/"context.json")["records"].values())))
            if reader["db"]==row["db"]:
                readers.append(reader)
        submission = read_json(area/"learned/submission.json")
        result = read_json(area/"learned/result.json")
        per_ip[ip] = dict(first_page_content_hashes=sorted(hashes),evidence=len(submission["evidence"]),
                          verified_ranges=[[r["start"],r["end"]] for r in result["source_citations"]],
                          unknown=sum(h["status"]=="unknown_citation" for h in result["handoff"]))
    assert len(readers)==2*len(per_ip)
    leads = discover(readers,authors)
    records = []
    for key,v in sorted(leads.items()):
        records.append(dict(id=digest(key),node=v["node"],ref=v["ref"],kind=v["kind"],match=v["match"],
                            observations=sorted(v["observations"])))
    discovery_ms = round((perf_counter()-start)*1000,3)
    t = perf_counter()
    with patch.object(discovery_replay,"OUT",trial):
        info = discovery_replay.replay(records,learn=True)
    return dict(learned_readers=len(readers),discovery_ms=discovery_ms, replay_ms=round((perf_counter()-t)*1000,3),
                study_sha=sha(OUT/"results.json"),observations=per_ip,
                leads=[{k:v for k,v in row.items() if k!="observations"} for row in records],replay=info,
                implementation_sha=sha(Path(discovery_replay.__file__)), published=False)


if __name__=="__main__":
    assert not sys.flags.optimize
    data = replay_completed()
    path = OUT/"discovery.json"
    if sys.argv[1:]==["--save"]:
        assert not path.exists()
        save(path,data)
    else:
        assert not sys.argv[1:]
        old = read_json(path)
        assert all(data[k]==v for k,v in old.items() if not k.endswith("_ms"))
    print(len(data["leads"]),data["replay"]["counts"],data["replay"]["proposals"],
          data["discovery_ms"],data["replay_ms"])
