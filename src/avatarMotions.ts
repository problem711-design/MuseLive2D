// アバターパッケージ宣言に基づく腕モーション再生。
// 宣言に無いモーションは引かず、fallbacks を辿って代替する。
// 再生方式: 土台（腕消し立ち絵）は常時不透明で固定し、フレーム遷移は
// 次フレームを不透明で下に置いて前フレームだけフェードアウトさせる
// （両方向クロスフェードだと裏の髪が透けてチラつくため）。

interface MotionFrame {
  file: string;
  x: number;
  y: number;
  w?: number;
  h?: number;
}
interface MotionDecl {
  label: string;
  frames: MotionFrame[];
  frameMs?: number;
  holdMs?: number;
}
interface AvatarDecl {
  id: string;
  label: string;
  stage: { width: number; height: number };
  base: string;
  baseNoArms: string;
  motions: Record<string, MotionDecl>;
  fallbacks?: Record<string, string>;
}
interface AvatarIndex {
  avatars: { id: string; label: string; motions: string[] }[];
}

export interface AvatarMotions {
  play: (motionId: string) => boolean;
  has: (motionId: string) => boolean;
  currentAvatar: () => string | null;
  /** ブリッジの avatar_changed 通知を受けて表示アバターを切り替える。 */
  applyRemoteAvatar: (avatarId: string | null, avatars?: { id: string; label: string }[]) => void;
}

export async function initAvatarMotions(): Promise<AvatarMotions> {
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
    currentAvatar: () => null,
    applyRemoteAvatar: () => {},
  };
  if (!overlay || !baseImg || !frameA || !frameB) return noop;

  let index: AvatarIndex;
  try {
    const res = await fetch(`${baseUrl}avatars/index.json`);
    if (!res.ok) return noop;
    index = (await res.json()) as AvatarIndex;
  } catch {
    return noop;
  }
  if (!index.avatars?.length) return noop;

  const urlAvatar = new URLSearchParams(location.search).get("avatar");
  let decl: AvatarDecl | null = null;
  let playToken = 0;
  let loadToken = 0;

  const resolve = (motionId: string): string | null => {
    if (!decl) return null;
    const seen = new Set<string>();
    let cur: string | undefined = motionId;
    while (cur && !seen.has(cur)) {
      if (Object.hasOwn(decl.motions, cur) && decl.motions[cur].frames?.length) return cur;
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
    if (!resolved || !decl || !overlay || !baseImg || !frameA || !frameB) return false;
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
      const seq = [...motion.frames, ...[...motion.frames].reverse().slice(1)];
      let front = frameA;
      let back = frameB;
      for (let i = 0; i < seq.length; i++) {
        if (token !== playToken) return true;
        place(back, seq[i]);
        const ready = await decodeReady(back);
        if (token !== playToken) return true;
        const isHoldFrame = i === motion.frames.length - 1;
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
        const isHold = i === motion.frames.length - 1;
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
    const files = new Set<string>([d.baseNoArms]);
    for (const motion of Object.values(d.motions)) {
      for (const frame of motion.frames ?? []) files.add(frame.file);
    }
    for (const file of files) {
      const img = new Image();
      img.src = `${baseUrl}avatars/${d.id}/${file}`;
      void img.decode().catch(() => {});
    }
  };

  async function loadAvatar(avatarId: string) {
    const token = ++loadToken;
    let loaded: AvatarDecl;
    try {
      const res = await fetch(`${baseUrl}avatars/${encodeURIComponent(avatarId)}/avatar.json`);
      if (!res.ok) return;
      loaded = (await res.json()) as AvatarDecl;
    } catch {
      return;
    }
    // 高速切替で古い fetch が新しい宣言を上書きしない
    if (token !== loadToken) return;
    if (loaded.id !== avatarId) return;
    if (!(loaded.stage?.width > 0) || !(loaded.stage?.height > 0)) return;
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
      selectEl.value = avatarId;
    }
    if (chipsEl) {
      chipsEl.replaceChildren();
      for (const [id, motion] of Object.entries(decl.motions)) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.textContent = motion.label ?? id;
        btn.title = id;
        btn.addEventListener("click", () => void play(id));
        chipsEl.appendChild(btn);
      }
    }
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
  await loadAvatar(initial);

  return {
    play: (motionId) => {
      if (!resolve(motionId)) return false;
      void play(motionId);
      return true;
    },
    has: (motionId) => resolve(motionId) !== null,
    currentAvatar: () => decl?.id ?? null,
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
      if (avatarId && avatarId !== decl?.id) void loadAvatar(avatarId);
    },
  };
}
