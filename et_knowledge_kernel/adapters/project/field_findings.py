"""Bridge original field evidence into the kernel. Agent output is never an authority channel."""
import hashlib
import json
from pathlib import Path
from uuid import UUID


def digest(data):
    return hashlib.sha256(data).hexdigest()


def matches_instance(scope_name, family, number):
    name, family = scope_name.casefold(), family.casefold()
    if not family or type(number) is not int or number < 0:
        return False
    if name == family:
        return number == 0
    return name in (family + str(number), family + "_" + str(number))


def scoped_ref(original, scope, criterion=None):
    identity = {k:v for k,v in scope.items() if k not in ("positive","negative")}
    if criterion is not None:
        identity = {"scope":identity, "criterion":criterion}
    encoded = json.dumps(identity,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
    return original+"/scope-sha256:"+digest(encoded)


def board_record(binding, reads):
    root = Path(binding["archive"]).resolve(strict=True)
    relative = binding["case_path"]
    case = (root / relative).resolve(strict=True)
    if not case.is_relative_to(root):
        raise ValueError("case outside the trusted run directory")
    paths = [root/"session.json",case/"result.json",case/"command_trace.jsonl"]
    data = [p.read_bytes() for p in paths]
    fingerprints = [digest(raw) for raw in data]
    if not all(any(Path(p).name == source.name and any(r.get("sha256")==sha for r in ranges)
                   for p,ranges in reads.items()) for source,sha in zip(paths,fingerprints)):
        return None
    session, result = map(json.loads,data[:2])
    trace = [json.loads(line) for line in data[2].splitlines() if line.strip()]
    meta, summary = session["metadata"], result["trace"]
    run_id = str(UUID(session["run_id"]))
    runtime = result["runtime"]
    definition = result["definition"]
    encoded = json.dumps(definition,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
    criterion = binding["criterion"]
    scope = binding["scope"]
    commands = [row for row in trace if row["service_id"] == binding["service_id"]]
    family = result["ip_id"]
    # A PASS can license only predicates asserted by this version of the test.
    # A FAIL in a multi-assertion case cannot identify which predicate failed.
    if not (type(binding["passing_outcome"]) is bool and meta["hardware"] is True and meta["selftest"] is False and meta["collect_only"] is False
            and meta["target"] == "dut" and meta["lane"] == binding["lane"] == scope["platform"]
            and runtime["chip_id"].casefold() == scope["chip"].casefold()
            and runtime["firmware_build_id"] == scope["conditions"]["firmware"]
            and result["status"] == "PASS" and result.get("error") is None
            and run_id == result["run_id"] and result["case_id"] == binding["case_id"]
            and definition["ip_id"] == family and matches_instance(scope["instance"],family,binding["instance_id"])
            and definition["complete"] is True and digest(encoded) == binding["definition_sha256"]
            and criterion in definition["method_steps"] and result["case_run_id"] == binding["case_run_id"]
            and commands and all(row["instance_id"] == binding["instance_id"] and
                                 row["command_name"].partition(".")[0].casefold() == family.casefold() for row in commands)
            and len(trace) == summary["command_count"] and summary["error_count"] == 0
            and all(row["status"] == "OK" and row["scope"] == result["case_run_id"] for row in trace)):
        return None
    ref = scoped_ref("board-run:"+run_id+"/"+result["case_run_id"]+"#"+scope["predicate"], scope, criterion)
    quote = json.dumps(dict(case=result["case_run_id"],status="PASS",criterion=criterion,
                            run_id=run_id,case_path=Path(relative).as_posix(),sha256=dict(zip((p.name for p in paths),fingerprints))),
                       ensure_ascii=False,sort_keys=True)
    return dict(scope=scope,source_ref=ref,quote=quote,outcome=binding["passing_outcome"])


def human_record(binding, task):
    # The authenticated UI/host supplies the signed-off selection independently of the model.
    event = binding["confirmation"]
    if event["message_sha256"] != digest(task.encode()) or not event["author"].strip():
        return None
    start,end = event["span"]
    if not 0 <= start < end <= len(task):
        return None
    quote = task[start:end]
    scope = binding["scope"]
    values = {scope["positive"]:True,scope["negative"]:False}
    if quote not in values:
        return None
    return dict(scope=scope,source_ref=scoped_ref("human-confirmation:"+str(UUID(event["id"]))+"/"+event["author"],scope),
                quote=quote,outcome=values[quote])


def handoff(config, reads, task, open_kernel, output):
    results = []
    for index,binding in enumerate(config.get("field_sources",[])):
        try:
            kind = binding["kind"]
            if kind == "hardware":
                packet = board_record(binding, reads)
            elif kind == "human":
                packet = human_record(binding,task)
            else:
                raise ValueError("unknown field source")
            if packet is None:
                results.append(dict(status="unverified_finding",kind=kind))
                continue
            # This is a private transport owned by the application. It is never a model tool.
            folder = output/("field-"+str(index))
            folder.mkdir()
            transport = open_kernel(binding["kernel"]+["attestor-"+kind],folder)
            try:
                result = transport.ask("attest_finding",**packet)
            finally:
                transport.close()
            results.append({"kind":kind,"source_ref":packet["source_ref"],**result})
        except (OSError, ValueError, TypeError, IndexError, KeyError, RuntimeError, TimeoutError) as exc:
            results.append(dict(status="unverified_finding",detail=str(exc)))
    return results
