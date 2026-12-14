import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jiritsu import (
    DEFAULT_INTERVAL_MIN,
    HOURLY_CAP,
    MAX_CONSECUTIVE_FAILURES,
    JiritsuState,
    build_prompt,
    validate_interval_min,
)

OK = dict(thinking=False, speaking=False, client_online=True, muted=False)


def enabled_state(now=0.0, interval_min=DEFAULT_INTERVAL_MIN):
    st = JiritsuState()
    st.set_interval_min(interval_min)
    st.set_enabled(True, now)
    return st


class ValidateIntervalTest(unittest.TestCase):
    def test_bounds(self):
        self.assertEqual(validate_interval_min(5), 5)
        self.assertEqual(validate_interval_min(120), 120)
        for bad in (0, 4, 121, -5, "10", 10.0, True, None):
            with self.assertRaises(ValueError):
                validate_interval_min(bad)


class EvaluateTest(unittest.TestCase):
    def test_default_off_never_fires(self):
        st = JiritsuState()
        self.assertFalse(st.enabled)
        fire, reason = st.evaluate(10_000.0, **OK)
        self.assertFalse(fire)
        self.assertEqual(reason, "disabled")

    def test_no_immediate_fire_on_enable(self):
        st = enabled_state(now=100.0)
        fire, reason = st.evaluate(100.0, **OK)
        self.assertFalse(fire)
        self.assertEqual(reason, "waiting_interval")
        fire, _ = st.evaluate(100.0 + DEFAULT_INTERVAL_MIN * 60, **OK)
        self.assertTrue(fire)

    def test_user_activity_resets_silence_timer(self):
        st = enabled_state(now=0.0)
        st.note_user_activity(9 * 60.0)
        fire, reason = st.evaluate(10 * 60.0, **OK)
        self.assertFalse(fire)
        self.assertEqual(reason, "waiting_interval")
        fire, _ = st.evaluate(19 * 60.0, **OK)
        self.assertTrue(fire)

    def test_blocking_conditions(self):
        st = enabled_state(now=0.0)
        due = DEFAULT_INTERVAL_MIN * 60.0
        cases = [
            (dict(OK, thinking=True), "thinking"),
            (dict(OK, speaking=True), "speaking"),
            (dict(OK, client_online=False), "no_client"),
            (dict(OK, muted=True), "muted"),
        ]
        for kwargs, reason in cases:
            fire, got = st.evaluate(due, **kwargs)
            self.assertFalse(fire, reason)
            self.assertEqual(got, reason)
        st.in_flight = True
        fire, got = st.evaluate(due, **OK)
        self.assertFalse(fire)
        self.assertEqual(got, "in_flight")

    def test_unavailable_defers_instead_of_firing_on_reconnect(self):
        st = enabled_state(now=0.0)
        # クライアント無しのまま長時間経過しても、再接続直後は発火しない
        st.note_unavailable(3600.0)
        fire, reason = st.evaluate(3601.0, **OK)
        self.assertFalse(fire)
        self.assertEqual(reason, "waiting_interval")
        fire, _ = st.evaluate(3600.0 + DEFAULT_INTERVAL_MIN * 60, **OK)
        self.assertTrue(fire)

    def test_hourly_cap(self):
        st = enabled_state(now=0.0, interval_min=5)
        now = 0.0
        for _ in range(HOURLY_CAP):
            now += 5 * 60.0
            fire, _ = st.evaluate(now, **OK)
            self.assertTrue(fire)
            st.record_fire(now)
            st.record_success()
        # 7回目は間隔を満たしても上限で止まる
        now += 5 * 60.0
        fire, reason = st.evaluate(now, **OK)
        self.assertFalse(fire)
        self.assertEqual(reason, "hourly_cap")
        # 最古の発火が1時間窓から出れば再び発火できる
        later = 5 * 60.0 + 3600.0
        fire, _ = st.evaluate(later, **OK)
        self.assertTrue(fire)

    def test_fire_resets_baseline(self):
        st = enabled_state(now=0.0)
        due = DEFAULT_INTERVAL_MIN * 60.0
        st.record_fire(due)
        fire, reason = st.evaluate(due + 60.0, **OK)
        self.assertFalse(fire)
        self.assertEqual(reason, "waiting_interval")


class FailureTest(unittest.TestCase):
    def test_consecutive_failures_auto_disable(self):
        st = enabled_state(now=0.0)
        for _ in range(MAX_CONSECUTIVE_FAILURES - 1):
            self.assertFalse(st.record_failure())
            self.assertTrue(st.enabled)
        self.assertTrue(st.record_failure())
        self.assertFalse(st.enabled)

    def test_success_resets_failure_count(self):
        st = enabled_state(now=0.0)
        st.record_failure()
        st.record_failure()
        st.record_success()
        self.assertEqual(st.consecutive_failures, 0)
        self.assertFalse(st.record_failure())
        self.assertTrue(st.enabled)

    def test_reenable_resets_failures_and_baseline(self):
        st = enabled_state(now=0.0)
        for _ in range(MAX_CONSECUTIVE_FAILURES):
            st.record_failure()
        self.assertFalse(st.enabled)
        st.set_enabled(True, 5000.0)
        self.assertEqual(st.consecutive_failures, 0)
        fire, reason = st.evaluate(5000.0, **OK)
        self.assertFalse(fire)
        self.assertEqual(reason, "waiting_interval")


class SnapshotAndPromptTest(unittest.TestCase):
    def test_snapshot(self):
        st = JiritsuState()
        snap = st.snapshot(0.0)
        self.assertFalse(snap["enabled"])
        self.assertEqual(snap["interval_min"], DEFAULT_INTERVAL_MIN)
        self.assertIsNone(snap["next_due_in_sec"])
        st.set_enabled(True, 0.0)
        snap = st.snapshot(60.0)
        self.assertEqual(snap["next_due_in_sec"], DEFAULT_INTERVAL_MIN * 60 - 60)
        self.assertEqual(snap["hourly_cap"], HOURLY_CAP)

    def test_snapshot_next_due_hidden_while_blocked(self):
        # 思考中・ミュート中など解除時刻が読めない抑制中は
        # カウントダウンを出さず、理由だけ返す
        st = enabled_state(now=0.0)
        due = DEFAULT_INTERVAL_MIN * 60.0
        cases = [
            (dict(OK, thinking=True), "thinking"),
            (dict(OK, speaking=True), "speaking"),
            (dict(OK, muted=True), "muted"),
            (dict(OK, client_online=False), "no_client"),
        ]
        for kwargs, reason in cases:
            snap = st.snapshot(due + 60.0, **kwargs)
            self.assertIsNone(snap["next_due_in_sec"], reason)
            self.assertEqual(snap["next_due_blocked_reason"], reason)
        st.in_flight = True
        snap = st.snapshot(due + 60.0, **OK)
        self.assertIsNone(snap["next_due_in_sec"])
        self.assertEqual(snap["next_due_blocked_reason"], "in_flight")

    def test_snapshot_next_due_zero_when_ready_to_fire(self):
        st = enabled_state(now=0.0)
        snap = st.snapshot(DEFAULT_INTERVAL_MIN * 60.0, **OK)
        self.assertEqual(snap["next_due_in_sec"], 0)
        self.assertIsNone(snap["next_due_blocked_reason"])

    def test_snapshot_next_due_at_hourly_cap_is_cap_release(self):
        st = enabled_state(now=0.0, interval_min=5)
        now = 0.0
        for _ in range(HOURLY_CAP):
            now += 5 * 60.0
            st.record_fire(now)
            st.record_success()
        # 最古の発火（300秒時点）が1時間窓から出るのは 3900秒時点。
        # 沈黙間隔（baseline=1800 + 300 = 2100秒）より遅い方を返す。
        snap = st.snapshot(now, **OK)
        self.assertEqual(snap["next_due_blocked_reason"], "hourly_cap")
        self.assertEqual(snap["next_due_in_sec"], 3900 - int(now))

    def test_prompt_mentions_jiritsu_and_no_reply_needed(self):
        prompt = build_prompt(datetime(2026, 12, 14, 21, 5), silence_min=12.4)
        self.assertIn("自立モードの定期発話", prompt)
        self.assertIn("2026-12-14 21:05", prompt)
        self.assertIn("約12分", prompt)
        self.assertIn("返答不要", prompt)
        self.assertIn("1〜2文", prompt)


if __name__ == "__main__":
    unittest.main()
