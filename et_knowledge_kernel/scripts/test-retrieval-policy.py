"""Regression tests for trial-only learning, projections of source coverage, and policy deployment."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "adapters/project"))
from retrieval_policy import BASE, PolicyStore, learn, observe_context, select_route


def sample(name, direct_ok, search_ok, *, hard=False):
    return dict(
        case_id=name,
        context="source_gap",
        direct_ok=direct_ok,
        search_ok=search_ok,
        search_hard=hard,
        evidence={"observation": name},
    )


class Learning(unittest.TestCase):
    def test_source_type_comes_from_provenance(self):
        task = "结合驱动和测试代码判断"
        entries = {"a": {"ref": "code:sha256:abc#chip.ip/driver/file.c/f", "text": "测试代码"}}
        self.assertEqual(observe_context(task, entries)["context"], "source_gap")
        entries["b"] = {"ref": "code:sha256:xyz#chip.ip/test/test.c/g"}
        self.assertEqual(observe_context(task, entries)["context"], "ordinary")

    def test_single_win_unknowns_or_duplicates_cannot_promote(self):
        first = sample("one", False, True)
        rows = [first, sample("unknown", None, False)]
        self.assertEqual(learn(rows)["actions"]["source_gap"], "direct")
        self.assertEqual(learn(rows)["comparison"]["source_gap"]["unknown"], 1)
        with self.assertRaises(ValueError):
            learn([first, first])

    def test_different_feedback_changes_the_learned_action(self):
        first = sample("one", False, True)
        self.assertEqual(learn([first, sample("two", True, True)])["actions"]["source_gap"], "search")
        self.assertEqual(learn([first, sample("two", True, False)])["actions"]["source_gap"], "direct")
        self.assertEqual(
            learn([first, sample("two", True, True, hard=True)])["actions"]["source_gap"], "direct"
        )

    def test_policy_off_the_managed_volume_is_rejected(self):
        with patch.dict(os.environ, {"ET_KERNEL_MANAGED_TRIAL": ""}):
            with self.assertRaises(ValueError):
                PolicyStore()


@unittest.skipUnless(
    os.environ.get("ET_KERNEL_MANAGED_TRIAL"), "requires a disposable PostgreSQL volume"
)
class Deployment(unittest.TestCase):
    def test_rejection_concurrency_and_rollback(self):
        store = PolicyStore()
        store.initialize()
        rows = [sample("one", False, True), sample("two", False, False)]
        key, _ = store.register(rows)
        self.assertEqual(store.register(rows)[0], key)
        with self.assertRaises(ValueError):
            store.transition(0, key, dict(receipt="failed-receipt", passed=False))
        self.assertEqual(store.read()["active"], BASE)
        self.assertTrue(select_route(store, dict(preview=key), "根据驱动", {}, True)["shadow"])
        self.assertEqual(select_route(store, {}, "目标不清楚", {}, False)["action"], "search")

        def promote():
            try:
                return store.transition(0, key, dict(receipt="test-fixture", passed=True))
            except ValueError:
                return None

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(list(pool.map(lambda _: promote(), range(2))), [1, None])
        self.assertEqual(store.read()["active"], key)
        self.assertEqual(store.transition(1, BASE, dict(receipt="test-rollback"), rollback=True), 2)
        self.assertEqual(store.read()["active"], BASE)
        self.assertEqual(PolicyStore("rehearsal").read()["generation"], 0)


if __name__ == "__main__":
    unittest.main()
