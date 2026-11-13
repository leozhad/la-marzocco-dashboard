import test from 'node:test';
import assert from 'node:assert/strict';
import { targetNote } from '../web/grinder.mjs';

/* Regression tests for a specific wrong state the live dashboard was in.
 *
 * No target had ever been saved, so the advisor measured against the 28 s
 * fallback in grinder_feed.py while real shots ran 32-39 s. The page said "go
 * coarser by 0.010 mm" - arithmetically correct against a number the owner had
 * never chosen or seen. Nothing on screen distinguished that fallback from a
 * decision, so the advice looked settled.
 *
 * These assert the note now says which targets are defaults, and names the gap
 * between the target and the measured time when that gap is what drives the
 * advice.
 */

// The real numbers from the dashboard at the time: 28 s target, 36.7 s actual.
const LIVE = { target_flow: 1.309, target_time_s: 28, observed_time_s: 36.7 };
const LIVE_TARGETS = { ratio: 2.0, time_s: 28 };

test('an unsaved target is labelled a default, with the measured gap named', () => {
  const note = targetNote(LIVE, LIVE_TARGETS, { ratio: false, time_s: false });
  assert.match(note, /28 s at 1:2\.0/);
  assert.match(note, /time and ratio still default/);
  assert.match(note, /you pull 37 s/);
});

test('a target the owner chose is not called a default', () => {
  const note = targetNote(LIVE, LIVE_TARGETS, { ratio: true, time_s: true });
  assert.doesNotMatch(note, /default/);
  // The gap is still worth naming: it is why the advice is non-zero.
  assert.match(note, /you pull 37 s/);
});

test('only the unset target is named when one of the two was chosen', () => {
  const timeOnly = targetNote(LIVE, LIVE_TARGETS, { ratio: true, time_s: false });
  assert.match(timeOnly, /time still default/);
  assert.doesNotMatch(timeOnly, /ratio still default/);

  const ratioOnly = targetNote(LIVE, LIVE_TARGETS, { ratio: false, time_s: true });
  assert.match(ratioOnly, /ratio still default/);
  assert.doesNotMatch(ratioOnly, /time still default/);
});

test('a small gap is left unmentioned, since shot-to-shot noise is not news', () => {
  const close = targetNote({ target_flow: 1.3, target_time_s: 28, observed_time_s: 30 },
                           LIVE_TARGETS, { ratio: true, time_s: true });
  assert.doesNotMatch(close, /you pull/);
  // 5 s is the threshold, so it is included at exactly 5.
  const atThreshold = targetNote({ target_flow: 1.3, target_time_s: 28, observed_time_s: 33 },
                                 LIVE_TARGETS, { ratio: true, time_s: true });
  assert.match(atThreshold, /you pull 33 s/);
});

test('a gap is named when the shot is faster than the target too, not just slower', () => {
  const fast = targetNote({ target_flow: 1.3, target_time_s: 36, observed_time_s: 25 },
                          { ratio: 2, time_s: 36 }, { ratio: true, time_s: true });
  assert.match(fast, /you pull 25 s/);
});

test('an older payload without the flag claims nothing either way', () => {
  for (const chosen of [undefined, {}, null]) {
    const note = targetNote(LIVE, LIVE_TARGETS, chosen ?? {});
    assert.doesNotMatch(note, /default/,
      'absence of the flag must not be read as "chosen" or as "default"');
    assert.match(note, /28 s at 1:2\.0/);
  }
});

test('a missing observed time never produces a NaN or a bogus gap', () => {
  for (const observed of [null, undefined, NaN, Infinity]) {
    const note = targetNote({ target_flow: 1.3, target_time_s: 28, observed_time_s: observed },
                            LIVE_TARGETS, { ratio: true, time_s: true });
    assert.doesNotMatch(note, /NaN|Infinity|you pull/);
  }
});
