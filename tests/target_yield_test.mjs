import test from 'node:test';
import assert from 'node:assert/strict';
import { targetYield } from '../web/grinder.mjs';

/* The targets form takes a ratio and a time, neither of which is the number you
 * weigh on the scale. These assert that the grams you are aiming for are
 * recovered from values already on screen, rather than asked for again.
 *
 * The identity being relied on is the advisor's own definition:
 *   target_flow = (dose * ratio) / time      (src/advisor.py:212)
 * so  target_flow * time = dose * ratio      = the grams out
 * and (target_flow * time) / ratio = dose    = what the grinder weighed
 */

test('target yield is recovered from the flow target and the time', () => {
  // Live values read off the dashboard: 1.309 g/s over 28 s at 1:2.04.
  const out = targetYield({ target_flow: 1.309, target_time_s: 28 }, { ratio: 2.036, time_s: 28 });
  assert.equal(out.value, '36.7 g');
  // 36.652 / 2.036 = 18.0, the dose the grinder actually reported.
  assert.equal(out.note, 'out of 18.0 g in, at 1:2.04');
});

test('a round 18 in at 1:2 reads as 36 out', () => {
  const out = targetYield({ target_flow: 36 / 28, target_time_s: 28 }, { ratio: 2, time_s: 28 });
  assert.equal(out.value, '36.0 g');
  assert.equal(out.note, 'out of 18.0 g in, at 1:2.00');
});

test('the time target is taken from the advice, falling back to the form', () => {
  const fromAdvice = targetYield({ target_flow: 2, target_time_s: 30 }, { ratio: 2, time_s: 25 });
  assert.equal(fromAdvice.value, '60.0 g', 'the advice time wins when present');
  const fromForm = targetYield({ target_flow: 2 }, { ratio: 2, time_s: 25 });
  assert.equal(fromForm.value, '50.0 g', 'the form time is the fallback');
});

test('a missing flow target yields no number rather than a wrong one', () => {
  for (const advice of [{}, null, undefined, { target_flow: null },
                        { target_flow: NaN }, { target_flow: Infinity }]) {
    const out = targetYield(advice, { ratio: 2, time_s: 28 });
    assert.equal(out.value, '—');
    assert.equal(out.note, 'needs a flow target');
  }
});

test('a missing time yields no number, since grams out depend on it', () => {
  const out = targetYield({ target_flow: 2 }, { ratio: 2 });
  assert.equal(out.value, '—');
});

test('an absent or nonsensical ratio still shows the grams, just not the dose', () => {
  for (const targets of [{ time_s: 28 }, { ratio: 0, time_s: 28 },
                         { ratio: -2, time_s: 28 }, { ratio: NaN, time_s: 28 }]) {
    const out = targetYield({ target_flow: 2, target_time_s: 28 }, targets);
    assert.equal(out.value, '56.0 g', 'the grams out do not depend on the ratio');
    assert.equal(out.note, 'out', 'no dose is claimed without a usable ratio');
  }
});

test('no dose is ever invented by dividing by a ratio of zero', () => {
  const out = targetYield({ target_flow: 2, target_time_s: 28 }, { ratio: 0, time_s: 28 });
  assert.ok(!out.note.includes('Infinity'));
  assert.ok(!out.note.includes('NaN'));
});
