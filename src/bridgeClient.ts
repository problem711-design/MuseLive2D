export interface SpeakEventData {
  seq: number;
  wav_url: string | null;
  text: string;
  speech_text?: string;
  expression?: string | null;
  motion?: string | null;
  handL?: string | null;
  handR?: string | null;
  pose?: string | null;
  target: "pc" | "phone" | "none";
  expires_at?: number;
  playback_speed?: number;
  avatar?: string | null;
  preset?: string | null;
  chat_id?: string | null;
}

export interface BridgeCallbacks {
  onSpeak: (item: SpeakEventData, hasMore: () => boolean) => Promise<void>;
  onSpeakQueueDrained?: () => void;
  onStop: () => void;
  onStatusChange?: (state: string) => void;
  onAvatarChanged?: (
    current: string | null,
    avatars: { id: string; label: string }[],
  ) => void;
  /** スマホのネイティブ再生が実際に始まった通知（口パク同期用）。 */
  onPlaybackStarted?: (seq: number) => void;
  /** speak が再生キューに入った通知（WAV 先読み用）。 */
  onSpeakEnqueued?: (item: SpeakEventData) => void;
}

interface ChannelItem {
  id: string;
  label: string;
  tts_mode: string;
}

interface PresetItem {
  id: string;
  label: string;
  engine?: string;
  speaker_id?: number;
  credit?: string;
  role?: {
    id: string;
    version?: number;
    label?: string;
    address_user?: string;
    tone?: string;
  } | null;
}

// 「女性ボイス (Muse)（後輩）」形式。label自体は変えず表示側で組み立てる。
function presetDisplayLabel(p: PresetItem): string {
  const roleLabel = p.role?.label?.trim();
  if (roleLabel && !p.label.includes(`（${roleLabel}）`)) {
    return `${p.label}（${roleLabel}）`;
  }
  return p.label;
}

interface SpeechRecognitionAlternativeLike {
  transcript: string;
}
interface SpeechRecognitionResultLike {
  isFinal: boolean;
  0: SpeechRecognitionAlternativeLike;
}
interface SpeechRecognitionEventLike {
  resultIndex: number;
  results: ArrayLike<SpeechRecognitionResultLike>;
}
interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((ev: SpeechRecognitionEventLike) => void) | null;
  onerror: ((ev: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

const QUICK_PROMPTS = [
  { label: "挨拶", text: "おはよう！調子はどう？" },
  { label: "予定", text: "今日の予定を短く教えて。" },
  { label: "一息", text: "ちょっと一息つこうか。" },
  { label: "ミラーON", text: "通常会話の音声ミラーをオンにして。" },
];

export function initBridgeUI(callbacks: BridgeCallbacks) {
  const urlParams = new URLSearchParams(location.search);
  const compact = urlParams.get("compact") === "1" || window.innerWidth <= 640;
  // スマホアプリWebView埋め込み: 音声再生はネイティブ側、ここは表示と無音口パクのみ。
  // 認証はブリッジが発行したCookie（/avatar/ 初回アクセス時）を使う。
  const embedPhone = urlParams.get("embed") === "phone";
  if (compact || embedPhone) {
    document.body.classList.add("compact");
  }
  if (embedPhone) {
    document.body.classList.add("embed-phone");
  }

  const panelToggleBtn = document.getElementById("panel-toggle") as HTMLButtonElement | null;
  panelToggleBtn?.addEventListener("click", () => {
    document.body.classList.toggle("panels-open");
  });

  const bridgeBadgeEl = document.getElementById("bridge-badge") as HTMLElement;
  const voiceCreditEl = document.getElementById("voice-credit") as HTMLElement | null;
  let voicePresets: PresetItem[] = [];
  function updateVoiceCredit(current: string) {
    if (!voiceCreditEl) return;
    const credit = voicePresets.find((p) => p.id === current)?.credit?.trim();
    voiceCreditEl.textContent = credit ?? "";
    voiceCreditEl.classList.toggle("hidden", !credit);
  }
  const bubbleWrapEl = document.getElementById("speech-bubble") as HTMLElement;
  const bubbleTextEl = document.getElementById("bubble-text") as HTMLElement;
  const logDrawerEl = document.getElementById("chat-log") as HTMLElement;
  const logListEl = document.getElementById("chat-log-list") as HTMLElement;
  const logCloseBtn = document.getElementById("chat-log-close") as HTMLButtonElement | null;

  const channelSel = document.getElementById("chat-channel") as HTMLSelectElement;
  const voiceSel = document.getElementById("chat-voice") as HTMLSelectElement;
  const routeSel = document.getElementById("chat-route") as HTMLSelectElement;
  const jiritsuEnabledEl = document.getElementById("jiritsu-enabled") as HTMLInputElement | null;
  const jiritsuIntervalEl = document.getElementById("jiritsu-interval") as HTMLSelectElement | null;
  const jiritsuStatusEl = document.getElementById("jiritsu-status") as HTMLElement | null;
  const stopBtn = document.getElementById("chat-stop") as HTMLButtonElement;
  const hudShutdownBtn = document.getElementById("hud-shutdown-btn") as HTMLButtonElement | null;
  const chatShutdownBtn = document.getElementById("chat-shutdown") as HTMLButtonElement | null;
  const quickEl = document.getElementById("quick-prompts") as HTMLElement;
  const inputEl = document.getElementById("chat-input") as HTMLTextAreaElement;
  const micBtn = document.getElementById("chat-mic") as HTMLButtonElement;
  const sendBtn = document.getElementById("chat-send") as HTMLButtonElement;

  let token = "";
  let currentStatus = "idle";
  let currentTarget: "pc" | "phone" | "none" = "pc";
  let phoneOnline = false;
  let pcOnline = false;
  let lastEventTimeText = "-";
  let bubbleHideTimer: number | null = null;
  let sending = false;

  // 滞留した古い発話を一斉再生しないよう、待ちは最新3件まで
  const MAX_SPEAK_QUEUE = 3;
  const speakQueue: SpeakEventData[] = [];
  let drainingQueue = false;
  let queueEpoch = 0;

  const inputHistory: string[] = [];
  let historyCursor = -1;

  for (const qp of QUICK_PROMPTS) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "qp-btn";
    btn.textContent = qp.label;
    btn.addEventListener("click", () => {
      inputEl.value = qp.text;
      void submitTalk();
    });
    quickEl.appendChild(btn);
  }

  function showBubble(text: string, autoHideMs: number | null) {
    if (bubbleHideTimer !== null) {
      window.clearTimeout(bubbleHideTimer);
      bubbleHideTimer = null;
    }
    bubbleTextEl.textContent = text;
    bubbleWrapEl.classList.remove("hidden");
    if (autoHideMs !== null) {
      bubbleHideTimer = window.setTimeout(() => {
        if (currentStatus !== "thinking" && !drainingQueue) {
          bubbleWrapEl.classList.add("hidden");
        }
      }, autoHideMs);
    }
  }

  function appendLog(role: string, text: string) {
    const row = document.createElement("div");
    row.className = `log-item log-${role}`;
    const who = role === "user" ? "あなた" : role === "muse" ? "Muse" : "システム";
    const meta = document.createElement("div");
    meta.className = "log-meta";
    meta.textContent = `${who} (${new Date().toLocaleTimeString("ja-JP", { hour12: false })})`;
    const body = document.createElement("div");
    body.className = "log-body";
    body.textContent = text;
    row.append(meta, body);
    logListEl.appendChild(row);
    while (logListEl.children.length > 50) {
      logListEl.firstElementChild?.remove();
    }
    logListEl.scrollTop = logListEl.scrollHeight;
  }

  bubbleWrapEl.addEventListener("click", () => {
    logDrawerEl.classList.toggle("hidden");
  });
  logCloseBtn?.addEventListener("click", () => {
    logDrawerEl.classList.add("hidden");
  });

  function markEventReceived() {
    lastEventTimeText = new Date().toLocaleTimeString("ja-JP", { hour12: false });
  }

  function updateBadge() {
    const stLabel =
      currentStatus === "thinking"
        ? "考え中…"
        : currentStatus === "speaking" || drainingQueue
          ? "発話中"
          : "待機中";
    const rtLabel =
      currentTarget === "phone"
        ? "スマホ音声"
        : currentTarget === "none"
          ? "ミュート"
          : "PC音声";
    const qSuffix = speakQueue.length > 0 ? `(残${speakQueue.length})` : "";
    bridgeBadgeEl.textContent = token || embedPhone ? `${stLabel}${qSuffix} / ${rtLabel}` : "ブリッジ未接続";
    bridgeBadgeEl.title = token
      ? `最終受信: ${lastEventTimeText} / キュー: ${speakQueue.length} / PC:${pcOnline ? "ON" : "OFF"} / スマホ:${phoneOnline ? "ON" : "OFF"}`
      : "ブリッジ未接続";
    bridgeBadgeEl.classList.toggle("thinking", currentStatus === "thinking");
    bridgeBadgeEl.classList.toggle("speaking", currentStatus === "speaking" || drainingQueue);
  }

  async function apiFetch(path: string, init?: RequestInit): Promise<Response> {
    const headers = new Headers(init?.headers ?? {});
    if (token) headers.set("Authorization", `Bearer ${token}`);
    return fetch(path, { ...init, headers });
  }

  // ---- 自立モード（状態の正本はブリッジ。SSE jiritsu_changed で同期） ----
  interface JiritsuState {
    enabled: boolean;
    interval_min: number;
    hourly_cap: number;
    fires_last_hour: number;
    in_flight: boolean;
    next_due_in_sec: number | null;
    // 抑制中で次回時刻が読めない場合の理由（thinking/muted等）
    next_due_blocked_reason?: string | null;
  }
  let jiritsuState: JiritsuState | null = null;
  let jiritsuReceivedAtMs = 0;

  function renderJiritsu() {
    if (!jiritsuEnabledEl || !jiritsuIntervalEl || !jiritsuStatusEl) return;
    // スマホ埋め込みではパネル自体が隠れるが、念のため操作不可にする
    jiritsuEnabledEl.disabled = embedPhone || !jiritsuState;
    jiritsuIntervalEl.disabled = embedPhone || !jiritsuState;
    if (!jiritsuState) {
      jiritsuStatusEl.textContent = "自立モード: ブリッジ未接続";
      return;
    }
    jiritsuEnabledEl.checked = jiritsuState.enabled;
    jiritsuIntervalEl.value = String(jiritsuState.interval_min);
    if (!jiritsuState.enabled) {
      jiritsuStatusEl.textContent =
        `自立モード: オフ（間隔${jiritsuState.interval_min}分・上限${jiritsuState.hourly_cap}回/時間）`;
    } else if (jiritsuState.in_flight) {
      jiritsuStatusEl.textContent = "自立モード: 発話を考え中…";
    } else {
      const dueSec =
        jiritsuState.next_due_in_sec === null
          ? null
          : Math.max(
              0,
              jiritsuState.next_due_in_sec - (Date.now() - jiritsuReceivedAtMs) / 1000,
            );
      const blockedText: Record<string, string> = {
        thinking: "・会話中は待機",
        speaking: "・再生中は待機",
        muted: "・ミュート中は待機",
        no_client: "・接続待ち",
        hourly_cap: "・1時間上限中",
      };
      const dueText =
        dueSec === null
          ? (blockedText[jiritsuState.next_due_blocked_reason ?? ""] ?? "")
          : `・次回まで約${Math.ceil(dueSec / 60)}分${
              jiritsuState.next_due_blocked_reason === "hourly_cap"
                ? "（1時間上限）"
                : ""
            }`;
      jiritsuStatusEl.textContent =
        `自立モード: オン${dueText}・直近1時間 ${jiritsuState.fires_last_hour}/${jiritsuState.hourly_cap}回`;
    }
  }

  function applyJiritsu(data: JiritsuState) {
    jiritsuState = data;
    jiritsuReceivedAtMs = Date.now();
    renderJiritsu();
  }

  async function postJiritsu(body: { enabled?: boolean; interval_min?: number }) {
    try {
      const r = await apiFetch("/api/jiritsu", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (r.ok) {
        applyJiritsu((await r.json()) as JiritsuState);
      } else {
        appendLog("system", `自立モード設定エラー (${r.status})`);
        renderJiritsu();
      }
    } catch {
      appendLog("system", "自立モード設定に失敗しました（ブリッジ未接続）");
      renderJiritsu();
    }
  }

  jiritsuEnabledEl?.addEventListener("change", () => {
    void postJiritsu({ enabled: jiritsuEnabledEl.checked });
  });
  jiritsuIntervalEl?.addEventListener("change", () => {
    void postJiritsu({ interval_min: Number(jiritsuIntervalEl.value) });
  });
  // 次回までの残り分表示をゆるく更新する
  window.setInterval(renderJiritsu, 30_000);
  renderJiritsu();

  async function drainSpeakQueue() {
    if (drainingQueue) return;
    drainingQueue = true;
    const myEpoch = queueEpoch;
    let playedAny = false;
    updateBadge();
    try {
      while (speakQueue.length > 0 && myEpoch === queueEpoch) {
        const item = speakQueue.shift()!;
        updateBadge();
        const nowSec = Date.now() / 1000;
        if (item.expires_at !== undefined && nowSec > item.expires_at) {
          continue;
        }
        showBubble(item.text, null);
        await callbacks.onSpeak(item, () => speakQueue.length > 0);
        playedAny = true;
      }
    } finally {
      drainingQueue = false;
      if (myEpoch === queueEpoch && playedAny && !embedPhone) {
        // 再生キュー消化完了をブリッジへ軽量通知（fire-and-forget、失敗は無視）
        void apiFetch("/api/playback_finished", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ client: "pc" }),
        }).catch(() => {});
      }
      if (myEpoch === queueEpoch && currentStatus !== "thinking") {
        currentStatus = "idle";
        updateBadge();
        callbacks.onStatusChange?.("idle");
        callbacks.onSpeakQueueDrained?.();
        const bubbleText = bubbleTextEl.textContent ?? "";
        if (bubbleText) {
          showBubble(bubbleText, 8000);
        }
      } else {
        if (myEpoch === queueEpoch && speakQueue.length === 0) {
          callbacks.onSpeakQueueDrained?.();
        }
        updateBadge();
      }
    }
  }

  async function loadMetadata() {
    try {
      const [chRes, vRes, rRes, jRes] = await Promise.all([
        apiFetch("/api/channels"),
        apiFetch("/api/voice"),
        apiFetch("/api/route"),
        apiFetch("/api/jiritsu"),
      ]);
      if (jRes.ok) {
        applyJiritsu((await jRes.json()) as JiritsuState);
      }
      if (chRes.ok) {
        const data = (await chRes.json()) as { default: string; channels: ChannelItem[] };
        channelSel.replaceChildren();
        for (const ch of data.channels) {
          const opt = document.createElement("option");
          opt.value = ch.id;
          opt.textContent = ch.label;
          channelSel.appendChild(opt);
        }
        channelSel.value = data.default;
      }
      if (vRes.ok) {
        const data = (await vRes.json()) as { current: string; presets: PresetItem[] };
        voiceSel.replaceChildren();
        for (const p of data.presets) {
          const opt = document.createElement("option");
          opt.value = p.id;
          opt.textContent = presetDisplayLabel(p);
          voiceSel.appendChild(opt);
        }
        voiceSel.value = data.current;
        voicePresets = data.presets;
        updateVoiceCredit(data.current);
      }
      if (rRes.ok) {
        const data = (await rRes.json()) as {
          override: string;
          target: "pc" | "phone" | "none";
          pc_online?: boolean;
          phone_online?: boolean;
        };
        routeSel.value = data.override;
        currentTarget = data.target;
        pcOnline = Boolean(data.pc_online);
        phoneOnline = Boolean(data.phone_online);
        updateBadge();
      }
    } catch {
      // ブリッジ未起動でも既存ビューアはそのまま動かす
    }
  }

  voiceSel.addEventListener("change", () => {
    void apiFetch("/api/voice", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preset: voiceSel.value }),
    });
  });

  routeSel.addEventListener("change", () => {
    void apiFetch("/api/route", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: routeSel.value }),
    });
  });

  stopBtn.addEventListener("click", () => {
    queueEpoch++;
    speakQueue.length = 0;
    updateBadge();
    callbacks.onStop();
    if (token) {
      void apiFetch("/api/stop", { method: "POST" });
    }
  });

  async function requestShutdown() {
    if (!confirm("ブリッジサーバーおよびすべてのタスク（TTS・バックグラウンド処理）を完全終了しますか？")) {
      return;
    }
    showBubble("全タスクとサーバーを終了しています…", null);
    appendLog("system", "全タスクのシャットダウン要求を送信中…");
    try {
      const res = await apiFetch("/api/shutdown", { method: "POST" });
      if (res.ok) {
        appendLog("system", "サーバーおよび全タスクを完全終了しました。");
        showBubble("サーバーと全タスクを完全終了しました。\nウィンドウを閉じてください。", null);
        bridgeBadgeEl.textContent = "全タスク終了済";
        bridgeBadgeEl.style.color = "#ff6b6b";
        es?.close();
      } else {
        const errText = await res.text();
        appendLog("system", `終了要求エラー: ${errText}`);
      }
    } catch (e) {
      appendLog("system", `シャットダウン完了 (通信切断): ${e instanceof Error ? e.message : String(e)}`);
      showBubble("サーバーと全タスクを終了しました。", null);
      bridgeBadgeEl.textContent = "切断済";
    }
  }

  hudShutdownBtn?.addEventListener("click", () => void requestShutdown());
  chatShutdownBtn?.addEventListener("click", () => void requestShutdown());

  async function submitTalk() {
    const text = inputEl.value.trim();
    if (!text || sending) return;
    if (!token) {
      showBubble("ブリッジに接続されていません", 4000);
      return;
    }
    sending = true;
    sendBtn.disabled = true;
    inputHistory.unshift(text);
    if (inputHistory.length > 30) inputHistory.pop();
    historyCursor = -1;
    inputEl.value = "";

    try {
      const r = await apiFetch("/api/talk", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, channel: channelSel.value || "voice" }),
      });
      if (!r.ok) {
        const err = await r.text();
        appendLog("system", `送信エラー (${r.status}): ${err}`);
        showBubble("送信に失敗しました", 4000);
        if (!inputEl.value) inputEl.value = text;
      }
    } catch (e) {
      appendLog("system", `通信エラー: ${e instanceof Error ? e.message : String(e)}`);
      showBubble("ブリッジへ接続できません", 4000);
      if (!inputEl.value) inputEl.value = text;
    } finally {
      sending = false;
      sendBtn.disabled = false;
      inputEl.focus();
    }
  }

  sendBtn.addEventListener("click", () => void submitTalk());
  inputEl.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      void submitTalk();
    } else if (e.key === "ArrowUp" && inputEl.selectionStart === 0 && inputHistory.length > 0) {
      e.preventDefault();
      historyCursor = Math.min(inputHistory.length - 1, historyCursor + 1);
      inputEl.value = inputHistory[historyCursor];
    } else if (e.key === "ArrowDown" && historyCursor >= 0) {
      e.preventDefault();
      historyCursor--;
      inputEl.value = historyCursor >= 0 ? inputHistory[historyCursor] : "";
    }
  });

  // Web Speech API マイク入力（クラウド認識・オンライン必須）
  const winAny = window as unknown as Record<string, unknown>;
  const SpeechRecCtor = (winAny.SpeechRecognition ?? winAny.webkitSpeechRecognition) as
    | (new () => SpeechRecognitionLike)
    | undefined;
  let rec: SpeechRecognitionLike | null = null;
  let recActive = false;

  if (!SpeechRecCtor) {
    micBtn.disabled = true;
    micBtn.title = "このブラウザは音声認識非対応です";
  } else {
    micBtn.title = "音声入力（ブラウザのクラウド認識・要オンライン）";
    micBtn.addEventListener("click", () => {
      if (recActive && rec) {
        rec.stop();
        return;
      }
      const instance = new SpeechRecCtor();
      instance.lang = "ja-JP";
      instance.interimResults = true;
      instance.continuous = false;
      const baseText = inputEl.value.trim() ? `${inputEl.value.trim()} ` : "";
      let finalBuf = "";

      instance.onresult = (ev) => {
        let interim = "";
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
          const res = ev.results[i];
          if (res.isFinal) finalBuf += res[0].transcript;
          else interim += res[0].transcript;
        }
        inputEl.value = `${baseText}${finalBuf}${interim}`;
      };
      instance.onerror = (ev) => {
        appendLog("system", `音声認識エラー: ${ev.error}`);
      };
      instance.onend = () => {
        recActive = false;
        micBtn.classList.remove("recording");
        micBtn.textContent = "🎤";
        inputEl.focus();
      };

      rec = instance;
      recActive = true;
      micBtn.classList.add("recording");
      micBtn.textContent = "■";
      instance.start();
    });
  }

  let es: EventSource | null = null;
  function connectSse() {
    es?.close();
    es = new EventSource(`/api/events?client=${embedPhone ? "avatar" : "pc"}&token=${encodeURIComponent(token)}`);

    es.addEventListener("status", (ev) => {
      markEventReceived();
      const data = JSON.parse((ev as MessageEvent).data) as { state: string };
      currentStatus = data.state;
      updateBadge();
      callbacks.onStatusChange?.(data.state);
      if (data.state === "thinking") {
        showBubble("……", null);
      }
    });

    es.addEventListener("subtitle", (ev) => {
      markEventReceived();
      const data = JSON.parse((ev as MessageEvent).data) as { role: string; text: string };
      appendLog(data.role, data.text);
      if (data.role !== "user") {
        showBubble(data.text, 8000);
      }
      updateBadge();
    });

    es.addEventListener("speak", (ev) => {
      markEventReceived();
      const item = JSON.parse((ev as MessageEvent).data) as SpeakEventData;
      const nowSec = Date.now() / 1000;
      if (item.expires_at !== undefined && nowSec > item.expires_at) {
        return;
      }
      if (item.target !== (embedPhone ? "phone" : "pc")) {
        // スマホ宛て・ミュート宛てはPCの再生キューに積まず吹き出しのみ。
        // 積むと無音で実時間分キューを占有し、解除時に一斉再生になる。
        showBubble(item.text, 8000);
        updateBadge();
        return;
      }
      while (speakQueue.length >= MAX_SPEAK_QUEUE) {
        speakQueue.shift();
      }
      speakQueue.push(item);
      callbacks.onSpeakEnqueued?.(item);
      updateBadge();
      void drainSpeakQueue();
    });

    es.addEventListener("route_changed", (ev) => {
      markEventReceived();
      const data = JSON.parse((ev as MessageEvent).data) as {
        override: string;
        target: "pc" | "phone" | "none";
        pc_online?: boolean;
        phone_online?: boolean;
      };
      routeSel.value = data.override;
      currentTarget = data.target;
      if (data.pc_online !== undefined) pcOnline = data.pc_online;
      if (data.phone_online !== undefined) phoneOnline = data.phone_online;
      updateBadge();
    });

    es.addEventListener("voice_changed", (ev) => {
      markEventReceived();
      const data = JSON.parse((ev as MessageEvent).data) as { current: string; presets?: PresetItem[] };
      if (data.presets) {
        voiceSel.replaceChildren();
        for (const preset of data.presets) {
          const opt = document.createElement("option");
          opt.value = preset.id;
          opt.textContent = presetDisplayLabel(preset);
          voiceSel.appendChild(opt);
        }
      }
      if (data.presets) voicePresets = data.presets;
      voiceSel.value = data.current;
      updateVoiceCredit(data.current);
      updateBadge();
    });

    es.addEventListener("jiritsu_changed", (ev) => {
      markEventReceived();
      applyJiritsu(JSON.parse((ev as MessageEvent).data) as JiritsuState);
    });

    es.addEventListener("avatar_changed", (ev) => {
      markEventReceived();
      const data = JSON.parse((ev as MessageEvent).data) as {
        current: string | null;
        avatars?: { id: string; label: string }[];
      };
      callbacks.onAvatarChanged?.(data.current ?? null, data.avatars ?? []);
      updateBadge();
    });

    es.addEventListener("playback_started", (ev) => {
      markEventReceived();
      const data = JSON.parse((ev as MessageEvent).data) as { seq?: number };
      if (typeof data.seq === "number") callbacks.onPlaybackStarted?.(data.seq);
    });

    es.addEventListener("stop", () => {
      queueEpoch++;
      speakQueue.length = 0;
      callbacks.onStop();
      currentStatus = "idle";
      updateBadge();
    });

    es.addEventListener("error", (ev) => {
      if (ev instanceof MessageEvent && ev.data) {
        const data = JSON.parse(ev.data) as { message: string };
        appendLog("system", data.message);
        showBubble(data.message, 5000);
      }
    });

    es.onerror = () => {
      bridgeBadgeEl.textContent = "再接続中…";
    };
  }

  async function bootstrap() {
    if (embedPhone) {
      updateBadge();
      await loadMetadata();
      connectSse();
      return;
    }
    try {
      const r = await fetch("/api/local-auth", { cache: "no-store" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data = (await r.json()) as { token: string };
      token = data.token;
      updateBadge();
      await loadMetadata();
      connectSse();
    } catch {
      updateBadge();
      window.setTimeout(() => void bootstrap(), 5000);
    }
  }

  void bootstrap();
}