"""自立モード（自動で喋り続ける仕組み）の発火判定。

定型文ランダム再生（削除済みの旧自律モード）ではない。ブリッジが
定期的に音声窓口チャットへプロンプトを送り、Museがその場で考えた
1〜2文を通常経路（TTS→再生）で発話させる。

ここは時刻・状態を引数で受ける純粋な判定ロジックだけを持ち、
asyncio / FastAPI には依存しない（単体テスト対象）。
設計判断の正本はリポジトリ直下の JIRITSU.md。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime

# 頻度の既定値・下限・上限（設計判断。変更は JIRITSU.md の確認項目参照）
DEFAULT_INTERVAL_MIN = 10
MIN_INTERVAL_MIN = 5
MAX_INTERVAL_MIN = 120
HOURLY_CAP = 6
MAX_CONSECUTIVE_FAILURES = 3

# 発火しない理由（evaluate の戻り値・ログ・API表示用）
REASON_DISABLED = "disabled"
REASON_IN_FLIGHT = "in_flight"
REASON_THINKING = "thinking"
REASON_SPEAKING = "speaking"
REASON_NO_CLIENT = "no_client"
REASON_MUTED = "muted"
REASON_HOURLY_CAP = "hourly_cap"
REASON_WAITING = "waiting_interval"
REASON_FIRE = "fire"


def validate_interval_min(value: object) -> int:
    """間隔（分）を検証する。不正なら ValueError。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("interval_min must be an integer (minutes)")
    if not MIN_INTERVAL_MIN <= value <= MAX_INTERVAL_MIN:
        raise ValueError(
            f"interval_min must be between {MIN_INTERVAL_MIN} and {MAX_INTERVAL_MIN}"
        )
    return value


@dataclass
class JiritsuState:
    """自立モードの状態。永続化しない（ブリッジ再起動で OFF に戻る）。

    時刻はすべて単調時計の秒（time.monotonic() 相当）を渡す前提。
    """

    enabled: bool = False
    interval_min: int = DEFAULT_INTERVAL_MIN
    # 沈黙タイマーの起点。max(最後のユーザー活動, 最後の自立発火, ONにした時刻)
    baseline_at: float = 0.0
    last_fired_at: float | None = None
    fire_times: deque[float] = field(default_factory=deque)
    consecutive_failures: int = 0
    in_flight: bool = False

    # ---- 設定変更 -------------------------------------------------
    def set_enabled(self, enabled: bool, now: float) -> None:
        if enabled and not self.enabled:
            # ONにした直後に即発火しない。沈黙タイマーはここから数える。
            self.baseline_at = now
            self.consecutive_failures = 0
        self.enabled = enabled

    def set_interval_min(self, interval_min: int) -> None:
        self.interval_min = validate_interval_min(interval_min)

    # ---- 活動の記録 -----------------------------------------------
    def note_user_activity(self, now: float) -> None:
        """ユーザー発話・入力・停止操作などで沈黙タイマーをリセットする。"""
        if now > self.baseline_at:
            self.baseline_at = now

    def note_unavailable(self, now: float) -> None:
        """聞こえるクライアントが無い／ミュート中は沈黙として数えない。

        これにより、スマホ再接続やミュート解除の直後にいきなり
        喋り出すことがなく、聞こえる状態で interval 分の沈黙が
        続いてから初めて発火する。
        """
        self.note_user_activity(now)

    def record_fire(self, now: float) -> None:
        """発火（試行）を記録する。成功・失敗によらず上限に数える。"""
        self.fire_times.append(now)
        self.last_fired_at = now
        self.baseline_at = now
        self._prune(now)

    def record_success(self) -> None:
        self.consecutive_failures = 0

    def record_failure(self) -> bool:
        """失敗を記録し、連続失敗で自動停止したら True を返す。"""
        self.consecutive_failures += 1
        if self.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            self.enabled = False
            return True
        return False

    # ---- 判定 -----------------------------------------------------
    def _prune(self, now: float) -> None:
        while self.fire_times and now - self.fire_times[0] >= 3600.0:
            self.fire_times.popleft()

    def fires_last_hour(self, now: float) -> int:
        self._prune(now)
        return len(self.fire_times)

    def evaluate(
        self,
        now: float,
        *,
        thinking: bool,
        speaking: bool,
        client_online: bool,
        muted: bool,
    ) -> tuple[bool, str]:
        """今発火してよいかと、その理由を返す。"""
        if not self.enabled:
            return False, REASON_DISABLED
        if self.in_flight:
            return False, REASON_IN_FLIGHT
        if thinking:
            return False, REASON_THINKING
        if speaking:
            return False, REASON_SPEAKING
        if muted:
            return False, REASON_MUTED
        if not client_online:
            return False, REASON_NO_CLIENT
        if self.fires_last_hour(now) >= HOURLY_CAP:
            return False, REASON_HOURLY_CAP
        if now - self.baseline_at < self.interval_min * 60.0:
            return False, REASON_WAITING
        return True, REASON_FIRE

    def snapshot(
        self,
        now: float,
        *,
        thinking: bool = False,
        speaking: bool = False,
        client_online: bool = True,
        muted: bool = False,
    ) -> dict[str, object]:
        """表示用スナップショット。

        next_due_in_sec は「今の条件が続いた場合に次に発火しうるまで」の
        目安。思考中・再生中・ミュート中・接続無しのように解除時刻が
        読めない抑制中は None にし、理由を next_due_blocked_reason に入れる
        （実態とずれたカウントダウンを表示しないため）。
        1時間上限だけは解除時刻が読めるので、その時刻までの秒数を返す。
        """
        next_due_in: int | None = None
        blocked_reason: str | None = None
        if self.enabled:
            fire, reason = self.evaluate(
                now,
                thinking=thinking,
                speaking=speaking,
                client_online=client_online,
                muted=muted,
            )
            interval_remaining = self.interval_min * 60.0 - (now - self.baseline_at)
            if fire:
                next_due_in = 0
            elif reason == REASON_WAITING:
                next_due_in = max(0, int(round(interval_remaining)))
            elif reason == REASON_HOURLY_CAP:
                # 最古の発火が1時間窓から出る時刻と、沈黙間隔の遅い方
                cap_release_in = (
                    3600.0 - (now - self.fire_times[0]) if self.fire_times else 0.0
                )
                next_due_in = max(
                    0, int(round(max(interval_remaining, cap_release_in)))
                )
                blocked_reason = reason
            else:
                blocked_reason = reason
        return {
            "enabled": self.enabled,
            "interval_min": self.interval_min,
            "min_interval_min": MIN_INTERVAL_MIN,
            "max_interval_min": MAX_INTERVAL_MIN,
            "hourly_cap": HOURLY_CAP,
            "fires_last_hour": self.fires_last_hour(now),
            "consecutive_failures": self.consecutive_failures,
            "in_flight": self.in_flight,
            "next_due_in_sec": next_due_in,
            "next_due_blocked_reason": blocked_reason,
        }


_WEEKDAYS_JA = ("月", "火", "水", "木", "金", "土", "日")


def build_prompt(now_local: datetime, silence_min: float) -> str:
    """音声窓口へ送る自立発話プロンプト。

    ユーザー発話ではないことが Muse 側にも分かる文面にする。
    作業の提案・確認・質問で終わらせることはさせない（独り言）。
    """
    stamp = now_local.strftime("%Y-%m-%d %H:%M")
    weekday = _WEEKDAYS_JA[now_local.weekday()]
    silence = max(0, int(round(silence_min)))
    return (
        "[自立モードの定期発話]\n"
        f"現在時刻は {stamp}（{weekday}）。最後の会話から約{silence}分経過している。\n"
        "これは先輩からの発話ではなく、自立モードによる定期発話の依頼。"
        "返答不要の独り言として、1〜2文で短く、その場の話題"
        "（時刻や間隔、直近の会話の流れなど）で話して。"
        "質問で終わらせないこと。作業の提案や確認はしないこと。"
        "表情・モーションのタグは通常通り使ってよい。"
    )
