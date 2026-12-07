"""Register an immutable SVD snapshot. Run as the catalog owner."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


def names(element):
    name = element.findtext("name", "").strip()
    if element.find("dim") is None:
        return [name]
    count = int(element.findtext("dim"), 0)
    if not 0 < count <= 65536 or "%s" not in name:
        raise ValueError(f"unsupported dimension on {name}")
    indexes = element.findtext("dimIndex")
    if indexes is None:
        indexes = range(count)
    elif re.fullmatch(r"\d+-\d+", indexes):
        first, last = map(int, indexes.split("-"))
        indexes = range(first, last + 1)
    else:
        indexes = [i.strip() for i in indexes.split(",")]
    if len(indexes) != count:
        raise ValueError(f"invalid dimIndex on {name}")
    return [name.replace("%s", str(i)) for i in indexes]


def fields(container, prefix, inherited_access, result, *, origins=None, inherited_level=None):
    for element in container:
        if element.tag not in ("cluster", "register", "field"):
            continue
        if element.get("derivedFrom"):
            raise ValueError("unresolved inheritance at " + str(element.findtext("name")))
        access = element.findtext("access", inherited_access)
        level = element.tag if element.find("access") is not None else inherited_level
        for index, name in enumerate(names(element)):
            key = prefix + name
            if element.tag == "cluster":
                fields(element, key + ".", access, result, origins=origins, inherited_level=level)
            elif element.tag == "register":
                children = element.find("fields")
                if children is not None:
                    fields(children, key + ".", access, result, origins=origins, inherited_level=level)
            else:
                if key in result:
                    raise ValueError("duplicate SVD field " + key)
                attrs = {"字段说明": (element.findtext("description") or "").strip(),
                         "访问属性": access}
                for tag, label in [("bitOffset", "位偏移"), ("bitWidth", "位宽")]:
                    value = element.findtext(tag)
                    if value is not None:
                        number = int(value, 0)
                        if tag == "bitOffset" and index:
                            number += index * int(element.findtext("dimIncrement"), 0)
                        attrs[label] = str(number)
                result[key] = {k: v for k, v in attrs.items() if v}
                if origins is not None and access and level:
                    origins[key] = level


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf8")


def index_peripheral_addresses(data, catalog, digest):
    target = catalog/"peripheral-addresses-v1"/(digest+".json")
    lineage = catalog/"peripheral-inheritance-v1"/(digest+".json")
    if target.is_file() and lineage.is_file():
        return
    addresses = {}
    parents = {}
    for peripheral in ET.fromstring(data).findall("peripherals/peripheral"):
        if peripheral.get("derivedFrom"):
            parents[peripheral.findtext("name").strip()] = peripheral.attrib["derivedFrom"]
        address = peripheral.findtext("baseAddress")
        if address is not None and peripheral.find("dim") is None:
            name = peripheral.findtext("name").strip()
            if name in addresses:
                raise ValueError("duplicate peripheral address definition for "+name)
            addresses[name] = address.strip()
    for path, mapping in [(target, addresses), (lineage, parents)]:
        if not path.is_file():
            path.parent.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                staged = Path(tmp)/"index.json"
                write_json(staged,mapping)
                os.replace(staged,path)


def index_access_origins(data, catalog, digest, manifest):
    # This derived index can also be added to an older registration without
    # rewriting its immutable source or the fields understood by existing clients.
    parent = catalog/"access-origins-v1"
    dest = parent/digest
    if dest.is_dir():
        return
    parent.mkdir(exist_ok=True)
    root = ET.fromstring(data)
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        stage = Path(tmp)/"shards"
        stage.mkdir()
        for peripheral in root.findall("peripherals/peripheral"):
            if peripheral.get("derivedFrom"):
                continue
            name, = names(peripheral)
            origins = {}
            registers = peripheral.find("registers")
            if registers is not None:
                level = "peripheral" if peripheral.find("access") is not None else "device"
                fields(registers,"",peripheral.findtext("access",root.findtext("access")),{},
                       origins=origins,inherited_level=level)
            write_json(stage/f"{manifest['peripherals'][name]}.json",origins)
        try:
            stage.rename(dest)
        except OSError:
            if not dest.is_dir():
                raise


def index_register_locations(data,catalog,digest,manifest):
    """Keep byte locations separate from admissible field properties."""
    target=catalog/"register-locations-v2"/digest
    if target.is_dir():
        return
    root=ET.fromstring(data)
    def number(value):
        try:
            parsed=int(value,0)
            return parsed if parsed>=0 else None
        except (TypeError,ValueError):
            return None
    byte_addressed=number(root.findtext("addressUnitBits"))==8
    def registers(container,prefix,base,access,size):
        for element in container:
            if element.tag not in ("cluster","register"):
                continue
            ids=names(element)
            step=number(element.findtext("dimIncrement"))
            offset=number(element.findtext("addressOffset"))
            valid=base is not None and offset is not None and (len(ids)==1 or step is not None)
            current_access=(element.findtext("access") or access).strip()
            current_size=number(element.findtext("size")) if element.find("size") is not None else size
            for ordinal,name in enumerate(ids):
                address=base+offset+ordinal*(step or 0) if valid else None
                key=prefix+name
                if element.tag=="cluster":
                    yield from registers(element,key+".",address,current_access,current_size)
                else:
                    attributes={}
                    if address is not None and 0<=address<2**64:
                        attributes["peripheralRelativeByteOffset"]=address
                    if current_size and 0<current_size<2**32:
                        attributes["registerSizeBits"]=current_size
                    if current_access:
                        attributes["registerAccess"]=current_access
                    yield key,attributes
    target.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage=Path(tmp)/"shards"
        stage.mkdir()
        for ip in root.findall("peripherals/peripheral"):
            container=ip.find("registers")
            if ip.get("derivedFrom") or container is None:
                continue
            name=ip.findtext("name").strip()
            access=ip.findtext("access") or root.findtext("access","")
            size=number(ip.findtext("size") or root.findtext("size"))
            locations={}
            for key,attributes in registers(container,"",0 if byte_addressed else None,access,size):
                # Separate declarations may reuse a name while exposing different fields.
                # A shared register key cannot locate either field's containing register.
                locations[key]=None if key in locations else attributes
            locations={key:value for key,value in locations.items() if value}
            write_json(stage/f"{manifest['peripherals'][name]}.json",locations)
        try:
            stage.rename(target)
        except OSError:
            if not target.is_dir():
                raise


def register(source, catalog):
    data = source.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    dest = catalog / digest
    catalog.mkdir(parents=True, exist_ok=True)
    if not dest.is_dir():
        root = ET.fromstring(data)
        device = root.findtext("name", "").strip()
        if root.tag != "device" or not re.fullmatch(r"[A-Za-z0-9_-]+", device):
            raise ValueError("unsupported SVD device")
        with tempfile.TemporaryDirectory(dir=catalog) as tmp:
            stage = Path(tmp) / "snapshot"
            stage.mkdir()
            mapping, aliases = {}, {}
            for peripheral in root.findall("peripherals/peripheral"):
                name, = names(peripheral)
                if name in mapping or name in aliases:
                    raise ValueError("duplicate peripheral " + name)
                if base := peripheral.get("derivedFrom"):
                    if any(c.tag not in ("name", "description", "groupName", "baseAddress", "alternatePeripheral", "interrupt") for c in peripheral):
                        raise ValueError("unsupported peripheral override on " + name)
                    aliases[name] = base
                    continue
                shard = len(mapping)
                result = {}
                registers = peripheral.find("registers")
                if registers is not None:
                    fields(registers, "", peripheral.findtext("access", root.findtext("access")), result)
                write_json(stage / f"{shard}.json", result)
                mapping[name] = shard
            for name in aliases:
                base, seen = name, set()
                while base in aliases:
                    if base in seen:
                        raise ValueError("cyclic inheritance at " + base)
                    seen.add(base)
                    base = aliases[base]
                mapping[name] = mapping[base]
            write_json(stage / "index.json", dict(device=device, peripherals=mapping))
            (stage / "original.svd").write_bytes(data)
            (stage / "digest").write_text(digest, encoding="ascii")
            try:
                stage.rename(dest)
            except OSError:
                if not dest.is_dir():
                    raise
    manifest = json.loads((dest / "index.json").read_text(encoding="utf8"))
    index_access_origins(data,catalog,digest,manifest)
    index_register_locations(data,catalog,digest,manifest)
    index_peripheral_addresses(data,catalog,digest)
    device = manifest["device"]
    active_dir = catalog / "active"
    active_dir.mkdir(exist_ok=True)
    pointer = active_dir / device
    try:
        os.link(dest / "digest", pointer)
    except FileExistsError:
        pass
    return dict(device=device, source="svd:sha256:" + digest,
                active=pointer.read_text(encoding="ascii") == digest, peripherals=len(manifest["peripherals"]))


def registration_status(info):
    """A database publication supersedes the catalog's initial filesystem pointer."""
    psql = os.environ.get("ET_KERNEL_REGISTRY_PSQL")
    if not psql:
        return info
    if not Path(psql).is_file():
        return dict(info, active_basis="offline_catalog_default")
    query = r"""SELECT to_regclass('et_svd_binding') IS NOT NULL AS configured \gset
\if :configured
SELECT coalesce((SELECT source=:'ref' FROM et_svd_binding WHERE active AND device=:'device'),:'initial'::boolean)
       AND et_allowed(NULL,:'ref');
\else
SELECT :'initial'::boolean;
\endif
"""
    result = subprocess.run([psql,"-XAtq","-v","ON_ERROR_STOP=1","-v","ref="+info["source"],
        "-v","device="+info["device"],"-v","initial="+str(info["active"])],input=query,
        capture_output=True,text=True)
    if result.returncode==2:
        return dict(info, active_basis="offline_catalog_default")
    if result.returncode or result.stdout.strip() not in ("t","f"):
        raise RuntimeError(result.stderr or "database returned no publication state")
    return dict(info, active=result.stdout.strip()=="t",active_basis="database")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: register-svd FILE")
    print(json.dumps(registration_status(register(Path(sys.argv[1]), Path(os.environ["ET_KERNEL_SVD_DIR"])))))
