// Compare the eye_closed custom parts' own displacement against their
// eye anchors' at the same canvas points, per single-parameter pose:
// the gap the eye_closed bakes must close. Mirrors probe-part.mjs.
import { probeRig } from "@ikijs/mcp";

const modelPath = "work/model-probe.iki";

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
  ["EyeOpen0", null], // special-cased below (L and R separately)
];

const CASES = [
  { part: "eye_closed_L", anchor: "face", points: [[372, 199], [393, 199], [414, 199], [372, 210], [393, 210], [414, 210]] },
  { part: "eye_closed_R", anchor: "face", points: [[291, 201], [312, 201], [333, 201], [291, 212], [312, 212], [333, 212]] },
];

for (const c of CASES) {
  console.log(`== ${c.part} (anchor ${c.anchor}) ==`);
  for (const [name, pose] of POSES) {
    const p = pose ?? (c.anchor === "eye_L" ? { ParamEyeLOpen: 0 } : { ParamEyeROpen: 0 });
    const own = await disp(c.part, c.points, p);
    const anc = await disp(c.anchor, c.points, p);
    const fmt = (pts) => pts.map((d) => (d ? `${d[0].toFixed(1)},${d[1].toFixed(1)}` : "null")).join(" | ");
    const gap = own.map((d, i) => (d && anc[i] ? Math.hypot(d[0] - anc[i][0], d[1] - anc[i][1]) : NaN));
    console.log(` ${name} maxgap ${Math.max(...gap).toFixed(2)}\n   own:    ${fmt(own)}\n   anchor: ${fmt(anc)}`);
  }
}
