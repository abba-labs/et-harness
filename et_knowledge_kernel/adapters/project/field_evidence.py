"""Attribute cited SVD descriptions and hand complete registered fields to the kernel."""
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import runpy
from xml.etree import ElementTree as ET
from xml.parsers import expat

# Expand dimIndex exactly as the catalog owner did during registration.
dimension_names = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts/register-svd.py"))["names"]


def source_tree(data, *, geometry=False):
    """Parse the bytes whose digest was verified; retain complete description spans."""
    parser = expat.ParserCreate()
    builder = ET.TreeBuilder()
    spans = {}
    tracked = {"field", "description"}
    if geometry:
        tracked.update(("bitOffset", "bitWidth"))
    def start(tag, attrs):
        element = builder.start(tag, attrs)
        if tag in tracked:
            spans[element] = [parser.CurrentLineNumber, None]
    def end(tag):
        element = builder.end(tag)
        if tag in tracked:
            spans[element][1] = parser.CurrentLineNumber
    def reject_doctype(*args):
        raise ValueError("unsupported SVD document type declaration")
    parser.StartDoctypeDeclHandler = reject_doctype
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = builder.data
    parser.Parse(data, True)
    return builder.close(), spans


@dataclass(frozen=True)
class Field:
    path: str
    address: int
    bit: int | None
    width: int | None
    access: str
    description: str
    start: int
    end: int
    definition: int
    field_start: int
    field_end: int
    layout_start: int = 0
    layout_end: int = 0

    @property
    def position(self):
        return self.address, self.bit, self.width


def fields(peripheral, default_access, spans, *, require_layout=True):
    def visit(container, prefix, base, inherited_access):
        for element in container:
            if element.tag not in ("cluster", "register", "field"):
                continue
            if element.get("derivedFrom"):
                raise ValueError("unsupported nested SVD inheritance")
            access = (element.findtext("access") or inherited_access).strip()
            step = int(element.findtext("dimIncrement", "0"), 0)
            for index, name in enumerate(dimension_names(element)):
                path = prefix + name
                delta = index * step
                if element.tag == "field":
                    description = element.find("description")
                    if description is None or len(description):
                        continue
                    start, end = spans.get(description, (0, 0))
                    bit, width = element.findtext("bitOffset"), element.findtext("bitWidth")
                    if require_layout and (bit is None or width is None):
                        raise ValueError("field layout unavailable for " + path)
                    offset_span = spans.get(element.find("bitOffset"), (0, 0))
                    width_span = spans.get(element.find("bitWidth"), (0, 0))
                    yield Field(path, base, int(bit,0) + delta if bit is not None else None,
                                int(width,0) if width is not None else None, access,
                                (description.text or "").strip(), start, end, id(description),
                                *spans.get(element, (0, 0)), min(offset_span[0], width_span[0]),
                                max(offset_span[1], width_span[1]))
                else:
                    child = element if element.tag == "cluster" else element.find("fields")
                    if child is not None:
                        address = base + delta + int(element.findtext("addressOffset"), 0)
                        yield from visit(child, path + ".", address, access)
    registers = peripheral.find("registers")
    if registers is not None:
        yield from visit(registers, "", 0, (peripheral.findtext("access") or default_access).strip())


def path_forms(path, prefixes):
    """Only remove entire leading namespace tokens; retain hierarchy and subscripts."""
    forms = [""]
    for component in path.upper().split("."):
        variants = [component]
        while component.partition("_")[0] in prefixes and "_" in component:
            component = component.partition("_")[2]
            variants.append(component)
        forms = [prefix + "." + variant if prefix else variant for prefix in forms for variant in variants]
    return forms


class Layout:
    def __init__(self, records):
        self.by_name = defaultdict(list)
        self.by_position = defaultdict(list)
        for field in records:
            self.by_name[field.path.upper()].append(field)
            self.by_position[field.position].append(field)


class Catalog:
    def __init__(self, directory, source):
        if not re.fullmatch(r"svd:sha256:[0-9a-f]{64}", source):
            raise ValueError("invalid registered SVD version")
        self.digest = source.split(":")[-1]
        self.version = Path(directory) / self.digest
        manifest = json.loads((self.version / "index.json").read_bytes())
        if not re.fullmatch(r"[A-Za-z0-9_-]+", manifest["device"]):
            raise ValueError("invalid SVD device")
        self.active = self.version.parent / "active" / manifest["device"]
        self.shards = manifest["peripherals"]
        data = (self.version / "original.svd").read_bytes()
        if hashlib.sha256(data).hexdigest() != self.digest:
            raise ValueError("registered SVD checksum mismatch")
        root = ET.fromstring(data)
        self.default_access = root.findtext("access", "")
        self.peripherals = {p.findtext("name"): p for p in root.findall("peripherals/peripheral")}
        self.layouts = {}

    def layout(self, instance):
        shard = self.shards[instance]
        if shard not in self.layouts:
            element = self.peripherals[instance]
            seen = set()
            while element.get("derivedFrom"):
                name = element.get("derivedFrom")
                if name in seen:
                    raise ValueError("cyclic peripheral inheritance")
                seen.add(name)
                element = self.peripherals[name]
            records = list(fields(element, self.default_access, {}))
            registered = json.loads((self.version / f"{shard}.json").read_bytes())
            for f in records:
                row = registered[f.path]
                if (f.description, str(f.bit), str(f.width), f.access) != tuple(
                        row.get(k, "") for k in ("字段说明", "位偏移", "位宽", "访问属性")):
                    raise ValueError("registered index differs from original")
            self.layouts[shard] = Layout(records)
        return self.layouts[shard]


def identify(local_fields, instances, catalog, prefixes):
    matches, conflicts = {}, {}
    coordinates = set()
    for field in local_fields:
        forms = path_forms(field.path, prefixes)
        for ip in instances:
            coordinates.add((ip, field.path, field.position))
            layout = catalog.layout(ip)
            for form in forms:
                for target in layout.by_name.get(form, ()):
                    key = ip + "." + target.path
                    if target.position == field.position and target.access == field.access:
                        matches[key] = target
                    else:
                        conflicts[key] = target
            # An alternate name at the very same location is not proof of identity.
            for target in layout.by_position.get(field.position, ()):
                if target.path.upper() not in forms:
                    conflicts[ip + "." + target.path] = target
    if conflicts:
        return dict(status="layout_conflict", alternatives=[
            dict(field=k, offset=f.address, bit=f.bit, width=f.width, access=f.access)
            for k,f in sorted(conflicts.items())])
    if len(coordinates) > 1 or len(matches) > 1:
        return dict(status="ambiguous", alternatives=sorted(matches))
    if not matches:
        return dict(status="unmatched")
    key, target = next(iter(matches.items()))
    local = local_fields[0].description
    return dict(status="identified", field=key, registered_ref=f"svd:sha256:{catalog.digest}#{key}",
                registered_quote=target.description,
                wording="identical" if local==target.description else "different")


def field_evidence(config, instances, citations, *, catalog=None):
    """Resolve verified citations only. This function has no kernel transport."""
    if "svd_bindings" not in config:
        return []
    groups = defaultdict(list)
    for ref in citations:
        if Path(ref["path"]).suffix.lower() == ".svd":
            groups[ref["path"], ref["sha256"]].append(ref)
    result = []
    for (path, sha), refs in groups.items():
        def unresolved(status, **detail):
            return [dict(citation=r, status=status, **detail) for r in refs]
        try:
            pin = config["svd_bindings"].get(sha)
            if not pin or config["source"] != "svd:sha256:" + pin["version"]:
                result.extend(unresolved("unbound_version"))
                continue
            family = pin["instances"]
            if not isinstance(family, list) or not all(isinstance(ip,str) for ip in family):
                raise ValueError("invalid source instance binding")
            if not instances or not set(instances).issubset(family):
                result.extend(unresolved("unresolved_instance"))
                continue
            data = Path(path).read_bytes()
            if hashlib.sha256(data).hexdigest() != sha:
                result.extend(unresolved("changed_after_read"))
                continue
            if catalog is None:
                catalog = Catalog(config["svd_catalog"], config["source"])
            if "svd:sha256:" + catalog.digest != config["source"]:
                result.extend(unresolved("unbound_version"))
                continue
            if catalog.active.read_text().strip() != catalog.digest:
                result.extend(unresolved("inactive_version"))
                continue
            document, spans = source_tree(data)
            peripherals = document.findall("peripherals/peripheral")
            if len(peripherals) != 1 or peripherals[0].get("derivedFrom"):
                result.extend(unresolved("unsupported_document"))
                continue
            peripheral = peripherals[0]
            prefixes = {"CFG", peripheral.findtext("name","").upper().removesuffix("_CFG")}
            families = {re.sub(r"\d+$", "", ip) for ip in family}
            if len(families)==1:
                prefixes.update(families)
            by_description = defaultdict(list)
            for f in fields(peripheral, document.findtext("access",""), spans):
                # Two fields may share a line. Group only expansions of the same XML description.
                if f.description and f.access:
                    by_description[f.definition].append(f)
            pending = []
            for ref in refs:
                found = False
                for local in by_description.values():
                    first = local[0]
                    start,end,quote = first.start,first.end,first.description
                    if not ref["start"] <= start <= end <= ref["end"]:
                        continue
                    found = True
                    pending.append(dict(citation=ref, origin=dict(path=path,sha256=sha,start=start,end=end,
                        quote=quote,coordinates=[dict(field=f.path,offset=f.address,bit=f.bit,width=f.width,
                                                      access=f.access) for f in local]),
                        **identify(local,instances,catalog,prefixes)))
                if not found:
                    pending.append(dict(citation=ref,status="no_complete_description"))
            if catalog.active.read_text().strip() != catalog.digest:
                pending = unresolved("inactive_version")
            result.extend(pending)
        except (OSError, ValueError, TypeError, AttributeError, KeyError, expat.ExpatError, ET.ParseError) as exc:
            result.extend(unresolved("unavailable", detail=str(exc)))
    return result


def table_layouts(answer):
    """Extract explicit two-cell field/range pairs, independent of column order."""
    rows = defaultdict(set)
    for line in answer.splitlines():
        if "|" not in line:
            continue
        cells = [s.strip().strip("`") for s in line.strip().strip("|").split("|")]
        if len(cells) != 2:
            continue
        for name, span in (cells, cells[::-1]):
            bits = re.fullmatch(r"\[\s*(\d{1,4})\s*:\s*(\d{1,4})\s*\]", span)
            if bits and re.fullmatch(r"[A-Za-z_]\w*", name, re.ASCII):
                top, low = map(int, bits.groups())
                rows[name].add((low, top - low + 1))
    return {name: next(iter(values)) for name,values in rows.items() if len(values) == 1}


def cited_chip_fields(data, owners, ranges, answer, layouts=None):
    """Match a cited XML field, keeping array elements and sibling fields distinct."""
    rows = table_layouts(answer) if layouts is not None else {}
    document, spans = source_tree(data, geometry=bool(rows))
    words = set(re.findall(r"[A-Za-z_]\w*", answer, re.ASCII)) if rows else set()
    located = defaultdict(dict)
    part = r"[A-Za-z_]\w*(?:\[[0-9]+\])?"
    identifiers = set(re.findall(rf"(?<![\w.]){part}(?:\.{part})+(?!\w|\[|\.\w)", answer, re.ASCII))
    explicit = {name for name in identifiers if name.count(".")>=2 or name.partition(".")[0] in owners}
    named_fields = {}
    single_fields = {}
    named_other = False
    all_field_spans = [span for elem,span in spans.items() if elem.tag == "field"]
    for peripheral in document.findall("peripherals/peripheral"):
        ip = peripheral.findtext("name")
        if ip not in owners or peripheral.get("derivedFrom"):
            continue
        records = list(fields(peripheral, document.findtext("access", ""), spans, require_layout=False))
        named_other |= any(other.path in identifiers for other in records)
        for lo,hi in ranges:
            covered = [f for f in records if f.description and lo <= f.start <= f.end <= hi]
            for f in covered:
                key = ip+"."+f.path
                register, _, name = f.path.rpartition(".")
                if (name in rows and register.rsplit(".", 1)[-1] in words
                        and lo <= f.layout_start <= f.layout_end <= hi):
                    located[name][key] = f
                if key in explicit or (not explicit and f.path in identifiers and len(owners)==1):
                    named_fields[key] = f
            if len(covered) == 1:
                f, = covered
                if (f.field_start <= lo <= hi <= f.field_end and
                        sum(a<=hi and b>=lo for a,b in all_field_spans)==1):
                    single_fields[ip+"."+f.path] = f
    # An exact citation inside one field can identify its subject without naming it.
    # Broad quotations, alternatives and dimension expansions cannot do that.
    for name, matches in located.items():
        if len(matches) == 1:
            (key, field), = matches.items()
            if rows[name] == (field.bit, field.width):
                layouts[key] = field
    if not explicit and not named_other and len(single_fields)==1:
        return single_fields.items()
    return named_fields.items()


def handoff_selected_bound_fields(config, plugin, attributions, handoff, *, marked=None, marked_refs=(), reads=None):
    """Recover selected registered IDs that were outside the initial search results."""
    missing = {r["key"]: r for r in handoff if r["status"] == "unknown_citation"}
    if (not missing and not marked_refs) or plugin.group_scopes or not config.get("svd_bindings"):
        return
    named = set(missing).intersection(marked or ())
    if named and reads:
        observed = [dict(path=path, **r) for path,receipts in reads.items() for r in receipts
                    if r["sha256"] in config["svd_bindings"] and "page" not in r]
        # Marked IDs can be looked up in the lines actually read, including when
        # the answer's separate link points to a register heading.
        matches = field_evidence(config, plugin.routed_peripherals, observed)
        for row in matches:
            if row["status"] != "identified" or row.get("wording") != "identical":
                continue
            origin = row["origin"]
            aliases = {row["field"].partition(".")[0]+"."+c["field"] for c in origin["coordinates"]}
            if not named.intersection(aliases | {row["field"]}):
                continue
            ref = {k:origin[k] for k in ("path","sha256","start","end")}
            attributions = [*attributions, dict(row, citation=ref)]
    by_citation = defaultdict(list)
    for row in attributions:
        ref = row["citation"]
        same = by_citation[(ref["path"], ref["sha256"], ref["start"], ref["end"])]
        if row not in same:
            same.append(row)
    submitted = {r.get("ref",config["source"]+"#"+r["key"]) for r in handoff
                 if r["status"] in ("linked","reused")}
    for (_, _, first, last), rows in by_citation.items():
        if len(rows) != 1:
            continue
        row = rows[0]
        key = row.get("field")
        if not key or row["status"] != "identified" or row.get("wording") != "identical":
            continue
        origin = row["origin"]
        if (first, last) != (origin["start"], origin["end"]):
            continue
        ip = key.partition(".")[0]
        nodes = [n for n, owner in config["peripherals"].items() if owner == ip]
        ref = row["registered_ref"]
        if len(nodes) != 1 or ip not in plugin.routed_peripherals or ref != config["source"] + "#" + key:
            continue
        alias = ip+"."+origin["coordinates"][0]["field"]
        target = missing.get(key)
        if target is None and marked is not None and alias in missing:
            target = missing[alias]
            if alias not in marked:
                target.update(status="reference_only", ref=ref, via="verified_local_svd_name", origin=origin)
                continue
        if marked is not None and (not target or target["key"] not in marked):
            if row["citation"] not in marked_refs:
                continue
            target = None
        if target is None:
            if not marked or row["citation"] not in marked_refs or ref in submitted:
                continue
            target = dict(key=key)
            handoff.append(target)
        if ref in submitted:
            target.update(status="reference_only", ref=ref, origin=origin)
            continue
        try:
            field = plugin.request("svd_field", source_ref=ref)
            quote = row["registered_quote"]
            if not field["active"] or field["properties"].get("字段说明") != quote:
                receipt = dict(key=key, status="source_changed")
            else:
                node = nodes[0]
                entry = dict(kind="local", ref=ref, text=quote, node=node, ranked=node in plugin.ranked_nodes)
                receipt, = plugin.finish({key: entry}, [key])
            target.update(receipt, ref=ref, via="selected_bound_svd_field", origin=origin)
            submitted.add(ref)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            target.update(status="error", error=str(exc), via="selected_bound_svd_field")


def handoff_cited_fields(config, plugin, refs, answer, existing):
    """Publish the complete source wording of fields used from the pinned chip SVD."""
    source = config.get("source", "")
    if not re.fullmatch(r"svd:sha256:[0-9a-f]{64}", source):
        return []
    digest = source.rsplit(":", 1)[1]
    by_path = defaultdict(list)
    for ref in refs:
        if (ref.get("sha256") == digest and Path(ref["path"]).suffix.lower() == ".svd"
                and type(ref.get("start")) is int and type(ref.get("end")) is int):
            by_path[ref["path"]].append((ref["start"], ref["end"]))
    if not by_path:
        return []
    nodes_by_ip = defaultdict(list)
    for node, ip in config["peripherals"].items():
        if ip in plugin.routed_peripherals and not any(g["group"] == ip for g in plugin.group_scopes):
            nodes_by_ip[ip].append(node)
    owners = {ip:nodes[0] for ip,nodes in nodes_by_ip.items() if len(nodes)==1}
    if not owners:
        return []
    published = {row["key"] for row in existing if row.get("status") not in ("error","unknown_citation","source_citation")}
    published.update(row["ref"].partition("#")[2] for row in existing if row.get("ref","").startswith(source+"#")
                     and row.get("status") == "reused")
    results = []
    for path, ranges in by_path.items():
        try:
            data = Path(path).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                continue
            layouts = {}
            descriptions = cited_chip_fields(data, owners, ranges, answer, layouts)
            for key, field in descriptions:
                if key in published:
                    continue
                ref = source+"#"+key
                node = owners[key.partition(".")[0]]
                row = dict(kind="local",node=node,ref=ref,text=field.description,ranked=node in plugin.ranked_nodes)
                receipt, = plugin.finish({key:row},[key])
                receipt.update(ref=ref,via="cited_svd_field",
                               origin=dict(path=path,sha256=digest,start=field.start,end=field.end))
                results.append(receipt)
                published.add(key)
            for key, field in layouts.items():
                ref = source+"#"+key
                node = owners[key.partition(".")[0]]
                row = dict(kind="local", node=node, ref=ref, text=str(field.width),
                           property="位宽", ranked=node in plugin.ranked_nodes)
                receipt, = plugin.finish({key:row}, [key])
                receipt.update(ref=ref, via="cited_svd_layout", property="位宽",
                               origin=dict(path=path, sha256=digest, start=field.layout_start, end=field.layout_end))
                results.append(receipt)
        except (OSError, ValueError, KeyError, TypeError, expat.ExpatError, RuntimeError) as exc:
            results.append(dict(key=path, status="error", error=str(exc), via="cited_svd_field"))
    return results
