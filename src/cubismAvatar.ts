// 本物の Live2D Cubism モデル（.moc3）再生。
//
// 方式: PixiJS + pixi-live2d-display（MIT）を CDN から遅延読み込みする。
// Cubism Core（live2dcubismcore.min.js）は Live2D 社のプロプライエタリ
// ランタイムで、リポジトリへの同梱・再配布はしない。読み込み順は
//   1. ローカル配置 public/live2dcubismcore.min.js（gitignore 済み、
//      Cubism SDK for Web からユーザーが自分で置く場合）
//   2. Live2D 公式 CDN（cubism.live2d.com）
// の順で試す。モデル素材自体もリポジトリには入れず、
// public/avatars/<id>/runtime/ へローカル配置する（gitignore 済み）。
//
// 表情・視線・口パク・頷き等のタグ動作は、モーション更新後の
// beforeModelUpdate フックで標準パラメータへ上書きする。

/* eslint-disable @typescript-eslint/no-explicit-any */
type AnyObj = Record<string, any>;

const CORE_LOCAL = "live2dcubismcore.min.js";
const CORE_CDN =
  "https://cubism.live2d.com/sdk-web/cubismcore/live2dcubismcore.min.js";
const PIXI_CDN =
  "https://cdn.jsdelivr.net/npm/pixi.js@6.5.10/dist/browser/pixi.min.js";
const DISPLAY_CDN =
  "https://cdn.jsdelivr.net/npm/pixi-live2d-display@0.4.0/dist/cubism4.min.js";

const scriptPromises = new Map<string, Promise<void>>();

// SRI ハッシュ（値が空の間は integrity 属性を付けない）。
// TODO(SRI): ハッシュを生成して埋める:
//   curl -fsSL <URL> | openssl dgst -sha384 -binary | base64 -A
// （出力に "sha384-" を前置したものが integrity 値）
// CORE_CDN / CORE_LOCAL はバージョン未固定のため SRI 対象外
// （固定しない公式CDNを固定ハッシュで縛ると更新に追従できなくなる）。
const SCRIPT_INTEGRITY: Record<string, string> = {
  [PIXI_CDN]: "",
  [DISPLAY_CDN]: "",
};

// 固定係数（60fps前提の 0.18 / 0.14）を dt 依存に換算した時定数（ms）。
// tau = -dt / ln(1 - f)（dt = 1000/60ms）: f=0.18 → 約84ms、f=0.14 → 約111ms。
const EXPR_TAU_MS = 84;
const GAZE_TAU_MS = 111;

function dampFactor(dtMs: number, tauMs: number): number {
  return 1 - Math.exp(-Math.max(0, dtMs) / tauMs);
}

function loadScript(
  src: string,
  integrity: string = SCRIPT_INTEGRITY[src] ?? "",
): Promise<void> {
  const cached = scriptPromises.get(src);
  if (cached) return cached;
  const p = new Promise<void>((resolve, reject) => {
    const el = document.createElement("script");
    el.src = src;
    el.async = true;
    el.crossOrigin = "anonymous";
    if (integrity) el.integrity = integrity;
    el.onload = () => resolve();
    el.onerror = () => {
      scriptPromises.delete(src);
      el.remove();
      reject(new Error(`script load failed: ${src}`));
    };
    document.head.appendChild(el);
  });
  scriptPromises.set(src, p);
  return p;
}

async function loadRuntime(baseUrl: string): Promise<AnyObj> {
  const w = window as AnyObj;
  if (!w.Live2DCubismCore) {
    // ローカル配置があればそれを使い、無ければ公式CDNへ落とす。
    // 配信側のフォールバックでHTML等が返り onload しても、
    // グローバルが無ければ失敗としてCDNを試す。
    try {
      await loadScript(`${baseUrl}${CORE_LOCAL}`);
      if (!w.Live2DCubismCore) throw new Error("local core missing");
    } catch {
      scriptPromises.delete(`${baseUrl}${CORE_LOCAL}`);
      await loadScript(CORE_CDN);
    }
  }
  if (!w.Live2DCubismCore) throw new Error("Cubism Core が読み込めませんでした");
  if (!w.PIXI) {
    await loadScript(PIXI_CDN);
    if (!w.PIXI) scriptPromises.delete(PIXI_CDN);
  }
  if (!w.PIXI?.live2d?.Live2DModel) {
    await loadScript(DISPLAY_CDN);
    if (!w.PIXI?.live2d?.Live2DModel) scriptPromises.delete(DISPLAY_CDN);
  }
  if (!w.PIXI?.live2d?.Live2DModel) {
    throw new Error("pixi-live2d-display が読み込めませんでした");
  }
  return w.PIXI as AnyObj;
}

// 表情タグ → 標準パラメータの目標値。モデルに無いパラメータは無視される。
// 符号・強さはハル（受付）で目視確認前提の近似値。
const EXPRESSIONS: Record<string, Record<string, number>> = {
  smile: { ParamEyeLSmile: 0.8, ParamEyeRSmile: 0.8, ParamMouthForm: 1, ParamTere: 0.3, ParamCheek: 0.3 },
  laugh: { ParamEyeLSmile: 1, ParamEyeRSmile: 1, ParamMouthForm: 1, ParamTere: 0.4, ParamCheek: 0.4 },
  angry: {
    ParamBrowLAngle: -1, ParamBrowRAngle: -1,
    ParamBrowLY: -0.6, ParamBrowRY: -0.6, ParamMouthForm: -1,
  },
  sad: {
    ParamBrowLAngle: 1, ParamBrowRAngle: 1,
    ParamBrowLY: -0.4, ParamBrowRY: -0.4, ParamMouthForm: -0.8, ParamTear: 0.8, ParamTears: 0.8,
  },
  surprised: {
    ParamBrowLY: 1, ParamBrowRY: 1,
    ParamEyeLOpen: 1.2, ParamEyeROpen: 1.2, ParamMouthForm: 0,
  },
  nervous: {
    ParamBrowLAngle: 0.7, ParamBrowRAngle: 0.7,
    ParamMouthForm: -0.5, ParamTere: 1, ParamCheek: 0.6, ParamSweat: 0.5,
  },
  relieved: { ParamEyeLSmile: 0.5, ParamEyeRSmile: 0.5, ParamMouthForm: 0.6, ParamTere: 0.2, ParamCheek: 0.2 },
  shy: {
    ParamBrowLAngle: 0.5, ParamBrowRAngle: 0.5,
    ParamEyeLSmile: 0.4, ParamEyeRSmile: 0.4, ParamMouthForm: 0.4, ParamTere: 1, ParamCheek: 1,
  },
};

// 頷き等のタグ動作: 開始からの経過でパラメータへ加算する波形。
const TAG_MOTIONS: Record<
  string,
  { ms: number; apply: (t: number) => Record<string, number> }
> = {
  Nod: { ms: 700, apply: (t) => ({ ParamAngleY: Math.sin(t * Math.PI * 2) * 10 }) },
  Shake: { ms: 700, apply: (t) => ({ ParamAngleX: Math.sin(t * Math.PI * 3) * 12 }) },
  Tilt: { ms: 900, apply: (t) => ({ ParamAngleZ: Math.sin(t * Math.PI) * 10 }) },
  Droop: {
    ms: 1200,
    apply: (t) => ({
      ParamAngleY: -Math.sin(t * Math.PI) * 12,
      ParamBodyAngleY: -Math.sin(t * Math.PI) * 4,
    }),
  },
  Bounce: {
    ms: 800,
    apply: (t) => ({ ParamBodyAngleY: Math.abs(Math.sin(t * Math.PI * 2)) * 5 }),
  },
  Flinch: { ms: 450, apply: (t) => ({ ParamAngleY: Math.sin(t * Math.PI) * 8 }) },
};

/** モデルキャンバス内でキャラクターが占める範囲（キャンバス寸法に対する割合）。
 * ずんだもんのようにキャンバス上部に大きな余白があり絵柄が下寄りの
 * モデルで、絵柄の中心と大きさに合わせて配置するために宣言する。
 * 省略時はキャンバス全体（中心0.5,0.5・幅高さ1）として扱う（ハル等）。 */
export interface CubismView {
  centerX: number;
  centerY: number;
  width: number;
  height: number;
}

export interface CubismAvatar {
  /** モデルを読み込んで表示する。失敗時は例外（呼び出し側で従来アバター維持）。
   * idleIndex は待機モーションの通し番号。モーション終了後と表示開始時に
   * これを再生してニュートラルへ戻す（省略時は戻し先なし）。
   * expressions はタグID→model3.json の表情名（exp_angry 等）。
   * neutralExpression は表情解除時に戻すタグID（省略時は表情リセット）。 */
  show: (
    modelUrl: string,
    idleIndex?: number | null,
    expressions?: Record<string, string>,
    neutralExpression?: string | null,
    view?: CubismView | null,
    shouldShow?: () => boolean,
  ) => Promise<void>;
  hide: () => void;
  isVisible: () => boolean;
  /** durationMs を渡すとその時間（1周）後にニュートラルへ戻す。
   * 待機モーションが無いモデル（ずんだもん）用。素材の Loop 指定に
   * 関わらず表示ライブラリは1周で終わるが、最終ポーズが残るため
   * パラメータをデフォルト値へフェードさせて戻す */
  playMotion: (index: number, durationMs?: number) => boolean;
  playTag: (tag: string) => boolean;
  setExpression: (id: string | null) => void;
  setMouth: (value: number) => void;
  setGaze: (x: number, y: number) => void;
  clearGaze: () => void;
}

export function createCubismAvatar(container: HTMLElement): CubismAvatar {
  let app: AnyObj | null = null;
  let model: AnyObj | null = null;
  let loadedUrl: string | null = null;
  let visible = false;
  let mouth = 0;
  let expression: string | null = null;
  const exprValues = new Map<string, number>();
  let gazeTarget: { x: number; y: number } | null = null;
  const gaze = { x: 0, y: 0 };
  let tagMotion: { id: string; startedAt: number } | null = null;
  let idleIndex: number | null = null;
  let lastSmoothingAt = 0;
  let pendingShouldShow: (() => boolean) | undefined;
  let declaredExpressions: Record<string, string> = {};
  let declaredExpressionActive = false;
  // 宣言表情の適用世代。モーション再生中に新たに適用された表情は
  // モーション終了時の解除対象から外す（チップ操作の意図を尊重）
  let declaredExpressionToken = 0;
  let neutralExpression: string | null = null;
  let view: CubismView | null = null;
  let motionStopTimer: ReturnType<typeof setTimeout> | null = null;
  let motionToken = 0;
  // durationMs モーションの終了待ち。タイマーだけに頼ると、再生中に
  // 次のモーションが来た場合に前回のタイマーが消え、次も同優先度で
  // 弾かれて復帰が丸ごと消える（2026-12-15 実機: 半々戻らない）。
  // フレーム側で再生状態を見て終了を検知し、必ずニュートラルへ戻す。
  let pendingNeutral: {
    token: number;
    exprTokenAtStart: number;
    started: boolean;
    sawActing: boolean;
    target: AnyObj;
    startedAt: number;
    durationMs: number;
  } | null = null;
  // ?debug=1 計測用: 描画フレーム時点のパラメータ（表情の加算込み）。
  // フレーム外で読むと loadParameters 復元後で表情が見えないため。
  let debugFrameParams: Record<string, { v: number; def: number }> | null =
    null;
  const debugEnabled =
    new URLSearchParams(window.location.search).get("debug") === "1";
  // モーション終了後にパラメータをデフォルトへ戻すフェード
  let neutralFade: {
    startedAt: number;
    from: Map<string, { from: number; def: number }>;
  } | null =
    null;
  let idleAttemptAt = 0;
  let resizeObserver: ResizeObserver | null = null;
  let showChain: Promise<void> = Promise.resolve();

  const fit = () => {
    if (!app || !model) return;
    const w = container.clientWidth;
    const h = container.clientHeight;
    if (w <= 0 || h <= 0) return;
    app.renderer.resize(w, h);
    const mw = model.internalModel?.width || model.width || 1;
    const mh = model.internalModel?.height || model.height || 1;
    // 全身（上半身モデル含む）が収まるよう高さ基準で合わせる。
    // 横がはみ出す狭い画面（スマホ）では幅基準へ切り替える。
    // view 宣言があるモデルはキャンバス全体ではなく絵柄の範囲を
    // 基準にし、絵柄の中心が画面中心へ来るようずらす（ずんだもんは
    // キャンバス上部が余白で絵柄が下寄りのため、そのままだと
    // 小さく下に寄って下端が切れて見える。2026-12-15 実機観測）。
    const vw = view && view.width > 0 ? view.width : 1;
    const vh = view && view.height > 0 ? view.height : 1;
    const cx = view ? view.centerX : 0.5;
    const cy = view ? view.centerY : 0.5;
    const scale = Math.min((h * 0.98) / (mh * vh), (w * 0.98) / (mw * vw));
    model.scale.set(scale);
    model.position.set(
      w / 2 - (cx - 0.5) * mw * scale,
      h / 2 - (cy - 0.5) * mh * scale,
    );
  };

  // モーション終了後に待機モーションへ戻す。
  // ハルの model3.json は全モーションが無名グループ "" に入っていて、
  // ライブラリ標準の待機グループ "Idle" が無いため、終了後は最終ポーズの
  // パラメータが残ったまま止まる（2026-12-14 実機観測）。
  // 待機モーションを優先度1で再生し直すことでニュートラルへ戻す。
  // 失敗時（素材欠落等）に毎フレーム再試行しないよう間隔を空ける。
  const ensureIdle = () => {
    if (!model || !visible || idleIndex === null) return;
    const state = model.internalModel?.motionManager?.state;
    if (!state) return;
    // 何か再生中・予約中なら触らない（グループ名 "" は falsy なので
    // undefined との比較で判定する）
    if (state.currentPriority !== 0) return;
    if (state.reservedGroup !== undefined) return;
    if (state.reservedIdleGroup !== undefined) return;
    const now = performance.now();
    if (now - idleAttemptAt < 2000) return;
    idleAttemptAt = now;
    const target = model;
    const idx = idleIndex;
    // モデル更新の途中（beforeModelUpdate）でマネージャを触らない
    queueMicrotask(() => {
      if (model !== target || !visible) return;
      try {
        const p = target.motion("", idx, 1) as Promise<unknown> | undefined;
        p?.catch?.(() => {});
      } catch {
        // 戻せなくても表示は続ける。次の試行は間隔を空けてから
      }
    });
  };

  // 待機以外のモーション再生中かどうか。優先度は待機=1、通常モーション=2
  // （playMotion / ensureIdle 参照）。予約中も再生間近として扱う。
  const motionActing = (): boolean => {
    const state = model?.internalModel?.motionManager?.state;
    if (!state) return false;
    return (
      (typeof state.currentPriority === "number" && state.currentPriority > 1) ||
      (typeof state.reservedPriority === "number" && state.reservedPriority > 1)
    );
  };

  const clearMotionStop = () => {
    if (motionStopTimer !== null) {
      clearTimeout(motionStopTimer);
      motionStopTimer = null;
    }
  };

  const stopMotions = () => {
    clearMotionStop();
    pendingNeutral = null;
    motionToken++;
    try {
      model?.internalModel?.motionManager?.stopAllMotions?.();
    } catch {
      // 止められなくても表示は続ける
    }
  };

  // 待機モーションが無いモデルは、モーション終了後も最終ポーズの
  // パラメータが残る（ハルは待機モーションで戻している）。
  // 全パラメータをデフォルト値へ短くフェードさせてニュートラルへ戻す。
  // 物理演算・呼吸・視線・口パク系は対象外（各機構が毎フレーム書くため）。
  const startNeutralFade = () => {
    const core = model?.internalModel?.coreModel;
    if (!core?.getParameterValueById || !core?.getParameterDefaultValue) return;
    const ids: unknown = core._model?.parameters?.ids;
    if (!ids || typeof ids !== "object") return;
    const from = new Map<string, { from: number; def: number }>();
    let i = 0;
    for (const id of Object.values(ids as Record<string, unknown>)) {
      const index = i++;
      if (typeof id !== "string") continue;
      if (
        /Physics|Hair|Breath/.test(id) ||
        id === "ParamEyeBallX" ||
        id === "ParamEyeBallY" ||
        id === "ParamMouthOpenY"
      ) {
        continue;
      }
      try {
        const cur = core.getParameterValueById(id) as number;
        const def = core.getParameterDefaultValue(index) as number;
        if (Math.abs(cur - def) > 0.001) from.set(id, { from: cur, def });
      } catch {
        // 読めないパラメータは対象外
      }
    }
    if (from.size) neutralFade = { startedAt: performance.now(), from };
  };

  // 宣言表情の解除。hide やモデル再利用の再表示でも残らないよう共通化する
  const resetDeclaredExpression = () => {
    if (!declaredExpressionActive) return;
    declaredExpressionActive = false;
    const neutralName = neutralExpression
      ? declaredExpressions[neutralExpression]
      : undefined;
    try {
      if (neutralName && model?.expression) {
        const p = model.expression(neutralName) as
          | Promise<unknown>
          | undefined;
        p?.catch?.(() => {});
      } else {
        model?.internalModel?.motionManager?.expressionManager?.resetExpression?.();
      }
    } catch {
      // 表情が無いモデルでは何もしない
    }
  };

  const applyParams = () => {
    if (!model) return;
    ensureIdle();
    const core = model.internalModel?.coreModel;
    if (!core?.setParameterValueById) return;
    const set = (id: string, v: number) => {
      try {
        core.setParameterValueById(id, v);
      } catch {
        // モデルに無いパラメータは無視
      }
    };
    // Cubism モーションは表情とセットで作られている（ハルで実機確認）。
    // 再生中は表情タグの上書きを止めてモーション側の顔をそのまま出し、
    // 終了後に表情タグの顔へ戻す。モーションが無い文では従来通り
    // 表情タグで顔を作る。差分アバター側は表情＋モーション組み合わせのまま。
    const acting = motionActing();
    // durationMs モーションの終了検知。開始済みで再生状態が落ちたら、
    // 宣言表情を解除してニュートラル復帰フェードへ入る。タイマーが
    // 消えていてもここで必ず戻る。
    if (pendingNeutral?.started && acting) pendingNeutral.sawActing = true;
    if (
      pendingNeutral?.started &&
      pendingNeutral.sawActing &&
      !acting &&
      pendingNeutral.target === model &&
      visible
    ) {
      const pending = pendingNeutral;
      pendingNeutral = null;
      clearMotionStop();
      if (declaredExpressionToken === pending.exprTokenAtStart) {
        resetDeclaredExpression();
      }
      startNeutralFade();
    }
    // ニュートラル復帰フェード（表情・視線・口パクの上書きより前に書く。
    // それらは後段で上書きされるため競合しない）
    if (neutralFade && acting) {
      // モーションがまだ終わっていない（ロード遅延等）間は
      // 最終ポーズを拾い直し、フェード開始を後ろへずらす
      startNeutralFade();
    } else if (neutralFade) {
      const t = (performance.now() - neutralFade.startedAt) / 600;
      const k = t >= 1 ? 1 : t * t * (3 - 2 * t);
      for (const [id, v] of neutralFade.from) {
        set(id, v.from + (v.def - v.from) * k);
      }
      // 保存しないと次フレームの loadParameters で最終ポーズへ巻き戻る
      try {
        model.internalModel?.coreModel?.saveParameters?.();
      } catch {
        // 保存できなくてもそのフレームの描画には効く
      }
      if (t >= 1) neutralFade = null;
    }
    // 表情は目標値へ滑らかに寄せる（瞬時切替だと顔が跳ぶ）。
    // 再生中は一切書かない（0 を書くとモーション側の顔を潰す）。
    // exprValues は凍結し、終了後にそのまま表情タグの顔へ戻る。
    // 補間係数はフレームレート非依存にする（1-exp(-dt/tau)）。
    const smoothingNow = performance.now();
    const smoothingDtMs = Math.min(
      Math.max(
        lastSmoothingAt ? smoothingNow - lastSmoothingAt : 1000 / 60,
        0,
      ),
      100,
    );
    lastSmoothingAt = smoothingNow;
    const exprK = dampFactor(smoothingDtMs, EXPR_TAU_MS);
    const gazeK = dampFactor(smoothingDtMs, GAZE_TAU_MS);
    const targets = expression ? (EXPRESSIONS[expression] ?? {}) : {};
    const keys = acting
      ? new Set<string>()
      : new Set([...Object.keys(targets), ...exprValues.keys()]);
    for (const id of keys) {
      const target = targets[id] ?? 0;
      const cur = exprValues.get(id) ?? 0;
      const next = cur + (target - cur) * exprK;
      if (Math.abs(target - next) < 0.005) {
        if (target === 0) exprValues.delete(id);
        else exprValues.set(id, target);
        set(id, target);
      } else {
        exprValues.set(id, next);
        set(id, next);
      }
    }
    // 視線追従（目玉＋顔の向きを少し）
    const gt = gazeTarget ?? { x: 0, y: 0 };
    gaze.x += (gt.x - gaze.x) * gazeK;
    gaze.y += (gt.y - gaze.y) * gazeK;
    // 視線は毎フレーム適用する（0へ戻る過程で凍結させない）。
    // 頷き等のタグ動作は視線の角度へ加算する。
    // 視線の顔角度もモーション再生中は書かない（モーションの首の動きを
    // 潰さないため）。目玉だけは追従を続ける。
    const offsets: Record<string, number> = acting
      ? { ParamEyeBallX: gaze.x, ParamEyeBallY: gaze.y }
      : {
          ParamEyeBallX: gaze.x,
          ParamEyeBallY: gaze.y,
          ParamAngleX: gaze.x * 18,
          ParamAngleY: gaze.y * 12,
        };
    if (tagMotion) {
      const def = TAG_MOTIONS[tagMotion.id];
      const t = (performance.now() - tagMotion.startedAt) / def.ms;
      if (t >= 1) {
        tagMotion = null;
      } else if (!acting) {
        for (const [id, v] of Object.entries(def.apply(t))) {
          offsets[id] = (offsets[id] ?? 0) + v;
        }
      }
    }
    for (const [id, v] of Object.entries(offsets)) set(id, v);
    // 口パクは最後に上書きする（表情・モーションに潰されないように）
    set("ParamMouthOpenY", Math.max(0, Math.min(1, mouth)));
    if (debugEnabled) {
      const ids: unknown = core._model?.parameters?.ids;
      if (ids && typeof ids === "object") {
        const captured: Record<string, { v: number; def: number }> = {};
        let i = 0;
        for (const id of Object.values(ids as Record<string, unknown>)) {
          const index = i++;
          if (typeof id !== "string") continue;
          try {
            captured[id] = {
              v: core.getParameterValueById(id) as number,
              def: core.getParameterDefaultValue(index) as number,
            };
          } catch {
            // 読めないパラメータは対象外
          }
        }
        debugFrameParams = captured;
      }
    }
  };

  // 計測用デバッグフック（?debug=1 の時だけ公開）。パラメータの現在値と
  // デフォルト値、モーションマネージャ状態を返す。実機の「戻らない」系
  // 不具合をスクリーンショット目視ではなく数値で判定するために使う。
  if (debugEnabled) {
    (window as AnyObj).__cubismSnapshot = () => {
      const state = model?.internalModel?.motionManager?.state;
      return {
        visible,
        loadedUrl,
        declaredExpressionActive,
        neutralFade: neutralFade !== null,
        pendingNeutral: pendingNeutral !== null,
        currentPriority: state?.currentPriority ?? null,
        reservedPriority: state?.reservedPriority ?? null,
        params: debugFrameParams ?? {},
      };
    };
  }

  const destroyModel = () => {
    if (model) {
      try {
        model.destroy({ children: true, texture: true, baseTexture: true });
      } catch {
        // 破棄失敗は表示切替を止めない
      }
      model = null;
      loadedUrl = null;
    }
  };

  const showImpl = async (
    modelUrl: string,
    idle?: number | null,
    expressions?: Record<string, string>,
    neutral?: string | null,
    nextView?: CubismView | null,
  ) => {
      // 状態の確定はロード成功後。切替中・失敗時に表示中アバター
      // （ハル等）へ新アバターの待機・表情宣言が漏れないようにする
      const nextIdle = typeof idle === "number" ? idle : null;
      const nextExpressions = expressions ?? {};
      const nextNeutral = neutral ?? null;
      const PIXI = await loadRuntime(import.meta.env.BASE_URL);
      if (!app) {
        app = new PIXI.Application({
          resizeTo: container,
          backgroundAlpha: 0,
          antialias: true,
          // 内蔵GPU前提で解像度を抑える（既存ビューアと同じ上限）
          resolution: Math.min(window.devicePixelRatio || 1, 1.5),
          autoDensity: true,
        });
        // 内蔵GPU前提で約30fps上限（60Hz環境で実効20fpsに落ちないよう32）
        (app as AnyObj).ticker.maxFPS = 32;
        container.appendChild((app as AnyObj).view as HTMLCanvasElement);
        resizeObserver = new ResizeObserver(fit);
        resizeObserver.observe(container);
      }
      if (loadedUrl !== modelUrl || !model) {
        const loaded = await PIXI.live2d.Live2DModel.from(modelUrl, {
          autoInteract: false,
        });
        stopMotions();
        neutralFade = null;
        declaredExpressionActive = false;
        destroyModel();
        model = loaded;
        loadedUrl = modelUrl;
        loaded.anchor?.set?.(0.5, 0.5);
        loaded.internalModel?.on?.("beforeModelUpdate", applyParams);
        (app as AnyObj).stage.addChild(loaded);
      } else {
        // 同じモデルの再表示: 前回の宣言表情・ポーズを持ち越さない
        resetDeclaredExpression();
        stopMotions();
        startNeutralFade();
      }
      idleIndex = nextIdle;
      declaredExpressions = nextExpressions;
      neutralExpression = nextNeutral;
      view =
        nextView &&
        [nextView.centerX, nextView.centerY, nextView.width, nextView.height].every(
          (n) => typeof n === "number" && Number.isFinite(n),
        ) &&
        nextView.centerX >= 0 &&
        nextView.centerX <= 1 &&
        nextView.centerY >= 0 &&
        nextView.centerY <= 1 &&
        nextView.width > 0 &&
        nextView.width <= 1 &&
        nextView.height > 0 &&
        nextView.height <= 1
          ? nextView
          : null;
      idleAttemptAt = 0;
      if (pendingShouldShow && !pendingShouldShow()) {
        pendingShouldShow = undefined;
        return;
      }
      container.classList.remove("hidden");
      visible = true;
      (app as AnyObj).ticker.start();
      fit();
  };

  return {
    show(
      modelUrl: string,
      idle?: number | null,
      expressions?: Record<string, string>,
      neutral?: string | null,
      nextView?: CubismView | null,
      shouldShow?: () => boolean,
    ) {
      // 並行呼び出しで Application が重複生成されないよう直列化する
      const run = showChain.then(async () => {
        if (shouldShow && !shouldShow()) return;
        pendingShouldShow = shouldShow;
        try {
          await showImpl(modelUrl, idle, expressions, neutral, nextView);
        } finally {
          if (pendingShouldShow === shouldShow) pendingShouldShow = undefined;
        }
      });
      showChain = run.catch(() => {});
      return run;
    },
    hide() {
      lastSmoothingAt = 0;
      visible = false;
      container.classList.add("hidden");
      // 隠れている間は描画を止める（内蔵GPU対策。既存モーション再生と同じ方針）
      app?.ticker.stop();
      // モーションが再表示時に再生中のまま残らないよう止める
      stopMotions();
      neutralFade = null;
      resetDeclaredExpression();
      mouth = 0;
      tagMotion = null;
      expression = null;
      exprValues.clear();
      gazeTarget = null;
      gaze.x = 0;
      gaze.y = 0;
    },
    isVisible: () => visible,
    playMotion(index: number, durationMs?: number) {
      if (!model || !visible) return false;
      try {
        // 再生中のモーションは止めてから始める。同優先度（2）のままだと
        // 後続モーションが弾かれ、前回の復帰タイマーだけが消えて
        // 最終ポーズが残り続ける（2026-12-15 実機: 半々戻らない）。
        // 新しい文・チップのモーションを優先する割り込み再生にする。
        if (index !== idleIndex) {
          try {
            model.internalModel?.motionManager?.stopAllMotions?.();
          } catch {
            // 止められなくても再生を試みる
          }
        }
        // 待機モーション自体は優先度1、それ以外は優先度2（通常）。
        // 終了後は ensureIdle が待機へ戻す
        const p = model.motion("", index, index === idleIndex ? 1 : 2) as
          | Promise<unknown>
          | undefined;
        clearMotionStop();
        const token = ++motionToken;
        const exprTokenAtStart = declaredExpressionToken;
        neutralFade = null;
        pendingNeutral = null;
        if (durationMs && durationMs > 0 && index !== idleIndex) {
          // 1周（durationMs）終わったらニュートラルへ戻す。終了検知は
          // フレーム側（applyParams の pendingNeutral）で行い、ここでは
          // 開始の確定と、状態が落ちない場合の強制終了タイマーだけ張る。
          const target = model;
          const pending = {
            token,
            exprTokenAtStart,
            started: false,
            sawActing: false,
            target,
            startedAt: performance.now(),
            durationMs,
          };
          pendingNeutral = pending;
          const finishNow = () => {
            if (model !== target || !visible || token !== motionToken) return;
            if (pendingNeutral !== pending) return;
            pendingNeutral = null;
            clearMotionStop();
            // 宣言表情（ポーズ含む）が残っていると、表情マネージャが
            // 毎フレーム腕等のパラメータを書き戻してフェード復帰を
            // 打ち消すため、終了時点で表情も解除してデフォルトへ戻す。
            if (declaredExpressionToken === exprTokenAtStart) {
              resetDeclaredExpression();
            }
            startNeutralFade();
          };
          const armForceTimer = () => {
            if (model !== target || !visible || token !== motionToken) return;
            clearMotionStop();
            // ループ素材や状態が落ちない場合の保険。1周＋猶予を過ぎたら
            // 止めて戻す（素材は1周で停止する仕様）。
            motionStopTimer = setTimeout(() => {
              motionStopTimer = null;
              try {
                target.internalModel?.motionManager?.stopAllMotions?.();
              } catch {
                // 止められなくてもフェードで戻す
              }
              finishNow();
            }, durationMs + 2000);
          };
          if (p && typeof p.then === "function") {
            p.then(
              (started) => {
                if (token !== motionToken) return;
                if (started === false) {
                  // 弾かれた・素材が無い等で始まらなかった場合も、
                  // 前のポーズを残さずニュートラルへ戻す
                  finishNow();
                } else {
                  pending.started = true;
                  pending.startedAt = performance.now();
                  armForceTimer();
                }
              },
              () => {
                if (token === motionToken) finishNow();
              },
            );
          } else {
            pending.started = true;
            armForceTimer();
          }
        } else {
          p?.catch?.(() => {});
        }
        return true;
      } catch {
        return false;
      }
    },
    playTag(tag: string) {
      if (!model || !visible || !TAG_MOTIONS[tag]) return false;
      tagMotion = { id: tag, startedAt: performance.now() };
      return true;
    },
    setExpression(id: string | null) {
      // 宣言の表情ファイル（exp_angry 等）を引くタグはモデル側の表情を
      // そのまま再生する（ずんだもんの zunda-exp-* / zunda-pose-*）。
      const declared = id ? declaredExpressions[id] : undefined;
      if (declared) {
        expression = null;
        // 意味タグの上書き値は書かずに捨てる。モデル更新で
        // モーション＋表情ファイルから再計算されるため、0 を書くと
        // 表情ファイル側の同パラメータを潰してしまう
        exprValues.clear();
        declaredExpressionActive = true;
        declaredExpressionToken++;
        try {
          const p = model?.expression?.(declared) as
            | Promise<unknown>
            | undefined;
          p?.catch?.(() => {});
        } catch {
          // 表情が無いモデルでは何もしない
        }
        return;
      }
      // 意味タグ／解除時は、宣言のニュートラル表情へ戻すか表情を
      // リセットしてからパラメータ上書きで顔を作る（表情ファイルの残りを消す）。
      resetDeclaredExpression();
      expression = id && EXPRESSIONS[id] ? id : null;
    },
    setMouth(value: number) {
      mouth = value;
    },
    setGaze(x: number, y: number) {
      gazeTarget = { x, y };
    },
    clearGaze() {
      gazeTarget = null;
    },
  };
}
