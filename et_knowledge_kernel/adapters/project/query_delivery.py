"""Validated knowledge answers and their client-visible session save receipts."""
import json
import sys
from time import perf_counter
from fact_answer import source_answer, explicitly_requested_fields, requires_measurement, writable_control
from registered_search import restore_access_origin


def checked_answer(response, out, *, explain_code=None):
    if not isinstance(response,dict):
        raise ValueError("Invalid query outcome")
    status, answer, evidence = (response.get(k) for k in ("status","answer","evidence"))
    if (status not in ("answered","clarification","insufficient") or not isinstance(answer,str)
            or not answer.strip() or not isinstance(evidence,list) or not all(isinstance(k,str) for k in evidence)
            or (status=="answered" and not evidence)):
        raise ValueError("Invalid query outcome")
    records = {}
    path = out/"search.jsonl"
    if evidence and path.exists():
        with path.open(encoding="utf8") as stream:
            for line in stream:
                if line.strip():
                    records.update(json.loads(line)["records"])
    if any(k not in records for k in evidence):
        raise ValueError("Unverified evidence key")
    question = out/"user.txt"
    question = question.read_text(encoding="utf8") if question.exists() else ""
    cfg_path=out/"query-config.json"
    cfg=json.loads(cfg_path.read_text(encoding="utf8")) if cfg_path.is_file() else {}
    if explain_code is None:
        explain_code = cfg.get("feedback_code_flow_preview") is True
    for key in evidence:
        restore_access_origin(cfg,key,records[key])
    # An agent's search is not a project selection by the user. With several
    # possible modules, bind the object before presenting one as the answer.
    context_path=out/"context.json"
    if status=="answered" and len(cfg.get("peripherals",{}))>1 and context_path.is_file():
        context=json.loads(context_path.read_text(encoding="utf8"))
        if (not context.get("records_selected_by") and not context.get("explicit_nodes")
                and not context.get("host_selected_node") and not context.get("history")
                and all(str(records[k].get("ref","")).startswith("svd:sha256:") for k in evidence)
                and not any(k.rsplit(".",1)[-1].lower() in question.lower() for k in evidence)):
            status,answer,evidence="clarification","你指的是哪个外设或寄存器字段？",[]
    if status=="clarification" and evidence and all(
            str(records[k].get("ref","")).startswith("svd:sha256:") for k in evidence):
        choices=list(dict.fromkeys(records[k]["ref"].partition("#")[2] for k in evidence))
        answer="你指的是哪个外设或字段？本轮找到的候选有 "+"、".join(choices)+"。"
        evidence=[]
    if requires_measurement(question) and evidence and all(
            str(records[k].get("ref","")).startswith("svd:sha256:") and not records[k].get("update")
            and "confidence" not in records[k] for k in evidence):
        status,evidence="insufficient",[]
    matched = explicitly_requested_fields(question,evidence,records) if status=="answered" else None
    if matched is None and status=="answered":
        matched=writable_control(question,evidence,records)
    if matched==[]:
        status,answer,evidence="insufficient","本轮引用未能唯一对应问题指定的字段。",[]
    else:
        if matched is not None:
            evidence = matched
        status,answer = source_answer(status,answer,evidence,records,question,explain_code=explain_code)
    refs = {k:records[k].get("ref",records[k].get("members")) for k in evidence}
    nodes = {k:records[k]["node"] for k in evidence}
    return dict(answer=answer,status=status,evidence=evidence,refs=refs), nodes


class QueryDelivery:
    def __init__(self,out,start,stream_events=False):
        self.out = out
        self.start = start
        self.stream_events = stream_events
        self.interactive = not stream_events and sys.stdout.isatty()
        self.preview = None
        self.base_revision = None
        self.preview_ms = None
        self.preview_check_ms = None
        self.active = False
        self.turn_failed = False
        self.message = None

    def emit(self,state,**payload):
        event = dict(state=state,elapsed_ms=round((perf_counter()-self.start)*1000,2),**payload)
        line = json.dumps(event,ensure_ascii=False)
        with (self.out/"delivery.jsonl").open("a",encoding="utf8") as stream:
            stream.write(line+"\n")
        try:
            self.display(state,event)
        except BrokenPipeError:
            pass
        return event["elapsed_ms"]

    def display(self,state,event):
        if self.stream_events:
            # ASCII JSON is valid UTF-8 even on Windows pipes using a legacy code page.
            text = json.dumps(event,ensure_ascii=True)
        elif self.interactive and state=="preview":
            text = "[引用已校验，等待保存]\n"+event["answer"]
        elif self.interactive and state=="failed":
            text = "[本轮未保存] "+event["error"]
        elif state=="committed":
            if self.interactive and self.preview is not None:
                text = f"[会话已保存，第 {event['revision']} 轮]"
            else:
                text = event["answer"]
        else:
            return
        try:
            print(text,flush=True)
        except UnicodeEncodeError as exc:
            # Keep a legacy pipe in its declared encoding; the saved answer is UTF-8.
            print(text.encode(exc.encoding,errors="backslashreplace").decode(exc.encoding),flush=True)

    def observe(self,raw):
        event = json.loads(raw)
        kind = event.get("type")
        if kind=="turn.failed":
            self.turn_failed = True
            self.active = False
            self.message = None
        elif self.preview is not None or self.turn_failed:
            return
        elif kind=="turn.started":
            self.active = True
            self.message = None
        elif self.active and kind=="item.completed" and event.get("item",{}).get("type")=="agent_message":
            self.message = event["item"].get("text")
        elif self.active and kind=="turn.completed":
            self.active = False
            if isinstance(self.message,str):
                try:
                    started = perf_counter()
                    candidate,_ = checked_answer(json.loads(self.message),self.out)
                except (ValueError,KeyError,TypeError):
                    return
                finally:
                    self.preview_check_ms = round((perf_counter()-started)*1000,2)
                self.preview_ms = self.emit("preview",base_revision=self.base_revision,**candidate)
                self.preview = candidate
