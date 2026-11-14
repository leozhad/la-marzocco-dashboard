import { createMatrix } from './matrix.js';
import { DEFAULT_COFFEE_DOSE_G, doseForShot, ratioLabel, validDose } from './espresso-ratio.mjs';
import { MACHINE_SETUP } from './machine-setup.mjs';

let data = JSON.parse(document.getElementById('machine-data').textContent);
// Grinder feature flag. The collector publishes features.grinder only when it is on,
// and the server renders the grinder markup only then too. The module is loaded on
// demand, so with the flag off the page neither contains nor fetches any of it.
const GRINDER = Boolean(data.features?.grinder);
const grinder = GRINDER ? await import('./grinder.mjs') : null;
// Dynamic for the same reason grinder.mjs is: with the feature off the
// publisher does not upload any grinder-* module, so a static import would
// take the whole bundle down rather than degrade.
const { GRINDER_SETUP, BRIDGE_SETUP } = GRINDER
  ? await import('./grinder-bridge-setup.mjs')
  : { GRINDER_SETUP: null, BRIDGE_SETUP: null };
let selectedTime = data.recent_shots?.[0]?.time;
let selectedComponent = 'boiler';
let model = null;
let refreshFailed = false;
let refreshing = false;
let currentTab = 'overview';
const savedViews = {};
const modelDisplay = document.getElementById('machine-display');
let recipe = { defaultDose: DEFAULT_COFFEE_DOSE_G, shots: {} };
try {
  const saved = JSON.parse(localStorage.getItem('espresso.recipe.v1') || 'null');
  if (saved && typeof saved === 'object') {
    recipe.defaultDose = Object.hasOwn(saved, 'defaultDose') ? (validDose(saved.defaultDose) ? saved.defaultDose : null) : DEFAULT_COFFEE_DOSE_G;
    if (saved.shots && typeof saved.shots === 'object') {
      recipe.shots = Object.fromEntries(Object.entries(saved.shots).filter(([, value]) => validDose(value)));
    }
  }
} catch {}
const matrix = createMatrix(document.getElementById('matrix-canvas'), document.getElementById('matrix-toggle'));
const set = (selector, text) => document.querySelectorAll(selector).forEach(element => {
  const value = String(text ?? '');
  if (element.textContent !== value) element.textContent = value;
});
const number = value => Number.isFinite(value) ? value.toLocaleString(undefined, { maximumFractionDigits: 1 }) : '—';
const dateFormat = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
const timeFormat = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit', timeZoneName: 'short' });
const date = value => value && Number.isFinite(new Date(value).getTime()) ? dateFormat.format(new Date(value)) : 'Not reported';
const tabs = [...document.querySelectorAll('[data-tab]')];
let renderGrinderTab = () => {};
// The grinder's 3D model. Declared up here rather than beside its import
// because render() reads it and render() is called before that import block is
// reached - a `let` further down would still be in its temporal dead zone and
// the first render would throw. It is kept out of grinder.mjs on purpose: that
// module is unit tested under Node, where importing Three.js would break it.
let grinderModel = null;
function grinderComponent(name, detail) {
  set('#grinder-component-title', detail?.title || '');
  set('#grinder-component-description', detail?.body || '');
}
// The setting the dial-in advice is actually computed from, and the dose the
// grinder weighed. Falls back to the newest grind record when the advisor has
// not published a current setting.
function grinderReadings() {
  const g = data.grinder;
  const latest = g?.recent_grinds?.[0];
  return {
    gap: Number.isFinite(g?.advice?.current_mm) ? g.advice.current_mm
      : Number.isFinite(latest?.disc_mm) ? latest.disc_mm : null,
    dose: Number.isFinite(latest?.dose_g) ? latest.dose_g : null,
  };
}
// Grinder tab. initGrinder returns its own render fn, called from render() so the tab
// follows every data refresh. onChange re-renders the brew log after an owner edit,
// since opening a bag changes which beans the Beans column shows.
if (GRINDER) {
  renderGrinderTab = grinder.initGrinder(document.getElementById('grinder'), () => data,
    { onChange: () => renderShots() });
}
const machineKey = () => data.machine_info?.serial_number || 'linea-mini';
const currentDose = shot => doseForShot(recipe, machineKey(), shot?.time);
const shotRatio = shot => ratioLabel(shot?.dose_value, currentDose(shot).grams);
/* Beans for a shot. Uses the same merged bag list the Grinder tab shows, so the
 * brew log and the grinder never disagree about which beans were in use. */
const shotBag = shot => (GRINDER ? grinder.bagForShot(grinder.grinderBags(), shot?.time) : null);

function saveRecipe() {
  try {
    localStorage.setItem('espresso.recipe.v1', JSON.stringify(recipe));
    set('#dose-storage-note', 'Saved on this device. The machine reports beverage yield, not dry coffee dose.');
  } catch {
    set('#dose-storage-note', 'Applied for this session. Browser storage is unavailable.');
  }
  renderShots();
}
function updateDoseEditor(shot, force = false) {
  const info = currentDose(shot);
  set('.ratio', shotRatio(shot));
  set('.ratio-note', info.grams ? `${number(info.grams)}g dry coffee · ${info.source}. Ratio = beverage yield ÷ dry coffee dose.` :
    'Enter the dry coffee dose to calculate the brew ratio.');
  const defaultInput = document.getElementById('default-coffee-dose');
  const shotInput = document.getElementById('shot-coffee-dose');
  shotInput.disabled = !shot;
  document.getElementById('use-default-dose').disabled = !shot;
  if (document.activeElement !== defaultInput) defaultInput.value = recipe.defaultDose ?? '';
  if (force || document.activeElement !== shotInput) shotInput.value = recipe.shots[`${machineKey()}:${shot?.time}`] ?? '';
  set('.dose-link', info.grams ? 'Adjust coffee dose ↗' : 'Set coffee dose for ratios ↗');
}
document.getElementById('dose-settings').addEventListener('submit', event => {
  event.preventDefault();
  const defaultInput = document.getElementById('default-coffee-dose'), shotInput = document.getElementById('shot-coffee-dose');
  const defaultDose = defaultInput.value === '' ? null : defaultInput.valueAsNumber;
  const specificDose = shotInput.value === '' ? null : shotInput.valueAsNumber;
  if ((defaultDose !== null && !validDose(defaultDose)) || (specificDose !== null && !validDose(specificDose))) return;
  recipe.defaultDose = defaultDose;
  const key = `${machineKey()}:${selectedTime}`;
  if (specificDose === null) delete recipe.shots[key]; else recipe.shots[key] = specificDose;
  saveRecipe();
});
document.getElementById('use-default-dose').addEventListener('click', () => {
  delete recipe.shots[`${machineKey()}:${selectedTime}`];
  document.getElementById('shot-coffee-dose').value = '';
  saveRecipe();
});
document.querySelectorAll('[data-edit-dose]').forEach(button => button.addEventListener('click', () => {
  showTab('journal');
  document.getElementById('dose-settings').scrollIntoView({ behavior: 'instant', block: 'center' });
  document.getElementById('default-coffee-dose').focus({ preventScroll: true });
}));

function showTab(name) {
  if (!tabs.some(button => button.dataset.tab === name)) name = 'overview';
  const changed = currentTab !== name;
  if (changed && model && ['overview', 'inside'].includes(currentTab)) savedViews[currentTab] = model.view();
  if (name === 'overview' || name === 'inside') {
    document.getElementById(`${name}-model-slot`).append(modelDisplay);
  } else {
    model?.pauseReplay();
  }
  tabs.forEach(button => {
    const active = button.dataset.tab === name;
    button.setAttribute('aria-selected', String(active));
    button.tabIndex = active ? 0 : -1;
  });
  document.querySelectorAll('.panel').forEach(panel => { panel.hidden = panel.id !== name; });
  if (changed && model) {
    if (savedViews[name]) model.restoreView(savedViews[name]);
    else if (name === 'inside') model.mode('cutaway');
  }
  currentTab = name;
  // Scoped to the machine's own scene: set() writes to every match, and the
  // grinder tab now has a .scene-label of its own that this would relabel
  // "THE LINEA MINI · WHITE".
  set('#machine-display .scene-label',
    name === 'inside' ? 'INSIDE THE MINI · CONNECTIVITY & BREWING' : 'THE LINEA MINI · WHITE');
  model?.resize();
  window.scrollTo({ top: 0, behavior: 'instant' });
}
tabs.forEach((button, index) => {
  button.addEventListener('click', () => showTab(button.dataset.tab));
  button.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 :
      (index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
    showTab(tabs[next].dataset.tab); tabs[next].focus();
  });
});
document.querySelectorAll('[data-open]').forEach(button => button.addEventListener('click', () => {
  showTab(button.dataset.open); document.getElementById(`tab-${button.dataset.open}`).focus();
}));
document.getElementById('choose-replay-shot').addEventListener('click', () => showTab('journal'));
document.getElementById('focus-iot').addEventListener('click', () => {
  model?.mode('cutaway'); model?.focus('iot'); component('iot');
});

function updateReplay(state) {
  const shot = (data.recent_shots || []).find(item => item.time === selectedTime);
  const valid = shot && Number.isFinite(shot.extraction_seconds) && shot.extraction_seconds > 0 &&
    Number.isFinite(shot.dose_value) && shot.dose_value >= 0;
  const same = !!state && state.shotTime === selectedTime;
  const active = same && state?.active;
  const paused = same && state?.status === 'paused';
  for (const button of document.querySelectorAll('[data-replay-play]')) {
    button.disabled = !model || !valid;
    button.textContent = active ? 'Ⅱ Pause replay' : paused ? '▶ Resume replay' : '▶ Play selected shot';
    button.setAttribute('aria-pressed', String(!!active));
  }
  const index = (data.recent_shots || []).indexOf(shot);
  set('#replay-selected', valid ? `${index === 0 ? 'Latest shot' : `Shot ${index + 1}`} · ${number(shot.extraction_seconds)}s / ${number(shot.dose_value)}g${currentDose(shot).grams ? ` · ${shotRatio(shot)}` : ''}` : 'No recorded shot available');
  const display = same && state.status !== 'idle' ? state : {
    elapsed: 0, duration: valid ? shot.extraction_seconds : 0,
    yield: 0, targetYield: valid ? shot.dose_value : 0,
    progress: 0, phase: 'Ready to replay',
  };
  set('#replay-phase', paused ? `Paused · ${display.phase}` : display.phase);
  set('#replay-clock', `${display.elapsed.toFixed(1)} / ${display.duration.toFixed(1)} s`);
  set('#replay-yield', `${display.yield.toFixed(1)} / ${display.targetYield.toFixed(1)} g`);
  const progress = document.querySelector('.replay-progress');
  progress.setAttribute('aria-valuenow', String(Math.round(display.progress * 100)));
  progress.querySelector('span').style.width = `${display.progress * 100}%`;
}
function playSelectedShot(forceStart = false) {
  const shot = (data.recent_shots || []).find(item => item.time === selectedTime);
  if (!model || !shot || !Number.isFinite(shot.extraction_seconds) || shot.extraction_seconds <= 0 ||
      !Number.isFinite(shot.dose_value) || shot.dose_value < 0) return;
  const bounds = modelDisplay.getBoundingClientRect();
  if (bounds.top < 0 || bounds.bottom > innerHeight) modelDisplay.scrollIntoView({ behavior: 'instant', block: 'start' });
  requestAnimationFrame(() => forceStart ? model.startReplay(shot) : model.toggleReplay(shot));
}
function operatePaddle() {
  if (!model) return;
  if (model.diagnostics().replay.paddleOn) model.releasePaddle();
  else playSelectedShot(true);
}
document.querySelectorAll('[data-replay-play]').forEach(button => button.addEventListener('click', () => playSelectedShot()));
document.getElementById('reset-shot').addEventListener('click', () => model?.resetReplay());
document.getElementById('replay-speed').addEventListener('change', event => model?.setReplaySpeed(Number(event.target.value)));

function component(name) {
  selectedComponent = name;
  const status = data.status || {}, brew = data.brewing || {};
  const descriptions = {
    boiler: ['01 / Integrated brew group',
      `Target ${number(status.coffee_boiler_temp)}°F · ${status.coffee_boiler_ready ? 'Ready' : 'Not ready'}. The V1.5 parts catalog specifies a 0.17 L integrated brew boiler and a separate 3 L steam boiler.`],
    group: ['02 / Brew-by-weight',
      `Paddle right: off. Move left to brew. Dose A: ${number(brew.dose_1)}g · Dose B: ${number(brew.dose_2)}g. Brew-by-weight stops flow at the target; return the manual paddle right afterward.`],
    scale: ['03 / La Marzocco Connected Scale',
      `Made with Acaia · ${data.machine_info?.serial_number === MACHINE_SETUP.serialNumber ? 'Pantechnicon P361 tray, with a nearly flush black insert' : 'Recessed tray installation'} · ${status.scale_connected ? 'Connected' : 'Disconnected'} · ${number(status.scale_battery)}% battery. ${status.scale_calibration_required ? 'Calibration required.' : 'No calibration requested.'} Completed-shot weights appear in the brew log.`],
    iot: ['04 / ESP32 connectivity gateway',
      `Gateway: ${data.connectivity?.gateway_hardware?.toUpperCase() || 'ESP32 (recorded hardware identification)'}. Firmware: ${data.connectivity?.gateway_firmware || 'see machine details'}. The gateway links the controller to Wi-Fi and the La Marzocco app. The installation guide shows a serial connection between controller and gateway.`],
    pump: ['05 / Rotary pump',
      'The pump moves water into the brew circuit. Replay particles show the route through the integrated group; they are not measured flow or pressure data.'],
  };
  document.querySelectorAll('[data-component]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.component === name)));
  set('#component-title,#inside-component-title', descriptions[name][0]);
  set('#component-description,#inside-component-description', descriptions[name][1]);
}
document.querySelectorAll('[data-component]').forEach(button => button.addEventListener('click', () => component(button.dataset.component)));

function freshness() {
  const age = Date.now() - new Date(data.timestamp).getTime();
  const stale = !Number.isFinite(age) || age > 10 * 60 * 1000;
  const minutes = Math.max(0, Math.floor(age / 60000));
  set('#freshness-label', refreshFailed ? 'Refresh unavailable' : stale ? 'Data delayed' :
    minutes < 1 ? 'Updated just now' : `Updated ${minutes} min ago`);
  set('#snapshot-time', Number.isFinite(age) ? timeFormat.format(new Date(data.timestamp)) : 'Last update not reported');
  document.getElementById('freshness-dot').classList.toggle('stale', stale || refreshFailed);
  document.querySelector('.freshness').title = `Last successful collection: ${date(data.timestamp)}`;
  const status = data.status || {};
  set('#machine-state', stale ? 'DATA DELAYED' : !status.power_on ? 'MACHINE OFF' :
    status.coffee_boiler_ready ? 'READY TO BREW' : 'WARMING UP');
}

function selectedShot(index) {
  const shots = data.recent_shots || [];
  const shot = shots[index];
  if (!shot) {
    model?.resetReplay(); updateReplay();
    updateDoseEditor(null);
    set('.duration', '—'); set('.yield', '—'); set('.target', '—');
    set('.shot-date', 'No recent shots reported'); set('.shot-dose', '');
    set('#comparison', 'Comparison will appear when recent shots are available.');
    set('#latest-title', 'Recent shots'); set('#journal-title', 'Recent shots');
    return;
  }
  const previousTime = selectedTime;
  selectedTime = shot.time;
  if (previousTime !== selectedTime) model?.resetReplay();
  updateDoseEditor(shot, previousTime !== selectedTime);
  const detailBag = shotBag(shot);
  const detailAge = detailBag ? grinder.daysOffRoast(detailBag, shot.time / 1000) : null;
  if (GRINDER) set('.shot-beans', detailBag
    ? [detailBag.name, detailBag.roaster, detailAge === null ? null : `${detailAge} days off roast`]
        .filter(Boolean).join(' · ')
    : 'No beans logged for this shot.');
  set('.duration', number(shot.extraction_seconds)); set('.yield', number(shot.dose_value));
  set('.target', number(shot.target_temperature_f)); set('.shot-date', date(shot.time));
  set('.shot-dose', shot.dose_index === 'DoseA' ? 'Dose A' : shot.dose_index === 'DoseB' ? 'Dose B' : shot.dose_index || '');
  set('#latest-title', index === 0 ? 'The latest shot' : `Shot ${index + 1}`);
  set('#journal-title', index === 0 ? 'The latest shot' : `Shot ${index + 1}`);
  document.querySelectorAll('[data-shot]').forEach(button => button.setAttribute('aria-pressed', String(Number(button.dataset.shot) === index)));
  document.querySelectorAll('[data-row]').forEach(row => row.classList.toggle('selected', Number(row.dataset.row) === index));
  const average = shots.reduce((sum, item) => sum + item.extraction_seconds, 0) / shots.length;
  const meanYield = shots.reduce((sum, item) => sum + item.dose_value, 0) / shots.length;
  set('#comparison', `${shots.length}-shot average: ${average.toFixed(1)}s and ${meanYield.toFixed(1)}g. This shot ran ${Math.abs(shot.extraction_seconds - average).toFixed(1)}s ${shot.extraction_seconds >= average ? 'longer' : 'shorter'} than that average.`);
  updateReplay(model?.diagnostics().replay);
}
function renderShots() {
  // Scoped to #journal: the Grinder tab reuses .journal-list for its own table, so an
  // unscoped selector would depend on DOM order and fill the wrong one if panels moved.
  const miniature = document.querySelector('.mini-shots'), body = document.querySelector('#journal .journal-list tbody');
  miniature.replaceChildren(); body.replaceChildren();
  const shots = data.recent_shots || [];
  shots.forEach((shot, index) => {
    const button = document.createElement('button');
    button.textContent = index === 0 ? 'Latest' : `Shot ${index + 1}`;
    button.dataset.shot = index; button.setAttribute('aria-pressed', 'false');
    button.addEventListener('click', () => selectedShot(index)); miniature.append(button);
    const row = document.createElement('tr'); row.dataset.row = index;
    const cell = document.createElement('td'), control = document.createElement('button'), time = document.createElement('small');
    control.append(document.createTextNode(index === 0 ? 'Latest' : `Shot ${index + 1}`));
    time.textContent = date(shot.time); control.append(time);
    control.addEventListener('click', () => {
      selectedShot(index);
      if (innerWidth <= 700) document.querySelector('.journal-layout>aside').scrollIntoView({ behavior: 'instant', block: 'start' });
    });
    cell.append(control); row.append(cell);
    const bag = shotBag(shot);
    [`${number(shot.extraction_seconds)}s`, `${number(shot.dose_value)}g`, shotRatio(shot), ...(GRINDER ? [bag?.name || '—'] : []), `${number(shot.target_temperature_f)}°F`].forEach((text, cellIndex) => {
      const td = document.createElement('td'); td.textContent = text; row.append(td);
      if (cellIndex === 2) {
        const dose = currentDose(shot);
        const source = document.createElement('small'); source.className = 'ratio-source';
        source.textContent = dose.grams ? `${number(dose.grams)}g ${dose.source === 'recipe default' ? 'default' : 'dose'}` : 'Dose needed';
        td.append(source);
      }
      if (GRINDER && cellIndex === 3 && bag) {
        const age = grinder.daysOffRoast(bag, shot.time / 1000);
        const sub = document.createElement('small');
        sub.textContent = age === null ? (bag.roaster || '') : `${age}d off roast`;
        td.append(sub);
      }
    });
    body.append(row);
  });
  const index = shots.findIndex(shot => shot.time === selectedTime);
  selectedShot(index < 0 ? 0 : index);
}
function renderTrend() {
  const trend = data.usage_trend;
  const barsRoot = document.querySelector('.week-bars');
  barsRoot.replaceChildren();
  set('#week-shots', number(trend?.total_shots)); set('#week-flushes', number(trend?.total_flushes));
  set('.day-readout', trend ? `Select a day · ${trend.timezone}` : 'Daily activity is not currently reported.');
  if (!trend) return;
  const max = Math.max(...trend.daily.flatMap(day => [day.shots, day.flushes]), 1);
  trend.daily.forEach(day => {
    const button = document.createElement('button'); button.className = 'day';
    button.setAttribute('aria-label', `${day.label}: ${day.shots} shots, ${day.flushes} flushes`);
    const bars = document.createElement('span'); bars.className = 'bars';
    ['shots', 'flushes'].forEach((key, index) => {
      const bar = document.createElement('span'); bar.className = `bar${index ? ' flush' : ''}`;
      bar.style.height = `${day[key] / max * 74}px`; if (day[key] === 0) bar.style.visibility = 'hidden';
      bars.append(bar);
    });
    const label = document.createElement('small'); label.textContent = day.label.split(' ')[0];
    button.append(bars, label);
    const describe = () => set('.day-readout', `${day.label} · ${day.shots} shots · ${day.flushes} flushes`);
    button.addEventListener('click', describe); button.addEventListener('focus', describe);
    barsRoot.append(button);
  });
}
function renderDetails() {
  const settings = data.settings || {}, care = data.maintenance || {}, status = data.status || {};
  set('#lifetime', `${number(data.statistics?.total_shots)} shots\n${number(data.statistics?.total_flushes)} flushes`);
  set('#maintenance', `Last cleaning: ${care.last_cleaning_date || 'Not reported'}\nSmart standby: ${settings.smart_standby_enabled ? `${settings.smart_standby_minutes} minutes` : 'Disabled'}\nWater: ${settings.plumbed_in ? 'Plumbed in' : 'Tank'}`);
  set('#network-details', `Wi-Fi: ${settings.wifi_ssid || 'Not reported'} (${number(settings.wifi_signal)} dBm)\nGateway: ${data.connectivity?.gateway_hardware?.toUpperCase() || 'Not reported'}\nScale: ${status.scale_name || 'Not reported'}\nCalibration: ${status.scale_calibration_required ? 'Required' : 'Not requested'}\nClient: pylamarzocco ${data.client_version || ''}`);
  set('#firmware', `${data.machine_info?.firmware_version || 'Not reported'}\nUpdates: ${care.firmware_update_available ? 'Available' : 'Up to date'}`);
  set('#hardware-details', data.machine_info?.serial_number === MACHINE_SETUP.serialNumber
    ? `${MACHINE_SETUP.serialNumber}\nPantechnicon P361 tray · pre-2024\nPantechnicon walnut wood kit\nFellow Monty Demitasse · 3 oz / 90 ml\nMatte white ceramic · copper bases`
    : 'Accessory configuration has not been recorded for this machine.');
  renderGrinderHardware();
  const notes = document.getElementById('firmware-notes');
  const opened = new Set([...notes.querySelectorAll('details[open]')].map(el => el.dataset.name));
  notes.replaceChildren();
  for (const firmware of care.firmware_notes || []) {
    const details = document.createElement('details'), summary = document.createElement('summary'), content = document.createElement('p');
    details.dataset.name = firmware.name; details.open = opened.has(firmware.name);
    summary.textContent = `${firmware.name} ${firmware.version} release notes`; content.textContent = firmware.notes;
    details.append(summary, content); notes.append(details);
  }
}
// The grinder and the Pi that bridges it, beside the machine's own setup.
//
// Reported values come from the live snapshot and owner-confirmed ones from
// grinder-bridge-setup.mjs. The split is deliberate: a hardcoded copy of
// something the system reports is a lie waiting to happen, so nothing here
// restates a number that arrives in data.json.
function renderGrinderHardware() {
  if (!GRINDER) return;
  const g = data.grinder || {};
  const kg = Number.isFinite(g.kg_ground) ? `${number(g.kg_ground)} kg ground` : null;
  const shots = Number.isFinite(g.shots_total)
    ? `${g.shots_total.toLocaleString()} grinds` : null;
  const faults = (Number.isFinite(g.errors) && Number.isFinite(g.warnings))
    ? `${g.errors} errors · ${g.warnings} warnings` : null;

  set('#grinder-hardware', [
    // Reported by the grinder itself.
    [g.model, g.serial].filter(Boolean).join(' · ') || null,
    (Number.isFinite(g.hw_version) || Number.isFinite(g.sw_version))
      ? `hardware ${g.hw_version ?? '—'} · software ${g.sw_version ?? '—'}` : null,
    shots, kg, faults,
    // Owner-confirmed.
    `${GRINDER_SETUP.burrs.diameterMm} mm ${GRINDER_SETUP.burrs.type}`,
    `${GRINDER_SETUP.hopper.capacityG} g hopper · part ${GRINDER_SETUP.hopper.partNumber}`,
    `${GRINDER_SETUP.hopper.heightMm} mm tall · ${GRINDER_SETUP.hopper.note}`,
    GRINDER_SETUP.finish,
    GRINDER_SETUP.firmware.what,
    `gap ${GRINDER_SETUP.gap.observedMm} mm observed`,
  ].filter(Boolean).join('\n'));

  // Bridge health is reported; everything else about the Pi is configuration.
  const seen = Number.isFinite(g.bridge_last_seen_utc)
    ? `last seen ${grinder.ago(g.bridge_last_seen_utc)}` : null;
  set('#bridge-hardware', [
    BRIDGE_SETUP.host.board,
    BRIDGE_SETUP.host.os,
    BRIDGE_SETUP.radios.grinderLink,
    BRIDGE_SETUP.radios.homeLink,
    `polls every ${BRIDGE_SETUP.poll.intervalS} s · ${BRIDGE_SETUP.poll.note}`,
    `${BRIDGE_SETUP.identity.method} · ${BRIDGE_SETUP.identity.detail}`,
    BRIDGE_SETUP.identity.scope,
    g.bridge_online === false ? 'bridge offline' : seen,
  ].filter(Boolean).join('\n'));
}

function render() {
  const status = data.status || {};
  set('#boiler-value', number(status.coffee_boiler_temp));
  set('#boiler-status', status.coffee_boiler_ready ? 'Ready' : 'Not ready');
  set('#steam-value', status.steam_boiler_status || '—');
  set('#battery-value', Number.isFinite(status.scale_battery) ? Math.round(status.scale_battery) : '—');
  set('#scale-state', status.scale_connected ? 'Connected Scale' : 'Disconnected');
  renderShots(); renderTrend(); renderDetails(); component(selectedComponent); freshness(); model?.update(data);
  renderGrinderTab();
  if (grinderModel) {
    const { gap, dose } = grinderReadings();
    grinderModel.setGrind(gap, dose);
  }
}
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  const button = document.getElementById('refresh-data'); button.disabled = true;
  try {
    const response = await fetch('/data.json', { cache: 'no-store', signal: AbortSignal.timeout(15000) });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const next = await response.json();
    if (!next.status || !next.statistics || !Number.isFinite(new Date(next.timestamp).getTime())) throw new Error('Invalid machine data');
    refreshFailed = false;
    if (next.timestamp !== data.timestamp) { data = next; render(); }
    freshness();
  } catch (error) {
    refreshFailed = true; freshness();
    console.warn('Keeping the last successful machine data:', error.message);
  } finally { refreshing = false; button.disabled = false; }
}
document.getElementById('refresh-data').addEventListener('click', refresh);
document.addEventListener('visibilitychange', () => { if (!document.hidden) { freshness(); refresh(); } });
setInterval(() => { if (!document.hidden) refresh(); }, 60000);
setInterval(() => { if (!document.hidden) freshness(); }, 15000);
render();
import('./machine.js').then(({createMachine}) => {
  model = createMachine(document.getElementById('machine-viewport'), component, {
    onShotRequest: operatePaddle, onReplayUpdate: updateReplay,
  });
  model.update(data);
  model.setReplaySpeed(Number(document.getElementById('replay-speed').value));
  if (currentTab === 'inside') model.mode('cutaway');
  updateReplay(model.diagnostics().replay);
}).catch(error => {
  console.warn('3D view unavailable:', error.message);
  set('#model-loading', '3D is unavailable in this browser. Your machine readings and brew log are still available.');
  document.querySelectorAll('[data-mode],[data-camera],#rotate-model,#interact-model').forEach(button => { button.disabled = true; });
  document.querySelectorAll('.hotspot').forEach(button => { button.hidden = true; });
});
// Hints, one per mode. The cutaway and exploded ones say the internals are
// illustrative because that is the moment a viewer would otherwise read them as
// measured: the exterior is from Mahlkönig's dimensioned drawing, the insides
// are not, and only one of those two claims survives being looked at closely.
const GRINDER_HINTS = {
  assembled: 'DRAG TO ORBIT · TAP A PART TO READ ABOUT IT',
  cutaway: 'INTERNAL PLACEMENT IS ILLUSTRATIVE · GAP SHOWN EXAGGERATED',
  exploded: 'INTERNAL PLACEMENT IS ILLUSTRATIVE · TAP A PART TO READ ABOUT IT',
};
// Expanding the grinder scene. The panel is lifted into a fixed overlay rather
// than widened in place, and the stage it leaves behind keeps its height, so
// the sticky two-column layout is untouched on return. Escape closes it and
// focus goes back to the button that opened it, because below 1000px the scene
// is the last thing on the page and an overlay with no way out would strand the
// reader at the bottom of it.
function grinderExpansion(button) {
  const scene = document.getElementById('grinder-model-slot');
  const backdrop = document.createElement('div');
  backdrop.className = 'grinder-backdrop';
  backdrop.hidden = true;
  backdrop.setAttribute('aria-hidden', 'true');
  // INSIDE the stage, as the scene's own sibling. position:sticky creates a
  // stacking context - unlike relative or absolute with z-index auto - so the
  // stage is a sealed box: a backdrop outside it cannot be ordered against the
  // panel by z-index at all, and the first version of this put a scrim over the
  // very panel it was meant to sit behind, swallowing every click aimed at the
  // model. Siblings inside one context compare properly.
  scene.before(backdrop);
  const close = () => expand(false);
  function expand(on) {
    scene.classList.toggle('expanded', on);
    document.body.classList.toggle('grinder-expanded', on);
    backdrop.hidden = !on;
    button.setAttribute('aria-expanded', String(on));
    button.textContent = on ? 'Close ✕' : 'Expand ⤢';
    // The ResizeObserver inside the model picks the new aspect up on its own;
    // what it cannot know is that the panel grew enough to deserve a new camera
    // distance rather than the one framed for a 316px column.
    requestAnimationFrame(() => grinderModel?.refit());
    // No preventScroll: on close this is what brings the panel, which below
    // 1000px is the last thing on the page, back into view.
    button.focus();
  }
  button.addEventListener('click', () => expand(button.getAttribute('aria-expanded') !== 'true'));
  backdrop.addEventListener('click', close);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && button.getAttribute('aria-expanded') === 'true') close();
  });
}
if (GRINDER) {
  import('./grinder-model.js').then(({ createGrinder }) => {
    const viewport = document.getElementById('grinder-viewport');
    document.getElementById('grinder-model-loading')?.remove();
    grinderModel = createGrinder(viewport, grinderComponent);
    const { gap, dose } = grinderReadings();
    grinderModel.setGrind(gap, dose);
    document.querySelectorAll('[data-grinder-camera]').forEach(button => {
      button.addEventListener('click', () => grinderModel.camera(button.dataset.grinderCamera));
    });
    const modes = [...document.querySelectorAll('[data-grinder-mode]')];
    modes.forEach(button => button.addEventListener('click', () => {
      const value = grinderModel.mode(button.dataset.grinderMode);
      modes.forEach(other => other.setAttribute('aria-pressed', String(other.dataset.grinderMode === value)));
      set('#grinder-model-hint', GRINDER_HINTS[value]);
    }));
    document.getElementById('grinder-zoom-in')
      ?.addEventListener('click', () => grinderModel.zoom(0.78));
    document.getElementById('grinder-zoom-out')
      ?.addEventListener('click', () => grinderModel.zoom(1.28));
    const rotate = document.getElementById('grinder-rotate');
    rotate?.addEventListener('click', () => {
      grinderModel.autoRotate = !grinderModel.autoRotate;
      rotate.setAttribute('aria-pressed', String(grinderModel.autoRotate));
    });
    const interact = document.getElementById('grinder-interact');
    interact?.addEventListener('click', () => {
      const on = interact.getAttribute('aria-pressed') !== 'true';
      grinderModel.interactive = on;
      interact.setAttribute('aria-pressed', String(on));
      interact.textContent = on ? 'Done · scroll page' : 'Interact with 3D';
    });
    grinderModel.interactive = false;
    grinderExpansion(document.getElementById('grinder-expand'));
  }).catch(error => {
    console.warn('Grinder 3D view unavailable:', error.message);
    set('#grinder-model-loading',
      '3D is unavailable in this browser. Your dial-in advice and grind history are still available.');
    document.querySelectorAll('[data-grinder-camera],[data-grinder-mode],#grinder-zoom-in,'
      + '#grinder-zoom-out,#grinder-rotate,#grinder-interact,#grinder-expand')
      .forEach(button => { button.disabled = true; });
  });
}

window.espressoDiagnostics = () => ({
  dataTimestamp: data.timestamp, clientVersion: data.client_version, refreshing, refreshFailed,
  selectedShot: selectedTime, shotCount: data.recent_shots?.length || 0, activeTab: currentTab,
  model: model?.diagnostics() || null, matrix: matrix.diagnostics(),
  grinderModel: grinderModel?.diagnostics() || null,
});
