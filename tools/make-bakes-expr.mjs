// Extend tools/bakes.json with lattice bakes for the expression-diff
// custom parts (stage 4): brow / mouth / eyelid overlays for angry,
// troubled (nervous) and sad, extracted by Nano Banana 3 from the
// original illustration. Same procedure as make-bakes-eyes.mjs: every
// stop is the FACE anchor's total displacement field for that
// parameter alone, sampled on the part's lattice with probeRig, so the
// overlays ride the head turn exactly where the face paint goes.
// Visibility is opacity bindings added in rig.mjs; EyeOpen is
// deliberately NOT baked (the eyelid overlay fades out on blink via
// its opacity binding instead of following the eye squash).
// Existing targets are preserved verbatim.
import { probeRig } from "@ikijs/mcp";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const projectDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const modelPath = "work/model-probe.iki";

async function disp(part, points, pose) {
  const r = await probeRig({ modelPath, queries: [{ op: "displacement", part, points, pose }] });
  if (!r.ok) throw new Error(r.error);
  return r.results[0].points;
}

const round2 = (v) => Math.round(v * 100) / 100;

// Boxes are the layers' measured content bboxes (704x1408 canvas).
const CASES = [
  { id: "expr_angry_brow_L", box: { x: 363, y: 174, w: 48, h: 21 }, cols: 4, rows: 4 },
  { id: "expr_angry_brow_R", box: { x: 293, y: 174, w: 48, h: 21 }, cols: 4, rows: 4 },
  { id: "expr_angry_lid_L", box: { x: 364, y: 173, w: 61, h: 44 }, cols: 4, rows: 4 },
  { id: "expr_angry_lid_R", box: { x: 279, y: 173, w: 60, h: 44 }, cols: 4, rows: 4 },
  { id: "expr_angry_mouth", box: { x: 335, y: 255, w: 34, h: 4 }, cols: 4, rows: 4 },
  { id: "expr_troubled_brow_L", box: { x: 369, y: 163, w: 46, h: 16 }, cols: 4, rows: 4 },
  { id: "expr_troubled_brow_R", box: { x: 289, y: 162, w: 46, h: 17 }, cols: 4, rows: 4 },
  { id: "expr_troubled_lid_L", box: { x: 368, y: 180, w: 53, h: 37 }, cols: 4, rows: 4 },
  { id: "expr_troubled_lid_R", box: { x: 284, y: 180, w: 53, h: 37 }, cols: 4, rows: 4 },
  { id: "expr_troubled_mouth", box: { x: 337, y: 256, w: 31, h: 5 }, cols: 4, rows: 4 },
  { id: "expr_sad_brow_L", box: { x: 370, y: 166, w: 48, h: 15 }, cols: 4, rows: 4 },
  { id: "expr_sad_brow_R", box: { x: 286, y: 165, w: 48, h: 16 }, cols: 4, rows: 4 },
  { id: "expr_sad_lid_L", box: { x: 368, y: 180, w: 53, h: 37 }, cols: 4, rows: 4 },
  { id: "expr_sad_lid_R", box: { x: 284, y: 180, w: 53, h: 37 }, cols: 4, rows: 4 },
  { id: "expr_sad_mouth", box: { x: 340, y: 256, w: 24, h: 5 }, cols: 4, rows: 4 },
];

function latticePts(box, cols, rows) {
  const pts = [];
  for (let j = 0; j <= rows; j++)
    for (let i = 0; i <= cols; i++)
      pts.push([box.x + (box.w / cols) * i, box.y + (box.h / rows) * j]);
  return pts;
}

const targets = [];
for (const c of CASES) {
  const pts = latticePts(c.box, c.cols, c.rows);
  for (const param of ["ParamAngleX", "ParamAngleY", "ParamAngleZ", "ParamBreath"]) {
    const stops = {};
    for (const v of param === "ParamBreath" ? [1] : [-30, 30]) {
      const field = await disp("face", pts, { [param]: v });
      stops[String(v)] = field.map((d) => {
        if (!d) throw new Error(`probe null at face pose ${param}=${v}`);
        return [round2(d[0]), round2(d[1])];
      });
    }
    targets.push({
      id: `${c.id}-${param.replace("Param", "").toLowerCase()}`,
      param,
      parts: [c.id],
      box: c.box,
      grid: { cols: c.cols, rows: c.rows },
      stops,
      why: `Ride the face's total ${param} field at the expression overlay's location.`,
    });
  }
}

const bakesPath = path.join(projectDir, "tools", "bakes.json");
const bakes = JSON.parse(fs.readFileSync(bakesPath, "utf8"));
bakes.targets = bakes.targets.filter((t) => !t.parts.some((p) => p.startsWith("expr_")));
bakes.targets.push(...targets);
fs.writeFileSync(bakesPath, JSON.stringify(bakes, null, 1));
console.log("bakes.json now has", bakes.targets.length, "targets:", bakes.targets.map((t) => t.id).join(", "));
