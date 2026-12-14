from __future__ import annotations

import json
import secrets
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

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
# config.json由来の組込みプリセットid（load時に確定、削除不可判定用）
BUILTIN_VOICE_IDS: set[str] = set()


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
    voice_presets: list[dict[str, str]] = field(
        default_factory=lambda: [
            {"id": "muse", "label": "女性ボイス (Muse)"},
            {"id": "muse-male", "label": "男性ボイス (Muse)"},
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


@dataclass
class BridgeSecrets:
    local_token: str
    muse_token: str
    phone_token: str


def load_custom_voice_presets() -> list[dict[str, str]]:
    if not CUSTOM_VOICE_PRESETS_PATH.exists():
        return []
    try:
        data = json.loads(CUSTOM_VOICE_PRESETS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    return [
        {"id": str(p["id"]), "label": str(p["label"])}
        for p in data
        if isinstance(p, dict) and "id" in p and "label" in p
    ]


def save_custom_voice_presets(presets: list[dict[str, str]]) -> None:
    CUSTOM_VOICE_PRESETS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = CUSTOM_VOICE_PRESETS_PATH.with_name(CUSTOM_VOICE_PRESETS_PATH.name + ".tmp")
    tmp_path.write_text(
        json.dumps(presets, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp_path.replace(CUSTOM_VOICE_PRESETS_PATH)


def merge_voice_presets(
    base_presets: list[dict[str, str]], custom_presets: list[dict[str, str]]
) -> list[dict[str, str]]:
    custom_map = {p["id"]: p for p in custom_presets}
    merged: list[dict[str, str]] = []
    seen: set[str] = set()
    for p in base_presets:
        merged.append(custom_map.get(p["id"], p))
        seen.add(p["id"])
    for p in custom_presets:
        if p["id"] not in seen:
            merged.append(p)
            seen.add(p["id"])
    return merged


def refresh_voice_presets(cfg: BridgeConfig) -> None:
    """config.jsonは触らず、登録プリセットをcfgへ再マージする。"""
    base_only = [p for p in cfg.voice_presets if p["id"] in BUILTIN_VOICE_IDS]
    cfg.voice_presets = merge_voice_presets(base_only, load_custom_voice_presets())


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
    BUILTIN_VOICE_IDS.clear()
    BUILTIN_VOICE_IDS.update(p["id"] for p in cfg.voice_presets)
    refresh_voice_presets(cfg)
    return cfg


def load_or_create_secrets() -> BridgeSecrets:
    changed = False
    raw: dict[str, str] = {}
    if SECRETS_PATH.exists():
        raw = json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
    for key in ("local_token", "muse_token", "phone_token"):
        if not raw.get(key):
            raw[key] = secrets.token_urlsafe(32)
            changed = True
    sec = BridgeSecrets(
        local_token=raw["local_token"],
        muse_token=raw["muse_token"],
        phone_token=raw["phone_token"],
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