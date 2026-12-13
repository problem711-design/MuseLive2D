// Extend tools/bakes.json with lattice bakes for the hand-shape and
// arm-pose custom parts (stage 5). Same procedure as
// make-bakes-expr.mjs: every stop is the anchor field's total
// displacement for that parameter alone, sampled on the part's
// lattice with probeRig.
// - Hand parts (default + point/fist/peace/open, per side) chase the
//   FOREARM part's field: the wrist rides the shoulder swing and
//   elbow bend, plus head/body/breath motion. The original hand was
//   split out of the arm layer (arm_L.png / arm_R.png are handless
//   now; hand_default_L/R carry the original cuff+hand), so every
//   hand shape is an interchangeable overlay at the same wrist.
// - Arm-pose parts (crossed / hands-on-hips) chase the BODY field;
//   the original arm parts fade out while a pose is active
//   (opacity bindings in rig.mjs).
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

const HEAD_BODY = [
  ["ParamAngleX", [-30, 30]],
  ["ParamAngleY", [-30, 30]],
  ["ParamAngleZ", [-30, 30]],
  ["ParamBodyAngleX", [-10, 10]],
  ["ParamBodyAngleY", [-10, 10]],
  ["ParamBodyAngleZ", [-10, 10]],
  ["ParamBreath", [1]],
];

// Boxes are the layers' measured content bboxes (704x1408 canvas).
const HAND_BOX = {
  L: { x: 513, y: 629, w: 150, h: 136 },
  R: { x: 43, y: 629, w: 150, h: 137 },
};
const CASES = [];
for (const side of ["L", "R"]) {
  for (const shape of ["default", "point", "fist", "peace", "open"]) {
    CASES.push({
      id: `hand_${shape}_${side}`,
      field: `forearm_${side}`,
      box: HAND_BOX[side],
      cols: 4,
      rows: 4,
      params: [
        [`ParamArm${side}`, [-8, 32]],
        [`ParamElbow${side}`, [-10, 90]],
        ...HEAD_BODY,
      ],
    });
  }
}
CASES.push(
  { id: "arms_crossed", field: "body", box: { x: 196, y: 313, w: 312, h: 256 }, cols: 6, rows: 4, params: HEAD_BODY },
  { id: "arms_hips", field: "body", box: { x: 114, y: 320, w: 476, h: 354 }, cols: 6, rows: 4, params: HEAD_BODY },
);

function latticePts(box, cols, rows) {
  const pts = [];
  for (let j = 0; j <= rows; j++)
    for (let i = 0; i <= cols; i++)
      pts.push([box.x + (box.w / cols) * i, box.y + (box.h / rows) * j]);
  return pts;
}

// The hand extends past the forearm mesh, where probeRig returns
// null. The forearm field there is a rigid rotation (shoulder/elbow),
// so sample a dense grid, fit an affine transform from the covered
// points, and extrapolate the lattice stops from it. Same fallback
// covers pose-arm corners outside the body mesh.
function fitAffine(samples) {
  // samples: [x, y, dx, dy][] -> [a,b,c,d,e,f] with dx=a*x+b*y+c, dy=d*x+e*y+f
  const n = samples.length;
  let sx=0, sy=0, sxx=0, sxy=0, syy=0, sdx=0, sdy=0, sxdx=0, sydx=0, sxdy=0, sydy=0;
  for (const [x,y,dx,dy] of samples) {
    sx+=x; sy+=y; sxx+=x*x; sxy+=x*y; syy+=y*y;
    sdx+=dx; sdy+=dy; sxdx+=x*dx; sydx+=y*dx; sxdy+=x*dy; sydy+=y*dy;
  }
  const M = [[sxx,sxy,sx],[sxy,syy,sy],[sx,sy,n]];
  const solve = (rhs) => {
    const A = M.map((row,i)=>[...row, rhs[i]]);
    for (let i=0;i<3;i++) {
      let piv=i;
      for (let r=i+1;r<3;r++) if (Math.abs(A[r][i])>Math.abs(A[piv][i])) piv=r;
      [A[i],A[piv]]=[A[piv],A[i]];
      for (let r=0;r<3;r++) {
        if (r===i) continue;
        const f=A[r][i]/A[i][i];
        for (let cc=i;cc<4;cc++) A[r][cc]-=f*A[i][cc];
      }
    }
    return [A[0][3]/A[0][0], A[1][3]/A[1][1], A[2][3]/A[2][2]];
  };
  const [a,b,c] = solve([sxdx,sydx,sdx]);
  const [d,e,f] = solve([sxdy,sydy,sdy]);
  return [a,b,c,d,e,f];
}

async function fieldStops(c, pts, param, v) {
  const direct = await disp(c.field, pts, { [param]: v });
  if (direct.every((d) => d)) return direct.map((d) => [round2(d[0]), round2(d[1])]);
  const grid = [];
  const N = 16;
  for (let j = 0; j <= N; j++)
    for (let i = 0; i <= N; i++)
      grid.push([c.box.x + (c.box.w / N) * i, c.box.y + (c.box.h / N) * j]);
  const sampled = await disp(c.field, grid, { [param]: v });
  const samples = [];
  grid.forEach(([x, y], i) => { if (sampled[i]) samples.push([x, y, sampled[i][0], sampled[i][1]]); });
  if (samples.length < 6) throw new Error(`too few covered points at ${c.field} pose ${param}=${v}`);
  const [a,b,cc,d,e,f] = fitAffine(samples);
  return pts.map(([x, y], i) =>
    direct[i] ? [round2(direct[i][0]), round2(direct[i][1])]
              : [round2(a*x + b*y + cc), round2(d*x + e*y + f)]);
}

const targets = [];
for (const c of CASES) {
  const pts = latticePts(c.box, c.cols, c.rows);
  for (const [param, values] of c.params) {
    const stops = {};
    for (const v of values) {
      stops[String(v)] = await fieldStops(c, pts, param, v);
    }
    targets.push({
      id: `${c.id}-${param.replace("Param", "").toLowerCase()}`,
      param,
      parts: [c.id],
      box: c.box,
      grid: { cols: c.cols, rows: c.rows },
      stops,
      why: `Ride the ${c.field} total ${param} field at the part's location.`,
    });
  }
}

const bakesPath = path.join(projectDir, "tools", "bakes.json");
const bakes = JSON.parse(fs.readFileSync(bakesPath, "utf8"));
bakes.targets = bakes.targets.filter(
  (t) => !t.parts.some((p) => p.startsWith("hand_") || p.startsWith("arms_")),
);
bakes.targets.push(...targets);
fs.writeFileSync(bakesPath, JSON.stringify(bakes, null, 1));
console.log("bakes.json now has", bakes.targets.length, "targets");
