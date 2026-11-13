import test from 'node:test';
import assert from 'node:assert/strict';
import { aimText, yieldSourceText } from '../web/grinder.mjs';

/* The page has to be honest about two things the owner cannot otherwise see.
 *
 * First, that the time target is a range: anywhere inside 30-36 s is a good
 * shot, and a single number invited a correction after every shot that was not
 * exactly on it.
 *
 * Second, where the yield target came from. The scale sleeps on its own, so the
 * number silently alternates between "what the scale says now" and "what it
 * said earlier". Those are usually identical and occasionally are not, and a
 * page that cannot tell them apart is the kind of thing that wastes an
 * afternoon.
 */

const TARGETS = { ratio: 2.0, time_s: 33, time_min_s: 30, time_max_s: 36 };
const LIVE = { target_yield_g: 36, active_dose: 'Dose1',
               doses: { Dose1: 36, Dose2: 45 }, live: true };

test('the aim line states the window and the scale weight', () => {
  assert.equal(aimText(TARGETS, LIVE), 'Aiming for 36.0 g in 30-36 s.');
});

test('switching to dose 2 changes the weight, not the window', () => {
  const d2 = { ...LIVE, target_yield_g: 45, active_dose: 'Dose2' };
  assert.equal(aimText(TARGETS, d2), 'Aiming for 45.0 g in 30-36 s.');
});

test('with no scale reading the aim line falls back to the ratio', () => {
  assert.equal(aimText(TARGETS, null), 'Aiming for 1:2.00 in 30-36 s.');
  assert.match(yieldSourceText(null, TARGETS), /No scale reading yet/);
});

test('a zero-width window reads as a single number, not "33-33 s"', () => {
  const point = { ...TARGETS, time_min_s: 36, time_max_s: 36, time_s: 36 };
  assert.equal(aimText(point, LIVE), 'Aiming for 36.0 g in 36 s.');
});

test('a live reading is not described as remembered', () => {
  const text = yieldSourceText(LIVE, TARGETS);
  assert.match(text, /from the scale's Dose 1/);
  assert.doesNotMatch(text, /last read|awake/);
});

test('a remembered reading says so', () => {
  const text = yieldSourceText({ ...LIVE, live: false }, TARGETS);
  assert.match(text, /last read when the scale was awake/);
  assert.match(text, /still what it will stop at/,
    'it should also say the remembered value is still correct');
});

test('both configured doses are listed so the choice is visible', () => {
  const text = yieldSourceText(LIVE, TARGETS);
  assert.match(text, /Dose 1 36\.0 g/);
  assert.match(text, /Dose 2 45\.0 g/);
});

test('a missing second dose does not produce an empty bracket', () => {
  const one = { ...LIVE, doses: { Dose1: 36 } };
  const text = yieldSourceText(one, TARGETS);
  assert.match(text, /\(Dose 1 36\.0 g\)/);
  assert.doesNotMatch(text, /,\s*\)/);
});

test('no dose list at all omits the brackets rather than showing "()"', () => {
  const none = { target_yield_g: 36, active_dose: 'Dose1', doses: {}, live: true };
  assert.doesNotMatch(yieldSourceText(none, TARGETS), /\(\)/);
});

test('an unknown dose name is described neutrally, not as Dose 1', () => {
  const odd = { ...LIVE, active_dose: 'Dose7' };
  assert.match(yieldSourceText(odd, TARGETS), /the active dose/);
});

test('nothing renders NaN when values are missing', () => {
  for (const scale of [null, undefined, {}, { target_yield_g: null }]) {
    assert.doesNotMatch(aimText(TARGETS, scale), /NaN/);
    assert.doesNotMatch(yieldSourceText(scale, TARGETS), /NaN/);
  }
  assert.doesNotMatch(aimText(null, LIVE), /NaN/);
});
