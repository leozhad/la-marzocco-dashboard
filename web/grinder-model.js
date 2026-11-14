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
//
// THE INTERNALS ARE ILLUSTRATIVE, and this needs saying as plainly as the
// exterior claims. Which parts exist, what Mahlkönig calls them and the order
// they stack in all come from the spare-parts list's exploded diagrams; not one
// internal HEIGHT is published anywhere in the four documents, because an
// exploded diagram deliberately destroys spacing and no sectioned view exists.
// Every internal position is an estimate chosen to keep the documented stacking
// order inside the published exterior envelope. That is the same standard the
// machine model states in its README - "Internal placement and analog gauge
// needles are illustrative" - and the grinder says so on screen too, in the
// cutaway hint and in the component text. Do not promote these to facts.
export function createGrinder(viewport, onSelect = () => {}) {
  const mm = GRINDER.mm;
  const hop = GRINDER.hopper.mm;
  const ix = GRINDER.internals.mm;
  const mobile = matchMedia('(max-width:700px)');
  const reduced = matchMedia('(prefers-reduced-motion:reduce)');

  // How full the owner wants the hopper to look. Not a measurement: a 250 g
  // hopper three-quarters full is the state the owner keeps it in, and the
  // previous scattered cloud of beans read as suspended rather than settled.
  // The bed's top surface sits at this fraction of the clear cone's height.
  const BEAN_FILL = 0.75;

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
    // White, and ONLY the curved side/rear shell. DoubleSide because the
    // cutaway stands inside it: the rear arc is the backdrop everything else is
    // read against, and a single-sided cylinder viewed from within is
    // back-face culled down to a one-pixel silhouette line.
    shell: new THREE.MeshStandardMaterial({
      color: 0xe9ecec, metalness: 0.08, roughness: 0.72,
      roughnessMap: grainMap, side: THREE.DoubleSide,
    }),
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
    // White on purpose. The bean bed is a single InstancedMesh and each bean's
    // own roast tone arrives as an instance colour, which MULTIPLIES this one -
    // leave a brown here and every bean comes out brown squared.
    bean: standard(0xffffff, 0, 0.58),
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
  // A flat ring, whole or sectioned. Built as an extruded shape rather than a
  // cylinder, so the throat through the middle is a real opening and the
  // cutaway can see down it. The extrusion runs along +Z and is rotated onto
  // +Y, which is the same mapping the drip tray uses: the shape's +Y becomes
  // world -Z.
  //
  // `half` gives the REAR half only, which is what the cutaway needs of every
  // horizontal ring above the burrs. Work the mapping through before changing
  // it: a shape point at angle phi lands at world (cos phi, -sin phi) in x,z,
  // and cylinder theta is atan2(x, z), so shape phi of 0 to PI comes out as
  // theta PI/2 through PI to 3*PI/2 - the z-negative half, away from the
  // camera. Sweeping the shape the other way sections the near side instead,
  // which leaves a lid over the burrs and hides the thing being sectioned for.
  function annulus(outer, inner, height, position, material, parent, name = '', half = false) {
    const shape = new THREE.Shape();
    if (half) {
      shape.absarc(0, 0, outer, 0, Math.PI, false);
      shape.absarc(0, 0, inner, Math.PI, 0, true);
      shape.closePath();
    } else {
      shape.absarc(0, 0, outer, 0, Math.PI * 2, false);
      const hole = new THREE.Path();
      hole.absarc(0, 0, inner, 0, Math.PI * 2, true);
      shape.holes.push(hole);
    }
    const geometry = new THREE.ExtrudeGeometry(shape,
      { depth: height, bevelEnabled: false, curveSegments: 40, steps: 1 });
    geometry.rotateX(-Math.PI / 2);
    geometry.translate(0, height / 2, 0);
    return mesh(geometry, material, parent, position, name);
  }
  function tube(points, radius, material, parent, name = '') {
    const curve = new THREE.CatmullRomCurve3(points.map(p => new THREE.Vector3(...p)));
    return mesh(new THREE.TubeGeometry(curve, 26, radius, 12, false),
      material, parent, [0, 0, 0], name);
  }

  // The assembled / cutaway / exploded registry, the same idea as the machine
  // model's panel(): each entry remembers where a part lives when the grinder is
  // whole, where it slides to when exploded, and whether it comes away in the
  // cutaway. Nothing is created or destroyed on a mode change, so switching
  // modes and back cannot duplicate or orphan geometry.
  //
  //   hideInside  removed in cutaway only - the panels you take off a machine
  //   hideOpen    removed in cutaway AND exploded - the two interior liners,
  //               which are rendering cheats rather than parts and would read
  //               as floating shells if they were ever shown on their own
  const movers = [];
  function mover(object, { offset = [0, 0, 0], hideInside = false, hideOpen = false } = {}) {
    const base = object.position.clone();
    movers.push({
      object, hideInside, hideOpen, base,
      // Both resting places worked out once, not rebuilt every frame.
      apart: base.clone().add(new THREE.Vector3(...offset)),
    });
    return object;
  }

  // ---------------------------------------------------------------------------
  // Body: the cylinder, the white shell, and the flat black front cover
  // ---------------------------------------------------------------------------
  const bodyTop = collarBottom;
  const bodyH = bodyTop - u(8);  // sits just clear of the counter on its feet
  const body = new THREE.Group();
  body.name = 'body';
  grinder.add(body);

  // The curved shell is the only part that is white. Drawn as open-ended
  // cylinder arcs through the rear only, so the front chord can be the black
  // cover without the white showing through behind it.
  // Three.js measures cylinder theta from +Z, so the opening for the front
  // cover is centred on theta = 0 and nothing is added to it. Getting this
  // wrong puts the white shell around the front and the black spine on the
  // flank, which is the opposite of the real machine.
  //
  // THREE arcs rather than one, because the cutaway has to take the front of
  // the shell away and leave the back standing as a backdrop - a single arc
  // could only be all there or all gone. The split points follow from the same
  // theta convention: halfGap to PI/2 is the front-right quadrant, PI/2 through
  // PI to 3*PI/2 is the whole rear half, and 3*PI/2 to 2*PI - halfGap is the
  // front-left. The parts list bears the split out, incidentally: the side
  // housing is its own part number (703274 black, 703275 white) separate from
  // the front panel, so a seam down each flank is where the real machine
  // divides too.
  const halfGap = Math.asin(frontHalf / bodyR);
  const quadrant = Math.PI / 2 - halfGap;
  const shellY = u(8) + bodyH / 2;
  const shellArc = (from, length, name, offset) => mover(
    mesh(new THREE.CylinderGeometry(bodyR, bodyR, bodyH, 56, 1, true, from, length),
      mat.shell, body, [0, shellY, 0], name),
    { offset, hideInside: name !== 'shell-rear' });
  shellArc(halfGap, quadrant, 'shell-front-right', [1.25, 0.1, 0.2]);
  shellArc(Math.PI / 2, Math.PI, 'shell-rear', [0, 0, -1.05]);
  shellArc(Math.PI * 1.5, quadrant, 'shell-front-left', [-1.25, 0.1, 0.2]);

  // Cap the cylinder top and bottom so the open ends do not show. The top cap
  // is what you would look straight through to reach the burr chamber, so it
  // comes away with the lid in both open modes.
  mover(disc(bodyR, u(3), [0, bodyTop - u(1.5), 0], mat.cavity, body, 'body-cap'),
    { hideOpen: true });
  disc(bodyR, u(3), [0, u(9.5), 0], mat.panel, body);

  // The shell is an open-ended single-sided surface, so without a liner the
  // far wall is back-face culled and the rear louvres show THROUGH the body as
  // a row of dashes on the white flank. A dark inner cylinder closes it. It is
  // a cheat, not a part, so it leaves in both open modes - left in place it
  // would be exactly the thing standing between the camera and the internals.
  const liner = new THREE.CylinderGeometry(bodyR - u(2), bodyR - u(2), bodyH, 48, 1, true);
  const linerMesh = mover(mesh(liner, new THREE.MeshStandardMaterial({
    color: 0x0b0e0f, metalness: 0, roughness: 0.9, side: THREE.BackSide,
  }), body, [0, shellY, 0], 'liner'), { hideOpen: true });
  linerMesh.castShadow = false;

  // The flat front cover runs from the counter to 328 mm, but it is NOT one
  // panel: the alcove is a pocket cut into it, so the cover is built as a
  // header above the opening, an apron below it, and a jamb each side. That
  // leaves a genuine recess rather than a dark rectangle painted on a slab.
  //
  // The whole cover, pocket walls and chamfer strips go in one group so the
  // cutaway and the exploded view move or remove them as the single part the
  // parts list calls them (703213, "housing front panel").
  const alcoveW = frontHalf * 1.34;
  const alcoveTop = forkTop + u(6);
  const coverZ = frontZ - u(5);
  const cover = new THREE.Group();
  cover.name = 'front-cover';
  body.add(cover);
  // Out to the left and forward rather than straight at the camera: the cover
  // is the full height of the body, so a purely forward offset puts a black
  // slab between the viewer and every internal part at once.
  mover(cover, { offset: [-1.5, -0.32, 0.6], hideInside: true });
  box([frontHalf * 2, frontTop - alcoveTop, u(10)],
    [0, (frontTop + alcoveTop) / 2, coverZ], mat.panel, cover, 0.012, 'front-cover');
  box([frontHalf * 2, platterTop + u(6) - u(8), u(10)],
    [0, u(8) + (platterTop - u(2)) / 2, coverZ], mat.panel, cover, 0.012);
  for (const side of [-1, 1]) {
    box([(frontHalf * 2 - alcoveW) / 2, alcoveTop - platterTop, u(10)],
      [side * (alcoveW + frontHalf * 2) / 4, (alcoveTop + platterTop) / 2, coverZ],
      mat.panel, cover, 0.008);
  }
  // The back wall of the pocket, set well behind the cover face.
  box([alcoveW, alcoveTop - platterTop, u(6)],
    [0, (alcoveTop + platterTop) / 2, frontZ - u(44)], mat.cavity, cover, 0.004, 'alcove');

  // Narrow vertical chamfer strips where the flat cover meets the curved
  // flanks, which read as a lighter band in the renders.
  // Stop the strips below the collar: run them the full cover height and their
  // rotated corners poke up through the polished band as two black bars.
  const stripH = collarBottom - u(10);
  for (const side of [-1, 1]) {
    const strip = box([u(10), stripH, u(14)],
      [side * frontHalf, u(8) + stripH / 2, frontZ - u(8)], mat.panel, cover, 0.01);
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
  // Named for the DDD, not for itself: the lock dial is the user-facing end of
  // the grind-size adjustment, so a click on it should say what it adjusts.
  const dial = cyl(u(13), u(15), u(12), [-bodyR + u(2), bodyTop - u(17), u(4)],
    mat.panel, body, 24, 'ddd');
  dial.rotation.z = Math.PI / 2;

  // ---------------------------------------------------------------------------
  // Top plate: dark disc, polished rim band, engraved 0-8 grind scale
  // ---------------------------------------------------------------------------
  const collarR = bodyR + u(2);   // overhangs the body slightly
  const collar = new THREE.Group();
  collar.name = 'collar';
  grinder.add(collar);
  // The top plate is the "grinder lid" the manual has a technician unlock and
  // lift off to reach the burrs, so the cutaway removes it rather than
  // sectioning it. Sectioning would cut the engraved 0-8 scale in half, which
  // is the one thing on the plate worth looking at.
  mover(collar, { offset: [0, 0.74, 0], hideInside: true });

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
  mover(pod, { offset: [0.95, 0.45, 0.95], hideInside: true });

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
  mover(spoutGroup, { offset: [0, -0.22, 0.78] });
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
  // Stays in the cutaway. It is the part the load cell weighs, so taking it
  // away would remove the top of the one chain the cutaway exists to show.
  mover(fork, { offset: [0, 0, 0.92] });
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
  // The whole drum comes away in the cutaway rather than being sectioned: it is
  // the load cell's COVER (703300), and the cell and its bracket sit inside it,
  // so a sectioned drum would still be the thing in front of them.
  const platter = new THREE.Group();
  base.add(platter);
  mover(platter, { offset: [0, 0, 0.9], hideInside: true });
  disc(platterR, u(mm.platformTop), [0, u(mm.platformTop) / 2, platterZ],
    mat.panel, platter, 'platter');
  disc(platterR * 0.84, u(6), [0, platterTop - u(2), platterZ], mat.cavity, platter);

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
  // Two magnets hold it, so lifting it straight up is exactly how it comes out.
  mover(tray, { offset: [0, 0.5, 1.25], hideInside: true });

  // ---------------------------------------------------------------------------
  // Hopper: the owner's 250 g short one, part 700995
  // ---------------------------------------------------------------------------
  const hopper = new THREE.Group();
  hopper.name = 'hopper';
  grinder.add(hopper);
  // Comes off in the cutaway with the lid it bayonets onto, which is also the
  // only order it can come off in on the real grinder.
  mover(hopper, { offset: [0, 1.15, 0], hideInside: true });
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
  const coneH = hopH - u(14);
  const coneBase = collarTop + u(4);
  const cone = cyl(hopTopR, hopBotR, coneH,
    [0, coneBase + coneH / 2, 0], mat.hopper, hopper, 48, 'hopper-cone');
  cone.castShadow = false;
  // The clear wall's inner radius at a given height. Everything about the bean
  // bed depends on this: the cone is truncated, so a bed of constant radius
  // leaves a wedge of empty plastic down one side at every level but one.
  const coneRadiusAt = (y) =>
    hopBotR + (hopTopR - hopBotR) * ((y - coneBase) / coneH);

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

  // THE BEAN BED. A hopper three-quarters full, as the owner keeps it.
  //
  // What was wrong before: 150 spheres were scattered through a vertical range
  // with a sqrt(random()) radial spread, which is the standard recipe for an
  // evenly dense DISC of points - and stacked up a cone, an evenly dense cloud
  // is exactly what it looked like. Beans suspended in mid-air, with daylight
  // between them and gaps against the clear wall. Coffee does not do that.
  // Loose beans settle: they pack, they fill the vessel's cross-section at
  // every level they reach, they stop at one surface, and there is nothing
  // above that surface at all.
  //
  // So the bed is built, not sampled. Concentric rings at a fixed spacing, each
  // ring a column of layers, every column topping out exactly on one settled
  // surface and running down until the cone's taper squeezes it out. The radius
  // available is recomputed at every layer from coneRadiusAt, which is what
  // keeps the bed tight against the glass all the way down instead of leaving
  // the wedge a constant-radius bed would. Jitter is small and deliberate: it
  // breaks the grid up without opening holes.
  //
  // One InstancedMesh for roughly fifteen hundred beans, so this is one draw
  // call, and no bean casts a shadow - they are inside a translucent cone where
  // a shadow map buys nothing and costs a second pass over every instance.
  //
  // Deterministic, like the previous version: every number comes from the
  // seeded generator above, so the bed is identical on every load. Reordering
  // the random() calls above this point will reshuffle it, which is harmless
  // but will change the screenshots.
  const beanLong = u(4.6);                 // half the long axis, about 9 mm end to end
  const beanGeom = new THREE.SphereGeometry(beanLong, 7, 5);
  const beanScale = new THREE.Vector3(1, 0.62, 0.78);
  const ringStep = u(8.4);                 // in-plane spacing, a shade under one bean
  const layerStep = u(5.6);                // vertical spacing, so layers interlock
  const wallGap = u(5.2);                  // keeps a bean's corner inside the plastic
  const bedFloor = coneBase + u(1);
  const bedTop = coneBase + coneH * BEAN_FILL;
  const bedTopR = coneRadiusAt(bedTop) - wallGap;
  // Very slightly dished, the way a poured bed sits once it has been drawn down
  // from the middle. Seven millimetres across 130, so it reads as almost flat.
  const dish = u(7);
  const surfaceAt = (r) => bedTop - dish * (1 - (r / bedTopR) ** 2);

  const placements = [];
  for (let r = 0; r <= bedTopR + 1e-9; r += ringStep) {
    const perRing = Math.max(1, Math.round((Math.PI * 2 * r) / ringStep));
    for (let y = surfaceAt(r); y >= bedFloor; y -= layerStep) {
      // Once the taper has closed in past this ring it stays closed, every
      // layer below being narrower still, so stop rather than skip.
      if (coneRadiusAt(y) - wallGap < r) break;
      const phase = random() * Math.PI * 2;
      for (let k = 0; k < perRing; k++) {
        // Jitter wide enough to break the rings and layers up - left tighter,
        // the bed read as a stack of neat hoops - but not so wide that it opens
        // holes a bean's width across against the glass.
        const angle = phase + (k / perRing) * Math.PI * 2 + (random() - 0.5) * 0.3;
        const radius = r + (random() - 0.5) * u(3.4);
        placements.push({
          x: Math.cos(angle) * radius,
          y: y + (random() - 0.5) * u(2.8),
          z: Math.sin(angle) * radius,
          // Lying down, not tumbling: a strong random spin about the vertical
          // and only a slight tilt, which is how a settled bean rests.
          spin: random() * Math.PI * 2,
          tiltX: (random() - 0.5) * 0.7,
          tiltZ: (random() - 0.5) * 0.7,
          tone: Math.floor(random() * 5),
        });
      }
    }
  }

  const beans = new THREE.InstancedMesh(beanGeom, mat.bean, placements.length);
  beans.name = 'bean-bed';
  beans.castShadow = false;
  beans.receiveShadow = false;
  hopper.add(beans);
  // A medium-dark espresso roast is not one colour. These multiply mat.bean.
  const beanTones = [0x4a2a1a, 0x5a3320, 0x3b2112, 0x63402b, 0x452618]
    .map(hex => new THREE.Color(hex));
  const beanPose = new THREE.Matrix4();
  const beanEuler = new THREE.Euler();
  const beanQuaternion = new THREE.Quaternion();
  const beanOffset = new THREE.Vector3();
  placements.forEach((bean, index) => {
    beanEuler.set(bean.tiltX, bean.spin, bean.tiltZ);
    beanQuaternion.setFromEuler(beanEuler);
    beanOffset.set(bean.x, bean.y, bean.z);
    beanPose.compose(beanOffset, beanQuaternion, beanScale);
    beans.setMatrixAt(index, beanPose);
    beans.setColorAt(index, beanTones[bean.tone]);
  });
  beans.instanceMatrix.needsUpdate = true;
  if (beans.instanceColor) beans.instanceColor.needsUpdate = true;
  beans.computeBoundingSphere();

  // ---------------------------------------------------------------------------
  // The internals, for the cutaway and the exploded view
  // ---------------------------------------------------------------------------
  // READ THE HEADER OF THIS FILE AND THE internals BLOCK IN grinder-setup.mjs
  // BEFORE ADJUSTING ANY HEIGHT HERE. The parts are real, Mahlkönig's names and
  // numbers are real, and the ORDER they stack in is taken from the exploded
  // diagrams. The heights are not published anywhere and are estimates.
  //
  // What the stack is, top to bottom, from the parts list's own column:
  //   the grinder lid, which is the top plate with the 0-8 scale on it
  //   the intermediate plate
  //   the fixed burr in its flange - the UPPER burr, and the one the DDD moves
  //   the rotary burr on the motor shaft - the LOWER one
  //   the grind-size transmission, a toothed ring the plate turns
  //   the grinding chamber, with the flapper and the chute out to the spout
  //   the motor drive unit, on anti-vibration buffers
  // and separately, in the base, the load cell under the portafilter bracket,
  // with the GbW power board and the fan beside it.
  const internals = new THREE.Group();
  internals.name = 'internals';
  grinder.add(internals);
  const pcb = standard(0x18563f, 0.12, 0.58);

  // --- the burr pair and the DDD adjustment -----------------------------------
  // Scaled against the owner's own observed range rather than a published
  // adjustment range, because no published range was found. Note that
  // This reports the LOGGED value, and the owner's photograph confirms that is
  // also what the grinder's own screen shows: it read 0.058 mm at the same
  // moment the log held 0.058 and the advice said "Leave the grind at 0.058".
  // Mahlkönig's renders show 0.181 mm, 2.5x the top of the observed range, so
  // that was a placeholder rather than a different quantity.
  const burrs = new THREE.Group();
  burrs.name = 'burrs';
  internals.add(burrs);
  mover(burrs, { offset: [0, 0.3, 0] });
  const burrR = u(mm.burrDiameter) / 2;       // 65 mm, the one published internal figure
  const upperY = u(ix.fixedBurr);
  const lowerY = u(ix.rotaryBurr);
  const burrY = (upperY + lowerY) / 2;        // the gap, which is what gets scaled
  // Flat burrs, so the cutting faces are annular and face each other. Drawn as
  // shallow truncated cones with the narrow end at the gap, which is how a
  // flat-burr pair reads at this size.
  const upper = cyl(burrR, burrR * 0.9, u(13), [0, upperY, 0], mat.steel, burrs, 40, 'burr-upper');
  const lower = cyl(burrR * 0.9, burrR, u(13), [0, lowerY, 0], mat.steel, burrs, 40, 'burr-lower');
  // The fixed burr's flange around it, and the intermediate plate above. Both
  // are rings rather than discs, because the beans fall through the middle. The
  // flange travels with the fixed burr - that IS the DDD adjustment - so
  // setGrind moves the two together.
  //
  // Both are SECTIONED to their rear halves. Left whole they are horizontal
  // discs 124 and 62 mm across sitting directly over the burrs, and the
  // camera's home position looks down from above: whole, they are simply a lid
  // over the one thing the cutaway exists to show.
  const flange = annulus(burrR * 1.22, burrR, u(18),
    [0, upperY + u(2), 0], mat.grey, burrs, 'burr-upper', true);
  annulus(u(62), u(40), u(7), [0, u(ix.intermediatePlate), 0], mat.satin, burrs, 'burr-upper', true);
  const gapRing = mesh(new THREE.TorusGeometry(burrR * 0.99, u(1.6), 6, 40),
    mat.glow, burrs, [0, burrY, 0]);
  gapRing.rotation.x = Math.PI / 2;

  // The grind-size transmission: the toothed ring the top plate turns to drive
  // the fixed burr up and down. Teeth are indicative; the tooth count is not
  // published and nothing depends on it.
  const ddd = new THREE.Group();
  ddd.name = 'ddd';
  internals.add(ddd);
  mover(ddd, { offset: [0, 0.55, 0] });
  const ringY = u(ix.transmissionRing);
  annulus(u(76), u(64), u(11), [0, ringY, 0], mat.grey, ddd, 'ddd', true);
  // Teeth over the same rear half as the ring they belong to. Indicative: the
  // tooth count is not published and nothing depends on it.
  for (let i = 0; i <= 12; i++) {
    const angle = Math.PI / 2 + (i / 12) * Math.PI;
    const tooth = box([u(7), u(9), u(9)],
      [Math.sin(angle) * u(78), ringY, Math.cos(angle) * u(78)], mat.grey, ddd, 0.002, 'ddd');
    tooth.rotation.y = angle;
  }
  // The DDD board, which is what turns that mechanical setting into the figure
  // on the screen, and the interlock switch the hopper's keying nose trips.
  const dddBoard = box([u(42), u(30), u(4)], [u(80), u(ix.dddBoard), u(6)], pcb, ddd, 0.004, 'ddd');
  dddBoard.rotation.y = Math.PI / 2;
  box([u(16), u(14), u(20)], [-u(70), u(ix.interlockSwitch), u(20)], mat.cavity, ddd, 0.003, 'ddd');

  // --- the grinding chamber, the chutes and the spout path --------------------
  const chute = new THREE.Group();
  chute.name = 'chute';
  internals.add(chute);
  mover(chute, { offset: [0, 0, 0.42] });
  const chamberR = u(ix.chamberDiameter) / 2;
  const chamberTop = u(ix.transmissionRing) + u(4);
  const chamberH = chamberTop - u(ix.chamberBottom);
  // SECTIONED ON PURPOSE: the chamber is its rear half only, so it stands as a
  // backdrop behind the burrs rather than in front of them. A closed cylinder
  // here would hide the very thing the cutaway exists to show, which is the
  // same reason a service drawing sections it. Theta runs from +Z, so starting
  // at PI/2 and sweeping PI covers the z-negative half - the far side from the
  // camera's home position. Starting at 0 instead would wall off the front.
  const chamberWall = mesh(new THREE.CylinderGeometry(
    chamberR, chamberR, chamberH, 44, 1, true, Math.PI / 2, Math.PI),
    new THREE.MeshStandardMaterial({
      color: 0x6c7476, metalness: 0.1, roughness: 0.6, side: THREE.DoubleSide,
    }), chute, [0, u(ix.chamberBottom) + chamberH / 2, 0], 'chute');
  chamberWall.castShadow = false;
  // The chamber floor, sectioned to its rear half like the wall above it, so
  // the chute mouth and the motor shaft are visible passing through it rather
  // than disappearing under a full disc.
  annulus(chamberR, u(11), u(6),
    [0, u(ix.chamberBottom) + u(3), 0], mat.grey, chute, 'chute', true);

  // The bean chute: the hopper socket's throat down into the burr inlet. Short,
  // because the burr chamber sits directly under the lid the hopper mounts on.
  cyl(socketR, u(30), u(ix.beanChuteTop) - u(ix.intermediatePlate),
    [0, (u(ix.beanChuteTop) + u(ix.intermediatePlate)) / 2, 0], mat.cavity, chute, 32, 'chute');

  // The grounds chute, out of the chamber and forward to the spout throat.
  //
  // KEEP THESE POINTS MONOTONE in both y and z. A Catmull-Rom spline through
  // control points that double back - up then down, or forward then back -
  // overshoots hard between them, and the tube swept along it came out as a
  // fat vertical blob sitting directly over the burrs: it hid the entire
  // grinding mechanism in every cutaway view. Each point must be lower and
  // further forward than the one before it.
  tube([[0, u(ix.chamberBottom) + u(18), u(5)],
        [0, u(ix.chamberBottom) + u(8), u(30)],
        [0, u(ix.chuteOutlet) + u(14), u(50)],
        [0, u(ix.chuteOutlet), frontZ]],
    u(13), mat.cavity, chute, 'chute');
  // The silicone-and-metal flapper, at the mouth where the grounds leave.
  const flapper = box([u(28), u(24), u(4)],
    [0, u(ix.chuteOutlet) + u(16), u(56)], mat.panel, chute, 0.004, 'chute');
  flapper.rotation.x = 0.55;

  // --- the motor -------------------------------------------------------------
  const motor = new THREE.Group();
  motor.name = 'motor';
  internals.add(motor);
  mover(motor, { offset: [0, -0.02, 0] });
  const motorR = u(ix.motorDiameter) / 2;
  const motorH = u(ix.motorTop) - u(ix.motorBottom);
  const motorY = (u(ix.motorTop) + u(ix.motorBottom)) / 2;
  disc(motorR, motorH, [0, motorY, 0], mat.cavity, motor, 'motor');
  // Cooling fins, and the two end bells.
  for (let i = 0; i < 5; i++) {
    disc(motorR * 1.06, u(4), [0, u(ix.motorBottom) + u(16) + i * u(17), 0],
      mat.grey, motor, 'motor');
  }
  disc(motorR * 0.92, u(10), [0, u(ix.motorTop) - u(5), 0], mat.satin, motor, 'motor');
  disc(motorR * 0.86, u(10), [0, u(ix.motorBottom) + u(5), 0], mat.satin, motor, 'motor');
  // The shaft, up through the chamber floor to the rotary burr.
  cyl(u(8), u(8), u(ix.rotaryBurr) - u(ix.motorTop) + u(10),
    [0, (u(ix.rotaryBurr) + u(ix.motorTop)) / 2, 0], mat.chrome, motor, 16, 'motor');
  // Three anti-vibration buffers under the motor flange, which is why a 1400
  // rpm motor in a metal cylinder is not louder than it is.
  for (let i = 0; i < 3; i++) {
    const angle = (i / 3) * Math.PI * 2 + 0.4;
    cyl(u(11), u(11), u(16),
      [Math.cos(angle) * motorR * 1.25, u(ix.motorTop) - u(10), Math.sin(angle) * motorR * 1.25],
      mat.panel, motor, 16, 'motor');
  }

  // --- the load cell, which is why every dose is a weight --------------------
  const cell = new THREE.Group();
  cell.name = 'loadcell';
  internals.add(cell);
  // Out to the right as well as forward: straight forward leaves the cell inside
  // the drum that covers it, which is true to life and useless to look at.
  mover(cell, { offset: [0.95, -0.15, 1.3] });
  // A beam-type bar, horizontal, bolted between the portafilter mounting
  // bracket above it and the housing base plate below. Not a pad under the
  // tray: the bracket carries the portafilter's weight down onto this bar,
  // which is why the visible drum is only its cover.
  const cellZ = u(34);
  box([u(ix.loadCellLength), u(14), u(26)],
    [0, u(ix.loadCell), cellZ], mat.satin, cell, 0.004, 'loadcell');
  for (const side of [-1, 1]) {
    cyl(u(5), u(5), u(16), [side * u(34), u(ix.loadCell) + u(10), cellZ],
      mat.chrome, cell, 12, 'loadcell');
  }
  // The strain gauge's web, the thinned section the bar flexes across.
  box([u(26), u(6), u(28)], [0, u(ix.loadCell), cellZ], mat.cavity, cell, 0.002, 'loadcell');
  // The bracket up to the fork's own back plate, so the weighed chain reads as
  // continuous rather than as two disconnected parts floating near each other.
  box([u(36), u(ix.supportColumnTop) - u(ix.loadCell), u(16)],
    [0, (u(ix.supportColumnTop) + u(ix.loadCell)) / 2, u(26)], mat.steel, cell, 0.004, 'loadcell');

  // --- boards, fan and the rear panel's electronics --------------------------
  const boards = new THREE.Group();
  boards.name = 'boards';
  internals.add(boards);
  mover(boards, { offset: [0, 0, -0.78] });
  // The rear panel's board. The parts list sells the back panel complete with
  // its circuit breaker and power switch, so this is where they live.
  // Width is capped so the flat board's corners stay inside the round body. At
  // z = -(bodyR - 16 mm) the chord that fits inside a 194 mm cylinder is under
  // 100 mm, so a board any wider pokes out through the white shell in the
  // exploded view, where there is no shell left to hide it.
  box([u(92), u(140), u(4)], [0, u(ix.mainBoard), -bodyR + u(16)], pcb, boards, 0.006, 'boards');
  for (const [bx, by] of [[-u(26), u(40)], [u(24), u(36)], [u(8), -u(44)]]) {
    box([u(26), u(20), u(14)], [bx, u(ix.mainBoard) + by, -bodyR + u(26)],
      mat.cavity, boards, 0.003, 'boards');
  }
  // The GbW power board, standing at the rear of the base assembly, and the fan
  // beside it. Both are base-assembly parts on the same diagram as the cell.
  box([u(104), u(76), u(4)], [0, u(ix.powerBoard), -u(34)], pcb, boards, 0.006, 'boards');
  // Behind the alcove's back wall, not beside it. Sat forward of that wall the
  // fan was visible - and clickable - through the dispensing alcove with the
  // grinder fully assembled, which is a hole in the exterior rather than a
  // feature of it.
  const fanZ = -u(8);
  const fan = box([u(50), u(50), u(16)], [u(46), u(ix.fan), fanZ], mat.cavity, boards, 0.004, 'boards');
  for (let i = 0; i < 5; i++) {
    const blade = box([u(20), u(3), u(10)], [u(46), u(ix.fan), fanZ + u(8)], mat.grey, boards, 0.002, 'boards');
    blade.rotation.z = (i / 5) * Math.PI;
  }
  fan.rotation.y = 0.2;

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
      body: 'Special steel, 65 mm (part 275123). The upper one is fixed and the '
        + 'lower one turns with the motor; the gap between them is what the '
        + 'dial-in advice adjusts, and the grind log records it in millimetres '
        + 'for every dose — something stock firmware does not do. Shown with the '
        + 'gap exaggerated, because 0.058 mm at true scale is invisible. '
        + 'Placement inside the body is illustrative.',
    },
    ddd: {
      title: 'Grind-size adjustment (DDD)',
      body: 'Turning the top plate against its 0 to 8 scale drives this toothed '
        + 'transmission ring (part 700720), which raises and lowers the fixed '
        + 'upper burr; the lock dial on the body’s upper left flank holds the '
        + 'setting. Disc Distance Detection reads the result and puts it on the '
        + 'screen in millimetres, which is the number the grind log stores. '
        + 'Mahlkönig publishes a 180–600 µm range for it, and this grinder '
        + 'indicates well below that — see the note in grinder-setup.mjs. '
        + 'Placement is illustrative.',
    },
    chute: {
      title: 'Grinding chamber and chutes',
      body: 'Beans drop from the hopper socket straight into the burr chamber, '
        + 'and the grounds leave it through the spout grinding chamber (part '
        + '700717) and down the chute to the illuminated spout. The silicone and '
        + 'metal flapper at the mouth is what stops retained grounds dribbling '
        + 'out between doses. The chamber is drawn sectioned, and its placement '
        + 'is illustrative.',
    },
    motor: {
      title: 'Motor drive unit',
      body: 'Part 702405 and its voltage variants, idling at 1400 rpm on 50 Hz '
        + 'and 1700 on 60 Hz, hung on three anti-vibration buffers with the '
        + 'shaft running up to the rotary burr. The foam-insulated side covers '
        + 'and the acoustic foil behind the front cover are what keep it quiet. '
        + 'Placement is illustrative.',
    },
    loadcell: {
      title: 'Load cell',
      body: 'A beam-type bar (part 703298) bolted between the portafilter '
        + 'mounting bracket above it and the housing base plate below, so the '
        + 'portafilter’s weight runs down the bracket and flexes this bar. It is '
        + 'why every dose in the grind log is a measured weight rather than a '
        + 'time, and why grinding can start on insertion and stop on a figure. '
        + 'The visible drum is only its cover (703300). Placement is illustrative.',
    },
    body: {
      title: 'Body and side covers',
      body: 'A cylinder, not a box: the published 194 × 283 mm is the bounding '
        + 'box of a round body and a round platter offset forward of it. Three '
        + 'shell parts — two foam-insulated side covers and the front cover, '
        + 'with acoustic foil behind it — which is what makes a 1400 rpm motor '
        + 'in a metal drum as quiet as it is. This is the white two-tone '
        + 'colourway, and only the curved side and rear shell is white: the '
        + 'front cover, pod, spout, platter and tray all stay matte black on '
        + 'Mahlkönig’s own white render too.',
    },
    spout: {
      title: 'Spout',
      body: 'A removable polished-stainless scoop (part 700707) in a vertical '
        + 'guide under the pod, illuminated, and it pulls downward out of its '
        + 'lock for cleaning. The grounds reach it down the chute from the burr '
        + 'chamber.',
    },
    boards: {
      title: 'Boards and cooling',
      body: 'The rear panel carries the controller, the circuit breaker and the '
        + 'power switch; the GbW power board (703519) and a fan (703186) sit in '
        + 'the base beside the load cell. Nothing here is on the grinder’s '
        + 'network — the grind log reaches this dashboard because a Raspberry Pi '
        + 'reads the machine over its own access point. Placement is illustrative.',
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
      // Raycasting ignores visibility - it tests geometry, and a Mesh with
      // visible = false still has geometry. Without this check the cutaway is
      // unpickable: the hopper, the top plate and the display pod are all
      // nearer the camera than the internals, so every click in the opened
      // body came back as one of the three parts that had just been taken off.
      let node = hit.object;
      let shown = true;
      while (node) {
        if (!node.visible) shown = false;
        node = node.parent;
      }
      if (!shown) continue;
      // The FIRST visible surface decides, and if it has no entry the answer is
      // nothing. Walking on through it to the next hit is what let a click on
      // the front cover select the motor behind it: the cover's own group has no
      // entry, so the ray simply carried on into the body and reported whatever
      // it found in there. An opaque panel has to stop a click the way it stops
      // light. Hidden parts are skipped above, which is a different thing.
      node = hit.object;
      while (node && node !== grinder) {
        if (COMPONENTS[node.name]) return node.name;
        node = node.parent;
      }
      return null;
    }
    return null;
  }
  // Pointerup with a movement threshold, not pointerdown: on pointerdown every
  // drag that starts over a part selects that part on the way to orbiting, so
  // the description panel changed under the user as they turned the model.
  let pressed = null;
  renderer.domElement.addEventListener('pointerdown', (event) => {
    pressed = [event.clientX, event.clientY];
  });
  renderer.domElement.addEventListener('pointerup', (event) => {
    if (!pressed) return;
    const moved = Math.hypot(event.clientX - pressed[0], event.clientY - pressed[1]);
    pressed = null;
    if (moved > 5) return;
    const name = pick(event);
    if (name) select(name);
  });
  function select(name) {
    selected = name;
    onSelect(name, COMPONENTS[name]);
  }

  // ---------------------------------------------------------------------------
  // Modes: assembled, cutaway, exploded
  // ---------------------------------------------------------------------------
  // Nothing is built or thrown away here. Every part registered with mover()
  // already exists; a mode change only decides where it sits and whether it is
  // drawn, and the frame loop lerps it there. That is what makes switching
  // modes and switching back safe: there is no path that can leave a part
  // hidden when it should be visible, or draw a second copy of it.
  const state = { mode: 'assembled', interactive: false };
  // How much more room each mode needs, as a multiplier on the fitted distance,
  // and how far the orbit target rises. Exploded needs both: the parts spread
  // more than a metre upward, so a target left at the assembled centre of mass
  // frames a grinder whose hopper is above the top of the panel.
  // Cutaway asks for LESS than assembled, not more: the hopper and the top
  // plate are the tallest 1.6 units of the grinder and the cutaway takes both
  // away, so a frame sized for the whole object leaves the top third of the
  // panel empty and the internals small in the bottom of it.
  const MODE_MARGIN = { assembled: 1.14, cutaway: 0.86, exploded: 1.52 };
  const MODE_LIFT = { assembled: 0, cutaway: -0.3, exploded: 0.52 };

  function applyMode(value) {
    const previous = state.mode;
    state.mode = value;
    for (const part of movers) {
      part.object.visible = !((value === 'cutaway' && part.hideInside)
        || (value !== 'assembled' && part.hideOpen));
    }
    // Keep whatever zoom and angle the user chose, but scale the distance by how
    // much more room the new mode needs and slide the target to match, so
    // exploded cannot fling parts out of frame and coming back from it does not
    // leave the grinder as a speck.
    const offset = camera.position.clone().sub(controls.target);
    offset.multiplyScalar(MODE_MARGIN[value] / MODE_MARGIN[previous]);
    controls.target.copy(modeTarget(value));
    camera.position.copy(controls.target).add(offset);
    controls.update();
  }

  let running = true;
  const clock = new THREE.Clock();
  let last = 0;
  function frame() {
    if (!running) return;
    requestAnimationFrame(frame);
    // The grinder tab is display:none when another tab is open, which zeroes
    // the viewport. Nothing can be seen, so nothing is drawn.
    if (document.hidden || !viewport.clientWidth || !viewport.clientHeight) return;
    const t = clock.getElapsedTime();
    const dt = last ? Math.min(0.05, t - last) : 0.016;
    last = t;
    if (state.mode !== 'assembled' && !reduced.matches) {
      // Only the rotary burr turns. The upper one is the FIXED burr, and
      // spinning it was wrong: what moves it is the DDD adjustment, vertically.
      lower.rotation.y = -t * 1.1;
      ddd.rotation.y = Math.sin(t * 0.35) * 0.12;
    }
    for (const part of movers) {
      const target = state.mode === 'exploded' ? part.apart : part.base;
      const gap = part.object.position.distanceTo(target);
      if (gap === 0) continue;
      // SNAP when close, rather than lerping forever towards it. Stopping the
      // lerp at a threshold instead leaves every part resting a fraction of a
      // millimetre off where it started, and with soft shadows on, that is
      // enough to make the assembled view come back subtly different from the
      // one it left - a nuisance when the way this model gets checked is by
      // comparing screenshots.
      if (gap < 0.0012 || reduced.matches) part.object.position.copy(target);
      else part.object.position.lerp(target, 1 - Math.exp(-dt * 9));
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
  const modeTarget = (value) =>
    fitTarget.clone().setY(fitTarget.y + (MODE_LIFT[value] || 0));
  function fit(direction, margin = 1.14, target = fitTarget) {
    const vFov = (camera.fov * Math.PI) / 180;
    const aspect = Math.max(0.35, camera.aspect || 1);
    const need = Math.max(
      span.y / 2 / Math.tan(vFov / 2),
      Math.max(span.x, span.z) / 2 / (Math.tan(vFov / 2) * aspect));
    const away = direction.clone().normalize().multiplyScalar(need * margin);
    return target.clone().add(away);
  }
  const homeDir = new THREE.Vector3(-0.44, 0.3, 1);
  const CAMERA_DIRECTIONS = {
    home: homeDir,
    front: new THREE.Vector3(0, 0.04, 1),
    top: new THREE.Vector3(0.02, 1, 0.14),
  };
  controls.target.copy(fitTarget);
  // Zoom limits from the same bounding box fit() frames from, not hand-picked
  // numbers, so they keep meaning if a dimension or the hopper changes. The
  // near limit is a little over half the model's height: closer than that and
  // the near plane starts clipping into the body. The far limit is set so the
  // exploded view at its widest still has room, since mode changes scale the
  // camera distance and a tighter cap would silently clamp it.
  controls.minDistance = span.y * 0.58;
  controls.maxDistance = span.y * 4.2;
  // Panning is off, as on the machine: with the target pinned to the model's
  // own centre the user cannot drag the grinder out of frame and then wonder
  // where it went, and the only way back would be a camera preset.
  controls.enablePan = false;
  // Zoom starts OFF, which is where the grinder differs from the machine. The
  // machine owns a tall panel of its own; the grinder sits in a sticky column
  // beside a page that scrolls, so a wheel that zoomed by default would eat
  // every scroll gesture aimed at the grind table. The toggle hands the wheel
  // to the model deliberately, and the +/- buttons work either way because a
  // click is already deliberate.
  controls.enableZoom = false;
  renderer.domElement.style.touchAction = 'pan-y';
  // Crossing the breakpoint changes whether a one-finger drag belongs to the
  // model or to the page, so re-apply rather than leaving a phone-sized window
  // with a desktop's gesture handling.
  mobile.addEventListener('change', () => {
    controls.enabled = state.interactive || !mobile.matches;
    resize();
  });
  // Turning reduced motion on part-way through should stop the rotation that is
  // already running, not just refuse the next request for one.
  reduced.addEventListener('change', () => {
    if (!reduced.matches) return;
    controls.autoRotate = false;
    document.getElementById('grinder-rotate')?.setAttribute('aria-pressed', 'false');
  });

  // Resize only updates the projection. Re-fitting here would undo the user's
  // zoom every time the panel changed width, which is worse than a slightly
  // loose fit at an unusual aspect. Expanding the panel is the exception, and
  // it asks for a refit explicitly.
  const observer = new ResizeObserver(resize);
  observer.observe(viewport);
  resize();
  camera.position.copy(fit(homeDir));
  home.copy(camera.position);
  controls.target.copy(fitTarget);
  controls.update();
  applyMode('assembled');
  frame();

  function look(view) {
    const dir = CAMERA_DIRECTIONS[view] || homeDir;
    const target = modeTarget(state.mode);
    camera.position.copy(fit(dir, MODE_MARGIN[state.mode], target));
    controls.target.copy(target);
    controls.update();
  }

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
        // Half the exaggerated gap each way from the nominal positions. The
        // fixed burr takes its flange with it, because that is the part the DDD
        // transmission actually drives.
        const spread = t * u(8);
        upper.position.y = upperY + spread / 2;
        flange.position.y = upperY + u(2) + spread / 2;
        lower.position.y = lowerY - spread / 2;
        gapRing.position.y = burrY;
        gapRing.scale.setScalar(1 + t * 0.04);
      }
      if (Number.isFinite(doseG)) screen.dose = doseG.toFixed(1);
      drawScreen();
      screenMap.needsUpdate = true;
    },

    mode(value) {
      if (MODE_MARGIN[value]) applyMode(value);
      return state.mode;
    },
    get currentMode() { return state.mode; },

    camera: look,

    // Step the zoom without the wheel. Keyboard reachable, and it works whether
    // or not wheel zoom has been handed to the model, because a button press is
    // already the deliberate act the toggle exists to ask for.
    zoom(factor) {
      const offset = camera.position.clone().sub(controls.target);
      const distance = Math.min(controls.maxDistance,
        Math.max(controls.minDistance, offset.length() * factor));
      camera.position.copy(controls.target)
        .add(offset.setLength(distance));
      controls.update();
    },

    // Called after the panel changes size by a lot - expanding it, for instance.
    // The aspect has already been picked up by the ResizeObserver; this puts the
    // camera back at a distance that suits the new shape without moving the
    // direction the user is looking from.
    refit() {
      resize();
      const direction = camera.position.clone().sub(controls.target);
      const target = modeTarget(state.mode);
      camera.position.copy(fit(direction, MODE_MARGIN[state.mode], target));
      controls.target.copy(target);
      controls.update();
    },

    set autoRotate(on) { controls.autoRotate = !!on && !reduced.matches; },
    get autoRotate() { return controls.autoRotate; },

    // One switch for the two gestures that steal a scroll: the wheel, and a
    // one-finger drag on a touch screen. Mouse dragging and part picking are
    // never gated, because neither one competes with the page.
    set interactive(on) {
      state.interactive = !!on;
      controls.enableZoom = state.interactive;
      controls.enabled = state.interactive || !mobile.matches;
      renderer.domElement.style.touchAction = state.interactive ? 'none' : 'pan-y';
    },
    get interactive() { return state.interactive; },

    diagnostics() {
      return {
        mode: state.mode,
        interactive: state.interactive,
        autoRotate: controls.autoRotate,
        zoomEnabled: controls.enableZoom,
        panEnabled: controls.enablePan,
        distance: camera.position.distanceTo(controls.target),
        minDistance: controls.minDistance,
        maxDistance: controls.maxDistance,
        camera: camera.position.toArray(),
        target: controls.target.toArray(),
        beans: placements.length,
        beanFill: BEAN_FILL,
        components: Object.keys(COMPONENTS).length,
        selected,
        // Nothing in the scene should ever be both invisible and expected, so
        // this is the one number worth watching after a mode change.
        hiddenParts: movers.filter(part => !part.object.visible).length,
        triangles: renderer.info.render.triangles,
        renderCalls: renderer.info.render.calls,
      };
    },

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
