"""Tests for the grind advisor.

The behaviours that matter most are the refusals: the advisor must decline to invent
a sensitivity it cannot measure, must not act on a single shot, and must not attribute
a bean change to a grind change.
"""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import advisor  # noqa: E402
from advisor import (  # noqa: E402
    DEFAULT_MAX_STEP_MM,
    Sample,
    advise,
    fit_sensitivity,
    join_shots,
)


def sample(flow_target, grind, bag="A", dose=18.0, t=28.0, utc=0.0, confounded=None):
    """A sample whose flow is exactly flow_target, at a given grind setting."""
    return Sample(utc=utc, dose_g=dose, yield_g=flow_target * t, time_s=t,
                  grind_mm=grind, bag=bag, confounded=confounded)


class JoinTests(unittest.TestCase):
    def test_pairs_shot_with_preceding_grind(self):
        grinds = [{"observed_utc": 1000.0, "measured_g": 18.1, "disc_mm": 0.026,
                   "type": "grind"}]
        shots = [{"time": 1150_000, "extraction_seconds": 30.0, "dose_value": 36.0}]
        out = join_shots(grinds, shots)
        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(out[0].dose_g, 18.1)
        self.assertAlmostEqual(out[0].grind_mm, 0.026)
        self.assertAlmostEqual(out[0].ratio, 36.0 / 18.1, places=3)

    def test_ignores_grind_outside_the_window(self):
        grinds = [{"observed_utc": 0.0, "measured_g": 18.0, "type": "grind"}]
        shots = [{"time": 3_600_000, "extraction_seconds": 30.0, "dose_value": 36.0}]
        self.assertEqual(join_shots(grinds, shots, window_s=900), [])

    def test_ignores_bag_marker_records(self):
        grinds = [{"observed_utc": 1000.0, "type": "bag", "bag": "X"},
                  {"observed_utc": 1010.0, "measured_g": 18.0, "type": "grind"}]
        shots = [{"time": 1100_000, "extraction_seconds": 30.0, "dose_value": 36.0}]
        out = join_shots(grinds, shots)
        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(out[0].dose_g, 18.0)

    def test_marks_shots_near_a_bag_change_as_confounded(self):
        grinds = [{"observed_utc": 1000.0, "measured_g": 18.0, "disc_mm": 0.026,
                   "type": "grind"}]
        shots = [{"time": 1100_000, "extraction_seconds": 30.0, "dose_value": 36.0}]
        out = join_shots(grinds, shots, bag_changes=[1090.0])
        self.assertIsNotNone(out[0].confounded)

    def test_falls_back_to_target_when_weight_never_settled(self):
        # ~7% of real grinds record 0 g measured; the target is still usable.
        grinds = [{"observed_utc": 1000.0, "measured_g": None, "target_g": 18.0,
                   "type": "grind"}]
        shots = [{"time": 1100_000, "extraction_seconds": 30.0, "dose_value": 36.0}]
        out = join_shots(grinds, shots)
        self.assertAlmostEqual(out[0].dose_g, 18.0)


class SensitivityTests(unittest.TestCase):
    def test_refuses_when_grind_never_varied(self):
        # The reference grinder's real state: 1,100+ shots, one setting.
        samples = [sample(1.20, 0.022) for _ in range(40)]
        slope, used, note = fit_sensitivity(samples)
        self.assertIsNone(slope)
        self.assertIn("same grind setting", note)
        self.assertEqual(used, 40)

    def test_refuses_when_no_grind_recorded(self):
        samples = [Sample(0, 18, 36, 28, None) for _ in range(10)]
        slope, _, note = fit_sensitivity(samples)
        self.assertIsNone(slope)
        self.assertIn("recorded grind setting", note)

    def test_recovers_a_known_slope(self):
        # Construct flow = 1.0 + 10.0 * grind exactly.
        samples = [sample(1.0 + 10.0 * mm, mm) for mm in (0.020, 0.024, 0.028)]
        slope, _, _ = fit_sensitivity(samples)
        self.assertAlmostEqual(slope, 10.0, places=6)

    def test_one_setting_per_bag_contributes_nothing(self):
        # Two bags, each at a single setting: the between-bag difference is bean
        # effect, not grind effect, and must not be read as a slope.
        samples = [sample(1.10, 0.022, bag="A") for _ in range(5)]
        samples += [sample(1.40, 0.026, bag="B") for _ in range(5)]
        slope, _, note = fit_sensitivity(samples)
        self.assertIsNone(slope)
        self.assertIn("same grind setting", note)

    def test_excludes_confounded_shots(self):
        samples = [sample(1.0 + 10.0 * mm, mm) for mm in (0.020, 0.024)]
        samples.append(sample(9.9, 0.030, confounded="bag changed"))
        slope, _, _ = fit_sensitivity(samples)
        self.assertAlmostEqual(slope, 10.0, places=6)

    def test_median_per_setting_stops_one_setting_dominating(self):
        samples = [sample(1.0 + 10.0 * 0.020, 0.020) for _ in range(50)]
        samples += [sample(1.0 + 10.0 * 0.024, 0.024)]
        slope, _, _ = fit_sensitivity(samples)
        self.assertAlmostEqual(slope, 10.0, places=6)


class AdviceTests(unittest.TestCase):
    def test_no_data(self):
        self.assertEqual(advise([]).status, "insufficient_data")

    def test_proposes_a_probe_when_sensitivity_unknown(self):
        samples = [sample(1.20, 0.022) for _ in range(5)]
        a = advise(samples, target_ratio=2.0, target_time_s=28.0)
        self.assertEqual(a.status, "need_probe")
        self.assertIsNotNone(a.delta_mm)
        self.assertIsNone(a.sensitivity)
        self.assertIn("not varied enough", a.detail)

    def test_on_target_inside_the_deadband(self):
        # dose 18, ratio 2, 28 s -> target flow 36/28 = 1.2857 g/s
        samples = [sample(1.0 + 10.0 * mm, mm) for mm in (0.020, 0.024)]
        samples += [sample(36.0 / 28.0, 0.0285714) for _ in range(3)]
        a = advise(samples, target_ratio=2.0, target_time_s=28.0)
        self.assertEqual(a.status, "on_target")
        self.assertEqual(a.delta_mm, 0.0)

    def test_suggests_coarser_when_flow_is_too_slow(self):
        # Target flow at 18 g, ratio 2, 28 s is 1.286 g/s. Slope is +20 g/s per mm,
        # and the current setting sits at 1.10 g/s, so the answer is "go coarser".
        samples = [sample(1.18, 0.024)]
        samples += [sample(1.10, 0.020) for _ in range(3)]
        a = advise(samples, target_ratio=2.0, target_time_s=28.0)
        self.assertEqual(a.status, "ok")
        self.assertGreater(a.delta_mm, 0)
        self.assertIn("coarser", a.headline)

    def test_suggests_finer_when_flow_is_too_fast(self):
        samples = [sample(1.30, 0.020)]
        samples += [sample(1.50, 0.024) for _ in range(3)]
        a = advise(samples, target_ratio=2.0, target_time_s=28.0)
        self.assertEqual(a.status, "ok")
        self.assertLess(a.delta_mm, 0)
        self.assertIn("finer", a.headline)

    def test_clamps_an_implausibly_large_step(self):
        # A shallow slope (+5 g/s per mm) measured on an earlier bag, against a new
        # bag running far below target, implies a ~0.14 mm move. It must be clamped.
        samples = [sample(1.28, 0.020, bag="old"), sample(1.30, 0.024, bag="old")]
        samples += [sample(0.60, 0.024, bag="new") for _ in range(3)]
        a = advise(samples, target_ratio=2.0, target_time_s=28.0)
        self.assertEqual(a.status, "ok")
        self.assertLessEqual(abs(a.delta_mm), DEFAULT_MAX_STEP_MM + 1e-9)
        self.assertTrue(any("clamped" in c for c in a.caveats))

    def test_new_bag_reuses_sensitivity_but_not_position(self):
        """Opening a bag resets where you are, not how far a millimetre moves you.

        The owner's observation: a new bag resets the dial-in. That is exactly the
        intended split -- the per-bag intercept is discarded, while the pooled
        sensitivity (a property of the burrs) carries over, which is what lets the
        advisor pick a sensible step size on shot one of a new bag.
        """
        samples = [sample(1.0 + 10.0 * mm, mm, bag="old") for mm in (0.020, 0.024)]
        samples += [sample(1.10, 0.024, bag="new")]
        a = advise(samples, target_ratio=2.0, target_time_s=28.0)
        self.assertEqual(a.status, "ok")
        self.assertAlmostEqual(a.sensitivity, 10.0, places=6)  # carried over
        self.assertTrue(any("new bag" in c.lower() for c in a.caveats))

    def test_warns_when_based_on_too_few_shots(self):
        samples = [sample(1.0 + 10.0 * mm, mm) for mm in (0.020, 0.024)]
        samples += [sample(1.15, 0.026)]
        a = advise(samples, min_shots=3)
        self.assertTrue(any("more reliable" in c for c in a.caveats))

    def test_target_flow_scales_with_the_requested_ratio(self):
        samples = [sample(1.0 + 10.0 * mm, mm) for mm in (0.020, 0.024)]
        samples += [sample(1.30, 0.024) for _ in range(3)]
        tight = advise(samples, target_ratio=1.5, target_time_s=28.0)
        loose = advise(samples, target_ratio=2.5, target_time_s=28.0)
        self.assertLess(tight.target_flow, loose.target_flow)

    def test_per_bag_intercepts_do_not_leak(self):
        # Bag B flows much faster at the same settings. Advice for B must be driven
        # by B's own shots, not dragged toward A's.
        samples = [sample(1.0 + 10.0 * mm, mm, bag="A") for mm in (0.020, 0.024)]
        samples += [sample(2.0 + 10.0 * mm, mm, bag="B") for mm in (0.020, 0.024)]
        samples += [sample(2.24, 0.024, bag="B") for _ in range(3)]
        a = advise(samples, target_ratio=2.0, target_time_s=28.0)
        self.assertEqual(a.status, "ok")
        self.assertLess(a.delta_mm, 0)  # B is far too fast, so go finer



class HeadlineTests(unittest.TestCase):
    """The headline must name the setting to dial in, not just the change.

    The grinder's own display shows an absolute dial position, so a relative
    "go coarser by 0.010 mm" leaves the reader doing arithmetic against a number
    they then have to go and read off the machine.
    """

    @staticmethod
    def _samples(last_mm):
        rows = [(0.02, 30.0), (0.04, 32.0), (0.06, 34.0)]
        out = [Sample(utc=1000 + i * 100, dose_g=18.0, yield_g=36.0, time_s=t,
                      grind_mm=mm, bag="b1") for i, (mm, t) in enumerate(rows)]
        out.append(Sample(utc=2000, dose_g=18.0, yield_g=36.0, time_s=34.0,
                          grind_mm=last_mm, bag="b1"))
        return out

    def test_headline_names_the_target_setting(self):
        adv = advise(self._samples(0.060), target_ratio=2.0, target_time_s=28.0)
        self.assertEqual("ok", adv.status)
        self.assertIsNotNone(adv.suggested_mm)
        # The number to dial in appears in the headline itself.
        self.assertIn(f"{adv.suggested_mm:.3f}", adv.headline)
        # And the change is still there, as supporting detail.
        self.assertIn(f"{abs(adv.delta_mm):.3f}", adv.headline)

    def test_headline_falls_back_when_the_dial_is_unknown(self):
        # Every grind before the 'ddd' firmware patch has no recorded dial
        # position, which is most of the backfilled history, so there is often
        # no absolute setting to name.
        adv = advise(self._samples(None), target_ratio=2.0, target_time_s=28.0)
        self.assertIsNone(adv.current_mm)
        self.assertIsNone(adv.suggested_mm)
        self.assertRegex(adv.headline, r"^Go (coarser|finer) by")
        self.assertNotIn("None", adv.headline)

    def test_on_target_headline_names_where_to_leave_it(self):
        flat = [Sample(utc=1000 + i * 100, dose_g=18.0, yield_g=36.0, time_s=28.0,
                       grind_mm=0.05 + i * 0.01, bag="b1") for i in range(3)]
        flat.append(Sample(utc=2000, dose_g=18.0, yield_g=36.0, time_s=28.0,
                           grind_mm=0.060, bag="b1"))
        adv = advise(flat, target_ratio=2.0, target_time_s=28.0)
        if adv.status == "on_target":
            self.assertIn("0.060", adv.headline)
            self.assertNotIn("None", adv.headline)

    def test_no_headline_ever_renders_a_none(self):
        for last in (0.060, None):
            for ratio, time_s in ((2.0, 28.0), (2.5, 24.0), (1.5, 35.0)):
                adv = advise(self._samples(last), target_ratio=ratio,
                             target_time_s=time_s)
                self.assertNotIn("None", adv.headline, adv.status)
                self.assertNotIn("nan", adv.headline.lower(), adv.status)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class BagTests(unittest.TestCase):
    """The on-deck -> active -> finished lifecycle."""

    def bags(self):
        return [
            {"id": "b1", "name": "Verve Streetlevel", "roast_date": "2026-10-20",
             "status": "finished", "opened_utc": 1000.0, "finished_utc": 5000.0},
            {"id": "b2", "name": "Sey Ethiopia", "roast_date": "2026-11-05",
             "status": "active", "opened_utc": 5000.0},
            {"id": "b3", "name": "Onyx Geometry", "roast_date": "2026-11-08",
             "status": "on_deck"},
        ]

    def test_on_deck_bag_is_never_attributed_shots(self):
        # A bag sitting in the cupboard must not claim shots.
        self.assertEqual(advisor.active_bag_at(self.bags(), 9999.0)["id"], "b2")

    def test_historical_shots_keep_their_original_bag(self):
        # Resolved by opened_utc, not by which bag is active now.
        self.assertEqual(advisor.active_bag_at(self.bags(), 2000.0)["id"], "b1")

    def test_no_bag_before_the_first_one_was_opened(self):
        self.assertIsNone(advisor.active_bag_at(self.bags(), 500.0))

    def test_opening_a_bag_finishes_the_previous_one(self):
        out = advisor.open_bag(self.bags(), "b3", when=9000.0)
        by_id = {b["id"]: b for b in out}
        self.assertEqual(by_id["b3"]["status"], "active")
        self.assertEqual(by_id["b3"]["opened_utc"], 9000.0)
        self.assertEqual(by_id["b2"]["status"], "finished")
        self.assertEqual(by_id["b2"]["finished_utc"], 9000.0)

    def test_open_bag_does_not_mutate_its_input(self):
        original = self.bags()
        advisor.open_bag(original, "b3", when=9000.0)
        self.assertEqual(original[2]["status"], "on_deck")

    def test_unknown_bag_id_is_ignored_not_fatal(self):
        out = advisor.open_bag(self.bags(), "nope", when=9000.0)
        self.assertEqual(len(out), 3)

    def test_days_off_roast_uses_the_purchase_time_roast_date(self):
        bag = {"roast_date": "2026-11-05"}
        utc = dt.datetime(2026, 11, 9, tzinfo=dt.UTC).timestamp()
        self.assertEqual(advisor.days_off_roast(bag, utc), 4)

    def test_days_off_roast_tolerates_missing_or_bad_dates(self):
        utc = dt.datetime(2026, 11, 9, tzinfo=dt.UTC).timestamp()
        self.assertIsNone(advisor.days_off_roast({}, utc))
        self.assertIsNone(advisor.days_off_roast({"roast_date": "whenever"}, utc))
        self.assertIsNone(advisor.days_off_roast(None, utc))

    def test_annotate_attaches_bag_and_age_to_samples(self):
        utc = dt.datetime(2026, 11, 9, tzinfo=dt.UTC).timestamp()
        bags = [{"id": "b2", "roast_date": "2026-11-05", "opened_utc": utc - 86400}]
        s = [Sample(utc=utc, dose_g=18.0, yield_g=36.0, time_s=30.0, grind_mm=0.026)]
        advisor.annotate_bags(s, bags)
        self.assertEqual(s[0].bag, "b2")
        self.assertEqual(s[0].days_off_roast, 4)

    def test_bag_changes_feed_the_confound_guard(self):
        changes = advisor.bag_change_times(self.bags())
        self.assertEqual(changes, [1000.0, 5000.0])
        grinds = [{"observed_utc": 4980.0, "measured_g": 18.0, "type": "grind"}]
        shots = [{"time": 5010_000, "extraction_seconds": 30.0, "dose_value": 36.0}]
        out = advisor.join_shots(grinds, shots, bag_changes=changes)
        self.assertIsNotNone(out[0].confounded)

    def test_validation(self):
        self.assertEqual(advisor.validate_bag({"name": "x"}), [])
        self.assertIn("needs a name", " ".join(advisor.validate_bag({})))
        self.assertIn("YYYY-MM-DD",
                      " ".join(advisor.validate_bag({"name": "x", "roast_date": "5/11"})))
        self.assertIn("opened_utc",
                      " ".join(advisor.validate_bag({"name": "x", "status": "active"})))
        self.assertIn("status must be",
                      " ".join(advisor.validate_bag({"name": "x", "status": "drinking"})))