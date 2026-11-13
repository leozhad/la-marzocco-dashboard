"""Tests for the collector's grinder feed.

The two properties that matter most:
* the feature flag fully controls what is published, and
* nothing in this module can break the main dashboard.
"""
import datetime as dt
import os
import sys
import unittest
from decimal import Decimal
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import grinder_feed as feed  # noqa: E402

NOW = dt.datetime(2026, 11, 20, 12, tzinfo=dt.UTC).timestamp()


class FakeStore:
    """Dict-backed stand-in for feed.Store, holding Decimals like DynamoDB."""

    def __init__(self, items=None):
        self.items = {k: feed.to_dynamo(v) for k, v in (items or {}).items()}
        self.puts = 0

    def get(self, sk):
        return feed.plain(self.items.get(sk, {}))

    def put(self, item):
        self.puts += 1
        self.items[item["sk"]] = feed.to_dynamo(item)

    def newest(self, prefix):
        keys = sorted(k for k in self.items if k.startswith(prefix))
        return feed.plain(self.items[keys[-1]]) if keys else None

    def since(self, prefix, since_key):
        keys = sorted(k for k in self.items if k.startswith(prefix) and k >= since_key)
        return [feed.plain(self.items[k]) for k in keys]


def shot(t_ms, seconds=28.0, yield_g=36.0):
    return {"time": t_ms, "extraction_seconds": seconds, "dose_value": yield_g,
            "dose_mode": "MassType", "dose_index": "DoseA", "target_temperature_f": 203.0}


def grind(utc, mm, dose=18.0, n=1):
    return {"observed_utc": utc, "source": "shotlog", "shots_total": 2000 + n,
            "recipe": 1, "target_g": 18.0, "measured_g": dose, "grind_s": 3.6,
            "disc_mm": mm}


def flag(value):
    return mock.patch.dict(os.environ, {"GRINDER_FEATURE_ENABLED": value})


class FlagTests(unittest.TestCase):
    def test_off_publishes_nothing_at_all(self):
        # Not even a features key: nothing in the public snapshot hints at the feature.
        with flag("false"):
            out = feed.attach({"recent_shots": []}, store=FakeStore(), shot_store=FakeStore(), now=NOW)
        self.assertNotIn("grinder", out)
        self.assertNotIn("features", out)

    def test_flag_defaults_to_off(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(feed.feature_enabled())

    def test_only_the_word_true_enables_it(self):
        for value, expected in (("true", True), ("TRUE", True), ("1", False),
                                ("yes", False), ("", False)):
            with flag(value):
                self.assertEqual(feed.feature_enabled(), expected, value)

    def test_on_publishes_the_section(self):
        with flag("true"):
            out = feed.attach({"recent_shots": []}, store=FakeStore(), shot_store=FakeStore(), now=NOW)
        self.assertTrue(out["features"]["grinder"])
        self.assertTrue(out["grinder"]["available"])
        self.assertIn("advice", out["grinder"])

    def test_history_is_persisted_even_with_the_flag_off(self):
        # Shot history must start accumulating before the bridge exists.
        main, shots = FakeStore(), FakeStore()
        with flag("false"):
            feed.attach({"recent_shots": [shot(1794000000000)]}, store=main, shot_store=shots, now=NOW)
        self.assertIn("shot#1794000000000", shots.items)
        self.assertEqual(main.items, {})  # never written to the bags/targets partition


class SafetyTests(unittest.TestCase):
    """Failures in the grinder path must never escape into the dashboard."""

    def test_store_failure_during_persistence_is_contained(self):
        shots = FakeStore()
        shots.newest = mock.Mock(side_effect=RuntimeError("dynamo down"))
        with flag("false"):
            out = feed.attach({"recent_shots": [shot(1)]}, store=FakeStore(), shot_store=shots, now=NOW)
        self.assertNotIn("grinder", out)

    def test_store_failure_while_building_is_contained_and_not_leaked(self):
        store = FakeStore()
        store.since = mock.Mock(side_effect=RuntimeError("secret internal detail"))
        with flag("true"):
            out = feed.attach({"recent_shots": []}, store=store, shot_store=FakeStore(), now=NOW)
        self.assertEqual(out["grinder"], {"available": False})
        self.assertNotIn("secret internal detail", str(out))  # data.json is public

    def test_no_table_configured(self):
        with flag("true"), mock.patch.dict(os.environ, {"LOG_TABLE_NAME": ""}):
            out = feed.attach({"recent_shots": []}, now=NOW)
        self.assertEqual(out["grinder"], {"available": False})

    def test_machine_data_is_otherwise_untouched(self):
        data = {"recent_shots": [], "machine_info": {"name": "Espresso Replicator"}}
        with flag("true"):
            out = feed.attach(data, store=FakeStore(), shot_store=FakeStore(), now=NOW)
        self.assertEqual(out["machine_info"], {"name": "Espresso Replicator"})


class PersistTests(unittest.TestCase):
    def test_only_new_shots_are_written(self):
        store = FakeStore({"shot#1794000000000": {"sk": "shot#1794000000000",
                                                  "time": 1794000000000}})
        written = feed.persist_shots(store, [shot(1794000000000), shot(1794000500000)])
        self.assertEqual(written, 1)

    def test_steady_state_writes_nothing(self):
        store = FakeStore()
        shots = [shot(1794000000000 + i * 1000) for i in range(5)]
        feed.persist_shots(store, shots)
        before = store.puts
        self.assertEqual(feed.persist_shots(store, shots), 0)
        self.assertEqual(store.puts, before)

    def test_floats_are_stored_as_decimals(self):
        store = FakeStore()
        feed.persist_shots(store, [shot(1794000000000, seconds=28.7)])
        self.assertIsInstance(store.items["shot#1794000000000"]["extraction_seconds"], Decimal)

    def test_shot_keys_sort_chronologically(self):
        self.assertLess(feed.shot_key(999_999_999_999), feed.shot_key(1_000_000_000_000))


class SectionTests(unittest.TestCase):
    def state(self, **over):
        base = {"bags": [], "targets": {}, "status": {}, "grinds": [], "shots": []}
        base.update(over)
        return base

    def test_defaults_when_nothing_stored(self):
        s = feed.build_section(self.state(), NOW)
        self.assertEqual(s["targets"], {"ratio": 2.0, "time_s": 28.0})
        self.assertEqual(s["advice"]["status"], "insufficient_data")
        self.assertFalse(s["bridge_online"])

    def test_stored_targets_are_used(self):
        s = feed.build_section(self.state(targets={"ratio": 2.2, "time_s": 30}), NOW)
        self.assertEqual(s["targets"], {"ratio": 2.2, "time_s": 30.0})

    def test_bridge_online_reflects_heartbeat_age(self):
        fresh = feed.build_section(self.state(status={"observed_utc": NOW - 60}), NOW)
        stale = feed.build_section(self.state(status={"observed_utc": NOW - 7200}), NOW)
        self.assertTrue(fresh["bridge_online"])
        self.assertFalse(stale["bridge_online"])

    def test_grinds_are_stamped_with_the_bag_in_use(self):
        bags = [{"id": "b1", "name": "Sey", "roast_date": "2026-11-15",
                 "status": "active", "opened_utc": NOW - 86400}]
        s = feed.build_section(self.state(bags=bags, grinds=[grind(NOW - 3600, 0.026)]), NOW)
        self.assertEqual(s["recent_grinds"][0]["bag"], "b1")
        self.assertEqual(s["recent_grinds"][0]["days_off_roast"], 5)

    def test_recent_grinds_are_newest_first_and_capped(self):
        grinds = [grind(NOW - i * 3600, 0.026, n=i) for i in range(30)]
        s = feed.build_section(self.state(grinds=grinds), NOW)
        self.assertEqual(len(s["recent_grinds"]), feed.RECENT_GRINDS_SHOWN)
        times = [g["observed_utc"] for g in s["recent_grinds"]]
        self.assertEqual(times, sorted(times, reverse=True))

    def test_end_to_end_advice_from_stored_history(self):
        # Shots at two settings, each paired with the grind ~150 s before it.
        bags = [{"id": "b1", "name": "Sey", "status": "active", "opened_utc": NOW - 30 * 86400}]
        grinds, shots = [], []
        for i, (mm, seconds) in enumerate([(0.022, 34.0), (0.022, 33.6), (0.022, 34.1),
                                           (0.026, 29.2), (0.026, 28.9), (0.026, 29.4)]):
            t = NOW - (10 - i) * 3600
            grinds.append(grind(t, mm, n=i))
            shots.append(shot(int((t + 150) * 1000), seconds=seconds))
        s = feed.build_section(self.state(bags=bags, grinds=grinds, shots=shots), NOW)
        self.assertIn(s["advice"]["status"], ("ok", "on_target"))
        self.assertIsNotNone(s["advice"].get("sensitivity"))

    def test_dose_accuracy_is_computed_over_weighed_grinds_only(self):
        grinds = [grind(NOW - 100, 0.026, dose=18.1, n=1),
                  grind(NOW - 200, 0.026, dose=18.9, n=2),
                  dict(grind(NOW - 300, 0.026, n=3), measured_g=None)]
        s = feed.build_section(self.state(grinds=grinds), NOW)
        self.assertEqual(s["dose_within_02g_pct"], 50)

    def test_unknown_values_are_omitted_rather_than_null(self):
        s = feed.build_section(self.state(), NOW)
        self.assertNotIn("serial", s)
        self.assertNotIn("dose_within_02g_pct", s)


class ConversionTests(unittest.TestCase):
    def test_plain_round_trips(self):
        value = {"a": 1.5, "b": [2, 3.25], "c": {"d": 4}}
        self.assertEqual(feed.plain(feed.to_dynamo(value)), value)

    def test_integral_decimals_become_ints(self):
        self.assertIsInstance(feed.plain(Decimal("1794000000000")), int)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TargetProvenanceTest(unittest.TestCase):
    """Whether a target is the owner's choice or this module's fallback.

    Nothing distinguished the two, and no target had ever been saved, so advice
    was given against a 28 s default that had never been seen. The arithmetic
    was right and the premise was never examined; the payload now carries the
    distinction so the page can say so.
    """

    def _section(self, stored):
        state = {"bags": [], "targets": stored, "status": {}, "grinds": [], "shots": []}
        return feed.build_section(state, now=1_700_000_000.0)

    def test_nothing_saved_is_reported_as_chosen_by_nobody(self):
        section = self._section({})
        self.assertEqual(section["targets"], {"ratio": 2.0, "time_s": 28.0})
        self.assertEqual(section["targets_chosen"], {"ratio": False, "time_s": False})

    def test_a_saved_target_is_reported_as_chosen(self):
        section = self._section({"ratio": 2.2, "time_s": 36})
        self.assertEqual(section["targets"], {"ratio": 2.2, "time_s": 36.0})
        self.assertEqual(section["targets_chosen"], {"ratio": True, "time_s": True})

    def test_each_target_is_tracked_independently(self):
        section = self._section({"time_s": 36})
        self.assertEqual(section["targets"], {"ratio": 2.0, "time_s": 36.0})
        self.assertEqual(section["targets_chosen"], {"ratio": False, "time_s": True})

    def test_the_target_is_never_derived_from_the_shot_history(self):
        """A target taken from recent flow equals observed flow, so the advisor
        would report on_target forever. The fallback must stay a constant."""
        grinds = [{"observed_utc": 1_699_999_000 + i * 60, "source": "shotlog",
                   "shots_total": i, "target_g": 18.0, "measured_g": 18.0,
                   "disc_mm": 0.058} for i in range(6)]
        shots = [{"time": (1_699_999_030 + i * 60) * 1000, "extraction_seconds": 37.0,
                  "dose_value": 36.0} for i in range(6)]
        state = {"bags": [], "targets": {}, "status": {}, "grinds": grinds, "shots": shots}
        section = feed.build_section(state, now=1_700_000_000.0)
        self.assertEqual(section["targets"]["time_s"], 28.0,
                         "the fallback must not follow the 37 s shots")
        self.assertFalse(section["targets_chosen"]["time_s"])
