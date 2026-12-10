"""Grind-adjustment advisor.

Joins grinds recorded by the grinder bridge to shots reported by the La Marzocco
cloud, then suggests how much to move the grind setting for the next shot.

WHAT IT ACTUALLY TARGETS, AND WHY IT IS NOT THE RATIO
-----------------------------------------------------
The obvious goal is "hit my target ratio", but on this setup the ratio is already
controlled by hardware at both ends: the grinder doses by weight and the machine
stops by weight. Measured over a real week, yield varies about +/-1 g against a
36 g target while shot time swings by ten seconds. The ratio is not the loose
variable; **time is**, and the only control for it is grind size.

So the advisor targets a **flow rate** (yield / time, g/s) at whatever ratio is set,
and reports the equivalent shot time. Flow is used rather than raw time because it
divides out the +/-1 g yield wobble, which would otherwise look like a grind problem.

THE MODEL
---------
For a given coffee, over a small range, flow responds roughly linearly to the grind
setting:

    flow ~= intercept(bag) + sensitivity * grind_mm

`sensitivity` (g/s per mm) is mostly a property of the burrs, so it is pooled across
every bag that has grind variation. `intercept` is a property of the coffee and is
fitted per bag, which is why bag markers matter: without them a bean change is
attributed to the grind change that happened near it.

A suggestion is then simply:

    delta_grind = (target_flow - observed_flow) / sensitivity

HONESTY CONSTRAINTS
-------------------
These are the difference between advice and noise, and each is enforced below:

* **Sensitivity must be identifiable.** It needs shots at two or more grind settings.
  Until then there is no defensible number, and the advisor says so and proposes a
  deliberate probe rather than inventing a coefficient.
* **Single shots are not evidence.** Shot-to-shot flow varies enough that one shot
  cannot justify a change; the advisor uses a median over recent shots at the current
  setting.
* **A deadband.** Inside it, the answer is "leave it alone". Without this the advisor
  chases noise and oscillates.
* **Clamped steps.** A suggestion larger than the burrs can usefully resolve is
  reported as the clamped value, flagged.
* **Settings the dial can reach.** The grinder only sets even thousandths of a
  millimetre (0.026, 0.028, 0.030 ...), so every suggested setting is rounded onto
  that grid. A suggestion the owner cannot dial in is not advice.
* **Confounds are declared.** If the grind and the bag changed close together, the
  affected shots are excluded and the reason is reported.
"""

from __future__ import annotations

import datetime as dt
import math
import statistics
from dataclasses import dataclass, field

# Pair a grind with the shot that follows it within this window.
DEFAULT_MATCH_WINDOW_S = 15 * 60
# ...and tolerate a grind that was OBSERVED slightly after its shot.
#
# observed_utc is when the bridge first saw the grind, not when it happened. The
# bridge polls every two minutes, so a shot pulled straight after grinding can
# finish before the poll that notices the grind: the grind is then stamped after
# the shot it produced, and a strictly-before match drops the pair silently. That
# is exactly what happened to a 29.9 s shot whose grind was recorded 19 seconds
# "later", leaving the advisor reading one shot where there were two.
#
# Three minutes covers a 120 s poll interval plus a long shot, with margin. It is
# deliberately smaller than the gap between two drinks made back to back, and the
# nearest-match rule below is what keeps the two apart when it is not.
DEFAULT_OBSERVE_SKEW_S = 3 * 60
# Smallest grind step worth suggesting, mm. Below this, say "no change".
DEFAULT_DEADBAND_MM = 0.002
# Largest single suggestion, mm. Bigger moves should be made in stages.
DEFAULT_MAX_STEP_MM = 0.010
# The grinder's dial only sets even thousandths of a millimetre: 0.026, 0.028,
# 0.030, never 0.027. Every setting the advisor names is rounded onto this grid,
# because "set it to 0.083 mm" is a number the owner cannot dial in. Its recorded
# settings agree: every disc_mm the bridge has reported is even.
GRIND_STEP_MM = 0.002
# Shots at the current setting to median over before trusting an observation.
DEFAULT_MIN_SHOTS = 3
# Shots within this many seconds of a bag change are treated as confounded.
BAG_CHANGE_GUARD_S = 60 * 60


@dataclass
class Sample:
    """One grind joined to the shot it produced."""

    utc: float
    dose_g: float
    yield_g: float
    time_s: float
    grind_mm: float | None
    bag: str | None = None
    days_off_roast: float | None = None
    confounded: str | None = None

    @property
    def flow(self) -> float:
        return self.yield_g / self.time_s

    @property
    def ratio(self) -> float:
        return self.yield_g / self.dose_g


@dataclass
class Advice:
    status: str  # ok | need_probe | insufficient_data | on_target
    headline: str
    detail: str
    delta_mm: float | None = None
    suggested_mm: float | None = None
    current_mm: float | None = None
    observed_flow: float | None = None
    target_flow: float | None = None
    observed_time_s: float | None = None
    target_time_s: float | None = None
    # The time window, when one is in use. Separate from target_time_s, which
    # stays the single number a correction aims at, so the page can show both
    # "aiming at 33 s" and "30-36 s is fine" without recomputing either.
    time_min_s: float | None = None
    time_max_s: float | None = None
    # What the shot should weigh. From the scale's own dose setting when known,
    # so the page can say where the number came from rather than implying the
    # dashboard chose it.
    target_yield_g: float | None = None
    sensitivity: float | None = None
    shots_used: int = 0
    caveats: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if v is not None}
        d["caveats"] = self.caveats
        return d


def join_shots(grinds, lm_shots, window_s: float = DEFAULT_MATCH_WINDOW_S,
               bag_changes=(), skew_s: float = DEFAULT_OBSERVE_SKEW_S) -> list[Sample]:
    """Pair each espresso shot with the grind that produced it.

    `grinds` need `observed_utc`, `measured_g` and optionally `disc_mm`/`bag`.
    `lm_shots` need `time` (epoch ms), `extraction_seconds` and `dose_value` (yield).

    Matching uses the bridge's own arrival time, never the grinder's clock, which has
    no NTP and on the reference unit runs six hours off.

    That arrival time is an observation, not the event: the bridge polls every two
    minutes, so a grind can be first seen AFTER the shot it produced has already
    finished. Pairing therefore allows a bounded amount of skew in both
    directions and takes the nearest grind rather than the latest one, with each
    grind claimable only once. Requiring the grind to be strictly earlier looks
    like causality but is really an assumption about polling, and it silently
    dropped shots pulled straight after grinding.
    """
    grinds = sorted((g for g in grinds if g.get("type", "grind") == "grind"),
                    key=lambda g: g["observed_utc"])
    out: list[Sample] = []
    # A grind produces one drink, so it may not be claimed twice. Without this,
    # widening the window to tolerate observation skew would let two shots a
    # minute apart both attach to the same grind and double-count its dose.
    claimed: set[int] = set()
    for shot in sorted(lm_shots, key=lambda s: s["time"]):
        t = shot["time"] / 1000.0
        candidates = [(i, g) for i, g in enumerate(grinds)
                      if i not in claimed
                      and -skew_s <= t - g["observed_utc"] <= window_s]
        if not candidates:
            continue
        # Nearest in time, not simply the latest. With a tolerance on both sides
        # "latest" could reach past the shot and take the next drink's grind.
        i, g = min(candidates, key=lambda pair: abs(t - pair[1]["observed_utc"]))
        claimed.add(i)
        dose = g.get("measured_g") or g.get("target_g")
        if not dose or not shot.get("extraction_seconds") or not shot.get("dose_value"):
            continue
        confounded = None
        for change in bag_changes:
            if abs(t - change) <= BAG_CHANGE_GUARD_S:
                confounded = "bag changed within an hour of this shot"
        out.append(Sample(
            utc=t,
            dose_g=float(dose),
            yield_g=float(shot["dose_value"]),
            time_s=float(shot["extraction_seconds"]),
            grind_mm=g.get("disc_mm"),
            bag=g.get("bag"),
            days_off_roast=g.get("days_off_roast"),
            confounded=confounded,
        ))
    return out


def fit_sensitivity(samples: list[Sample]) -> tuple[float | None, int, str]:
    """Pooled flow-vs-grind slope, g/s per mm.

    Returns (slope, shots_used, note). slope is None when the data cannot identify
    it, which is the normal state until the grind has been deliberately varied.
    Within each bag, settings are reduced to their median flow before fitting, so a
    bag with many shots at one setting cannot dominate.
    """
    usable = [s for s in samples if s.grind_mm is not None and not s.confounded]
    if len(usable) < 2:
        return None, len(usable), "not enough shots with a recorded grind setting"

    by_bag: dict[str | None, dict[float, list[float]]] = {}
    for s in usable:
        by_bag.setdefault(s.bag, {}).setdefault(round(s.grind_mm or 0, 4), []).append(s.flow)

    pairs: list[tuple[float, float]] = []
    for settings in by_bag.values():
        if len(settings) < 2:
            continue  # one setting in this bag tells us nothing about the slope
        for mm, flows in settings.items():
            pairs.append((mm, statistics.median(flows)))

    if len(pairs) < 2:
        return None, len(usable), (
            "every shot so far is at the same grind setting, so the response to a "
            "grind change cannot be measured yet"
        )

    mean_x = statistics.fmean(x for x, _ in pairs)
    mean_y = statistics.fmean(y for _, y in pairs)
    denom = sum((x - mean_x) ** 2 for x, _ in pairs)
    if denom == 0:
        return None, len(usable), "no grind variation to fit against"
    slope = sum((x - mean_x) * (y - mean_y) for x, y in pairs) / denom
    if slope == 0:
        return None, len(usable), "measured response to grind changes is zero so far"
    return slope, len(usable), f"fitted across {len(pairs)} grind settings"


def _window_text(low: float, high: float) -> str:
    """How a time target reads: a window when it is one, a number when it is not."""
    if high > low:
        return f"{low:.0f}-{high:.0f} s"
    return f"{low:.0f} s"


def snap_to_dial(mm: float, step: float = GRIND_STEP_MM) -> float:
    """The nearest setting the grinder's dial can actually be set to."""
    return round(round(mm / step) * step, 4)


def dial_move(current_mm: float | None, delta: float, max_step_mm: float,
              step: float = GRIND_STEP_MM) -> float:
    """Turn a wanted change into one the dial can make, in mm.

    With the current setting known, the SETTING is rounded onto the grid and the
    change is whatever gets there, so even a reading that somehow arrived off the
    grid is answered with a setting that can be dialled. Without it, the change
    itself is rounded to whole dial steps. Rounding never takes the move past
    `max_step_mm`: if it would, it falls back one step towards where it started.
    """
    if current_mm is None:
        move = snap_to_dial(delta, step)
    else:
        move = round(snap_to_dial(current_mm + delta, step) - current_mm, 4)
    if abs(move) > max_step_mm + 1e-9:
        move = round(move - math.copysign(step, move), 4)
    return move


def _probe_step(max_step_mm: float, step: float = GRIND_STEP_MM) -> float:
    """A deliberate test move: about half the largest step, in whole dial steps.

    Half of 0.010 mm is 0.005, which the dial cannot do, so this rounds up to
    0.006 rather than down to 0.004: a probe exists to produce a change big
    enough to measure, and the smaller choice is closer to the noise.
    """
    steps = max(1, math.ceil(max_step_mm / 2 / step - 1e-9))
    return round(min(steps * step, max(step, max_step_mm)), 4)


def advise(samples: list[Sample], target_ratio: float = 2.0,
           target_time_s: float = 28.0, *,
           target_yield_g: float | None = None,
           time_min_s: float | None = None,
           time_max_s: float | None = None,
           deadband_mm: float = DEFAULT_DEADBAND_MM,
           max_step_mm: float = DEFAULT_MAX_STEP_MM,
           min_shots: int = DEFAULT_MIN_SHOTS,
           bag_names: dict[str, str] | None = None) -> Advice:
    """Recommend a grind change for the next shot.

    Two targets, from two different places:

    * How much comes out. `target_yield_g` is the scale's own dose setting when
      it is known - the number the machine actually stops the shot at - and the
      ratio is then derived rather than chosen. `target_ratio` is the fallback
      for when the scale has never been seen, since it is the only way left to
      guess a yield from the dose.
    * How long it should take. `time_min_s`..`time_max_s` is a window, because
      that is how dialling in actually works: anywhere inside it is right, and
      there is nothing to correct. A single `target_time_s` is kept as the
      fallback and is treated as a window of zero width, which is the old
      behaviour exactly.

    The window matters more than it looks. With a point target, a shot two
    seconds off reads as needing a correction, so the advice never settles and
    every reading invites a change - which is how you chase noise down a hole.
    With a window, a 33 second shot against 30-36 is simply correct.
    """
    caveats: list[str] = []
    if not samples:
        return Advice("insufficient_data", "No matched shots yet",
                      "A suggestion needs grinds paired with the shots they produced. "
                      "Those appear once the bridge is running.")

    latest = samples[-1]
    bag = latest.bag
    in_bag = [s for s in samples if s.bag == bag]
    if latest.confounded:
        caveats.append(f"Most recent shot excluded: {latest.confounded}.")

    # The window, defaulting to the point target so the old call still means
    # what it did. Tolerate the two bounds arriving the wrong way round rather
    # than producing a window nothing can ever be inside.
    low = time_min_s if time_min_s is not None else target_time_s
    high = time_max_s if time_max_s is not None else target_time_s
    if low > high:
        low, high = high, low
    # What a correction aims at: the middle of the window, not an edge. Aiming
    # at an edge lands you on the boundary, where the next shot's ordinary
    # variation puts you back outside it.
    aim_time = (low + high) / 2

    # How much should come out. The scale's setting when known - that is the
    # weight the machine stops at, so it is the truth rather than an inference -
    # and otherwise dose times the ratio.
    if target_yield_g is not None and target_yield_g > 0:
        target_yield = target_yield_g
    else:
        target_yield = latest.dose_g * target_ratio

    # Target flow implied by that yield over the middle of the time window.
    target_flow = target_yield / aim_time

    current_mm = latest.grind_mm
    at_setting = [s for s in in_bag
                  if s.grind_mm is not None and current_mm is not None
                  and abs(s.grind_mm - current_mm) < 1e-9 and not s.confounded]
    if not at_setting:
        at_setting = [s for s in in_bag if not s.confounded]

    if not at_setting:
        return Advice("insufficient_data", "Not enough clean shots",
                      "Every recent shot is confounded by a bag change. Pull two or "
                      "three more on the current beans and setting.", caveats=caveats)

    observed_flow = statistics.median(s.flow for s in at_setting)
    observed_time = statistics.median(s.time_s for s in at_setting)
    if len(at_setting) < min_shots:
        caveats.append(
            f"Based on {len(at_setting)} shot(s) at this setting; {min_shots} gives a "
            "more reliable read, since shot-to-shot flow varies on its own."
        )
    # Opening a bag resets where you are, not how far a millimetre moves you. The
    # per-bag intercept is refitted from scratch; the pooled sensitivity carries over,
    # which is what makes a sensible step size possible on shot one of a new bag.
    if len(in_bag) < min_shots:
        caveats.append(
            f"New bag ({(bag_names or {}).get(bag) or bag or 'unnamed'}): "
            "position is being re-learned from "
            f"{len(in_bag)} shot(s), but the step size is carried over from previous "
            "bags, so the suggested move should still be about the right size."
        )

    observed_yield = observed_flow * observed_time
    slowest_ok_flow = target_yield / high
    fastest_ok_flow = target_yield / low
    in_window = slowest_ok_flow <= observed_flow <= fastest_ok_flow

    # Checked before the sensitivity fit, not after, because a shot that is
    # already right needs no grinder model at all. Asking for a deliberate probe
    # move - "change the grind and pull three more" - when the shot is landing in
    # the window is actively bad advice: it breaks something that works in order
    # to learn a number only needed for fixing it.
    if in_window:
        detail = (
            f"Flow is {observed_flow:.2f} g/s. That is {observed_yield:.1f} g in "
            f"{observed_time:.0f} s, inside the {_window_text(low, high)} window "
            f"for {target_yield:.0f} g, so there is nothing to change."
        )
        return Advice(
            status="on_target",
            headline=(f"Leave the grind at {current_mm:.3f} mm"
                      if current_mm is not None else "Leave it where it is"),
            detail=detail,
            delta_mm=0.0, current_mm=current_mm, suggested_mm=current_mm,
            observed_flow=round(observed_flow, 3), target_flow=round(target_flow, 3),
            observed_time_s=round(observed_time, 1), target_time_s=aim_time,
            time_min_s=low, time_max_s=high, target_yield_g=round(target_yield, 1),
            shots_used=len(at_setting), caveats=caveats,
        )

    slope, n_used, note = fit_sensitivity(samples)

    # THE SIGN IS PHYSICS, NOT A FIT PARAMETER. A finer grind (fewer mm) puts
    # more resistance in the puck and SLOWS the shot, so flow must rise with mm
    # and a usable slope is positive. A negative one cannot be the grinder's
    # response; it is something else moving at the same time as the grind -
    # channeling as the grind gets very fine, a lighter dose, a new coffee.
    #
    # Found on 2026-11-20: four shots on a new bag at 0.058, 0.048, 0.038 and
    # 0.028 mm ran 27.4, 21.5, 24.9 and 24.0 s - finer and finer, never slower -
    # and the doses fell from 18.45 g to 17.3 g on the way. The fit came out at
    # -2.68 g/s per mm, and dividing a "too fast" gap by a negative slope
    # flipped the advice: a 24 s shot against a 30-36 s window was told to go
    # 0.010 mm COARSER. Acting on that would have made it faster still.
    #
    # So a wrong-signed slope is not used at all. The advisor falls back to the
    # probe below, in the physically right direction, and says why.
    wrong_sign = slope is not None and slope <= 0
    if wrong_sign:
        note = (f"going finer has not slowed these shots - the fitted response is "
                f"{slope:+.2f} g/s per mm, the wrong way round for a grinder - so it "
                f"is not used. That usually means something else changed with the "
                f"grind: channeling at a very fine setting, a lighter dose, or a "
                f"new coffee")
        caveats = caveats + [
            "Finer has not been slowing these shots, which the grind alone cannot "
            "do. Check the dose and the puck preparation before going finer still."]
        slope = None

    if slope is None:
        # Toward the target, never by default in one direction. Coarser makes a
        # shot faster, so a shot that is already too fast goes finer. This used
        # to be `+ step` unconditionally - always coarser - which was wrong for
        # every probe on a fast shot.
        step = _probe_step(max_step_mm)
        if observed_flow > target_flow:
            step = -step
        step = dial_move(current_mm, step, max_step_mm)
        way = "finer" if step < 0 else "coarser"
        lead = (f"The response to grind changes cannot be trusted yet ({note})."
                if wrong_sign else
                f"The grind setting has not varied enough to measure how this grinder "
                f"responds ({note}).")
        return Advice(
            status="need_probe",
            headline=(f"Set the grind to {current_mm + step:.3f} mm as a test "
                      f"({abs(step):.3f} {way})"
                      if current_mm is not None
                      else f"Try {abs(step):.3f} mm {way} as a test"),
            detail=(
                f"{lead} Rather than guess, go about {abs(step):.3f} mm {way}, pull "
                f"two or three shots, and a real estimate becomes possible. Flow is "
                f"currently {observed_flow:.2f} g/s ({observed_time:.0f} s) against a "
                f"target of {target_flow:.2f} g/s ({_window_text(low, high)})."
            ),
            delta_mm=step,
            suggested_mm=None if current_mm is None else round(current_mm + step, 4),
            current_mm=current_mm,
            observed_flow=round(observed_flow, 3),
            target_flow=round(target_flow, 3),
            observed_time_s=round(observed_time, 1),
            target_time_s=aim_time,
            time_min_s=low, time_max_s=high,
            target_yield_g=round(target_yield, 1),
            shots_used=len(at_setting),
            caveats=caveats,
        )

    delta = (target_flow - observed_flow) / slope
    direction = "coarser" if delta > 0 else "finer"

    # Inside the window there is nothing to correct, whatever the arithmetic says
    # the implied change is: a 33 second shot against 30-36 is right, and moving
    # the grind 0.004 mm "towards" the middle of a window it is already inside is
    # noise presented as advice.
    #
    # Tested as a flow band rather than on the observed time, which is the
    # correction that matters. Time alone does not say the shot was right: a
    # 30.8 g shot in 33 s sits dead centre of 30-36 and is 5 g short, and
    # checking the clock would have called it on target. Flow is yield over
    # time, so requiring the flow to fall between "the target weight at the slow
    # end of the window" and "the target weight at the fast end" requires both
    # the weight and the clock to be right together.
    #
    # When the scale is driving the yield this is close to equivalent, since the
    # machine stops at the weight and only the time is free. It stops being
    # equivalent exactly when the scale is not in control, which is when the
    # looser check would start quietly passing bad shots.
    # Out of the window, but by less than the grinder can usefully be moved.
    if abs(delta) < deadband_mm:
        why = (f"The implied change is {delta:+.4f} mm, smaller than is worth "
               f"acting on.")
        return Advice(
            status="on_target",
            headline=(f"Leave the grind at {current_mm:.3f} mm"
                      if current_mm is not None else "Leave it where it is"),
            detail=(
                f"Flow is {observed_flow:.2f} g/s ({observed_time:.0f} s) against a "
                f"target of {target_flow:.2f} g/s "
                f"({_window_text(low, high)}). {why}"
            ),
            delta_mm=0.0, current_mm=current_mm, suggested_mm=current_mm,
            observed_flow=round(observed_flow, 3), target_flow=round(target_flow, 3),
            observed_time_s=round(observed_time, 1), target_time_s=aim_time,
            time_min_s=low, time_max_s=high, target_yield_g=round(target_yield, 1),
            sensitivity=round(slope, 3), shots_used=len(at_setting), caveats=caveats,
        )

    implied = delta
    clamped = abs(delta) > max_step_mm
    if clamped:
        caveats.append(
            f"Implied change is {delta:+.4f} mm; clamped to {max_step_mm:.3f} mm. "
            "Move in stages and re-check rather than all at once."
        )
        delta = max_step_mm if delta > 0 else -max_step_mm

    # Onto the dial. The deadband above is at least one dial step by default, so
    # this only rounds the size of a move, never cancels one; a caller with a
    # smaller deadband can still land on zero, and that is "leave it".
    delta = dial_move(current_mm, delta, max_step_mm)
    if delta == 0:
        return Advice(
            status="on_target",
            headline=(f"Leave the grind at {current_mm:.3f} mm"
                      if current_mm is not None else "Leave it where it is"),
            detail=(
                f"Flow is {observed_flow:.2f} g/s ({observed_time:.0f} s) against a "
                f"target of {target_flow:.2f} g/s ({_window_text(low, high)}). "
                f"The implied change is {implied:+.4f} mm, less than one "
                f"{GRIND_STEP_MM:.3f} mm step on the grinder's dial."
            ),
            delta_mm=0.0, current_mm=current_mm, suggested_mm=current_mm,
            observed_flow=round(observed_flow, 3), target_flow=round(target_flow, 3),
            observed_time_s=round(observed_time, 1), target_time_s=aim_time,
            time_min_s=low, time_max_s=high, target_yield_g=round(target_yield, 1),
            sensitivity=round(slope, 3), shots_used=len(at_setting), caveats=caveats,
        )
    if clamped or abs(implied - delta) < 1e-6:
        closes = f"{delta:+.3f} mm should close the gap."
    else:
        closes = (f"about {implied:+.4f} mm would close the gap, and {delta:+.3f} mm "
                  f"is the nearest the dial can do in its {GRIND_STEP_MM:.3f} mm steps.")
    direction = "coarser" if delta > 0 else "finer"

    return Advice(
        status="ok",
        headline=(
            f"Set the grind to {current_mm + delta:.3f} mm"
            f" ({abs(delta):.3f} {direction})"
            if current_mm is not None
            else f"Go {direction} by {abs(delta):.3f} mm"
        ),
        detail=(
            f"Flow is {observed_flow:.2f} g/s ({observed_time:.0f} s) against a target "
            f"of {target_flow:.2f} g/s ({_window_text(low, high)}). On {n_used} shots with "
            f"a recorded setting, this grinder moves about {slope:.2f} g/s per mm, so "
            f"{closes}"
        ),
        delta_mm=round(delta, 4),
        suggested_mm=None if current_mm is None else round(current_mm + delta, 4),
        current_mm=current_mm,
        observed_flow=round(observed_flow, 3),
        target_flow=round(target_flow, 3),
        observed_time_s=round(observed_time, 1),
        target_time_s=aim_time,
        time_min_s=low, time_max_s=high,
        target_yield_g=round(target_yield, 1),
        sensitivity=round(slope, 3),
        shots_used=len(at_setting),
        caveats=caveats,
    )

# --- Bags -------------------------------------------------------------------------
#
# A bag has three states, which mirrors how coffee is actually handled:
#
#   on_deck   bought and logged, not yet in the grinder. Logged at purchase so the
#             roast date is captured while the label is still in hand -- by the time
#             the beans are decanted into a storage container the label is usually
#             gone, and days-off-roast is one of the advisor's inputs.
#   active    currently in the grinder. At most one at a time.
#   finished  superseded by a later bag.
#
# Opening a bag is the event the advisor cares about: it resets the per-bag
# intercept while the pooled grind sensitivity carries over.

BAG_STATES = ("on_deck", "active", "finished")


def validate_bag(bag: dict) -> list[str]:
    """Return a list of problems; empty means acceptable."""
    problems = []
    if not str(bag.get("name", "")).strip():
        problems.append("a bag needs a name")
    state = bag.get("status", "on_deck")
    if state not in BAG_STATES:
        problems.append(f"status must be one of {', '.join(BAG_STATES)}")
    roasted = bag.get("roast_date")
    if roasted:
        try:
            dt.date.fromisoformat(str(roasted))
        except ValueError:
            problems.append("roast_date must be YYYY-MM-DD")
    if state == "active" and not bag.get("opened_utc"):
        problems.append("an active bag needs opened_utc")
    return problems


def bag_label(bag: dict | None) -> str:
    """How a bag should be named to a human: "Roaster Name".

    The caveats used to print the bag's internal id - "New bag
    (bag-mwepdk720zw4)" - which is the one string in the advice that nobody can
    act on. The id is a storage key; the roaster and the name are what is
    written on the bag sitting next to the grinder.

    Falls back to whatever is present, and finally to the id, because a caveat
    that silently drops its subject is worse than one naming an id.
    """
    if not isinstance(bag, dict):
        return ""
    roaster = (bag.get("roaster") or "").strip()
    name = (bag.get("name") or "").strip()
    if roaster and name:
        return f"{roaster} {name}"
    return name or roaster or (bag.get("id") or "")


def bag_labels(bags: list[dict] | None) -> dict[str, str]:
    """id -> label, for resolving a Sample's bag id back to something readable."""
    out: dict[str, str] = {}
    for bag in bags or []:
        if isinstance(bag, dict) and bag.get("id"):
            label = bag_label(bag)
            if label:
                out[bag["id"]] = label
    return out


def open_bag(bags: list[dict], bag_id: str, when: float) -> list[dict]:
    """Move a bag to active, finishing whichever bag was active before it.

    Returns a new list; the input is not modified. Unknown ids are ignored rather
    than raising, so a stale client cannot wedge the collector.
    """
    out = []
    for b in bags:
        b = dict(b)
        if b.get("id") == bag_id:
            b["status"] = "active"
            b.setdefault("opened_utc", when)
        elif b.get("status") == "active":
            b["status"] = "finished"
            b.setdefault("finished_utc", when)
        out.append(b)
    return out


def active_bag_at(bags: list[dict], utc: float) -> dict | None:
    """Which bag was in the grinder at a given moment.

    Resolved by opened_utc rather than by current status, so historical shots are
    attributed to the bag that was actually in use at the time, not to whatever is
    in the grinder now.
    """
    opened = sorted(
        (b for b in bags if b.get("opened_utc") and b["opened_utc"] <= utc),
        key=lambda b: b["opened_utc"],
    )
    return opened[-1] if opened else None


def days_off_roast(bag: dict | None, utc: float) -> float | None:
    if not bag or not bag.get("roast_date"):
        return None
    try:
        roasted = dt.date.fromisoformat(str(bag["roast_date"]))
    except ValueError:
        return None
    shot_day = dt.datetime.fromtimestamp(utc, dt.UTC).date()
    return (shot_day - roasted).days


def bag_change_times(bags: list[dict]) -> list[float]:
    """Every moment a bag was opened, for the confound guard in join_shots()."""
    return sorted(b["opened_utc"] for b in bags if b.get("opened_utc"))


def annotate_bags(samples: list[Sample], bags: list[dict]) -> list[Sample]:
    """Attach the bag in use and days-off-roast to each sample, in place."""
    for s in samples:
        bag = active_bag_at(bags, s.utc)
        if bag:
            s.bag = bag.get("id") or bag.get("name")
            s.days_off_roast = days_off_roast(bag, s.utc)
    return samples
