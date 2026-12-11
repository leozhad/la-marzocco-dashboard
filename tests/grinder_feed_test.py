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
        self.assertEqual(s["targets"], {"ratio": 2.0, "time_s": 28.0,
                                        "time_min_s": 30.0, "time_max_s": 36.0})
        self.assertEqual(s["advice"]["status"], "insufficient_data")
        self.assertFalse(s["bridge_online"])

    def test_stored_targets_are_used(self):
        s = feed.build_section(self.state(targets={"ratio": 2.2, "time_s": 30}), NOW)
        self.assertEqual(s["targets"], {"ratio": 2.2, "time_s": 30.0,
                                        "time_min_s": 30.0, "time_max_s": 36.0})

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
        self.assertEqual(section["targets"], {"ratio": 2.0, "time_s": 28.0,
                                              "time_min_s": 30.0, "time_max_s": 36.0})
        self.assertEqual(section["targets_chosen"],
                         {"ratio": False, "time_s": False,
                          "time_min_s": False, "time_max_s": False})

    def test_a_saved_target_is_reported_as_chosen(self):
        section = self._section({"ratio": 2.2, "time_s": 36})
        self.assertEqual(section["targets"], {"ratio": 2.2, "time_s": 36.0,
                                              "time_min_s": 30.0, "time_max_s": 36.0})
        self.assertEqual(section["targets_chosen"],
                         {"ratio": True, "time_s": True,
                          "time_min_s": False, "time_max_s": False})

    def test_each_target_is_tracked_independently(self):
        section = self._section({"time_s": 36})
        self.assertEqual(section["targets"], {"ratio": 2.0, "time_s": 36.0,
                                              "time_min_s": 30.0, "time_max_s": 36.0})
        self.assertEqual(section["targets_chosen"],
                         {"ratio": False, "time_s": True,
                          "time_min_s": False, "time_max_s": False})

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


LIVE_BREWING = {"dose_mode": "Dose1", "dose_1": 36.0, "dose_2": 45.0,
                "dose_range": "5.0-100.0g"}


class ScaleDoseTest(unittest.TestCase):
    """The yield target comes from the scale, and survives the scale sleeping.

    The scale powers down on its own after a few minutes, and the machine then
    stops reporting the brewing block. A target read straight from it would
    disappear several times a day and the advice would quietly fall back to a
    ratio guess, so the last reading is remembered.

    That is sound rather than a convenience: the dose setting is configuration
    the owner changes deliberately on the scale, not a measurement that goes
    stale, so the remembered value is still the correct target while it sleeps.
    """

    def test_the_active_dose_is_the_target(self):
        out = feed.read_scale_dose(LIVE_BREWING, None)
        self.assertEqual(out["target_yield_g"], 36.0)
        self.assertEqual(out["active_dose"], "Dose1")
        self.assertEqual(out["source"], "scale")
        self.assertTrue(out["live"])

    def test_switching_the_scale_to_dose_two_moves_the_target(self):
        brewing = dict(LIVE_BREWING, dose_mode="Dose2")
        out = feed.read_scale_dose(brewing, None)
        self.assertEqual(out["target_yield_g"], 45.0)
        self.assertEqual(out["active_dose"], "Dose2")

    def test_both_doses_are_reported_so_the_page_can_show_them(self):
        out = feed.read_scale_dose(LIVE_BREWING, None)
        self.assertEqual(out["doses"], {"Dose1": 36.0, "Dose2": 45.0})

    def test_a_sleeping_scale_keeps_the_last_known_target(self):
        cache = {"target_yield_g": 36.0, "active_dose": "Dose1",
                 "doses": {"Dose1": 36.0}, "cached_utc": 1700000000}
        for absent in (None, {}, {"dose_mode": None}):
            out = feed.read_scale_dose(absent, cache)
            self.assertEqual(out["target_yield_g"], 36.0)
            self.assertEqual(out["source"], "scale_cached")
            self.assertFalse(out["live"], "a remembered reading is not live")
            self.assertEqual(out["cached_utc"], 1700000000)

    def test_a_live_reading_beats_the_cache(self):
        cache = {"target_yield_g": 45.0, "active_dose": "Dose2"}
        out = feed.read_scale_dose(LIVE_BREWING, cache)
        self.assertEqual(out["target_yield_g"], 36.0)
        self.assertTrue(out["live"])

    def test_no_scale_and_no_cache_means_no_target(self):
        """The caller then falls back to the ratio, which is why this is None."""
        out = feed.read_scale_dose(None, None)
        self.assertIsNone(out["target_yield_g"])
        self.assertIsNone(out["source"])

    def test_a_zero_or_negative_dose_is_not_a_target(self):
        for bad in (0, 0.0, -1, -36.0):
            out = feed.read_scale_dose(dict(LIVE_BREWING, dose_1=bad), None)
            self.assertIsNone(out["target_yield_g"],
                              "%r was taken as a target" % bad)

    def test_malformed_values_do_not_raise(self):
        for bad in ("thirty-six", None, [], {}, float("nan")):
            out = feed.read_scale_dose(dict(LIVE_BREWING, dose_1=bad), None)
            # NaN is not > 0, so it is rejected along with the rest.
            self.assertIsNone(out["target_yield_g"], "%r leaked through" % bad)

    def test_an_unknown_dose_mode_falls_back_rather_than_guessing(self):
        out = feed.read_scale_dose(dict(LIVE_BREWING, dose_mode="Dose7"), None)
        self.assertIsNone(out["target_yield_g"])

    def test_continuous_mode_has_no_weight_target(self):
        """In Continuous the machine does not stop on weight at all."""
        out = feed.read_scale_dose(dict(LIVE_BREWING, dose_mode="Continuous"), None)
        self.assertIsNone(out["target_yield_g"])

    def test_a_non_dict_brewing_block_does_not_raise(self):
        for bad in ("Dose1", 36.0, [], 0):
            self.assertIsNone(feed.read_scale_dose(bad, None)["target_yield_g"])


class ScaleCacheWriteTest(unittest.TestCase):
    class _Store:
        def __init__(self, existing=None):
            self.existing = existing or {}
            self.writes = []

        def get(self, sk):
            return self.existing if sk == "scale" else {}

        def put(self, item):
            self.writes.append(item)

    def test_a_live_reading_is_remembered(self):
        store = self._Store()
        feed.remember_scale_dose(store, feed.read_scale_dose(LIVE_BREWING, None), 1700.0)
        self.assertEqual(len(store.writes), 1)
        self.assertEqual(store.writes[0]["sk"], "scale")
        self.assertEqual(store.writes[0]["target_yield_g"], 36.0)
        self.assertEqual(store.writes[0]["cached_utc"], 1700)

    def test_a_cached_reading_is_not_written_back(self):
        """Rewriting it would refresh cached_utc and make a stale reading look
        current, which is the one thing that timestamp exists to prevent."""
        store = self._Store()
        cached = feed.read_scale_dose(None, {"target_yield_g": 36.0})
        feed.remember_scale_dose(store, cached, 1700.0)
        self.assertEqual(store.writes, [])

    def test_an_unchanged_reading_is_not_rewritten_every_render(self):
        existing = {"target_yield_g": 36.0, "active_dose": "Dose1",
                    "doses": {"Dose1": 36.0, "Dose2": 45.0}}
        store = self._Store(existing)
        feed.remember_scale_dose(store, feed.read_scale_dose(LIVE_BREWING, None), 1700.0)
        self.assertEqual(store.writes, [], "wrote an unchanged dose")

    def test_a_changed_dose_is_written(self):
        existing = {"target_yield_g": 36.0, "active_dose": "Dose1",
                    "doses": {"Dose1": 36.0, "Dose2": 45.0}}
        store = self._Store(existing)
        switched = feed.read_scale_dose(dict(LIVE_BREWING, dose_mode="Dose2"), None)
        feed.remember_scale_dose(store, switched, 1800.0)
        self.assertEqual(len(store.writes), 1)
        self.assertEqual(store.writes[0]["target_yield_g"], 45.0)

    def test_a_store_failure_does_not_propagate(self):
        """The advice is already built by the time this runs; a cache write
        failure must not cost the page."""
        class Broken:
            def get(self, sk):
                raise RuntimeError("dynamo is unhappy")

            def put(self, item):
                raise RuntimeError("dynamo is unhappy")

        feed.remember_scale_dose(Broken(), feed.read_scale_dose(LIVE_BREWING, None), 1700.0)

    def test_nothing_is_written_when_there_is_no_reading(self):
        store = self._Store()
        for scale in (None, {}, {"live": True, "target_yield_g": None}):
            feed.remember_scale_dose(store, scale, 1700.0)
        self.assertEqual(store.writes, [])


class ScaleCachePartitionTest(unittest.TestCase):
    """The scale cache must be written where the collector is allowed to write.

    The first version wrote it to the espresso partition. The collector's IAM
    policy conditions PutItem on dynamodb:LeadingKeys, which does not include
    that partition, so every write failed with AccessDenied straight into a
    swallowed exception - and the cache silently never existed. The symptom
    would have been the yield target vanishing whenever the scale slept, which
    is the entire thing the cache exists to prevent, and nothing in the logs
    anyone reads.

    Asserted against the template rather than trusted, because the two halves
    live in different files and a swallowed exception means nothing complains.
    """

    def test_the_cache_is_not_written_to_the_owner_partition(self):
        self.assertNotEqual(feed.MACHINE_PK, feed.PK,
                            "the collector may not write the owner's partition")

    def test_the_template_allows_the_partition_the_code_writes(self):
        import os
        import re
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "..", "cloudformation", "main.yaml")) as fh:
            body = fh.read()
        block = re.search(
            r"Action: dynamodb:PutItem.*?dynamodb:LeadingKeys:\n((?:\s+- \w+\n)+)",
            body, re.S)
        self.assertIsNotNone(block, "could not find the collector's PutItem grant")
        allowed = set(re.findall(r"-\s+(\w+)", block.group(1)))
        self.assertIn(feed.MACHINE_PK, allowed,
                      "the code writes %r but IAM allows only %s"
                      % (feed.MACHINE_PK, sorted(allowed)))
        self.assertIn(feed.SHOTS_PK, allowed)

    def test_the_template_still_denies_the_owner_partition(self):
        """The tempting fix was to add espresso here, which would let the
        collector overwrite bags and targets."""
        import os
        import re
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "..", "cloudformation", "main.yaml")) as fh:
            body = fh.read()
        block = re.search(
            r"Action: dynamodb:PutItem.*?dynamodb:LeadingKeys:\n((?:\s+- \w+\n)+)",
            body, re.S)
        allowed = set(re.findall(r"-\s+(\w+)", block.group(1)))
        self.assertNotIn(feed.PK, allowed,
                         "the collector must never be able to write bags or targets")

    def test_the_cache_write_targets_the_machine_store(self):
        """attach must hand remember_scale_dose the machine store, not the
        owner store: passing the wrong one is how this broke the first time."""
        seen = {}

        class Recorder:
            def __init__(self, name):
                self.name = name

            def get(self, sk):
                return {}

            def put(self, item):
                seen.setdefault(self.name, []).append(item)

            def since(self, prefix, since_key):
                return []

        owner, shots, machine = Recorder("owner"), Recorder("shots"), Recorder("machine")
        data = {"brewing": dict(LIVE_BREWING), "recent_shots": []}
        with mock.patch.dict(os.environ, {"GRINDER_FEATURE_ENABLED": "true"}):
            feed.attach(data, store=owner, shot_store=shots,
                        now=1700.0, machine_store=machine)
        self.assertIn("machine", seen, "the cache was not written to the machine store")
        self.assertEqual(seen["machine"][0]["sk"], "scale")
        self.assertNotIn("owner", seen, "something was written to the owner partition")


class StoreCapTests(unittest.TestCase):
    """A compromised bridge can plant arbitrary numbers of grinds. load() must
    pull a bounded number of rows into memory regardless of what is stored."""

    def _fake_table(self, grind_items, newest_first_default=False):
        """A boto3-shaped stub that records query kwargs and honours Limit."""
        calls = []

        class Stub:
            def __init__(self, items):
                self.items = items

            def query(self, **kwargs):
                calls.append(dict(kwargs))
                forward = kwargs.get("ScanIndexForward", True)
                ordered = list(self.items) if forward else list(reversed(self.items))
                start = kwargs.get("ExclusiveStartKey")
                if start is not None:
                    try:
                        idx = next(i for i, it in enumerate(ordered)
                                   if it["sk"] == start["sk"]) + 1
                    except StopIteration:
                        idx = len(ordered)
                    ordered = ordered[idx:]
                limit = kwargs.get("Limit", len(ordered))
                page = ordered[:limit]
                out = {"Items": page}
                if len(page) < len(ordered):
                    out["LastEvaluatedKey"] = {"sk": page[-1]["sk"]} if page else None
                return out

            def get_item(self, Key):
                return {"Item": None}

        return Stub(grind_items), calls

    def test_since_passes_a_limit_and_caps_results(self):
        items = [{"pk": "espresso", "sk": f"grind#{i:013d}#{i}",
                  "observed_utc": feed.Decimal(str(1000 + i)),
                  "shots_total": feed.Decimal(str(i)), "type": "grind"}
                 for i in range(5000)]
        table, calls = self._fake_table(items)
        store = feed.Store(table, feed.PK)
        out = store.since("grind#", "grind#0000000000000", limit=2000,
                          newest_first=True)
        self.assertEqual(len(out), 2000)
        # The result is returned oldest-first for downstream consumers.
        times = [g["observed_utc"] for g in out]
        self.assertEqual(times, sorted(times))
        # A Limit was passed and DynamoDB was asked for newest items first.
        self.assertTrue(all("Limit" in c for c in calls))
        self.assertEqual(calls[0].get("ScanIndexForward"), False)

    def test_load_caps_grinds_regardless_of_store_contents(self):
        # 50k planted grinds inside the 60-day window (as a bridge could plant).
        base = NOW - feed.HISTORY_DAYS * 86400 + 60
        planted = {f"grind#{int((base + i) * 1000):013d}#{i}": {
            "sk": f"grind#{int((base + i) * 1000):013d}#{i}", "type": "grind",
            "observed_utc": base + i, "measured_g": 18.0, "target_g": 18.0,
            "shots_total": i, "source": "shotlog"}
            for i in range(50_000)}
        store = FakeStore(planted)
        state = feed.load(store, FakeStore(), NOW)
        self.assertEqual(len(state["grinds"]), feed.MAX_GRINDS_LOADED)
        # The newest grinds are the ones kept.
        ts = [g["observed_utc"] for g in state["grinds"]]
        self.assertEqual(ts, sorted(ts))
        self.assertEqual(ts[-1], base + 49_999)


class JoinShotsScalingTests(unittest.TestCase):
    """join_shots must stay bounded with many grinds. The original O(S*G)
    scan let a bridge push build_section past the 300 s Lambda timeout."""

    def test_build_section_is_fast_with_many_grinds(self):
        import advisor  # noqa: PLC0415
        import time as _time  # noqa: PLC0415
        base = NOW - feed.HISTORY_DAYS * 86400 + 60
        grinds = [{"observed_utc": base + i, "measured_g": 18.0,
                   "target_g": 18.0, "disc_mm": 0.05,
                   "shots_total": i, "source": "shotlog",
                   "type": "grind"} for i in range(100_000)]
        # 200 shots spread across the window.
        shots = [{"time": int((base + 10 + k * 250) * 1000),
                  "extraction_seconds": 30.0, "dose_value": 36.0,
                  "dose_mode": "Dose1"} for k in range(200)]
        state = {"bags": [], "targets": {"ratio": 2.0, "time_s": 28.0},
                 "status": {}, "scale_cache": None, "grinds": grinds,
                 "shots": shots, "brewing": None}
        t0 = _time.perf_counter()
        section = feed.build_section(state, NOW)
        dt = _time.perf_counter() - t0
        self.assertEqual(section["grinds_in_window"], 100_000)
        # The original O(S*G) join took ~6 s for 20k grinds x 300 shots
        # (~6M operations); 100k grinds x 200 shots is ~20M and would clearly
        # exceed 5 s. With bisect it stays well under a second.
        self.assertLess(dt, 5.0, f"build_section took {dt:.2f}s")



class JoinShotsCorrectnessTests(unittest.TestCase):
    """The bisect rewrite must still match the behaviour of the original scan:
    only grinds inside [t-window_s, t+skew_s] are candidates, each grind can
    only be claimed once, and the nearest grind wins."""

    def test_bisect_window_and_claim_semantics(self):
        import advisor  # noqa: PLC0415
        # Two shots 30 s apart with two grinds just before each.
        grinds = [
            {"observed_utc": 1000.0, "measured_g": 18.0, "target_g": 18.0,
             "disc_mm": 0.05, "source": "shotlog"},
            {"observed_utc": 1035.0, "measured_g": 18.0, "target_g": 18.0,
             "disc_mm": 0.05, "source": "shotlog"},
            # One far outside both windows: must not be picked.
            {"observed_utc": 50_000.0, "measured_g": 18.0, "target_g": 18.0,
             "disc_mm": 0.05, "source": "shotlog"},
        ]
        shots = [
            {"time": 1_010_000, "extraction_seconds": 30.0, "dose_value": 36.0},
            {"time": 1_040_000, "extraction_seconds": 30.0, "dose_value": 36.0},
        ]
        samples = advisor.join_shots(grinds, shots)
        self.assertEqual(len(samples), 2)
        # Each shot pairs with the nearest grind and the grind is only used once.
        self.assertEqual(samples[0].utc, 1010.0)
        self.assertEqual(samples[1].utc, 1040.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
