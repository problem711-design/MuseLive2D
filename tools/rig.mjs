// Auto-rig the avatar from the verified role layers via @ikijs/mcp's
// programmatic autoRigFromLayers (the library form of the MCP tool
// `auto_rig_from_layers`). Usage:
//   node tools/rig.mjs [--custom] [--out path]
// Default: roles only. --custom adds the twin tails + neck headset as
// customParts (with bakes when tools/bakes.json exists).
import { autoRigFromLayers, describeIkiAt, formatCustomGate, formatFoldReport, formatPhysicsReport } from "@ikijs/mcp";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const projectDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const layersDir = "/home/hatch/workspace/live2d-avatar/layers";

const args = process.argv.slice(2);
const withCustom = args.includes("--custom");
const outIdx = args.indexOf("--out");
const outputPath = outIdx >= 0 ? args[outIdx + 1] : path.join(projectDir, "public", "model.iki");

// mouth_open is a native optional role (stage 2c): with both mouth
// roles present the auto-rig cross-fades them on ParamMouthOpenY by
// opacity instead of stretching the closed mouth by scaleY — exactly
// the warp the dedicated open-mouth layer replaces. The layer is
// already canvas-aligned with the mouth's center (±1 px), so no
// customPart / bake route is needed for it.
// arm_L / arm_R are native roles too (stage 3d): with the arm layers
// present the auto-rig hangs them from the body's shoulders and emits
// ParamArmL / ParamArmR (shoulder swing, degrees) and ParamElbowL /
// ParamElbowR (elbow bend, degrees). The layers in layers/ are
// composites built by work/compose-arm-layers.py: NB3 alpha shape +
// original RGB, over a body whose under-arm region is NB3's armless
// completion — so the arm rotates around the shoulder and the
// completed torso shows underneath, no hole.
const ROLES = ["hair_back", "body", "arm_L", "arm_R", "face", "mouth", "mouth_open", "eye_L", "eye_R", "iris_L", "iris_R", "brow_L", "brow_R", "hair_front"];

const input = {
  layers: ROLES.map((role) => ({ path: path.join(layersDir, `${role}.png`) })),
  outputPath,
};

if (withCustom) {
  // Twin tails: the tie must sit where the tail's paint overlaps the
  // anchor's paint (the gate measures the landed tie against hair_back's
  // landed paint). Paint runs (probeRig "paint") show the tails tuck behind
  // hair_back's side strands around y 135-150: L overlaps at x 447..453,
  // R at x 252..259. Character-side L is screen-right.
  // Neck headset: band crosses the lower neck; the face layer carries the
  // neck, so it anchors to face and draws right after it.
  input.customParts = [
    { id: "hair_tail_L", path: path.join(layersDir, "hair_tail_L.png"), anchor: "hair_back", tie: [449, 140], after: "hair_back" },
    { id: "hair_tail_R", path: path.join(layersDir, "hair_tail_R.png"), anchor: "hair_back", tie: [255, 142], after: "hair_back" },
    { id: "headset_neck", path: path.join(layersDir, "headset_neck.png"), anchor: "face", tie: [352, 302], after: "face" },
    // Closed-eye lashes (stage 2): extracted from a separate closed-eye
    // drawing, scaled/placed so each lash's centroid sits on its eye's
    // centroid. Anchored to the face (NOT the eye): the gate checks the
    // tie against the anchor's paint over all poses, and at EyeOpen=0
    // the eye squashes ~14 px away from the tie, which reads as TIE /
    // SLIDE / EXPOSED failures — the lash is meant to stay on the skin
    // while the eye shuts under it. The face does not move on EyeOpen,
    // and a closed lid physically rides the face, so the face's field
    // is the right one to chase; the bakes below close that gap.
    // Visibility is an opacity crossfade against EyeOpen, added as a
    // post-process below (bindings are not a customParts input).
    // Drawn after the iris so the lash lands on top.
    { id: "eye_closed_L", path: path.join(layersDir, "eye_closed_L.png"), anchor: "face", tie: [393, 208], after: "iris_L" },
    { id: "eye_closed_R", path: path.join(layersDir, "eye_closed_R.png"), anchor: "face", tie: [312, 209], after: "iris_R" },
    // Expression-diff overlays (stage 4): brow / mouth / eyelid layers
    // for angry, troubled and sad, extracted by Nano Banana 3 from the
    // original illustration (brow+mouth split at y=225 so the mouth
    // diff can yield to lip-sync; sad's lid reuses troubled's droopy
    // lid as its own part so each expression fades independently).
    // Anchored to the face like the closed lashes, with lattice bakes
    // chasing the face field (tools/make-bakes-expr.mjs). Visibility
    // is opacity bindings on ParamExpr* added in post-process below.
    // Draw order: lids over the iris (the glare/droop cover), brows
    // over the original brows, mouths over the mouth parts; all under
    // hair_front so the bangs still occlude the brow tops.
    { id: "expr_angry_lid_L", path: path.join(layersDir, "expr_angry_lid_L.png"), anchor: "face", tie: [386, 195], after: "iris_R" },
    { id: "expr_angry_lid_R", path: path.join(layersDir, "expr_angry_lid_R.png"), anchor: "face", tie: [308, 195], after: "iris_R" },
    { id: "expr_troubled_lid_L", path: path.join(layersDir, "expr_troubled_lid_L.png"), anchor: "face", tie: [394, 198], after: "iris_R" },
    { id: "expr_troubled_lid_R", path: path.join(layersDir, "expr_troubled_lid_R.png"), anchor: "face", tie: [310, 198], after: "iris_R" },
    { id: "expr_sad_lid_L", path: path.join(layersDir, "expr_sad_lid_L.png"), anchor: "face", tie: [394, 198], after: "iris_R" },
    { id: "expr_sad_lid_R", path: path.join(layersDir, "expr_sad_lid_R.png"), anchor: "face", tie: [310, 198], after: "iris_R" },
    { id: "expr_angry_brow_L", path: path.join(layersDir, "expr_angry_brow_L.png"), anchor: "face", tie: [386, 184], after: "brow_R" },
    { id: "expr_angry_brow_R", path: path.join(layersDir, "expr_angry_brow_R.png"), anchor: "face", tie: [316, 184], after: "brow_R" },
    { id: "expr_troubled_brow_L", path: path.join(layersDir, "expr_troubled_brow_L.png"), anchor: "face", tie: [391, 170], after: "brow_R" },
    { id: "expr_troubled_brow_R", path: path.join(layersDir, "expr_troubled_brow_R.png"), anchor: "face", tie: [311, 170], after: "brow_R" },
    { id: "expr_sad_brow_L", path: path.join(layersDir, "expr_sad_brow_L.png"), anchor: "face", tie: [393, 173], after: "brow_R" },
    { id: "expr_sad_brow_R", path: path.join(layersDir, "expr_sad_brow_R.png"), anchor: "face", tie: [309, 172], after: "brow_R" },
    { id: "expr_angry_mouth", path: path.join(layersDir, "expr_angry_mouth.png"), anchor: "face", tie: [352, 257], after: "mouth_open" },
    { id: "expr_troubled_mouth", path: path.join(layersDir, "expr_troubled_mouth.png"), anchor: "face", tie: [352, 258], after: "mouth_open" },
    { id: "expr_sad_mouth", path: path.join(layersDir, "expr_sad_mouth.png"), anchor: "face", tie: [352, 258], after: "mouth_open" },
    // Hand-shape + arm-pose overlays (stage 5): the original hand was
    // split out of each arm layer (hand_default_L/R), so point / fist
    // / peace / open hands are interchangeable overlays at the same
    // wrist, chasing the forearm field via lattice bakes
    // (tools/make-bakes-hand.mjs). Crossed-arms / hands-on-hips are
    // both-arms pose layers chasing the body field; the original arm
    // parts fade out while a pose is active. Visibility is opacity
    // bindings on ParamHand* / ParamPose* added in post-process.
    // Drawn after arm_R: over the arms and hair tails, under the face.
    { id: "hand_default_L", path: path.join(layersDir, "hand_default_L.png"), anchor: "arm_L", tie: [560, 665], after: "arm_R" },
    { id: "hand_point_L", path: path.join(layersDir, "hand_point_L.png"), anchor: "arm_L", tie: [560, 665], after: "arm_R" },
    { id: "hand_fist_L", path: path.join(layersDir, "hand_fist_L.png"), anchor: "arm_L", tie: [560, 665], after: "arm_R" },
    { id: "hand_peace_L", path: path.join(layersDir, "hand_peace_L.png"), anchor: "arm_L", tie: [560, 665], after: "arm_R" },
    { id: "hand_open_L", path: path.join(layersDir, "hand_open_L.png"), anchor: "arm_L", tie: [560, 665], after: "arm_R" },
    { id: "hand_default_R", path: path.join(layersDir, "hand_default_R.png"), anchor: "arm_R", tie: [145, 665], after: "arm_R" },
    { id: "hand_point_R", path: path.join(layersDir, "hand_point_R.png"), anchor: "arm_R", tie: [145, 665], after: "arm_R" },
    { id: "hand_fist_R", path: path.join(layersDir, "hand_fist_R.png"), anchor: "arm_R", tie: [145, 665], after: "arm_R" },
    { id: "hand_peace_R", path: path.join(layersDir, "hand_peace_R.png"), anchor: "arm_R", tie: [145, 665], after: "arm_R" },
    { id: "hand_open_R", path: path.join(layersDir, "hand_open_R.png"), anchor: "arm_R", tie: [145, 665], after: "arm_R" },
    { id: "arms_crossed", path: path.join(layersDir, "arms_crossed.png"), anchor: "body", tie: [352, 420], after: "arm_R" },
    { id: "arms_hips", path: path.join(layersDir, "arms_hips.png"), anchor: "body", tie: [352, 520], after: "arm_R" },
  ];
  const bakesPath = path.join(projectDir, "tools", "bakes.json");
  if (fs.existsSync(bakesPath)) {
    input.bakes = JSON.parse(fs.readFileSync(bakesPath, "utf8"));
    console.log("bakes loaded from tools/bakes.json");
  }
}

const result = await autoRigFromLayers(input);
if (!result.ok) {
  console.error("RIG FAILED:", result.error);
  process.exit(1);
}
console.log("written:", result.path);

// ---- post-process: EyeOpen opacity crossfade (stage 2) ----
// Bindings are not a customParts input, so the closed-eye crossfade is
// patched into the written model here: the open eye (base + iris) fades
// out as its EyeOpen parameter closes, the closed lash fades in. The
// format's opacity binding multiplies the part's base opacity by the
// value mapped from the parameter's normalized range: for EyeOpen
// (0..1), from:0,to:1 yields the parameter itself; from:1,to:0 yields
// its complement. The base part keeps its EyeOpen squash warp — at
// opacity 0 the squash is invisible, and mid-blink the two effects
// overlap as a crossfade. (The mouth crossfade needs no patch: the
// native mouth_open role writes its own opacity bindings.)
if (withCustom) {
  const model0 = JSON.parse(fs.readFileSync(outputPath, "utf8"));
  // The generator emits the mouth's MouthOpenY opacity binding twice
  // (stage 2c): bindings multiply the base opacity, so an exact
  // duplicate would square the fade curve ((1-t)^2 instead of 1-t)
  // and dip the crossfade's mid-range. Drop exact duplicates on every
  // part, keeping the first.
  for (const part of model0.parts) {
    if (!part.bindings) continue;
    const seen = new Set();
    part.bindings = part.bindings.filter((b) => {
      const key = JSON.stringify([b.parameter, b.channel, b.from, b.to]);
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  }
  fs.writeFileSync(outputPath, JSON.stringify(model0));
  const OPACITY_PATCH = {
    eye_L: { parameter: "ParamEyeLOpen", channel: "opacity", from: 0, to: 1 },
    iris_L: { parameter: "ParamEyeLOpen", channel: "opacity", from: 0, to: 1 },
    eye_closed_L: { parameter: "ParamEyeLOpen", channel: "opacity", from: 1, to: 0 },
    eye_R: { parameter: "ParamEyeROpen", channel: "opacity", from: 0, to: 1 },
    iris_R: { parameter: "ParamEyeROpen", channel: "opacity", from: 0, to: 1 },
    eye_closed_R: { parameter: "ParamEyeROpen", channel: "opacity", from: 1, to: 0 },
  };
  const model = JSON.parse(fs.readFileSync(outputPath, "utf8"));
  for (const part of model.parts) {
    const binding = OPACITY_PATCH[part.id];
    if (!binding) continue;
    part.bindings = (part.bindings ?? []).filter(
      (b) => !(b.channel === "opacity" && b.parameter === binding.parameter),
    );
    part.bindings.push(binding);
    console.log("opacity patch:", part.id, JSON.stringify(binding));
  }
  fs.writeFileSync(outputPath, JSON.stringify(model));

  // ---- post-process: sad / nervous expression tuning (stage 2d) ----
  // The generated sad / nervous definitions only nudge the (thin) brow
  // lines and the small mouth's form, which read as "almost no visible
  // change" on the real machine. Strengthen them here, in the same
  // post-process style as the opacity patch so a re-rig keeps the
  // tuning: sad gains drooped eyelids (EyeOpen x0.55) and a dipped
  // head (AngleY -6); nervous gains a wider eye dart (EyeBallX 0.9)
  // and a slight turn away (AngleX -5). Each entry replaces the
  // generated value for that parameter or is appended when the
  // generator did not emit the parameter; parameters not listed
  // (e.g. sad's brow angles) keep their generated values.
  const EXPRESSION_TUNING = {
    sad: [
      { parameter: "ParamBrowLY", value: 0.5, blend: "add" },
      { parameter: "ParamBrowRY", value: 0.5, blend: "add" },
      { parameter: "ParamMouthForm", value: -1, blend: "add" },
      { parameter: "ParamEyeLOpen", value: 0.55, blend: "multiply" },
      { parameter: "ParamEyeROpen", value: 0.55, blend: "multiply" },
      { parameter: "ParamAngleY", value: -6, blend: "add" },
    ],
    nervous: [
      { parameter: "ParamBrowLY", value: 0.45, blend: "add" },
      { parameter: "ParamBrowRY", value: 0.45, blend: "add" },
      { parameter: "ParamBrowLAngle", value: -0.75, blend: "add" },
      { parameter: "ParamBrowRAngle", value: 0.75, blend: "add" },
      { parameter: "ParamMouthForm", value: -0.85, blend: "add" },
      { parameter: "ParamEyeBallX", value: 0.9, blend: "add" },
      { parameter: "ParamEyeBallY", value: -0.35, blend: "add" },
      { parameter: "ParamAngleX", value: -5, blend: "add" },
    ],
  };
  // ---- post-process: arms in the Bounce motion (stage 3d) ----
  // The generated Bounce (はしゃぐ) clip only moves BodyAngleY /
  // AngleY, which leaves the newly separated arms hanging limp
  // through the cheering bounce. Add matching arm-swing curves: both
  // arms rise with each bounce peak (the clip's BodyAngleY peaks at
  // t=0.15 / 0.45), dip between, and settle back to rest by the end.
  // Sign verified visually after the rig (positive ParamArm raises
  // the arm outward/up, per the generator's fold-check poses).
  // (Peak = the parameter's declared max, 32; more would just clamp.)
  const ARM_BOUNCE_KEYS = [[0, 0], [0.15, 32], [0.3, 22], [0.45, 32], [0.6, 22], [1, 0]];
  const modelB = JSON.parse(fs.readFileSync(outputPath, "utf8"));
  for (const clip of modelB.motions?.Bounce ?? []) {
    for (const parameter of ["ParamArmL", "ParamArmR"]) {
      clip.curves = (clip.curves ?? []).filter((c) => c.parameter !== parameter);
      clip.curves.push({ parameter, keys: ARM_BOUNCE_KEYS.map((k) => [...k]) });
    }
    console.log("bounce arm curves:", JSON.stringify(clip.curves.map((c) => c.parameter)));
  }
  fs.writeFileSync(outputPath, JSON.stringify(modelB));

  const model2 = JSON.parse(fs.readFileSync(outputPath, "utf8"));
  for (const expr of model2.expressions ?? []) {
    const tuning = EXPRESSION_TUNING[expr.id];
    if (!tuning) continue;
    for (const entry of tuning) {
      const existing = expr.parameters.find((p) => p.parameter === entry.parameter);
      if (existing) {
        existing.value = entry.value;
        existing.blend = entry.blend;
      } else {
        expr.parameters.push({ ...entry });
      }
    }
    console.log("expression tuning:", expr.id, JSON.stringify(expr.parameters));
  }
  fs.writeFileSync(outputPath, JSON.stringify(model2));

  // ---- post-process: expression-diff overlays (stage 4) ----
  // Three new 0..1 parameters drive the overlay parts' opacity; the
  // angry / nervous / sad expression definitions set them (overwrite
  // to 1) so the existing expression buttons and cue.json pick the
  // diffs up with no viewer change. Troubled maps onto "nervous".
  // Opacity bindings multiply, which composes the crossfades:
  // - each overlay fades in on its ParamExpr*;
  // - eyelid overlays also fade OUT on blink (x ParamEyeLOpen; the
  //   blink is synchronized, one eye's parameter is enough) so the
  //   closed lash takes over;
  // - mouth overlays also fade out as the mouth opens (x complement
  //   of ParamMouthOpenY) so lip-sync / laugh win over the diff;
  // - the original brows and mouth fade out under ANY active diff
  //   (product of the three complements).
  // Sad's EyeOpen squash is eased 0.55 -> 0.75: the droopy lid now
  // carries the expression, and both together over-close the eyes.
  const model3 = JSON.parse(fs.readFileSync(outputPath, "utf8"));
  for (const [id, name] of [
    ["ParamExprAngry", "Expression Angry Diff"],
    ["ParamExprTroubled", "Expression Troubled Diff"],
    ["ParamExprSad", "Expression Sad Diff"],
  ]) {
    if (!model3.parameters.some((p) => p.id === id)) {
      model3.parameters.push({ id, name, min: 0, max: 1, default: 0 });
    }
  }
  const EXPR_PARAMS = ["ParamExprAngry", "ParamExprTroubled", "ParamExprSad"];
  const fadeIn = (parameter) => ({ parameter, channel: "opacity", from: 0, to: 1 });
  const fadeOut = (parameter) => ({ parameter, channel: "opacity", from: 1, to: 0 });
  const EXPR_BINDINGS = {
    expr_angry_brow_L: [fadeIn("ParamExprAngry")],
    expr_angry_brow_R: [fadeIn("ParamExprAngry")],
    expr_angry_mouth: [fadeIn("ParamExprAngry"), fadeOut("ParamMouthOpenY")],
    expr_angry_lid_L: [fadeIn("ParamExprAngry"), fadeIn("ParamEyeLOpen")],
    expr_angry_lid_R: [fadeIn("ParamExprAngry"), fadeIn("ParamEyeLOpen")],
    expr_troubled_brow_L: [fadeIn("ParamExprTroubled")],
    expr_troubled_brow_R: [fadeIn("ParamExprTroubled")],
    expr_troubled_mouth: [fadeIn("ParamExprTroubled"), fadeOut("ParamMouthOpenY")],
    expr_troubled_lid_L: [fadeIn("ParamExprTroubled"), fadeIn("ParamEyeLOpen")],
    expr_troubled_lid_R: [fadeIn("ParamExprTroubled"), fadeIn("ParamEyeLOpen")],
    expr_sad_brow_L: [fadeIn("ParamExprSad")],
    expr_sad_brow_R: [fadeIn("ParamExprSad")],
    expr_sad_mouth: [fadeIn("ParamExprSad"), fadeOut("ParamMouthOpenY")],
    expr_sad_lid_L: [fadeIn("ParamExprSad"), fadeIn("ParamEyeLOpen")],
    expr_sad_lid_R: [fadeIn("ParamExprSad"), fadeIn("ParamEyeLOpen")],
    brow_L: EXPR_PARAMS.map(fadeOut),
    brow_R: EXPR_PARAMS.map(fadeOut),
    mouth: EXPR_PARAMS.map(fadeOut),
  };
  for (const part of model3.parts) {
    const bindings = EXPR_BINDINGS[part.id];
    if (!bindings) continue;
    part.bindings = (part.bindings ?? []).filter(
      (b) => !(b.channel === "opacity" && EXPR_PARAMS.includes(b.parameter)),
    );
    part.bindings.push(...bindings);
    console.log("expr opacity patch:", part.id, JSON.stringify(bindings));
  }
  const EXPR_DIFF = {
    angry: "ParamExprAngry",
    nervous: "ParamExprTroubled",
    sad: "ParamExprSad",
  };
  for (const expr of model3.expressions ?? []) {
    const parameter = EXPR_DIFF[expr.id];
    if (!parameter) continue;
    const existing = expr.parameters.find((p) => p.parameter === parameter);
    if (existing) {
      existing.value = 1;
      existing.blend = "overwrite";
    } else {
      expr.parameters.push({ parameter, value: 1, blend: "overwrite" });
    }
    if (expr.id === "sad") {
      for (const p of expr.parameters) {
        if (p.parameter === "ParamEyeLOpen" || p.parameter === "ParamEyeROpen") p.value = 0.75;
      }
    }
    console.log("expr diff:", expr.id, JSON.stringify(expr.parameters));
  }
  fs.writeFileSync(outputPath, JSON.stringify(model3));

  // ---- post-process: hand shapes + arm poses (stage 5) ----
  // Ten new 0..1 parameters drive the overlay parts' opacity. The
  // viewer host owns their values (buttons / cue.json / voice-line
  // fields, eased in the frame loop); no expression sets them.
  // Opacity bindings multiply, which composes the crossfades:
  // - each hand variant fades in on its ParamHand*, out under a pose;
  // - the default hand fades out under any variant of its side or a
  //   pose (product of complements);
  // - pose layers fade in on their ParamPose*;
  // - the generated arm parts (upper/elbow/forearm, both sides) fade
  //   out under either pose.
  const model4 = JSON.parse(fs.readFileSync(outputPath, "utf8"));
  const HAND_SHAPES = ["Point", "Fist", "Peace", "Open"];
  const handParam = (shape, side) => `ParamHand${shape}${side}`;
  const POSE_PARAMS = ["ParamPoseCrossed", "ParamPoseHips"];
  for (const side of ["L", "R"]) {
    for (const shape of HAND_SHAPES) {
      const id = handParam(shape, side);
      if (!model4.parameters.some((p) => p.id === id)) {
        model4.parameters.push({ id, name: `Hand ${shape} ${side}`, min: 0, max: 1, default: 0 });
      }
    }
  }
  for (const [id, name] of [["ParamPoseCrossed", "Pose Crossed Arms"], ["ParamPoseHips", "Pose Hands On Hips"]]) {
    if (!model4.parameters.some((p) => p.id === id)) {
      model4.parameters.push({ id, name, min: 0, max: 1, default: 0 });
    }
  }
  const HAND_PARAMS = ["L", "R"].flatMap((side) => HAND_SHAPES.map((shape) => handParam(shape, side)));
  const HAND_BINDINGS = {};
  for (const side of ["L", "R"]) {
    for (const shape of HAND_SHAPES) {
      HAND_BINDINGS[`hand_${shape.toLowerCase()}_${side}`] = [
        fadeIn(handParam(shape, side)),
        ...POSE_PARAMS.map(fadeOut),
      ];
    }
    HAND_BINDINGS[`hand_default_${side}`] = [
      ...HAND_SHAPES.map((shape) => fadeOut(handParam(shape, side))),
      ...POSE_PARAMS.map(fadeOut),
    ];
  }
  HAND_BINDINGS.arms_crossed = [fadeIn("ParamPoseCrossed")];
  HAND_BINDINGS.arms_hips = [fadeIn("ParamPoseHips")];
  for (const partId of ["arm_L", "elbow_L", "forearm_L", "arm_R", "elbow_R", "forearm_R"]) {
    HAND_BINDINGS[partId] = POSE_PARAMS.map(fadeOut);
  }
  for (const part of model4.parts) {
    const bindings = HAND_BINDINGS[part.id];
    if (!bindings) continue;
    part.bindings = (part.bindings ?? []).filter(
      (b) => !(b.channel === "opacity" && (HAND_PARAMS.includes(b.parameter) || POSE_PARAMS.includes(b.parameter))),
    );
    part.bindings.push(...bindings);
    console.log("hand opacity patch:", part.id, JSON.stringify(bindings));
  }
// ---- post-process: wrist joint + composition shift (stage 5b) ----
  // Lattice bakes are per-parameter additive, so shoulder+elbow
  // rotations do not compose: at Arm32+Elbow60 the hand landed far
  // from the cuff. Two host-driven correction parameters per side,
  // written here as manual warps (bakes cannot name parameters the
  // generator did not declare):
  // - ParamHandShiftX/Y{side}: uniform translation (canvas px). The
  //   viewer computes the exact composition error at the wrist from
  //   the measured pivots and writes it every frame.
  // - ParamWrist{side}: rotation of the hand about the wrist point
  //   (canvas degrees), so the hand is not rigidly fixed to the
  //   forearm angle; the viewer counter-rotates half the elbow bend.
  // Warp offsets are per-vertex, normalized by part width/height,
  // dy sign flipped (model space is y-up, canvas y-down). Vertex
  // canvas position: x = transform.x + canvas.w/2 + vx*width,
  // y = canvas.h/2 - transform.y - vy*height.
  const WRIST = { L: [560, 665], R: [145, 665] };
  for (const side of ["L", "R"]) {
    for (const [id, name, min, max] of [
      [`ParamWrist${side}`, `Wrist ${side}`, -60, 60],
      [`ParamHandShiftX${side}`, `Hand Shift X ${side}`, -160, 160],
      [`ParamHandShiftY${side}`, `Hand Shift Y ${side}`, -160, 160],
    ]) {
      if (!model4.parameters.some((p) => p.id === id)) {
        model4.parameters.push({ id, name, min, max, default: 0 });
      }
    }
  }
  const zeroOffsets = (n) => new Array(n * 2).fill(0);
  for (const part of model4.parts) {
    const m = part.id.match(/^hand_(default|point|fist|peace|open)_([LR])$/);
    if (!m) continue;
    const side = m[2];
    const [wx, wy] = WRIST[side];
    const verts = part.mesh.vertices;
    const n = verts.length / 2;
    const canvasPos = (i) => [
      part.transform.x + model4.canvas.width / 2 + verts[i * 2] * part.width,
      model4.canvas.height / 2 - part.transform.y - verts[i * 2 + 1] * part.height,
    ];
    const shiftWarp = (param, axis) => ({
      parameter: param,
      keyforms: [-160, 0, 160].map((v) => ({
        value: v,
        offsets: Array.from({ length: n }, () =>
          axis === "x" ? [v / part.width, 0] : [0, -v / part.height],
        ).flat(),
      })),
    });
    const wristWarp = {
      parameter: `ParamWrist${side}`,
      keyforms: [-60, 0, 60].map((deg) => {
        if (deg === 0) return { value: 0, offsets: zeroOffsets(n) };
        const t = (deg * Math.PI) / 180;
        const cos = Math.cos(t);
        const sin = Math.sin(t);
        const offsets = [];
        for (let i = 0; i < n; i++) {
          const [px, py] = canvasPos(i);
          const dx = px - wx;
          const dy = py - wy;
          const rx = cos * dx - sin * dy;
          const ry = sin * dx + cos * dy;
          offsets.push((rx - dx) / part.width, -(ry - dy) / part.height);
        }
        return { value: deg, offsets };
      }),
    };
    part.warps = (part.warps ?? []).filter(
      (w) => ![`ParamWrist${side}`, `ParamHandShiftX${side}`, `ParamHandShiftY${side}`].includes(w.parameter),
    );
    part.warps.push(wristWarp, shiftWarp(`ParamHandShiftX${side}`, "x"), shiftWarp(`ParamHandShiftY${side}`, "y"));
    console.log("wrist/shift warps:", part.id);
  }
  fs.writeFileSync(outputPath, JSON.stringify(model4));
}
