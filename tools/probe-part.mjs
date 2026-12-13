// Compare each custom part's own displacement against its anchor's at the
// same canvas points, per single-parameter pose: the gap the bakes must close.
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
  ["BodyX+10", { ParamBodyAngleX: 10 }],
  ["BodyX-10", { ParamBodyAngleX: -10 }],
  ["BodyY+10", { ParamBodyAngleY: 10 }],
  ["BodyZ+10", { ParamBodyAngleZ: 10 }],
  ["BodyZ-10", { ParamBodyAngleZ: -10 }],
];

const CASES = [
  { part: "hair_tail_L", anchor: "hair_back", points: [[472, 72], [495, 300], [495, 600], [495, 900]] },
  { part: "hair_tail_R", anchor: "hair_back", points: [[232, 72], [210, 300], [210, 600], [210, 900]] },
  { part: "headset_neck", anchor: "face", points: [[352, 302], [330, 350], [375, 350], [352, 420]] },
];

for (const c of CASES) {
  console.log(`== ${c.part} (anchor ${c.anchor}) ==`);
  for (const [name, pose] of POSES) {
    const own = await disp(c.part, c.points, pose);
    const anc = await disp(c.anchor, c.points, pose);
    const fmt = (pts) => pts.map((d) => (d ? `${d[0].toFixed(1)},${d[1].toFixed(1)}` : "null")).join(" | ");
    console.log(` ${name}\n   own:    ${fmt(own)}\n   anchor: ${fmt(anc)}`);
  }
}
