/* Grinder tab: dial-in advice, grind history, and the bean shelf.
 *
 * The site is public, so it has two modes:
 *   - Visitors see the advice, the grind history and the shelf, read-only.
 *   - The owner unlocks editing once with the write token (kept in this browser's
 *     localStorage). Edits then go to /api/log, which validates and stores them, and
 *     the collector folds them into the next published snapshot.
 *
 * Every owner edit fetches the current server state first and applies the change to
 * that, so a stale tab cannot overwrite a bag added from another device.
 *
 * The grind suggestion is computed server-side in the collector; this module only
 * displays it, so there is one implementation of the model.
 */

const TOKEN_KEY = 'espresso.grinder.token';
const API = '/api/log';
/* The label reader. Owner-only like every write: same token, same origin. */
const SCAN_API = '/api/scan';
/* Claude reads images best at up to 1568 px on the long side, and anything
 * bigger is only slower to send. Re-encoding through a canvas also turns an
 * iPhone's HEIC photo into the JPEG the API accepts. */
const SCAN_MAX_SIDE = 1568;
/* log_api.MAX_SCAN_IMAGE_BYTES (2 MiB) as base64 characters. */
const SCAN_MAX_BASE64 = 4 * Math.ceil((2 * 1024 * 1024) / 3);
/* Past API Gateway's own 30 s, so the server's answer arrives first. */
const SCAN_TIMEOUT_MS = 35000;
export const SCAN_FIELDS = ['name', 'roaster', 'roast_date', 'origin', 'notes'];
const FIELD_LABELS = { name: 'the name', roaster: 'the roaster', roast_date: 'the roast date',
  origin: 'the origin', notes: 'the tasting notes' };
const DEFAULT_TARGETS = { ratio: 2.0, time_s: 33, time_min_s: 30, time_max_s: 36 };

const num = (v, digits = 2) => (Number.isFinite(v) ? v.toFixed(digits) : '—');
const mm = v => (Number.isFinite(v) ? `${v.toFixed(3)} mm` : '—');

/* What the targets add up to, in one line.
 *
 * The ratio is derived here rather than read: the scale says how much comes out
 * and the grinder says how much went in, so stating a stored ratio alongside
 * them could contradict both. */
export function aimText(targets, scale) {
  const low = targets?.time_min_s;
  const high = targets?.time_max_s;
  const time = (Number.isFinite(low) && Number.isFinite(high) && high > low)
    ? `${num(low, 0)}-${num(high, 0)} s`
    : `${num(targets?.time_s, 0)} s`;
  const grams = scale?.target_yield_g;
  if (Number.isFinite(grams)) return `Aiming for ${num(grams, 1)} g in ${time}.`;
  return `Aiming for 1:${num(targets?.ratio, 2)} in ${time}.`;
}

/* Where the yield target came from, said plainly.
 *
 * This exists because the scale sleeps. A number that silently switches between
 * "what the scale says right now" and "what it said this morning" is the kind of
 * thing that wastes an afternoon when the two differ, so the page distinguishes
 * them - and says so when there is no scale reading at all and the ratio is
 * carrying the target instead. */
export function yieldSourceText(scale, targets) {
  const grams = scale?.target_yield_g;
  if (!Number.isFinite(grams)) {
    return `No scale reading yet, so the target is the brew ratio 1:${num(targets?.ratio, 2)}.`;
  }
  const which = scale.active_dose === 'Dose2' ? 'Dose 2'
    : scale.active_dose === 'Dose1' ? 'Dose 1' : 'the active dose';
  const both = scale.doses || {};
  const other = [];
  if (Number.isFinite(both.Dose1)) other.push(`Dose 1 ${num(both.Dose1, 1)} g`);
  if (Number.isFinite(both.Dose2)) other.push(`Dose 2 ${num(both.Dose2, 1)} g`);
  const list = other.length ? ` (${other.join(', ')})` : '';
  if (scale.live) {
    return `${num(grams, 1)} g out, from the scale's ${which}${list}.`;
  }
  return `${num(grams, 1)} g out, from the scale's ${which}${list} — `
       + `last read when the scale was awake, and still what it will stop at.`;
}

/* The note under the flow target, which says where the target came from.
 *
 * Every piece of advice on this page is measured against these two numbers, and
 * until now nothing distinguished a target the owner chose from the fallback
 * this file ships. That mattered: no target had ever been saved, so advice was
 * being given against a 28 s default nobody had seen, while shots ran nearer
 * 37 s - so the page said "go coarser" with complete confidence, about a
 * number that was never a decision.
 *
 * Saying "default" is the whole fix. The arithmetic was never wrong; the
 * premise was unexamined, and only the owner can say whether 28 s is what they
 * want. Where the measured time is far from the target, the gap is named too,
 * because that gap is the entire reason the advice is non-zero. */
export function targetNote(advice, targets, chosen = {}) {
  const time = advice?.target_time_s ?? targets?.time_s;
  const parts = [`${num(time, 0)} s at 1:${num(targets?.ratio, 1)}`];

  const unset = [
    chosen.time_s === false ? 'time' : null,
    chosen.ratio === false ? 'ratio' : null,
  ].filter(Boolean);
  if (unset.length) parts.push(`${unset.join(' and ')} still default`);

  /* Only worth saying when the gap is big enough to be the point. Two seconds
   * is noise between shots; ten is why the advice reads as it does. */
  const observed = advice?.observed_time_s;
  if (Number.isFinite(observed) && Number.isFinite(time) && Math.abs(observed - time) >= 5) {
    parts.push(`you pull ${num(observed, 0)} s`);
  }
  return parts.join(' · ');
}

/* How many grams the targets are actually asking for, and from how much coffee.
 *
 * Neither number is a new input and neither is sent by the API. The advisor
 * builds its flow target as (dose * ratio) / time, so multiplying that flow by
 * the same time gives the dose * ratio it was built from - the grams out you are
 * aiming for - and dividing that by the ratio recovers the dose the grinder
 * weighed. Both are therefore derived from values already on screen.
 *
 * This exists because the targets form takes a ratio and a time, and those two
 * do not tell you the one number you weigh on the scale. Working out 18.0 x 2.04
 * by hand, every time, is exactly the arithmetic the headline change removed
 * from the grind setting.
 *
 * Time is not derivable the same way and is not treated as if it were: a ratio
 * fixes the grams out, not how long they take, so both remain real inputs. */
export function targetYield(advice, targets) {
  const flow = advice?.target_flow;
  const time = advice?.target_time_s ?? targets?.time_s;
  const ratio = targets?.ratio;
  if (!Number.isFinite(flow) || !Number.isFinite(time)) {
    return { value: '—', note: 'needs a flow target' };
  }
  const grams = flow * time;
  if (!Number.isFinite(ratio) || ratio <= 0) {
    return { value: `${num(grams, 1)} g`, note: 'out' };
  }
  return {
    value: `${num(grams, 1)} g`,
    note: `out of ${num(grams / ratio, 1)} g in, at 1:${num(ratio, 2)}`,
  };
}
const dayFormat = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric' });
const clockFormat = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' });

let state = { bags: [], targets: { ...DEFAULT_TARGETS }, owner: false };

/** The bags currently in view, for the brew log's Beans column. */
export const grinderBags = () => state.bags;

/* ---- pure helpers (tested) -------------------------------------------------- */

export const newId = () =>
  `bag-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

/* Opening a bag finishes whichever was active. Mirrors advisor.open_bag. */
export function openBag(bags, id, when = Date.now() / 1000) {
  return bags.map(bag => {
    if (bag.id === id) return { ...bag, status: 'active', opened_utc: bag.opened_utc ?? Math.floor(when) };
    if (bag.status === 'active') return { ...bag, status: 'finished', finished_utc: Math.floor(when) };
    return bag;
  });
}

export function addBag(bags, fields, when = Date.now() / 1000) {
  const clean = Object.fromEntries(
    Object.entries(fields).map(([k, v]) => [k, typeof v === 'string' ? v.trim() : v])
      .filter(([, v]) => v !== '' && v !== undefined && v !== null));
  if (!clean.name) throw new Error('A bag needs a name.');
  return [...bags, { id: newId(), status: 'on_deck', acquired_utc: Math.floor(when), ...clean }];
}

/* Only bags still on deck can be removed: an opened bag carries shot history. */
export function removeBag(bags, id) {
  const bag = bags.find(b => b.id === id);
  if (!bag) return bags;
  if (bag.status !== 'on_deck') throw new Error('Only bags still on deck can be removed.');
  return bags.filter(b => b.id !== id);
}

/* Which bag was in the grinder at a moment. Resolved by opened_utc, not by current
 * status, so old shots keep the beans that actually produced them. */
export function activeBagAt(bags, utc) {
  const opened = (bags || [])
    .filter(b => b.opened_utc && b.opened_utc <= utc)
    .sort((a, b) => a.opened_utc - b.opened_utc);
  return opened.length ? opened[opened.length - 1] : null;
}

export function bagForShot(bags, shotTimeMs) {
  return Number.isFinite(shotTimeMs) ? activeBagAt(bags, shotTimeMs / 1000) : null;
}

export function daysOffRoast(bag, now = Date.now() / 1000) {
  if (!bag?.roast_date) return null;
  const roasted = Date.parse(`${bag.roast_date}T00:00:00Z`);
  if (!Number.isFinite(roasted)) return null;
  return Math.floor((now * 1000 - roasted) / 86400000);
}

/* The size a photo is drawn at before upload: the long side capped at maxSide,
 * the aspect kept, and never enlarged. */
export function scaledSize(width, height, maxSide = SCAN_MAX_SIDE) {
  if (!(width > 0 && height > 0)) throw new Error('That photo has no size.');
  const scale = Math.min(1, maxSide / Math.max(width, height));
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) };
}

/* What a scan puts in the add-bag form, and which fields to point out.
 *
 * Every field is set, blank where the label said nothing, because a scan is a
 * reading of one bag: leaving the previous bag's notes in place would quietly
 * attach them to this one. The fields to check are the ones the reader was
 * unsure of, plus a missing name or roast date, which are the two a bag is
 * worth logging for. */
export function applyDraft(draft, unsure) {
  const values = {};
  for (const field of SCAN_FIELDS) {
    const value = draft?.[field];
    values[field] = typeof value === 'string' ? value.trim() : '';
  }
  /* A date input silently drops anything else, so drop it here and say so. */
  if (values.roast_date && !/^\d{4}-\d{2}-\d{2}$/.test(values.roast_date)) values.roast_date = '';
  const flagged = new Set((Array.isArray(unsure) ? unsure : []).filter(f => SCAN_FIELDS.includes(f)));
  if (!values.name) flagged.add('name');
  if (!values.roast_date) flagged.add('roast_date');
  return { values, check: SCAN_FIELDS.filter(f => flagged.has(f)) };
}

export function scanNote(check) {
  if (!check?.length) return 'Read from the label. Look it over, then add it to the shelf.';
  const names = check.map(f => FIELD_LABELS[f] || f);
  const list = names.length === 1 ? names[0]
    : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
  return `Read from the label. Check ${list} before saving.`;
}

export function ago(utc, now = Date.now() / 1000) {
  if (!Number.isFinite(utc)) return 'never';
  const s = Math.max(0, now - utc);
  if (s < 90) return 'just now';
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 129600) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
}

/* ---- token and API ------------------------------------------------------------ */

const readToken = () => { try { return localStorage.getItem(TOKEN_KEY) || ''; } catch { return ''; } };
const writeToken = t => { try { t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY); } catch { /* private mode */ } };

async function api(method, body, { path = API, timeoutMs } = {}) {
  const token = readToken();
  if (!token) return { ok: false, status: 401, data: null };
  const abort = timeoutMs ? new AbortController() : null;
  const timer = abort ? setTimeout(() => abort.abort(), timeoutMs) : null;
  try {
    const response = await fetch(path, {
      method,
      headers: { Authorization: `Bearer ${token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined,
      cache: 'no-store',
      signal: abort?.signal,
    });
    let data = null;
    try { data = await response.json(); } catch { /* empty body */ }
    return { ok: response.ok, status: response.status, data };
  } catch {
    return { ok: false, status: 0, data: null };
  } finally {
    clearTimeout(timer);
  }
}

const scanError = r => (r.status === 0
  ? 'The label could not be read in time. Fill the fields in yourself, or try again.'
  : r.status === 401 ? 'Your access token was not accepted. Unlock again.'
    : r.status === 413 ? 'That photo is too large to send. Try again a little further away.'
      : r.data?.error ? `Could not scan: ${r.data.error}. You can still fill the fields in yourself.`
        : `Could not scan (error ${r.status}). You can still fill the fields in yourself.`);

/* Draw the photo at upload size and return it as base64 JPEG, no data: prefix.
 * Decoded through an <img>, which applies the camera's EXIF rotation, so a
 * portrait photo of a bag arrives upright. */
async function shrinkPhoto(file) {
  const url = URL.createObjectURL(file);
  const canvas = document.createElement('canvas');
  try {
    const img = new Image();
    img.src = url;
    await img.decode();
    const { width, height } = scaledSize(img.naturalWidth, img.naturalHeight);
    canvas.width = width;
    canvas.height = height;
    canvas.getContext('2d').drawImage(img, 0, 0, width, height);
    for (const quality of [0.85, 0.7, 0.55]) {
      const data = canvas.toDataURL('image/jpeg', quality);
      if (!data.startsWith('data:image/jpeg')) break;
      const base64 = data.slice(data.indexOf(',') + 1);
      if (base64.length <= SCAN_MAX_BASE64) return base64;
    }
    throw new Error('photo too large');
  } finally {
    URL.revokeObjectURL(url);
    /* iOS keeps canvas memory until the canvas is shrunk. */
    canvas.width = 0;
    canvas.height = 0;
  }
}

const apiError = r => (r.status === 0 ? 'Could not reach the server. Nothing was saved.'
  : r.status === 401 ? 'Your access token was not accepted. Unlock again.'
    : r.data?.error ? `Not saved: ${r.data.error}.` : `Not saved (error ${r.status}).`);

/* ---- rendering ---------------------------------------------------------------- */

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

function renderAdvice(root, grinder) {
  const advice = grinder?.advice;
  const headline = root.querySelector('#advice-headline');
  const detail = root.querySelector('#advice-detail');
  const caveats = root.querySelector('#advice-caveats');
  const metrics = root.querySelector('#advice-metrics');

  if (!grinder?.available || !advice) {
    headline.textContent = grinder?.available === false ? 'Grinder data unavailable' : 'Waiting for the bridge';
    headline.dataset.status = 'insufficient_data';
    detail.textContent = grinder?.available === false
      ? 'The grinder history could not be read at the last collection. It will retry automatically.'
      : 'Advice appears once the bridge has paired a grind with the shot it produced.';
    caveats.replaceChildren();
    metrics.hidden = true;
    return;
  }

  headline.textContent = advice.headline || '—';
  headline.dataset.status = advice.status || '';
  detail.textContent = advice.detail || '';
  /* Caveats are shown, never hidden: they are how you judge whether to trust the
   * number above them. */
  caveats.replaceChildren(...(advice.caveats || []).map(text => el('li', text)));

  metrics.hidden = false;
  const t = state.targets;
  const yieldTarget = targetYield(advice, t);
  const pairs = [
    ['Flow now', `${num(advice.observed_flow)} g/s`, `${num(advice.observed_time_s, 0)} s`],
    ['Flow target', `${num(advice.target_flow)} g/s`, targetNote(advice, t, state.chosen)],
    ['Target yield', yieldTarget.value, yieldTarget.note],
    ['Setting now', mm(advice.current_mm), `${advice.shots_used || 0} shot(s) used`],
    ['Suggested', mm(advice.suggested_mm),
      Number.isFinite(advice.delta_mm) ? `${advice.delta_mm >= 0 ? '+' : ''}${advice.delta_mm.toFixed(3)} mm` : 'no change yet'],
  ];
  metrics.replaceChildren(...pairs.map(([label, value, note]) => {
    const cell = el('div');
    cell.append(el('strong', value), el('span', label), el('small', note));
    return cell;
  }));
}

function renderGrinds(root, grinds) {
  const body = root.querySelector('#grind-rows');
  if (!grinds?.length) {
    const tr = el('tr'); const td = el('td', 'No grinds recorded yet.');
    td.colSpan = 5; td.style.color = 'var(--muted)'; tr.append(td);
    body.replaceChildren(tr);
    return;
  }
  const byId = new Map(state.bags.map(b => [b.id, b]));
  body.replaceChildren(...grinds.map(g => {
    const tr = el('tr');
    const when = new Date(g.observed_utc * 1000);
    const miss = Number.isFinite(g.measured_g) && Number.isFinite(g.target_g) ? g.measured_g - g.target_g : null;
    const bag = byId.get(g.bag) || activeBagAt(state.bags, g.observed_utc);
    const cells = [
      [dayFormat.format(when), clockFormat.format(when)],
      [Number.isFinite(g.measured_g) ? `${num(g.measured_g)} g` : 'not weighed',
        miss === null ? '' : `${miss >= 0 ? '+' : ''}${miss.toFixed(2)} g vs target`],
      [Number.isFinite(g.grind_s) ? `${num(g.grind_s)} s` : '—', ''],
      [mm(g.disc_mm), g.disc_mm ? '' : 'not recorded'],
      [bag?.name || '—', `recipe ${g.recipe ?? '—'}`],
    ];
    for (const [main, sub] of cells) {
      const td = el('td', main);
      if (sub) td.append(el('small', sub));
      tr.append(td);
    }
    return tr;
  }));
}

function renderBags(root, actions) {
  const active = state.bags.find(b => b.status === 'active');
  const onDeck = state.bags.filter(b => b.status === 'on_deck');

  const current = root.querySelector('#bag-current');
  current.replaceChildren();
  if (active) {
    const age = daysOffRoast(active);
    current.append(el('strong', active.name), el('p', [active.roaster,
      active.roast_date ? `roasted ${active.roast_date}` : null,
      age === null ? null : `${age} day${age === 1 ? '' : 's'} off roast`].filter(Boolean).join(' · ')));
    if (active.origin) current.append(el('p', active.origin));
    if (active.notes) current.append(el('p', active.notes));
  } else {
    current.textContent = 'Nothing marked as in the grinder.';
  }

  const list = root.querySelector('#bag-ondeck');
  if (!onDeck.length) {
    list.replaceChildren(el('li', state.owner
      ? 'Nothing on deck. Log a bag when you buy it, while the label is still on it.'
      : 'Nothing on deck.', 'bag-empty'));
    return;
  }
  list.replaceChildren(...onDeck.map(bag => {
    const li = el('li');
    const info = el('div');
    const age = daysOffRoast(bag);
    info.append(el('strong', bag.name), el('small', [bag.roaster,
      bag.roast_date ? `roasted ${bag.roast_date}` : 'no roast date',
      age === null ? null : `${age}d old`].filter(Boolean).join(' · ')));
    if (bag.origin) info.append(el('small', bag.origin));
    li.append(info);
    if (state.owner) {
      const buttons = el('div', null, 'bag-actions');
      const open = el('button', 'Put in grinder'); open.type = 'button';
      open.addEventListener('click', () => actions.open(bag.id));
      const remove = el('button', 'Remove', 'quiet'); remove.type = 'button';
      remove.setAttribute('aria-label', `Remove ${bag.name}`);
      remove.addEventListener('click', () => actions.remove(bag.id));
      buttons.append(open, remove);
      li.append(buttons);
    }
    return li;
  }));
}

/* ---- wiring --------------------------------------------------------------------- */

export function initGrinder(root, getData, { onChange = () => {} } = {}) {
  if (!root) return () => {};
  const note = (sel, text) => { const n = root.querySelector(sel); if (n) n.textContent = text; };

  const adopt = server => {
    if (Array.isArray(server?.bags)) state.bags = server.bags;
    if (server?.targets) state.targets = { ...DEFAULT_TARGETS, ...server.targets };
    /* Which of the two targets the owner actually set. Absent on an older
     * payload, in which case claim nothing rather than guess. */
    state.chosen = server?.targets_chosen || {};
    /* Where the yield target came from: the scale, a remembered
     * reading, or nothing. Absent on an older payload. */
    state.scale = server?.scale || null;
  };

  const render = (notify = false) => {
    const grinder = getData().grinder;
    if (!state.owner) adopt(grinder);

    root.querySelectorAll('[data-owner]').forEach(n => { n.hidden = !state.owner; });
    root.querySelectorAll('[data-visitor]').forEach(n => { n.hidden = state.owner; });

    const bridge = root.querySelector('#bridge-state');
    if (grinder?.available) {
      bridge.textContent = !grinder.bridge_online
        ? `Bridge offline · last seen ${ago(grinder.bridge_last_seen_utc)}`
        : grinder.grinder_reachable === false
          ? 'Bridge online · grinder switched off'
          : `Bridge online · last seen ${ago(grinder.bridge_last_seen_utc)}`;
      bridge.dataset.online = String(Boolean(grinder.bridge_online));
    } else {
      bridge.textContent = ''; delete bridge.dataset.online;
    }

    root.querySelector('#grinder-stats').textContent = grinder?.available
      ? [grinder.shots_total ? `${grinder.shots_total.toLocaleString()} grinds` : null,
        Number.isFinite(grinder.kg_ground) ? `${num(grinder.kg_ground, 1)} kg` : null,
        Number.isFinite(grinder.dose_within_02g_pct) ? `${grinder.dose_within_02g_pct}% within 0.2 g` : null]
        .filter(Boolean).join(' · ')
      : '';

    renderAdvice(root, grinder);
    renderGrinds(root, grinder?.recent_grinds);
    renderBags(root, actions);

    note('#targets-readonly', aimText(state.targets, state.scale));
    note('#target-yield-note', yieldSourceText(state.scale, state.targets));
    const low = root.querySelector('#target-time-min');
    const high = root.querySelector('#target-time-max');
    /* Never overwrite a field being typed in: the five-minute refresh would
     * otherwise replace a half-entered number mid-keystroke. */
    if (document.activeElement !== low) low.value = state.targets.time_min_s;
    if (document.activeElement !== high) high.value = state.targets.time_max_s;
    if (notify) onChange();
  };

  /* Fetch fresh, apply, write. Keeps two devices from overwriting each other. */
  async function mutateBags(change, okMessage) {
    const fresh = await api('GET');
    if (!fresh.ok) { note('#bag-note', apiError(fresh)); if (fresh.status === 401) lock(); return; }
    adopt(fresh.data);
    let next;
    try { next = change(state.bags); } catch (error) { note('#bag-note', error.message); return; }
    const saved = await api('POST', { bags: next });
    if (!saved.ok) { note('#bag-note', apiError(saved)); return; }
    adopt(saved.data);
    note('#bag-note', okMessage);
    render(true);
  }

  const actions = {
    open: id => mutateBags(bags => openBag(bags, id), 'In the grinder. Shots from now on count against this bag.'),
    remove: id => mutateBags(bags => removeBag(bags, id), 'Removed.'),
  };

  async function unlock(token) {
    writeToken(token);
    const r = await api('GET');
    if (!r.ok) {
      writeToken('');
      note('#token-note', r.status === 0 ? 'Could not reach the server.' : 'That token was not accepted.');
      return false;
    }
    state.owner = true;
    adopt(r.data);
    note('#token-note', '');
    render(true);
    return true;
  }

  function lock() {
    writeToken('');
    state.owner = false;
    render(true);
  }

  root.querySelector('#owner-unlock').addEventListener('click', () => {
    const form = root.querySelector('#token-form');
    form.hidden = !form.hidden;
    if (!form.hidden) form.elements.token.focus();
  });
  root.querySelector('#token-form').addEventListener('submit', async event => {
    event.preventDefault();
    const field = event.target.elements.token;
    if (await unlock(field.value.trim())) { field.value = ''; event.target.hidden = true; }
  });
  root.querySelector('#owner-lock').addEventListener('click', lock);

  root.querySelector('#bag-form').addEventListener('submit', async event => {
    event.preventDefault();
    const f = event.target.elements;
    const fields = Object.fromEntries(SCAN_FIELDS.map(name => [name, f[name].value]));
    await mutateBags(bags => addBag(bags, fields), `Added ${fields.name.trim()} to the shelf.`);
    if (root.querySelector('#bag-note').textContent.startsWith('Added')) {
      event.target.reset();
      markForCheck([]);
      note('#scan-note', SCAN_HINT);
    }
  });

  /* Scan the label. The reading only fills the form: nothing is saved until the
   * owner presses Add, through exactly the path above. Any failure leaves the
   * form as it was and usable by hand. */
  const bagForm = root.querySelector('#bag-form');
  const scanButton = root.querySelector('#scan-bag');
  const photo = root.querySelector('#scan-photo');
  const SCAN_HINT = root.querySelector('#scan-note')?.textContent || '';

  function markForCheck(fields) {
    for (const name of SCAN_FIELDS) {
      const input = bagForm?.elements[name];
      const label = input?.closest('label');
      if (!label) continue;
      const flag = fields.includes(name);
      label.classList.toggle('needs-check', flag);
      if (flag) input.setAttribute('aria-describedby', 'scan-note');
      else input.removeAttribute('aria-describedby');
    }
  }

  function setScanning(busy) {
    scanButton.disabled = busy;
    scanButton.setAttribute('aria-busy', String(busy));
    scanButton.querySelector('span').textContent = busy ? 'Reading the label…' : 'Scan the label';
  }

  async function scanLabel(file) {
    setScanning(true);
    note('#scan-note', 'Reading the label…');
    try {
      let image;
      try { image = await shrinkPhoto(file); } catch {
        note('#scan-note', 'That photo could not be opened. Try another, or fill the fields in yourself.');
        return;
      }
      const r = await api('POST', { image }, { path: SCAN_API, timeoutMs: SCAN_TIMEOUT_MS });
      if (!r.ok) {
        note('#scan-note', scanError(r));
        if (r.status === 401) lock();
        return;
      }
      const { values, check } = applyDraft(r.data?.draft, r.data?.unsure);
      for (const [name, value] of Object.entries(values)) bagForm.elements[name].value = value;
      markForCheck(check);
      note('#scan-note', scanNote(check));
    } finally {
      setScanning(false);
    }
  }

  if (bagForm && scanButton && photo) {
    /* Cleared first so choosing the same photo twice still fires change. */
    scanButton.addEventListener('click', () => { photo.value = ''; photo.click(); });
    photo.addEventListener('change', () => {
      const file = photo.files?.[0];
      if (file) scanLabel(file);
    });
    /* A mark means "the reader was unsure of this"; once edited, it is the
     * owner's value and the mark has done its job. */
    bagForm.addEventListener('input', event => {
      event.target.closest('label')?.classList.remove('needs-check');
    });
  }

  root.querySelector('#target-form').addEventListener('submit', async event => {
    event.preventDefault();
    const time_min_s = root.querySelector('#target-time-min').valueAsNumber;
    const time_max_s = root.querySelector('#target-time-max').valueAsNumber;
    if (!(time_min_s >= 5 && time_min_s <= 120) ||
        !(time_max_s >= 5 && time_max_s <= 120)) {
      note('#target-note', 'Both times must be between 5 and 120 seconds.'); return;
    }
    /* Checked here as well as in the API, because the API refuses rather than
     * swapping and this is where it can be said plainly. */
    if (time_min_s > time_max_s) {
      note('#target-note', 'The first time must not be later than the second.');
      return;
    }
    const r = await api('POST', { targets: { time_min_s, time_max_s } });
    if (!r.ok) { note('#target-note', apiError(r)); if (r.status === 401) lock(); return; }
    adopt(r.data);
    note('#target-note', 'Saved. The suggestion updates at the next collection, within five minutes.');
    render(true);
  });

  render();
  if (readToken()) unlock(readToken());
  return () => render(false);
}
