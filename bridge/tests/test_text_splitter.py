import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from text_splitter import PRESET_MOTION_IDS, build_utterances, parse_tags


class PresetMotionTagTest(unittest.TestCase):
    def test_all_preset_ids_parse_as_motion(self):
        for preset_id in PRESET_MOTION_IDS:
            tags, cleaned = parse_tags(f"[{preset_id}]本文だぜ")
            self.assertEqual(tags["motion"], preset_id)
            self.assertEqual(cleaned, "本文だぜ")

    def test_motion_equals_form(self):
        tags, _ = parse_tags("[motion=stretch]伸びするぜ")
        self.assertEqual(tags["motion"], "stretch")

    def test_old_motion_tags_unchanged(self):
        for raw, expected in (("[nod]うん", "Nod"), ("[motion=shake]やだ", "Shake")):
            tags, _ = parse_tags(raw)
            self.assertEqual(tags["motion"], expected)

    def test_old_hand_tag_unchanged(self):
        tags, _ = parse_tags("[point]あれだぜ")
        self.assertIsNone(tags["motion"])
        self.assertEqual(tags["handR"], "point")

    def test_combined_expression_and_preset(self):
        tags, _ = parse_tags("[smile wave]やあ")
        self.assertEqual(tags["expression"], "smile")
        self.assertEqual(tags["motion"], "wave")

    def test_build_utterances_carries_preset_motion(self):
        _, chunks = build_utterances("[stretch]伸びするぜ。次いくぞ。")
        self.assertEqual(chunks[0].motion, "stretch")

    def test_default_motion_normalized(self):
        _, chunks = build_utterances("本文だぜ。", default_motion="nod")
        self.assertEqual(chunks[0].motion, "Nod")
        _, chunks = build_utterances("本文だぜ。", default_motion="stretch")
        self.assertEqual(chunks[0].motion, "stretch")

    def test_tag_motion_wins_over_default(self):
        _, chunks = build_utterances("[salute]了解。", default_motion="nod")
        self.assertEqual(chunks[0].motion, "salute")


if __name__ == "__main__":
    unittest.main()
