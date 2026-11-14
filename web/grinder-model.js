import * as THREE from 'three';
import { OrbitControls } from './vendor/OrbitControls.js';
import { RoomEnvironment } from './vendor/RoomEnvironment.js';
import { GRINDER, u } from './grinder-setup.mjs';

// Exterior geometry follows Mahlkönig's own dimensioned drawing (spare-parts
// list v4.0, p.2) and brochure view, not a photograph and not recollection.
// grinder-setup.mjs carries every millimetre with the document it came from,
// and marks the handful of figures that are measured off the drawing rather
// than published. Read it before changing a number here.
//
// The two things most likely to be "corrected" wrongly by a later editor:
//
//   The body is a CYLINDER. The published 194 x 283 mm is the bounding box of
//   a round body plus a round platter offset forward of it - the plan view is
//   two overlapping circles. A box is wrong.
//
//   Only the top plate's RIM is polished. The flat top surface is dark
//   anthracite and carries the engraved grind scale. Making the whole collar
//   chrome is wrong.
//
// This is the owner's configuration specifically: the white two-tone shell and
// the 250 g short hopper. That means a white curved shell with a black front
// spine, an overall height near 480 mm rather than the catalogue's 619 mm, and
// no visible branding anywhere, because the logo clip belongs to the 1200 g
// hopper lid. None of those three is an omission.
export function createGrinder(viewport, onSelect = () => {}) {
  const mm = GRINDER.mm;
  const hop = GRINDER.hopper.mm;
  const mobile = matchMedia('(max-width:700px)');
  const reduced = matchMedia('(prefers-reduced-motion:reduce)');

  // Vertical datums, counter at y = 0. One unit is 100 mm.
  const collarTop = u(mm.collarTop);          // 3.63
  const collarBottom = u(mm.collarTop - mm.collarBandHeight);
  const frontTop = u(mm.bodyTop);             // 3.28
  const forkTop = u(mm.forkTop);              // 1.62
  const platterTop = u(mm.platformTop);       // 0.44
  const bodyR = u(mm.width) / 2;              // 0.97
  const platterR = u(GRINDER.base.mm.platterDiameter) / 2;
  const platterZ = u(GRINDER.base.mm.platterOffsetForward);
  const overall = collarTop + u(hop.height);  // ~4.77, used by the bounds fit

  // The flat front cover is a chord across the cylinder. Half-width chosen so
  // the panel reads as it does in the renders, about three quarters of the
  // body width; the chord's distance from the axis then follows from the
  // radius rather than being guessed separately.
  const frontHalf = bodyR * 0.76;
  const frontZ = Math.sqrt(bodyR * bodyR - frontHalf * frontHalf);

  const scene = new THREE.Scene();
  // Framed for a tall narrow object: at 194 x 477 mm this is about 2.5:1, so
  // the camera sits further back and lower than the machine model's would, and
  // the orbit target is near mid-height rather than at the group's origin.
  const camera = new THREE.PerspectiveCamera(32, 1, 0.1, 80);
  const home = new THREE.Vector3(-4.1, 3.4, 8.6);
  camera.position.copy(home);
  const renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, mobile.matches ? 1.6 : 2));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 0.95;
  renderer.domElement.setAttribute(
    'aria-label', 'Interactive 3D model of the white Mahlkönig E65S GbW with the short hopper');
  viewport.append(renderer.domElement);

  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.09;
  // Distance limits are set from the model's real bounds further down, once the
  // geometry exists; these two lines only keep OrbitControls consistent until
  // then. Do not tune them here.
  controls.maxPolarAngle = Math.PI * 0.49;
  controls.minPolarAngle = 0.12;
  controls.enablePan = false;
  controls.autoRotateSpeed = 0.5;

  const pmrem = new THREE.PMREMGenerator(renderer);
  const room = new RoomEnvironment();
  const environment = pmrem.fromScene(room, 0.04);
  scene.environment = environment.texture;
  room.dispose();
  pmrem.dispose();
  scene.add(new THREE.HemisphereLight(0xd5ebef, 0x324443, 1.1));
  function light(color, intensity, position) {
    const result = new THREE.DirectionalLight(color, intensity);
    result.position.set(...position);
    scene.add(result);
    return result;
  }
  const key = light(0xfff8e9, 3, [-3, 8, 6]);
  key.castShadow = true;
  key.shadow.mapSize.set(1024, 1024);
  Object.assign(key.shadow.camera,
    { left: -5, right: 5, top: 7, bottom: -4, near: 0.1, far: 24 });
  key.shadow.normalBias = 0.025;
  key.shadow.bias = -0.0001;
  key.shadow.radius = 3;
  light(0xc6e2ee, 2, [6, 4, -2]);
  light(0xffd3a3, 1.4, [-4, 2, -6]);

  function texture(draw, width = 512, height = width) {
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    draw(canvas.getContext('2d'), width, height);
    const result = new THREE.CanvasTexture(canvas);
    result.colorSpace = THREE.SRGBColorSpace;
    result.anisotropy = Math.min(renderer.capabilities.getMaxAnisotropy(), 8);
    return result;
  }
  let seed = 20261114;
  const random = () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296);

  // The shell and panels are a fine-grained textured powder coat, not a smooth
  // paint. A roughness map rather than a colour map, so the same canvas serves
  // the white shell and the black panels.
  const grainMap = texture((ctx, w, h) => {
    ctx.fillStyle = '#808080';
    ctx.fillRect(0, 0, w, h);
    for (let i = 0; i < 26000; i++) {
      const v = 108 + random() * 74;
      ctx.fillStyle = `rgb(${v},${v},${v})`;
      ctx.fillRect(random() * w, random() * h, 1.5, 1.5);
    }
  }, 256);
  grainMap.wrapS = grainMap.wrapT = THREE.RepeatWrapping;
  grainMap.repeat.set(5, 5);

  const standard = (color, metalness = 0, roughness = 0.4) =>
    new THREE.MeshStandardMaterial({ color, metalness, roughness });
  const coated = (color) => new THREE.MeshStandardMaterial({
    color, metalness: 0.08, roughness: 0.72, roughnessMap: grainMap,
  });

  // Three material families carry nearly everything, plus the two that look
  // wrong if folded into them: the dark anthracite top plate, which is matte
  // but not the panels' black, and the pale satin button faces.
  const mat = {
    shell: coated(0xe9ecec),      // white, and ONLY the curved side/rear shell
    panel: coated(0x15191a),      // front cover, pod, spout, platter, tray
    // Polished, top face and rim alike - corrected from the owner's photos.
    topPlate: standard(0xc4cdce, 1, 0.1),
    // The dark matte used for shadowed interiors and recess walls, which is
    // what the top plate was mistakenly given.
    cavity: standard(0x23282a, 0.2, 0.7),
    rim: standard(0xc9d2d3, 1, 0.08),   // mirror-polished aluminium
    steel: standard(0xbcc8c9, 1, 0.18), // the stainless dispensing assembly
    satin: standard(0xcdd4d2, 0.72, 0.34),
    chrome: standard(0xb0bfc0, 1, 0.16),
    grey: standard(0x6c7476, 0.1, 0.6),
    glass: new THREE.MeshPhysicalMaterial({
      color: 0x05080a, metalness: 0.2, roughness: 0.08, clearcoat: 1,
    }),
    hopper: new THREE.MeshPhysicalMaterial({
      color: 0xf2fbff, metalness: 0, roughness: 0.06, transparent: true,
      opacity: 0.26, transmission: 0.9, thickness: 0.4, clearcoat: 1,
      side: THREE.DoubleSide,
    }),
    bean: standard(0x5a3320, 0, 0.62),
    glow: new THREE.MeshStandardMaterial({
      color: 0xffe8c0, emissive: 0xffd79a, emissiveIntensity: 1.6,
    }),
  };

  const grinder = new THREE.Group();
  scene.add(grinder);

  function mesh(geometry, material, parent, position = [0, 0, 0], name = '') {
    const object = new THREE.Mesh(geometry, material);
    object.position.set(...position);
    object.castShadow = true;
    object.receiveShadow = true;
    object.name = name;
    parent.add(object);
    return object;
  }
  function box(size, position, material, parent = grinder, radius = 0.018, name = '') {
    const [w, h, d] = size;
    const r = Math.min(radius, w / 4, h / 4);
    const shape = new THREE.Shape();
    shape.moveTo(r, 0);
    shape.lineTo(w - r, 0); shape.quadraticCurveTo(w, 0, w, r);
    shape.lineTo(w, h - r); shape.quadraticCurveTo(w, h, w - r, h);
    shape.lineTo(r, h); shape.quadraticCurveTo(0, h, 0, h - r);
    shape.lineTo(0, r); shape.quadraticCurveTo(0, 0, r, 0);
    const bevel = Math.min(0.01, d / 5);
    const geometry = new THREE.ExtrudeGeometry(shape, {
      depth: d - bevel * 2, bevelEnabled: true, bevelSize: bevel,
      bevelThickness: bevel, bevelSegments: 2, steps: 1, curveSegments: 5,
    });
    geometry.center();
    return mesh(geometry, material, parent, position, name);
  }
  function cyl(rTop, rBottom, height, position, material, parent = grinder, segments = 56, name = '') {
    return mesh(new THREE.CylinderGeometry(rTop, rBottom, height, segments),
      material, parent, position, name);
  }
  function disc(radius, height, position, material, parent = grinder, name = '') {
    return cyl(radius, radius, height, position, material, parent, 56, name);
  }

  // ---------------------------------------------------------------------------
  // Body: the cylinder, the white shell, and the flat black front cover
  // ---------------------------------------------------------------------------
  const bodyTop = collarBottom;
  const bodyH = bodyTop - u(8);  // sits just clear of the counter on its feet
  const body = new THREE.Group();
  body.name = 'body';
  grinder.add(body);

  // The curved shell is the only part that is white. Drawn as an open-ended
  // cylinder through the rear arc only, so the front chord can be the black
  // cover without the white showing through behind it.
  // Three.js measures cylinder theta from +Z, so the opening for the front
  // cover is centred on theta = 0 and nothing is added to it. Getting this
  // wrong puts the white shell around the front and the black spine on the
  // flank, which is the opposite of the real machine.
  const halfGap = Math.asin(frontHalf / bodyR);
  const shellGeom = new THREE.CylinderGeometry(
    bodyR, bodyR, bodyH, 56, 1, true, halfGap, Math.PI * 2 - 2 * halfGap);
  mesh(shellGeom, mat.shell, body, [0, u(8) + bodyH / 2, 0], 'shell');

  // Cap the cylinder top and bottom so the open ends do not show.
  disc(bodyR, u(3), [0, bodyTop - u(1.5), 0], mat.cavity, body);
  disc(bodyR, u(3), [0, u(9.5), 0], mat.panel, body);

  // The shell is an open-ended single-sided surface, so without a liner the
  // far wall is back-face culled and the rear louvres show THROUGH the body as
  // a row of dashes on the white flank. A dark inner cylinder closes it.
  const liner = new THREE.CylinderGeometry(bodyR - u(2), bodyR - u(2), bodyH, 48, 1, true);
  const linerMesh = mesh(liner, new THREE.MeshStandardMaterial({
    color: 0x0b0e0f, metalness: 0, roughness: 0.9, side: THREE.BackSide,
  }), body, [0, u(8) + bodyH / 2, 0], 'liner');
  linerMesh.castShadow = false;

  // The flat front cover runs from the counter to 328 mm, but it is NOT one
  // panel: the alcove is a pocket cut into it, so the cover is built as a
  // header above the opening, an apron below it, and a jamb each side. That
  // leaves a genuine recess rather than a dark rectangle painted on a slab.
  const alcoveW = frontHalf * 1.34;
  const alcoveTop = forkTop + u(6);
  const frontH = frontTop - u(8);
  const coverZ = frontZ - u(5);
  box([frontHalf * 2, frontTop - alcoveTop, u(10)],
    [0, (frontTop + alcoveTop) / 2, coverZ], mat.panel, body, 0.012, 'front-cover');
  box([frontHalf * 2, platterTop + u(6) - u(8), u(10)],
    [0, u(8) + (platterTop - u(2)) / 2, coverZ], mat.panel, body, 0.012);
  for (const side of [-1, 1]) {
    box([(frontHalf * 2 - alcoveW) / 2, alcoveTop - platterTop, u(10)],
      [side * (alcoveW + frontHalf * 2) / 4, (alcoveTop + platterTop) / 2, coverZ],
      mat.panel, body, 0.008);
  }
  // The back wall of the pocket, set well behind the cover face.
  box([alcoveW, alcoveTop - platterTop, u(6)],
    [0, (alcoveTop + platterTop) / 2, frontZ - u(44)], mat.cavity, body, 0.004, 'alcove');

  // Narrow vertical chamfer strips where the flat cover meets the curved
  // flanks, which read as a lighter band in the renders.
  // Stop the strips below the collar: run them the full cover height and their
  // rotated corners poke up through the polished band as two black bars.
  const stripH = collarBottom - u(10);
  for (const side of [-1, 1]) {
    const strip = box([u(10), stripH, u(14)],
      [side * frontHalf, u(8) + stripH / 2, frontZ - u(8)], mat.panel, body, 0.01);
    strip.rotation.y = -side * 0.55;
  }

  // Four small feet under the rear of the cylinder. The body stands on these
  // and the platter touches the counter separately - they are not connected.
  for (const [fx, fz] of [[-0.55, -0.5], [0.55, -0.5], [-0.42, 0.34], [0.42, 0.34]]) {
    disc(u(11), u(8), [fx, u(4), fz], mat.panel, body);
  }

  // Rear detail: the louvred grille, the I/O switch and the grind-degree lock
  // dial on the upper left flank. All confirmed present on the real grinder;
  // sizes are not published, so these are indicative.
  for (let i = 0; i < 7; i++) {
    const louvre = box([u(74), u(5), u(3)], [0, u(70) + i * u(13), -bodyR + u(2)],
      mat.cavity, body, 0.004);
    louvre.rotation.y = Math.PI;
  }
  const dial = cyl(u(13), u(15), u(12), [-bodyR + u(2), bodyTop - u(17), u(4)],
    mat.panel, body, 24, 'degree-lock');
  dial.rotation.z = Math.PI / 2;

  // ---------------------------------------------------------------------------
  // Top plate: dark disc, polished rim band, engraved 0-8 grind scale
  // ---------------------------------------------------------------------------
  const collarR = bodyR + u(2);   // overhangs the body slightly
  const collar = new THREE.Group();
  collar.name = 'collar';
  grinder.add(collar);

  // The bright ring in every photograph is this rim, not the top surface.
  disc(collarR, u(mm.collarBandHeight) - u(6),
    [0, collarBottom + (u(mm.collarBandHeight) - u(6)) / 2, 0], mat.rim, collar, 'rim');

  // The grind scale is engraved into the dark top surface, numbered 0 to 8 with
  // dense ticks between, on the front arc. Drawn into the plate's texture
  // rather than modelled, which is what an engraving at this scale reads as.
  const plateMap = texture((ctx, w, h) => {
    ctx.fillStyle = '#c4cdce';
    ctx.fillRect(0, 0, w, h);
    const cx = w / 2, cy = h / 2, r = w * 0.41;
    ctx.strokeStyle = '#3d4446';
    ctx.lineCap = 'round';
    const from = Math.PI * 0.62, to = Math.PI * 0.38;
    const steps = (GRINDER.shape.degreeScale.to - GRINDER.shape.degreeScale.from) * 10;
    for (let i = 0; i <= steps; i++) {
      const major = i % 10 === 0;
      const a = from + (to - from) * (i / steps);
      const len = major ? r * 0.11 : r * 0.05;
      ctx.lineWidth = major ? 2.4 : 1.1;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * r, cy - Math.sin(a) * r);
      ctx.lineTo(cx + Math.cos(a) * (r - len), cy - Math.sin(a) * (r - len));
      ctx.stroke();
    }
    ctx.fillStyle = '#2f3537';
    ctx.font = `600 ${Math.round(w * 0.036)}px Helvetica, sans-serif`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    for (let n = GRINDER.shape.degreeScale.from; n <= GRINDER.shape.degreeScale.to; n++) {
      const t = (n - GRINDER.shape.degreeScale.from)
        / (GRINDER.shape.degreeScale.to - GRINDER.shape.degreeScale.from);
      const a = from + (to - from) * t;
      const rr = r - r * 0.19;
      ctx.fillText(String(n), cx + Math.cos(a) * rr, cy - Math.sin(a) * rr);
    }
  }, 1024);
  const plate = disc(collarR, u(6), [0, collarTop - u(3), 0],
    new THREE.MeshStandardMaterial({ map: plateMap, metalness: 1, roughness: 0.14 }),
    collar, 'top-plate');
  plate.rotation.y = 0;

  // A black slider tab at each end of the scale arc.
  for (const side of [-1, 1]) {
    box([u(16), u(7), u(11)],
      [side * collarR * 0.66, collarTop - u(1), collarR * 0.56], mat.panel, collar, 0.006);
  }

  // The hopper socket: a recess in the plate centre with the bayonet keying
  // notch on the left, which is the side the manual and Prima both describe.
  const socketR = u(36);
  disc(socketR, u(7), [0, collarTop - u(6), 0], mat.cavity, collar);
  box([u(7), u(8), u(9)], [-socketR + u(2), collarTop - u(4), 0], mat.cavity, collar, 0.003);

  // ---------------------------------------------------------------------------
  // Display pod: two-step shoulder, protruding pod, bezel, inset glass
  // ---------------------------------------------------------------------------
  // How far the pod protrudes is NOT published and is not measurable from the
  // available orthographic views - both hide it. This is read off the official
  // three-quarter renders and is the one exterior figure here that is an
  // estimate rather than sourced. It is kept in one place so it can be
  // corrected in one place.
  const podOut = u(31);
  const podTop = frontTop - u(6);
  const podH = u(77);
  const podW = frontHalf * 1.86;
  const pod = new THREE.Group();
  pod.name = 'display';
  grinder.add(pod);

  // The shoulder steps outward from the cylinder in two stages.
  box([podW * 0.9, u(22), podOut * 0.55],
    [0, podTop + u(11), frontZ + podOut * 0.27], mat.panel, pod, 0.012);
  box([podW, podH, podOut],
    [0, podTop - podH / 2, frontZ + podOut / 2], mat.panel, pod, 0.014, 'pod');

  // Raised picture-frame bezel with the glass sunk inside it: pod proud of the
  // body, glass recessed within the pod, which is why it is two levels.
  const glassW = podW * 0.62, glassH = podH * 0.66;
  box([glassW + u(9), glassH + u(9), u(5)],
    [0, podTop - podH / 2, frontZ + podOut + u(2)], mat.panel, pod, 0.008);

  // The screen. Note the black panel is visibly larger than the active area,
  // so the 88.3 mm figure sizes the picture and not this rectangle.
  // Screen state first, then the canvas that draws it, so the draw function can
  // be re-run on demand. The layout follows the official renders: grind size at
  // the top with a burr icon, a large dose in the middle, temperature at the
  // bottom, two icons in a left column and three in a right one.
  const screen = { gap: '0.058', dose: '18.0', temp: '83 °F' };
  const screenCanvas = document.createElement('canvas');
  screenCanvas.width = 1024;
  screenCanvas.height = 560;
  function drawScreen() {
    const ctx = screenCanvas.getContext('2d');
    const w = screenCanvas.width, h = screenCanvas.height;
    ctx.fillStyle = '#05080a';
    ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = '#dfe8ea';
    ctx.textBaseline = 'middle';
    ctx.font = `500 ${Math.round(h * 0.085)}px Helvetica, sans-serif`;
    ctx.textAlign = 'left';
    ctx.fillText(`${screen.gap} mm`, w * 0.2, h * 0.17);
    ctx.textAlign = 'center';
    ctx.font = `300 ${Math.round(h * 0.4)}px Helvetica, sans-serif`;
    ctx.fillText(screen.dose, w * 0.5, h * 0.5);
    ctx.font = `400 ${Math.round(h * 0.11)}px Helvetica, sans-serif`;
    ctx.fillText('g', w * 0.68, h * 0.62);
    ctx.font = `400 ${Math.round(h * 0.075)}px Helvetica, sans-serif`;
    ctx.fillStyle = '#7d8a8d';
    ctx.fillText(screen.temp, w * 0.5, h * 0.87);
    ctx.strokeStyle = '#59666a';
    ctx.lineWidth = Math.max(1, h * 0.012);
    for (const [cx, rows] of [[w * 0.09, 2], [w * 0.91, 3]]) {
      for (let i = 0; i < rows; i++) {
        const cy = h * (0.5 + (i - (rows - 1) / 2) * 0.26);
        ctx.beginPath();
        ctx.arc(cx, cy, h * 0.055, 0, Math.PI * 2);
        ctx.stroke();
      }
    }
  }
  drawScreen();
  const screenMap = new THREE.CanvasTexture(screenCanvas);
  screenMap.colorSpace = THREE.SRGBColorSpace;
  mesh(new THREE.PlaneGeometry(glassW, glassH),
    new THREE.MeshBasicMaterial({ map: screenMap }), pod,
    [0, podTop - podH / 2, frontZ + podOut + u(5)], 'screen');
  mesh(new THREE.PlaneGeometry(glassW + u(2), glassH + u(2)), mat.glass, pod,
    [0, podTop - podH / 2, frontZ + podOut + u(4.6)]);

  // Three physical controls, no touchscreen: two small buttons stacked at the
  // left, and the larger push-and-turn Controller at the right with a knurled
  // collar behind its pale face. Each half-overlaps a bezel edge.
  const podMidY = podTop - podH / 2;
  for (const dy of [u(19), -u(19)]) {
    const seat = cyl(u(13), u(13), u(7),
      [-podW / 2 + u(3), podMidY + dy, frontZ + podOut - u(1)], mat.panel, pod, 24);
    seat.rotation.x = Math.PI / 2;
    const face = cyl(u(11), u(11), u(4),
      [-podW / 2 + u(3), podMidY + dy, frontZ + podOut + u(3)], mat.satin, pod, 24);
    face.rotation.x = Math.PI / 2;
  }
  const knurl = cyl(u(21), u(21), u(13),
    [podW / 2 - u(2), podMidY, frontZ + podOut + u(1)], mat.chrome, pod, 32, 'controller');
  knurl.rotation.x = Math.PI / 2;
  const knobBody = cyl(u(18), u(18), u(18),
    [podW / 2 - u(2), podMidY, frontZ + podOut + u(4)], mat.panel, pod, 32);
  knobBody.rotation.x = Math.PI / 2;
  const knobFace = cyl(u(15), u(15), u(4),
    [podW / 2 - u(2), podMidY, frontZ + podOut + u(13)], mat.satin, pod, 32);
  knobFace.rotation.x = Math.PI / 2;

  // ---------------------------------------------------------------------------
  // Alcove, spout and the stainless dispensing assembly
  // ---------------------------------------------------------------------------
  const spoutGroup = new THREE.Group();
  spoutGroup.name = 'spout';
  grinder.add(spoutGroup);
  // A black anti-static tongue hanging from the pod's underside, with a
  // polished strip along one edge, sliding in a vertical guide. Illuminated.
  const spoutH = u(52);
  const spout = box([u(40), spoutH, u(26)],
    [0, podTop - podH - spoutH / 2 + u(4), frontZ + u(6)], mat.steel, spoutGroup, 0.016);
  spout.rotation.x = -0.12;
  // The rounded lip at the bottom of the scoop.
  const lip = cyl(u(20), u(20), u(26),
    [0, podTop - podH - spoutH + u(9), frontZ + u(8)], mat.steel, spoutGroup, 28);
  lip.rotation.x = Math.PI / 2;
  const lamp = mesh(new THREE.PlaneGeometry(u(30), u(16)), mat.glow, spoutGroup,
    [0, podTop - podH - spoutH + u(9), frontZ + u(10)]);
  lamp.rotation.x = -Math.PI / 2;

  const fork = new THREE.Group();
  fork.name = 'fork';
  grinder.add(fork);
  // Three stacked polished-stainless elements that read as ONE assembly, not a
  // bare two-prong fork and not three floating plates. Fixed and
  // height-adjustable by two slotted screws, one each side.
  //
  // Everything hangs off a back plate inside the pocket so the parts stay
  // visually connected, which is how it looks on the machine.
  const forkZ = frontZ - u(34);
  box([alcoveW * 0.9, forkTop - platterTop - u(4), u(8)],
    [0, (forkTop + platterTop) / 2, forkZ], mat.steel, fork, 0.006, 'back-plate');

  // 1. the intake collar. Not a plain bar: it carries a pronounced semicircular
  // arch cut to clear the portafilter basket, which is the most recognisable
  // shape in the whole assembly. Built as two legs and a lintel so the arch is
  // a real opening rather than a dark stripe.
  const archR = alcoveW * 0.23;
  for (const side of [-1, 1]) {
    box([alcoveW * 0.44 - archR, u(15), u(40)],
      [side * (archR + (alcoveW * 0.44 - archR) / 2), forkTop - u(8), forkZ + u(22)],
      mat.steel, fork, 0.005, 'intake');
  }
  const arch = mesh(new THREE.TorusGeometry(archR, u(7), 10, 28, Math.PI),
    mat.steel, fork, [0, forkTop - u(15), forkZ + u(22)], 'intake');
  arch.rotation.x = Math.PI / 2;
  arch.rotation.z = Math.PI;
  box([alcoveW * 0.88, u(9), u(40)],
    [0, forkTop - u(2), forkZ + u(22)], mat.steel, fork, 0.004, 'intake');
  for (const side of [-1, 1]) {
    const shoulder = box([u(26), u(11), u(34)],
      [side * alcoveW * 0.4, forkTop - u(12), forkZ + u(20)], mat.steel, fork, 0.006);
    shoulder.rotation.z = side * 0.3;
  }

  // 2. the support: a cradle with two forward prongs, rounded tips
  const cradleY = forkTop - u(52);
  box([alcoveW * 0.72, u(30), u(34)],
    [0, cradleY, forkZ + u(19)], mat.steel, fork, 0.008, 'cradle');
  for (const side of [-1, 1]) {
    const prong = box([u(30), u(6), u(50)],
      [side * alcoveW * 0.33, cradleY - u(14), forkZ + u(48)], mat.steel, fork, 0.012, 'prong');
    prong.rotation.y = side * 0.22;
    prong.rotation.z = -side * 0.06;
  }
  // the two slotted adjustment screws, one each side, on the front face
  for (const side of [-1, 1]) {
    const screw = cyl(u(6), u(6), u(5),
      [side * alcoveW * 0.3, cradleY + u(4), forkZ + u(37)], mat.chrome, fork, 16);
    screw.rotation.x = Math.PI / 2;
    box([u(9), u(1.8), u(3)],
      [side * alcoveW * 0.3, cradleY + u(4), forkZ + u(40)], mat.cavity, fork, 0);
  }

  // 3. the sloping apron leading down to the tray
  const apron = box([alcoveW * 0.62, u(56), u(5)],
    [0, platterTop + u(22), forkZ + u(32)], mat.steel, fork, 0.004, 'apron');
  apron.rotation.x = -0.78;

  // ---------------------------------------------------------------------------
  // Base: the platter is the load-cell cover, with the D-shaped tray inset
  // ---------------------------------------------------------------------------
  const base = new THREE.Group();
  base.name = 'scale';
  grinder.add(base);
  // Not a drip tray: on the GbW this drum is the weighing scale cover, with the
  // load cell inside it under the portafilter support. The weighing platform is
  // the visible round drum.
  disc(platterR, u(mm.platformTop), [0, u(mm.platformTop) / 2, platterZ],
    mat.panel, base, 'platter');
  disc(platterR * 0.84, u(6), [0, platterTop - u(2), platterZ], mat.cavity, base);

  // The removable part: a shallow D-shaped dish in a recess in the platter's
  // top, flat at the rear where it abuts the body, curved at the front, held by
  // two magnets. No grate - a plain smooth dish.
  // The extrusion is rotated -90 degrees about X, which maps the shape's +Y to
  // world -Z, i.e. rearward. So the FLAT edge has to be built on +Y for it to
  // end up at the rear against the body - sweeping the arc the other way puts
  // the curve at the back and the flat at the front, which is inside out.
  const trayR = platterR * 0.78;
  const flatY = trayR * 0.42;
  const a = Math.asin(flatY / trayR);
  const dShape = new THREE.Shape();
  dShape.absarc(0, 0, trayR, Math.PI - a, Math.PI * 2 + a, false);
  dShape.closePath();
  const tray = mesh(new THREE.ExtrudeGeometry(dShape, {
    depth: u(9), bevelEnabled: true, bevelSize: u(1.5), bevelThickness: u(1.5),
    bevelSegments: 2, curveSegments: 28, steps: 1,
  }), mat.panel, base, [0, platterTop - u(4), platterZ], 'tray');
  tray.rotation.x = -Math.PI / 2;

  // ---------------------------------------------------------------------------
  // Hopper: the owner's 250 g short one, part 700995
  // ---------------------------------------------------------------------------
  const hopper = new THREE.Group();
  hopper.name = 'hopper';
  grinder.add(hopper);
  const hopH = u(hop.height);
  const hopTopR = u(hop.topDiameter) / 2;
  // The cone's base is wider than the bayonet neck it sits on: taper it all the
  // way down to the socket and it reads as a funnel rather than the gently
  // tapered cone in the owner's photograph. Only the short black neck below it
  // comes in to socket diameter.
  const hopBotR = hopTopR * 0.62;

  // Clear plastic, not smoked and not metal. A squat truncated cone - the same
  // family of shape as the 1200 g hopper but stubbier, and narrower than the
  // body, so it sits visibly inside the body diameter instead of reaching the
  // edge of the top plate the way the tall hopper does. That is what makes the
  // short-hopper silhouette a cone perched on a wide cylinder rather than a
  // continuous column.
  const cone = cyl(hopTopR, hopBotR, hopH - u(14),
    [0, collarTop + u(4) + (hopH - u(14)) / 2, 0], mat.hopper, hopper, 48, 'hopper-cone');
  cone.castShadow = false;

  // The black moulding: collar, mounting neck, and the plain flat lid with a
  // slightly overhanging rim. No logo clip - that belongs to the 1200 g lid,
  // which is why this grinder carries no visible branding at all.
  cyl(hopBotR + u(3), socketR + u(5), u(16), [0, collarTop + u(6), 0],
    mat.panel, hopper, 40, 'hopper-collar');
  disc(hopTopR + u(4), u(9), [0, collarTop + hopH - u(2), 0], mat.panel, hopper, 'lid');

  // The internal finger-guard arch, grey plastic, spanning the base inside.
  const guard = mesh(new THREE.TorusGeometry(hopBotR * 0.74, u(4), 8, 24, Math.PI),
    mat.grey, hopper, [0, collarTop + u(16), 0]);
  guard.rotation.y = Math.PI / 2;

  // The slide gate: a flat polished metal TAB projecting from the collar on one
  // side, the user-operated bean shut-off. Corrected from the owner's photos -
  // a documentary pass described a bent wire lever with a hooked end, and it is
  // a flat plate.
  box([u(46), u(5), u(16)],
    [hopBotR + u(18), collarTop + u(9), u(6)], mat.steel, hopper, 0.004, 'gate');

  // Beans, filling the cone part way. Positions are deterministic so the model
  // looks the same on every load rather than reshuffling.
  const beanGeom = new THREE.SphereGeometry(u(4.2), 8, 6);
  const beans = new THREE.Group();
  hopper.add(beans);
  for (let i = 0; i < 150; i++) {
    const t = random();
    const y = collarTop + u(14) + t * (hopH * 0.5);
    const r = (hopBotR + (hopTopR - hopBotR) * t) * 0.84 * Math.sqrt(random());
    const a = random() * Math.PI * 2;
    const bean = mesh(beanGeom, mat.bean, beans,
      [Math.cos(a) * r, y, Math.sin(a) * r]);
    bean.scale.set(1, 0.72, 0.84);
    bean.rotation.set(random() * 3, random() * 3, random() * 3);
    bean.castShadow = false;
  }

  // ---------------------------------------------------------------------------
  // Burr gap indicator: the one thing the model knows that a photograph cannot
  // ---------------------------------------------------------------------------
  // Scaled against the owner's own observed range rather than a published
  // adjustment range, because no published range was found. Note that
  // This reports the LOGGED value, and the owner's photograph confirms that is
  // also what the grinder's own screen shows: it read 0.058 mm at the same
  // moment the log held 0.058 and the advice said "Leave the grind at 0.058".
  // Mahlkönig's renders show 0.181 mm, 2.5x the top of the observed range, so
  // that was a placeholder rather than a different quantity.
  const burrs = new THREE.Group();
  burrs.name = 'burrs';
  burrs.visible = false;
  grinder.add(burrs);
  const burrR = u(mm.burrDiameter) / 2;
  const burrY = collarBottom - u(58);
  const upper = cyl(burrR, burrR * 0.92, u(16), [0, burrY + u(10), 0], mat.steel, burrs, 40, 'burr-upper');
  const lower = cyl(burrR * 0.92, burrR, u(16), [0, burrY - u(10), 0], mat.steel, burrs, 40, 'burr-lower');
  const gapRing = mesh(new THREE.TorusGeometry(burrR * 0.99, u(1.6), 6, 40),
    mat.glow, burrs, [0, burrY, 0]);
  gapRing.rotation.x = Math.PI / 2;

  // ---------------------------------------------------------------------------
  // Interaction
  // ---------------------------------------------------------------------------
  const COMPONENTS = {
    hopper: {
      title: 'Short hopper, 250 g',
      body: 'Mahlkönig part 700995, clear plastic, roughly 152 mm across and '
        + '114 mm tall. It drops the grinder from the catalogue’s 619 mm to about '
        + '480 mm, and because it is narrower than the body it sits inside the top '
        + 'plate rather than reaching its edge. The flat metal tab at its base is '
        + 'the bean shut-off; the keying nose trips an interlock, so the grinder '
        + 'will not run with the hopper unlocked.',
    },
    collar: {
      title: 'Top plate and grind scale',
      body: 'Polished aluminium throughout, top face and rim alike, with the '
        + 'grinding degree engraved 0 to 8 directly into the bright surface and a '
        + 'red index triangle beside it. The rim carries no badge — a crown '
        + 'plaque there would mean an E65W GbS rather than an E65S GbW.',
    },
    display: {
      title: 'Display and controls',
      body: 'An 88.3 mm colour screen in a pod that stands proud of the front '
        + 'cover, with the glass sunk into a raised bezel. Three physical '
        + 'controls and no touchscreen: two buttons at the left, the upper one '
        + 'doubling as manual start, and the push-and-turn Controller at the right.',
    },
    fork: {
      title: 'Portafilter support',
      body: 'Polished stainless throughout: an intake collar with a '
        + 'semicircular arch cut to clear the basket, two swept prongs on a '
        + 'cradle, and a sloping apron to the tray. Height is set once with the '
        + 'two slotted screws and left. There is no switch or lever here — '
        + 'grinding starts electronically when the load cell detects the '
        + 'portafilter, and it can learn up to six of them.',
    },
    scale: {
      title: 'Weighing platform',
      body: 'This raised drum is not a drip tray: it is the load-cell cover '
        + '(part 703300), with the cell inside it under the portafilter support. '
        + 'It is why every dose in the grind log is a measured weight rather than '
        + 'a time. The D-shaped dish on top is the removable collecting tray, '
        + 'held by two magnets.',
    },
    burrs: {
      title: '65 mm flat burrs',
      body: 'Special steel, 65 mm. The gap between them is what the dial-in '
        + 'advice adjusts, and the grind log records it in millimetres for every '
        + 'dose — something stock firmware does not do.',
    },
  };

  const raycaster = new THREE.Raycaster();
  const pointer = new THREE.Vector2();
  let selected = null;

  function pick(event) {
    const rect = renderer.domElement.getBoundingClientRect();
    pointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
    pointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;
    raycaster.setFromCamera(pointer, camera);
    const hits = raycaster.intersectObjects(grinder.children, true);
    for (const hit of hits) {
      let node = hit.object;
      while (node && node !== grinder) {
        if (COMPONENTS[node.name]) return node.name;
        node = node.parent;
      }
    }
    return null;
  }
  renderer.domElement.addEventListener('pointerdown', (event) => {
    const name = pick(event);
    if (name) select(name);
  });
  function select(name) {
    selected = name;
    onSelect(name, COMPONENTS[name]);
  }

  let running = true;
  const clock = new THREE.Clock();
  function frame() {
    if (!running) return;
    requestAnimationFrame(frame);
    const t = clock.getElapsedTime();
    if (burrs.visible && !reduced.matches) {
      upper.rotation.y = t * 1.6;
      lower.rotation.y = -t * 1.1;
    }
    controls.update();
    renderer.render(scene, camera);
  }

  function resize() {
    const width = viewport.clientWidth || 1;
    const height = viewport.clientHeight || 1;
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
  }
  // Frame from the model's real bounds rather than hand-tuned numbers. A
  // hand-picked camera distance was cropping the hopper, and it would break
  // again the moment a dimension or the hopper changed - the whole point of
  // driving the geometry from grinder-setup.mjs is that it can change.
  const bounds = new THREE.Box3().setFromObject(grinder);
  const centre = bounds.getCenter(new THREE.Vector3());
  const span = bounds.getSize(new THREE.Vector3());
  const fitTarget = new THREE.Vector3(0, centre.y, centre.z * 0.5);
  function fit(direction, margin = 1.14) {
    const vFov = (camera.fov * Math.PI) / 180;
    const aspect = Math.max(0.35, camera.aspect || 1);
    const need = Math.max(
      span.y / 2 / Math.tan(vFov / 2),
      Math.max(span.x, span.z) / 2 / (Math.tan(vFov / 2) * aspect));
    const away = direction.clone().normalize().multiplyScalar(need * margin);
    return fitTarget.clone().add(away);
  }
  const homeDir = new THREE.Vector3(-0.44, 0.3, 1);
  controls.target.copy(fitTarget);
  controls.minDistance = span.y * 0.8;
  controls.maxDistance = span.y * 3.4;

  // Resize only updates the projection. Re-fitting here would undo the user's
  // zoom every time the panel changed width, which is worse than a slightly
  // loose fit at an unusual aspect.
  const observer = new ResizeObserver(resize);
  observer.observe(viewport);
  resize();
  camera.position.copy(fit(homeDir));
  home.copy(camera.position);
  controls.target.copy(fitTarget);
  controls.update();
  frame();

  return {
    components: COMPONENTS,
    select,
    get selected() { return selected; },

    // Show the grinder at a setting the owner actually used. The gap is drawn
    // exaggerated - 0.058 mm at true scale is invisible - but the number shown
    // is the real one, and the exaggeration is stated in the UI rather than
    // left for someone to mistake for the geometry.
    setGrind(gapMm, doseG) {
      if (Number.isFinite(gapMm)) {
        screen.gap = gapMm.toFixed(3);
        const { min, max } = GRINDER.observedGapMm;
        const t = Math.min(1, Math.max(0, (gapMm - min) / (max - min)));
        const spread = u(4) + t * u(16);
        upper.position.y = burrY + u(10) + spread / 2;
        lower.position.y = burrY - u(10) - spread / 2;
        gapRing.scale.setScalar(1 + t * 0.04);
      }
      if (Number.isFinite(doseG)) screen.dose = doseG.toFixed(1);
      drawScreen();
      screenMap.needsUpdate = true;
    },

    showBurrs(on) {
      burrs.visible = !!on;
      hopper.visible = !on;
      collar.visible = !on;
    },

    camera(view) {
      const dir = {
        home: homeDir,
        front: new THREE.Vector3(0, 0.04, 1),
        top: new THREE.Vector3(0.02, 1, 0.14),
      }[view] || homeDir;
      camera.position.copy(fit(dir));
      controls.target.copy(fitTarget);
      controls.update();
    },
    set autoRotate(on) { controls.autoRotate = !!on && !reduced.matches; },
    get autoRotate() { return controls.autoRotate; },
    set interactive(on) { controls.enabled = !!on; },

    dispose() {
      running = false;
      observer.disconnect();
      controls.dispose();
      renderer.dispose();
      environment.dispose();
      renderer.domElement.remove();
    },
  };
}
