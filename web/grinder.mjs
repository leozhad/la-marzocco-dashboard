/* Grinder tab: dial-in advice, grind history, and the bag shelf.
 *
 * Bags and targets are held in a small store so that moving them from this browser
 * to the token-protected API is a change to `store` alone and nothing else. Until
 * that exists, edits live in localStorage on this device, and the page says so
 * rather than implying they are synced.
 *
 * The grind suggestion itself is always computed server-side, in the collector, from
 * the full joined history. The browser only displays it. That keeps one implementation
 * of the model rather than a JS copy that can drift from the Python one.
 */

const KEY = 'espresso.grinder.v1';
const DEFAULT_TARGETS = { ratio: 2.0, time_s: 28 };

const num = (v, digits = 2) =>
  Number.isFinite(v) ? v.toFixed(digits) : '—';
const mm = v => (Number.isFinite(v) ? `${v.toFixed(3)} mm` : '—');
const dayFormat = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric' });
const clockFormat = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' });

/* ---- store ---------------------------------------------------------------- */

export function loadStore() {
  let local = {};
  try {
    local = JSON.parse(localStorage.getItem(KEY) || '{}');
  } catch {
    local = {};
  }
  return { bags: local.bags || [], targets: { ...DEFAULT_TARGETS, ...(local.targets || {}) } };
}

function saveStore(state) {
  try {
    localStorage.setItem(KEY, JSON.stringify(state));
    return true;
  } catch {
    return false;
  }
}

/* Merge server and local bags BY ID rather than choosing one side.
 *
 * Picking a side was a bug: with any server bags present, a bag just added here was
 * written to storage and then dropped on the next render, and "put in grinder" had
 * no visible effect. Local entries are pending edits, so they win per id and
 * local-only bags are appended. Once the write API exists the server becomes
 * authoritative and this overlay naturally empties, because every local edit will
 * have been echoed back by the server. */
export function mergeState(serverGrinder, local) {
  const server = serverGrinder || {};
  const byId = new Map((server.bags || []).map(b => [b.id, b]));
  const pending = [];
  for (const bag of local.bags || []) {
    if (byId.has(bag.id)) byId.set(bag.id, { ...byId.get(bag.id), ...bag });
    else { byId.set(bag.id, bag); pending.push(bag.id); }
  }
  return {
    bags: [...byId.values()],
    targets: { ...(server.targets || {}), ...local.targets },
    pending,
  };
}

export const newId = () =>
  `bag-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

/* Opening a bag finishes whichever was active. Mirrors advisor.open_bag so the two
 * agree about what "active" means. */
export function openBag(bags, id, when = Date.now() / 1000) {
  return bags.map(bag => {
    if (bag.id === id) return { ...bag, status: 'active', opened_utc: bag.opened_utc ?? when };
    if (bag.status === 'active') return { ...bag, status: 'finished', finished_utc: when };
    return bag;
  });
}

/* Which bag was in the grinder at a given moment.
 *
 * Resolved by opened_utc rather than by current status, so a shot from last month
 * stays attributed to the beans that actually produced it instead of being
 * reassigned to whatever is in the grinder today. Mirrors advisor.active_bag_at. */
export function activeBagAt(bags, utc) {
  const opened = (bags || [])
    .filter(b => b.opened_utc && b.opened_utc <= utc)
    .sort((a, b) => a.opened_utc - b.opened_utc);
  return opened.length ? opened[opened.length - 1] : null;
}

/* Bag label for a shot, given the epoch-ms timestamp the machine reports. */
export function bagForShot(bags, shotTimeMs) {
  if (!Number.isFinite(shotTimeMs)) return null;
  return activeBagAt(bags, shotTimeMs / 1000);
}

export function daysOffRoast(bag, now = Date.now() / 1000) {
  if (!bag?.roast_date) return null;
  const roasted = Date.parse(`${bag.roast_date}T00:00:00Z`);
  if (!Number.isFinite(roasted)) return null;
  return Math.floor((now * 1000 - roasted) / 86400000);
}

/* ---- rendering ------------------------------------------------------------ */

function renderAdvice(root, advice, targets) {
  const headline = root.querySelector('#advice-headline');
  const detail = root.querySelector('#advice-detail');
  const caveats = root.querySelector('#advice-caveats');
  const metrics = root.querySelector('#advice-metrics');

  if (!advice) {
    headline.textContent = 'Waiting for the bridge';
    headline.dataset.status = 'insufficient_data';
    detail.textContent =
      'Grind data appears once the bridge is running and has paired a grind with the shot it produced.';
    caveats.replaceChildren();
    metrics.hidden = true;
    return;
  }

  headline.textContent = advice.headline || '—';
  headline.dataset.status = advice.status || '';
  detail.textContent = advice.detail || '';

  /* Caveats are shown, never hidden: they are how you judge whether to trust the
   * number above them. */
  caveats.replaceChildren(
    ...(advice.caveats || []).map(text => {
      const li = document.createElement('li');
      li.textContent = text;
      return li;
    })
  );

  metrics.hidden = false;
  const pairs = [
    ['Flow now', `${num(advice.observed_flow)} g/s`, `${num(advice.observed_time_s, 0)} s`],
    ['Flow target', `${num(advice.target_flow)} g/s`,
      `${num(advice.target_time_s ?? targets.time_s, 0)} s at 1:${num(targets.ratio, 1)}`],
    ['Setting now', mm(advice.current_mm), `${advice.shots_used || 0} shot(s) used`],
    ['Suggested', mm(advice.suggested_mm),
      Number.isFinite(advice.delta_mm)
        ? `${advice.delta_mm >= 0 ? '+' : ''}${advice.delta_mm.toFixed(3)} mm`
        : 'no change yet'],
  ];
  metrics.replaceChildren(...pairs.map(([label, value, note]) => {
    const cell = document.createElement('div');
    const strong = document.createElement('strong');
    strong.textContent = value;
    const span = document.createElement('span');
    span.textContent = label;
    const small = document.createElement('small');
    small.textContent = note;
    cell.append(strong, span, small);
    return cell;
  }));
}

function renderGrinds(root, grinds, bags) {
  const body = root.querySelector('#grind-rows');
  if (!grinds?.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 5;
    td.textContent = 'No grinds recorded yet.';
    td.style.color = 'var(--muted)';
    tr.append(td);
    body.replaceChildren(tr);
    return;
  }
  const byId = new Map(bags.map(b => [b.id, b]));
  body.replaceChildren(...grinds.slice(0, 12).map(g => {
    const tr = document.createElement('tr');
    const when = new Date(g.observed_utc * 1000);
    const miss = Number.isFinite(g.measured_g) && Number.isFinite(g.target_g)
      ? g.measured_g - g.target_g : null;
    const bag = byId.get(g.bag);
    const cells = [
      [`${dayFormat.format(when)}`, clockFormat.format(when)],
      [Number.isFinite(g.measured_g) ? `${num(g.measured_g, 2)} g` : 'not weighed',
        miss === null ? '' : `${miss >= 0 ? '+' : ''}${miss.toFixed(2)} g vs target`],
      [Number.isFinite(g.grind_s) ? `${num(g.grind_s, 2)} s` : '—', ''],
      [mm(g.disc_mm), g.disc_mm ? '' : 'not recorded'],
      [bag?.name || '—', `recipe ${g.recipe ?? '—'}`],
    ];
    for (const [main, sub] of cells) {
      const td = document.createElement('td');
      td.textContent = main;
      if (sub) {
        const small = document.createElement('small');
        small.textContent = sub;
        td.append(small);
      }
      tr.append(td);
    }
    return tr;
  }));
}

function renderBags(root, bags, onOpen) {
  const active = bags.find(b => b.status === 'active');
  const onDeck = bags.filter(b => b.status === 'on_deck');

  const current = root.querySelector('#bag-current');
  if (active) {
    const age = daysOffRoast(active);
    current.replaceChildren();
    const name = document.createElement('strong');
    name.textContent = active.name;
    const meta = document.createElement('p');
    meta.textContent = [
      active.roaster,
      active.roast_date ? `roasted ${active.roast_date}` : null,
      age === null ? null : `${age} day${age === 1 ? '' : 's'} off roast`,
    ].filter(Boolean).join(' · ');
    current.append(name, meta);
    if (active.notes) {
      const notes = document.createElement('p');
      notes.textContent = active.notes;
      current.append(notes);
    }
  } else {
    current.textContent = 'Nothing marked as in the grinder.';
  }

  const list = root.querySelector('#bag-ondeck');
  if (!onDeck.length) {
    const li = document.createElement('li');
    li.className = 'bag-empty';
    li.textContent = 'Nothing on deck. Log a bag when you buy it, while the label is still on it.';
    list.replaceChildren(li);
    return;
  }
  list.replaceChildren(...onDeck.map(bag => {
    const li = document.createElement('li');
    const info = document.createElement('div');
    const name = document.createElement('strong');
    name.textContent = bag.name;
    const meta = document.createElement('small');
    const age = daysOffRoast(bag);
    meta.textContent = [
      bag.roaster,
      bag.roast_date ? `roasted ${bag.roast_date}` : 'no roast date',
      age === null ? null : `${age}d old`,
    ].filter(Boolean).join(' · ');
    info.append(name, meta);
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = 'Put in grinder';
    button.addEventListener('click', () => onOpen(bag.id));
    li.append(info, button);
    return li;
  }));
}

/* ---- wiring --------------------------------------------------------------- */

export function initGrinder(root, data) {
  if (!root) return () => {};
  let local = loadStore();

  const render = () => {
    const grinder = data.grinder;
    const state = mergeState(grinder, local);

    root.querySelector('#grinder-sync').textContent = state.pending.length
      ? `${state.pending.length} bag(s) saved in this browser only, on this device.`
      : 'Bags are saved in this browser only, on this device.';

    renderAdvice(root, grinder?.advice, state.targets);
    renderGrinds(root, grinder?.recent_grinds, state.bags);
    renderBags(root, state.bags, id => {
      // Persist the whole merged list: a status change can affect a server-side bag
      // (the one being finished), which must survive the next render.
      local.bags = openBag(state.bags, id);
      saveStore(local);
      render();
    });

    const ratio = root.querySelector('#target-ratio');
    const time = root.querySelector('#target-time');
    if (document.activeElement !== ratio) ratio.value = state.targets.ratio;
    if (document.activeElement !== time) time.value = state.targets.time_s;

    const stats = root.querySelector('#grinder-stats');
    stats.textContent = grinder
      ? `${grinder.shots_total?.toLocaleString() ?? '—'} grinds · ${num(grinder.kg_ground, 1)} kg · `
        + `${grinder.dose_within_02g_pct ?? '—'}% within 0.2 g of target`
      : 'No grinder data in this snapshot.';
  };

  root.querySelector('#bag-form').addEventListener('submit', event => {
    event.preventDefault();
    const form = event.target;
    const name = form.elements.name.value.trim();
    if (!name) return;
    local.bags = [...local.bags, {
      id: newId(),
      name,
      roaster: form.elements.roaster.value.trim() || undefined,
      roast_date: form.elements.roast_date.value || undefined,
      notes: form.elements.notes.value.trim() || undefined,
      status: 'on_deck',
      acquired_utc: Date.now() / 1000,
    }];
    saveStore(local);
    form.reset();
    render();
  });

  root.querySelector('#target-form').addEventListener('submit', event => {
    event.preventDefault();
    const ratio = root.querySelector('#target-ratio').valueAsNumber;
    const time = root.querySelector('#target-time').valueAsNumber;
    if (!(ratio > 0.5 && ratio < 6) || !(time > 5 && time < 120)) return;
    local.targets = { ratio, time_s: time };
    saveStore(local);
    root.querySelector('#target-note').textContent =
      'Saved. The suggestion is recalculated server-side at the next collection.';
    render();
  });

  render();
  return render;
}
