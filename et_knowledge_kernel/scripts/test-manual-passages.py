"""Exercise manual registration, contribution, and version visibility on a disposable DB."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"adapters/project"))
from code_sources import atomic_json, read_json
from manual_sources import register, cited_passages, indexed_page


def fixture(folder):
    import pymupdf
    path = folder/"field manual.pdf"
    with pymupdf.open() as document:
        for version in ("Port A", "Port B"):
            page = document.new_page()
            for y, text in [(30, version), (75, "1.1 Power event"),
                            (105, "The following interval applies only while the supply is enabled."),
                            (137, "The first transfer reports synchronisation."),
                            (167, "When standby is selected, the transfer is suppressed."),
                            (207, "1.2 Next section"), (245, "This section continues on the next")]:
                page.insert_text((70,y), text)
        document.save(path)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    source = dict(node="chip.port", name="port-guide", path=path, sha256=sha, pages=[[1,1]], title="Port guide")
    pins = register(folder/"index", [source])
    def cite(first, last, nodes=("chip.port",), **changes):
        # Receipts from a byte-identical differently named local manual remain portable.
        receipt = dict(path="elsewhere/renamed.pdf", page=1, start=first, end=last, sha256=sha)
        receipt.update(changes)
        return cited_passages(folder/"index", pins, nodes, [receipt])
    [(ref,quote)] = cite(8,8)
    controls = {"partial_citation_restores_preceding_condition": "supply is enabled." in quote,
                "following_exception_preserved": "transfer is suppressed." in quote,
                "repeated_citation_same_unit": cite(6,10) == [(ref,quote)],
                "heading_only": not cite(4,4), "entire_page": not cite(1,16),
                "open_continuation": not cite(16,16), "wrong_scope": not cite(8,8,("chip.other",)),
                "out_of_range": not cite(8,8,page=2), "wrong_sha": not cite(8,8,sha256="0"*64)}
    class Layout:
        def __init__(self, tail):
            self.tail = tail
        def get_text(self, sort):
            return ("Manual\n\n1.1 Modes\n\nThese modes require the clock to be enabled:\n\n"
                    "Alpha      The first operation signals an\n           event.\n"
                    "Beta       The second operation suppresses the\n           event."
                    +self.tail)
    clear = indexed_page(Layout("\n\n1.2 Next mode"))["passages"]
    controls["label_retains_common_leadin"] = (len(clear) == 2 and all(
        "require the clock" in p["quote"] for p in clear.values()))
    controls["separate_trailing_qualification_held"] = not indexed_page(Layout(
        "\n\nNeither mode applies during sleep.\n\n1.2 Next mode"))["passages"]
    controls["unseparated_trailing_qualification_held"] = not indexed_page(Layout(
        "\nNeither mode applies during sleep.\n\n1.2 Next mode"))["passages"]
    controls["open_label_group_at_page_edge_held"] = not indexed_page(Layout(""))["passages"]
    controls["folio_cannot_close_label_group"] = not indexed_page(Layout("\n\n775"))["passages"]
    atomic_json(folder/"request.json", dict(ref=ref,quote=quote,source=source["node"],controls=controls))
    atomic_json(folder/"taxonomy.json", [{"id":"chip","label":"chip"},
                 {"id":"chip.port","parent":"chip","label":"port"}])


def database(folder):
    if not os.environ.get("ET_KERNEL_MANAGED_TRIAL"):
        raise SystemExit("Use a disposable PostgreSQL test volume")
    import importlib
    Client = importlib.import_module("test-postgres").Client
    data = read_json(folder/"request.json")
    ref, quote, node = (data[key] for key in ("ref", "quote", "source"))
    checks = data["controls"]
    os.environ["ET_KERNEL_MANUAL_DIR"] = str(folder/"index")
    current = {"op":"current","node":node}
    def put(ref, fact):
        return dict(op="contribute",source_ref=ref,fact=fact)
    def client(who):
        return Client(os.environ["PGDATABASE"], folder/"taxonomy.json", who)
    with client("writer") as a, client("reader") as b:
        receipt = a.ask(put(ref,quote))
        again = a.ask(put(ref,quote))
        other = b.ask(put(ref,quote))
        checks["three_inputs_one_fact"] = (receipt["proposal"] == again["proposal"] == other["proposal"]
            and [r["receipt"] for r in (receipt,again,other)] == ["created","already_present","merged"])
        [card] = b.ask(current)["proposals"]
        checks["independent_reader"] = (card["proposal"]["quote"] == quote
            and card["verification_scope"] == "versioned_manual"
            and card["verification"]["context_lines"] == [4,5] and card["verification"]["page"] == 1)
        bad = a.ask(put(ref,"The first transfer reports synchronisation."))
        checks["submitted_truncated_fact_held"] = bad["status"] == "pending" and b.ask(current)["proposals"] == [card]
        a.ask(put(ref.replace("L6-L10","L8-L8"), quote), expect="invalid_manual_reference")
        a.ask(put(ref.replace("chip.port","chip.other"), quote), expect="unregistered_manual_version")
        a.ask(put(ref.replace("p1-L6","p2-L6"), quote), expect="unregistered_manual_version")
        checks["altered_locator_rejected"] = True
        pin_file = folder/"index/active.json"
        pins = read_json(pin_file)
        pin = next(iter(pins.values()))
        pin["pages"] = [[2,2]]
        atomic_json(pin_file,pins)
        checks["removed_page_hidden"] = not b.ask(current)["proposals"]
        pin["pages"] = [[1,1]]
        pin["sha256"] = "0"*64
        atomic_json(pin_file,pins)
        checks["retired_version_hidden"] = not b.ask(current)["proposals"]
        a.ask(put(ref,quote), expect="unregistered_manual_version")
        checks["retired_retransmission_rejected"] = True
        checks["history_kept"] = [r["source_ref"] for r in b.ask(dict(op="context",node=node))["proposals"]] == [ref]
        # Exercise the registered multi-page shard contract separately from PDF layout recognition.
        sha = ref.partition("#")[0].split(":")[-1]
        prefix, _, old_location = ref.rpartition("/")
        segments = [[1,6,6],[2,8,8]]
        location = "p1-L6-L6+p2-L8-L8"
        compound = prefix+"/"+location
        first = "The following interval applies only while the supply is enabled."
        second = "The first transfer reports synchronisation."
        complete = first+"\n"+second
        shard = folder/"index"/sha
        page_one = read_json(shard/"p1.json")
        page_one.update(bundles={location:segments}, fragments={"L6-L6":first})
        atomic_json(shard/"p1.json",page_one)
        p2 = dict(sha256=sha,page=2,passages={},fragments={"L8-L8":second})
        atomic_json(shard/"p2.json",p2)
        pin.update(sha256=sha,pages=[[1,2]],retired=[old_location],bundles=[location])
        atomic_json(pin_file,pins)
        checks["retired_single_hidden"] = not b.ask(current)["proposals"]
        a.ask(put(ref,quote),expect="invalid_manual_reference")
        partial = a.ask(put(compound,second))
        checks["bundle_without_condition_pending"] = partial["status"] == "pending" and not b.ask(current)["proposals"]
        created = a.ask(put(compound,complete))
        checks["bundle_deduplicates"] = (created["receipt"] == "created"
            and a.ask(put(compound,complete))["receipt"] == "already_present")
        [both] = b.ask(current)["proposals"]
        checks["both_locations_and_full_text"] = (both["source_ref"] == compound
            and both["verification"]["segments"] == segments and both["proposal"]["quote"] == complete)
        parent_current = dict(op="current",node="chip")
        checks["available_child_with_bundle"] = node in {
            child["node"] for child in b.ask(parent_current)["available_children"]}
        a.ask(put(prefix+"/p1-L6-L6+p2-L9-L9",complete),expect="invalid_manual_reference")
        a.ask(put(prefix+"/p2-L8-L8+p1-L6-L6",complete),expect="invalid_manual_reference")
        atomic_json(shard/"p2.json",dict(p2,sha256="0"*64))
        a.ask(put(compound,complete),expect="invalid_manual_reference")
        atomic_json(shard/"p2.json",p2)
        checks["unregistered_reordered_or_changed_bundle_rejected"] = True
        pin["pages"]=[[1,1]]
        atomic_json(pin_file,pins)
        a.ask(put(compound,complete),expect="unregistered_manual_version")
        checks["missing_second_page_hides_whole_bundle"] = not b.ask(current)["proposals"]
        checks["lookup_hides_child_when_second_page_removed"] = not b.ask(parent_current)["available_children"]
        pin.update(pages=[[1,2]],bundles=[])
        atomic_json(pin_file,pins)
        checks["withdrawn_bundle_hidden"] = not b.ask(current)["proposals"]
        a.ask(put(compound,complete),expect="invalid_manual_reference")
        checks["both_historical_cards_retained"] = {r["source_ref"] for r in
            b.ask(dict(op="context",node=node))["proposals"]} == {ref,compound}
    print(json.dumps(checks))
    if not all(checks.values()):
        raise RuntimeError("One or more manual controls failed")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "database":
        database(Path(sys.argv[2]).resolve())
    else:
        with TemporaryDirectory(dir=ROOT/".local/tmp", prefix="manual-controls-") as scratch:
            folder = Path(scratch)
            fixture(folder)
            subprocess.run(["wsl","-d","Ubuntu","--","bash","scripts/postgres-local.sh","test",
                            "python3","-B","scripts/test-manual-passages.py","database",
                            folder.relative_to(ROOT).as_posix()], check=True, cwd=ROOT)
