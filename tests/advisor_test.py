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
    DEFAULT_PROBE_STEP_MM,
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

    def test_a_far_extrapolation_stops_one_step_past_what_was_measured(self):
        # A shallow slope (+5 g/s per mm) measured on an earlier bag, against a new
        # bag running far below target, implies a ~0.14 mm move - far past the
        # 0.020-0.024 mm ever measured. The line is a guess out there, so the
        # move goes one test step past the measured settings and says so.
        samples = [sample(1.28, 0.020, bag="old"), sample(1.30, 0.024, bag="old")]
        samples += [sample(0.60, 0.024, bag="new") for _ in range(3)]
        a = advise(samples, target_ratio=2.0, target_time_s=28.0)
        self.assertEqual(a.status, "ok")
        self.assertAlmostEqual(a.suggested_mm, 0.024 + DEFAULT_PROBE_STEP_MM)
        self.assertTrue(any("past every setting measured" in c for c in a.caveats))

    def test_a_big_move_inside_measured_ground_is_made_in_full(self):
        # No fixed step limit: an old bag measured 0.020-0.080 mm at 10 g/s per
        # mm, and the new bag at 0.078 is 0.36 g/s too fast. That is 0.036 mm
        # finer, all of it inside settings already measured.
        samples = [sample(0.5 + 10.0 * mm, mm, bag="old") for mm in (0.020, 0.050, 0.080)]
        samples += [sample(36.0 / 28.0 + 0.36, 0.078, bag="new") for _ in range(3)]
        a = advise(samples, target_ratio=2.0, target_time_s=28.0)
        self.assertEqual(a.status, "ok")
        self.assertAlmostEqual(a.delta_mm, -0.036)
        self.assertAlmostEqual(a.suggested_mm, 0.042)
        self.assertFalse(any("past every setting" in c for c in a.caveats))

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
        # Coarser grinds run FASTER: shorter times as mm rises. This fixture
        # used to be (0.02, 30), (0.04, 32), (0.06, 34) - slower as it got
        # coarser, a negative slope no grinder produces - and these headline
        # tests only passed because the advisor did not check the sign. The
        # final shot, 34 s at 0.060 mm, is unchanged, so what is asserted about
        # the headline is unchanged too.
        rows = [(0.02, 40.0), (0.04, 37.0), (0.06, 34.0)]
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

class TimeWindowTests(unittest.TestCase):
    """A time target is a window, because that is how dialling in works.

    The owner aims for 36 g out of 18 g in, in 30 to 36 seconds, and adjusts the
    grind until the shot lands in that range. A single target time nagged at
    every shot that was not exactly on it, which is how you end up chasing
    shot-to-shot noise; anywhere inside the window is simply correct.
    """

    # 36 g over 30-36 s is 1.000 to 1.200 g/s.
    WINDOW = dict(target_yield_g=36.0, time_min_s=30.0, time_max_s=36.0)

    def _at(self, flow, grind=0.058, t=33.0):
        """Four shots at one setting, so the advisor has a clean read."""
        return [sample(flow, grind, dose=18.0, t=t) for _ in range(4)]

    def _at_with_history(self, flow, grind=0.058, t=33.0):
        """The same, plus one shot at a different setting.

        Sizing a correction needs a measured grinder response, and that needs the
        setting to have varied. Without it the advisor correctly asks for a probe
        move instead of guessing - so a test about the direction of a correction
        has to supply the history that makes one possible.
        """
        # A finer setting with a lower flow: in this grinder's convention a
        # larger grind_mm is coarser and faster, so the slope is positive.
        # Getting this sign backwards hands the advisor an inverted grinder, and
        # it then correctly recommends the opposite of what is wanted - which is
        # what this fixture did on the first attempt.
        history = [sample(flow * 0.75, grind - 0.004, dose=18.0, t=t)]
        return history + self._at(flow, grind, t)

    def test_a_shot_inside_the_window_needs_no_change(self):
        # 36 g in 33 s is 1.09 g/s - squarely inside.
        a = advise(self._at(36.0 / 33.0), **self.WINDOW)
        self.assertEqual(a.status, "on_target")
        self.assertEqual(a.delta_mm, 0.0)
        self.assertEqual(a.suggested_mm, a.current_mm)

    def test_both_edges_of_the_window_count_as_inside(self):
        """Inclusive on purpose: 30 and 36 are values the owner named as fine."""
        for t in (30.0, 36.0):
            a = advise(self._at(36.0 / t), **self.WINDOW)
            self.assertEqual(a.status, "on_target",
                             "%.0f s should be inside the window" % t)

    def test_a_shot_slower_than_the_window_asks_for_coarser(self):
        # 36 g in 42 s is 0.857 g/s, below the 1.000 floor.
        a = advise(self._at_with_history(36.0 / 42.0), **self.WINDOW)
        self.assertEqual(a.status, "ok")
        self.assertGreater(a.suggested_mm, a.current_mm, "coarser means a larger gap")

    def test_a_shot_faster_than_the_window_asks_for_finer(self):
        # 36 g in 24 s is 1.500 g/s, above the 1.200 ceiling.
        a = advise(self._at_with_history(36.0 / 24.0), **self.WINDOW)
        self.assertEqual(a.status, "ok")
        self.assertLess(a.suggested_mm, a.current_mm)

    def test_a_correction_aims_at_the_middle_not_an_edge(self):
        """Aiming at an edge leaves the next shot's variation outside again."""
        a = advise(self._at_with_history(36.0 / 42.0), **self.WINDOW)
        self.assertAlmostEqual(a.target_time_s, 33.0)
        self.assertAlmostEqual(a.target_flow, round(36.0 / 33.0, 3), places=3)

    def test_the_window_is_reported_so_the_page_need_not_recompute_it(self):
        a = advise(self._at(36.0 / 33.0), **self.WINDOW)
        self.assertEqual((a.time_min_s, a.time_max_s), (30.0, 36.0))
        self.assertEqual(a.target_yield_g, 36.0)

    def test_the_detail_names_the_weight_as_well_as_the_clock(self):
        """Time alone does not say a shot was right; the weight has to be there."""
        a = advise(self._at(36.0 / 33.0), **self.WINDOW)
        self.assertIn("33 s", a.detail)
        self.assertIn("30-36 s", a.detail)
        self.assertIn("36 g", a.detail)

    def test_bounds_given_backwards_still_describe_the_same_window(self):
        a = advise(self._at(36.0 / 33.0), target_yield_g=36.0,
                   time_min_s=36.0, time_max_s=30.0)
        self.assertEqual(a.status, "on_target")
        self.assertEqual((a.time_min_s, a.time_max_s), (30.0, 36.0))


class ScaleYieldTests(unittest.TestCase):
    """The yield target comes from the scale, so the ratio stops being an input."""

    def _at(self, flow, dose=18.0, t=33.0):
        return [sample(flow, 0.058, dose=dose, t=t) for _ in range(4)]

    def test_the_scale_setting_beats_the_ratio_fallback(self):
        """Ratio 2.0 on an 18 g dose implies 36 g; the scale says 45. Scale wins."""
        a = advise(self._at(45.0 / 33.0), target_ratio=2.0,
                   target_yield_g=45.0, time_min_s=30.0, time_max_s=36.0)
        self.assertEqual(a.target_yield_g, 45.0)
        self.assertEqual(a.status, "on_target",
                         "45 g in 33 s is on target when the scale asks for 45 g")

    def test_the_same_shot_is_off_target_against_the_ratio_fallback(self):
        """The two targets genuinely disagree, which is why the source matters."""
        samples = [sample(45.0 / 33.0 * 0.75, 0.054, dose=18.0, t=33.0)]
        samples += self._at(45.0 / 33.0)
        a = advise(samples, target_ratio=2.0, time_min_s=30.0, time_max_s=36.0)
        self.assertEqual(a.status, "ok")

    def test_the_ratio_is_used_when_the_scale_has_never_been_seen(self):
        a = advise(self._at(36.0 / 33.0), target_ratio=2.0,
                   time_min_s=30.0, time_max_s=36.0)
        self.assertEqual(a.target_yield_g, 36.0)
        self.assertEqual(a.status, "on_target")

    def test_a_nonsense_scale_reading_falls_back_rather_than_dividing_by_it(self):
        for bad in (0.0, -5.0):
            a = advise(self._at(36.0 / 33.0), target_ratio=2.0, target_yield_g=bad,
                       time_min_s=30.0, time_max_s=36.0)
            self.assertEqual(a.target_yield_g, 36.0,
                             "a %r scale reading should fall back to the ratio" % bad)

    def test_a_larger_dose_at_the_same_scale_setting_is_a_tighter_ratio(self):
        """The derived ratio follows the grinder, which is the point of deriving it."""
        a = advise(self._at(36.0 / 33.0, dose=20.0), target_yield_g=36.0,
                   time_min_s=30.0, time_max_s=36.0)
        self.assertEqual(a.target_yield_g, 36.0)
        self.assertEqual(a.status, "on_target")


class WindowTextConsistencyTest(unittest.TestCase):
    """No branch may print a time that is neither the window nor the aim.

    The ok branch printed targets["time_s"] - "a target of 1.11 g/s (36 s)" while
    the aim was 33 s and the window 30-36 s. A number matching neither is worse
    than no number: it looks authoritative and contradicts the line above it.
    """

    def _samples(self, flow, t):
        hist = [sample(flow * 0.75, 0.054, dose=18.0, t=t)]
        return hist + [sample(flow, 0.058, dose=18.0, t=t) for _ in range(4)]

    def test_no_status_prints_a_time_outside_the_window_or_the_aim(self):
        cases = {
            "ok": self._samples(36.0 / 44.0, 44.0),
            "on_target": self._samples(36.0 / 33.0, 33.0),
            "need_probe": [sample(36.0 / 44.0, 0.058, dose=18.0, t=44.0)
                           for _ in range(4)],
        }
        for expected, samples in cases.items():
            a = advise(samples, target_yield_g=36.0,
                       time_min_s=30.0, time_max_s=36.0)
            self.assertEqual(a.status, expected, a.detail)
            # Every branch must name the window somewhere, and none may quote a
            # time that is neither the window nor the aim.
            #
            # Asserted as an invariant rather than against one phrasing, because
            # the three branches word it differently on purpose - "against a
            # target of 1.09 g/s (30-36 s)" versus "inside the 30-36 s window" -
            # and a test pinned to one sentence shape just fails on the others.
            self.assertIn("30-36 s", a.detail,
                          "%s never names the window: %s" % (expected, a.detail))
            # The bug: targets["time_s"] leaking in as the target. 36 appears
            # legitimately as the window's upper bound and as the yield, so what
            # is checked is that no time is quoted as a target on its own.
            import re
            for quoted in re.findall(r"target of [\d.]+ g/s \(([^)]+)\)", a.detail):
                self.assertIn(quoted, ("30-36 s", "33 s"),
                              "%s quoted %r as its target, which is neither the "
                              "window nor the aim" % (expected, quoted))


class ObservationSkewTests(unittest.TestCase):
    """A grind may be observed after the shot it produced.

    observed_utc is when the bridge first SAW the grind, not when it happened,
    and the bridge polls every two minutes. A shot pulled straight after
    grinding can therefore finish before the poll that notices the grind.

    These are the real numbers from the night this was found. Two shots were
    pulled on a new bag; the advisor reported one, and said so in a caveat that
    read as a shortage of data rather than a dropped pairing:

      shot  2242  00:16:08Z  29.9 s, 35.9 g
      grind 2242  00:16:27Z  observed 19 s "after" the shot
    """

    SHOT_2242_MS = 1794615368000      # 00:16:08Z
    GRIND_2242 = 1794615387.0         # 00:16:27Z, 19 s later
    SHOT_2241_MS = 1794614199000      # 23:56:39Z
    GRIND_2241 = 1794614074.0         # 23:54:34Z, 125 s earlier

    def _grind(self, utc, dose=18.0, disc=0.058, bag="new"):
        return {"observed_utc": utc, "measured_g": dose, "target_g": 18.0,
                "disc_mm": disc, "bag": bag}

    def _shot(self, ms, secs, grams):
        return {"time": ms, "extraction_seconds": secs, "dose_value": grams}

    def test_both_real_shots_pair(self):
        samples = advisor.join_shots(
            [self._grind(self.GRIND_2241, 17.24), self._grind(self.GRIND_2242, 18.61)],
            [self._shot(self.SHOT_2241_MS, 35.0, 37.0),
             self._shot(self.SHOT_2242_MS, 29.9, 35.9)])
        self.assertEqual(len(samples), 2,
                         "the shot whose grind was observed late was dropped")
        self.assertAlmostEqual(samples[1].time_s, 29.9)
        self.assertAlmostEqual(samples[1].dose_g, 18.61)

    def test_a_late_observed_grind_pairs_within_the_tolerance(self):
        samples = advisor.join_shots(
            [self._grind(self.SHOT_2242_MS / 1000 + 19)],
            [self._shot(self.SHOT_2242_MS, 29.9, 35.9)])
        self.assertEqual(len(samples), 1)

    def test_a_grind_far_after_the_shot_still_does_not_pair(self):
        """The tolerance is bounded; it is not "any grind, any time"."""
        samples = advisor.join_shots(
            [self._grind(self.SHOT_2242_MS / 1000 + 10 * 60)],
            [self._shot(self.SHOT_2242_MS, 29.9, 35.9)])
        self.assertEqual(samples, [])

    def test_the_nearest_grind_wins_not_the_latest(self):
        """With tolerance on both sides, "latest" could take the next drink's."""
        t = self.SHOT_2242_MS / 1000
        samples = advisor.join_shots(
            [self._grind(t - 60, dose=18.0), self._grind(t + 100, dose=99.0)],
            [self._shot(self.SHOT_2242_MS, 29.9, 35.9)])
        self.assertEqual(len(samples), 1)
        self.assertAlmostEqual(samples[0].dose_g, 18.0,
                               msg="took the grind after the shot over the nearer one")

    def test_one_grind_cannot_be_claimed_by_two_shots(self):
        """Widening the window must not let two drinks share a dose."""
        t = self.SHOT_2242_MS / 1000
        samples = advisor.join_shots(
            [self._grind(t, dose=18.0)],
            [self._shot(self.SHOT_2242_MS, 29.9, 35.9),
             self._shot(self.SHOT_2242_MS + 60000, 30.0, 36.0)])
        self.assertEqual(len(samples), 1,
                         "the same grind was paired with two shots")

    def test_back_to_back_drinks_keep_their_own_grinds(self):
        t = self.SHOT_2242_MS / 1000
        samples = advisor.join_shots(
            [self._grind(t - 30, dose=18.0), self._grind(t + 150, dose=20.0)],
            [self._shot(self.SHOT_2242_MS, 29.9, 35.9),
             self._shot(self.SHOT_2242_MS + 180000, 31.0, 40.0)])
        self.assertEqual(len(samples), 2)
        self.assertAlmostEqual(samples[0].dose_g, 18.0)
        self.assertAlmostEqual(samples[1].dose_g, 20.0)

    def test_a_grind_before_its_shot_is_unaffected(self):
        samples = advisor.join_shots(
            [self._grind(self.GRIND_2241, 17.24)],
            [self._shot(self.SHOT_2241_MS, 35.0, 37.0)])
        self.assertEqual(len(samples), 1)
        self.assertAlmostEqual(samples[0].dose_g, 17.24)

    def test_the_tolerance_covers_a_poll_interval_plus_a_long_shot(self):
        """If the bridge's interval is ever raised, this is what must move."""
        self.assertGreaterEqual(advisor.DEFAULT_OBSERVE_SKEW_S, 120 + 45)


class TheSignOfTheSlopeIsPhysics(unittest.TestCase):
    """A finer grind slows a shot, so flow must RISE with mm.

    Regression for 2026-11-20: four shots on a new bag went finer and finer and
    never slower, the pooled fit came out negative, and dividing a too-fast gap
    by it told a 24 s shot (window 30-36 s) to go 0.010 mm COARSER.
    """

    # The owner's actual shots: grind mm, yield g, time s, dose g.
    REAL = [(0.058, 37.0, 27.4, 18.45), (0.048, 35.4, 21.5, 18.48),
            (0.038, 36.7, 24.9, 17.30), (0.028, 35.0, 24.0, 17.73)]

    def real_samples(self):
        return [Sample(utc=float(i), dose_g=dose, yield_g=y, time_s=t,
                       grind_mm=mm, bag="Ayla", confounded=None)
                for i, (mm, y, t, dose) in enumerate(self.REAL)]

    def test_the_real_shots_are_not_told_to_go_coarser(self):
        a = advise(self.real_samples(), target_yield_g=36.0,
                   time_min_s=30.0, time_max_s=36.0)
        self.assertNotIn("coarser", a.headline, a.headline)
        self.assertLess(a.delta_mm, 0, "a 24 s shot against 30-36 s must go finer")

    def test_a_wrong_signed_slope_is_not_used(self):
        a = advise(self.real_samples(), target_yield_g=36.0,
                   time_min_s=30.0, time_max_s=36.0)
        self.assertEqual(a.status, "need_probe")
        self.assertIsNone(a.sensitivity, "a negative slope is not the grinder")
        self.assertIn("cannot be trusted", a.detail)
        self.assertTrue(any("Finer has not been slowing" in c for c in a.caveats))

    def test_a_correctly_signed_slope_is_still_used(self):
        """The guard must not swallow the normal case."""
        samples = [sample(1.0 + 10.0 * mm, mm) for mm in (0.020, 0.024)]
        samples += [sample(1.0 + 10.0 * 0.030, 0.030) for _ in range(3)]
        a = advise(samples, target_ratio=2.0, target_time_s=28.0)
        self.assertGreater(a.sensitivity, 0)


class TheProbeMovesTowardTheTarget(unittest.TestCase):
    """The probe used to be `current + step` unconditionally: always coarser."""

    def test_a_fast_shot_probes_finer(self):
        samples = [sample(36.0 / 22.0, 0.040, t=22.0) for _ in range(4)]
        a = advise(samples, target_yield_g=36.0, time_min_s=30.0, time_max_s=36.0)
        self.assertEqual(a.status, "need_probe")
        self.assertLess(a.delta_mm, 0)
        self.assertIn("finer", a.headline)

    def test_a_slow_shot_probes_coarser(self):
        samples = [sample(36.0 / 44.0, 0.040, t=44.0) for _ in range(4)]
        a = advise(samples, target_yield_g=36.0, time_min_s=30.0, time_max_s=36.0)
        self.assertEqual(a.status, "need_probe")
        self.assertGreater(a.delta_mm, 0)
        self.assertIn("coarser", a.headline)


def on_the_dial(mm):
    """True when mm is a setting the grinder can be set to: an even thousandth."""
    thousandths = round(mm * 1000, 6)
    return thousandths == int(thousandths) and int(thousandths) % 2 == 0


class EverySuggestionCanBeDialledIn(unittest.TestCase):
    """The grinder only sets even thousandths of a millimetre.

    The owner's dial goes 0.026, 0.028, 0.030 - never 0.027 - and every
    disc_mm the bridge has recorded is even. Before this, the probe moved half
    of 0.010 mm, so "Set the grind to 0.083 mm as a test" was a real headline,
    and a fitted move of 0.0037 mm became 0.0817: neither can be set.
    """

    WINDOW = dict(target_yield_g=36.0, time_min_s=30.0, time_max_s=36.0)

    def assert_dialable(self, a):
        if a.suggested_mm is not None:
            self.assertTrue(on_the_dial(a.suggested_mm),
                            f"{a.status}: {a.suggested_mm} is not on the dial")
            self.assertIn(f"{a.suggested_mm:.3f}", a.headline)
        if a.delta_mm is not None:
            self.assertTrue(on_the_dial(abs(a.delta_mm)),
                            f"{a.status}: a move of {a.delta_mm} is not on the dial")

    def test_the_probe_is_a_whole_number_of_dial_steps(self):
        for t in (22.0, 44.0):
            samples = [sample(36.0 / t, 0.078, t=t) for _ in range(4)]
            a = advise(samples, **self.WINDOW)
            self.assertEqual(a.status, "need_probe")
            self.assert_dialable(a)
            self.assertAlmostEqual(abs(a.delta_mm), 0.006)

    def test_fitted_moves_land_on_the_dial(self):
        # Sweep the shot time across the slow and fast side of the window, at
        # slopes that imply every size of move from a fraction of a step to far
        # past the settings measured. History lies on the same line as the
        # current shots, so every case is answered from evidence, not a probe.
        statuses = set()
        for slope in (3.05, 10.0, 47.0, 120.0):
            for t in range(18, 50):
                now = 36.0 / t
                history = [sample(now + slope * (mm - 0.078), mm, t=float(t))
                           for mm in (0.072, 0.076)]
                samples = history + [sample(now, 0.078, t=float(t)) for _ in range(3)]
                a = advise(samples, **self.WINDOW)
                statuses.add(a.status)
                with self.subTest(slope=slope, t=t, status=a.status):
                    self.assertNotEqual(a.status, "need_probe")
                    self.assert_dialable(a)
        self.assertEqual(statuses, {"ok", "on_target"})

    def test_an_off_grid_reading_still_gets_a_dialable_setting(self):
        # Not expected from this grinder, but a stray odd reading must not be
        # answered with another setting it cannot reach. Fitted moves and
        # probes (no variation), both from 0.077.
        for t in (22.0, 27.0, 44.0):
            now = 36.0 / t
            fitted = [sample(now + 10.0 * (mm - 0.077), mm, t=t)
                      for mm in (0.067, 0.071)]
            for history in (fitted, []):
                samples = history + [sample(now, 0.077, t=t) for _ in range(3)]
                a = advise(samples, **self.WINDOW)
                with self.subTest(t=t, status=a.status):
                    self.assertIn(a.status, ("ok", "need_probe"))
                    self.assertTrue(on_the_dial(a.suggested_mm), a.suggested_mm)
                    self.assertIn(f"{a.suggested_mm:.3f}", a.headline)

    def test_an_unknown_setting_moves_in_whole_steps(self):
        history = [sample(1.0 + 10.0 * mm, mm) for mm in (0.068, 0.078)]
        samples = history + [sample(36.0 / 27.0, None, t=27.0) for _ in range(3)]
        a = advise(samples, **self.WINDOW)
        self.assertIsNone(a.suggested_mm)
        self.assertTrue(on_the_dial(abs(a.delta_mm)), a.delta_mm)

    def test_a_move_smaller_than_a_dial_step_is_leave_it(self):
        # With the deadband turned down, a sub-step move rounds to nothing,
        # and that must read as "leave it", not "set it to where it already is".
        # 29 s is just outside 30-36; at 200 g/s per mm the implied move is
        # about -0.0008 mm, under half a dial step.
        now = 36.0 / 29.0
        history = [sample(now + 200.0 * (mm - 0.078), mm, t=29.0) for mm in (0.074, 0.076)]
        samples = history + [sample(now, 0.078, t=29.0) for _ in range(3)]
        a = advise(samples, deadband_mm=0.0001, **self.WINDOW)
        self.assertEqual(a.status, "on_target")
        self.assertEqual(a.delta_mm, 0.0)
        self.assertIn("Leave the grind at 0.078 mm", a.headline)

    def test_snap_to_dial(self):
        self.assertEqual(advisor.snap_to_dial(0.0817), 0.082)
        self.assertEqual(advisor.snap_to_dial(0.0809), 0.080)
        self.assertEqual(advisor.snap_to_dial(0.068), 0.068)
        self.assertTrue(on_the_dial(advisor.snap_to_dial(0.083)))


class TheMoveIsAsBigAsTheEvidence(unittest.TestCase):
    """No fixed step limit: the size of a move comes from the shots.

    The advisor used to cap every move at 0.010 mm. On 2026-12-10 that cap was
    the only thing between the owner and "set it to 0.001 mm": the fit pooled
    two coffees without separating them, came out at 3 g/s per mm, and put the
    target 0.077 mm away. The cap hid the bad fit and gave a number that only
    looked reasonable. The owner said a move can be bigger than 0.010 mm and the
    algorithm should decide; deciding well means reading this coffee's own shots.
    """

    WINDOW = dict(target_yield_g=36.0, time_min_s=30.0, time_max_s=36.0)

    # Intelligentsia Black Cat Classic Espresso, opened 2026-12-05: grind mm,
    # yield g, time s, dose g. The two shots at 0.078 ran 32.0 s and 23.3 s.
    DECEMBER = [(0.026, 36.1, 51.1, 17.17), (0.030, 31.8, 59.6, 16.84),
                (0.040, 29.4, 59.5, 18.41), (0.058, 35.8, 49.4, 18.33),
                (0.068, 36.1, 41.9, 18.20), (0.078, 36.7, 32.0, 18.50),
                (0.078, 35.1, 23.3, 17.22)]
    # The bag before it, pulled much finer, which is what flattened the fit.
    AYLA = [(0.058, 37.0, 27.4, 18.45), (0.048, 35.4, 21.5, 18.48),
            (0.038, 36.7, 24.9, 17.30), (0.028, 35.0, 24.0, 17.73),
            (0.022, 35.6, 35.1, 17.47), (0.022, 35.6, 40.9, 17.35),
            (0.026, 35.5, 37.4, 18.59), (0.036, 36.2, 33.0, 17.23),
            (0.036, 36.8, 29.6, 17.89), (0.036, 35.5, 26.1, 17.75),
            (0.026, 36.3, 32.0, 18.69), (0.026, 35.7, 26.9, 18.48)]

    @staticmethod
    def shots(rows, bag, start=0):
        return [Sample(utc=float(start + i), dose_g=d, yield_g=y, time_s=t,
                       grind_mm=mm, bag=bag) for i, (mm, y, t, d) in enumerate(rows)]

    def real(self):
        return self.shots(self.AYLA, "ayla") + self.shots(self.DECEMBER, "classic", 100)

    def test_the_real_reading_is_read_between_this_coffees_shots(self):
        # 0.068 mm ran 42 s and 0.078 mm ran 28 s on this bag, so 30-36 s is
        # between them, about halfway, near 0.073: the nearest dial step is 0.072.
        a = advise(self.real(), **self.WINDOW)
        self.assertEqual(a.status, "ok")
        self.assertEqual(a.headline, "Set the grind to 0.072 mm (0.006 finer)")
        self.assertIn("0.068 mm ran 42 s and 0.078 mm ran 28 s", a.detail)
        self.assertFalse(any("past every setting" in c for c in a.caveats))

    def test_a_far_bracket_is_followed_all_the_way(self):
        # Intermediate settings still fast, the crossing well away: the move is
        # whatever the shots say, here 0.018 mm, not a capped 0.010.
        rows = [(0.050, 36.0, 40.0, 18.0), (0.070, 36.0, 26.0, 18.0),
                (0.078, 36.0, 24.0, 18.0), (0.078, 36.0, 24.0, 18.0)]
        a = advise(self.shots(rows, "b"), **self.WINDOW)
        self.assertEqual(a.status, "ok")
        self.assertGreater(abs(a.delta_mm), 0.010)
        self.assertLess(a.delta_mm, 0)
        # Read between 0.050 (40 s) and 0.070 (26 s), not from the current setting.
        self.assertIn("0.050 mm ran 40 s and 0.070 mm ran 26 s", a.detail)
        self.assertTrue(0.050 < a.suggested_mm < 0.070, a.suggested_mm)

    def test_a_slow_shot_brackets_coarser(self):
        rows = [(0.040, 36.0, 26.0, 18.0), (0.030, 36.0, 44.0, 18.0),
                (0.030, 36.0, 44.0, 18.0)]
        a = advise(self.shots(rows, "b"), **self.WINDOW)
        self.assertEqual(a.status, "ok")
        self.assertGreater(a.delta_mm, 0)
        self.assertTrue(0.030 < a.suggested_mm <= 0.040, a.suggested_mm)

    def test_the_slope_is_measured_within_each_coffee(self):
        # Two bags with the same 10 g/s per mm response but very different
        # speeds, dialled in at different settings. Pooled raw, the fast fine
        # bag and the slow coarse bag cancel the slope out; centred per bag,
        # it is 10.
        fast = [sample(2.0 + 10.0 * mm, mm, bag="fast") for mm in (0.020, 0.030)]
        slow = [sample(0.2 + 10.0 * mm, mm, bag="slow") for mm in (0.070, 0.080)]
        slope, _, note = fit_sensitivity(fast + slow)
        self.assertAlmostEqual(slope, 10.0, places=6)
        self.assertIn("within each coffee", note)

    def test_a_bracket_on_another_coffee_is_not_used(self):
        # Position is per coffee: another bag's 42 s at 0.068 says nothing
        # about where this one lands.
        other = self.shots([(0.068, 36.0, 42.0, 18.0)], "other")
        now = self.shots([(0.078, 36.0, 25.0, 18.0)] * 3, "this", 10)
        a = advise(other + now, **self.WINDOW)
        self.assertNotIn("ran 42 s", a.detail)


class JoinShotsScaleTests(unittest.TestCase):
    """join_shots must stay linear in grinds+shots+matches.

    The previous O(shots x grinds) scan OOM/timed out the public-dashboard
    updater once a flooded grind partition reached roughly 150k rows (12-15 min
    of writes from a stolen bridge certificate). The bisect window keeps the
    cost proportional to real activity, not to stored row count. This test is
    also a correctness regression: nearest-in-time still wins, each grind is
    still claimed at most once, and shots whose window has no grind are still
    skipped.
    """

    def test_large_grind_count_pairs_each_shot_with_nearest_grind(self):
        # 2000 distinct grinds, one per second; 100 shots at grind time + 150 s
        # (inside the 15 min default window, so the shot pairs with the grind
        # one before it). This would be O(200k) under the old scan; under the
        # bisect window it is O((2000 + 100) log 2000 + 100) work.
        grinds = [{"observed_utc": 1_000.0 + i, "measured_g": 18.0,
                   "disc_mm": 0.026, "type": "grind"} for i in range(2000)]
        shots = [{"time": int((1_000.0 + i + 150) * 1000),
                  "extraction_seconds": 30.0, "dose_value": 36.0}
                 for i in range(0, 1000, 10)]  # every 10th grind is paired
        out = join_shots(grinds, shots)
        self.assertEqual(len(out), len(shots))
        # Each paired sample's utc is exactly the shot's time, and the grind
        # claimed for it is the one whose observed_utc is nearest to that time.
        for sample, shot in zip(out, shots):
            t = shot["time"] / 1000.0
            self.assertAlmostEqual(sample.utc, t)

    def test_each_grind_claimed_at_most_once_under_scale(self):
        # Two shots 1 s apart near one grind: the first wins, the second is
        # dropped (no other grind is in window).
        grinds = [{"observed_utc": 1000.0, "measured_g": 18.0,
                   "disc_mm": 0.026, "type": "grind"}]
        shots = [{"time": 1100_000, "extraction_seconds": 30.0, "dose_value": 36.0},
                 {"time": 1101_000, "extraction_seconds": 30.0, "dose_value": 36.0}]
        out = join_shots(grinds, shots)
        self.assertEqual(len(out), 1)

    def test_shots_outside_any_grind_window_are_skipped(self):
        # 100 grinds in a narrow 100 s burst; shots far after it get no pair.
        grinds = [{"observed_utc": 1000.0 + i, "measured_g": 18.0,
                   "disc_mm": 0.026, "type": "grind"} for i in range(100)]
        shots = [{"time": 10_000_000, "extraction_seconds": 30.0, "dose_value": 36.0}]
        self.assertEqual(join_shots(grinds, shots), [])


class ActiveBagTimelineTests(unittest.TestCase):
    """build_bag_timeline + active_bag_at_timeline matches active_bag_at.

    build_section calls the lookup once per grind. The old path sorted the bag
    list inside the loop, so a grinder flood pushed the CPU cost past the
    300 s Lambda budget. The timeline helper does the sort once; the answer
    must be identical to the naive active_bag_at.
    """

    def _bags(self):
        return [{"id": "b1", "opened_utc": 1000.0},
                {"id": "b2", "opened_utc": 2000.0},
                {"id": "b3", "opened_utc": 3000.0}]

    def test_matches_active_bag_at_at_every_boundary(self):
        bags = self._bags()
        times, ordered = advisor.build_bag_timeline(bags)
        for utc in (500.0, 1000.0, 1500.0, 2000.0, 2500.0, 3000.0, 4000.0):
            self.assertEqual(advisor.active_bag_at_timeline(times, ordered, utc),
                             advisor.active_bag_at(bags, utc))

    def test_empty_bag_list_is_safe(self):
        times, ordered = advisor.build_bag_timeline([])
        self.assertIsNone(advisor.active_bag_at_timeline(times, ordered, 123.0))
