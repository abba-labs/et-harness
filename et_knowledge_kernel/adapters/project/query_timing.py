"""Observe CLI events at the host boundary. Offsets are monotonic milliseconds since dispatch."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import json
import subprocess
from time import perf_counter


def collect_host(command, out, started, timeout=360, on_event=None, stdin=None):
    def drain(stream, raw, timeline):
        observer_error = None
        for number,line in enumerate(stream):
            offset = round((perf_counter()-started)*1000,2)
            raw.write(line)
            if line.strip():
                timeline.write(json.dumps({"line":number,"ms":offset})+"\n")
                if on_event is not None and observer_error is None:
                    try:
                        on_event(line)
                    except Exception as exc:
                        observer_error = exc
        if observer_error is not None:
            raise observer_error

    source = (out/"user.txt").open("rb") if stdin is None else nullcontext(stdin)
    with source as task, (out/"host.stderr").open("wb") as err, \
         (out/"host.jsonl").open("wb",buffering=0) as raw, \
         (out/"host-timing.jsonl").open("w",encoding="utf8",buffering=1) as timeline, \
         subprocess.Popen(command,stdin=task,stdout=subprocess.PIPE,stderr=err) as proc:
        with ThreadPoolExecutor(max_workers=1) as pool:
            capture = pool.submit(drain,proc.stdout,raw,timeline)
            try:
                rc = proc.wait(timeout=timeout)
            except BaseException:
                proc.kill()
                proc.wait()
                raise
            finally:
                capture.result()
                proc.stdout.close()
        if rc:
            raise subprocess.CalledProcessError(rc,command)


def host_phases(host, offsets, initial_keys, cited, host_ms=None):
    if len(host)!=len(offsets):
        return {"timing_status":"incomplete_event_trace"}
    required = set(cited)
    available = set(initial_keys)
    ready = 0 if required and required <= available else None
    first_tool = final = turn_start = turn_end = None
    pending = set()
    groups = 0
    for event,stamp in zip(host,offsets,strict=True):
        item = event.get("item",{})
        phase = event["type"]
        at = stamp["ms"]
        if phase=="turn.started" and turn_start is None:
            turn_start = at
        if phase=="turn.completed":
            turn_end = at
        if phase=="item.completed" and item.get("type")=="agent_message":
            final = at
        if item.get("server")!="project_knowledge" or item.get("tool")!="search":
            continue
        if phase=="item.started":
            groups += int(not pending)
            pending.add(item["id"])
            if first_tool is None:
                first_tool = at
        if phase=="item.completed":
            pending.discard(item["id"])
            for part in (item.get("result") or {}).get("content",[]):
                if part.get("type")=="text" and not (item.get("result") or {}).get("isError"):
                    try:
                        payload = json.loads(part.get("text",""))
                    except json.JSONDecodeError:
                        continue
                    if isinstance(payload,dict) and isinstance(payload.get("records"),dict):
                        available.update(payload["records"])
            if ready is None and required and required <= available:
                ready = at
    return dict(first_tool_start_ms=first_tool,search_groups=groups,cited_evidence_ready_ms=ready,
                final_message_ms=final,evidence_to_final_ms=round(final-ready,2)
                if ready is not None and final is not None and final>=ready else None,
                turn_started_ms=turn_start,turn_completed_ms=turn_end,
                turn_complete_to_host_return_ms=round(host_ms-turn_end,2)
                if host_ms is not None and turn_end is not None else None)
