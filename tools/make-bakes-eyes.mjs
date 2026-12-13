// Extend tools/bakes.json with lattice bakes for the eye_closed custom
// parts (stage 2), following the make-bakes.mjs procedure: every stop is
// the anchor's TOTAL displacement field for that parameter alone, sampled
// on the part's lattice with probeRig.
//
// The anchor is the FACE, not the eye (see rig.mjs): at EyeOpen=0 the
// eye squashes ~14 px away from the tie, which the custom-parts gate
// reads as TIE / SLIDE / EXPOSED failures, while the face — which a
// closed lid physically rides — does not move on EyeOpen. The bakes
// therefore chase the face's total field at the eye's location.
// - EyeOpen is deliberately NOT baked: the closed lash must stay put
//   while the open eye squashes shut; visibility is the opacity
//   crossfade added in rig.mjs.
// Existing targets (tails / headset) are preserved verbatim.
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

const CASES = [
  { id: "eye_closed_L", anchor: "face", box: { x: 368, y: 195, w: 49, h: 20 } },
  { id: "eye_closed_R", anchor: "face", box: { x: 287, y: 197, w: 49, h: 20 } },
];
const COLS = 2;
const ROWS = 2;

function latticePts(box) {
  const pts = [];
  for (let j = 0; j <= ROWS; j++)
    for (let i = 0; i <= COLS; i++)
      pts.push([box.x + (box.w / COLS) * i, box.y + (box.h / ROWS) * j]);
  return pts;
}

const targets = [];
for (const c of CASES) {
  const pts = latticePts(c.box);
  for (const param of ["ParamAngleX", "ParamAngleY"]) {
    const stops = {};
    for (const v of [-30, 30]) {
      const field = await disp(c.anchor, pts, { [param]: v });
      stops[String(v)] = field.map((d) => {
        if (!d) throw new Error(`probe null at ${c.anchor} pose ${param}=${v}`);
        return [round2(d[0]), round2(d[1])];
      });
    }
    targets.push({
      id: `${c.id}-${param === "ParamAngleX" ? "anglex" : "angley"}`,
      param,
      parts: [c.id],
      box: c.box,
      grid: { cols: COLS, rows: ROWS },
      stops,
      why: `Ride the face's total ${param} field at the eye's location: the head-motion field the headDeformer-only custom part lacks.`,
    });
  }
}

const bakesPath = path.join(projectDir, "tools", "bakes.json");
const bakes = JSON.parse(fs.readFileSync(bakesPath, "utf8"));
bakes.targets = bakes.targets.filter((t) => !t.parts.some((p) => p.startsWith("eye_closed")));
bakes.targets.push(...targets);
fs.writeFileSync(bakesPath, JSON.stringify(bakes, null, 1));
console.log("bakes.json now has", bakes.targets.length, "targets:", bakes.targets.map((t) => t.id).join(", "));
