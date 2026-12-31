from __future__ import annotations

import asyncio
import base64
import binascii
import io
import hashlib
import hmac
import ipaddress
import json
import os
import re
import time
import uuid
import wave
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import (
    BUILTIN_VOICE_IDS,
    current_role,
    validate_role,
    DIST_DIR,
    PUBLIC_DIR,
    VOICES_DIR,
    WAV_DIR,
    load_custom_voice_presets,
    load_or_create_config,
    load_or_create_secrets,
    refresh_voice_presets,
    save_custom_voice_presets,
    upsert_custom_voice_preset,
    voice_payload,
)
from approval import ApprovalRegistry
import avatars as avatar_store
from chat_residents import ChatResidentStore
from jiritsu import JiritsuState, build_prompt as build_jiritsu_prompt
from muse_client import MuseClient
from router import AudioRouter, RouteMode
from text_splitter import UtteranceChunk, build_utterances
from tts_engine import MioTTSEngine

TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")

cfg = load_or_create_config()
sec = load_or_create_secrets()
muse = MuseClient(cfg)
tts = MioTTSEngine(cfg)
router = AudioRouter(heartbeat_timeout_sec=cfg.client_heartbeat_timeout_sec)
approvals = ApprovalRegistry(log_path=Path(__file__).parent / "approval_log.jsonl")
residents = ChatResidentStore()
residents.load_or_migrate(cfg)
_chat_residents_lock = asyncio.Lock()
# 自立モード: 永続化しない（再起動でOFFに戻る＝安全側）。設計は JIRITSU.md
jiritsu = JiritsuState()


class TalkRequest(BaseModel):
    text: str
    channel: str | None = None
    turn_id: str | None = None
    # MuseCityスペース経由の直指定（任意）。
    # chat_id: 対応チャットのUUID。channelと同時指定は400。
    # origin / resident_id: 機械ヘッダーに載せる識別子（厳格な文字種のみ）。
    chat_id: str | None = None
    origin: str | None = None
    resident_id: str | None = None


class SpeakRequest(BaseModel):
    text: str
    turn_id: str | None = None
    expression: str | None = None
    motion: str | None = None
    handL: str | None = None
    handR: str | None = None
    pose: str | None = None
    # 発信元チャット（会話ごとの声紐付け用。省略時は選択中の声）
    chat_id: str | None = None
    chat_name: str | None = None
    # MuseCity住人指定。雑談話題のようにチャット固定でなく、
    # 話しかけた住人の声・ロールで喋る場合に使う（対応表より優先）。
    resident_id: str | None = None


class RouteRequest(BaseModel):
    mode: RouteMode


class JiritsuRequest(BaseModel):
    enabled: bool | None = None
    interval_min: int | None = None


class VoiceRequest(BaseModel):
    preset: str


class AvatarRequest(BaseModel):
    avatar: str


class ApprovalCreateRequest(BaseModel):
    title: str
    detail: str = ""
    level: str = "L1"


class ApprovalRespondRequest(BaseModel):
    decision: str
    code: str | None = None
    via: str = "voice"


VOICE_ID_RE = re.compile(r"^[a-z0-9-]{1,32}$")
MAX_WAV_BYTES = 10 * 1024 * 1024
MIN_WAV_SECONDS = 1.0
MAX_WAV_SECONDS = 30.0
_voice_lock = asyncio.Lock()


def _voice_payload(
    current: str | None = None, *, for_phone: bool = False
) -> dict[str, Any]:
    cur = current or tts.current_preset_id
    return voice_payload(cfg.voice_presets, cur, for_phone=for_phone)


async def _broadcast_voice_changed(current: str | None = None) -> None:
    # スマホ購読者にはroleを id/version/label のみに絞って送る
    await broker.broadcast(
        "voice_changed",
        _voice_payload(current),
        phone_data=_voice_payload(current, for_phone=True),
    )


class VoiceRegisterRequest(BaseModel):
    id: str
    label: str
    # engine="external"（VM側生成）では参照WAV不要
    wav_base64: str | None = None
    engine: str | None = None
    role: dict[str, Any] | None = None


class AudioChunkRequest(BaseModel):
    display_text: str
    speech_text: str
    wav_base64: str
    expression: str | None = None
    motion: str | None = None
    handL: str | None = None
    handR: str | None = None
    pose: str | None = None


class SpeakAudioRequest(BaseModel):
    turn_id: str | None = None
    chat_id: str | None = None
    chat_name: str | None = None
    # MuseCity住人指定。prepareと同じ住人を音声投入時にも渡し、
    # 未登録の雑談チャットでも話しかけた住人の声で解決する。
    resident_id: str | None = None
    # 字幕の上書き。省略時はチャンク表示文の連結、空文字なら字幕を出さない
    # （チャンクごとに分割投入する時の2件目以降用）
    subtitle_text: str | None = None
    preset: str | None = None
    avatar: str | None = None
    chunks: list[AudioChunkRequest]


class ChatResidentUpdateRequest(BaseModel):
    name: str | None = None
    mode: str | None = None
    preset: str | None = None
    avatar: str | None = None
    role: str | None = None
    scope: str | None = None
    sort_order: int | None = None
    is_default: bool | None = None
    expose_to_space: bool | None = None
    chat_status: str | None = None
    role_source: str | None = None


class ChatResidentSyncItem(BaseModel):
    chat_id: str
    name: str | None = None
    mode: str | None = None
    preset: str | None = None
    avatar: str | None = None
    role: str | None = None
    scope: str | None = None
    sort_order: int | None = None
    is_default: bool | None = None
    expose_to_space: bool | None = None
    chat_status: str | None = None
    role_source: str | None = None


class ChatResidentSyncRequest(BaseModel):
    chats: list[ChatResidentSyncItem]


class RoleCatalogItem(BaseModel):
    role_id: str
    display_name: str
    default_voice: str | None = None
    default_avatar: str | None = None
    active: bool = True


class RoleCatalogSyncRequest(BaseModel):
    roles: list[RoleCatalogItem]
    force: bool = False


def _validate_voice_id(preset_id: str) -> str:
    if not VOICE_ID_RE.fullmatch(preset_id):
        raise HTTPException(
            status_code=400,
            detail="id must be 1-32 chars of lowercase letters, digits, or hyphens",
        )
    return preset_id


def _decode_and_validate_wav(
    wav_base64: str,
    *,
    min_seconds: float = MIN_WAV_SECONDS,
    max_seconds: float = MAX_WAV_SECONDS,
    max_bytes: int = MAX_WAV_BYTES,
) -> tuple[bytes, float]:
    b64 = wav_base64.strip()
    if b64.startswith("data:"):
        _, _, b64 = b64.partition(",")
    max_b64_len = (max_bytes * 4 // 3) + 64
    if not b64 or len(b64) > max_b64_len:
        raise HTTPException(status_code=413, detail="WAV payload too large or empty")
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="Invalid base64 encoding")
    if len(raw) > max_bytes:
        raise HTTPException(status_code=413, detail="WAV payload too large")
    try:
        with wave.open(io.BytesIO(raw), "rb") as wf:
            nchannels = wf.getnchannels()
            framerate = wf.getframerate()
            nframes = wf.getnframes()
    except (wave.Error, EOFError):
        raise HTTPException(status_code=400, detail="Invalid WAV format")
    if nchannels < 1 or framerate <= 0 or nframes <= 0:
        raise HTTPException(status_code=400, detail="Invalid WAV audio parameters")
    duration = nframes / float(framerate)
    if duration < min_seconds or duration > max_seconds:
        raise HTTPException(
            status_code=400,
            detail=f"WAV duration must be between {min_seconds}s and {max_seconds}s",
        )
    return raw, duration


class HeartbeatRequest(BaseModel):
    client: str = "phone"
    # スマホ自己申告（自立モードのミュート中・再生中判定用）。旧アプリは送らない
    muted: bool | None = None
    playing: bool | None = None


MAX_TTS_QUEUE_SIZE = 24
SSE_RECENT_MAX = 32
SSE_REPLAY_TTL_SEC = 60.0
IMPORTANT_EVENTS = {
    "stop",
    "route_changed",
    "voice_changed",
    "avatar_changed",
    "chat_residents_changed",
    "approval_request",
    "approval_resolved",
}


class Broker:
    def __init__(self) -> None:
        self.subscribers: dict[asyncio.Queue[tuple[str, dict[str, Any], int]], str] = {}
        self.tts_queue: asyncio.Queue[tuple[int, UtteranceChunk, float, str | None, str | None, str | None, bytes | None, float | None]] = asyncio.Queue()
        self.seq = 0
        self.generation_id = 0
        self.recent_turns: deque[str] = deque(maxlen=100)
        self.worker_task: asyncio.Task[None] | None = None
        self.housekeep_task: asyncio.Task[None] | None = None
        self.jiritsu_task: asyncio.Task[None] | None = None
        self._synth_task: asyncio.Task[None] | None = None
        self._sse_seq = 0
        self._recent_sse_events: deque[
            tuple[int, float, str, dict[str, Any], dict[str, Any] | None]
        ] = deque(maxlen=SSE_RECENT_MAX)
        # 自立モードの発火条件（思考中・再生中は送らない）判定用
        self.thinking_count = 0
        self.tts_active = False
        self.speaking_until = 0.0

    def replay_since(
        self, last_event_id: int, client_name: str
    ) -> list[tuple[int, str, dict[str, Any]]]:
        now = time.monotonic()
        replay: list[tuple[int, str, dict[str, Any]]] = []
        for event_id, ts, event, data, phone_data in self._recent_sse_events:
            if event_id <= last_event_id:
                continue
            if now - ts > SSE_REPLAY_TTL_SEC:
                continue
            payload = (
                phone_data
                if phone_data is not None and client_name == "phone"
                else data
            )
            replay.append((event_id, event, payload))
        last_stop_idx = -1
        for idx, (_event_id, _event, _payload) in enumerate(replay):
            if _event == "stop":
                last_stop_idx = idx
        if last_stop_idx > 0:
            replay = [
                item
                for idx, item in enumerate(replay)
                if idx >= last_stop_idx or item[1] != "speak"
            ]
        return replay

    def is_speaking(self) -> bool:
        return (
            self.tts_active
            or not self.tts_queue.empty()
            or time.monotonic() < self.speaking_until
        )

    def _enqueue_subscriber(
        self,
        q: asyncio.Queue[tuple[str, dict[str, Any], int]],
        item: tuple[str, dict[str, Any], int],
    ) -> None:
        try:
            q.put_nowait(item)
            return
        except asyncio.QueueFull:
            pass
        # 購読者をここで除去するとpresenceのカウントとずれるため、
        # 除去はせず、重要でない最古のイベントを捨てる。切断処理は
        # ストリーム側のfinallyに一本化する。
        items: list[tuple[str, dict[str, Any], int]] = []
        while True:
            try:
                items.append(q.get_nowait())
            except asyncio.QueueEmpty:
                break
        drop_idx = next(
            (i for i, it in enumerate(items) if it[0] not in IMPORTANT_EVENTS),
            None,
        )
        if drop_idx is None:
            if item[0] not in IMPORTANT_EVENTS:
                # 全て重要イベントの場合は重要イベントを捨てず新規を落とす
                for it in items:
                    try:
                        q.put_nowait(it)
                    except asyncio.QueueFull:
                        pass
                return
            drop_idx = 0
        del items[drop_idx]
        for it in items:
            try:
                q.put_nowait(it)
            except asyncio.QueueFull:
                pass
        try:
            q.put_nowait(item)
        except asyncio.QueueFull:
            pass

    async def broadcast(
        self,
        event: str,
        data: dict[str, Any],
        phone_data: dict[str, Any] | None = None,
    ) -> None:
        self._sse_seq += 1
        event_id = self._sse_seq
        self._recent_sse_events.append(
            (
                event_id,
                time.monotonic(),
                event,
                dict(data),
                dict(phone_data) if phone_data is not None else None,
            )
        )
        for q, client_name in list(self.subscribers.items()):
            payload = (
                phone_data
                if phone_data is not None and client_name == "phone"
                else data
            )
            self._enqueue_subscriber(q, (event, payload, event_id))

    def seen_turn(self, turn_id: str | None) -> bool:
        if not turn_id:
            return False
        if turn_id in self.recent_turns:
            return True
        self.recent_turns.append(turn_id)
        return False

    async def enqueue_chunks(
        self,
        chunks: list[UtteranceChunk],
        preset_id: str | None = None,
        avatar_id: str | None = None,
        chat_id: str | None = None,
    ) -> None:
        gen = self.generation_id
        now = time.monotonic()
        for c in chunks:
            while self.tts_queue.qsize() >= MAX_TTS_QUEUE_SIZE:
                try:
                    self.tts_queue.get_nowait()
                    self.tts_queue.task_done()
                except asyncio.QueueEmpty:
                    break
            await self.tts_queue.put(
                (gen, c, now, preset_id, avatar_id, chat_id, None, None)
            )

    async def enqueue_audio_chunks(
        self,
        items: list[tuple[UtteranceChunk, bytes, float]],
        preset_id: str | None = None,
        avatar_id: str | None = None,
        chat_id: str | None = None,
    ) -> None:
        """外部生成済み音声を、合成を経ずに再生キューへ入れる。"""
        gen = self.generation_id
        now = time.monotonic()
        for c, wav_bytes, duration in items:
            while self.tts_queue.qsize() >= MAX_TTS_QUEUE_SIZE:
                try:
                    self.tts_queue.get_nowait()
                    self.tts_queue.task_done()
                except asyncio.QueueEmpty:
                    break
            await self.tts_queue.put(
                (gen, c, now, preset_id, avatar_id, chat_id, wav_bytes, duration)
            )

    async def stop_all(self) -> None:
        self.generation_id += 1
        self.speaking_until = 0.0
        synth_task = self._synth_task
        if synth_task is not None and not synth_task.done():
            synth_task.cancel()
        while not self.tts_queue.empty():
            try:
                self.tts_queue.get_nowait()
                self.tts_queue.task_done()
            except asyncio.QueueEmpty:
                break
        await self.broadcast("stop", {"generation": self.generation_id})
        await self.broadcast("status", {"state": "idle"})

    async def _synthesize_with_retry(
        self, text: str, wav_path: Path, preset_id: str | None = None
    ) -> None:
        try:
            await tts.synthesize_to_wav(text, wav_path, preset_id)
        except Exception:
            await asyncio.sleep(0.3)
            await tts.synthesize_to_wav(text, wav_path, preset_id)

    async def tts_worker(self) -> None:
        while True:
            gen, chunk, enqueued_at, preset_id, avatar_id, chat_id, prebuilt_wav, prebuilt_duration = await self.tts_queue.get()
            self.tts_active = True
            try:
                if gen != self.generation_id:
                    continue
                if time.monotonic() - enqueued_at > cfg.speak_event_ttl_sec:
                    continue
                target = router.resolve_target()
                if target == "none":
                    await self.broadcast(
                        "speak",
                        {
                            "seq": self.seq + 1,
                            "wav_url": None,
                            "text": chunk.display_text,
                            "speech_text": chunk.speech_text,
                            "expression": chunk.expression,
                            "motion": chunk.motion,
                            "handL": chunk.handL,
                            "handR": chunk.handR,
                            "pose": chunk.pose,
                            "target": "none",
                            "expires_at": time.time() + cfg.speak_event_ttl_sec,
                            "playback_speed": cfg.playback_speed,
                            "avatar": avatar_id,
                            "preset": preset_id,
                            "chat_id": chat_id,
                        },
                    )
                    continue

                self.seq += 1
                seq = self.seq
                wav_name = f"utter_{seq}_{int(time.time() * 1000)}.wav"
                wav_path = WAV_DIR / wav_name
                await self.broadcast("status", {"state": "speaking"})
                if prebuilt_wav is not None:
                    wav_path.write_bytes(prebuilt_wav)
                    synth_task = asyncio.create_task(asyncio.sleep(0))
                else:
                    synth_task = asyncio.create_task(
                        self._synthesize_with_retry(chunk.speech_text, wav_path, preset_id)
                    )
                self._synth_task = synth_task
                try:
                    await synth_task
                finally:
                    if self._synth_task is synth_task:
                        self._synth_task = None
                if gen != self.generation_id:
                    wav_path.unlink(missing_ok=True)
                    continue
                # ブリッジは実再生完了を知らないため、文字数から再生時間を
                # 見積もって「再生中」扱いにする（自立モードの割り込み防止。
                # スマホはheartbeatのplaying申告でも補う）。
                if prebuilt_duration is not None:
                    est_sec = min(90.0, prebuilt_duration + 0.5)
                else:
                    est_sec = min(
                        90.0,
                        len(chunk.speech_text) / 5.5 / max(0.5, cfg.playback_speed) + 1.5,
                    )
                self.speaking_until = max(
                    time.monotonic(), self.speaking_until
                ) + est_sec
                await self.broadcast(
                    "speak",
                    {
                        "seq": seq,
                        "wav_url": f"/api/wav/{wav_name}",
                        "text": chunk.display_text,
                        "speech_text": chunk.speech_text,
                        "expression": chunk.expression,
                        "motion": chunk.motion,
                        "handL": chunk.handL,
                        "handR": chunk.handR,
                        "pose": chunk.pose,
                        "target": target,
                        "expires_at": time.time() + cfg.speak_event_ttl_sec,
                        "playback_speed": 1.0 if prebuilt_wav is not None else cfg.playback_speed,
                        "avatar": avatar_id,
                        "preset": preset_id,
                        "chat_id": chat_id,
                    },
                )
            except asyncio.CancelledError:
                if gen == self.generation_id:
                    raise
                # stop_all()による合成キャンセルはworkerを死なせない
                try:
                    wav_path.unlink(missing_ok=True)
                except Exception:
                    pass
            except Exception as e:
                await self.broadcast("error", {"message": f"TTSエラー: {e}"})
                await self.broadcast("status", {"state": "idle"})
            finally:
                self.tts_active = False
                self.tts_queue.task_done()
                if self.tts_queue.empty():
                    await self.broadcast("status", {"state": "idle"})

    async def housekeep_worker(self) -> None:
        last_snap = router.snapshot()
        last_cleanup_at = time.monotonic()
        while True:
            await asyncio.sleep(5)
            try:
                snap = router.snapshot()
                if snap != last_snap:
                    last_snap = snap
                    await self.broadcast("route_changed", snap)

                now = time.monotonic()
                if now - last_cleanup_at >= 30:
                    last_cleanup_at = now
                    await tts.check_idle_unload()
                    cutoff = time.time() - cfg.wav_ttl_sec
                    if WAV_DIR.exists():
                        for f in WAV_DIR.glob("utter_*.wav"):
                            if f.stat().st_mtime < cutoff:
                                f.unlink(missing_ok=True)
            except Exception:
                pass


broker = Broker()


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def _is_localhost(ip_str: str) -> bool:
    return ip_str in ("127.0.0.1", "::1")


def _is_tailscale(ip_str: str) -> bool:
    try:
        return ipaddress.ip_address(ip_str) in TAILSCALE_NET
    except ValueError:
        return False


def _bearer_token(authorization: str | None, query_token: str | None = None) -> str | None:
    if authorization and authorization.startswith("Bearer "):
        return authorization.removeprefix("Bearer ").strip()
    return query_token


def _token_ok(given: str | None, expected: str) -> bool:
    if not given or not expected:
        return False
    return hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))


def _require_local_auth(request: Request, authorization: str | None, query_token: str | None = None) -> None:
    if not _is_localhost(_client_ip(request)):
        raise HTTPException(status_code=403, detail="Localhost only")
    if not _token_ok(_bearer_token(authorization, query_token), sec.local_token):
        raise HTTPException(status_code=401, detail="Invalid local token")


def _require_phone_auth(request: Request, authorization: str | None, query_token: str | None = None) -> None:
    if not _token_ok(_bearer_token(authorization, query_token), sec.phone_token):
        raise HTTPException(status_code=401, detail="Invalid phone token")


def _require_phone_or_space_auth(
    request: Request,
    authorization: str | None,
    query_token: str | None = None,
    *,
    allow_cookie: bool = False,
) -> str:
    """phone_tokenに加え、用途限定のspace_tokenも通す認証。

    space_tokenが通るのはこのヘルパーを使うルートだけ
    （GET /api/health・GET /api/chats・GET /api/roles・POST /api/talk・
    GET /api/recent）。space_token時は公開範囲の絞り込みが入る。
    他のphone面ルートは従来どおりphone_token（と一部Cookie）のみ。
    allow_cookieは従来Cookie可だったルート（GET /api/chats）の互換用。
    戻り値は認証種別（"phone" / "space" / "cookie"）。
    """
    given = _bearer_token(authorization, query_token)
    if _token_ok(given, sec.phone_token):
        return "phone"
    if _token_ok(given, sec.space_token):
        return "space"
    if allow_cookie and _token_ok(request.cookies.get(AVATAR_COOKIE), _avatar_cookie_value()):
        return "cookie"
    raise HTTPException(status_code=401, detail="Invalid phone token")


AVATAR_COOKIE = "muse_avatar_session"


def _avatar_cookie_value() -> str:
    # phone_tokenそのものはCookieに入れず、用途限定の派生値を使う
    return hashlib.sha256(f"{sec.phone_token}:avatar".encode("utf-8")).hexdigest()


def _require_phone_auth_or_cookie(request: Request, authorization: str | None, query_token: str | None = None) -> None:
    if _token_ok(_bearer_token(authorization, query_token), sec.phone_token):
        return
    if _token_ok(request.cookies.get(AVATAR_COOKIE), _avatar_cookie_value()):
        return
    raise HTTPException(status_code=401, detail="Invalid phone token")


def _check_muse_surface_ip(
    request: Request, allowed_ips: list[str], allowed_label: str
) -> None:
    ip_str = _client_ip(request)
    if _is_localhost(ip_str):
        return
    if not _is_tailscale(ip_str):
        raise HTTPException(status_code=403, detail="Tailscale IP only")
    if allowed_ips and ip_str not in allowed_ips:
        raise HTTPException(status_code=403, detail=f"IP not in {allowed_label}")


def _require_muse_auth(request: Request, authorization: str | None) -> None:
    _check_muse_surface_ip(request, cfg.allowed_muse_ips, "allowed_muse_ips")
    if not _token_ok(_bearer_token(authorization), sec.muse_token):
        raise HTTPException(status_code=401, detail="Invalid muse token")


# peer_token（シロ用限定トークン）が喋れる住人ロール。
PEER_ROLE = "shiro"


def _require_muse_or_peer_auth(
    request: Request, authorization: str | None
) -> str:
    """muse_tokenに加え、用途限定のpeer_tokenも通す認証。

    peer_tokenが通るのはこのヘルパーを使うルートだけ
    （POST /api/speak/prepare・POST /api/speak-audio・POST /api/chats/sync）。
    chats/sync は role="shiro" のエントリだけに制限される（sync_chats側）。
    他のmuse面ルートは従来どおりmuse_tokenのみで、peerでは401。
    接続元IPの許可リストは認証種別ごとに分ける
    （muse: allowed_muse_ips / peer: allowed_peer_ips）。
    戻り値は認証種別（"muse" / "peer"）。
    """
    given = _bearer_token(authorization)
    if _token_ok(given, sec.muse_token):
        _check_muse_surface_ip(request, cfg.allowed_muse_ips, "allowed_muse_ips")
        return "muse"
    if _token_ok(given, sec.peer_token):
        _check_muse_surface_ip(request, cfg.allowed_peer_ips, "allowed_peer_ips")
        return "peer"
    # 不正トークンでも従来どおりIP判定を先に返す（範囲外IPは403）
    _check_muse_surface_ip(request, [], "allowed_muse_ips")
    raise HTTPException(status_code=401, detail="Invalid muse token")


def _require_peer_scope(chat_id: str | None, resident_id: str | None) -> None:
    """peer_tokenの発話範囲をシロ担当だけに絞る。

    - resident_id指定は "shiro" 以外403（他住人の声の借用防止）
    - chat_id指定は住人表で role="shiro" かつ mode="fixed" の
      チャットだけ許可。それ以外（他ロール・未登録・未設定・
      selected）は403。未登録チャットを自動登録させないため、
      解決（resolve_for_speak）より前に副作用なしで判定する。
    - chat_idもresident_id="shiro"も無い指定は403。
    chat_idとresident_idの両方がある場合も両方の判定を通すので、
    片方をシロにして他方で迂回することはできない。
    """
    if resident_id is not None and resident_id != PEER_ROLE:
        print(f"[speak] auth=peer denied resident_id={resident_id!r:.40}")
        raise HTTPException(
            status_code=403, detail="peer token may only speak as shiro"
        )
    if chat_id:
        entry = residents.peek_chat(chat_id)
        if (
            entry is None
            or entry.get("role") != PEER_ROLE
            or entry.get("mode") != "fixed"
        ):
            print(f"[speak] auth=peer denied chat_id={chat_id!r:.60}")
            raise HTTPException(
                status_code=403,
                detail="peer token may only speak in shiro chats",
            )
    elif resident_id != PEER_ROLE:
        print("[speak] auth=peer denied missing chat_id/resident_id")
        raise HTTPException(
            status_code=403,
            detail="peer token requires a shiro chat_id or resident_id",
        )


def _log_speak_auth(
    auth_kind: str, route: str, chat_id: str | None, role: str | None
) -> None:
    print(f"[speak] auth={auth_kind} route={route} chat_id={chat_id} role={role}")


CHAT_ID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
# origin / resident_id は機械ヘッダー行にそのまま載るため、
# 改行・空白・括弧等を一切許さない（行注入防止）。
TALK_IDENT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

# MuseCity住人→ボイスプリセット。スペース経由（resident_id付き）のtalkでは
# アプリ側の現在設定ではなく住人の声を正本にする。アプリのテキスト入力欄
# からの送信（resident_id無し）だけがアプリ設定に従う。
RESIDENT_PRESETS = {
    "makun": "muse-male-low",
    "opeko": "muse",
    "haru": "muse",
    "zundamon": "zundamon",
}


def _resident_preset_id(resident_id: str | None) -> str | None:
    """住人に対応する登録済みプリセットid。未対応・未登録ならNone。

    ロールカタログの default_voice が正本。カタログ未同期の間だけ
    従来の固定表へフォールバックする。
    """
    preset_id = residents.role_default_voice(resident_id) or RESIDENT_PRESETS.get(
        resident_id or ""
    )
    if preset_id and preset_id in tts.valid_preset_ids():
        return preset_id
    return None


def _validate_talk_target(req: TalkRequest) -> str | None:
    """chat_id / origin / resident_id を検証し、正規化したchat_idを返す。

    不正は400。channelとchat_idの同時指定も400（どちらへ送るか曖昧にしない）。
    """
    chat_id: str | None = None
    if req.chat_id is not None:
        if not CHAT_ID_RE.fullmatch(req.chat_id):
            raise HTTPException(status_code=400, detail="chat_id must be a UUID")
        chat_id = req.chat_id.lower()
        if req.channel:
            raise HTTPException(
                status_code=400, detail="channel and chat_id are mutually exclusive"
            )
    for name, value in (("origin", req.origin), ("resident_id", req.resident_id)):
        if value is not None and not TALK_IDENT_RE.fullmatch(value):
            raise HTTPException(
                status_code=400,
                detail=f"{name} must be 1-32 chars of lowercase letters, digits, '_' or '-'",
            )
    return chat_id


def _musecity_header(req: TalkRequest, chat_id: str | None) -> str | None:
    """スペース経由を示す機械ヘッダー行。検証済み値のみで組み立てる。

    ログに残るため最小限にする: chat_idはセッション自体が示すので載せない。
    resident付きなら [musecity resident=<id>] のみ。
    """
    if req.resident_id:
        return f"[musecity resident={req.resident_id}]"
    if req.origin:
        return f"[musecity origin={req.origin}]"
    return None


def _needs_resident_header(
    chat_id: str | None, resident_id: str | None, resident_preset: str | None
) -> bool:
    """住人を本文ヘッダーで渡す必要があるか。

    固定割り当てのチャットでは、チャット自体から住人／声を判断できるため
    ヘッダーを付けない。一方、MuseCity雑談のような未登録・共有チャットや、
    固定割り当てと違う住人が話しかけた場合は、受け側が誰のロールと声で
    返すべきか判断できないため、最小限の resident 行だけを付ける。
    """
    if not chat_id or not resident_id or not resident_preset:
        return False
    snapshot = _residents_snapshot()
    entry = next(
        (c for c in snapshot.get("chats", []) if c.get("chat_id") == chat_id),
        None,
    )
    if entry is None or entry.get("mode") != "fixed":
        return True
    if entry.get("preset") != resident_preset:
        return True
    role = entry.get("role")
    return bool(role and role != resident_id)


def _expression_tags(chunks: list[UtteranceChunk]) -> list[str]:
    """チャンク列から表情タグidを順序どおり抽出（連続重複は畳む）。"""
    tags: list[str] = []
    for chunk in chunks:
        expr = chunk.expression
        if expr and (not tags or tags[-1] != expr):
            tags.append(expr)
    return tags


async def _handle_talk(req: TalkRequest, *, jiritsu_fire: bool = False) -> dict[str, Any]:
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Empty text")
    chat_id = _validate_talk_target(req)
    turn_id = req.turn_id or str(uuid.uuid4())
    if broker.seen_turn(turn_id):
        return {"ok": True, "deduped": True}

    if jiritsu_fire:
        # プロンプト本文をユーザー発話としてログに出さない。
        # 自動発話であることだけをシステム行で明示する。
        await broker.broadcast(
            "subtitle",
            {"turn_id": turn_id, "role": "system", "text": "自立モードの定期発話"},
        )
    else:
        # ユーザー発話・入力で自立モードの沈黙タイマーをリセットする
        jiritsu.note_user_activity(time.monotonic())
        await broker.broadcast("subtitle", {"turn_id": turn_id, "role": "user", "text": text})
    await broker.broadcast("status", {"state": "thinking"})

    # 現在のロールid/versionとボイスプリセットidだけをMuseへ添える
    # （本文はMuse側で id/version が変わった時だけ読み直す前提）。
    # presetも添えるのは、同じロールでも女ボイス/男ボイスで口調が
    # 変わるため（ロールはボイス別・全チャット共通。README参照）。
    # 表示用subtitleには含めない。preset idはconfig由来で未検証の
    # 可能性があるため、形式に合う場合だけ添える（行注入防止）。
    resident_preset_id = _resident_preset_id(req.resident_id)
    effective_preset_id = resident_preset_id or tts.current_preset_id
    role = current_role(cfg.voice_presets, effective_preset_id)
    preset_token = (
        f" preset={effective_preset_id}"
        if VOICE_ID_RE.fullmatch(effective_preset_id or "")
        else ""
    )
    musecity_header = _musecity_header(req, chat_id)
    if resident_preset_id:
        # 住人付きtalkは原則ヘッダーを付けない。固定割り当てのチャットでは
        # チャット自体から住人を判断できるため、ログにも画面にも機械行を
        # 残さない。ただし未登録の共有チャット（MuseCity雑談）など、受け側が
        # 話しかけられた住人を判断できない場合だけ最小限の行を付ける。
        if _needs_resident_header(chat_id, req.resident_id, resident_preset_id):
            muse_text = f"[musecity resident={req.resident_id}]\n{text}"
        else:
            muse_text = text
    else:
        muse_text = f"[voice-role: {role['id']} v{role['version']}{preset_token}]\n{text}"
        if musecity_header:
            # スペース経由の印。subtitle表示には含めない（textのまま）。
            muse_text = f"{musecity_header}\n{muse_text}"
    if resident_preset_id:
        # 住人付きtalkはスペースへ即acceptedを返すが、裏では返事完了まで
        # 待機を保持する。待たずに切ると公式アプリへプッシュ通知が発火し、
        # 街の会話のたびに通知音で声が中断するため（ボイスアプリの同期
        # 送信では発火しないことを実機確認済み）。声と先出しはエージェント
        # 側がspeak.py分割送信で担い、スペースは/api/recentで拾う。
        async def _resident_wait() -> None:
            broker.thinking_count += 1
            try:
                _ch, reply = await muse.send_message(
                    muse_text, channel_id=req.channel, session_uuid=chat_id,
                    wait=True,
                )
                if not reply.ok and not reply.timed_out:
                    await broker.broadcast(
                        "error", {"message": f"Muse通信エラー: {reply.error}"}
                    )
            except Exception as e:  # 待機側の失敗で街を止めない
                print(f"[talk] resident wait failed: {e}")
            finally:
                broker.thinking_count -= 1
                jiritsu.note_user_activity(time.monotonic())

        asyncio.create_task(_resident_wait())
        await broker.broadcast("status", {"state": "thinking"})
        result = {"ok": True, "accepted": True, "cursor": broker._sse_seq}
        if chat_id:
            result["chat_id"] = chat_id
        return result
    broker.thinking_count += 1
    try:
        ch, reply = await muse.send_message(
            muse_text, channel_id=req.channel, session_uuid=chat_id,
            wait=True,
        )
    finally:
        broker.thinking_count -= 1
        if not jiritsu_fire:
            # 会話が終わった時点から沈黙を数え直す
            jiritsu.note_user_activity(time.monotonic())
    if reply.timed_out:
        await broker.broadcast(
            "subtitle",
            {
                "turn_id": turn_id,
                "role": "system",
                "text": "まだ考えているみたいです（完了後に報告が届きます）",
            },
        )
        await broker.broadcast("status", {"state": "idle"})
        result: dict[str, Any] = {"ok": False, "timed_out": True}
        if chat_id:
            result["chat_id"] = chat_id
        return result

    if not reply.ok:
        await broker.broadcast("error", {"message": f"Muse通信エラー: {reply.error}"})
        await broker.broadcast("status", {"state": "idle"})
        raise HTTPException(status_code=502, detail=reply.error or "Muse error")

    display_text, chunks = build_utterances(
        reply.text,
        tts_mode=ch.tts_mode,
        extra_motion_ids=avatar_store.declared_motion_ids(),
        extra_expression_ids=avatar_store.declared_expression_ids(),
    )
    await broker.broadcast(
        "subtitle",
        {"turn_id": turn_id, "role": "muse", "channel": ch.id, "text": display_text},
    )
    # 表情タグ列はスペース側の立ち絵切り替え用。既存フィールドは不変。
    tags = _expression_tags(chunks)
    if not chunks:
        await broker.broadcast("status", {"state": "idle"})
        result = {"ok": True, "chunks": 0, "reply": display_text, "tags": tags}
        if chat_id:
            result["chat_id"] = chat_id
        return result

    await broker.enqueue_chunks(chunks, preset_id=resident_preset_id)
    result = {"ok": True, "chunks": len(chunks), "reply": display_text, "tags": tags}
    if chat_id:
        result["chat_id"] = chat_id
    return result


def _jiritsu_snapshot() -> dict[str, Any]:
    # next_due表示が実態（思考中・ミュート中・上限等）とずれないよう
    # 現在の抑制条件も渡す
    return jiritsu.snapshot(time.monotonic(), **_jiritsu_conditions())


async def _apply_jiritsu(req: JiritsuRequest) -> dict[str, Any]:
    # 間隔が不正なら ON/OFF も含めて一切変更しない
    if req.interval_min is not None:
        try:
            jiritsu.set_interval_min(req.interval_min)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
    if req.enabled is not None:
        jiritsu.set_enabled(req.enabled, time.monotonic())
    snap = _jiritsu_snapshot()
    await broker.broadcast("jiritsu_changed", snap)
    return {"ok": True, **snap}


def _jiritsu_conditions() -> dict[str, bool]:
    snap = router.snapshot()
    target = snap["target"]
    muted = router.override_mode == "mute" or (
        target == "phone" and bool(snap["phone_muted"])
    )
    client_online = (target == "pc" and bool(snap["pc_online"])) or (
        target == "phone" and bool(snap["phone_online"])
    )
    speaking = broker.is_speaking() or (
        target == "phone" and bool(snap["phone_online"]) and bool(snap["phone_playing"])
    )
    return {
        "thinking": broker.thinking_count > 0,
        "speaking": speaking,
        "client_online": client_online,
        "muted": muted,
    }


async def _jiritsu_tick() -> None:
    now = time.monotonic()
    fire, reason = jiritsu.evaluate(now, **_jiritsu_conditions())
    if not fire:
        if reason in ("muted", "no_client"):
            # 聞こえない間の沈黙は数えない（再接続・解除直後の突然の発話防止）
            jiritsu.note_unavailable(now)
        return

    silence_min = (now - jiritsu.baseline_at) / 60.0
    jiritsu.record_fire(now)
    jiritsu.in_flight = True
    await broker.broadcast("jiritsu_changed", _jiritsu_snapshot())
    ok = False
    try:
        prompt = build_jiritsu_prompt(datetime.now().astimezone(), silence_min)
        result = await _handle_talk(
            TalkRequest(text=prompt, channel=cfg.default_channel),
            jiritsu_fire=True,
        )
        ok = bool(result.get("ok")) and int(result.get("chunks") or 0) > 0
    except Exception as e:
        print(f"[Jiritsu] 発話失敗: {e}")
    finally:
        jiritsu.in_flight = False

    if ok:
        jiritsu.record_success()
    elif jiritsu.record_failure():
        await broker.broadcast(
            "subtitle",
            {
                "turn_id": str(uuid.uuid4()),
                "role": "system",
                "text": "自立モードを自動停止しました（連続失敗）",
            },
        )
    await broker.broadcast("jiritsu_changed", _jiritsu_snapshot())


async def jiritsu_worker() -> None:
    while True:
        await asyncio.sleep(20)
        try:
            await _jiritsu_tick()
        except Exception as e:
            print(f"[Jiritsu] tick error: {e}")


async def _sse_stream(request: Request, client_name: str):
    replay: list[tuple[int, str, dict[str, Any]]] = []
    try:
        last_event_id_raw = (
            request.headers.get("Last-Event-ID")
            or request.headers.get("last-event-id")
        )
    except Exception:
        last_event_id_raw = None
    if last_event_id_raw is not None:
        try:
            replay = broker.replay_since(int(last_event_id_raw), client_name)
        except (TypeError, ValueError):
            replay = []
    q: asyncio.Queue[tuple[str, dict[str, Any], int]] = asyncio.Queue(maxsize=100)
    broker.subscribers[q] = client_name
    router.on_sse_connect(client_name)
    await broker.broadcast("route_changed", router.snapshot())

    async def stream():
        try:
            for event_id, ev, data in replay:
                yield f"id: {event_id}\nevent: {ev}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            yield f"event: status\ndata: {json.dumps({'state': 'idle'})}\n\n"
            yield f"event: route_changed\ndata: {json.dumps(router.snapshot())}\n\n"
            yield f"event: voice_changed\ndata: {json.dumps(_voice_payload(for_phone=client_name == 'phone'), ensure_ascii=False)}\n\n"
            yield f"event: jiritsu_changed\ndata: {json.dumps(_jiritsu_snapshot(), ensure_ascii=False)}\n\n"
            avatar_payload = await asyncio.to_thread(avatar_store.avatars_payload)
            yield f"event: avatar_changed\ndata: {json.dumps(avatar_payload, ensure_ascii=False)}\n\n"
            residents_payload = await asyncio.to_thread(_residents_snapshot)
            yield f"event: chat_residents_changed\ndata: {json.dumps(residents_payload, ensure_ascii=False)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev, data, event_id = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"id: {event_id}\nevent: {ev}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            broker.subscribers.pop(q, None)
            router.on_sse_disconnect(client_name)
            await broker.broadcast("route_changed", router.snapshot())

    return StreamingResponse(stream(), media_type="text/event-stream")


async def _handle_playback_finished() -> dict[str, Any]:
    # 再生終了通知として扱う: 推定していた再生終了時刻を現在時刻まで戻す。
    # 通知が来ない場合は従来の推定時刻のまま（フォールバックとして残す）。
    now = time.monotonic()
    try:
        _tts_busy = bool(broker.tts_active or not broker.tts_queue.empty())
    except Exception:
        _tts_busy = False
    if not _tts_busy:
        try:
            broker.speaking_until = min(broker.speaking_until, now)
        except Exception:
            try:
                broker.speaking_until = now
            except Exception:
                pass
    await broker.broadcast("playback_finished", {})
    return {"ok": True}


def _serve_wav(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    if not safe_name or safe_name in {".", ".."}:
        raise HTTPException(status_code=404, detail="Not found")
    target = WAV_DIR / safe_name
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(target, media_type="audio/wav")


# ============================================================
# 1) Port 8765: PCビューア専用 (127.0.0.1 のみ)
# ============================================================
def _mask_token_in_text(text: str) -> str:
    if "token=" not in text.lower():
        return text
    out: list[str] = []
    lower = text.lower()
    i = 0
    while True:
        j = lower.find("token=", i)
        if j < 0:
            out.append(text[i:])
            break
        value_start = j + len("token=")
        end = value_start
        while end < len(text) and not text[end].isspace() and text[end] not in "&\"',)]}":
            end += 1
        out.append(text[i:value_start])
        # msg側の "%s" 等の書式指定子はマスクすると args との不整合で
        # ログ出力時に例外になるため、そのまま残す（実値はargs側でマスクされる）
        if "%" in text[value_start:end]:
            out.append(text[value_start:end])
        elif end > value_start:
            out.append("***")
        i = end
    return "".join(out)


def _mask_token_in_value(value: Any) -> Any:
    if isinstance(value, str):
        return _mask_token_in_text(value)
    if isinstance(value, tuple):
        return tuple(_mask_token_in_value(v) for v in value)
    if isinstance(value, list):
        return [_mask_token_in_value(v) for v in value]
    if isinstance(value, dict):
        return {k: _mask_token_in_value(v) for k, v in value.items()}
    return value


@asynccontextmanager
async def local_lifespan(_app: FastAPI):
    WAV_DIR.mkdir(parents=True, exist_ok=True)
    broker.worker_task = asyncio.create_task(broker.tts_worker())
    broker.housekeep_task = asyncio.create_task(broker.housekeep_worker())
    broker.jiritsu_task = asyncio.create_task(jiritsu_worker())
    await muse.start_keepalive()
    if cfg.auto_start_tts:
        asyncio.create_task(tts.ensure_ready())
    try:
        yield
    finally:
        if broker.worker_task:
            broker.worker_task.cancel()
        if broker.housekeep_task:
            broker.housekeep_task.cancel()
        if broker.jiritsu_task:
            broker.jiritsu_task.cancel()
        await muse.stop_all()
        await tts.close()


local_app = FastAPI(title="Muse Bridge Local (8765)", lifespan=local_lifespan)


@local_app.get("/api/health")
async def local_health(request: Request):
    if not _is_localhost(_client_ip(request)):
        raise HTTPException(status_code=403, detail="Localhost only")
    return {
        "ok": True,
        "channels": cfg.channels,
        "voice": tts.current_preset_id,
        "route": router.snapshot(),
        "dist_ready": DIST_DIR.exists(),
    }


@local_app.post("/api/playback_finished")
async def local_playback_finished(request: Request):
    if not _is_localhost(_client_ip(request)):
        raise HTTPException(status_code=403, detail="Localhost only")
    return await _handle_playback_finished()


@local_app.get("/api/local-auth")
async def local_auth(request: Request):
    if not _is_localhost(_client_ip(request)):
        raise HTTPException(status_code=403, detail="Localhost only")
    # DNSリバインディング対策: Hostがlocalhost系でなければトークンを渡さない
    raw_host = (request.headers.get("host") or "").strip().lower()
    host = raw_host[1:].split("]", 1)[0] if raw_host.startswith("[") else raw_host.rsplit(":", 1)[0]
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise HTTPException(status_code=403, detail="Invalid Host")
    return {"token": sec.local_token}


@local_app.get("/api/channels")
async def local_channels(request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    return {"default": cfg.default_channel, "channels": cfg.channels}


@local_app.get("/api/voice")
async def local_get_voice(request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    return _voice_payload()


@local_app.post("/api/voice")
async def local_set_voice(req: VoiceRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    try:
        preset = tts.set_preset(req.preset)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await _broadcast_voice_changed(preset)
    return {"ok": True, **_voice_payload(preset)}


@local_app.get("/api/route")
async def local_get_route(request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    return router.snapshot()


@local_app.post("/api/route")
async def local_set_route(req: RouteRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    router.override_mode = req.mode
    snap = router.snapshot()
    await broker.broadcast("route_changed", snap)
    return {"ok": True, **snap}


@local_app.get("/api/jiritsu")
async def local_get_jiritsu(request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    return _jiritsu_snapshot()


@local_app.post("/api/jiritsu")
async def local_set_jiritsu(req: JiritsuRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    return await _apply_jiritsu(req)


@local_app.post("/api/talk")
async def local_talk(req: TalkRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    return await _handle_talk(req)


@local_app.post("/api/stop")
async def local_stop(request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    # 停止操作の直後に自立発話で再開しない
    jiritsu.note_user_activity(time.monotonic())
    await broker.stop_all()
    return {"ok": True}


@local_app.post("/api/shutdown")
async def local_shutdown(request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    asyncio.create_task(shutdown_all_tasks())
    return {"ok": True, "shutting_down": True}


@local_app.get("/api/events")
async def local_events(request: Request, token: str | None = Query(default=None), authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization, query_token=token)
    return await _sse_stream(request, "pc")


@local_app.get("/api/wav/{filename}")
async def local_wav(filename: str, request: Request):
    if not _is_localhost(_client_ip(request)):
        raise HTTPException(status_code=403, detail="Localhost only")
    return _serve_wav(filename)


def _avatars_payload() -> dict[str, Any]:
    return avatar_store.avatars_payload()


def _residents_snapshot() -> dict[str, Any]:
    return residents.snapshot(valid_presets=tts.valid_preset_ids())


async def _broadcast_chat_residents_changed() -> dict[str, Any]:
    snap = await asyncio.to_thread(_residents_snapshot)
    await broker.broadcast("chat_residents_changed", snap)
    return snap


async def _resolve_speak_resident(
    chat_id: str | None, chat_name: str | None, resident_id: str | None = None
) -> dict[str, Any]:
    resident_preset = _resident_preset_id(resident_id)
    if resident_preset:
        return {"ok": True, "chat_id": chat_id, "mode": "resident",
                "preset": resident_preset, "avatar": None, "role": resident_id}
    async with _chat_residents_lock:
        res = await asyncio.to_thread(
            residents.resolve_for_speak,
            chat_id,
            chat_name,
            tts.valid_preset_ids(),
            tts.current_preset_id,
        )
    changed = bool(res.pop("changed", False))
    if changed:
        await _broadcast_chat_residents_changed()
    return res


def _patch_from_update_req(req: ChatResidentUpdateRequest) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    for field in (
        "name", "mode", "preset", "avatar", "role",
        "scope", "sort_order", "is_default", "expose_to_space",
        "chat_status", "role_source",
    ):
        if field in req.model_fields_set:
            patch[field] = getattr(req, field)
    return patch


async def _upsert_chat_resident(
    chat_id: str, patch: dict[str, Any], actor: str
) -> dict[str, Any]:
    async with _chat_residents_lock:
        try:
            res = await asyncio.to_thread(
                residents.upsert_chat,
                chat_id,
                patch,
                actor,
                valid_presets=tts.valid_preset_ids(),
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        snap = await asyncio.to_thread(_residents_snapshot)
    if res["changed"]:
        await broker.broadcast("chat_residents_changed", snap)
    return {"ok": True, "result": res, "chat": res["entry"], **snap}


async def _delete_chat_resident(chat_id: str) -> dict[str, Any]:
    async with _chat_residents_lock:
        try:
            deleted = await asyncio.to_thread(residents.delete_chat, chat_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if not deleted:
            raise HTTPException(status_code=404, detail="Chat not found")
        snap = await asyncio.to_thread(_residents_snapshot)
    await broker.broadcast("chat_residents_changed", snap)
    return {"ok": True, "deleted": chat_id, **snap}


def _save_current_avatar(avatar_id: str) -> dict[str, Any] | None:
    if not avatar_store.save_current_avatar(avatar_id):
        return None
    return _avatars_payload()


async def _set_current_avatar(avatar_id: str) -> dict[str, Any]:
    payload = await asyncio.to_thread(_save_current_avatar, avatar_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Unknown avatar")
    await broker.broadcast("avatar_changed", payload)
    return {"ok": True, **payload}


def _avatar_package(avatar_id: str) -> dict[str, Any]:
    found = avatar_store.get_avatar(avatar_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Unknown avatar")
    avatar_dir, decl = found
    return avatar_store.package_manifest(avatar_dir, decl)


def _avatar_file(avatar_id: str, rel_path: str) -> FileResponse:
    found = avatar_store.get_avatar(avatar_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Unknown avatar")
    target = avatar_store.resolve_avatar_file(found[0], rel_path)
    if target is None:
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(target)


@local_app.get("/api/avatars")
async def local_list_avatars(request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    return await asyncio.to_thread(_avatars_payload)


@local_app.post("/api/avatar")
async def local_set_avatar(req: AvatarRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    return await _set_current_avatar(req.avatar)


@local_app.get("/api/avatars/{avatar_id}")
async def local_avatar_package(avatar_id: str, request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    return await asyncio.to_thread(_avatar_package, avatar_id)


@local_app.get("/api/avatars/{avatar_id}/files/{rel_path:path}")
async def local_avatar_file(avatar_id: str, rel_path: str, request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    return _avatar_file(avatar_id, rel_path)


@local_app.get("/api/chats")
async def local_list_chats(request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    return await asyncio.to_thread(_residents_snapshot)


@local_app.get("/api/roles")
async def local_list_roles(request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    return {"ok": True, "roles": await asyncio.to_thread(residents.roles_snapshot)}


@local_app.put("/api/chats/{chat_id}")
async def local_upsert_chat(chat_id: str, req: ChatResidentUpdateRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    return await _upsert_chat_resident(chat_id, _patch_from_update_req(req), "app")


@local_app.delete("/api/chats/{chat_id}")
async def local_delete_chat(chat_id: str, request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    return await _delete_chat_resident(chat_id)


if DIST_DIR.exists():
    local_app.mount("/", StaticFiles(directory=str(DIST_DIR), html=True), name="static")
elif PUBLIC_DIR.exists():
    local_app.mount("/public", StaticFiles(directory=str(PUBLIC_DIR)), name="public")


# ============================================================
# 2) Port 8766: Muse VM専用 (Tailscale Serve --https=8443 向け)
# ============================================================
muse_app = FastAPI(title="Muse Bridge VM Speak (8766)")


@muse_app.post("/api/speak")
async def muse_speak(req: SpeakRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_muse_auth(request, authorization)
    if req.turn_id and req.turn_id in broker.recent_turns:
        return {"ok": True, "deduped": True}
    if len(req.text.encode("utf-8")) > 120 * 1024:
        raise HTTPException(status_code=413, detail="Text too large")
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Empty text")

    # seen_turn / subtitle / jiritsu より前に対応表解決・ブロック判定を行う
    resolved = await _resolve_speak_resident(req.chat_id, req.chat_name, req.resident_id)
    if not resolved.get("ok"):
        return resolved

    if broker.seen_turn(req.turn_id):
        return {"ok": True, "deduped": True}
    display_text, chunks = build_utterances(
        text,
        tts_mode="full",
        default_expression=req.expression,
        default_motion=req.motion,
        default_handL=req.handL,
        default_handR=req.handR,
        default_pose=req.pose,
        extra_motion_ids=avatar_store.declared_motion_ids(),
        extra_expression_ids=avatar_store.declared_expression_ids(),
    )
    # 音声ミラー等の自発発話直後に自立モードが重ならないよう沈黙を数え直す
    jiritsu.note_user_activity(time.monotonic())
    await broker.broadcast(
        "subtitle",
        {"turn_id": req.turn_id or str(uuid.uuid4()), "role": "muse", "text": display_text},
    )
    preset_id = resolved["preset"]
    avatar_id = resolved.get("avatar")
    await broker.enqueue_chunks(
        chunks, preset_id, avatar_id, chat_id=resolved["chat_id"]
    )
    return {"ok": True, "chunks": len(chunks), "preset": preset_id}



@muse_app.post("/api/speak/prepare")
async def muse_speak_prepare(req: SpeakRequest, request: Request, authorization: str | None = Header(default=None)):
    """外部生成用: 声の解決とチャンク分割だけを行い、合成・再生はしない。

    VM側が返ったチャンクごとに音声を生成し、/api/speak-audio へ渡す。
    turn_id の重複排除は最終投入（speak-audio）側で行う。
    peer_tokenでも通る（シロ担当チャットのみ）。
    """
    auth_kind = _require_muse_or_peer_auth(request, authorization)
    if auth_kind == "peer":
        _require_peer_scope(req.chat_id, req.resident_id)
    if len(req.text.encode("utf-8")) > 120 * 1024:
        raise HTTPException(status_code=413, detail="Text too large")
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Empty text")
    resolved = await _resolve_speak_resident(req.chat_id, req.chat_name, req.resident_id)
    if not resolved.get("ok"):
        return resolved

    display_text, chunks = build_utterances(
        text,
        tts_mode="full",
        default_expression=req.expression,
        default_motion=req.motion,
        default_handL=req.handL,
        default_handR=req.handR,
        default_pose=req.pose,
        extra_motion_ids=avatar_store.declared_motion_ids(),
        extra_expression_ids=avatar_store.declared_expression_ids(),
    )
    preset_id = resolved["preset"]
    avatar_id = resolved.get("avatar")
    _log_speak_auth(auth_kind, "speak/prepare", resolved["chat_id"], resolved.get("role"))
    preset_entry = next((p for p in cfg.voice_presets if p.get("id") == preset_id), {})
    return {
        "ok": True,
        "chat_id": resolved["chat_id"],
        "mode": resolved["mode"],
        "role": resolved.get("role"),
        "preset": preset_id,
        "engine": preset_entry.get("engine"),
        "avatar": avatar_id,
        "display_text": display_text,
        "chunks": [
            {
                "display_text": c.display_text,
                "speech_text": c.speech_text,
                "expression": c.expression,
                "motion": c.motion,
                "handL": c.handL,
                "handR": c.handR,
                "pose": c.pose,
            }
            for c in chunks
        ],
    }


@muse_app.post("/api/speak-audio")
async def muse_speak_audio(req: SpeakAudioRequest, request: Request, authorization: str | None = Header(default=None)):
    """外部生成済み音声（チャンクごとのWAV）を受け取り再生キューへ入れる。

    peer_tokenでも通る（シロ担当チャットのみ）。
    """
    auth_kind = _require_muse_or_peer_auth(request, authorization)
    if auth_kind == "peer":
        _require_peer_scope(req.chat_id, req.resident_id)
    if req.turn_id and req.turn_id in broker.recent_turns:
        return {"ok": True, "deduped": True}
    if not req.chunks or len(req.chunks) > MAX_TTS_QUEUE_SIZE:
        raise HTTPException(status_code=400, detail="chunks must be 1-24")
    resolved = await _resolve_speak_resident(req.chat_id, req.chat_name, req.resident_id)
    if not resolved.get("ok"):
        return resolved

    items: list[tuple[UtteranceChunk, bytes, float]] = []
    total_bytes = 0
    for c in req.chunks:
        if len(c.speech_text.encode("utf-8")) > 8192 or len(c.display_text.encode("utf-8")) > 8192:
            raise HTTPException(status_code=413, detail="Chunk text too large")
        wav_bytes, duration = _decode_and_validate_wav(
            c.wav_base64, min_seconds=0.1, max_seconds=60.0, max_bytes=MAX_WAV_BYTES
        )
        total_bytes += len(wav_bytes)
        if total_bytes > 32 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Audio payload too large")
        items.append((
            UtteranceChunk(
                display_text=c.display_text,
                speech_text=c.speech_text,
                expression=c.expression,
                motion=c.motion,
                handL=c.handL,
                handR=c.handR,
                pose=c.pose,
            ),
            wav_bytes,
            duration,
        ))
    if broker.seen_turn(req.turn_id):
        return {"ok": True, "deduped": True}
    if resolved["mode"] in ("fixed", "resident") or auth_kind == "peer":
        # 固定住人・住人指定・peer経由はリクエスト側の preset/avatar を
        # 無視し対応表で強制上書きする（声名義のすり替え防止）
        preset_id = resolved["preset"]
        avatar_id = resolved.get("avatar")
    else:
        preset_id = (
            req.preset
            if req.preset and req.preset in tts.valid_preset_ids()
            else tts.current_preset_id
        )
        avatar_id = None
    jiritsu.note_user_activity(time.monotonic())
    subtitle = req.subtitle_text
    if subtitle is None:
        subtitle = "".join(c.display_text for c in req.chunks)
    if subtitle:
        await broker.broadcast(
            "subtitle",
            {
                "turn_id": req.turn_id or str(uuid.uuid4()),
                "role": "muse",
                "text": subtitle,
            },
        )
    _log_speak_auth(auth_kind, "speak-audio", resolved["chat_id"], resolved.get("role"))
    await broker.enqueue_audio_chunks(
        items, preset_id, avatar_id, chat_id=resolved["chat_id"]
    )
    return {"ok": True, "chunks": len(items), "preset": preset_id}


@muse_app.get("/api/chats")
async def muse_list_chats(request: Request, authorization: str | None = Header(default=None)):
    _require_muse_auth(request, authorization)
    return await asyncio.to_thread(_residents_snapshot)


@muse_app.post("/api/chats/sync")
async def muse_sync_chats(req: ChatResidentSyncRequest, request: Request, authorization: str | None = Header(default=None)):
    # peer_tokenでも通るが、登録・更新できるのは role="shiro" の
    # エントリのみ（他ロール混入・他ロール既存の上書きは全体403）。
    auth_kind = _require_muse_or_peer_auth(request, authorization)
    print(f"[speak] auth={auth_kind} route=chats/sync chats={len(req.chats)}")
    items: list[dict[str, Any]] = []
    for item in req.chats:
        d: dict[str, Any] = {"chat_id": item.chat_id}
        for field in (
            "name", "mode", "preset", "avatar", "role",
            "scope", "sort_order", "is_default", "expose_to_space",
            "chat_status", "role_source",
        ):
            if field in item.model_fields_set:
                d[field] = getattr(item, field)
        items.append(d)
    async with _chat_residents_lock:
        try:
            res = await asyncio.to_thread(
                residents.sync_chats,
                items,
                valid_presets=tts.valid_preset_ids(),
                restrict_role=PEER_ROLE if auth_kind == "peer" else None,
            )
        except PermissionError as e:
            print(f"[speak] auth=peer denied route=chats/sync reason={e}")
            raise HTTPException(status_code=403, detail=str(e)) from e
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        snap = await asyncio.to_thread(_residents_snapshot)
    changed = bool(res.pop("changed", False))
    if changed:
        await broker.broadcast("chat_residents_changed", snap)
    return res


@muse_app.get("/api/roles")
async def muse_list_roles(request: Request, authorization: str | None = Header(default=None)):
    _require_muse_auth(request, authorization)
    return {"ok": True, "roles": await asyncio.to_thread(residents.roles_snapshot)}


@muse_app.post("/api/roles/sync")
async def muse_sync_roles(req: RoleCatalogSyncRequest, request: Request, authorization: str | None = Header(default=None)):
    """ロールカタログ同期（Muse専用）。空配列・active大幅減はforce無しで400。"""
    _require_muse_auth(request, authorization)
    items = [item.model_dump() for item in req.roles]
    async with _chat_residents_lock:
        try:
            res = await asyncio.to_thread(
                residents.sync_roles, items, force=req.force
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        snap = await asyncio.to_thread(_residents_snapshot)
    if res["changed"]:
        await broker.broadcast("chat_residents_changed", snap)
    return res


@muse_app.put("/api/chats/{chat_id}")
async def muse_upsert_chat(chat_id: str, req: ChatResidentUpdateRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_muse_auth(request, authorization)
    return await _upsert_chat_resident(chat_id, _patch_from_update_req(req), "muse")


@muse_app.get("/api/voice")
async def muse_get_voice(request: Request, authorization: str | None = Header(default=None)):
    _require_muse_auth(request, authorization)
    return _voice_payload()


@muse_app.post("/api/voice")
async def muse_set_voice(req: VoiceRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_muse_auth(request, authorization)
    try:
        preset = tts.set_preset(req.preset)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    await _broadcast_voice_changed(preset)
    return {"ok": True, **_voice_payload(preset)}


@muse_app.post("/api/voice/register")
async def muse_register_voice(req: VoiceRegisterRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_muse_auth(request, authorization)
    preset_id = _validate_voice_id(req.id)
    if preset_id in BUILTIN_VOICE_IDS:
        raise HTTPException(status_code=409, detail="Cannot overwrite built-in preset")
    label = req.label.strip()
    if not label or len(label) > 64:
        raise HTTPException(status_code=400, detail="label must be 1-64 characters")
    try:
        role = validate_role(req.role)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if req.engine not in (None, "external"):
        raise HTTPException(status_code=400, detail="engine must be external or omitted")
    wav_bytes = None
    if req.engine == "external":
        if req.wav_base64:
            raise HTTPException(status_code=400, detail="external preset takes no wav_base64")
    else:
        if not req.wav_base64:
            raise HTTPException(status_code=400, detail="wav_base64 is required")
        wav_bytes, _duration = _decode_and_validate_wav(req.wav_base64)
    async with _voice_lock:
        if wav_bytes is not None:
            VOICES_DIR.mkdir(parents=True, exist_ok=True)
            dest = (VOICES_DIR / f"{preset_id}.wav").resolve()
            if dest.parent != VOICES_DIR.resolve():
                raise HTTPException(status_code=400, detail="Invalid voice file path")
            tmp_wav = dest.with_name(dest.name + ".tmp")
            tmp_wav.write_bytes(wav_bytes)
            tmp_wav.replace(dest)
        new_entry: dict[str, Any] = {"id": preset_id, "label": label}
        if req.engine == "external":
            new_entry["engine"] = "external"
        if role is not None:
            new_entry["role"] = role
        # 再登録でrole省略時は既存roleを引き継ぐ（upsert側で処理）
        updated = upsert_custom_voice_preset(load_custom_voice_presets(), new_entry)
        new_entry = updated[-1]
        save_custom_voice_presets(updated)
        refresh_voice_presets(cfg)
    await _broadcast_voice_changed()
    await _broadcast_chat_residents_changed()
    return {"ok": True, "preset": new_entry, "presets": cfg.voice_presets}


@muse_app.delete("/api/voice/{preset_id}")
async def muse_delete_voice(preset_id: str, request: Request, authorization: str | None = Header(default=None)):
    _require_muse_auth(request, authorization)
    _validate_voice_id(preset_id)
    if preset_id in BUILTIN_VOICE_IDS:
        raise HTTPException(status_code=400, detail="Cannot delete built-in preset")
    if preset_id == tts.current_preset_id:
        raise HTTPException(status_code=409, detail="Cannot delete currently active preset")
    async with _voice_lock:
        custom = load_custom_voice_presets()
        if not any(p["id"] == preset_id for p in custom):
            raise HTTPException(status_code=404, detail="Registered preset not found")
        save_custom_voice_presets([p for p in custom if p["id"] != preset_id])
        wav_path = (VOICES_DIR / f"{preset_id}.wav").resolve()
        if wav_path.parent == VOICES_DIR.resolve():
            wav_path.unlink(missing_ok=True)
        refresh_voice_presets(cfg)
    await _broadcast_voice_changed()
    await _broadcast_chat_residents_changed()
    return {"ok": True, "deleted": preset_id, "presets": cfg.voice_presets}


@muse_app.post("/api/approval")
async def muse_create_approval(req: ApprovalCreateRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_muse_auth(request, authorization)
    title = req.title.strip()
    if not title or len(title) > 200 or len(req.detail) > 1000:
        raise HTTPException(status_code=400, detail="title/detail too long or empty")
    try:
        created = approvals.create(title, req.detail.strip(), req.level)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await broker.broadcast("approval_request", created)
    return {"ok": True, **created}


@muse_app.get("/api/approval/{approval_id}")
async def muse_get_approval(approval_id: str, request: Request, authorization: str | None = Header(default=None)):
    _require_muse_auth(request, authorization)
    found = approvals.get(approval_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Approval not found")
    return found


# ============================================================
# 3) Port 8767: Androidスマホアプリ専用 (Funnel公開対象・phone_token必須)
# ============================================================
phone_app = FastAPI(title="Muse Bridge Phone (8767)")


@phone_app.get("/api/health")
async def phone_health(request: Request, authorization: str | None = Header(default=None)):
    _require_phone_or_space_auth(request, authorization)
    return {
        "ok": True,
        "voice": tts.current_preset_id,
        "route": router.snapshot(),
        "talk_enabled": cfg.allow_phone_talk,
    }


@phone_app.post("/api/heartbeat")
async def phone_heartbeat(request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth(request, authorization)
    # 本文は任意（旧アプリは {}、新アプリは muted/playing を申告する）
    muted: bool | None = None
    playing: bool | None = None
    try:
        body = await request.json()
    except Exception:
        body = None
    if isinstance(body, dict):
        if isinstance(body.get("muted"), bool):
            muted = body["muted"]
        if isinstance(body.get("playing"), bool):
            playing = body["playing"]
    router.on_heartbeat("phone", muted=muted, playing=playing)
    return {"ok": True, **router.snapshot(), "jiritsu": _jiritsu_snapshot()}


@phone_app.post("/api/playback_started")
async def phone_playback_started(request: Request, authorization: str | None = Header(default=None)):
    # スマホのネイティブ再生が実際に始まった通知。WebView側ビューアは
    # これを受けて口パク・表情・モーションを開始し、音声と同期させる
    # （speak到着時点で始めるとダウンロード分だけ口パクが先行する）。
    _require_phone_auth(request, authorization)
    try:
        body = await request.json()
    except Exception:
        body = None
    seq = body.get("seq") if isinstance(body, dict) else None
    if not isinstance(seq, int) or isinstance(seq, bool) or seq <= 0:
        return JSONResponse({"ok": False, "error": "seq required"}, status_code=400)
    await broker.broadcast("playback_started", {"seq": seq})
    return {"ok": True}


@phone_app.get("/api/events")
async def phone_events(
    request: Request,
    token: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
):
    _require_phone_auth_or_cookie(request, authorization, query_token=token)
    return await _sse_stream(request, "phone")


@phone_app.get("/api/wav/{filename}")
async def phone_wav(
    filename: str,
    request: Request,
    token: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
):
    _require_phone_auth_or_cookie(request, authorization, query_token=token)
    return _serve_wav(filename)


@phone_app.get("/api/voice")
async def phone_get_voice(request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth_or_cookie(request, authorization)
    # スマホ表示に要るのはlabelだけ。role全文（tone等）は渡さない
    return _voice_payload(for_phone=True)


@phone_app.post("/api/voice")
async def phone_set_voice(req: VoiceRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth(request, authorization)
    try:
        preset = tts.set_preset(req.preset)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await _broadcast_voice_changed(preset)
    return {"ok": True, **_voice_payload(preset, for_phone=True)}


@phone_app.get("/api/route")
async def phone_get_route(request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth_or_cookie(request, authorization)
    return router.snapshot()


@phone_app.post("/api/route")
async def phone_set_route(req: RouteRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth(request, authorization)
    router.override_mode = req.mode
    snap = router.snapshot()
    await broker.broadcast("route_changed", snap)
    return {"ok": True, **snap}


@phone_app.get("/api/jiritsu")
async def phone_get_jiritsu(request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth_or_cookie(request, authorization)
    return _jiritsu_snapshot()


@phone_app.post("/api/jiritsu")
async def phone_set_jiritsu(req: JiritsuRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth(request, authorization)
    return await _apply_jiritsu(req)


@phone_app.get("/api/channels")
async def phone_channels(request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth_or_cookie(request, authorization)
    return {"default": cfg.default_channel, "channels": cfg.channels}


@phone_app.post("/api/talk")
async def phone_talk(req: TalkRequest, request: Request, authorization: str | None = Header(default=None)):
    auth_kind = _require_phone_or_space_auth(request, authorization)
    if not cfg.allow_phone_talk:
        raise HTTPException(status_code=403, detail="Phone talk is disabled in config")
    if auth_kind == "space" and req.chat_id:
        chat_id = _validate_talk_target(req)
        guard = await asyncio.to_thread(residents.space_talk_guard, chat_id)
        if guard is not None:
            raise HTTPException(status_code=guard[0], detail=guard[1])
    return await _handle_talk(req)


@phone_app.get("/api/recent")
async def phone_recent(request: Request, since: int = 0, authorization: str | None = Header(default=None)):
    """MuseCityスペース用: 直近のspeakイベントをカーソル以降で返す。

    ログ表示は読み上げた会話だけ（ボイスアプリ方式）。全文はチャット側。
    """
    auth_kind = _require_phone_or_space_auth(request, authorization)
    visible_ids = (
        await asyncio.to_thread(residents.space_visible_chat_ids)
        if auth_kind == "space"
        else None
    )
    events = []
    for event_id, ts, event, data, phone_data in broker._recent_sse_events:
        if event_id <= since or event != "speak":
            continue
        if visible_ids is not None and data.get("chat_id") not in visible_ids:
            continue
        events.append({
            "id": event_id,
            "text": data.get("text"),
            "expression": data.get("expression"),
            "preset": data.get("preset"),
            "chat_id": data.get("chat_id"),
        })
    return {"ok": True, "cursor": broker._sse_seq, "events": events}


@phone_app.post("/api/stop")
async def phone_stop(request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth(request, authorization)
    if not cfg.allow_phone_talk:
        raise HTTPException(status_code=403, detail="Phone talk is disabled in config")
    jiritsu.note_user_activity(time.monotonic())
    await broker.stop_all()
    return {"ok": True}


@phone_app.post("/api/playback_finished")
async def phone_playback_finished(request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth_or_cookie(request, authorization)
    return await _handle_playback_finished()


@phone_app.post("/api/approval/{approval_id}/respond")
async def phone_respond_approval(approval_id: str, req: ApprovalRespondRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth(request, authorization)
    result, status = approvals.respond(approval_id, req.decision, req.code, req.via)
    if status in (200, 409, 410):
        await broker.broadcast("approval_resolved", result)
    return JSONResponse(result, status_code=status)


@phone_app.get("/api/avatars")
async def phone_list_avatars(request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth_or_cookie(request, authorization)
    return await asyncio.to_thread(_avatars_payload)


@phone_app.post("/api/avatar")
async def phone_set_avatar(req: AvatarRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth(request, authorization)
    return await _set_current_avatar(req.avatar)


@phone_app.get("/api/avatars/{avatar_id}")
async def phone_avatar_package(avatar_id: str, request: Request, authorization: str | None = Header(default=None)):
    """スマホ向けダウンロード用マニフェスト（モーション宣言＋ファイル一覧＋ハッシュ）。"""
    _require_phone_auth_or_cookie(request, authorization)
    return await asyncio.to_thread(_avatar_package, avatar_id)


@phone_app.get("/api/avatars/{avatar_id}/files/{rel_path:path}")
async def phone_avatar_file(avatar_id: str, rel_path: str, request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth_or_cookie(request, authorization)
    return _avatar_file(avatar_id, rel_path)


@phone_app.get("/api/chats")
async def phone_list_chats(request: Request, authorization: str | None = Header(default=None)):
    auth_kind = _require_phone_or_space_auth(request, authorization, allow_cookie=True)
    if auth_kind == "space":
        # スペース限定トークンには公開・activeな話題だけを最小列で返す
        return await asyncio.to_thread(residents.space_snapshot)
    return await asyncio.to_thread(_residents_snapshot)


@phone_app.get("/api/roles")
async def phone_list_roles(request: Request, authorization: str | None = Header(default=None)):
    auth_kind = _require_phone_or_space_auth(request, authorization, allow_cookie=True)
    roles = await asyncio.to_thread(residents.roles_snapshot)
    if auth_kind == "space":
        roles = [
            {
                "role_id": r["role_id"],
                "display_name": r.get("display_name"),
                "default_voice": r.get("default_voice"),
                "default_avatar": r.get("default_avatar"),
            }
            for r in roles
            if r.get("active", True)
        ]
    return {"ok": True, "roles": roles}


@phone_app.put("/api/chats/{chat_id}")
async def phone_upsert_chat(chat_id: str, req: ChatResidentUpdateRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth(request, authorization)
    return await _upsert_chat_resident(chat_id, _patch_from_update_req(req), "app")


@phone_app.delete("/api/chats/{chat_id}")
async def phone_delete_chat(chat_id: str, request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth(request, authorization)
    return await _delete_chat_resident(chat_id)


@phone_app.get("/avatar/{asset_path:path}")
async def phone_avatar(asset_path: str, request: Request, authorization: str | None = Header(default=None)):
    """スマホWebView向けビューア資産配信。初回はAuthorizationヘッダ、
    以降は派生Cookieで認証する（WebViewのサブリソースにヘッダを付けられないため）。"""
    _require_phone_auth_or_cookie(request, authorization)
    rel = asset_path.strip("/") or "index.html"
    target = (DIST_DIR / rel).resolve()
    if DIST_DIR.resolve() not in target.parents and target != DIST_DIR.resolve():
        raise HTTPException(status_code=404, detail="Not found")
    if target.is_dir():
        target = target / "index.html"
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Not found (dist未ビルドの可能性)")
    resp = FileResponse(target)
    if _token_ok(_bearer_token(authorization), sec.phone_token):
        resp.set_cookie(
            AVATAR_COOKIE,
            _avatar_cookie_value(),
            max_age=7 * 24 * 3600,
            path="/",
            httponly=True,
            samesite="strict",
            secure=(request.headers.get("x-forwarded-proto") == "https"),
        )
    return resp


class MultiServer(uvicorn.Server):
    def install_signal_handlers(self) -> None:
        pass


active_servers: list[MultiServer] = []
_shutdown_started = False


async def shutdown_all_tasks() -> None:
    global _shutdown_started
    if _shutdown_started:
        return
    _shutdown_started = True
    await asyncio.sleep(0.15)
    try:
        await broker.stop_all()
    except Exception:
        pass
    _broker_tasks = [
        t
        for t in (broker.worker_task, broker.housekeep_task, broker.jiritsu_task)
        if t is not None
    ]
    for _task in _broker_tasks:
        _task.cancel()
    if _broker_tasks:
        await asyncio.gather(*_broker_tasks, return_exceptions=True)
    try:
        await muse.stop_all()
    except Exception:
        pass
    try:
        await tts.close()
    except Exception:
        pass
    try:
        await tts.force_kill_all()
    except Exception:
        pass
    for srv in active_servers:
        srv.should_exit = True
    await asyncio.sleep(1.2)
    os._exit(0)


async def serve_all() -> None:
    print(f"[Bridge] PC Local  (8765): http://127.0.0.1:{cfg.local_port}/")
    print(f"[Bridge] Phone API (8767): http://127.0.0.1:{cfg.phone_port}/ (Tailscale Funnel対象)")
    print(f"[Bridge] Muse VM   (8766): http://127.0.0.1:{cfg.muse_port}/api/speak (Tailscale Serve 8443向け)")
    print("[Bridge] tokens: bridge/secrets.json を参照（ログには出さない）")

    import logging as _logging

    class _TokenRedactor(_logging.Filter):
        def filter(self, record):  # type: ignore[override]
            try:
                if isinstance(record.msg, str):
                    record.msg = _mask_token_in_text(record.msg)
                if record.args:
                    record.args = _mask_token_in_value(record.args)
            except Exception:
                pass
            return True

    _logging.getLogger("uvicorn.access").addFilter(_TokenRedactor())

    servers = [
        MultiServer(uvicorn.Config(local_app, host="127.0.0.1", port=cfg.local_port, log_level="info")),
        MultiServer(uvicorn.Config(phone_app, host="127.0.0.1", port=cfg.phone_port, log_level="info")),
        MultiServer(uvicorn.Config(muse_app, host="127.0.0.1", port=cfg.muse_port, log_level="info")),
    ]
    if cfg.phone_lan_ip:
        servers.append(
            MultiServer(uvicorn.Config(phone_app, host=cfg.phone_lan_ip, port=cfg.phone_port, log_level="info"))
        )

    active_servers.clear()
    active_servers.extend(servers)
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    try:
        asyncio.run(serve_all())
    except KeyboardInterrupt:
        pass