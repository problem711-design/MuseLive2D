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

    def test_multiple_motion_tags_in_one_line_split_chunks(self):
        # 1行に複数モーションタグがある場合、文ごとに音声チャンクを分け、
        # 各文のモーションがその文の再生開始に合うようにする
        _, chunks = build_utterances(
            "[salute]敬礼もいきますね。[guts]ガッツポーズで締めます、どうですか。"
        )
        self.assertEqual(
            [(c.motion, c.speech_text) for c in chunks],
            [
                ("salute", "敬礼もいきますね。"),
                ("guts", "ガッツポーズで締めます、どうですか。"),
            ],
        )

    def test_motion_tag_mid_sentence_splits_at_tag(self):
        _, chunks = build_utterances(
            "[salute]敬礼もいきますね。最後は[guts]ガッツポーズで締めます。"
        )
        self.assertEqual([c.motion for c in chunks], ["salute", "guts"])
        self.assertTrue(chunks[1].speech_text.startswith("ガッツポーズ"))

    def test_trailing_tag_applies_to_previous_segment(self):
        _, chunks = build_utterances("文だぜ。[guts]")
        self.assertEqual([(c.motion, c.speech_text) for c in chunks], [("guts", "文だぜ。")])

    def test_separate_lines_keep_separate_motions(self):
        _, chunks = build_utterances(
            "[stretch]万歳ですよ、先輩。\n[salute]敬礼もいきますね。\n"
            "[guts]ガッツポーズで締めます、どうですか。"
        )
        self.assertEqual(
            [c.motion for c in chunks], ["stretch", "salute", "guts"]
        )


if __name__ == "__main__":
    unittest.main()
