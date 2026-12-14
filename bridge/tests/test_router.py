import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from router import AudioRouter


class PhoneStateFreshnessTest(unittest.TestCase):
    def setUp(self):
        # timeout 35秒 → 申告鮮度はその2倍の70秒
        self.router = AudioRouter(heartbeat_timeout_sec=35)

    def test_fresh_report_is_returned(self):
        self.router.on_heartbeat("phone", muted=True, playing=True, now=100.0)
        snap = self.router.snapshot(now=110.0)
        self.assertTrue(snap["phone_muted"])
        self.assertTrue(snap["phone_playing"])

    def test_stale_report_returns_to_unknown(self):
        self.router.on_heartbeat("phone", muted=True, playing=True, now=100.0)
        snap = self.router.snapshot(now=100.0 + 71.0)
        self.assertFalse(snap["phone_muted"])
        self.assertFalse(snap["phone_playing"])

    def test_heartbeat_without_state_does_not_refresh_report(self):
        # 状態を送らない旧アプリのheartbeatが続いても、古い申告は切れる
        self.router.on_heartbeat("phone", muted=True, playing=False, now=100.0)
        self.router.on_heartbeat("phone", now=160.0)
        snap = self.router.snapshot(now=175.0)
        self.assertFalse(snap["phone_muted"])

    def test_fields_expire_independently(self):
        self.router.on_heartbeat("phone", muted=True, playing=True, now=100.0)
        # mutedだけ再申告されれば muted の鮮度だけ延びる
        self.router.on_heartbeat("phone", muted=True, now=160.0)
        snap = self.router.snapshot(now=175.0)
        self.assertTrue(snap["phone_muted"])
        self.assertFalse(snap["phone_playing"])

    def test_never_reported_is_unknown(self):
        snap = self.router.snapshot(now=100.0)
        self.assertFalse(snap["phone_muted"])
        self.assertFalse(snap["phone_playing"])


if __name__ == "__main__":
    unittest.main()
