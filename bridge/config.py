from __future__ import annotations

import copy
import json
import re
import secrets
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

BRIDGE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BRIDGE_DIR.parent
DIST_DIR = PROJECT_DIR / "dist"
PUBLIC_DIR = PROJECT_DIR / "public"
WAV_DIR = BRIDGE_DIR / "tmp_wav"
LOG_DIR = BRIDGE_DIR / "logs"
CONFIG_PATH = BRIDGE_DIR / "config.json"
SECRETS_PATH = BRIDGE_DIR / "secrets.json"
VOICES_DIR = BRIDGE_DIR / "voices"
CUSTOM_VOICE_PRESETS_PATH = BRIDGE_DIR / "voice_presets.json"
CHAT_RESIDENTS_PATH = BRIDGE_DIR / "chat_residents.json"
# config.json由来の組込みプリセットid（load時に確定、削除不可判定用）
BUILTIN_VOICE_IDS: set[str] = set()

# Voiceプリセットに紐づくロール（キャラ）の既定値。
# roleが無いプリセットはこのロールで喋る（ROLE-PACK下書きのkouhai）。
DEFAULT_ROLE: dict[str, Any] = {
    "id": "kouhai",
    "version": 2,
    "label": "後輩",
    "address_user": "先輩",
    "tone": "ニヒルで口が悪い後輩。長い付き合いで平気で文句を言うが、上司だとは思っている。タメ口で、語尾は女性らしい言い回し（だぜ→でしょ、だろ？→だよね？）。",
}

# 男性ボイスのロール（先輩指定 2026-12-15）: 生意気な後輩。
MALE_ROLE: dict[str, Any] = {
    "id": "kouhai-male",
    "version": 1,
    "label": "生意気な後輩",
    "address_user": "先輩",
    "tone": "生意気な後輩。ニヒルで口が悪く、平気で文句を言うが上司だとは思っている。タメ口。",
}

# 組込みプリセットの正規ロール（config.jsonの旧role記載より優先し、更新で効かせる）
BUILTIN_ROLES: dict[str, dict[str, Any]] = {}  # 下で確定

# ずんだもん（VOICEVOX）声のロール（先輩指定 2026-12-15）:
# ブラック企業の社員で、先輩のことは「社長」と呼ぶ。表示は「部下」。
ZUNDAMON_ROLE: dict[str, Any] = {
    "id": "black-shain",
    "version": 1,
    "label": "部下",
    "address_user": "社長",
    "tone": "よく訓練された社畜従業員。社長（先輩）には従順だが、残業と無茶振りに文句を言いながら働く部下。語尾は「〜なのだ」寄り。",
}

BUILTIN_ROLES.update({"muse": DEFAULT_ROLE, "muse-male": MALE_ROLE, "zundamon": ZUNDAMON_ROLE})

ROLE_ID_RE = re.compile(r"^[a-z0-9-]{1,32}$")
ROLE_LABEL_MAX = 32
ROLE_ADDRESS_MAX = 32
ROLE_TONE_MAX = 300


def validate_role(raw: Any) -> dict[str, Any] | None:
    """登録API・保存ファイル由来のroleを検証して正規化する。

    Noneは「ロール無し」としてそのまま返す。不正な値はValueError。
    未知のキーは落とす（将来の項目追加で古いブリッジが壊れないように）。
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("role must be an object")
    role_id = raw.get("id")
    if not isinstance(role_id, str) or not ROLE_ID_RE.fullmatch(role_id):
        raise ValueError("role.id must be 1-32 chars of lowercase letters, digits, or hyphens")
    version = raw.get("version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or not 1 <= version <= 9999:
        raise ValueError("role.version must be an integer between 1 and 9999")
    role: dict[str, Any] = {"id": role_id, "version": version}
    for key, max_len in (
        ("label", ROLE_LABEL_MAX),
        ("address_user", ROLE_ADDRESS_MAX),
        ("tone", ROLE_TONE_MAX),
    ):
        value = raw.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            raise ValueError(f"role.{key} must be a string")
        value = value.strip()
        if len(value) > max_len:
            raise ValueError(f"role.{key} must be at most {max_len} characters")
        if value:
            role[key] = value
    return role


def normalized_role_or_none(raw: Any) -> dict[str, Any] | None:
    """roleを検証して正規化する。無し・不正なら None（既定ロール扱い）。

    config.json / voice_presets.json の手編集や旧形式が混ざっても、
    呼び出し側が role["id"] / role["version"] を安全に読める形だけを返す。
    idに改行等が入ったroleはここで落ちるので、[voice-role:] 行への
    注入にもならない。
    """
    try:
        return validate_role(raw)
    except ValueError:
        return None


def current_role(presets: list[dict[str, Any]], current_id: str) -> dict[str, Any]:
    """現在のプリセットのロールを返す。無し・不正なら既定ロール（コピー）。

    戻り値は常に検証済みの形（id / version 必須）であることを保証する。
    """
    for p in presets:
        if p.get("id") == current_id:
            role = normalized_role_or_none(p.get("role"))
            if role is not None:
                return role
            break
    return copy.deepcopy(DEFAULT_ROLE)


def public_role(raw: Any) -> dict[str, Any] | None:
    """スマホ等の表示専用クライアント向けに絞ったrole（id/version/labelのみ）。

    tone / address_user は口調の指示文なので表示側には渡さない。
    無し・不正なら None。
    """
    role = normalized_role_or_none(raw)
    if role is None:
        return None
    public: dict[str, Any] = {"id": role["id"], "version": role["version"]}
    if role.get("label"):
        public["label"] = role["label"]
    return public


def voice_payload(
    presets: list[dict[str, Any]], current_id: str, *, for_phone: bool = False
) -> dict[str, Any]:
    """GET/POST /api/voice と voice_changed イベントの応答本文。

    local / muse 向けは role 全文（tone含む）、phone 向けは
    id/version/label のみに絞る（表示に要るのは label だけ）。
    入力の presets は書き換えない。
    """
    entries: list[dict[str, Any]] = []
    for p in presets:
        entry = copy.deepcopy(p)
        if for_phone:
            slim = public_role(entry.get("role"))
            if slim is None:
                entry.pop("role", None)
            else:
                entry["role"] = slim
        else:
            role = normalized_role_or_none(entry.get("role"))
            if role is None:
                entry.pop("role", None)
            else:
                entry["role"] = role
        entries.append(entry)
    role = current_role(presets, current_id)
    return {
        "current": current_id,
        "presets": entries,
        "role": public_role(role) if for_phone else role,
    }


@dataclass
class ChannelConfig:
    id: str
    label: str
    session_uuid: str
    tts_mode: str = "full"  # "full" | "summary" | "none"


@dataclass
class BridgeConfig:
    local_port: int = 8765      # PCビューア専用 (127.0.0.1のみ)
    muse_port: int = 8766       # Muse VM専用 (Tailscale IPのみ)
    phone_port: int = 8767      # スマホアプリ専用 (127.0.0.1 -> Tailscale Funnelで公開)
    tailscale_ip: str = "auto"  # "auto" / "100.x.x.x" / ""(無効)
    phone_lan_ip: str = ""      # 自宅Wi-Fi直結テストもしたい場合のみLAN IPを設定
    allow_phone_talk: bool = False  # 第3段階(スマホチャット)実装時に true へ切替
    allowed_muse_ips: list[str] = field(default_factory=list)
    # peer_token（シロ用限定トークン）専用の接続元許可IP。空なら
    # Tailscale IP判定のみ（allowed_muse_ipsと同じ流儀）。
    allowed_peer_ips: list[str] = field(default_factory=list)
    wsl_distro: str = "Ubuntu-24.04"
    default_channel: str = "voice"
    channels: list[dict[str, str]] = field(
        default_factory=lambda: [
            {
                "id": "voice",
                "label": "音声会話（専用）",
                "session_uuid": "448e369f-9c69-4eb1-8b76-b7f61ac078e3",
                "tts_mode": "full",
            }
        ]
    )
    muse_wait_sec: int = 120
    tts_dir: str = r"C:\muse_tts\MioTTS-Inference"
    llama_port: int = 8000
    miotts_port: int = 8001
    default_voice_preset: str = "muse"
    voice_presets: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {"id": "muse", "label": "女性ボイス (Muse)", "role": copy.deepcopy(DEFAULT_ROLE)},
            {"id": "muse-male", "label": "男性ボイス (Muse)", "role": copy.deepcopy(MALE_ROLE)},
            {
                "id": "zundamon",
                "label": "ずんだもん (VOICEVOX)",
                "engine": "voicevox",
                # 標準ずんだもん（ノーマル）。/speakers で確認して変更可
                "speaker_id": 3,
                "credit": "VOICEVOX:ずんだもん",
                "role": copy.deepcopy(ZUNDAMON_ROLE),
            },
        ]
    )
    tts_threads: int = 4
    tts_idle_unload_sec: int = 600
    auto_start_tts: bool = True
    wav_ttl_sec: int = 300
    speak_event_ttl_sec: int = 60
    client_heartbeat_timeout_sec: int = 35
    # MioTTSは間延びしやすいため再生側で少し速める（1.0で等速）
    playback_speed: float = 1.08
    # VOICEVOXエンジン（実働フォルダ直下 VOICEVOX\vv-engine\run.exe を相対パスで探す）
    voicevox_port: int = 50021
    # エンジン未起動・失敗時にMioTTSへフォールバックするか。
    # 既定はしない（声が変わると混乱するため。エラー通知のみ）。切替可能。
    voicevox_fallback_to_miotts: bool = False
    # 会話ごとの声/アバター紐付け（初回移行ソース）。
    # 正本は bridge/chat_residents.json に移行され、chat_residents.py が解決する。
    chat_voice_map: dict[str, dict[str, str]] = field(
        default_factory=lambda: {
            # メインチャット: 女性ボイス固定（後輩）
            "43bd52b6-6ccc-4cf4-8db1-27c0050e6fa4": {"preset": "muse"},
            # 開発系: 低め男性ボイス固定（生意気な後輩、登録済み muse-male-low）
            "a89ececf-f01d-446f-a023-3dda84a5c6d0": {"preset": "muse-male-low"},  # フリマアプリ開発
            "dc4e69df-dce5-4596-84f7-6b93dfced8da": {"preset": "muse-male-low"},  # フリマ画像エディタ開発
            "952d8fb9-a7f8-4d80-aef2-3150f5e51db5": {"preset": "muse-male-low"},  # Museと喋る（開発）
        }
    )


@dataclass
class BridgeSecrets:
    local_token: str
    muse_token: str
    phone_token: str
    # MuseCityスペース専用の用途限定トークン。phone面の
    # GET /api/health・GET /api/chats・POST /api/talk のみ通る。
    space_token: str = ""
    # シロ（課長側Muse）専用の用途限定トークン。muse面の
    # POST /api/speak/prepare・POST /api/speak-audio・
    # POST /api/chats/sync（role=shiroエントリのみ）のみ通る。
    peer_token: str = ""


def normalize_engine_fields(entry: dict[str, Any]) -> None:
    """presetの engine/speaker_id/credit を検証して正規化する（不正は落とす）。"""
    if entry.get("engine") == "external":
        # 外部生成（VM側で合成し音声を受け取る）プリセット。
        # 参照音声はブリッジに置かない。
        entry.pop("speaker_id", None)
        entry.pop("credit", None)
        return
    if entry.get("engine") != "voicevox":
        entry.pop("engine", None)
        entry.pop("speaker_id", None)
        entry.pop("credit", None)
        return
    sid = entry.get("speaker_id", 3)
    if isinstance(sid, bool) or not isinstance(sid, int) or not 0 <= sid <= 9999:
        sid = 3
    entry["speaker_id"] = sid
    credit = entry.get("credit")
    if not isinstance(credit, str) or not credit.strip() or len(credit) > 64:
        entry["credit"] = "VOICEVOX:ずんだもん"
    else:
        entry["credit"] = credit.strip()


def load_custom_voice_presets() -> list[dict[str, Any]]:
    if not CUSTOM_VOICE_PRESETS_PATH.exists():
        return []
    try:
        data = json.loads(CUSTOM_VOICE_PRESETS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    presets: list[dict[str, Any]] = []
    for p in data:
        if not (isinstance(p, dict) and "id" in p and "label" in p):
            continue
        entry: dict[str, Any] = {"id": str(p["id"]), "label": str(p["label"])}
        # 手編集ファイルの不正なroleは落として既定ロールにフォールバックさせる
        try:
            role = validate_role(p.get("role"))
        except ValueError:
            role = None
        if role is not None:
            entry["role"] = role
        for k in ("engine", "speaker_id", "credit"):
            if k in p:
                entry[k] = p[k]
        normalize_engine_fields(entry)
        presets.append(entry)
    return presets


def save_custom_voice_presets(presets: list[dict[str, Any]]) -> None:
    CUSTOM_VOICE_PRESETS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = CUSTOM_VOICE_PRESETS_PATH.with_name(CUSTOM_VOICE_PRESETS_PATH.name + ".tmp")
    tmp_path.write_text(
        json.dumps(presets, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp_path.replace(CUSTOM_VOICE_PRESETS_PATH)


def merge_voice_presets(
    base_presets: list[dict[str, Any]], custom_presets: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    custom_map = {p["id"]: p for p in custom_presets}
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for p in base_presets:
        merged.append(custom_map.get(p["id"], p))
        seen.add(p["id"])
    for p in custom_presets:
        if p["id"] not in seen:
            merged.append(p)
            seen.add(p["id"])
    return merged


def upsert_custom_voice_preset(
    presets: list[dict[str, Any]], entry: dict[str, Any]
) -> list[dict[str, Any]]:
    """登録プリセット一覧へ entry を追加/置換した新しい一覧を返す。

    既存プリセットの再登録で role が省略された場合は、既存エントリの
    role を引き継ぐ（WAVだけ差し替える再登録でロールが消えないように）。
    role を変えたい場合は明示的に渡すこと。
    """
    merged = copy.deepcopy(entry)
    if not merged.get("role"):
        for p in presets:
            if p["id"] == merged["id"] and p.get("role"):
                merged["role"] = copy.deepcopy(p["role"])
                break
    return [p for p in presets if p["id"] != merged["id"]] + [merged]


def refresh_voice_presets(cfg: BridgeConfig) -> None:
    """config.jsonは触らず、登録プリセットをcfgへ再マージする。"""
    base_only = [p for p in cfg.voice_presets if p["id"] in BUILTIN_VOICE_IDS]
    cfg.voice_presets = merge_voice_presets(base_only, load_custom_voice_presets())
    # 組込み（config.json由来）含め全プリセットのroleを検証・正規化する。
    # config.json実値は書き換えない。無し・不正なroleは既定ロールに落とす
    # （組込みは明示的に補い、カスタム登録分はrole無し＝既定ロール扱いのまま）。
    for p in cfg.voice_presets:
        normalize_engine_fields(p)
        role = normalized_role_or_none(p.get("role"))
        if p.get("id") in BUILTIN_ROLES:
            # 組込み3種は正規ロールで上書き（旧config記載の後輩表示等を更新で直す）
            p["role"] = copy.deepcopy(BUILTIN_ROLES[p.get("id")])
        elif role is not None:
            p["role"] = role
        elif p.get("id") in BUILTIN_VOICE_IDS:
            p["role"] = copy.deepcopy(DEFAULT_ROLE)
        else:
            p.pop("role", None)


def resolve_chat_voice(
    cfg: BridgeConfig, chat_id: str | None, chat_name: str | None = None
) -> dict[str, str] | None:
    """非推奨: 旧 config.chat_voice_map 用の互換ラッパー。
    発話解決の正本は chat_residents.ChatResidentStore を使用すること。
    """
    for key in (chat_id, chat_name):
        if not key:
            continue
        entry = cfg.chat_voice_map.get(key)
        if isinstance(entry, dict) and isinstance(entry.get("preset"), str):
            out = {"preset": entry["preset"]}
            if isinstance(entry.get("avatar"), str):
                out["avatar"] = entry["avatar"]
            return out
    return None


def load_or_create_config() -> BridgeConfig:
    if CONFIG_PATH.exists():
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        defaults = asdict(BridgeConfig())
        defaults.update({k: v for k, v in raw.items() if k in defaults})
        cfg = BridgeConfig(**defaults)
    else:
        cfg = BridgeConfig()
        CONFIG_PATH.write_text(
            json.dumps(asdict(cfg), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    # config.json の voice_presets に無くてもずんだもん（VOICEVOX）は使えるようにする
    if not any(p.get("id") == "zundamon" for p in cfg.voice_presets):
        cfg.voice_presets.append(
            next(p for p in BridgeConfig().voice_presets if p["id"] == "zundamon")
        )
    BUILTIN_VOICE_IDS.clear()
    BUILTIN_VOICE_IDS.update(p["id"] for p in cfg.voice_presets)
    refresh_voice_presets(cfg)
    return cfg


def load_or_create_secrets() -> BridgeSecrets:
    changed = False
    raw: dict[str, str] = {}
    if SECRETS_PATH.exists():
        raw = json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
    for key in ("local_token", "muse_token", "phone_token", "space_token", "peer_token"):
        if not raw.get(key):
            raw[key] = secrets.token_urlsafe(32)
            changed = True
    sec = BridgeSecrets(
        local_token=raw["local_token"],
        muse_token=raw["muse_token"],
        phone_token=raw["phone_token"],
        space_token=raw["space_token"],
        peer_token=raw["peer_token"],
    )
    if changed or not SECRETS_PATH.exists():
        SECRETS_PATH.write_text(
            json.dumps(asdict(sec), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return sec


def resolve_tts_dir(cfg: BridgeConfig) -> Path:
    p = Path(cfg.tts_dir)
    if p.is_absolute() and p.exists():
        return p
    rel = PROJECT_DIR / cfg.tts_dir
    if rel.exists():
        return rel
    fallback = PROJECT_DIR / "tts" / "MioTTS-Inference"
    return fallback if fallback.exists() else p


def detect_tailscale_ip(cfg: BridgeConfig) -> str | None:
    val = (cfg.tailscale_ip or "").strip()
    if not val:
        return None
    if val != "auto":
        return val
    try:
        res = subprocess.run(
            ["tailscale", "ip", "-4"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                ip = line.strip()
                if ip.startswith("100."):
                    return ip
    except Exception:
        pass
    return None