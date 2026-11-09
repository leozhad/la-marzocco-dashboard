import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mergeState, openBag, daysOffRoast, newId } from '../web/grinder.mjs';

const local = (bags = [], targets = { ratio: 2, time_s: 28 }) => ({ bags, targets });

test('merge keeps a locally added bag when the server also has bags', () => {
  // Regression: mergeState used to PICK a side, so a bag added in the browser was
  // written to storage and then dropped on the next render.
  const server = { bags: [{ id: 's1', name: 'Server bag', status: 'on_deck' }] };
  const state = mergeState(server, local([{ id: 'L1', name: 'Local bag', status: 'on_deck' }]));
  assert.deepEqual(state.bags.map(b => b.name).sort(), ['Local bag', 'Server bag']);
  assert.deepEqual(state.pending, ['L1']);
});

test('a local edit to a server bag wins, and is not reported as pending', () => {
  const server = { bags: [{ id: 's1', name: 'Server bag', status: 'on_deck' }] };
  const state = mergeState(server, local([{ id: 's1', status: 'active', opened_utc: 5 }]));
  assert.equal(state.bags.length, 1);
  assert.equal(state.bags[0].status, 'active');
  assert.equal(state.bags[0].name, 'Server bag'); // server fields preserved
  assert.deepEqual(state.pending, []);
});

test('local targets win over server targets until the write API exists', () => {
  const state = mergeState({ targets: { ratio: 2, time_s: 28 } },
    local([], { ratio: 2.4, time_s: 32 }));
  assert.equal(state.targets.ratio, 2.4);
  assert.equal(state.targets.time_s, 32);
});

test('merge tolerates a snapshot with no grinder section at all', () => {
  const state = mergeState(undefined, local([{ id: 'L1', name: 'x', status: 'on_deck' }]));
  assert.equal(state.bags.length, 1);
});

test('opening a bag finishes whichever was active', () => {
  const bags = [
    { id: 'a', status: 'active', opened_utc: 1 },
    { id: 'b', status: 'on_deck' },
  ];
  const out = openBag(bags, 'b', 100);
  const byId = Object.fromEntries(out.map(b => [b.id, b]));
  assert.equal(byId.b.status, 'active');
  assert.equal(byId.b.opened_utc, 100);
  assert.equal(byId.a.status, 'finished');
  assert.equal(byId.a.finished_utc, 100);
});

test('opening does not mutate its input', () => {
  const bags = [{ id: 'b', status: 'on_deck' }];
  openBag(bags, 'b', 100);
  assert.equal(bags[0].status, 'on_deck');
});

test('reopening a bag keeps its original opened_utc', () => {
  // Otherwise historical shots would be reattributed to a later date.
  const out = openBag([{ id: 'b', status: 'finished', opened_utc: 42 }], 'b', 999);
  assert.equal(out[0].opened_utc, 42);
});

test('days off roast counts from the roast date', () => {
  const now = Date.parse('2026-11-09T12:00:00Z') / 1000;
  assert.equal(daysOffRoast({ roast_date: '2026-11-05' }, now), 4);
  assert.equal(daysOffRoast({}, now), null);
  assert.equal(daysOffRoast({ roast_date: 'whenever' }, now), null);
  assert.equal(daysOffRoast(null, now), null);
});

test('generated ids are unique', () => {
  assert.notEqual(newId(), newId());
});
