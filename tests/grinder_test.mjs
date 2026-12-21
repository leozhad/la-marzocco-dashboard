import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  activeBagAt, addBag, ago, applyDraft, bagForShot, daysOffRoast, newId, openBag, removeBag,
  SCAN_FIELDS, scaledSize, scanNote,
} from '../web/grinder.mjs';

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

/* ---- scan the label ------------------------------------------------------------ */

test('a phone photo is drawn at 1568 px on its long side, aspect kept', () => {
  assert.deepEqual(scaledSize(4032, 3024), { width: 1568, height: 1176 });
  assert.deepEqual(scaledSize(3024, 4032), { width: 1176, height: 1568 });
  assert.deepEqual(scaledSize(1568, 10), { width: 1568, height: 10 });
});

test('a photo already small enough is never enlarged', () => {
  assert.deepEqual(scaledSize(800, 600), { width: 800, height: 600 });
});

test('a sliver of a photo keeps at least one pixel each way', () => {
  assert.deepEqual(scaledSize(100000, 10), { width: 1568, height: 1 });
});

test('a photo with no size is refused rather than drawn', () => {
  assert.throws(() => scaledSize(0, 100), /no size/);
  assert.throws(() => scaledSize(NaN, 100), /no size/);
});

test('a draft fills every field, blank where the label said nothing', () => {
  const { values, check } = applyDraft(
    { name: ' Black Cat ', roaster: 'Intelligentsia', roast_date: '2026-12-14' }, []);
  assert.deepEqual(values, { name: 'Black Cat', roaster: 'Intelligentsia', roast_date: '2026-12-14',
    origin: '', notes: '' });
  assert.deepEqual(check, []);
});

test('fields the reader was unsure of are marked, in form order', () => {
  const { check } = applyDraft(
    { name: 'Black Cat', roast_date: '2026-12-14', notes: 'cherry' }, ['notes', 'origin', 'roaster', 'price']);
  assert.deepEqual(check, ['roaster', 'origin', 'notes']);
});

test('a missing name or roast date is always pointed out', () => {
  const { values, check } = applyDraft({ roaster: 'Sey' }, []);
  assert.equal(values.name, '');
  assert.deepEqual(check, ['name', 'roast_date']);
});

test('a roast date the date input cannot hold is dropped and marked', () => {
  const { values, check } = applyDraft({ name: 'x', roast_date: '12/14/26' }, []);
  assert.equal(values.roast_date, '');
  assert.deepEqual(check, ['roast_date']);
});

test('a missing or malformed reply still gives a usable, empty form', () => {
  for (const [draft, unsure] of [[undefined, undefined], [null, 'notes'], [{ name: 5 }, {}]]) {
    const { values, check } = applyDraft(draft, unsure);
    assert.deepEqual(values, { name: '', roaster: '', roast_date: '', origin: '', notes: '' });
    assert.deepEqual(check, ['name', 'roast_date']);
  }
  assert.deepEqual(SCAN_FIELDS, ['name', 'roaster', 'roast_date', 'origin', 'notes']);
});

test('the note names what to check, in plain words', () => {
  assert.equal(scanNote([]), 'Read from the label. Look it over, then add it to the shelf.');
  assert.equal(scanNote(['roast_date']), 'Read from the label. Check the roast date before saving.');
  assert.equal(scanNote(['name', 'roaster', 'notes']),
    'Read from the label. Check the name, the roaster and the tasting notes before saving.');
  assert.equal(scanNote(['origin']), 'Read from the label. Check the origin before saving.');
});

test('a scanned origin lands in its own field, apart from the tasting notes', () => {
  const { values } = applyDraft({ name: 'Black Cat Sugar Glider Espresso',
    origin: ' Guatemala, Kenya, Ethiopia ', notes: 'blood orange, dried fig, clove' }, []);
  assert.equal(values.origin, 'Guatemala, Kenya, Ethiopia');
  assert.equal(values.notes, 'blood orange, dried fig, clove');
});

test('a bag keeps its origin when added', () => {
  const [bag] = addBag([], { name: 'Black Cat Sugar Glider Espresso', origin: 'Guatemala, Kenya, Ethiopia' },
    1794000000);
  assert.equal(bag.origin, 'Guatemala, Kenya, Ethiopia');
});
