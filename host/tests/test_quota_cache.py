"""额度「最后一次刷新」缓存测试。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tm_source as tm  # noqa: E402


def provider(ok=True, left=80, key="antigravity", name="Antigravity"):
    return tm.QuotaProvider(
        key=key, name=name, plan="Pro",
        items=(tm.QuotaItem("Gem 5h", left, datetime.now(timezone.utc) + timedelta(hours=2)),),
        ok=ok,
    )


class QuotaCacheTests(unittest.TestCase):
    def test_last_known_values_are_restored_and_marked_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "quota.json"
            snap = tm.TmSnapshot()
            snap.all_quota = (provider(ok=True, left=80),)
            tm.apply_last_known_quota(snap, "hub.json", cache)
            self.assertTrue(cache.is_file())

            missing = tm.TmSnapshot()
            missing.all_quota = (provider(ok=False),)
            out = tm.apply_last_known_quota(missing, "hub.json", cache)
            got = out.all_quota[0]
            self.assertTrue(got.ok)
            self.assertTrue(got.stale)
            self.assertEqual(got.items[0].left, 80)

    def test_fresh_reading_wins_and_updates_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "quota.json"
            old = tm.TmSnapshot()
            old.all_quota = (provider(ok=True, left=80),)
            tm.apply_last_known_quota(old, "hub.json", cache)

            fresh = tm.TmSnapshot()
            fresh.all_quota = (provider(ok=True, left=45),)
            out = tm.apply_last_known_quota(fresh, "hub.json", cache)
            self.assertFalse(out.all_quota[0].stale)
            self.assertEqual(out.all_quota[0].items[0].left, 45)

    def test_absent_custom_provider_is_not_resurrected(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "quota.json"
            seeded = tm.TmSnapshot()
            seeded.all_quota = (provider(ok=True, key="opencode", name="OpenCode"),)
            tm.apply_last_known_quota(seeded, "hub.json", cache)

            empty = tm.TmSnapshot()
            out = tm.apply_last_known_quota(empty, "hub.json", cache)
            self.assertEqual(out.all_quota, ())

    def test_absent_default_provider_is_restored(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "quota.json"
            seeded = tm.TmSnapshot()
            seeded.all_quota = (provider(ok=True),)
            tm.apply_last_known_quota(seeded, "hub.json", cache)

            empty = tm.TmSnapshot()
            out = tm.apply_last_known_quota(empty, "hub.json", cache)
            self.assertEqual(out.all_quota[0].key, "antigravity")
            self.assertTrue(out.all_quota[0].stale)

    def test_provider_without_readings_stays_placeholder(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "quota.json"
            snap = tm.TmSnapshot()
            snap.all_quota = (tm.QuotaProvider(key="antigravity", name="Antigravity", plan="", ok=False),)
            out = tm.apply_last_known_quota(snap, "hub.json", cache)
            self.assertFalse(out.all_quota[0].ok)


if __name__ == "__main__":
    unittest.main()
