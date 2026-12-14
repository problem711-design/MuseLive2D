from __future__ import annotations

import asyncio
import io
import os
import re
import socket
import subprocess
import time
import wave
from pathlib import Path
from typing import IO

import httpx

from config import LOG_DIR, PROJECT_DIR, VOICES_DIR, BridgeConfig, resolve_tts_dir

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _kill_pid_tree(pid: int) -> None:
    if pid <= 0 or pid == os.getpid():
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
            check=False,
        )
    else:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass


def _find_listening_pids(ports: tuple[int, ...]) -> set[int]:
    pids: set[int] = set()
    if os.name != "nt":
        return pids
    target_suffixes = tuple(f":{p}" for p in ports)
    try:
        res = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=CREATE_NO_WINDOW,
            check=False,
        )
        for line in res.stdout.splitlines():
            parts = line.split()
            if len(parts) < 5:
                continue
            local_addr = parts[1]
            state = parts[3].upper()
            if state != "LISTENING":
                continue
            if any(local_addr.endswith(sfx) for sfx in target_suffixes):
                try:
                    pid = int(parts[4])
                    if pid > 0 and pid != os.getpid():
                        pids.add(pid)
                except ValueError:
                    pass
    except Exception:
        pass
    return pids


def _wav_duration_sec(wav_bytes: bytes) -> float | None:
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            rate = wf.getframerate()
            if rate <= 0:
                return None
            return wf.getnframes() / float(rate)
    except Exception:
        return None


_SAFE_VOICE_ID_RE = re.compile(r"^[a-z0-9-]{1,32}$")
# MioTTS-Inference: JSON参照はpresetのみ。登録声は /v1/tts/file へ
# reference_audio をmultipartアップロードする（公式README仕様）。


def get_custom_voice_path(preset_id: str) -> Path | None:
    if not _SAFE_VOICE_ID_RE.fullmatch(preset_id):
        return None
    candidate = (VOICES_DIR / f"{preset_id}.wav").resolve()
    if candidate.parent != VOICES_DIR.resolve() or not candidate.is_file():
        return None
    return candidate


def build_tts_reference(preset_id: str) -> dict[str, str]:
    return {"type": "preset", "preset_id": preset_id}


class MioTTSEngine:
    def __init__(self, cfg: BridgeConfig) -> None:
        self.cfg = cfg
        self.current_preset_id: str = cfg.default_voice_preset
        self._lock = asyncio.Lock()
        self._llama_proc: subprocess.Popen[bytes] | None = None
        self._miotts_proc: subprocess.Popen[bytes] | None = None
        self._voicevox_proc: subprocess.Popen[bytes] | None = None
        self._voicevox_log_fh: IO[bytes] | None = None
        self._llama_log_fh: IO[bytes] | None = None
        self._miotts_log_fh: IO[bytes] | None = None
        self._closed = False
        self.last_used_at: float = time.monotonic()
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=5.0))

    def valid_preset_ids(self) -> set[str]:
        return {p["id"] for p in self.cfg.voice_presets}

    def set_preset(self, preset_id: str) -> str:
        if preset_id not in self.valid_preset_ids():
            raise ValueError(f"未登録のボイスプリセットです: {preset_id}")
        self.current_preset_id = preset_id
        return self.current_preset_id

    async def close(self) -> None:
        self._closed = True
        await self._client.aclose()
        await self.force_kill_all()

    async def _unload_locked(self) -> None:
        """self._lock保持中専用の終了処理（再取得によるデッドロック回避）。

        冪等: 全プロセス/ログfhがNoneの状態で呼ばれても無害（何もしない）。
        """
        for proc in (self._miotts_proc, self._llama_proc, self._voicevox_proc):
            if proc is not None and proc.poll() is None:
                _kill_pid_tree(proc.pid)
        self._miotts_proc = None
        self._llama_proc = None
        self._voicevox_proc = None
        for fh in (self._miotts_log_fh, self._llama_log_fh, self._voicevox_log_fh):
            if fh is not None:
                try:
                    fh.close()
                except Exception:
                    pass
        self._miotts_log_fh = None
        self._llama_log_fh = None
        self._voicevox_log_fh = None

    async def unload(self) -> None:
        # ensure_ready()/_synthesize_voicevox()の子プロセス起動と排他し、
        # 起動途中のプロセスを取りこぼして孤児化させない。
        async with self._lock:
            await self._unload_locked()

    async def force_kill_all(self) -> None:
        self._closed = True
        # 自分が起動したプロセスだけを止める。ポート占有プロセスの
        # 無差別killは無関係なアプリを巻き込むため行わない。
        # ロック保持中に呼ばれる経路は無いため取得して排他する
        # （内部処理は_unload_locked経由で再取得しない）。
        # 冪等: 既に全プロセス/ログfhがNoneなら即returnする。
        async with self._lock:
            if (
                self._miotts_proc is None
                and self._llama_proc is None
                and self._voicevox_proc is None
                and self._miotts_log_fh is None
                and self._llama_log_fh is None
                and self._voicevox_log_fh is None
            ):
                return
            await self._unload_locked()

    async def check_idle_unload(self) -> None:
        if self.cfg.tts_idle_unload_sec <= 0:
            return
        if self._llama_proc is None and self._miotts_proc is None and self._voicevox_proc is None:
            return
        if time.monotonic() - self.last_used_at >= self.cfg.tts_idle_unload_sec:
            await self.unload()

    async def ensure_ready(self) -> None:
        if self._closed:
            raise RuntimeError("TTSエンジンは終了処理中です")
        async with self._lock:
            if self._closed:
                raise RuntimeError("TTSエンジンは終了処理中です")
            self.last_used_at = time.monotonic()
            LOG_DIR.mkdir(parents=True, exist_ok=True)

            if not _port_open(self.cfg.llama_port):
                if not self.cfg.auto_start_tts:
                    raise RuntimeError(f"llama-server (port {self.cfg.llama_port}) が起動していません")
                if self._llama_log_fh is not None:
                    self._llama_log_fh.close()
                self._llama_log_fh = (LOG_DIR / "llama-server.log").open("ab")
                self._llama_proc = subprocess.Popen(
                    [
                        "llama-server",
                        "-hf",
                        "Aratako/MioTTS-GGUF",
                        "-hff",
                        "MioTTS-0.1B-Q8_0.gguf",
                        "-c",
                        "2048",
                        "--cont-batching",
                        "--batch_size",
                        "8",
                        "--port",
                        str(self.cfg.llama_port),
                        "--n-gpu-layers",
                        "0",
                        "--device",
                        "none",
                        "--threads",
                        str(self.cfg.tts_threads),
                    ],
                    stdout=self._llama_log_fh,
                    stderr=subprocess.STDOUT,
                    creationflags=CREATE_NO_WINDOW,
                )
                try:
                    await self._wait_http(f"http://127.0.0.1:{self.cfg.llama_port}/health", timeout_sec=60)
                except BaseException:
                    # 起動失敗した自前プロセスを孤児化させない
                    if self._llama_proc is not None and self._llama_proc.poll() is None:
                        _kill_pid_tree(self._llama_proc.pid)
                    self._llama_proc = None
                    raise

            if not _port_open(self.cfg.miotts_port):
                if not self.cfg.auto_start_tts:
                    raise RuntimeError(f"MioTTS-Inference (port {self.cfg.miotts_port}) が起動していません")
                tts_dir = resolve_tts_dir(self.cfg)
                if not tts_dir.exists():
                    raise RuntimeError(f"MioTTS-Inference フォルダが見つかりません: {tts_dir}")
                if self._miotts_log_fh is not None:
                    self._miotts_log_fh.close()
                self._miotts_log_fh = (LOG_DIR / "miotts-server.log").open("ab")
                self._miotts_proc = subprocess.Popen(
                    [
                        "uv",
                        "run",
                        "python",
                        "run_server.py",
                        "--llm-base-url",
                        f"http://127.0.0.1:{self.cfg.llama_port}/v1",
                        "--device",
                        "cpu",
                        "--port",
                        str(self.cfg.miotts_port),
                    ],
                    cwd=str(tts_dir),
                    stdout=self._miotts_log_fh,
                    stderr=subprocess.STDOUT,
                    creationflags=CREATE_NO_WINDOW,
                )
                try:
                    await self._wait_http(f"http://127.0.0.1:{self.cfg.miotts_port}/docs", timeout_sec=90)
                except BaseException:
                    # 起動失敗した自前プロセスを孤児化させない。
                    # 前段で今回起動したllamaも併せて落とし、再試行時に
                    # ポートを開けたまま中途半端な状態を残さない。
                    if self._miotts_proc is not None and self._miotts_proc.poll() is None:
                        _kill_pid_tree(self._miotts_proc.pid)
                    if self._llama_proc is not None and self._llama_proc.poll() is None:
                        _kill_pid_tree(self._llama_proc.pid)
                    self._miotts_proc = None
                    self._llama_proc = None
                    raise

    async def _wait_http(self, url: str, timeout_sec: int) -> None:
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            try:
                r = await self._client.get(url)
                if r.status_code < 500:
                    return
            except Exception:
                pass
            await asyncio.sleep(0.5)
        raise RuntimeError(f"TTSサーバの起動待ちがタイムアウトしました: {url}")

    def _current_preset(self, preset_id: str | None = None) -> dict:
        wanted = preset_id or self.current_preset_id
        for p in self.cfg.voice_presets:
            if p.get("id") == wanted:
                return p
        if preset_id:  # 未知idは選択中へフォールバック（参照音声と揃える）
            return self._current_preset()
        return {}

    async def _ensure_voicevox(self) -> None:
        """VOICEVOXエンジンを用意する。生きていれば採用、無ければ相対パスで起こす。

        自分で起こした子だけ unload/close で落とす（採用した既存エンジンは触らない）。
        """
        if _port_open(self.cfg.voicevox_port):
            return
        exe = PROJECT_DIR / "VOICEVOX" / "vv-engine" / "run.exe"
        if not exe.is_file():
            raise RuntimeError(
                "VOICEVOXエンジンが見つかりません"
                f"（実働フォルダ直下 VOICEVOX\\vv-engine\\run.exe を確認）: {exe}"
            )
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        if self._voicevox_log_fh is not None:
            try:
                self._voicevox_log_fh.close()
            except Exception:
                pass
        self._voicevox_log_fh = (LOG_DIR / "voicevox-engine.log").open("ab")
        self._voicevox_proc = subprocess.Popen(
            [str(exe), "--host", "127.0.0.1", "--port", str(self.cfg.voicevox_port)],
            cwd=str(exe.parent),
            stdout=self._voicevox_log_fh,
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
        )
        try:
            await self._wait_http(
                f"http://127.0.0.1:{self.cfg.voicevox_port}/version", timeout_sec=90
            )
        except BaseException:
            # 起動失敗した自前プロセスを孤児化させない
            if self._voicevox_proc is not None and self._voicevox_proc.poll() is None:
                _kill_pid_tree(self._voicevox_proc.pid)
            self._voicevox_proc = None
            raise

    async def _synthesize_voicevox(self, text: str, out_path: Path, speaker_id: int) -> None:
        self.last_used_at = time.monotonic()
        async with self._lock:
            await self._ensure_voicevox()
        self.last_used_at = time.monotonic()
        base = f"http://127.0.0.1:{self.cfg.voicevox_port}"
        r = await self._client.post(
            f"{base}/audio_query", params={"text": text, "speaker": speaker_id}
        )
        r.raise_for_status()
        query = r.json()
        # 速度は再生側 playback_speed で調整済みのため二重に速めない
        query["speedScale"] = 1.0
        r = await self._client.post(
            f"{base}/synthesis", params={"speaker": speaker_id}, json=query
        )
        r.raise_for_status()
        if _wav_duration_sec(r.content) is None:
            raise RuntimeError("VOICEVOXから不正なWAV応答を受信しました")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(r.content)
        self.last_used_at = time.monotonic()

    @staticmethod
    def _is_connection_error(exc: BaseException) -> bool:
        if isinstance(exc, ConnectionError):
            return True
        return type(exc).__name__ in {
            "ConnectError",
            "RemoteProtocolError",
            "ConnectTimeout",
            "ReadError",
            "WriteError",
            "NetworkError",
            "TransportError",
            "TimeoutException",
        }

    async def synthesize_to_wav(self, text: str, out_path: Path, preset_id: str | None = None) -> None:
        preset = self._current_preset(preset_id)
        if preset.get("engine") == "voicevox":
            try:
                await self._synthesize_voicevox(
                    text, out_path, int(preset.get("speaker_id", 3))
                )
                return
            except Exception as e:
                if self._is_connection_error(e):
                    try:
                        await self._ensure_voicevox()
                        await self._synthesize_voicevox(
                            text, out_path, int(preset.get("speaker_id", 3))
                        )
                        return
                    except Exception as retry_e:
                        e = retry_e
                if not self.cfg.voicevox_fallback_to_miotts:
                    raise e
                print(f"[voicevox] 合成失敗のためMioTTSへフォールバック: {e}", flush=True)
        await self.ensure_ready()
        self.last_used_at = time.monotonic()

        # 日本語25Hzトークン想定: 暴走防止のため文字長ベースでmax_tokensを制限
        dynamic_max_tokens = min(650, max(96, len(text) * 14 + 48))
        soft_max_sec = max(3.8, len(text) * 0.45 + 1.8)
        hard_max_sec = max(5.2, len(text) * 0.65 + 2.5)
        min_sec = 0.2 if len(text) >= 2 else 0.08

        attempts = (
            {"temperature": 0.75, "top_p": 0.95, "repetition_penalty": 1.15},
            {"temperature": 0.65, "top_p": 0.92, "repetition_penalty": 1.22},
        )

        best_bytes: bytes | None = None
        last_err: Exception | None = None

        for idx, llm_cfg in enumerate(attempts):
            payload = {
                "text": text,
                "reference": build_tts_reference(preset_id or self.current_preset_id),
                "llm": {
                    "temperature": llm_cfg["temperature"],
                    "top_p": llm_cfg["top_p"],
                    "max_tokens": dynamic_max_tokens,
                    "repetition_penalty": llm_cfg["repetition_penalty"],
                },
                "output": {"format": "wav"},
            }
            try:
                custom_wav = get_custom_voice_path(preset_id or self.current_preset_id)
                if custom_wav is not None:
                    r = await self._client.post(
                        f"http://127.0.0.1:{self.cfg.miotts_port}/v1/tts/file",
                        data={
                            "text": text,
                            "temperature": str(llm_cfg["temperature"]),
                            "top_p": str(llm_cfg["top_p"]),
                            "max_tokens": str(dynamic_max_tokens),
                            "repetition_penalty": str(llm_cfg["repetition_penalty"]),
                            "output_format": "wav",
                        },
                        files={"reference_audio": (custom_wav.name, await asyncio.to_thread(custom_wav.read_bytes), "audio/wav")},
                    )
                else:
                    r = await self._client.post(
                        f"http://127.0.0.1:{self.cfg.miotts_port}/v1/tts",
                        json=payload,
                    )
                r.raise_for_status()
                wav_bytes = r.content
                dur = _wav_duration_sec(wav_bytes)
                if dur is None:
                    raise RuntimeError("不正なWAV応答を受信しました")
                if dur < min_sec or dur > soft_max_sec:
                    best_bytes = wav_bytes if dur <= hard_max_sec else best_bytes
                    if idx < len(attempts) - 1:
                        continue
                    if dur > hard_max_sec:
                        raise RuntimeError(
                            f"音声長が異常({dur:.1f}s > {hard_max_sec:.1f}s)のため破棄しました"
                        )
                best_bytes = wav_bytes
                break
            except Exception as e:
                last_err = e
                if idx < len(attempts) - 1:
                    if self._is_connection_error(e):
                        try:
                            await self.ensure_ready()
                        except Exception:
                            pass
                    else:
                        await asyncio.sleep(0.15)

        if best_bytes is None:
            raise last_err or RuntimeError("TTS生成に失敗しました")

        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(best_bytes)
        self.last_used_at = time.monotonic()