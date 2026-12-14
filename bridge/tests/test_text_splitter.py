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

class DeclaredMotionTagTest(unittest.TestCase):
    """avatar.json 宣言由来のモーションID（ハル等）の自動取り込み。"""

    HARU_IDS = ["haru-idle"] + [f"haru-m{i:02d}" for i in range(1, 27)]

    def test_declared_ids_parse_as_motion(self):
        for mid in self.HARU_IDS:
            tags, cleaned = parse_tags(f"[{mid}]本文だぜ", self.HARU_IDS)
            self.assertEqual(tags["motion"], mid)
            self.assertEqual(cleaned, "本文だぜ")

    def test_undeclared_id_still_dropped(self):
        tags, _ = parse_tags("[haru-m12]本文だぜ")
        self.assertIsNone(tags["motion"])

    def test_motion_equals_form_declared(self):
        tags, _ = parse_tags("[motion=haru-m12]本文だぜ", self.HARU_IDS)
        self.assertEqual(tags["motion"], "haru-m12")

    def test_combined_expression_and_declared(self):
        tags, _ = parse_tags("[sad:droop]しょんぼりだぜ", self.HARU_IDS)
        self.assertEqual(tags["expression"], "sad")
        self.assertEqual(tags["motion"], "Droop")

    def test_build_utterances_splits_per_sentence_with_declared(self):
        _, chunks = build_utterances(
            "[haru-m12]十二番です。[haru-m03]三番です。",
            extra_motion_ids=self.HARU_IDS,
        )
        self.assertEqual(
            [(c.motion, c.speech_text) for c in chunks],
            [("haru-m12", "十二番です。"), ("haru-m03", "三番です。")],
        )

    def test_declared_expression_ids_parse(self):
        # ずんだもんの表情ファイル直指定タグ
        _, chunks = build_utterances(
            "[zunda-exp-angry]怒りの顔です。[zunda-wave]手を振ります。",
            extra_motion_ids=["zunda-wave"],
            extra_expression_ids=["zunda-exp-angry", "zunda-exp-smile"],
        )
        self.assertEqual(chunks[0].expression, "zunda-exp-angry")
        self.assertEqual(chunks[1].motion, "zunda-wave")

    def test_undeclared_expression_id_dropped(self):
        _, chunks = build_utterances("[zunda-exp-angry]怒りの顔です。")
        self.assertIsNone(chunks[0].expression)

    def test_display_text_has_no_declared_tag(self):
        display, _ = build_utterances(
            "[haru-m12]十二番です。", extra_motion_ids=self.HARU_IDS
        )
        self.assertEqual(display, "十二番です。")

    def test_combined_expression_and_declared_motion(self):
        tags, _ = parse_tags("[sad:haru-m12]しょんぼりだぜ", self.HARU_IDS)
        self.assertEqual(tags["expression"], "sad")
        self.assertEqual(tags["motion"], "haru-m12")

    def test_default_motion_declared(self):
        _, chunks = build_utterances(
            "本文だぜ。", default_motion="haru-m12", extra_motion_ids=self.HARU_IDS
        )
        self.assertEqual(chunks[0].motion, "haru-m12")

    def test_declared_id_case_and_underscore_preserved(self):
        tags, _ = parse_tags("[haru_m01]本文だぜ", ["Haru_M01"])
        self.assertEqual(tags["motion"], "Haru_M01")

    def test_shy_expression_tag(self):
        tags, _ = parse_tags("[shy]照れるぜ", self.HARU_IDS)
        self.assertEqual(tags["expression"], "shy")

    def test_invalid_declared_ids_ignored(self):
        tags, _ = parse_tags("[nod]うん", ["nod", "BAD ID!", "../evil", 12, None])
        # 既存辞書の nod -> Nod が上書きされない
        self.assertEqual(tags["motion"], "Nod")


if __name__ == "__main__":
    unittest.main()
