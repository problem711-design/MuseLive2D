// アバターパッケージ宣言に基づく腕モーション再生。
// 宣言に無いモーションは引かず、fallbacks を辿って代替する。
// 再生方式: 土台（腕消し立ち絵）は常時不透明で固定し、フレーム遷移は
// 次フレームを不透明で下に置いて前フレームだけフェードアウトさせる
// （両方向クロスフェードだと裏の髪が透けてチラつくため）。
import {
  createCubismAvatar,
  type CubismAvatar,
  type CubismView,
} from "./cubismAvatar";

interface MotionFrame {
  file: string;
  x: number;
  y: number;
  w?: number;
  h?: number;
}
interface MotionDecl {
  label: string;
  /** 動作の説明（対応表）。チップのツールチップと参照用 */
  description?: string;
  frames?: MotionFrame[];
  frameMs?: number;
  holdMs?: number;
  /** kind="cubism" のアバター用: model3.json 内モーションの通し番号 */
  cubismIndex?: number;
  /** ループ仕様モーションを1周で止めるための長さ（ms）。
   * ずんだもんのように待機モーションが無く全モーションがループする
   * モデルで宣言する。省略時は止めない（ハルの待機復帰方式） */
  durationMs?: number;
}
/** 表情ファイル宣言: タグID→model3.json の表情名。
 * 文字列（名前だけ）か {name, label, description} のどちらでもよい */
type ExpressionDecl =
  | string
  | { name: string; label?: string; description?: string };
interface AvatarDecl {
  id: string;
  label: string;
  /** 省略時は差分フレーム方式。"cubism" は本物の .moc3 モデル */
  kind?: string;
  /** kind="cubism" の model3.json への相対パス */
  model?: string;
  /** kind="cubism" の待機モーションID（motions のキー）。
   * モーション終了後にここへ戻す。省略時は "idle" / "*-idle" を探す */
  idleMotion?: string;
  stage: { width: number; height: number };
  base?: string;
  baseNoArms?: string;
  motions: Record<string, MotionDecl>;
  fallbacks?: Record<string, string>;
  /** 表情タグ単独の文で引くモーション（表情ID→モーションID）。
   * Cubism モデルは表情とモーションがセットのため、強い表情だけ
   * モーションごと再生する。宣言に無い表情は顔だけ変える */
  expressionMotions?: Record<string, string>;
  /** 表情ファイルを持つ Cubism モデル用: タグID→表情名。
   * 例: ずんだもんの zunda-exp-angry → exp_angry。
   * チップにも動作名ラベルで並び、タグでも引ける */
  expressions?: Record<string, ExpressionDecl>;
  /** 表情解除時に戻す expressions のキー（省略時は表情リセット） */
  neutralExpression?: string;
  /** kind="cubism" 用: モデルキャンバス内で絵柄が占める範囲（割合）。
   * 余白が大きく絵柄が偏るモデル（ずんだもん）で配置を合わせる。
   * 省略時はキャンバス全体を基準にする */
  view?: CubismView;
}
interface AvatarIndex {
  avatars: { id: string; label: string; motions: string[] }[];
}

export interface AvatarMotions {
  play: (motionId: string) => boolean;
  has: (motionId: string) => boolean;
  /** 表情タグ単独の文で引くモーションID（宣言 expressionMotions）。
   * 割り当てが無い・解決できない場合は null */
  expressionMotion: (expressionId: string) => string | null;
  currentAvatar: () => string | null;
  /** 現在のアバターが Cubism モデルかどうか */
  isCubism: () => boolean;
  /** Cubism 表示中のみ有効。差分方式では何もしない */
  setCubismExpression: (id: string | null) => void;
  setCubismMouth: (value: number) => void;
  setCubismGaze: (x: number, y: number) => void;
  clearCubismGaze: () => void;
  playCubismTag: (tag: string) => boolean;
  /** 並べて比較: Cubism と差分アバターを左右に並べる */
  setCompare: (on: boolean) => Promise<boolean>;
  /** ブリッジの avatar_changed 通知を受けて表示アバターを切り替える。 */
  applyRemoteAvatar: (avatarId: string | null, avatars?: { id: string; label: string }[]) => void;
  /** 再生中のみ一時表示アバターを切り替える（null で基準アバターへ戻す）。 */
  applyTemporaryAvatar: (avatarId: string | null) => Promise<void>;
}

export async function initAvatarMotions(
  onStatus?: (text: string, error?: boolean) => void,
): Promise<AvatarMotions> {
  const baseUrl = import.meta.env.BASE_URL;
  const overlay = document.getElementById("avatar-motion-overlay") as HTMLElement | null;
  const baseImg = document.getElementById("avatar-motion-base") as HTMLImageElement | null;
  const frameA = document.getElementById("avatar-motion-frame-a") as HTMLImageElement | null;
  const frameB = document.getElementById("avatar-motion-frame-b") as HTMLImageElement | null;
  const chipsEl = document.getElementById("avatar-motions") as HTMLElement | null;
  const selectEl = document.getElementById("avatar-select") as HTMLSelectElement | null;
  const noop: AvatarMotions = {
    play: () => false,
    has: () => false,
    expressionMotion: () => null,
    currentAvatar: () => null,
    isCubism: () => false,
    setCubismExpression: () => {},
    setCubismMouth: () => {},
    setCubismGaze: () => {},
    clearCubismGaze: () => {},
    playCubismTag: () => false,
    setCompare: async () => false,
    applyRemoteAvatar: () => {},
    applyTemporaryAvatar: async () => {},
  };
  if (!overlay || !baseImg || !frameA || !frameB) return noop;

  let index: AvatarIndex;
  try {
    const res = await fetch(`${baseUrl}avatars/index.json`, { cache: "no-cache" });
    if (!res.ok) return noop;
    index = (await res.json()) as AvatarIndex;
  } catch {
    return noop;
  }
  if (!index.avatars?.length) return noop;

  const cubismEl = document.getElementById("cubism-stage") as HTMLElement | null;
  let cubism: CubismAvatar | null = null;
  const getCubism = (): CubismAvatar | null => {
    if (!cubismEl) return null;
    cubism ??= createCubismAvatar(cubismEl);
    return cubism;
  };
  const urlAvatar = new URLSearchParams(location.search).get("avatar");
  let decl: AvatarDecl | null = null;
  let baseAvatarId: string | null = null;
  let overrideAvatarId: string | null = null;
  let playToken = 0;
  let loadToken = 0;

  const resolve = (motionId: string): string | null => {
    if (!decl) return null;
    const seen = new Set<string>();
    let cur: string | undefined = motionId;
    while (cur && !seen.has(cur)) {
      if (Object.hasOwn(decl.motions, cur)) {
        const m = decl.motions[cur];
        const valid =
          decl.kind === "cubism"
            ? typeof m.cubismIndex === "number"
            : Boolean(m.frames?.length);
        if (valid) return cur;
      }
      seen.add(cur);
      cur = decl.fallbacks?.[cur];
    }
    return null;
  };

  const place = (img: HTMLImageElement, frame: MotionFrame) => {
    if (!decl || !(decl.stage.width > 0) || !(decl.stage.height > 0)) return;
    const src = `${baseUrl}avatars/${decl.id}/${frame.file}`;
    // 同じ画像の再設定はデコードし直しになるので避ける（逆再生で頻出）。
    // 読込失敗時（naturalWidth 0）は再設定してリトライする。
    if (img.dataset.src !== src || (img.complete && img.naturalWidth === 0)) {
      img.dataset.src = src;
      // 新しい画像がデコードできるまで隠す。src 切替直後は前の画像が
      // 新しい枠（left/top/width/height）で描かれるため、そのまま出すと
      // 前モーションの腕が引き伸ばされて大きくズレて見える
      // （2026-12-14 実機: 連続再生の3文目ガッツポーズで観測）。
      img.style.visibility = "hidden";
      img.src = src;
    }
    img.style.left = `${(frame.x / decl.stage.width) * 100}%`;
    img.style.top = `${(frame.y / decl.stage.height) * 100}%`;
    img.style.width = frame.w ? `${(frame.w / decl.stage.width) * 100}%` : "auto";
    img.style.height = frame.h ? `${(frame.h / decl.stage.height) * 100}%` : "auto";
  };

  const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

  // src 切替直後に表示すると前の画像が一瞬残るため、デコード完了を待つ。
  // 完了前に表示すると前の画像が新しい枠で描かれてズレて見えるので、
  // 上限まで待っても間に合わないフレームは表示せず飛ばす（false を返す）。
  const decodeReady = async (img: HTMLImageElement): Promise<boolean> => {
    if (img.dataset.decoded === img.dataset.src && img.naturalWidth > 0) {
      img.style.visibility = "visible";
      return true;
    }
    try {
      await Promise.race([img.decode(), wait(800)]);
    } catch {
      // デコード失敗（404等）は表示しない
      return false;
    }
    if (img.complete && img.naturalWidth > 0) {
      img.dataset.decoded = img.dataset.src;
      img.style.visibility = "visible";
      return true;
    }
    return false;
  };

  const resetFrames = () => {
    for (const img of [frameA, frameB]) {
      img.style.transition = "none";
      img.style.opacity = "0";
    }
  };

  // オーバーレイの表示矩形を Live2D 側の framing（main.ts frame()）と
  // 同じ計算で合わせる。Live2D はモデル高さの 1.05 倍・幅の 1.06 倍を
  // 最小の表示範囲として余白付きで収めるため、オーバーレイを画面高
  // 100% で出すとモーション時だけ約5%アップして見える。スマホの
  // ような狭い画面では幅制限で縦横比まで崩れるので、矩形そのものを
  // ここで決める（CSS の height:100% + aspect-ratio には頼らない）。
  const layoutOverlay = () => {
    if (!decl || !overlay) return;
    const parent = overlay.parentElement;
    const w = parent?.clientWidth ?? window.innerWidth;
    const h = parent?.clientHeight ?? window.innerHeight;
    const mw = decl.stage.width;
    const mh = decl.stage.height;
    if (w <= 0 || h <= 0 || mw <= 0 || mh <= 0) return;
    const aspect = w / h;
    let vh = mh * 1.05;
    let vw = vh * aspect;
    if (vw < mw * 1.06) {
      vw = mw * 1.06;
      vh = vw / aspect;
    }
    overlay.style.width = `${(mw / vw) * w}px`;
    overlay.style.height = `${(mh / vh) * h}px`;
  };
  // Live2D 側と同じくコンテナのサイズ変更に追従する（パネル開閉等、
  // ウィンドウサイズが変わらないレイアウト変更でも矩形を合わせ直す）
  if (overlay.parentElement && typeof ResizeObserver !== "undefined") {
    new ResizeObserver(layoutOverlay).observe(overlay.parentElement);
  } else {
    window.addEventListener("resize", layoutOverlay);
  }

  // 再生中は Live2D キャンバスを隠す。腕消し土台は透明PNGなので、
  // 下の立ち絵（腕あり）が透けて二重描画になるため。
  const setStageHidden = (hidden: boolean) => {
    document.body.classList.toggle("motion-playing", hidden);
  };

  async function play(motionId: string): Promise<boolean> {
    const resolved = resolve(motionId);
    if (!resolved || !decl) return false;
    if (decl.kind === "cubism") {
      const motion = decl.motions[resolved];
      const idx = motion.cubismIndex;
      return typeof idx === "number"
        ? (getCubism()?.playMotion(idx, motion.durationMs) ?? false)
        : false;
    }
    if (!overlay || !baseImg || !frameA || !frameB || !decl.baseNoArms) return false;
    const motion = decl.motions[resolved];
    const token = ++playToken;
    // 前回再生の最終フレームが残らないよう開始前にリセットする
    resetFrames();
    const baseSrc = `${baseUrl}avatars/${decl.id}/${decl.baseNoArms}`;
    if (baseImg.dataset.src !== baseSrc || (baseImg.complete && baseImg.naturalWidth === 0)) {
      baseImg.dataset.src = baseSrc;
      baseImg.style.visibility = "hidden";
      baseImg.src = baseSrc;
    }
    try {
      if (!(await decodeReady(baseImg))) {
        // 土台が用意できない時はオーバーレイを出さず立ち絵のままにする
        if (token === playToken) {
          overlay.classList.add("hidden");
          setStageHidden(false);
          resetFrames();
        }
        return true;
      }
    } catch {
      // 前モーションの後片付けが割り込みで省略されている場合に備え、
      // 現行トークンならステージ表示を復帰させる
      if (token === playToken) {
        overlay.classList.add("hidden");
        setStageHidden(false);
        resetFrames();
      }
      return true;
    }
    if (token !== playToken) return true;
    layoutOverlay();
    overlay.classList.remove("hidden");
    setStageHidden(true);
    try {
      const frameMs = motion.frameMs ?? 120;
      const frames = motion.frames ?? [];
      const seq = [...frames, ...[...frames].reverse().slice(1)];
      let front = frameA;
      let back = frameB;
      for (let i = 0; i < seq.length; i++) {
        if (token !== playToken) return true;
        place(back, seq[i]);
        const ready = await decodeReady(back);
        if (token !== playToken) return true;
        const isHoldFrame = i === frames.length - 1;
        if (!ready) {
          // デコードが間に合わないフレームは出さない。前の画像を
          // 新しい枠で出すと大きくズレて見えるため、前のフレームを残す。
          await wait(isHoldFrame ? (motion.holdMs ?? 600) : frameMs);
          continue;
        }
        back.style.transition = "none";
        back.style.opacity = "1";
        back.style.zIndex = "1";
        front.style.zIndex = "2";
        front.style.transition = `opacity ${Math.min(85, frameMs)}ms linear`;
        front.style.opacity = "0";
        [front, back] = [back, front];
        const isHold = i === frames.length - 1;
        await wait(isHold ? (motion.holdMs ?? 600) : frameMs);
      }
      return true;
    } finally {
      // 例外時もキャンバスを非表示のまま残さない。後続の再生に
      // 置き換わっている（token が古い）場合は後続側が管理する。
      if (token === playToken) {
        overlay.classList.add("hidden");
        setStageHidden(false);
        resetFrames();
      }
    }
  }

  const preload = (d: AvatarDecl) => {
    if (d.kind === "cubism" || !d.baseNoArms) return;
    // base と各モーション1フレーム目は切替直後の表示に必要なので先に同期的に decode する。
    // 残りは切替直後の表示には不要なため、2並列で段階的に decode する。
    const priority = new Set<string>([d.baseNoArms]);
    const rest: string[] = [];
    const seen = new Set<string>(priority);
    for (const motion of Object.values(d.motions)) {
      (motion.frames ?? []).forEach((frame, i) => {
        if (seen.has(frame.file)) return;
        seen.add(frame.file);
        if (i === 0) priority.add(frame.file);
        else rest.push(frame.file);
      });
    }
    const startDecode = (file: string): Promise<void> => {
      const img = new Image();
      img.src = `${baseUrl}avatars/${d.id}/${file}`;
      return img.decode().catch(() => {});
    };
    for (const file of priority) void startDecode(file);
    const queue = [...rest];
    let active = 0;
    const schedule = (cb: () => void) => {
      const w = window as unknown as {
        requestIdleCallback?: (cb: IdleRequestCallback) => number;
      };
      if (typeof w.requestIdleCallback === "function") w.requestIdleCallback(() => cb());
      else cb();
    };
    const pump = () => {
      while (active < 2 && queue.length > 0) {
        const file = queue.shift() as string;
        active++;
        schedule(() => {
          void startDecode(file).finally(() => {
            active--;
            pump();
          });
        });
      }
    };
    pump();
  };

  // モーションチップ（動作名）を宣言から描く。Cubism の表示成否に
  // 関わらず宣言が読めた時点で出す（表示失敗時に前のチップが残ると
  // 「モーション名が出ていない」ように見えるため）。
  const renderChips = (d: AvatarDecl | null, enabled = true) => {
    if (!chipsEl) return;
    chipsEl.replaceChildren();
    if (!d?.motions) return;
    for (const [id, motion] of Object.entries(d.motions)) {
      const btn = document.createElement("button");
      btn.type = "button";
      // 表示切替完了前は押せないようにする（旧宣言で再生される競合防止）
      btn.disabled = !enabled;
      btn.textContent = motion.label ?? id;
      // 表に出すのは動作名だけ。description（対応表の全文）は
      // 宣言とブリーフに残し、Muse が参照する用（UI には出さない）。
      btn.title = motion.label ?? id;
      btn.addEventListener("click", () => void play(id));
      chipsEl.appendChild(btn);
    }
    // 表情ファイルもチップに並べる（ずんだもんの表情・ポーズ）。
    // クリックでその表情を適用する。解除は表情ボタンの「通常」から。
    for (const [id, expr] of Object.entries(d.expressions ?? {})) {
      const label = typeof expr === "string" ? id : (expr.label ?? id);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.disabled = !enabled;
      btn.textContent = label;
      btn.title = label;
      btn.addEventListener("click", () => getCubism()?.setExpression(id));
      chipsEl.appendChild(btn);
    }
  };

  async function loadAvatar(avatarId: string, opts?: { temporary?: boolean }) {
    const temporary = Boolean(opts?.temporary);
    if (!temporary) {
      baseAvatarId = avatarId;
      overrideAvatarId = null;
    }
    const token = ++loadToken;
    let loaded: AvatarDecl;
    try {
      const res = await fetch(`${baseUrl}avatars/${encodeURIComponent(avatarId)}/avatar.json`, {
        cache: "no-cache",
      });
      if (!res.ok) return;
      loaded = (await res.json()) as AvatarDecl;
    } catch {
      return;
    }
    // 高速切替で古い fetch が新しい宣言を上書きしない
    if (token !== loadToken) return;
    if (loaded.id !== avatarId) return;
    if (!(loaded.stage?.width > 0) || !(loaded.stage?.height > 0)) return;
    // 宣言が読めた時点でチップを出す。Cubism 表示に失敗した場合は
    // 現在のアバターのチップへ戻す（下の失敗経路で renderChips(decl)）。
    renderChips(loaded, false);
    if (loaded.kind === "cubism") {
      // 素材未配置・CDN不達などで失敗したら現在のアバターを維持する
      const ctl = getCubism();
      if (!ctl || !loaded.model) {
        onStatus?.(`${loaded.label} を表示できません（Cubism表示先がありません）`, true);
        renderChips(decl);
        if (selectEl && decl) selectEl.value = decl.id;
        if (!decl && index.avatars[0] && index.avatars[0].id !== avatarId) {
          void loadAvatar(index.avatars[0].id);
        }
        return;
      }
      try {
        onStatus?.(`${loaded.label} を読み込み中…`);
        // 待機モーションの通し番号を渡す。終了後にニュートラルへ戻すため
        const idleId =
          loaded.idleMotion ??
          Object.keys(loaded.motions).find(
            (id) => id === "idle" || id.endsWith("-idle"),
          );
        const idleIdx = idleId ? loaded.motions[idleId]?.cubismIndex : undefined;
        // 表情宣言をタグID→表情名へ正規化して渡す
        const expressions: Record<string, string> = {};
        for (const [id, expr] of Object.entries(loaded.expressions ?? {})) {
          const name = typeof expr === "string" ? expr : expr?.name;
          if (typeof name === "string" && name) expressions[id] = name;
        }
        const v = loaded.view;
        const view =
          v &&
          [v.centerX, v.centerY, v.width, v.height].every(
            (n) => typeof n === "number" && Number.isFinite(n),
          ) &&
          v.centerX >= 0 &&
          v.centerX <= 1 &&
          v.centerY >= 0 &&
          v.centerY <= 1 &&
          v.width > 0 &&
          v.width <= 1 &&
          v.height > 0 &&
          v.height <= 1
            ? v
            : null;
        // show() 開始前に別アバターへ切り替わっていたら、古い側を表示しない
        if (token !== loadToken) return;
        // show() 内部でも loadToken を確認し、await 中に非Cubism等へ
        // 切り替わっていたら表示自体を抑止する（一瞬表示する競合防止）。
        await ctl.show(
          `${baseUrl}avatars/${loaded.id}/${loaded.model}`,
          typeof idleIdx === "number" ? idleIdx : null,
          expressions,
          loaded.neutralExpression ?? null,
          view,
          () => token === loadToken,
        );
      } catch (e) {
        // 古い世代の失敗で新しいアバターの表示・フォールバックを上書きしない
        if (token !== loadToken) return;
        onStatus?.(
          `${loaded.label} の読み込みに失敗しました（素材配置と回線を確認）: ${e instanceof Error ? e.message : String(e)}`,
          true,
        );
        renderChips(decl);
        if (selectEl && decl) selectEl.value = decl.id;
        if (!decl && index.avatars[0] && index.avatars[0].id !== avatarId) {
          void loadAvatar(index.avatars[0].id);
        }
        return;
      }
      if (token !== loadToken) {
        // await 中に別アバターへ切り替わっていたら、show() が表示した古い
        // モデルをこの世代で即座に隠す（次の世代の show() は showChain 上で
        // 直列化され、ここでの hide の後に表示するので新しい側を隠さない）。
        ctl.hide();
        return;
      }
      document.body.classList.add("cubism-active");
      onStatus?.(`${loaded.label} を表示中`);
    } else {
      document.body.classList.remove("cubism-active", "compare");
      cubism?.hide();
    }
    decl = loaded;
    playToken++; // 再生中の旧アバターのモーションを止める
    overlay?.classList.add("hidden");
    setStageHidden(false);
    resetFrames();
    preload(decl);
    if (selectEl) {
      if (![...selectEl.options].some((o) => o.value === avatarId)) {
        const opt = document.createElement("option");
        opt.value = avatarId;
        opt.textContent = decl.label ?? avatarId;
        selectEl.appendChild(opt);
      }
      if (!temporary) {
        selectEl.value = avatarId;
      }
    }
    renderChips(decl);
  }

  if (selectEl) {
    selectEl.replaceChildren();
    for (const a of index.avatars) {
      const opt = document.createElement("option");
      opt.value = a.id;
      opt.textContent = a.label;
      selectEl.appendChild(opt);
    }
    selectEl.addEventListener("change", () => void loadAvatar(selectEl.value));
  }

  const initial =
    urlAvatar && index.avatars.some((a) => a.id === urlAvatar)
      ? urlAvatar
      : index.avatars[0].id;
  baseAvatarId = initial;
  // 初期読み込みは待たない。Cubism の CDN 読み込みで
  // ビューア全体の初期化（表情ボタン等）を止めないため。
  void loadAvatar(initial).catch(() => {});

  return {
    play: (motionId) => {
      if (!resolve(motionId)) return false;
      void play(motionId);
      return true;
    },
    has: (motionId) => resolve(motionId) !== null,
    expressionMotion: (expressionId) => {
      const mapped = decl?.expressionMotions?.[expressionId];
      return typeof mapped === "string" ? resolve(mapped) : null;
    },
    currentAvatar: () => decl?.id ?? null,
    isCubism: () => decl?.kind === "cubism",
    setCubismExpression: (id) => cubism?.setExpression(id),
    setCubismMouth: (value) => cubism?.setMouth(value),
    setCubismGaze: (x, y) => cubism?.setGaze(x, y),
    clearCubismGaze: () => cubism?.clearGaze(),
    playCubismTag: (tag) => cubism?.playTag(tag) ?? false,
    setCompare: async (on) => {
      if (!on) {
        document.body.classList.remove("compare");
        return true;
      }
      if (decl?.kind !== "cubism") {
        // 宣言だけ先に読んで Cubism アバターを特定してから切り替える。
        // 見つからない場合に現在の選択を壊さないため。
        let targetId: string | null = null;
        for (const a of index.avatars) {
          if (a.id === decl?.id) continue;
          try {
            const res = await fetch(
              `${baseUrl}avatars/${encodeURIComponent(a.id)}/avatar.json`,
              { cache: "no-cache" },
            );
            if (!res.ok) continue;
            const d = (await res.json()) as AvatarDecl;
            if (d.kind === "cubism") {
              targetId = a.id;
              break;
            }
          } catch {
            continue;
          }
        }
        if (!targetId) return false;
        await loadAvatar(targetId);
        if (decl?.kind !== "cubism") return false;
      }
      document.body.classList.add("compare");
      return true;
    },
    applyRemoteAvatar: (avatarId, avatars) => {
      if (selectEl && avatars?.length) {
        const known = new Set([...selectEl.options].map((o) => o.value));
        for (const a of avatars) {
          if (known.has(a.id)) continue;
          const opt = document.createElement("option");
          opt.value = a.id;
          opt.textContent = a.label;
          selectEl.appendChild(opt);
        }
      }
      if (avatarId) {
        baseAvatarId = avatarId;
        if (selectEl && overrideAvatarId === null) {
          selectEl.value = avatarId;
        }
        if (overrideAvatarId === null && avatarId !== decl?.id) {
          void loadAvatar(avatarId);
        }
      }
    },
    applyTemporaryAvatar: async (avatarId) => {
      const requested = avatarId?.trim() || null;
      const target = requested ?? baseAvatarId;
      overrideAvatarId = requested;
      if (!target || target === decl?.id) {
        loadToken++;
        return;
      }
      try {
        await loadAvatar(target, { temporary: requested !== null });
        if (decl?.id !== target && overrideAvatarId === requested) {
          overrideAvatarId = null;
        }
      } catch {
        if (overrideAvatarId === requested) overrideAvatarId = null;
        // 一時アバター読込失敗でも発話再生は継続する
      }
    },
  };
}
