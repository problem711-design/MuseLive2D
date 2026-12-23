// Stage-3 viewer + Stage-4 Bridge SSE integration.
import { IkiMotion, IkiPlayer } from "@ikijs/engine";
import { loadIkiModel } from "@ikijs/format";
import { initBridgeUI, type SpeakEventData } from "./bridgeClient";
import { initAvatarMotions } from "./avatarMotions";

const statusEl = document.getElementById("status") as HTMLElement;
const embedPhone =
  new URLSearchParams(window.location.search).get("embed") === "phone";
function setStatus(text: string, error = false) {
  statusEl.textContent = text;
  statusEl.classList.toggle("error", error);
}

interface OverrideDef {
  id: string;
  label: string;
  min: number;
  max: number;
  step: number;
  rest: number;
}
const OVERRIDES: OverrideDef[] = [
  { id: "ParamAngleX", label: "顔の向き X", min: -30, max: 30, step: 0.5, rest: 0 },
  { id: "ParamAngleY", label: "顔の向き Y", min: -30, max: 30, step: 0.5, rest: 0 },
  { id: "ParamAngleZ", label: "顔の傾き Z", min: -30, max: 30, step: 0.5, rest: 0 },
  { id: "ParamEyeLOpen", label: "左目の開き", min: 0, max: 1, step: 0.01, rest: 1 },
  { id: "ParamEyeROpen", label: "右目の開き", min: 0, max: 1, step: 0.01, rest: 1 },
  { id: "ParamMouthOpenY", label: "口の開き", min: 0, max: 1, step: 0.01, rest: 0 },
  { id: "ParamArmL", label: "左腕の角度", min: -8, max: 32, step: 0.5, rest: 0 },
  { id: "ParamArmR", label: "右腕の角度", min: -8, max: 32, step: 0.5, rest: 0 },
  { id: "ParamElbowL", label: "左肘の角度", min: -10, max: 90, step: 0.5, rest: 0 },
  { id: "ParamElbowR", label: "右肘の角度", min: -10, max: 90, step: 0.5, rest: 0 },
  { id: "ParamWristL", label: "左手首の角度", min: -60, max: 60, step: 1, rest: 0 },
  { id: "ParamWristR", label: "右手首の角度", min: -60, max: 60, step: 1, rest: 0 },
];
const WATCH = [
  "ParamAngleX", "ParamAngleY", "ParamAngleZ",
  "ParamEyeLOpen", "ParamEyeROpen", "ParamEyeBallX", "ParamEyeBallY",
  "ParamMouthOpenY", "ParamMouthForm",
  "ParamBrowLY", "ParamBrowRY", "ParamBrowLAngle", "ParamBrowRAngle",
  "ParamBreath", "ParamAmbientSway",
  "ParamHairSwayX", "ParamHairSwayZ", "ParamHairBackSway",
  "ParamBodyAngleX", "ParamBodyAngleY", "ParamBodyAngleZ",
  "ParamArmL", "ParamArmR", "ParamElbowL", "ParamElbowR",
];

async function main() {
  const canvas = document.getElementById("stage") as HTMLCanvasElement;
  const player = new IkiPlayer(canvas);

  const res = await fetch(`${import.meta.env.BASE_URL}model.iki`);
  if (!res.ok) throw new Error(`model.iki の取得に失敗: HTTP ${res.status}`);
  const model = loadIkiModel(await res.text());
  const loadResult = await player.load(model);
  if (loadResult.failedTextures.length > 0) {
    setStatus(`警告: ${loadResult.failedTextures.length} 件のテクスチャが読み込めませんでした`, true);
  }

  const avatarMotions = await initAvatarMotions((text, error) => setStatus(text, error));
  document.getElementById("avatar-compare")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget as HTMLButtonElement;
    const on = !document.body.classList.contains("compare");
    btn.disabled = true;
    try {
      const ok = await avatarMotions.setCompare(on);
      if (!ok) setStatus("比較相手のCubismアバターを読み込めませんでした", true);
    } finally {
      btn.disabled = false;
      btn.textContent = document.body.classList.contains("compare")
        ? "比較を閉じる"
        : "並べて比較";
    }
  });

  const motion = new IkiMotion(
    model,
    (id) => player.getParameter(id),
    (id, value) => player.setParameter(id, value),
  );

  // ---- framing: fit the whole body, computed from the canvas aspect ----
  function frame() {
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    if (w === 0 || h === 0) return;
    // UHD 620 級の内蔵GPU前提で解像度を抑える（DPR2は描画負荷が4倍）
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    const aspect = w / h;
    const mw = model.canvas.width;
    const mh = model.canvas.height;
    let vh = mh * 1.05;
    let vw = vh * aspect;
    if (vw < mw * 1.06) {
      vw = mw * 1.06;
      vh = vw / aspect;
    }
    player.setView({ x: 0, y: 0, width: vw, height: vh });
  }
  new ResizeObserver(frame).observe(canvas);
  frame();

  // ---- controls ----
  const followEl = document.getElementById("follow") as HTMLInputElement;
  const idleEl = document.getElementById("idle") as HTMLInputElement;
  const url = new URLSearchParams(location.search);
  if (url.get("bg") === "light") document.body.classList.add("light");
  document.getElementById("bg-toggle")?.addEventListener("click", () => {
    document.body.classList.toggle("light");
  });

  let gazeOn = false;
  let gazeX = 0;
  let gazeY = 0;
  let smX = 0;
  let smY = 0;
  const clamp1 = (v: number) => Math.max(-1, Math.min(1, v));
  function pointerToGaze(e: PointerEvent) {
    const r = canvas.getBoundingClientRect();
    const nx = ((e.clientX - r.left) / r.width) * 2 - 1;
    const ny = -(((e.clientY - r.top) / r.height) * 2 - 1);
    gazeX = clamp1(nx);
    gazeY = clamp1(ny);
    motion.setGazeTarget(clamp1(nx * 1.5), clamp1(ny * 1.5));
    avatarMotions.setCubismGaze(clamp1(nx), clamp1(ny));
    gazeOn = true;
  }
  window.addEventListener("pointermove", (e) => {
    if (followEl.checked) pointerToGaze(e);
  });
  window.addEventListener("pointerdown", (e) => {
    if (followEl.checked) pointerToGaze(e);
  });
  document.documentElement.addEventListener("mouseleave", () => {
    if (gazeOn) {
      motion.clearGazeTarget();
      avatarMotions.clearCubismGaze();
      gazeOn = false;
      gazeX = 0;
      gazeY = 0;
    }
  });

  // ---- expressions & motion clips (stage 2) ----
  const EXPRESSION_LABELS: Record<string, string> = {
    smile: "笑顔",
    laugh: "大笑い",
    angry: "怒り",
    sad: "悲しみ",
    surprised: "驚き",
    nervous: "緊張",
    relieved: "安堵",
  };
  const MOTION_LABELS: Record<string, string> = {
    Nod: "頷く",
    Shake: "首を振る",
    Tilt: "首をかしげる",
    Flinch: "びくっとする",
    Bounce: "はしゃぐ",
    Droop: "しょんぼり",
  };
  let currentExpression: string | null = null;
  const exprButtons = new Map<string, HTMLButtonElement>();
  const exprEl = document.getElementById("expressions") as HTMLElement;
  const normalBtn = document.createElement("button");
  normalBtn.type = "button";
  normalBtn.textContent = "通常";
  normalBtn.classList.add("selected");
  normalBtn.addEventListener("click", () => {
    avatarMotions.setCubismExpression(null);
    motion.stopExpression();
    currentExpression = null;
    refreshExpressionButtons();
  });
  exprEl.appendChild(normalBtn);
  for (const expr of model.expressions ?? []) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = EXPRESSION_LABELS[expr.id] ?? expr.id;
    btn.title = expr.description ?? expr.id;
    btn.addEventListener("click", () => {
      if (avatarMotions.isCubism()) {
        avatarMotions.setCubismExpression(expr.id);
        currentExpression = expr.id;
        refreshExpressionButtons();
      } else if (motion.playExpression(expr.id)) {
        currentExpression = expr.id;
        refreshExpressionButtons();
      }
    });
    exprButtons.set(expr.id, btn);
    exprEl.appendChild(btn);
  }
  function refreshExpressionButtons() {
    normalBtn.classList.toggle("selected", currentExpression === null);
    for (const [id, btn] of exprButtons) {
      btn.classList.toggle("selected", id === currentExpression);
    }
  }

  const motionButtons: { group: string; index: number; btn: HTMLButtonElement }[] = [];
  const motionsEl = document.getElementById("motions") as HTMLElement;
  for (const [group, clips] of Object.entries(model.motions ?? {})) {
    clips.forEach((clip, index) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent =
        (MOTION_LABELS[group] ?? group) + (clips.length > 1 ? ` ${index + 1}` : "");
      btn.title = clip.description ?? group;
      btn.addEventListener("click", () => {
        if (avatarMotions.isCubism()) avatarMotions.playCubismTag(group);
        else motion.playMotion(group, index);
      });
      motionButtons.push({ group, index, btn });
      motionsEl.appendChild(btn);
    });
  }

  // ---- hand shapes & arm poses (stage 5) ----
  const HAND_SHAPES = [
    { id: "point", label: "指さし", param: "Point" },
    { id: "fist", label: "握りこぶし", param: "Fist" },
    { id: "peace", label: "ピース", param: "Peace" },
    { id: "open", label: "開いた手", param: "Open" },
  ] as const;
  const POSES_LIST = [
    { id: "crossed", label: "腕組み", param: "ParamPoseCrossed" },
    { id: "hips", label: "腰に手", param: "ParamPoseHips" },
  ] as const;
  type HandShapeId = (typeof HAND_SHAPES)[number]["id"];
  type PoseId = (typeof POSES_LIST)[number]["id"];
  const handPose = {
    handL: null as HandShapeId | null,
    handR: null as HandShapeId | null,
    pose: null as PoseId | null,
    values: new Map<string, number>(),
  };
  const handButtons = { L: new Map<string | null, HTMLButtonElement>(), R: new Map<string | null, HTMLButtonElement>() };
  const poseButtons = new Map<string | null, HTMLButtonElement>();
  function refreshHandPoseButtons() {
    for (const [id, btn] of handButtons.L) btn.classList.toggle("selected", id === handPose.handL);
    for (const [id, btn] of handButtons.R) btn.classList.toggle("selected", id === handPose.handR);
    for (const [id, btn] of poseButtons) btn.classList.toggle("selected", id === handPose.pose);
  }
  function setHand(side: "L" | "R", shape: HandShapeId | null) {
    if (side === "L") handPose.handL = shape; else handPose.handR = shape;
    refreshHandPoseButtons();
  }
  function setPose(pose: PoseId | null) {
    handPose.pose = pose;
    refreshHandPoseButtons();
  }
  for (const side of ["L", "R"] as const) {
    const el = document.getElementById(side === "L" ? "hand-l" : "hand-r") as HTMLElement;
    const mk = (id: HandShapeId | null, label: string) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = label;
      btn.addEventListener("click", () => setHand(side, id));
      handButtons[side].set(id, btn);
      el.appendChild(btn);
    };
    mk(null, "通常");
    for (const shape of HAND_SHAPES) mk(shape.id, shape.label);
  }
  {
    const el = document.getElementById("poses") as HTMLElement;
    const mk = (id: PoseId | null, label: string) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = label;
      btn.addEventListener("click", () => setPose(id));
      poseButtons.set(id, btn);
      el.appendChild(btn);
    };
    mk(null, "通常");
    for (const pose of POSES_LIST) mk(pose.id, pose.label);
  }
  refreshHandPoseButtons();
  let lastHandPoseMs = 0;
  function applyHandPose(nowMs: number) {
    const handDtMs = lastHandPoseMs
      ? Math.min(100, nowMs - lastHandPoseMs)
      : 16;
    lastHandPoseMs = nowMs;
    const handK = 1 - Math.exp(-handDtMs / 130);
    const targets = new Map<string, number>();
    for (const side of ["L", "R"] as const) {
      const sel = side === "L" ? handPose.handL : handPose.handR;
      for (const shape of HAND_SHAPES) {
        targets.set(`ParamHand${shape.param}${side}`, sel === shape.id ? 1 : 0);
      }
    }
    for (const pose of POSES_LIST) {
      targets.set(pose.param, handPose.pose === pose.id ? 1 : 0);
    }
    for (const [id, target] of targets) {
      const cur = handPose.values.get(id) ?? 0;
      const next = cur + (target - cur) * handK;
      handPose.values.set(id, Math.abs(target - next) < 0.001 ? target : next);
      player.setParameter(id, handPose.values.get(id)!);
    }
    const rot = (deg: number, x: number, y: number): [number, number] => {
      const t = (deg * Math.PI) / 180;
      const c = Math.cos(t);
      const sn = Math.sin(t);
      return [c * x - sn * y, sn * x + c * y];
    };
    const ARM_RIG = {
      L: { shoulder: [456, 341], elbow: [485, 473.5], wrist: [560, 665], armSign: -1, elbowSign: 1 },
      R: { shoulder: [238.5, 345.5], elbow: [220, 475.5], wrist: [145, 665], armSign: 1, elbowSign: -1 },
    } as const;
    for (const side of ["L", "R"] as const) {
      const rig = ARM_RIG[side];
      const armDeg = rig.armSign * player.getParameter(`ParamArm${side}`);
      const elbowDeg = rig.elbowSign * player.getParameter(`ParamElbow${side}`);
      const [sx, sy] = rig.shoulder;
      const [ex, ey] = rig.elbow;
      const [wx, wy] = rig.wrist;
      const [e1x, e1y] = rot(elbowDeg, wx - ex, wy - ey);
      const [fx, fy] = rot(armDeg, ex + e1x - sx, ey + e1y - sy);
      const trueX = sx + fx;
      const trueY = sy + fy;
      const [a1x, a1y] = rot(armDeg, wx - sx, wy - sy);
      const [b1x, b1y] = rot(elbowDeg, wx - ex, wy - ey);
      const bakeX = wx + (sx + a1x - wx) + (ex + b1x - wx);
      const bakeY = wy + (sy + a1y - wy) + (ey + b1y - wy);
      player.setParameter(`ParamHandShiftX${side}`, trueX - bakeX);
      player.setParameter(`ParamHandShiftY${side}`, trueY - bakeY);
      if (!active.has(`ParamWrist${side}`)) {
        player.setParameter(`ParamWrist${side}`, -0.15 * elbowDeg);
      }
    }
  }
  const handShapeIds = new Set<string>(HAND_SHAPES.map((s) => s.id));
  const poseIds = new Set<string>(POSES_LIST.map((s) => s.id));

  // ---- external cue file (stage 3) ----
  const cueStatusEl = document.getElementById("cue-status") as HTMLElement;
  const expressionIds = new Set((model.expressions ?? []).map((e) => e.id));
  let lastCueSeq: number | null = null;
  function setCueStatus(text: string, error = false) {
    cueStatusEl.textContent = text;
    cueStatusEl.classList.toggle("error", error);
  }
  function applyCue(cue: Record<string, unknown>): string[] {
    const applied: string[] = [];
    if (cue.clear === true) {
      motion.stopExpression();
      currentExpression = null;
      refreshExpressionButtons();
      applied.push("表情を解除");
    }
    if (cue.expression !== undefined) {
      const expr = cue.expression;
      if (expr === null || expr === "normal") {
        motion.stopExpression();
        currentExpression = null;
        refreshExpressionButtons();
        applied.push("表情=通常");
      } else if (typeof expr === "string" && expressionIds.has(expr)) {
        if (motion.playExpression(expr)) {
          currentExpression = expr;
          refreshExpressionButtons();
          applied.push(`表情=${expr}`);
        }
      } else {
        console.warn(`[cue] 未知の表情 id のため無視しました: ${String(expr)}`);
        applied.push(`表情=${String(expr)}（未知のため無視）`);
      }
    }
    if (cue.motion !== undefined && cue.motion !== null) {
      const mot = cue.motion;
      if (typeof mot === "string" && model.motions && model.motions[mot]) {
        motion.playMotion(mot, 0);
        applied.push(`モーション=${mot}`);
      } else {
        console.warn(`[cue] 未知のモーション id のため無視しました: ${String(mot)}`);
        applied.push(`モーション=${String(mot)}（未知のため無視）`);
      }
    }
    for (const [field, side] of [["handL", "L"], ["handR", "R"]] as const) {
      if (cue[field] !== undefined) {
        const v = cue[field];
        if (v === null || v === "normal") {
          setHand(side, null);
          applied.push(`${field}=通常`);
        } else if (typeof v === "string" && handShapeIds.has(v)) {
          setHand(side, v as HandShapeId);
          applied.push(`${field}=${v}`);
        } else {
          console.warn(`[cue] 未知の手の形 id のため無視しました: ${String(v)}`);
          applied.push(`${field}=${String(v)}（未知のため無視）`);
        }
      }
    }
    if (cue.pose !== undefined) {
      const v = cue.pose;
      if (v === null || v === "normal") {
        setPose(null);
        applied.push("pose=通常");
      } else if (typeof v === "string" && poseIds.has(v)) {
        setPose(v as PoseId);
        applied.push(`pose=${v}`);
      } else {
        console.warn(`[cue] 未知のポーズ id のため無視しました: ${String(v)}`);
        applied.push(`pose=${String(v)}（未知のため無視）`);
      }
    }
    if (cue.say !== undefined && cue.say !== null) {
      const say = cue.say;
      const line =
        typeof say === "string" ? voiceLines.find((l) => l.id === say) : undefined;
      if (line && line.available === false) {
        console.warn(`[cue] セリフ ${line.id} は未生成のため無視しました`);
        applied.push(`セリフ=${line.id}（未生成のため無視）`);
      } else if (line) {
        void playLine(line);
        applied.push(`セリフ=${line.id}`);
      } else {
        console.warn(`[cue] 未知のセリフ id のため無視しました: ${String(say)}`);
        applied.push(`セリフ=${String(say)}（未知のため無視）`);
      }
    }
    return applied;
  }
  async function pollCue() {
    if (embedPhone || document.hidden) return;
    try {
      const r = await fetch(`${import.meta.env.BASE_URL}cue.json?t=${Date.now()}`, {
        cache: "no-store",
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const cue = (await r.json()) as Record<string, unknown>;
      const seq = typeof cue.seq === "number" ? cue.seq : null;
      if (seq === null) {
        setCueStatus("cue: seq が無いため無視しました", true);
        return;
      }
      if (seq !== lastCueSeq) {
        lastCueSeq = seq;
        const applied = applyCue(cue);
        setCueStatus(`cue: seq=${seq} を適用（${applied.join("、") || "変更なし"}）`);
      }
    } catch (e) {
      setCueStatus(
        `cue: 読み込みエラー（${e instanceof Error ? e.message : String(e)}）`,
        true,
      );
    }
  }
  if (!embedPhone) {
    setInterval(() => {
      if (!document.hidden) void pollCue();
    }, 1000);
    if (!document.hidden) void pollCue();
  }

  // ---- audio reaction (stage 3) ----
  const audioBtn = document.getElementById("audio-toggle") as HTMLButtonElement;
  const audioStatusEl = document.getElementById("audio-status") as HTMLElement;
  const mouthOverwriteExprs = new Set(
    (model.expressions ?? [])
      .filter((e) =>
        (e.parameters ?? []).some(
          (p) => p.parameter === "ParamMouthOpenY" && p.blend === "overwrite",
        ),
      )
      .map((e) => e.id),
  );
  const audio = {
    on: false,
    level: 0,
    mouth: 0,
    pulse: 0,
    lowAvg: 0,
    lastBeatMs: 0,
    sustainedMs: 0,
    listen: 0,
  };
  const audioTest = { enabled: false, level: 0, low: 0 };
  const audioActive = () => audio.on || audioTest.enabled;
  let audioCtx: AudioContext | null = null;
  let analyser: AnalyserNode | null = null;
  let mediaStream: MediaStream | null = null;
  let freqData: Uint8Array<ArrayBuffer> | null = null;
  let timeData: Uint8Array<ArrayBuffer> | null = null;
  function setAudioStatus(text: string, error = false) {
    audioStatusEl.textContent = text;
    audioStatusEl.classList.toggle("error", error);
  }
  async function startAudio() {
    if (audioActive()) return;
    try {
      setAudioStatus("音声反応: 取得中…（共有ダイアログで音声も共有してください）");
      const stream = await navigator.mediaDevices.getDisplayMedia({
        video: true,
        audio: true,
      });
      const audioTracks = stream.getAudioTracks();
      if (audioTracks.length === 0) {
        stream.getTracks().forEach((t) => t.stop());
        setAudioStatus(
          "音声反応: 音声トラックが取得できませんでした（共有ダイアログで「音声を共有」を有効にしてください）",
          true,
        );
        return;
      }
      mediaStream = stream;
      audioCtx = new AudioContext();
      const src = audioCtx.createMediaStreamSource(new MediaStream(audioTracks));
      analyser = audioCtx.createAnalyser();
      analyser.fftSize = 2048;
      analyser.smoothingTimeConstant = 0.35;
      src.connect(analyser);
      freqData = new Uint8Array(analyser.frequencyBinCount);
      timeData = new Uint8Array(analyser.fftSize);
      audio.on = true;
      audioBtn.textContent = "音声反応を停止";
      setAudioStatus("音声反応: オン（システム音声を取得中）");
      audioTracks[0].addEventListener("ended", () => stopAudio());
    } catch (e) {
      setAudioStatus(
        `音声反応: 開始できませんでした（${e instanceof Error ? e.message : String(e)}）`,
        true,
      );
    }
  }
  function stopAudio() {
    audio.on = false;
    audioTest.enabled = false;
    audio.level = 0;
    audio.mouth = 0;
    audio.pulse = 0;
    audio.sustainedMs = 0;
    audio.listen = 0;
    if (
      !voice.playing &&
      (currentExpression === null ||
        !mouthOverwriteExprs.has(currentExpression))
    ) {
      player.setParameter("ParamMouthOpenY", 0);
    }
    if (currentExpression === null) player.setParameter("ParamMouthForm", 0);
    if (motion.activeMotion() === null) player.setParameter("ParamBodyAngleY", 0);
    mediaStream?.getTracks().forEach((t) => t.stop());
    mediaStream = null;
    void audioCtx?.close().catch(() => undefined);
    audioCtx = null;
    analyser = null;
    audioBtn.textContent = "音声反応を開始";
    setAudioStatus("音声反応: オフ");
  }
  audioBtn.addEventListener("click", () => {
    if (audioActive()) stopAudio();
    else void startAudio();
  });
  function updateLipSync(s: { level: number; mouth: number }, rms: number) {
    s.level += (rms - s.level) * (rms > s.level ? 0.5 : 0.12);
    const mouthTarget = Math.min(0.8, Math.max(0, s.level - 0.02) * 2.0);
    s.mouth += (mouthTarget - s.mouth) * (mouthTarget > s.mouth ? 0.55 : 0.18);
  }
  const VOICE_LIP = {
    levelAttackMs: 25,
    levelReleaseMs: 55,
    mouthAttackMs: 30,
    mouthReleaseMs: 90,
  };
  function updateVoiceLipSync(
    s: { level: number; mouth: number },
    rms: number,
    dtMs: number,
  ) {
    const follow = (
      cur: number,
      target: number,
      attackMs: number,
      releaseMs: number,
    ) =>
      cur +
      (target - cur) *
        (1 - Math.exp(-dtMs / (target > cur ? attackMs : releaseMs)));
    s.level = follow(
      s.level,
      rms,
      VOICE_LIP.levelAttackMs,
      VOICE_LIP.levelReleaseMs,
    );
    const mouthTarget = Math.min(0.8, Math.max(0, s.level - 0.015) * 2.2);
    s.mouth = follow(
      s.mouth,
      mouthTarget,
      VOICE_LIP.mouthAttackMs,
      VOICE_LIP.mouthReleaseMs,
    );
  }
  function analyseAudio(now: number, dtMs: number) {
    let rms = 0;
    let low = 0;
    if (audioTest.enabled) {
      rms = audioTest.level;
      low = audioTest.low;
    } else if (analyser && timeData && freqData && audioCtx) {
      analyser.getByteTimeDomainData(timeData);
      let sum = 0;
      for (let i = 0; i < timeData.length; i++) {
        const v = (timeData[i] - 128) / 128;
        sum += v * v;
      }
      rms = Math.sqrt(sum / timeData.length);
      analyser.getByteFrequencyData(freqData);
      const binHz = audioCtx.sampleRate / analyser.fftSize;
      const lowBins = Math.max(1, Math.floor(150 / binHz));
      let lsum = 0;
      for (let i = 0; i < lowBins; i++) lsum += freqData[i];
      low = lsum / lowBins / 255;
    } else {
      return;
    }
    updateLipSync(audio, rms);
    audio.lowAvg += (low - audio.lowAvg) * 0.02;
    if (low > 0.12 && low > audio.lowAvg * 1.4 + 0.03 && now - audio.lastBeatMs > 240) {
      audio.pulse = 1;
      audio.lastBeatMs = now;
    }
    audio.pulse = Math.max(0, audio.pulse - dtMs / 260);
    if (audio.level > 0.06) audio.sustainedMs += dtMs;
    else audio.sustainedMs = 0;
    const listenTarget = audio.sustainedMs > 700 ? 0.35 : 0;
    audio.listen += (listenTarget - audio.listen) * 0.04;
  }

  // ---- voice lines (stage 3b) ----
  interface VoiceLine {
    id: string;
    file: string;
    label: string;
    text?: string;
    expression?: string | null;
    motion?: string | null;
    handL?: string | null;
    handR?: string | null;
    pose?: string | null;
    tags?: string[];
    available?: boolean;
  }
  const userActivity = { lastAt: Date.now() };
  function noteUserActivity() {
    userActivity.lastAt = Date.now();
  }
  const voiceStatusEl = document.getElementById("voice-status") as HTMLElement | null;
  const voiceLinesEl = document.getElementById("voice-lines") as HTMLElement | null;
  let voiceLines: VoiceLine[] = [];
  const voiceButtons = new Map<string, HTMLButtonElement>();
  const voice = {
    playing: false,
    lineId: null as string | null,
    level: 0,
    mouth: 0,
    source: null as AudioBufferSourceNode | null,
    analyser: null as AnalyserNode | null,
    timeData: null as Uint8Array<ArrayBuffer> | null,
    appliedExpression: null as string | null,
    prevExpression: undefined as string | null | undefined,
    prevHandPose: null as {
      handL: HandShapeId | null;
      handR: HandShapeId | null;
      pose: PoseId | null;
    } | null,
    startedAtCtx: null as number | null,
    finishPending: null as (() => void) | null,
  };
  let voiceCtx: AudioContext | null = null;
  let voicePlaySeq = 0;
  function setVoiceStatus(text: string, error = false) {
    if (!voiceStatusEl) return;
    voiceStatusEl.textContent = text;
    voiceStatusEl.classList.toggle("error", error);
  }
  function refreshVoiceButtons() {
    for (const [id, btn] of voiceButtons) {
      btn.classList.toggle("playing", voice.playing && voice.lineId === id);
    }
  }
  function rebuildVoiceButtons() {
    if (!voiceLinesEl) return;
    voiceLinesEl.replaceChildren();
    voiceButtons.clear();
    for (const line of voiceLines) {
      const btn = document.createElement("button");
      btn.type = "button";
      if (line.available === false) {
        btn.textContent = `${line.label}（未生成）`;
        btn.disabled = true;
        btn.classList.add("missing");
      } else {
        btn.textContent = line.label;
      }
      btn.title = line.text ?? line.id;
      btn.addEventListener("click", () => void playLine(line, { manual: true }));
      voiceButtons.set(line.id, btn);
      voiceLinesEl.appendChild(btn);
    }
    refreshVoiceButtons();
  }
  async function probeVoiceFile(file: string): Promise<boolean> {
    try {
      const r = await fetch(
        `${import.meta.env.BASE_URL}voice/${encodeURIComponent(file)}?t=${Date.now()}`,
        { method: "HEAD", cache: "no-store" },
      );
      if (!r.ok) return false;
      const ct = r.headers.get("content-type") ?? "";
      return !ct.includes("text/html");
    } catch {
      return false;
    }
  }
  async function loadLines() {
    try {
      const r = await fetch(
        `${import.meta.env.BASE_URL}voice/lines.json?t=${Date.now()}`,
        { cache: "no-store" },
      );
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data: unknown = await r.json();
      if (!Array.isArray(data)) throw new Error("lines.json は配列ではありません");
      voiceLines = data.filter(
        (d): d is VoiceLine =>
          typeof d === "object" &&
          d !== null &&
          typeof (d as VoiceLine).id === "string" &&
          typeof (d as VoiceLine).file === "string" &&
          typeof (d as VoiceLine).label === "string",
      );
      for (const line of voiceLines) {
        if (Array.isArray(line.tags)) {
          line.tags = line.tags.filter((t): t is string => typeof t === "string");
        } else {
          delete line.tags;
        }
      }
      await Promise.all(
        voiceLines.map(async (line) => {
          line.available = await probeVoiceFile(line.file);
        }),
      );
      rebuildVoiceButtons();
      const missing = voiceLines.filter((l) => l.available === false).length;
      setVoiceStatus(
        missing > 0
          ? `セリフ: ${voiceLines.length} 件（うち未生成 ${missing} 件）`
          : `セリフ: ${voiceLines.length} 件（lines.json）`,
      );
    } catch (e) {
      setVoiceStatus(
        `セリフ: 読み込みエラー（${e instanceof Error ? e.message : String(e)}）`,
        true,
      );
    }
  }
  async function playLine(line: VoiceLine, opts?: { manual?: boolean }) {
    if (line.available === false) {
      setVoiceStatus(`セリフ: 「${line.label}」は未生成のため再生できません`, true);
      return;
    }
    if (opts?.manual) {
      noteUserActivity();
    }
    if (voice.playing && voice.lineId === line.id) {
      stopVoice("manual");
      return;
    }
    if (voice.playing) stopVoice("manual");
    const mySeq = ++voicePlaySeq;
    setVoiceStatus(`セリフ: 「${line.label}」を読み込み中…`);
    try {
      if (!voiceCtx) voiceCtx = new AudioContext();
      if (voiceCtx.state === "suspended") await voiceCtx.resume();
      const r = await fetch(
        `${import.meta.env.BASE_URL}voice/${encodeURIComponent(line.file)}?t=${Date.now()}`,
        { cache: "no-store" },
      );
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const buf = await voiceCtx.decodeAudioData(await r.arrayBuffer());
      if (mySeq !== voicePlaySeq) return;
      const src = voiceCtx.createBufferSource();
      src.buffer = buf;
      const an = voiceCtx.createAnalyser();
      an.fftSize = 2048;
      an.smoothingTimeConstant = 0.35;
      src.connect(an);
      an.connect(voiceCtx.destination);
      voice.source = src;
      voice.analyser = an;
      voice.timeData = new Uint8Array(an.fftSize);
      voice.playing = true;
      voice.lineId = line.id;
      voice.level = 0;
      voice.mouth = 0;
      if (line.expression != null) {
        if (expressionIds.has(line.expression)) {
          voice.prevExpression = currentExpression;
          if (motion.playExpression(line.expression)) {
            currentExpression = line.expression;
            voice.appliedExpression = line.expression;
            refreshExpressionButtons();
          } else {
            voice.prevExpression = undefined;
          }
        } else {
          console.warn(`[voice] 未知の表情 id のため無視しました: ${line.expression}`);
        }
      }
      if (line.motion != null) {
        if (model.motions && model.motions[line.motion]) {
          motion.playMotion(line.motion, 0);
        } else {
          console.warn(`[voice] 未知のモーション id のため無視しました: ${line.motion}`);
        }
      }
      if (line.handL !== undefined || line.handR !== undefined || line.pose !== undefined) {
        voice.prevHandPose = { handL: handPose.handL, handR: handPose.handR, pose: handPose.pose };
        const applyHand = (side: "L" | "R", v: string | null | undefined) => {
          if (v === undefined) return;
          if (v === null || v === "normal") setHand(side, null);
          else if (handShapeIds.has(v)) setHand(side, v as HandShapeId);
          else console.warn(`[voice] 未知の手の形 id のため無視しました: ${v}`);
        };
        applyHand("L", line.handL);
        applyHand("R", line.handR);
        if (line.pose !== undefined) {
          if (line.pose === null || line.pose === "normal") setPose(null);
          else if (poseIds.has(line.pose)) setPose(line.pose as PoseId);
          else console.warn(`[voice] 未知のポーズ id のため無視しました: ${line.pose}`);
        }
      }
      src.onended = () => {
        if (voice.source === src) stopVoice("ended");
      };
      voice.startedAtCtx = voiceCtx.currentTime;
      src.start();
      setVoiceStatus(`セリフ: 「${line.label}」を再生中`);
      refreshVoiceButtons();
    } catch (e) {
      if (mySeq === voicePlaySeq) {
        setVoiceStatus(
          `セリフ: 再生できませんでした（${e instanceof Error ? e.message : String(e)}）`,
          true,
        );
      }
    }
  }
  function stopVoice(reason: "ended" | "manual") {
    const finishPending = voice.finishPending;
    voice.finishPending = null;
    const src = voice.source;
    const label =
      voice.lineId !== null
        ? (voiceLines.find((l) => l.id === voice.lineId)?.label ?? voice.lineId)
        : null;
    voicePlaySeq++;
    voice.playing = false;
    voice.startedAtCtx = null;
    voice.lineId = null;
    voice.source = null;
    voice.analyser = null;
    voice.timeData = null;
    voice.level = 0;
    voice.mouth = 0;
    if (src) {
      src.onended = null;
      try {
        src.stop();
      } catch {
        // Already stopped
      }
      src.disconnect();
    }
    if (
      currentExpression === null ||
      !mouthOverwriteExprs.has(currentExpression)
    ) {
      player.setParameter("ParamMouthOpenY", 0);
    }
    if (voice.appliedExpression !== null) {
      if (currentExpression === voice.appliedExpression) {
        if (voice.prevExpression) {
          if (motion.playExpression(voice.prevExpression)) {
            currentExpression = voice.prevExpression;
          }
        } else {
          motion.stopExpression();
          currentExpression = null;
        }
        refreshExpressionButtons();
      }
      voice.appliedExpression = null;
      voice.prevExpression = undefined;
    }
    if (voice.prevHandPose !== null) {
      setHand("L", voice.prevHandPose.handL);
      setHand("R", voice.prevHandPose.handR);
      setPose(voice.prevHandPose.pose);
      voice.prevHandPose = null;
    }
    refreshVoiceButtons();
    if (label !== null) {
      setVoiceStatus(
        reason === "ended"
          ? `セリフ: 「${label}」の再生が終わりました`
          : `セリフ: 「${label}」を停止しました`,
      );
    }
    // 割り込み停止時もドレイン側Promiseを即解決させる
    finishPending?.();
  }
  function analyseVoice(dtMs: number) {
    if (!voice.analyser || !voice.timeData) return;
    voice.analyser.getByteTimeDomainData(voice.timeData);
    let sum = 0;
    for (let i = 0; i < voice.timeData.length; i++) {
      const v = (voice.timeData[i] - 128) / 128;
      sum += v * v;
    }
    updateVoiceLipSync(voice, Math.sqrt(sum / voice.timeData.length), dtMs);
  }
  document
    .getElementById("voice-reload")
    ?.addEventListener("click", () => void loadLines());
  void loadLines();

  // ---- bridge SSE playback (stage 4) ----
  let tempAvatarRestoreTimer: ReturnType<typeof setTimeout> | null = null;
  function applySpeakState(item: SpeakEventData) {
    if (tempAvatarRestoreTimer !== null) { clearTimeout(tempAvatarRestoreTimer); tempAvatarRestoreTimer = null; }
    if (avatarMotions.isCubism()) {
      if (item.expression != null) {
        avatarMotions.setCubismExpression(
          item.expression === "normal" ? null : item.expression,
        );
        currentExpression = item.expression === "normal" ? null : item.expression;
        refreshExpressionButtons();
      }
      let played = false;
      if (item.motion != null) {
        played = avatarMotions.has(item.motion)
          ? avatarMotions.play(item.motion)
          : avatarMotions.playCubismTag(item.motion);
      }
      if (!played && item.pose != null && avatarMotions.has(item.pose)) {
        avatarMotions.play(item.pose);
        played = true;
      }
      // Cubism は表情とモーションがセット。モーション指定が無い文で
      // 強い表情タグが来たら、宣言 expressionMotions の割り当てを引く
      // （smile 等の穏やかな表情は割り当てが無く顔だけ変わる）。
      // 再生中は表情タグの上書きが止まるため、モーション側の顔が出る。
      if (!played && item.expression != null && item.expression !== "normal") {
        const mapped = avatarMotions.expressionMotion(item.expression);
        if (mapped) avatarMotions.play(mapped);
      }
      return;
    }
    if (item.expression != null) {
      if (item.expression === "normal") {
        if (voice.appliedExpression !== null) {
          motion.stopExpression();
          currentExpression = null;
          voice.appliedExpression = null;
          voice.prevExpression = undefined;
          refreshExpressionButtons();
        }
      } else if (expressionIds.has(item.expression)) {
        if (voice.appliedExpression === null) {
          voice.prevExpression = currentExpression;
        }
        if (motion.playExpression(item.expression)) {
          currentExpression = item.expression;
          voice.appliedExpression = item.expression;
          refreshExpressionButtons();
        }
      }
    }
    let avatarMotionPlayed = false;
    if (item.motion != null && model.motions && model.motions[item.motion]) {
      motion.playMotion(item.motion, 0);
    } else if (item.motion != null) {
      // 宣言に無いモーションは avatarMotions 側でフォールバック／無再生
      avatarMotionPlayed = avatarMotions.play(item.motion);
    }
    // motion と pose が同時指定でもオーバーレイは1つしか出せない。
    // 後続の play() が直前を打ち消さないよう、再生済みなら pose 側は引かない。
    if (!avatarMotionPlayed && item.pose != null && avatarMotions.has(item.pose)) {
      avatarMotions.play(item.pose);
    }
    if (item.handL !== undefined || item.handR !== undefined || item.pose !== undefined) {
      if (voice.prevHandPose === null) {
        voice.prevHandPose = { handL: handPose.handL, handR: handPose.handR, pose: handPose.pose };
      }
      if (item.handL === "normal") setHand("L", null);
      else if (item.handL && handShapeIds.has(item.handL)) setHand("L", item.handL as HandShapeId);
      if (item.handR === "normal") setHand("R", null);
      else if (item.handR && handShapeIds.has(item.handR)) setHand("R", item.handR as HandShapeId);
      if (item.pose === "normal") setPose(null);
      else if (item.pose && poseIds.has(item.pose)) setPose(item.pose as PoseId);
    }
  }

  const audioUnlockBtn = document.getElementById("audio-unlock-btn") as HTMLButtonElement | null;
  function updateAudioUnlockHint(blocked = false) {
    if (!audioUnlockBtn) return;
    const shouldShow =
      blocked || (voiceCtx !== null && voiceCtx.state === "suspended");
    audioUnlockBtn.classList.toggle("hidden", !shouldShow);
  }
  function ensureVoiceContext(): AudioContext {
    if (!voiceCtx) voiceCtx = new AudioContext();
    return voiceCtx;
  }
  function unlockVoiceAudio() {
    const ctx = ensureVoiceContext();
    if (ctx.state === "suspended") {
      void ctx
        .resume()
        .then(() => {
          updateAudioUnlockHint(false);
        })
        .catch(() => {
          updateAudioUnlockHint(true);
        });
    } else {
      updateAudioUnlockHint(false);
    }
  }
  window.addEventListener("pointerdown", unlockVoiceAudio, true);
  window.addEventListener("keydown", unlockVoiceAudio, true);
  audioUnlockBtn?.addEventListener("click", unlockVoiceAudio);

  // スマホ宛て再生の開始通知待ち。ビューア（WebView）の無音口パクを
  // スマホのネイティブ再生開始に合わせるための待ち合わせ。
  // 通知が先に届いた場合は seq を覚えておき、待ちに入ったら即進む。
  const playbackStartedSeqs = new Set<number>();
  const playbackWaiters = new Map<number, () => void>();
  // スマホで実際に再生が始まった最新 seq と、ビューアが処理中の seq。
  // ビューアの文キューがスマホ再生に追い越されたら、古い文の無音再生を
  // 打ち切って追いつく（モーションが発話終了後に出るズレ防止）。
  let latestPhoneStartedSeq = 0;
  let currentBridgeSeq = 0;
  // WAV 先読み。再生キューは文ごとに直列なので、取得を再生開始時まで
  // 遅らせるとスマホ側の再生開始に対して口パク・モーションが取得分だけ
  // 遅れる（連続文の後半で目立つ）。キュー投入時点で取得を始めておく。
  const wavPrefetch = new Map<number, Promise<AudioBuffer>>();
  function prefetchWav(item: SpeakEventData) {
    // speak は seq 順に届く。新着 seq が再生開始済み seq 以下なら
    // ブリッジ再起動で seq が振り直されたとみなし、追いつき判定を戻す。
    if (item.seq > 0 && item.seq <= latestPhoneStartedSeq) {
      latestPhoneStartedSeq = 0;
      currentBridgeSeq = 0;
      wavPrefetch.clear();
    }
    if (!item.wav_url || wavPrefetch.has(item.seq)) return;
    const url = item.wav_url;
    const p = (async (): Promise<AudioBuffer> => {
      const r = await fetch(`${url}?t=${Date.now()}`, { cache: "no-store" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const arrayBuf = await r.arrayBuffer();
      if (!voiceCtx) voiceCtx = new AudioContext();
      return voiceCtx.decodeAudioData(arrayBuf);
    })();
    // 使われないまま失敗しても未処理 rejection にしない（使用時に再throw）
    p.catch(() => {});
    wavPrefetch.set(item.seq, p);
    while (wavPrefetch.size > 8) {
      const oldest = wavPrefetch.keys().next().value;
      if (oldest === undefined) break;
      wavPrefetch.delete(oldest);
    }
  }
  function notePlaybackStarted(seq: number) {
    playbackStartedSeqs.add(seq);
    if (playbackStartedSeqs.size > 64) {
      const oldest = playbackStartedSeqs.values().next().value;
      if (oldest !== undefined) playbackStartedSeqs.delete(oldest);
    }
    playbackWaiters.get(seq)?.();
    playbackWaiters.delete(seq);
    if (seq > latestPhoneStartedSeq) latestPhoneStartedSeq = seq;
    // 後続文がスマホで鳴り始めたのにビューアが前の文を処理中なら、
    // 前の文の無音再生を打ち切ってキューを進める。
    if (currentBridgeSeq > 0 && seq > currentBridgeSeq) {
      voice.finishPending?.();
    }
  }
  function waitPlaybackStarted(seq: number, timeoutMs: number): Promise<void> {
    // ヒットしたら消費する。ブリッジ再起動で seq が振り直された時に
    // 旧セッションの記録で誤ヒットして口パクが先行するのを防ぐ。
    if (playbackStartedSeqs.delete(seq)) return Promise.resolve();
    return new Promise((resolve) => {
      const timer = window.setTimeout(() => {
        playbackWaiters.delete(seq);
        resolve();
      }, timeoutMs);
      playbackWaiters.set(seq, () => {
        window.clearTimeout(timer);
        resolve();
      });
    });
  }

  function playBridgeSpeak(item: SpeakEventData, hasMore: () => boolean): Promise<void> {
    return new Promise((resolve) => {
      // スマホでは後続文が既に鳴り始めている古い文は、モーションを
      // 後出ししないよう適用せず飛ばして追いつく。
      if (
        item.target === "phone" &&
        item.seq > 0 &&
        item.seq < latestPhoneStartedSeq
      ) {
        wavPrefetch.delete(item.seq);
        if (!hasMore()) stopVoice("ended");
        resolve();
        return;
      }
      if (voice.playing) stopVoice("manual");
      const mySeq = ++voicePlaySeq;
      currentBridgeSeq = item.seq;
      const done = () => {
        if (currentBridgeSeq === item.seq) currentBridgeSeq = 0;
        resolve();
      };

      if (!item.wav_url) {
        applySpeakState(item);
        window.setTimeout(() => {
          if (!hasMore() && mySeq === voicePlaySeq) stopVoice("ended");
          done();
        }, 1200);
        return;
      }

      (async () => {
        try {
          await avatarMotions.applyTemporaryAvatar(item.avatar ?? null);
          if (mySeq !== voicePlaySeq) {
            done();
            return;
          }
          const ctx = ensureVoiceContext();
          if (ctx.state === "suspended") {
            await Promise.race([
              ctx.resume().catch(() => undefined),
              new Promise<void>((r) => window.setTimeout(r, 350)),
            ]);
          }
          if (ctx.state === "suspended") {
            // ブラウザの自動再生制限でAudioContextが停止中の場合はキューを詰まらせない
            if (item.target === "pc") {
              updateAudioUnlockHint(true);
            }
            if (item.target === "phone") {
              // 無音口パクのフォールバックでも再生開始通知に合わせる
              await waitPlaybackStarted(item.seq, 5000);
              if (mySeq !== voicePlaySeq) {
                done();
                return;
              }
            }
            applySpeakState(item);
            const fallbackMs = Math.min(3500, Math.max(1200, item.text.length * 120));
            window.setTimeout(() => {
              if (!hasMore() && mySeq === voicePlaySeq) stopVoice("ended");
              done();
            }, fallbackMs);
            return;
          }
          updateAudioUnlockHint(false);

          const prefetched = wavPrefetch.get(item.seq);
          wavPrefetch.delete(item.seq);
          const fetchWav = () =>
            fetch(`${item.wav_url}?t=${Date.now()}`, { cache: "no-store" }).then(
              async (r) => {
                if (!r.ok) throw new Error(`HTTP ${r.status}`);
                return r.arrayBuffer();
              },
            );
          // 先読みが一時的な失敗だった場合は再生時点で取り直す
          let buf: AudioBuffer | null = null;
          if (prefetched) {
            try {
              buf = await prefetched;
            } catch {
              buf = null;
            }
          }
          if (!buf) buf = await ctx.decodeAudioData(await fetchWav());
          if (
            mySeq !== voicePlaySeq ||
            (item.target === "phone" && item.seq < latestPhoneStartedSeq)
          ) {
            done();
            return;
          }
          if (item.target === "phone") {
            // スマホのネイティブ再生開始通知を待ってから口パク・表情・
            // モーションを始める。通知が来ない場合（旧アプリ等）は
            // タイムアウトで従来通り開始し、キューを詰まらせない。
            await waitPlaybackStarted(item.seq, 5000);
            if (mySeq !== voicePlaySeq || item.seq < latestPhoneStartedSeq) {
              done();
              return;
            }
          }
          const src = ctx.createBufferSource();
          src.buffer = buf;
          const playbackSpeed =
            typeof item.playback_speed === "number" &&
            Number.isFinite(item.playback_speed) &&
            item.playback_speed >= 0.5 &&
            item.playback_speed <= 2.0
              ? item.playback_speed
              : 1;
          src.playbackRate.value = playbackSpeed;
          const an = ctx.createAnalyser();
          an.fftSize = 2048;
          an.smoothingTimeConstant = 0.35;
          src.connect(an);
          // PC宛ての時だけスピーカーへ出力。スマホ再生中はAnalyserだけ繋いで無音口パク
          if (item.target === "pc") {
            an.connect(ctx.destination);
          }
          voice.source = src;
          voice.analyser = an;
          voice.timeData = new Uint8Array(an.fftSize);
          voice.playing = true;
          voice.lineId = `bridge-${item.seq}`;
          voice.level = 0;
          voice.mouth = 0;

          let settled = false;
          let safetyTimer: number | null = null;
          const finish = () => {
            if (settled) return;
            settled = true;
            wavPrefetch.delete(item.seq);
            if (voice.finishPending === finish) voice.finishPending = null;
            if (safetyTimer !== null) window.clearTimeout(safetyTimer);
            if (voice.source === src) {
              if (hasMore()) {
                voice.playing = false;
                voice.source = null;
                voice.analyser = null;
                voice.timeData = null;
                voice.level = 0;
                voice.mouth = 0;
                if (currentExpression === null || !mouthOverwriteExprs.has(currentExpression)) {
                  player.setParameter("ParamMouthOpenY", 0);
                }
              } else {
                stopVoice("ended");
              }
            }
            done();
          };
          src.onended = finish;
          voice.finishPending = finish;
          safetyTimer = window.setTimeout(
            finish,
            Math.max(2000, Math.ceil((buf.duration / playbackSpeed + 1.5) * 1000)),
          );
          voice.startedAtCtx = ctx.currentTime;
          // 表情・モーション・ポーズは音声再生開始の直前に適用する。
          // speak到着時点で適用すると fetch/decode の分だけ先行する。
          applySpeakState(item);
          src.start();
        } catch {
          if (!hasMore()) stopVoice("ended");
          done();
        }
      })();
    });
  }

  let thinkingPrevPose: PoseId | null | undefined = undefined;
  initBridgeUI({
    onSpeak: (item, hasMore) => playBridgeSpeak(item, hasMore),
    onSpeakQueueDrained: () => {
      // チャンク合成が再生より遅い場合のちらつき防止: 猶予内に次の発話が
      // 来たら戻さない（applySpeakState 側でタイマーを解除する）
      if (tempAvatarRestoreTimer !== null) clearTimeout(tempAvatarRestoreTimer);
      tempAvatarRestoreTimer = setTimeout(() => {
        tempAvatarRestoreTimer = null;
        void avatarMotions.applyTemporaryAvatar(null);
      }, 2500);
    },
    onStop: () => {
      if (tempAvatarRestoreTimer !== null) { clearTimeout(tempAvatarRestoreTimer); tempAvatarRestoreTimer = null; }
      stopVoice("manual");
      void avatarMotions.applyTemporaryAvatar(null);
      // 再生開始待ちでキューを塞がないよう全て起こす（seq不一致で破棄される）
      for (const wake of playbackWaiters.values()) wake();
      playbackWaiters.clear();
      playbackStartedSeqs.clear();
      wavPrefetch.clear();
      latestPhoneStartedSeq = 0;
      currentBridgeSeq = 0;
    },
    onPlaybackStarted: (seq) => notePlaybackStarted(seq),
    onSpeakEnqueued: (item) => prefetchWav(item),
    onAvatarChanged: (current, avatars) => {
      avatarMotions.applyRemoteAvatar(current, avatars);
    },
    onStatusChange: (st) => {
      if (st === "thinking") {
        // 考え中は腕組み＋うつむき。元のポーズは終了時に戻す。
        if (thinkingPrevPose === undefined) thinkingPrevPose = handPose.pose;
        if (avatarMotions.isCubism()) {
          avatarMotions.playCubismTag("Droop");
        } else {
          setPose("crossed");
          motion.playMotion("Droop", 0);
        }
      } else if (thinkingPrevPose !== undefined) {
        if (handPose.pose === "crossed") setPose(thinkingPrevPose);
        thinkingPrevPose = undefined;
      }
    },
  });

  // ---- parameter overrides ----
  const active = new Map<string, number>();
  const overridesEl = document.getElementById("overrides") as HTMLElement;
  for (const def of OVERRIDES) {
    const wrap = document.createElement("div");
    wrap.className = "ovr";
    const head = document.createElement("div");
    head.className = "ovr-head";
    const name = document.createElement("span");
    name.textContent = def.label;
    const val = document.createElement("span");
    val.className = "val";
    val.textContent = "（自動）";
    head.append(name, val);
    const slider = document.createElement("input");
    slider.type = "range";
    slider.min = String(def.min);
    slider.max = String(def.max);
    slider.step = String(def.step);
    slider.value = String(def.rest);
    slider.addEventListener("input", () => {
      const v = Number(slider.value);
      active.set(def.id, v);
      wrap.classList.add("active");
      val.textContent = v.toFixed(def.step < 1 ? 2 : 0);
    });
    slider.addEventListener("dblclick", () => {
      active.delete(def.id);
      wrap.classList.remove("active");
      val.textContent = "（自動）";
      slider.value = String(def.rest);
    });
    wrap.append(head, slider);
    overridesEl.appendChild(wrap);
  }
  document.getElementById("override-reset")?.addEventListener("click", () => {
    active.clear();
    overridesEl.querySelectorAll(".ovr").forEach((el) => el.classList.remove("active"));
    overridesEl.querySelectorAll(".val").forEach((el) => (el.textContent = "（自動）"));
  });

  // ---- live parameter readout ----
  const listEl = document.getElementById("param-list") as HTMLElement;
  const rows = new Map<string, HTMLElement>();
  for (const id of WATCH) {
    if (!model.parameters.some((p) => p.id === id)) continue;
    const row = document.createElement("div");
    row.className = "pr";
    const dt = document.createElement("dt");
    dt.textContent = id.replace(/^Param/, "");
    const dd = document.createElement("dd");
    dd.textContent = "-";
    row.append(dt, dd);
    listEl.appendChild(row);
    rows.set(id, dd);
  }
  if (!embedPhone) {
    setInterval(() => {
      if (document.hidden) return;
      for (const [id, dd] of rows) dd.textContent = player.getParameter(id).toFixed(2);
      const playing = motion.activeMotion();
      for (const m of motionButtons) {
        m.btn.classList.toggle(
          "playing",
          playing !== null && playing.group === m.group && playing.index === m.index,
        );
      }
    }, 120);
  }

  // ---- test hooks ----
  const w = window as unknown as Record<string, unknown>;
  w.__iki = { player, motion, model };
  w.__ikiAudioTest = {
    enable: () => {
      audioTest.enabled = true;
      audioBtn.textContent = "音声反応を停止";
      setAudioStatus("音声反応: テスト入力モード");
    },
    disable: () => stopAudio(),
    set: (level: number, low: number) => {
      audioTest.level = level;
      audioTest.low = low;
    },
    state: () => ({
      on: audioActive(),
      level: audio.level,
      mouth: audio.mouth,
      pulse: audio.pulse,
      listen: audio.listen,
    }),
  };
  w.__ikiVoiceTest = {
    play: (id: string) => {
      const line = voiceLines.find((l) => l.id === id);
      if (line) void playLine(line);
      return line !== undefined;
    },
    stop: () => stopVoice("manual"),
    state: () => ({
      playing: voice.playing,
      lineId: voice.lineId,
      mouth: voice.mouth,
      level: voice.level,
      lines: voiceLines.map((l) => l.id),
      ctxTime: voiceCtx ? voiceCtx.currentTime : null,
      position:
        voiceCtx && voice.startedAtCtx !== null
          ? voiceCtx.currentTime - voice.startedAtCtx
          : null,
    }),
  };
  const pose = url.get("pose");
  const freeze = url.get("freeze") === "1";
  if (pose === "gaze-right") motion.setGazeTarget(1, 0);
  if (pose === "gaze-left") motion.setGazeTarget(-1, 0);

  const POSES: Record<string, Record<string, number>> = {
    turn: { ParamAngleX: 30 },
    "turn-l": { ParamAngleX: -30 },
    nod: { ParamAngleY: 30 },
    closed: { ParamEyeLOpen: 0, ParamEyeROpen: 0 },
    blink: { ParamEyeLOpen: 0.25, ParamEyeROpen: 0.25 },
    sway: { ParamHairBackSway: 20 },
  };

  // ---- frame loop ----
  const armSm = { l: 0, r: 0, seeded: false };
  let lastTickMs = 0;
  const tick = (now: number) => {
    const dtMs = lastTickMs ? Math.min(100, now - lastTickMs) : 16;
    lastTickMs = now;
    // Cubism単独表示中は旧Live2D側が隠れて描画も止まっているので、
    // パラメータ計算・手ポーズ適用も省く（音声解析と口パクだけ残す）。
    const cubismSolo =
      document.body.classList.contains("cubism-active") &&
      !document.body.classList.contains("compare");
    if (cubismSolo) armSm.seeded = false; // 復帰時に古い腕位置から跳ばない
    if (!freeze && !cubismSolo && idleEl.checked) motion.update(now);
    if (!freeze && !cubismSolo && motion.activeMotion() === null) {
      const tx = followEl.checked ? gazeX : 0;
      const ty = followEl.checked ? gazeY : 0;
      const gazeK = 1 - Math.exp(-dtMs / 96);
      smX += (tx - smX) * gazeK;
      smY += (ty - smY) * gazeK;
      if (Math.abs(smX) > 0.004 || Math.abs(smY) > 0.004) {
        player.setParameter("ParamAngleX", smX * 26);
        player.setParameter("ParamAngleY", smY * 18);
      }
    }
    if (!freeze && !cubismSolo) {
      if (motion.activeMotion() !== null) {
        armSm.seeded = false;
      } else {
        if (!armSm.seeded) {
          armSm.l = player.getParameter("ParamArmL");
          armSm.r = player.getParameter("ParamArmR");
          armSm.seeded = true;
        }
        let tl = 0;
        let tr = 0;
        if (idleEl.checked) {
          const breath = player.getParameter("ParamBreath");
          const roll = player.getParameter("ParamBodyAngleZ");
          tl = breath * 1.6 + Math.sin(now * 0.0011) * 1.3 + roll * 0.3;
          tr = breath * 1.6 + Math.sin(now * 0.0011 + 0.6) * 1.3 + roll * 0.3;
        }
        const armK = 1 - Math.exp(-dtMs / 230);
        armSm.l += (tl - armSm.l) * armK;
        armSm.r += (tr - armSm.r) * armK;
        player.setParameter("ParamArmL", armSm.l);
        player.setParameter("ParamArmR", armSm.r);
      }
    }
    if (!freeze && (voice.playing || audioActive())) {
      const exprOwnsMouth =
        currentExpression !== null && mouthOverwriteExprs.has(currentExpression);
      if (audioActive()) analyseAudio(now, dtMs);
      if (voice.playing) analyseVoice(dtMs);
      if (!exprOwnsMouth) {
        if (voice.playing) {
          player.setParameter("ParamMouthOpenY", voice.mouth);
        } else if (audioActive()) {
          player.setParameter("ParamMouthOpenY", audio.mouth);
        }
      }
      if (avatarMotions.isCubism()) {
        avatarMotions.setCubismMouth(
          voice.playing ? voice.mouth : audioActive() ? audio.mouth : 0,
        );
      }
      if (audioActive()) {
        if (currentExpression === null) {
          player.setParameter("ParamMouthForm", audio.listen);
        }
        if (motion.activeMotion() === null) {
          player.setParameter("ParamBodyAngleY", audio.pulse * 2.5);
        }
      }
    }
    if (!voice.playing && !audioActive() && avatarMotions.isCubism()) {
      avatarMotions.setCubismMouth(0);
    }
    if (!cubismSolo) {
      for (const [id, v] of active) player.setParameter(id, v);
      if (!freeze) applyHandPose(now);
    }
    if (!cubismSolo && freeze && pose && POSES[pose]) {
      for (const [id, v] of Object.entries(POSES[pose])) player.setParameter(id, v);
    }
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
  player.start();
  // モーション再生中は Live2D キャンバスが隠れているので描画ループを止める。
  // 隠れたまま WebGL 描画を回し続けると内蔵GPUでモーションが重くなる。
  let playerRunning = true;
  new MutationObserver(() => {
    const playing =
      document.body.classList.contains("motion-playing") ||
      (document.body.classList.contains("cubism-active") &&
        !document.body.classList.contains("compare"));
    if (playing && playerRunning) { player.stop(); playerRunning = false; }
    else if (!playing && !playerRunning) { player.start(); playerRunning = true; }
  }).observe(document.body, { attributes: true, attributeFilter: ["class"] });

  w.__ikiReady = true;
  if (loadResult.failedTextures.length === 0) setStatus("準備完了");
}

main().catch((err) => {
  console.error(err);
  setStatus(`エラー: ${err instanceof Error ? err.message : String(err)}`, true);
  (window as unknown as Record<string, unknown>).__ikiError = String(err);
});