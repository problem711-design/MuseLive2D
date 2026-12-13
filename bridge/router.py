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

    def is_online(self, now: float, timeout_sec: int) -> bool:
        if self.sse_count > 0:
            return True
        if self.last_heartbeat_at <= 0:
            return False
        return (now - self.last_heartbeat_at) <= timeout_sec


class AudioRouter:
    def __init__(self, heartbeat_timeout_sec: int = 25) -> None:
        self.timeout_sec = heartbeat_timeout_sec
        self.override_mode: RouteMode = "auto"
        self.clients: dict[str, ClientPresence] = {
            "pc": ClientPresence(),
            "phone": ClientPresence(),
        }

    def on_sse_connect(self, client: str) -> None:
        if client in self.clients:
            self.clients[client].sse_count += 1
            self.clients[client].last_heartbeat_at = time.monotonic()

    def on_sse_disconnect(self, client: str) -> None:
        if client in self.clients:
            presence = self.clients[client]
            presence.sse_count = max(0, presence.sse_count - 1)
            if presence.sse_count == 0:
                # 明示切断・アプリ終了時は即座にオフライン扱いへ戻す
                presence.last_heartbeat_at = 0.0

    def on_heartbeat(self, client: str) -> None:
        if client in self.clients:
            self.clients[client].last_heartbeat_at = time.monotonic()

    def resolve_target(self) -> AudioTarget:
        if self.override_mode == "mute":
            return "none"
        if self.override_mode == "pc":
            return "pc"
        if self.override_mode == "phone":
            return "phone"

        now = time.monotonic()
        phone_on = self.clients["phone"].is_online(now, self.timeout_sec)
        pc_on = self.clients["pc"].is_online(now, self.timeout_sec)
        if phone_on:
            return "phone"
        if pc_on:
            return "pc"
        return "none"

    def snapshot(self) -> dict[str, object]:
        now = time.monotonic()
        return {
            "override": self.override_mode,
            "target": self.resolve_target(),
            "pc_online": self.clients["pc"].is_online(now, self.timeout_sec),
            "phone_online": self.clients["phone"].is_online(now, self.timeout_sec),
        }