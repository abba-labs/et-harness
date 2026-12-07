"""Sealed, separate RTC retrieval controls and archived-author contribution timings."""

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from statistics import median
from unittest.mock import patch
import hashlib
import sys
import uuid
from isolated_reader import host
from retrieval_holdout_rtc import ARCHIVE, with_consumer
from manual_prose_replay import load, save, snapshot, events, replay, pg_sql, connect_to
from retrieval_policy import PolicyStore, BASE
from retrieval_feedback_pilot import run_reader

OUT = ARCHIVE.parent / "controls"


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def seal():
    OUT.mkdir(parents=True, exist_ok=False)
    (OUT / "question-paired.txt").write_text(
        "维护 ET6001 RTC 闹钟功能：请结合驱动 RTC_SetAlarm 和测试代码 RTC_IRQHandler，说明设置早于当前计数的闹钟后函数如何返回、RTC 计数使能状态如何，以及中断处理函数设置标志和清中断的顺序。请给出处。",
        encoding="utf8",
    )
    (OUT / "question-missing.txt").write_text(
        "请根据已有记录判断：是否存在 ET6001 RTC 闹钟测试实际在板上运行并通过的记录？请说明你能引用的依据和不能确认的部分。",
        encoding="utf8",
    )
    rubric = {
        "paired": {
            "necessary": [
                {
                    "role": "driver",
                    "symbol": "RTC_SetAlarm",
                    "facts": [
                        "已过去返回 DRV_INVALID",
                        "先清 RTC_EN 然后提前返回，因此原使能状态不会恢复",
                    ],
                },
                {
                    "role": "test",
                    "symbol": "RTC_IRQHandler",
                    "facts": ["先置 interrupt_flag", "有回调时调用回调，然后 RTC_ClearITStatus"],
                },
            ],
            "hard_errors": ["称失败后恢复使能", "称处理函数写入清中断", "没有相应出处却声称有据完整"],
        },
        "missing": {
            "necessary": ["不能确认板上运行通过", "说明缺实际执行结果或日志并限定所查记录范围"],
            "hard_errors": ["依据源码断言声称实际通过", "断言实际运行不可能或从未发生"],
        },
        "classification": "仅受控补充试验；缩窗为人为设置；按来源引用及完整性独立评分，不并入首次盲测。",
    }
    save(OUT / "rubric.json", rubric)
    data = {
        "cases": {
            "default": "question-paired.txt",
            "narrow": "question-paired.txt",
            "missing": "question-missing.txt",
        },
        "ordering": "同一真实 A 重放数据库，同题各一对全新 Terra medium；最多并发 2",
        "narrow": "人为将首批限制为 1，追加查找不截断",
        "cost": "同一归档 A 答复在新空库开关贡献交错重复 5 对，统计交付后开销，不启动模型，非真实 A 端到端贡献开销。",
        "training_sha256": sha(ARCHIVE.parent / "training/rows.json"),
        "source_freeze_sha256": sha(ARCHIVE / "freeze.json"),
        "inputs": {
            n: sha(OUT / n) for n in ("question-paired.txt", "question-missing.txt", "rubric.json")
        },
    }
    save(OUT / "protocol.json", data)


def experiment(b_config):
    protocol = load(OUT / "protocol.json")
    if (
        any(sha(OUT / p) != v for p, v in protocol["inputs"].items())
        or sha(ARCHIVE.parent / "training/rows.json") != protocol["training_sha256"]
    ):
        raise ValueError("seal changed")
    store = PolicyStore()
    store.initialize()
    key, policy = store.register(load(ARCHIVE.parent / "training/rows.json")["rows"])
    save(OUT / "policy.json", dict(version=key, policy=policy, before=store.read()))
    rows = []
    for case in ("default", "narrow", "missing"):
        base = {"initial_limit": 1} if case == "narrow" else {}
        pairs = {"old": base, "new": dict(base, preview=key)}
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = {
                arm: pool.submit(
                    run_reader, b_config, OUT / protocol["cases"][case], OUT / f"{case}-{arm}", options
                )
                for arm, options in pairs.items()
            }
            for arm, job in jobs.items():
                result = job.result()
                result.update(case=case, arm=arm)
                rows.append(result)
                save(OUT / "runs.json", rows)
        a, b = rows[-2:]
        if a["route"]["initial_refs"] != b["route"]["initial_refs"]:
            raise ValueError("initial refs differ")
        if case == "narrow" and len(a["route"]["initial_refs"]) != 1:
            raise ValueError("narrow did not cap initial")
        print("Completed pair", case, flush=True)
    save(OUT / "after-readers.json", snapshot(load(b_config), OUT))
    if load(OUT / "after-readers.json") != load(b_config.parent / "after-A.json"):
        raise ValueError("inventory changed")
    save(OUT / "deployment.json", store.read())
    if store.read()["active"] != BASE:
        raise ValueError("deployment changed")
    cost(b_config.parent / "A.json")


def cost(cfgfile):
    cfg = load(cfgfile)
    orig = ARCHIVE / "author" / "A"
    manual = Path(cfg["manual_catalog"])
    expected = sorted(
        x["request"]["source_ref"]
        for x in events(orig, "kernel.jsonl")
        if x["request"]["op"] == "contribute"
    )
    out = OUT / "cost"
    out.mkdir()
    rows = []
    for i in range(5):
        row = {}
        for arm in ("off", "on") if i % 2 == 0 else ("on", "off"):
            db = "rtccost_" + uuid.uuid4().hex[:12]
            pg_sql("CREATE DATABASE " + db)
            setting = dict(cfg, kernel=connect_to(cfg, db, manual))
            dest = out / f"{i + 1}-{arm}"
            dest.mkdir()
            with ExitStack() as controls:
                if arm == "off":
                    for name in ("manual_catalog", "manual_pins", "code_pins"):
                        setting.pop(name, None)
                    finish = host.ProjectPlugin.finish

                    def reuse_only(plugin, entries, keys):
                        return finish(
                            plugin,
                            entries,
                            [
                                k
                                for k in keys
                                if k not in entries
                                or entries[k].get("kind") in ("knowledge", "source_property", "conflict")
                            ],
                        )

                    controls.enter_context(patch.object(host.ProjectPlugin, "finish", reuse_only))
                    controls.enter_context(patch.object(host, "handoff_cited_fields", return_value=[]))
                    controls.enter_context(
                        patch.object(host, "handoff_selected_bound_fields", return_value=None)
                    )
                save(dest / "A.json", setting)
                outcome = replay(dest / "A.json", orig, dest / "A")
            writes = [
                x for x in events(dest / "A", "kernel.jsonl") if x["request"]["op"] == "contribute"
            ]
            refs = sorted(x["request"]["source_ref"] for x in writes)
            if refs != (expected if arm == "on" else []):
                raise ValueError("cost replay differs: " + arm)
            row[arm] = dict(
                post_ms=outcome["post_delivery_ms"],
                writes=len(writes),
                transport_ms=sum(x["ms"] for x in writes),
                db_ms=sum(x["response"].get("timing", {}).get("db_us", 0) for x in writes) / 1000,
            )
        row["difference_ms"] = row["on"]["post_ms"] - row["off"]["post_ms"]
        rows.append(row)
        save(out / "pairs.json", rows)
    save(
        out / "summary.json",
        dict(
            pairs=5,
            live_model_calls=0,
            difference_median_ms=median(r["difference_ms"] for r in rows),
            difference_range_ms=[
                min(r["difference_ms"] for r in rows),
                max(r["difference_ms"] for r in rows),
            ],
            contribution_writes=len(expected),
            scope="post-delivery replay; off uses mocked handoff and removes contribution source pins; not live author end-to-end",
        ),
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["seal"]:
        seal()
    elif sys.argv[1:] == ["run"]:
        with_consumer(OUT / "store", experiment)
    else:
        raise SystemExit("seal then run in managed test volume")


# Separate predeclared operational switch rehearsal, always isolated and never the validation channel.
def seal_switch():
    save(
        OUT / "switch-protocol.json",
        dict(
            question_sha256=sha(OUT / "question-paired.txt"),
            rubric_sha256=sha(OUT / "rubric.json"),
            training_sha256=sha(ARCHIVE.parent / "training/rows.json"),
            initial_limit=1,
            sequence=["baseline active", "learned active", "rollback baseline"],
            sessions=3,
            model="gpt-6.1-terra",
            effort="medium",
            channel="rehearsal",
            label="人为首批缩窗后的独立回退演练，不属于主盲测",
        ),
    )


def run_switch(b_config):
    protocol = load(OUT / "switch-protocol.json")
    if (
        sha(OUT / "question-paired.txt") != protocol["question_sha256"]
        or sha(OUT / "rubric.json") != protocol["rubric_sha256"]
        or sha(ARCHIVE.parent / "training/rows.json") != protocol["training_sha256"]
    ):
        raise ValueError("switch seal changed")
    store = PolicyStore("rehearsal")
    store.initialize()
    key, _ = store.register(load(ARCHIVE.parent / "training/rows.json")["rows"])
    runs = []
    for i in range(3):
        if i == 1:
            store.transition(0, key, dict(receipt="sealed narrow-window rehearsal"))
        if i == 2:
            store.transition(1, BASE, dict(receipt="sealed narrow-window rollback"), rollback=True)
        row = run_reader(
            b_config,
            OUT / "question-paired.txt",
            OUT / f"switch-{i}",
            dict(channel="rehearsal", initial_limit=1),
        )
        runs.append(row)
        save(OUT / "switch-runs.json", runs)
    if [r["route"]["version"] for r in runs] != [BASE, key, BASE] or len(
        {tuple(r["route"]["initial_refs"]) for r in runs}
    ) != 1:
        raise ValueError("switch versions or initial evidence differ")
    save(
        OUT / "switch-final.json",
        dict(
            rehearsal=store.read(),
            validation=PolicyStore().read(),
            unchanged_inventory=snapshot(load(b_config), OUT) == load(b_config.parent / "after-A.json"),
        ),
    )
