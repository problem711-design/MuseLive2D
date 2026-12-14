import asyncio
import io
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from config import BridgeConfig, normalize_engine_fields, refresh_voice_presets
from tts_engine import MioTTSEngine


def make_wav() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(b"\x00\x00" * 2400)
    return buf.getvalue()


class VoicevoxPresetTest(unittest.TestCase):
    def test_builtin_zundamon_preset(self):
        cfg = BridgeConfig()
        z = next(p for p in cfg.voice_presets if p["id"] == "zundamon")
        self.assertEqual(z["engine"], "voicevox")
        self.assertEqual(z["speaker_id"], 3)
        self.assertEqual(z["credit"], "VOICEVOX:ずんだもん")

    def test_normalize_drops_invalid(self):
        e = {"id": "x", "engine": "voicevox", "speaker_id": "bad", "credit": ""}
        normalize_engine_fields(e)
        self.assertEqual(e["speaker_id"], 3)
        self.assertEqual(e["credit"], "VOICEVOX:ずんだもん")
        e2 = {"id": "y", "engine": "other", "speaker_id": 3, "credit": "c"}
        normalize_engine_fields(e2)
        self.assertNotIn("engine", e2)


class VoicevoxSynthTest(unittest.TestCase):
    def run_synth(self, fallback=False, fail=False):
        cfg = BridgeConfig(voicevox_fallback_to_miotts=fallback)
        eng = MioTTSEngine(cfg)
        eng.current_preset_id = "zundamon"
        calls = []

        async def fake_post(url, params=None, json=None):
            calls.append((url, params, json))
            r = MagicMock()
            r.raise_for_status = MagicMock()
            if fail:
                r.raise_for_status.side_effect = RuntimeError("engine down")
            r.json = MagicMock(return_value={"speedScale": 1.5, "accent_phrases": []})
            r.content = make_wav()
            return r

        eng._client.post = fake_post
        eng._ensure_voicevox = AsyncMock()
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out.wav"
            asyncio.run(eng.synthesize_to_wav("テストなのだ", out))
            self.assertTrue(out.exists())
        return calls

    def test_audio_query_then_synthesis(self):
        calls = self.run_synth()
        self.assertIn("/audio_query", calls[0][0])
        self.assertEqual(calls[0][1], {"text": "テストなのだ", "speaker": 3})
        self.assertIn("/synthesis", calls[1][0])
        self.assertEqual(calls[1][1], {"speaker": 3})
        self.assertEqual(calls[1][2]["speedScale"], 1.0)

    def test_no_fallback_by_default(self):
        cfg = BridgeConfig()
        eng = MioTTSEngine(cfg)
        eng.current_preset_id = "zundamon"
        eng._ensure_voicevox = AsyncMock(side_effect=RuntimeError("not found"))
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(RuntimeError):
                asyncio.run(eng.synthesize_to_wav("x", Path(td) / "o.wav"))

    def test_missing_exe_message(self):
        cfg = BridgeConfig()
        eng = MioTTSEngine(cfg)
        with patch("tts_engine._port_open", return_value=False):
            with self.assertRaises(RuntimeError) as cm:
                asyncio.run(eng._ensure_voicevox())
        self.assertIn("VOICEVOX", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
