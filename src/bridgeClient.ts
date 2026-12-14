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
}

export interface BridgeCallbacks {
  onSpeak: (item: SpeakEventData, hasMore: () => boolean) => Promise<void>;
  onStop: () => void;
  onStatusChange?: (state: string) => void;
  onAvatarChanged?: (
    current: string | null,
    avatars: { id: string; label: string }[],
  ) => void;
}

interface ChannelItem {
  id: string;
  label: string;
  tts_mode: string;
}

interface PresetItem {
  id: string;
  label: string;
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
  const bubbleWrapEl = document.getElementById("speech-bubble") as HTMLElement;
  const bubbleTextEl = document.getElementById("bubble-text") as HTMLElement;
  const logDrawerEl = document.getElementById("chat-log") as HTMLElement;
  const logListEl = document.getElementById("chat-log-list") as HTMLElement;
  const logCloseBtn = document.getElementById("chat-log-close") as HTMLButtonElement | null;

  const channelSel = document.getElementById("chat-channel") as HTMLSelectElement;
  const voiceSel = document.getElementById("chat-voice") as HTMLSelectElement;
  const routeSel = document.getElementById("chat-route") as HTMLSelectElement;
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

  async function drainSpeakQueue() {
    if (drainingQueue) return;
    drainingQueue = true;
    const myEpoch = queueEpoch;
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
      }
    } finally {
      drainingQueue = false;
      if (myEpoch === queueEpoch && currentStatus !== "thinking") {
        currentStatus = "idle";
        updateBadge();
        callbacks.onStatusChange?.("idle");
        showBubble(bubbleTextEl.textContent ?? "", 8000);
      } else {
        updateBadge();
      }
    }
  }

  async function loadMetadata() {
    try {
      const [chRes, vRes, rRes] = await Promise.all([
        apiFetch("/api/channels"),
        apiFetch("/api/voice"),
        apiFetch("/api/route"),
      ]);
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
          opt.textContent = p.label;
          voiceSel.appendChild(opt);
        }
        voiceSel.value = data.current;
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
          opt.textContent = preset.label;
          voiceSel.appendChild(opt);
        }
      }
      voiceSel.value = data.current;
      updateBadge();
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