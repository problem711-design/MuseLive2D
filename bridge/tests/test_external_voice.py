import base64
import io
import sys
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import normalize_engine_fields


def make_wav_b64(seconds=0.5, rate=24000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * int(rate * seconds))
    return base64.b64encode(buf.getvalue()).decode("ascii")


class ExternalPresetTest(unittest.TestCase):
    def test_external_engine_kept_without_speaker_fields(self):
        entry = {"id": "irodori-female", "label": "女性", "engine": "external",
                 "speaker_id": 3, "credit": "x"}
        normalize_engine_fields(entry)
        self.assertEqual(entry, {"id": "irodori-female", "label": "女性",
                                 "engine": "external"})

    def test_unknown_engine_dropped(self):
        entry = {"id": "a", "label": "A", "engine": "bogus"}
        normalize_engine_fields(entry)
        self.assertNotIn("engine", entry)


class DecodeWavTest(unittest.TestCase):
    def test_short_external_chunk_accepted_with_wider_bounds(self):
        import main
        raw, duration = main._decode_and_validate_wav(
            make_wav_b64(0.5), min_seconds=0.1, max_seconds=60.0)
        self.assertGreater(len(raw), 0)
        self.assertAlmostEqual(duration, 0.5, places=2)

    def test_short_chunk_rejected_with_default_bounds(self):
        import main
        from fastapi import HTTPException
        with self.assertRaises(HTTPException):
            main._decode_and_validate_wav(make_wav_b64(0.5))


if __name__ == "__main__":
    unittest.main()
