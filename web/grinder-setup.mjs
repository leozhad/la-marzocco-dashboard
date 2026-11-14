// Mahlkönig E65S GbW geometry, for the 3D model. Every millimetre here is from
// Mahlkönig's own documents, not measured off a photograph or recalled, and each
// figure carries the document it came from so a future editor can check it
// rather than trust it.
//
// SOURCES
//   DRAWING  Spare Parts List v4.0, p.2 - three dimensioned orthographic views
//            downloads.mahlkoenig.de/Service/Mahlkoenig_E65S_Gbw_Espresso_Grinder_Spare_Parts_List.pdf
//   PARTS    the same Spare Parts List, pp.3-13 - exploded assembly diagrams and
//            the numbered part tables. Names and part numbers only: the diagrams
//            carry no dimensions, so nothing here takes a measurement from them.
//   MANUAL   Original Instruction Manual EN, p.10 - "Scope of delivery", the
//            numbered nomenclature for the burr chamber and the DDD adjuster
//            downloads.mahlkoenig.de/Service/Mahlkoenig_E65S_Gbw_Espresso_Grinder_Original_instruction_manual_EN.pdf
//   BROCHURE Product Brochure, p.6 - dimensioned perspective view
//            downloads.mahlkoenig.de/Products/Mahlkoenig_E65S_Gbw_Espresso_Grinder_Product_Brochure.pdf
//   SHEET    Product Sheet / the product page spec table (identical values)
//            downloads.mahlkoenig.de/Products/Mahlkoenig_E65S_GbW_Espresso_Grinder_Product_Sheet.pdf
//
// The model is discontinued: Mahlkönig's page now labels it "Legacy" and says
// the grinder is no longer available. The download URLs above still resolve,
// which is why they are recorded here rather than just cited.
//
// THE DEPTH DISAGREEMENT, which is real and not a transcription error. Three
// depths appear in Mahlkönig's own material, measured to datums it never names:
//   283 mm  SHEET and BROCHURE - taken as the body-and-tray envelope
//   303 mm  DRAWING side elevation - probably includes something at the back
//   320 mm  DRAWING plan view, labelled "Stellfläche / Footprint"
// The model uses 283 as the envelope and treats 320 as installation clearance.
// 619 vs 620 and 194 vs 195 are rounding between the drawing and the spec table.
export const GRINDER = Object.freeze({
  model: 'E65S GbW',
  maker: 'Mahlkönig',

  // Prefer /info's machineType over the firmware image string. The firmware
  // reports "E65GbW" and one image serves E65 GbW, E80S and E80S GbW, so it
  // cannot identify the chassis it is running in. /info can.
  badge: 'E65S GbW',

  // SHAPE, because the numbers below actively mislead about it. 194 x 283 is
  // the bounding box of a ROUND body plus a round platter, not of a box: the
  // plan view on DRAWING p.2 is two overlapping circles, the body cylinder at
  // the rear and the drip-tray platter offset forward. Anyone building from the
  // width and depth alone makes a rectangular slab, which is wrong.
  //
  //   body         vertical cylinder, constant diameter, no taper or steps
  //   front        a flat cover panel chording off the front of the cylinder,
  //                meeting the flanks through narrow vertical chamfer strips
  //   shell        three parts - two foam-insulated side covers and the front
  //                cover, with a vertical seam down each side (BROCHURE p.17)
  //   top plate    a polished aluminium disc, slightly wider than the body so
  //                it overhangs, with a polished vertical rim below it. The
  //                WHOLE assembly is bright: top surface and rim alike.
  //
  //                Corrected from the owner's photographs. A documentary pass
  //                had concluded the top surface was dark anthracite and only
  //                the rim polished, reasoning that the bright ring in product
  //                renders was the rim. The owner's close-ups show a
  //                mirror-polished top face with the grind scale engraved
  //                directly into it, and a red index triangle beside the scale.
  //                Keep this; the renders are not a substitute for the object.
  //   hopper seat  a recessed circular socket in the plate centre, a bayonet
  //                fitting: align the collar's nose with the recess, push down,
  //                turn clockwise. The nose trips an interlock, so the grinder
  //                will not run with the hopper absent or unlocked.
  //   scale        grinding degree engraved into the front arc of the dark top
  //                plate, numbered 0 to 8 with dense ticks between, a black
  //                slider tab at each end of the arc
  //   rim badge    none. On the E65S GbW the polished band is plain, which is
  //                the one reliable external tell against the E65W GbS.
  shape: Object.freeze({
    body: 'cylinder',
    frontPanel: 'flat chord',
    topPlateFinish: 'polished aluminium, top face and rim alike',
    hopperMount: 'bayonet, interlocked',
    degreeScale: Object.freeze({ from: 0, to: 8 }),
    polishedRimBadge: false,
  }),

  // What the grinder's own screen shows, read off the owner's photograph. This
  // settles a question the product renders could not: the displayed figure is
  // the SAME quantity as the logged one. The screen read 0.058 mm at the same
  // moment the log held 0.058 and the advice said "Leave the grind at
  // 0.058 mm". Mahlkönig's renders show 0.181 mm, which is 2.5x the top of the
  // owner's observed range - a marketing placeholder, not another unit or
  // datum. So the model's gap indicator may report the logged value directly.
  //
  // Also: the temperature is shown in FAHRENHEIT on this machine (83 F), not
  // Celsius as the renders suggest.
  display: Object.freeze({
    gapMatchesLog: true,
    temperatureUnit: 'F',
    layout: 'gap top, mode centre, temperature bottom, icons right',
  }),

  // THE FRONT PANEL. The display is not flush and not merely recessed: a
  // two-step shoulder steps outward from the cylinder just below the collar,
  // and a rectangular pod stands proud of the flat front cover. The pod carries
  // a raised picture-frame bezel with the glossy black glass inset inside it,
  // so there are two levels - pod proud of the body, glass sunk into the pod.
  // Bezel and pod are matte black with the same fine texture as the front
  // cover; there is no chrome or contrasting trim.
  //
  // How far the pod protrudes is NOT published and could not be measured: the
  // orthographic views hide it, and the side elevation's 303 mm is a
  // full-depth figure. It is an estimate in the geometry, flagged there.
  //
  // The glass panel is visibly LARGER than the active area, so the 88.3 mm
  // figure sizes the picture, not the black rectangle.
  //
  // Three physical controls, no touchscreen. All are pale satin flat-topped
  // round pucks that each half-overlap a bezel edge:
  //   left, stacked   two small buttons - upper (part 23), lower (part 22)
  //   right, larger   the Controller (part 3), a push-and-turn rotary encoder
  //                   with a knurled chrome collar behind its flat pale face
  // There is no dedicated start button: the upper button doubles as manual
  // start. A Rescue button (part 24) exists but its external position could not
  // be established, so it is not modelled.
  //
  // The dispensing alcove has NO mechanical switch, lever or paddle. Starting
  // is electronic, via Portafilter Detection off the load cell - it begins when
  // the portafilter is inserted and stops at the set weight or on removal, and
  // up to six portafilters can be learned and mapped to recipes. So the alcove
  // is clean metalwork with nothing to model in it.
  front: Object.freeze({
    pod: 'protruding, two-step shoulder',
    glass: 'inset in a raised bezel, larger than the active area',
    touchscreen: false,
    buttons: 2,             // upper and lower, stacked at the left
    encoder: true,          // the Controller, at the right - push and turn
    portafilterSwitch: false,
    portafilterDetection: 'load cell',
    learnedPortafilters: 6,
  }),

  mm: Object.freeze({
    height: 619,            // DRAWING  overall, with the standard 1200 g hopper
    width: 194,             // DRAWING  body, front view
    depth: 283,             // SHEET    envelope; see the note above
    footprintDepth: 320,    // DRAWING  plan view, installation clearance
    hopperTopDiameter: 193, // BROCHURE Ø at the top of the hopper
    hopperTopWidth: 192,    // DRAWING  front view, agrees with the brochure Ø
    collarTop: 363,         // DRAWING  counter to the top of the polished collar
    bodyTop: 328,           // BROCHURE counter to the top of the front cover
    forkTop: 162,           // DRAWING  counter to the top of the portafilter support
    dispenseClearance: 125, // BROCHURE the only published portafilter clearance
    displayHeight: 88.3,    // SHEET    colour display, ~3.5 in diagonal
    burrDiameter: 65,       // SHEET    flat burrs, special steel

    // Scaled off the orthographic front elevation at 2.16 px/mm, the factor
    // fixed by the verified 162 mm callout. Reliable to a few mm, and not
    // specifications. The check that earns them trust: the same scale puts the
    // top of the front cover at ~324 mm, independently reproducing BROCHURE's
    // published 328 mm. The clearance it implies, 162 - 44 = ~118 mm, is close
    // to the published 125 but not equal, because the 125 line is drawn on a
    // perspective view whose ticks can only be read approximately. Use 125.
    platformTop: 44,        // derived  top of the round drip-tray platter
    collarBandHeight: 44,   // derived  height of the polished rim band
  }),

  // The hopper the owner actually has: the 250 g short one, Mahlkönig part
  // 700995. Mahlkönig publishes an overall grinder height only for the 1200 g
  // configuration, so the total here is derived - the standard hopper occupies
  // 619 - 363 = 256 mm above the collar, and this one is 114 mm, which puts the
  // owner's grinder at roughly 363 + 114 = 477 mm rather than 619 mm.
  //
  // Both hoppers are CLEAR plastic truncated cones - not smoked, not tinted,
  // not metal. The black collar, mounting neck and lid are a separate black
  // moulding, and a grey plastic finger-guard arch spans the base inside the
  // cone. The 1200 g hopper is a tall waisted cone whose upper third runs
  // nearly straight-sided; this one is the same family of shape but squat.
  //
  // Two details that distinguish this hopper externally: the 1200 g lid carries
  // a black vertical clip down its front face with the Mahlkönig crown and
  // wordmark, a note-holder for recording the bean in use - the 250 g lid is a
  // plain flat black disc with a slightly raised overhanging rim and NO clip.
  // Both have a slide gate at the base, which externally is a bent bare-metal
  // wire lever with a hooked end protruding from the black collar on one side,
  // just above the polished rim band. It is the user-operated bean shut-off.
  hopper: Object.freeze({
    capacityG: 250,
    partNumber: '700995',
    standard: false,        // the 1200 g hopper is standard; 250 g and 1800 g are options
    shape: 'truncated cone',
    material: 'clear plastic',   // polymer not published
    mm: Object.freeze({
      topDiameter: 152,     // retailer/Mahlkönig part data
      height: 114,          // ditto
      standardAboveCollar: 256,  // DRAWING, derived: 619 - 363
    }),
    lidClip: false,         // the 1200 g lid has the logo clip; this one does not
    slideGate: true,
  }),

  // THE BASE. The platter is not a drip tray - on the GbW it is the weighing
  // scale cover (part 703300, ABS), with the load cell inside it under the
  // portafilter support. So the weighing platform IS the visible round drum,
  // which is worth knowing before deciding it is decorative.
  //
  // The removable part is the collecting tray dropped into a recess in the
  // platter's top: a shallow D-shaped dish, flat at the rear where it abuts the
  // body, curved at the front, held by two magnets. It has NO grate - it is a
  // plain smooth dish with a notch at the rear where the metal apron passes.
  //
  // The body cylinder stands on four small black feet at its rear underside and
  // the platter rests on the counter separately. The body does NOT sit on the
  // platter; they are two independent contact points, which the plan view shows
  // as two overlapping circles and the renders confirm.
  //
  // The three platter figures are measured off the orthographic plan view, not
  // published. What earns them trust: 97 (body radius) + 115 (offset) + 90
  // (platter radius) = 302 mm, reproducing the published 303 mm side-elevation
  // depth to within a millimetre.
  base: Object.freeze({
    isLoadCellCover: true,
    coverPartNumber: '703300',
    trayShape: 'D',
    trayMagnets: 2,
    trayGrate: false,
    feet: 4,
    mm: Object.freeze({
      platterDiameter: 180,     // derived
      platterOffsetForward: 115,// derived, from the body-cylinder centre
      platterProtrusion: 108,   // derived, past the body's front tangent
    }),
  }),

  // THE DISPENSING ASSEMBLY. Three stacked polished-stainless elements, not a
  // bare two-prong fork: a flared intake collar the portafilter's rim tucks
  // under (part 12), the support itself with two rounded-tip forward prongs and
  // a boxy cradle behind them (part 11), and a sloping apron plate leading down
  // to the tray. Fixed and height-adjustable, not quick-release and not
  // folding: two slotted screws (part 8), one each side, are loosened with a
  // flat-head screwdriver, the support pushed up to fit the portafilter, then
  // retightened. Set once and left.
  //
  // The alcove is a plain rectangular pocket with square corners cut into the
  // front cover, top edge at 162 mm. Its width is not published.
  //
  // The spout (part 13) hangs from the pod's underside in a vertical guide
  // (part 21), is illuminated, and pulls downward out of its lock for cleaning.
  // It is POLISHED METAL, a rounded scoop - corrected from the owner's
  // photographs, where it is plainly bright. A documentary pass had it as a
  // black moulding with a metal strip along one edge.
  //
  // The intake collar is not a plain bar: it carries a pronounced semicircular
  // ARCH cut to clear the portafilter basket, and the two prongs read as flat
  // swept wings rather than square bars.
  dispense: Object.freeze({
    forkMaterial: 'polished stainless steel',
    forkProngs: 2,
    forkRemovable: false,
    forkAdjustScrews: 2,
    alcove: 'rectangular pocket, square corners',
    spoutIlluminated: true,
    spoutRemovable: true,
  }),

  // COLOUR. Exactly two catalogued colourways, both labelled standard:
  //   "Polished aluminum, matte black"
  //   "Polished aluminum, matte black and white"
  // plus "other colors on request", never catalogued. All-black is the de facto
  // default - it is the hero image, the whole brochure and both drawings.
  //
  // "White" is a two-tone machine, not a white one: ONLY the cylindrical
  // side/rear shell changes. Front cover, display pod, spout, platter, tray and
  // hopper lid all stay matte black, and the rim stays polished aluminium.
  // Hence the colour name naming three finishes rather than two.
  //
  // Three material families carry almost everything: matte fine-textured black
  // for every body panel, mirror-polished metal for the rim band and the
  // stainless fork, clear plastic for the hopper. The two things that look
  // wrong if folded into those: the dark anthracite top plate (matte, but not
  // the same black as the panels) and the pale satin button faces.
  // The owner has the WHITE one, confirmed by the owner. So on this grinder the
  // curved side and rear shell is white and everything else stays as the black
  // version: a white cylinder with a black front spine running down it, not a
  // white grinder. Do not lighten the front cover, pod, spout, platter or tray
  // to match the shell - the official white render keeps all of them black.
  colour: Object.freeze({
    ways: Object.freeze(['polished aluminium + matte black',
                         'polished aluminium + matte black and white']),
    standard: 'polished aluminium + matte black',
    owner: 'polished aluminium + matte black and white',
    whiteAppliesTo: 'side and rear shell only',
  }),

  // BRANDING, and this matters for the owner's configuration specifically.
  // The only Mahlkönig mark anywhere on the exterior is the crown and wordmark
  // on the 1200 g hopper lid's front clip. "E65S GbW" appears nowhere outside
  // the rating plate. The polished rim is plain.
  //
  // The owner has the 250 g hopper, whose lid has no clip. So this model
  // carries NO visible branding at all. That is correct, not an omission, and
  // it should not be "fixed" by adding a logo.
  branding: Object.freeze({
    onBody: false,
    onRim: false,
    modelNameOnExterior: false,
    onHopperLidClip: true,      // 1200 g hopper only
    visibleOnThisGrinder: false, // because the 250 g hopper has no clip
  }),

  // THE INTERNALS, for the cutaway. Read the two halves of this block
  // differently, because they are not equally trustworthy.
  //
  // WHAT IS DOCUMENTED is the parts list: which components exist, what
  // Mahlkönig calls them, their part numbers, and the ORDER they stack in.
  // PARTS p.6 is an exploded column and the order of that column is real -
  // intermediate plate, fixed burr carrier, the two 65 mm burrs, the grind-size
  // transmission ring, then the motor drive unit hanging below. PARTS p.11 is
  // the base assembly: the load cell is a horizontal beam-type bar bolted
  // between the portafilter mounting bracket above it and the housing base
  // plate below, with the GbW power board standing vertically behind it and a
  // fan beside it. MANUAL p.10 names the burr chamber from the top down:
  // grinder lid, fixed burr in its flange, rotary burr, flapper.
  //
  // WHAT IS NOT DOCUMENTED is any of the heights. The parts diagrams are
  // exploded, which deliberately destroys spacing, and no sectioned or
  // dimensioned internal view exists in any of the four documents. Every
  // figure in `mm` below is therefore an ESTIMATE, chosen so the documented
  // stacking order holds inside the published exterior envelope and nothing
  // intersects anything. They are not specifications and must not be cited as
  // such. This follows the precedent the machine model set, whose README says
  // "Internal placement and analog gauge needles are illustrative".
  //
  // The one internal figure that IS published is the burr diameter, 65 mm, and
  // it lives in `mm.burrDiameter` above with the rest of the sourced numbers.
  internals: Object.freeze({
    placementIsEstimated: true,

    // PARTS, with Mahlkönig's own part numbers and English descriptions.
    parts: Object.freeze({
      burrs: '275123',             // 65 mm special steel burrs (was 306715)
      fixedBurrCarrier: '703323',  // Feststehender Mahlscheibenträger
      intermediatePlate: '703322', // Zwischenplatte
      transmission: '700720',      // Mahlgradübersetzung, grind size transmission
      adjustRing: '703212',        // Mahlgradverstellring, komplett
      adjustHandle: '700701',      // Mahlgradverstellgriff
      degreeLock: '700711',        // Mahlgradverriegelung, grind size lock
      motor: '702405',             // Antriebseinheit; one number per voltage
      grindingChamber: '700717',   // Auslauf-Mahlgehäuse, spout grinding chamber
      flapper: '701856',           // Silikon- und Metallflapper
      antiVibration: '309410',     // Schwingmetallpuffer (was 700716)
      interlockSwitch: '700712',   // Interlock-Schalter
      dddBoard: '703321',          // DDD-Platine
      loadCell: '703298',          // Wägezelle
      loadCellCover: '703300',     // Abdeckung Wägezelle
      portafilterMount: '703299',  // Siebträgeraufnahme, the weighed bracket
      powerBoard: '703519',        // Netzteil für GbW-Einheit
      fan: '703186',               // Lüfter mit Kabellänge "lang"
      basePlate: '703296',         // Gehäuse-Grundplatte
      spout: '700707',             // Entnehmbarer Edelstahlauslauf
      displayUnit: '703002',       // Display Zentraleinheit
    }),

    // ESTIMATED, every one of them. Millimetres above the counter.
    mm: Object.freeze({
      intermediatePlate: 344,   // ring immediately under the top plate
      fixedBurr: 326,           // the upper, non-rotating burr; DDD moves this one
      rotaryBurr: 312,          // the lower burr, on the motor shaft
      transmissionRing: 334,    // gear ring around the chamber, driven by the plate
      chamberBottom: 272,       // underside of the grinding chamber housing
      chamberDiameter: 128,
      motorTop: 268,
      motorBottom: 152,
      motorDiameter: 86,
      chuteOutlet: 250,         // where the grounds chute meets the spout throat
      beanChuteTop: 352,        // the hopper socket's throat
      dddBoard: 296,            // small PCB on the chamber's flank
      mainBoard: 232,           // the rear panel's board, vertical
      interlockSwitch: 340,
      loadCell: 26,             // beam-type bar inside the platter
      loadCellLength: 92,
      supportColumnTop: 150,    // bracket from the load cell up to the fork
      powerBoard: 98,           // vertical, at the rear of the base assembly
      fan: 54,
    }),
  }),

  kg: Object.freeze({ net: 12.2, gross: 14 }),

  rpm: Object.freeze({ idle50Hz: 1400, idle60Hz: 1700 }),

  // The two documents disagree and neither is obviously newer, so both are kept
  // rather than one being picked. Nothing in the model depends on it.
  burrLifeKg: Object.freeze({ sheet: 800, brochure: 1000 }),

  // Observed range of the burr gap across 1131 recorded grinds, in millimetres.
  // Not a specification - this is what this grinder has actually been set to,
  // and it is what the model's gap indicator is scaled against.
  //
  // THIS DISAGREES WITH MAHLKÖNIG'S PUBLISHED RANGE, and the disagreement is
  // unresolved, so here is everything known rather than a tidy conclusion.
  //
  //   The brochure publishes the DDD range twice: "the indication allows a
  //   precision of 0.001 mm and ranges from 180 to 600 um", over an 80-step
  //   scale, printed 0 to 8 with 0 the finest. It describes the figure as the
  //   actual distance between the burrs.
  //
  //   This grinder indicates 0.058 mm - 58 um - which is 3.1x below that
  //   published 180 um floor, and its finest recorded setting of 22 um is
  //   8.2x below it. The whole observed span sits under the published range;
  //   it does not merely overlap its bottom end.
  //
  //   The owner's photograph settles what the number is NOT. The screen shows
  //   "0.058 mm" beside a burr icon, at the same moment the log held 0.058 and
  //   the advice said "Leave the grind at 0.058 mm". So the display and the log
  //   are the same quantity, and both are labelled mm by the machine itself.
  //   A documentary pass proposed that the log was really the scale position
  //   (x1000 -> 58 of 80 steps, i.e. 5.8 on the printed dial). That is ruled
  //   out two ways: the screen says mm, and 5.8 of 8 would be near the COARSE
  //   end, which is not where a grinder living on espresso sits.
  //
  //   The likeliest explanation left is the zero datum. The burr-zeroing
  //   procedure has a technician set the slider to 0 and turn the adjustment
  //   by ear until the burrs stop touching, and Mahlkönig ships a dedicated
  //   DDD calibration video, so the datum is service-set and can drift. An
  //   indication below the nominal floor is then a property of THIS machine's
  //   calibration rather than of the model.
  //
  // Which is why the indicator is scaled against the observed range and not
  // the published 180-600 um: the published range would misplace every reading
  // this grinder has ever produced. If the machine is ever DDD-recalibrated,
  // these numbers move and this block needs rereading.
  observedGapMm: Object.freeze({ min: 0.022, max: 0.072 }),
  publishedDddRangeMm: Object.freeze({ min: 0.180, max: 0.600, steps: 80 }),
});

// One unit is 100 mm, so the scene reads directly in decimetres and every
// dimension above converts by a single division. The machine model uses its own
// scale; the two are never in one scene, so they do not have to agree.
export const MM = 0.01;
export const u = (millimetres) => millimetres * MM;
