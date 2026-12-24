from __future__ import annotations

import asyncio
import subprocess
from dataclasses import dataclass

from config import BridgeConfig, ChannelConfig

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


@dataclass
class MuseReply:
    ok: bool
    timed_out: bool
    text: str
    error: str | None = None


class MuseClient:
    def __init__(self, cfg: BridgeConfig) -> None:
        self.cfg = cfg
        self._channel_locks: dict[str, asyncio.Lock] = {}
        self._keepalive_proc: asyncio.subprocess.Process | None = None
        self._active_procs: set[asyncio.subprocess.Process] = set()

    def get_channel(self, channel_id: str | None) -> ChannelConfig:
        target_id = channel_id or self.cfg.default_channel
        for ch in self.cfg.channels:
            if ch["id"] == target_id:
                return ChannelConfig(**ch)
        first = self.cfg.channels[0]
        return ChannelConfig(**first)

    def _lock_for(self, session_uuid: str) -> asyncio.Lock:
        if session_uuid not in self._channel_locks:
            self._channel_locks[session_uuid] = asyncio.Lock()
        return self._channel_locks[session_uuid]

    async def start_keepalive(self) -> None:
        if self._keepalive_proc and self._keepalive_proc.returncode is None:
            return
        self._keepalive_proc = await asyncio.create_subprocess_exec(
            "wsl.exe",
            "-d",
            self.cfg.wsl_distro,
            "--",
            "sleep",
            "infinity",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )

    async def stop_keepalive(self) -> None:
        if self._keepalive_proc and self._keepalive_proc.returncode is None:
            self._keepalive_proc.terminate()
            try:
                await asyncio.wait_for(self._keepalive_proc.wait(), timeout=3)
            except asyncio.TimeoutError:
                self._keepalive_proc.kill()
        self._keepalive_proc = None

    async def stop_all(self) -> None:
        for proc in list(self._active_procs):
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
        self._active_procs.clear()
        await self.stop_keepalive()

    async def send_message(
        self,
        user_text: str,
        channel_id: str | None = None,
        session_uuid: str | None = None,
        wait: bool = True,
    ) -> tuple[ChannelConfig, MuseReply]:
        if session_uuid:
            # chat_id直指定（MuseCityスペース経由）。channel表を引かず、
            # そのセッションへ直接送る。ロックは従来どおりセッション単位。
            ch = ChannelConfig(
                id=session_uuid,
                label=session_uuid,
                session_uuid=session_uuid,
                tts_mode="full",
            )
        else:
            ch = self.get_channel(channel_id)
        if len(user_text.encode("utf-8")) > 120_000:
            return ch, MuseReply(
                ok=False,
                timed_out=False,
                text="",
                error="本文が長すぎます（日本語で約4万文字まで）",
            )
        async with self._lock_for(ch.session_uuid):
            await self.start_keepalive()
            # 本文をコマンドライン引数で渡すとWindowsの約32k文字制限で
            # 長文が届かない。stdin経由で渡し、WSL側で引数化する。
            # wsl.exe経由ではbash -cの位置パラメータがずれるため、
            # wait秒とsession-idは検証済みの値を直接埋め込む。
            wait_sec = max(1, min(600, int(self.cfg.muse_wait_sec))) if wait else 0
            session_uuid = ch.session_uuid.strip()
            if not all(c in "0123456789abcdefABCDEF-" for c in session_uuid):
                return ch, MuseReply(ok=False, timed_out=False, text="", error="session_uuidの形式が不正です")
            proc = await asyncio.create_subprocess_exec(
                "wsl.exe",
                "-d",
                self.cfg.wsl_distro,
                "--",
                "bash",
                "-c",
                (
                    f'exec musegadget send-user-msg --wait {wait_sec} --session-id {session_uuid} "$(cat)"'
                    if wait else
                    f'exec musegadget send-user-msg --session-id {session_uuid} "$(cat)"'
                ),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                creationflags=CREATE_NO_WINDOW,
            )
            self._active_procs.add(proc)
            try:
                try:
                    stdout_b, stderr_b = await asyncio.wait_for(
                        proc.communicate(user_text.encode("utf-8")),
                        timeout=self.cfg.muse_wait_sec + 15,
                    )
                except asyncio.TimeoutError:
                    proc.kill()
                    return ch, MuseReply(ok=False, timed_out=True, text="", error="WSL呼び出しがタイムアウトしました")
            finally:
                self._active_procs.discard(proc)

            out = stdout_b.decode("utf-8", errors="replace").strip()
            err = stderr_b.decode("utf-8", errors="replace").strip()

            if proc.returncode == 0:
                return ch, MuseReply(ok=True, timed_out=False, text=out)
            if proc.returncode == 3:
                return ch, MuseReply(ok=False, timed_out=True, text=out, error="生成中（時間切れ）")
            return ch, MuseReply(
                ok=False,
                timed_out=False,
                text="",
                error=err or out or f"終了コード {proc.returncode}",
            )