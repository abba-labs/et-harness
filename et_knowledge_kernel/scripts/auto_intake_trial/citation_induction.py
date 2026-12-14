"""Offline candidate generator. Only existing, pinned, fully read definitions can be returned."""
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "adapters/project"))
from code_sources import IDENT, function_evidence_refs, read_json
from project_files import file_evidence_refs


def parts(ref):
    sha, locator = ref.removeprefix("code:sha256:").split("#")
    node, role, file, symbol = locator.split("/")
    return dict(sha=sha, node=node, role=role, file=file, symbol=symbol)


def expressions(key, fields):
    """Infer exact template programs. No source names or alphanumeric literals may be memorized."""
    if len(key) > 512:
        return set()

    @lru_cache(None)
    def suffix(pos, used):
        if pos == len(key):
            return {""} if "symbol" in used else set()
        options = set()
        for name, value in fields.items():
            if name not in used and value and key.startswith(value, pos):
                tail = suffix(pos + len(value), used | {name})
                options.update("{" + name + "}" + rest for rest in tail)
        delimiter = re.match(r"[^{}\w\s]+", key[pos:])
        if delimiter:
            options.update(delimiter[0] + rest for rest in suffix(pos+len(delimiter[0]), used))
        return options
    return suffix(0, frozenset())


def induce(pairs):
    """Each pair is a failed key and an independently recovered locator. Reject ambiguous fits."""
    programs = defaultdict(set)
    for key, ref in pairs:
        matches = expressions(key, parts(ref))
        if len(matches) == 1:
            programs[next(iter(matches))].add(ref)
    return {k: len(v) for k, v in sorted(programs.items())}


def resolver(cfg, nodes, answer, programs):
    """Construct an isolated host hook. Never promote unrestricted answer text to a citation."""
    candidates = defaultdict(set)
    mentioned = set(re.findall(IDENT, answer))
    catalog = Path(cfg["code_catalog"])
    for owner, sha in cfg["code_pins"].items():
        if owner.partition("/")[0] not in nodes:
            continue
        shard = read_json(catalog / sha / (owner+".json"))
        for symbol in shard["functions"].keys() & mentioned:
            ref = f"code:sha256:{sha}#{owner}/{symbol}"
            for program in programs:
                candidates[program.format(**parts(ref))].add(ref)
    return {key: next(iter(values)) for key, values in candidates.items() if len(values) == 1}


def apply(cfg, nodes, keys, reads, digests, aliases):
    """Reuse the existing function boundary, digest, identity and read-coverage checks."""
    direct = function_evidence_refs(cfg, nodes, keys, reads, digests)
    missing = [key for key in keys if key in aliases and key not in direct]
    if not missing:
        return direct
    physical = file_evidence_refs(missing, reads, digests)
    requested = {k: aliases[k] for k in missing if k not in physical}
    recovered = function_evidence_refs(cfg, nodes, list(set(requested.values())), reads, digests)
    for k, ref in requested.items():
        if ref in recovered:
            direct[k] = recovered[ref]
    return direct
