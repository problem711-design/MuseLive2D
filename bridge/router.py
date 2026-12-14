from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Literal

RouteMode = Literal["auto", "pc", "phone", "mute"]
AudioTarget = Literal["pc", "phone", "none"]


@dataclass
class ClientPresence:
    sse_count: int = 0
    last_heartbeat_at: float = 0.0
    # クライアント自己申告の状態（スマホのheartbeatで更新）。
    # 自立モードの「ミュート中・再生中は発火しない」判定に使う。
    # 申告には時刻を持たせ、鮮度が切れたら不明（False）扱いに戻す。
    # 旧アプリ（状態を送らない）や申告停止後に古い値が永久に残らないため。
    muted: bool = False
    muted_reported_at: float = 0.0
    playing: bool = False
    playing_reported_at: float = 0.0
    # スマホはFunnel経由でSSE切断が伝わらないことがあるため、
    # SSE接続中でもheartbeatの鮮度を必須にする。PCはheartbeatを
    # 送らないのでSSE接続のみで判定する。
    require_heartbeat: bool = False

    def is_online(self, now: float, timeout_sec: int) -> bool:
        if self.require_heartbeat:
            if self.sse_count <= 0 or self.last_heartbeat_at <= 0:
                return False
            return (now - self.last_heartbeat_at) <= timeout_sec
        if self.sse_count > 0:
            return True
        if self.last_heartbeat_at <= 0:
            return False
        return (now - self.last_heartbeat_at) <= timeout_sec

    def reported_muted(self, now: float, ttl_sec: float) -> bool:
        """鮮度内の申告だけを返す。古ければ不明扱い（False）。"""
        if self.muted_reported_at <= 0 or (now - self.muted_reported_at) > ttl_sec:
            return False
        return self.muted

    def reported_playing(self, now: float, ttl_sec: float) -> bool:
        """鮮度内の申告だけを返す。古ければ不明扱い（False）。"""
        if self.playing_reported_at <= 0 or (now - self.playing_reported_at) > ttl_sec:
            return False
        return self.playing


class AudioRouter:
    def __init__(self, heartbeat_timeout_sec: int = 25) -> None:
        self.timeout_sec = heartbeat_timeout_sec
        # 自己申告（muted/playing）の鮮度。スマホのheartbeat間隔は15秒で、
        # timeout（既定35秒）の2倍＝既定70秒（4〜5回分）更新が無ければ
        # 不明扱いに戻す。
        self.state_ttl_sec = heartbeat_timeout_sec * 2
        self.override_mode: RouteMode = "auto"
        self.clients: dict[str, ClientPresence] = {
            "pc": ClientPresence(),
            "phone": ClientPresence(require_heartbeat=True),
        }

    def on_sse_connect(self, client: str) -> None:
        if client in self.clients:
            self.clients[client].sse_count += 1
            self.clients[client].last_heartbeat_at = time.monotonic()

    def on_sse_disconnect(self, client: str) -> None:
        if client in self.clients:
            presence = self.clients[client]
            presence.sse_count = max(0, presence.sse_count - 1)
            # heartbeat時刻はリセットしない。require_heartbeatのクライアントは
            # sse_count==0で即オフラインになり、遅れて届いた古い接続の切断通知で
            # 新しい接続までオフライン化する事故を避ける。

    def on_heartbeat(
        self,
        client: str,
        muted: bool | None = None,
        playing: bool | None = None,
        now: float | None = None,
    ) -> None:
        if client in self.clients:
            presence = self.clients[client]
            at = time.monotonic() if now is None else now
            presence.last_heartbeat_at = at
            # 状態を送らないheartbeatでは申告時刻を更新しない。
            # 旧クライアントに切り替われば鮮度切れで不明扱いに戻る。
            if muted is not None:
                presence.muted = muted
                presence.muted_reported_at = at
            if playing is not None:
                presence.playing = playing
                presence.playing_reported_at = at

    def resolve_target(self, now: float | None = None) -> AudioTarget:
        if self.override_mode == "mute":
            return "none"
        if self.override_mode == "pc":
            return "pc"
        if self.override_mode == "phone":
            return "phone"

        at = time.monotonic() if now is None else now
        phone_on = self.clients["phone"].is_online(at, self.timeout_sec)
        pc_on = self.clients["pc"].is_online(at, self.timeout_sec)
        if phone_on:
            return "phone"
        if pc_on:
            return "pc"
        return "none"

    def snapshot(self, now: float | None = None) -> dict[str, object]:
        at = time.monotonic() if now is None else now
        phone = self.clients["phone"]
        return {
            "override": self.override_mode,
            "target": self.resolve_target(at),
            "pc_online": self.clients["pc"].is_online(at, self.timeout_sec),
            "phone_online": phone.is_online(at, self.timeout_sec),
            "phone_muted": phone.reported_muted(at, self.state_ttl_sec),
            "phone_playing": phone.reported_playing(at, self.state_ttl_sec),
        }
