// Owner-confirmed configuration for the grinder and the Pi that bridges it,
// in the same spirit as machine-setup.mjs: notes about the installation, not
// telemetry. Anything the system actually reports - model, serial, versions,
// lifetime counters, bridge health - comes live from data.json and is NOT
// duplicated here, because a hardcoded copy of a reported value is a lie
// waiting to happen.
//
// Every statement below was verified directly rather than assumed, and the
// handful that could not be are marked.

export const GRINDER_SETUP = Object.freeze({
  // The hopper the owner actually runs, which is not the one the grinder ships
  // with. Mahlkönig publishes an overall height only for the 1200 g
  // configuration, so the total is derived: the standard hopper occupies
  // 619 - 363 = 256 mm above the collar and this one about 120 mm, which three
  // independent methods put within 2 mm of each other.
  hopper: Object.freeze({
    capacityG: 250,
    partNumber: '700995',
    sizeMm: '152 across, 114 tall',
    heightMm: 482,
    standardHeightMm: 619,
    note: 'short hopper, so about 137 mm shorter than catalogue',
  }),

  burrs: Object.freeze({
    diameterMm: 65,
    type: 'flat, special steel',
    // The two Mahlkönig documents disagree and neither is obviously newer, so
    // both are carried rather than one being picked.
    lifeKg: '800 to 1000',
  }),

  // The reason this grinder appears on the dashboard at all. Stock firmware
  // records the dose but not the setting, and its own log reader walks off the
  // FRAM ring and reboots the grinder.
  firmware: Object.freeze({
    patched: true,
    what: 'SW300 patched so the shot log is readable and records the burr gap',
    why: 'stock firmware logs the dose but not the setting',
  }),

  // Measured, not specified: DDD indication on this machine runs below
  // Mahlkönig's published 180 to 600 um range, which is most likely a
  // property of this unit's service-set zero rather than of the model.
  gap: Object.freeze({
    observedMm: '0.022 to 0.072',
    publishedUm: '180 to 600',
    note: 'indication sits below the published range; zero is service-set by ear',
  }),

  finish: 'white shell, matte black front, polished aluminium top plate',
});

export const BRIDGE_SETUP = Object.freeze({
  host: Object.freeze({
    board: 'Raspberry Pi 3 Model B Plus',
    os: 'Raspberry Pi OS Lite, Debian 13, 64-bit',
    note: 'no desktop, no browser',
  }),

  // Two radios on purpose, and the reason is the whole architecture. The
  // grinder runs its own access point with no gateway and no internet, so the
  // Pi joins it on one interface and reaches the house on the other.
  radios: Object.freeze({
    grinderLink: 'wlan0 on the grinder’s own access point, no gateway',
    homeLink: 'wlan1 on the house network',
    why: 'the grinder’s AP has no route out, so the two cannot be one interface',
  }),

  poll: Object.freeze({
    intervalS: 120,
    // Not freely reducible: the same interval keeps the grinder's access point
    // from sleeping, so changing it is not only a question of freshness.
    note: 'also the keep-alive that stops the grinder’s AP sleeping',
  }),

  // The part worth stating plainly, because the obvious design would have been
  // a bearer token in a file and that is what this replaced.
  identity: Object.freeze({
    method: 'IAM Roles Anywhere',
    detail: 'X.509 certificate exchanged for 15-minute credentials',
    scope: 'may POST grind records and nothing else',
    note: 'no long-lived credential on the device; the signing CA is kept offline',
  }),
});
