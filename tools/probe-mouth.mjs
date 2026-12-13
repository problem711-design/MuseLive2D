// Probe the FACE anchor's total displacement field at the mouth_open
// lattice, per single-parameter pose: which parameters actually move
// the face at the mouth's location (and therefore need bakes for the
// mouth_open custom part), and which leave it alone (MouthOpenY /
// MouthForm must NOT be chased — the open mouth is already open, and
// the smile corner-raise belongs to the normal mouth only).
import { probeRig } from "@ikijs/mcp";

const modelPath = "work/model-probe.iki";

async function disp(part, points, pose) {
  const r = await probeRig({ modelPath, queries: [{ op: "displacement", part, points, pose }] });
  if (!r.ok) throw new Error(r.error);
  return r.results[0].points;
}

const BOX = { x: 331, y: 245, w: 42, h: 30 };
const COLS = 2;
const ROWS = 2;
const pts = [];
for (let j = 0; j <= ROWS; j++)
  for (let i = 0; i <= COLS; i++)
    pts.push([BOX.x + (BOX.w / COLS) * i, BOX.y + (BOX.h / ROWS) * j]);

const POSES = [
  ["AngleX+30", { ParamAngleX: 30 }],
  ["AngleX-30", { ParamAngleX: -30 }],
  ["AngleY+30", { ParamAngleY: 30 }],
  ["AngleY-30", { ParamAngleY: -30 }],
  ["AngleZ+30", { ParamAngleZ: 30 }],
  ["AngleZ-30", { ParamAngleZ: -30 }],
  ["Breath1", { ParamBreath: 1 }],
  ["MouthOpenY1", { ParamMouthOpenY: 1 }],
  ["MouthForm+1", { ParamMouthForm: 1 }],
  ["MouthForm-1", { ParamMouthForm: -1 }],
];

for (const [name, pose] of POSES) {
  const field = await disp("face", pts, pose);
  const fmt = field.map((d) => (d ? `${d[0].toFixed(2)},${d[1].toFixed(2)}` : "null")).join(" | ");
  const max = Math.max(...field.map((d) => (d ? Math.hypot(d[0], d[1]) : NaN)));
  console.log(`${name} maxAbs ${max.toFixed(2)}\n   ${fmt}`);
}
