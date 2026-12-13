// Build tools/bakes.json: lattice bakes that make the custom parts land
// where their anchors land. Every stop is the anchor's TOTAL displacement
// field for that parameter alone, sampled off the rigged model with
// probeRig (the workflow @ikijs/editor's BakeTarget documents).
//
// Field facts measured on public/model-custom.iki (see probe-explore /
// probe-part output):
// - tails vs hair_back: AngleZ, Breath and BodyAngle* already match exactly
//   (shared deformer stack) -> no bake. AngleX (own +-2.4 vs anchor +-5.4)
//   and AngleY (own 0 vs anchor -2.4/+4.4) are uniform translations ->
//   uniform stops. ParamHairBackSway grows with y on hair_back and is 0 on
//   the tails -> bake the anchor's dx(y) curve, extended below hair_back's
//   box with its last slope (a longer tail sways further), capped.
// - headset vs face: AngleX and AngleZ differ at the tie; Breath differs by
//   0.8 px. The face's mesh ends at the chin (y~338); below it the headset
//   lies on the chest, so the lower lattice rows take the body's field.
import { probeRig } from "@ikijs/mcp";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const projectDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const modelPath = "public/model-custom.iki";

async function disp(part, points, pose) {
  const r = await probeRig({ modelPath, queries: [{ op: "displacement", part, points, pose }] });
  if (!r.ok) throw new Error(r.error);
  return r.results[0].points;
}

// Bilinear sample of a probed grid. xs/ys ascending; grid[j][i] = [dx,dy] at
// (xs[i], ys[j]); points outside clamp to the edge.
function sampler(xs, ys, grid) {
  return (x, y) => {
    const cx = Math.min(Math.max(x, xs[0]), xs[xs.length - 1]);
    const cy = Math.min(Math.max(y, ys[0]), ys[ys.length - 1]);
    let i = 0;
    while (i < xs.length - 2 && xs[i + 1] < cx) i++;
    let j = 0;
    while (j < ys.length - 2 && ys[j + 1] < cy) j++;
    const fx = (cx - xs[i]) / (xs[i + 1] - xs[i]);
    const fy = (cy - ys[j]) / (ys[j + 1] - ys[j]);
    const lerp = (a, b, t) => a + (b - a) * t;
    const dx = lerp(lerp(grid[j][i][0], grid[j][i + 1][0], fx), lerp(grid[j + 1][i][0], grid[j + 1][i + 1][0], fx), fy);
    const dy = lerp(lerp(grid[j][i][1], grid[j][i + 1][1], fx), lerp(grid[j + 1][i][1], grid[j + 1][i + 1][1], fx), fy);
    return [dx, dy];
  };
}

async function probeGrid(part, xs, ys, pose) {
  const points = [];
  for (const y of ys) for (const x of xs) points.push([x, y]);
  const pts = await disp(part, points, pose);
  const grid = [];
  ys.forEach((y, j) => {
    grid.push(xs.map((x, i) => {
      const d = pts[j * xs.length + i];
      if (!d) throw new Error(`probe null at ${part} (${x},${y}) pose ${JSON.stringify(pose)}`);
      return d;
    }));
  });
  return grid;
}

const round2 = (v) => Math.round(v * 100) / 100;

// ---------- tails: sway curve on hair_back ----------
const swayYs = [50, 100, 150, 200, 250, 300, 350, 400, 450, 500, 550, 570];
const swayPts = await disp("hair_back", swayYs.map((y) => [300, y]), { ParamHairBackSway: 20 });
const swayCurve = swayYs.map((y, i) => [y, swayPts[i][0]]); // dx at ParamHairBackSway=20
console.log("sway curve (y -> dx):", swayCurve.map(([y, d]) => `${y}:${d.toFixed(2)}`).join(" "));
const lastSlope = (swayCurve[swayCurve.length - 1][1] - swayCurve[swayCurve.length - 2][1]) / (swayCurve[swayCurve.length - 1][0] - swayCurve[swayCurve.length - 2][0]);
function swayDx(y) {
  if (y <= swayCurve[swayCurve.length - 1][0]) {
    for (let i = 0; i < swayCurve.length - 1; i++) {
      const [y0, d0] = swayCurve[i];
      const [y1, d1] = swayCurve[i + 1];
      if (y >= y0 && y <= y1) return d0 + ((d1 - d0) * (y - y0)) / (y1 - y0);
    }
    return swayCurve[0][1];
  }
  const [yl, dl] = swayCurve[swayCurve.length - 1];
  return Math.min(dl + lastSlope * (y - yl), 42);
}

function lattice(box, cols, rows, fn) {
  const pts = [];
  for (let j = 0; j <= rows; j++) {
    for (let i = 0; i <= cols; i++) {
      const x = box.x + (box.w / cols) * i;
      const y = box.y + (box.h / rows) * j;
      const [dx, dy] = fn(x, y);
      pts.push([round2(dx), round2(dy)]);
    }
  }
  return pts;
}

const targets = [];
const TAIL_BOXES = {
  hair_tail_L: { x: 411, y: 45, w: 169, h: 952 },
  hair_tail_R: { x: 125, y: 45, w: 170, h: 952 },
};
for (const [id, box] of Object.entries(TAIL_BOXES)) {
  targets.push({
    id: `${id}-anglex`,
    param: "ParamAngleX",
    parts: [id],
    box,
    grid: { cols: 2, rows: 4 },
    stops: {
      "-30": lattice(box, 2, 4, () => [-5.4, 0]),
      "30": lattice(box, 2, 4, () => [5.4, 0]),
    },
    why: "hair_back translates +-5.4 px on the turn; the unbaked tail only carries +-2.4 from the head deformer.",
  });
  targets.push({
    id: `${id}-angley`,
    param: "ParamAngleY",
    parts: [id],
    box,
    grid: { cols: 2, rows: 4 },
    stops: {
      "-30": lattice(box, 2, 4, () => [0, 4.4]),
      "30": lattice(box, 2, 4, () => [0, -2.4]),
    },
    why: "hair_back nods (0,-2.4)/(0,+4.4); the unbaked tail does not move on AngleY at all.",
  });
  targets.push({
    id: `${id}-backsway`,
    param: "ParamHairBackSway",
    parts: [id],
    box,
    grid: { cols: 2, rows: 24 },
    stops: {
      "-20": lattice(box, 2, 24, (x, y) => [-swayDx(y), 0]),
      "20": lattice(box, 2, 24, (x, y) => [swayDx(y), 0]),
    },
    why: "Ride hair_back's sway: its measured dx(y) curve, extended below its box with the last slope, capped at 42 px at the tip.",
  });
}

// ---------- headset: own field + the anchor gap, by row ----------
// The face's mesh only covers the narrow neck column, so the headset's
// total is modelled as its OWN probed field plus a per-row correction:
// the gap between the anchor and the part on the centre column (x=352) —
// face's neck rows above the chin (y<=332), the body's chest rows below
// (y>=347), blended between. The correction is small (<= ~10 px) and
// smooth, so the solved warps stay gentle.
const HS_BOX = { x: 298, y: 286, w: 122, h: 153 };
const HS_COLS = 4;
const HS_ROWS = 6;
const hsLatticePts = [];
for (let j = 0; j <= HS_ROWS; j++)
  for (let i = 0; i <= HS_COLS; i++)
    hsLatticePts.push([HS_BOX.x + (HS_BOX.w / HS_COLS) * i, HS_BOX.y + (HS_BOX.h / HS_ROWS) * j]);

async function headsetStopField(pose) {
  const own = await disp("headset_neck", hsLatticePts, pose);
  const faceColYs = [290, 302, 315, 330];
  const bodyColYs = [347, 378, 408, 437];
  const faceCol = await disp("face", faceColYs.map((y) => [352, y]), pose);
  const bodyCol = await disp("body", bodyColYs.map((y) => [352, y]), pose);
  const ownCol = await disp("headset_neck", [...faceColYs, ...bodyColYs].map((y) => [352, y]), pose);
  const gapAt = (ys, anchorCol, ownOffset) => {
    const gaps = ys.map((y, i) => [anchorCol[i][0] - ownCol[ownOffset + i][0], anchorCol[i][1] - ownCol[ownOffset + i][1]]);
    return (y) => {
      if (y <= ys[0]) return gaps[0];
      for (let i = 0; i < ys.length - 1; i++) {
        if (y <= ys[i + 1]) {
          const t = (y - ys[i]) / (ys[i + 1] - ys[i]);
          return [gaps[i][0] + (gaps[i + 1][0] - gaps[i][0]) * t, gaps[i][1] + (gaps[i + 1][1] - gaps[i][1]) * t];
        }
      }
      return gaps[gaps.length - 1];
    };
  };
  const gapFace = gapAt(faceColYs, faceCol, 0);
  const gapBody = gapAt(bodyColYs, bodyCol, faceColYs.length);
  const gap = (y) => {
    if (y <= 332) return gapFace(y);
    if (y >= 347) return gapBody(y);
    const a = gapFace(332);
    const b = gapBody(347);
    const t = (y - 332) / 15;
    return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
  };
  return hsLatticePts.map(([x, y], k) => {
    const g = gap(y);
    return [round2(own[k][0] + g[0]), round2(own[k][1] + g[1])];
  });
}
for (const [param, vPos, vNeg] of [["ParamAngleX", 30, -30], ["ParamAngleZ", 30, -30]]) {
  targets.push({
    id: `headset-${param}`,
    param,
    parts: ["headset_neck"],
    box: HS_BOX,
    grid: { cols: HS_COLS, rows: HS_ROWS },
    stops: {
      [String(vNeg)]: await headsetStopField({ [param]: vNeg }),
      [String(vPos)]: await headsetStopField({ [param]: vPos }),
    },
    why: "Own deformer field plus the measured anchor gap: the neck (face) above the chin, the chest (body) below it.",
  });
}
targets.push({
  id: "headset-breath",
  param: "ParamBreath",
  parts: ["headset_neck"],
  box: HS_BOX,
  grid: { cols: HS_COLS, rows: HS_ROWS },
  stops: { "1": await headsetStopField({ ParamBreath: 1 }) },
  why: "The face's neck rises 2.4 px on the breath; the unbaked headset only carries 1.6 px from the deformer.",
});

const bakes = { targets };
fs.writeFileSync(path.join(projectDir, "tools", "bakes.json"), JSON.stringify(bakes, null, 1));
console.log("wrote tools/bakes.json with", targets.length, "targets");
