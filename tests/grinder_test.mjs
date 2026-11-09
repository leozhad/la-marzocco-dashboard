import { test } from 'node:test';
import assert from 'node:assert/strict';
import { activeBagAt, addBag, ago, bagForShot, daysOffRoast, newId, openBag, removeBag } from '../web/grinder.mjs';

test('opening a bag finishes whichever was active', () => {
  const out = openBag([{ id: 'a', status: 'active', opened_utc: 1 }, { id: 'b', status: 'on_deck' }], 'b', 100);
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
  assert.equal(openBag([{ id: 'b', status: 'finished', opened_utc: 42 }], 'b', 999)[0].opened_utc, 42);
});

test('timestamps sent to the API are whole seconds', () => {
  // The API range-checks timestamps; fractional seconds are pointless noise.
  const [bag] = openBag([{ id: 'b', status: 'on_deck' }], 'b', 1794000000.987);
  assert.equal(bag.opened_utc, 1794000000);
});

test('adding a bag trims fields, drops empties, and puts it on deck', () => {
  const [bag] = addBag([], { name: '  Sey Ethiopia ', roaster: '', roast_date: '2026-11-05', notes: '  ' }, 1794000000);
  assert.equal(bag.name, 'Sey Ethiopia');
  assert.equal(bag.status, 'on_deck');
  assert.equal(bag.acquired_utc, 1794000000);
  assert.ok(!('roaster' in bag) && !('notes' in bag));
});

test('a bag needs a name', () => {
  assert.throws(() => addBag([], { name: '   ' }), /needs a name/);
});

test('only on-deck bags can be removed', () => {
  const bags = [{ id: 'a', status: 'active' }, { id: 'b', status: 'on_deck' }, { id: 'c', status: 'finished' }];
  assert.deepEqual(removeBag(bags, 'b').map(b => b.id), ['a', 'c']);
  assert.throws(() => removeBag(bags, 'a'), /on deck/);
  assert.throws(() => removeBag(bags, 'c'), /on deck/);
  assert.equal(removeBag(bags, 'nope'), bags);
});

test('attribution follows opened_utc, not current status', () => {
  const bags = [
    { id: 'old', status: 'finished', opened_utc: 1000 },
    { id: 'now', status: 'active', opened_utc: 5000 },
    { id: 'deck', status: 'on_deck' },
  ];
  assert.equal(activeBagAt(bags, 2000).id, 'old');   // historical shot keeps its beans
  assert.equal(activeBagAt(bags, 9000).id, 'now');
  assert.equal(activeBagAt(bags, 500), null);         // before any bag was opened
  assert.equal(bagForShot(bags, 2_000_000).id, 'old'); // shots are epoch ms
  assert.equal(bagForShot(bags, undefined), null);
});

test('days off roast counts from the roast date', () => {
  const now = Date.parse('2026-11-09T12:00:00Z') / 1000;
  assert.equal(daysOffRoast({ roast_date: '2026-11-05' }, now), 4);
  assert.equal(daysOffRoast({}, now), null);
  assert.equal(daysOffRoast({ roast_date: 'whenever' }, now), null);
  assert.equal(daysOffRoast(null, now), null);
});

test('ago reads naturally', () => {
  assert.equal(ago(1000, 1030), 'just now');
  assert.equal(ago(1000, 1000 + 600), '10 min ago');
  assert.equal(ago(1000, 1000 + 7200), '2 h ago');
  assert.equal(ago(1000, 1000 + 3 * 86400), '3 days ago');
  assert.equal(ago(undefined), 'never');
});

test('generated ids are unique', () => {
  assert.notEqual(newId(), newId());
});
