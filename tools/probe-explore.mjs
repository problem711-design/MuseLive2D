// Explore how the anchor parts (hair_back / face) displace under single
// parameters, to design bakes for the custom parts.
import { probeRig } from "@ikijs/mcp";

const modelPath = "public/model-custom.iki";

async function disp(part, points, pose) {
  const r = await probeRig({ modelPath, queries: [{ op: "displacement", part, points, pose }] });
  if (!r.ok) throw new Error(r.error);
  return r.results[0].points;
}

const POSES = [
  ["AngleX+30", { ParamAngleX: 30 }],
  ["AngleX-30", { ParamAngleX: -30 }],
  ["AngleY+30", { ParamAngleY: 30 }],
  ["AngleY-30", { ParamAngleY: -30 }],
  ["AngleZ+30", { ParamAngleZ: 30 }],
  ["AngleZ-30", { ParamAngleZ: -30 }],
  ["Breath1", { ParamBreath: 1 }],
  ["BackSway+20", { ParamHairBackSway: 20 }],
  ["BackSway-20", { ParamHairBackSway: -20 }],
  ["SwayX+20", { ParamHairSwayX: 20 }],
  ["BodyX+10", { ParamBodyAngleX: 10 }],
  ["BodyZ+10", { ParamBodyAngleZ: 10 }],
];

// hair_back field on a grid covering the tail boxes' upper region + below
const xs = [180, 260, 340, 420, 500];
const ys = [60, 150, 250, 350, 450, 550];
const grid = [];
for (const y of ys) for (const x of xs) grid.push([x, y]);
console.log("== hair_back displacement (dx,dy) ==");
for (const [name, pose] of POSES) {
  const pts = await disp("hair_back", grid, pose);
  console.log("--", name);
  ys.forEach((y, j) => {
    const row = xs.map((x, i) => {
      const d = pts[j * xs.length + i];
      return d ? `${d[0].toFixed(1)},${d[1].toFixed(1)}` : "null";
    });
    console.log("  y=" + y, row.join(" | "));
  });
}

// tie points specifically
console.log("== tie neighbourhoods ==");
const tiePts = {
  hair_back: [[472, 72], [232, 72], [467, 67], [477, 77], [227, 67], [237, 77]],
  face: [[352, 302], [347, 297], [357, 307], [352, 290], [352, 315]],
};
for (const [part, points] of Object.entries(tiePts)) {
  console.log("-- part", part);
  for (const [name, pose] of POSES) {
    const pts = await disp(part, points, pose);
    console.log("  ", name, pts.map((d) => (d ? `${d[0].toFixed(2)},${d[1].toFixed(2)}` : "null")).join(" | "));
  }
}
