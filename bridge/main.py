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
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import (
    BUILTIN_VOICE_IDS,
    DIST_DIR,
    PUBLIC_DIR,
    VOICES_DIR,
    WAV_DIR,
    load_custom_voice_presets,
    load_or_create_config,
    load_or_create_secrets,
    refresh_voice_presets,
    save_custom_voice_presets,
)
from approval import ApprovalRegistry
import avatars as avatar_store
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


class TalkRequest(BaseModel):
    text: str
    channel: str | None = None
    turn_id: str | None = None


class SpeakRequest(BaseModel):
    text: str
    turn_id: str | None = None
    expression: str | None = None
    motion: str | None = None
    handL: str | None = None
    handR: str | None = None
    pose: str | None = None


class RouteRequest(BaseModel):
    mode: RouteMode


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


class VoiceRegisterRequest(BaseModel):
    id: str
    label: str
    wav_base64: str


def _validate_voice_id(preset_id: str) -> str:
    if not VOICE_ID_RE.fullmatch(preset_id):
        raise HTTPException(
            status_code=400,
            detail="id must be 1-32 chars of lowercase letters, digits, or hyphens",
        )
    return preset_id


def _decode_and_validate_wav(wav_base64: str) -> bytes:
    b64 = wav_base64.strip()
    if b64.startswith("data:"):
        _, _, b64 = b64.partition(",")
    max_b64_len = (MAX_WAV_BYTES * 4 // 3) + 64
    if not b64 or len(b64) > max_b64_len:
        raise HTTPException(status_code=413, detail="WAV payload too large or empty")
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="Invalid base64 encoding")
    if len(raw) > MAX_WAV_BYTES:
        raise HTTPException(status_code=413, detail="WAV exceeds 10MB limit")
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
    if duration < MIN_WAV_SECONDS or duration > MAX_WAV_SECONDS:
        raise HTTPException(
            status_code=400,
            detail=f"WAV duration must be between {MIN_WAV_SECONDS}s and {MAX_WAV_SECONDS}s",
        )
    return raw


class HeartbeatRequest(BaseModel):
    client: str = "phone"


MAX_TTS_QUEUE_SIZE = 24


class Broker:
    def __init__(self) -> None:
        self.subscribers: dict[asyncio.Queue[tuple[str, dict[str, Any]]], str] = {}
        self.tts_queue: asyncio.Queue[tuple[int, UtteranceChunk, float]] = asyncio.Queue()
        self.seq = 0
        self.generation_id = 0
        self.recent_turns: deque[str] = deque(maxlen=100)
        self.worker_task: asyncio.Task[None] | None = None
        self.housekeep_task: asyncio.Task[None] | None = None

    async def broadcast(self, event: str, data: dict[str, Any]) -> None:
        for q in list(self.subscribers.keys()):
            try:
                q.put_nowait((event, data))
            except asyncio.QueueFull:
                # 購読者をここで除去するとpresenceのカウントとずれるため、
                # 除去はせず最古のイベントを捨てて最新を入れる。切断処理は
                # ストリーム側のfinallyに一本化する。
                try:
                    q.get_nowait()
                    q.put_nowait((event, data))
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass

    def seen_turn(self, turn_id: str | None) -> bool:
        if not turn_id:
            return False
        if turn_id in self.recent_turns:
            return True
        self.recent_turns.append(turn_id)
        return False

    async def enqueue_chunks(self, chunks: list[UtteranceChunk]) -> None:
        gen = self.generation_id
        now = time.monotonic()
        for c in chunks:
            while self.tts_queue.qsize() >= MAX_TTS_QUEUE_SIZE:
                try:
                    self.tts_queue.get_nowait()
                    self.tts_queue.task_done()
                except asyncio.QueueEmpty:
                    break
            await self.tts_queue.put((gen, c, now))

    async def stop_all(self) -> None:
        self.generation_id += 1
        while not self.tts_queue.empty():
            try:
                self.tts_queue.get_nowait()
                self.tts_queue.task_done()
            except asyncio.QueueEmpty:
                break
        await self.broadcast("stop", {"generation": self.generation_id})
        await self.broadcast("status", {"state": "idle"})

    async def _synthesize_with_retry(self, text: str, wav_path: Path) -> None:
        try:
            await tts.synthesize_to_wav(text, wav_path)
        except Exception:
            await asyncio.sleep(0.3)
            await tts.synthesize_to_wav(text, wav_path)

    async def tts_worker(self) -> None:
        while True:
            gen, chunk, enqueued_at = await self.tts_queue.get()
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
                        },
                    )
                    continue

                self.seq += 1
                seq = self.seq
                wav_name = f"utter_{seq}_{int(time.time() * 1000)}.wav"
                wav_path = WAV_DIR / wav_name
                await self.broadcast("status", {"state": "speaking"})
                await self._synthesize_with_retry(chunk.speech_text, wav_path)
                if gen != self.generation_id:
                    wav_path.unlink(missing_ok=True)
                    continue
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
                        "playback_speed": cfg.playback_speed,
                    },
                )
            except Exception as e:
                await self.broadcast("error", {"message": f"TTSエラー: {e}"})
                await self.broadcast("status", {"state": "idle"})
            finally:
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


def _require_muse_auth(request: Request, authorization: str | None) -> None:
    ip_str = _client_ip(request)
    if not _is_localhost(ip_str):
        if not _is_tailscale(ip_str):
            raise HTTPException(status_code=403, detail="Tailscale IP only")
        if cfg.allowed_muse_ips and ip_str not in cfg.allowed_muse_ips:
            raise HTTPException(status_code=403, detail="IP not in allowed_muse_ips")
    if not _token_ok(_bearer_token(authorization), sec.muse_token):
        raise HTTPException(status_code=401, detail="Invalid muse token")


async def _handle_talk(req: TalkRequest) -> dict[str, Any]:
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Empty text")
    turn_id = req.turn_id or str(uuid.uuid4())
    if broker.seen_turn(turn_id):
        return {"ok": True, "deduped": True}

    await broker.broadcast("subtitle", {"turn_id": turn_id, "role": "user", "text": text})
    await broker.broadcast("status", {"state": "thinking"})

    ch, reply = await muse.send_message(text, channel_id=req.channel)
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
        return {"ok": False, "timed_out": True}

    if not reply.ok:
        await broker.broadcast("error", {"message": f"Muse通信エラー: {reply.error}"})
        await broker.broadcast("status", {"state": "idle"})
        raise HTTPException(status_code=502, detail=reply.error or "Muse error")

    display_text, chunks = build_utterances(reply.text, tts_mode=ch.tts_mode)
    await broker.broadcast(
        "subtitle",
        {"turn_id": turn_id, "role": "muse", "channel": ch.id, "text": display_text},
    )
    if not chunks:
        await broker.broadcast("status", {"state": "idle"})
        return {"ok": True, "chunks": 0, "reply": display_text}

    await broker.enqueue_chunks(chunks)
    return {"ok": True, "chunks": len(chunks), "reply": display_text}


async def _sse_stream(request: Request, client_name: str):
    q: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue(maxsize=100)
    broker.subscribers[q] = client_name
    router.on_sse_connect(client_name)
    await broker.broadcast("route_changed", router.snapshot())

    async def stream():
        try:
            yield f"event: status\ndata: {json.dumps({'state': 'idle'})}\n\n"
            yield f"event: route_changed\ndata: {json.dumps(router.snapshot())}\n\n"
            yield f"event: voice_changed\ndata: {json.dumps({'current': tts.current_preset_id, 'presets': cfg.voice_presets}, ensure_ascii=False)}\n\n"
            avatar_payload = await asyncio.to_thread(avatar_store.avatars_payload)
            yield f"event: avatar_changed\ndata: {json.dumps(avatar_payload, ensure_ascii=False)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev, data = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"event: {ev}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            broker.subscribers.pop(q, None)
            router.on_sse_disconnect(client_name)
            await broker.broadcast("route_changed", router.snapshot())

    return StreamingResponse(stream(), media_type="text/event-stream")


def _serve_wav(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    target = WAV_DIR / safe_name
    if not target.exists():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(target, media_type="audio/wav")


# ============================================================
# 1) Port 8765: PCビューア専用 (127.0.0.1 のみ)
# ============================================================
@asynccontextmanager
async def local_lifespan(_app: FastAPI):
    WAV_DIR.mkdir(parents=True, exist_ok=True)
    broker.worker_task = asyncio.create_task(broker.tts_worker())
    broker.housekeep_task = asyncio.create_task(broker.housekeep_worker())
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
    return {"current": tts.current_preset_id, "presets": cfg.voice_presets}


@local_app.post("/api/voice")
async def local_set_voice(req: VoiceRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    try:
        preset = tts.set_preset(req.preset)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await broker.broadcast("voice_changed", {"current": preset, "presets": cfg.voice_presets})
    return {"ok": True, "current": preset}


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


@local_app.post("/api/talk")
async def local_talk(req: TalkRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    return await _handle_talk(req)


@local_app.post("/api/stop")
async def local_stop(request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    await broker.stop_all()
    return {"ok": True}


@local_app.post("/api/shutdown")
async def local_shutdown(request: Request, authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization)
    asyncio.create_task(shutdown_all_tasks())
    return {"ok": True, "shutting_down": True}


@local_app.get("/api/events")
async def local_events(request: Request, token: str = Query(...), authorization: str | None = Header(default=None)):
    _require_local_auth(request, authorization, query_token=token)
    return await _sse_stream(request, "pc")


@local_app.get("/api/wav/{filename}")
async def local_wav(filename: str, request: Request):
    if not _is_localhost(_client_ip(request)):
        raise HTTPException(status_code=403, detail="Localhost only")
    return _serve_wav(filename)


def _avatars_payload() -> dict[str, Any]:
    return avatar_store.avatars_payload()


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
    if broker.seen_turn(req.turn_id):
        return {"ok": True, "deduped": True}
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Empty text")

    display_text, chunks = build_utterances(
        text,
        tts_mode="full",
        default_expression=req.expression,
        default_motion=req.motion,
        default_handL=req.handL,
        default_handR=req.handR,
        default_pose=req.pose,
    )
    await broker.broadcast(
        "subtitle",
        {"turn_id": req.turn_id or str(uuid.uuid4()), "role": "muse", "text": display_text},
    )
    await broker.enqueue_chunks(chunks)
    return {"ok": True, "chunks": len(chunks)}



@muse_app.get("/api/voice")
async def muse_get_voice(request: Request, authorization: str | None = Header(default=None)):
    _require_muse_auth(request, authorization)
    return {"current": tts.current_preset_id, "presets": cfg.voice_presets}


@muse_app.post("/api/voice")
async def muse_set_voice(req: VoiceRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_muse_auth(request, authorization)
    try:
        preset = tts.set_preset(req.preset)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    await broker.broadcast("voice_changed", {"current": preset, "presets": cfg.voice_presets})
    return {"ok": True, "current": preset, "presets": cfg.voice_presets}


@muse_app.post("/api/voice/register")
async def muse_register_voice(req: VoiceRegisterRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_muse_auth(request, authorization)
    preset_id = _validate_voice_id(req.id)
    if preset_id in BUILTIN_VOICE_IDS:
        raise HTTPException(status_code=409, detail="Cannot overwrite built-in preset")
    label = req.label.strip()
    if not label or len(label) > 64:
        raise HTTPException(status_code=400, detail="label must be 1-64 characters")
    wav_bytes = _decode_and_validate_wav(req.wav_base64)
    async with _voice_lock:
        VOICES_DIR.mkdir(parents=True, exist_ok=True)
        dest = (VOICES_DIR / f"{preset_id}.wav").resolve()
        if dest.parent != VOICES_DIR.resolve():
            raise HTTPException(status_code=400, detail="Invalid voice file path")
        tmp_wav = dest.with_name(dest.name + ".tmp")
        tmp_wav.write_bytes(wav_bytes)
        tmp_wav.replace(dest)
        new_entry = {"id": preset_id, "label": label}
        updated = [p for p in load_custom_voice_presets() if p["id"] != preset_id]
        updated.append(new_entry)
        save_custom_voice_presets(updated)
        refresh_voice_presets(cfg)
    await broker.broadcast("voice_changed", {"current": tts.current_preset_id, "presets": cfg.voice_presets})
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
    await broker.broadcast("voice_changed", {"current": tts.current_preset_id, "presets": cfg.voice_presets})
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
    _require_phone_auth(request, authorization)
    return {
        "ok": True,
        "voice": tts.current_preset_id,
        "route": router.snapshot(),
        "talk_enabled": cfg.allow_phone_talk,
    }


@phone_app.post("/api/heartbeat")
async def phone_heartbeat(request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth(request, authorization)
    router.on_heartbeat("phone")
    return {"ok": True, **router.snapshot()}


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
    return {"current": tts.current_preset_id, "presets": cfg.voice_presets}


@phone_app.post("/api/voice")
async def phone_set_voice(req: VoiceRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth(request, authorization)
    try:
        preset = tts.set_preset(req.preset)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await broker.broadcast("voice_changed", {"current": preset, "presets": cfg.voice_presets})
    return {"ok": True, "current": preset}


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


@phone_app.get("/api/channels")
async def phone_channels(request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth_or_cookie(request, authorization)
    return {"default": cfg.default_channel, "channels": cfg.channels}


@phone_app.post("/api/talk")
async def phone_talk(req: TalkRequest, request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth(request, authorization)
    if not cfg.allow_phone_talk:
        raise HTTPException(status_code=403, detail="Phone talk is disabled in config")
    return await _handle_talk(req)


@phone_app.post("/api/stop")
async def phone_stop(request: Request, authorization: str | None = Header(default=None)):
    _require_phone_auth(request, authorization)
    if not cfg.allow_phone_talk:
        raise HTTPException(status_code=403, detail="Phone talk is disabled in config")
    await broker.stop_all()
    return {"ok": True}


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
    if broker.worker_task:
        broker.worker_task.cancel()
    if broker.housekeep_task:
        broker.housekeep_task.cancel()
    try:
        await muse.stop_all()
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