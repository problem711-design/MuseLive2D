import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import avatars


class LoadDeclarationTest(unittest.TestCase):
    def _write_decl(self, root: Path, decl: dict) -> Path:
        d = root / decl["id"]
        d.mkdir()
        (d / "avatar.json").write_text(json.dumps(decl), encoding="utf-8")
        return d

    def test_cubism_motions_kept(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._write_decl(Path(td), {
                "id": "haru-greeter",
                "label": "ハル（受付）",
                "kind": "cubism",
                "model": "runtime/haru_greeter_t05.model3.json",
                "motions": {
                    "haru-idle": {"label": "待機", "cubismIndex": 0},
                    "haru-m01": {"label": "モーション1", "cubismIndex": 1},
                    "bad-neg": {"label": "x", "cubismIndex": -1},
                    "bad-bool": {"label": "x", "cubismIndex": True},
                    "bad-empty": {"label": "x", "frames": []},
                },
                "fallbacks": {},
            })
            decl = avatars._load_declaration(d)
            self.assertIsNotNone(decl)
            self.assertEqual(sorted(decl["motions"].keys()), ["haru-idle", "haru-m01"])

    def test_description_and_expression_motions_kept(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._write_decl(Path(td), {
                "id": "haru-greeter",
                "kind": "cubism",
                "motions": {
                    "haru-m03": {
                        "label": "3 腕組み考え・困り",
                        "description": "腕を組んで考える。やや困り顔",
                        "cubismIndex": 3,
                    },
                },
                "fallbacks": {"thinking": "haru-m03"},
                "expressionMotions": {"angry": "haru-m03"},
            })
            decl = avatars._load_declaration(d)
            self.assertIsNotNone(decl)
            self.assertEqual(
                decl["motions"]["haru-m03"]["description"],
                "腕を組んで考える。やや困り顔",
            )
            self.assertEqual(decl["expressionMotions"], {"angry": "haru-m03"})
            self.assertEqual(avatars.resolve_motion(decl, "thinking"), "haru-m03")
            self.assertIsNone(avatars.resolve_motion(decl, "peace-chest"))

    def test_expressions_validated(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._write_decl(Path(td), {
                "id": "zundamon",
                "kind": "cubism",
                "motions": {"zunda-wave": {"label": "手を振る", "cubismIndex": 14}},
                "expressions": {
                    "zunda-exp-angry": {"name": "exp_angry", "label": "表情・怒り"},
                    "zunda-exp-smile": "exp_smile",
                    "bad-empty": {"label": "x"},
                    "bad-type": 3,
                },
                "neutralExpression": "missing",
            })
            decl = avatars._load_declaration(d)
            self.assertIsNotNone(decl)
            self.assertEqual(
                sorted(decl["expressions"].keys()),
                ["zunda-exp-angry", "zunda-exp-smile"],
            )
            self.assertNotIn("neutralExpression", decl)

    def test_frame_motions_still_kept(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._write_decl(Path(td), {
                "id": "operator-01",
                "motions": {
                    "wave": {"label": "手を振る", "frames": [{"file": "motions/wave_1.png"}]},
                    "broken": {"label": "x", "frames": [{"nofile": 1}]},
                },
            })
            decl = avatars._load_declaration(d)
            self.assertIsNotNone(decl)
            self.assertEqual(list(decl["motions"].keys()), ["wave"])

class DeclaredMotionIdsTest(unittest.TestCase):
    def setUp(self):
        avatars._declared_ids_cache = None

    def tearDown(self):
        avatars._declared_ids_cache = None

    def test_union_across_avatars(self):
        decls = [
            {"id": "a", "label": "A", "motions": ["wave", "haru-m01"], "fallbacks": {}},
            {"id": "b", "label": "B", "motions": ["haru-m01", "haru-m12"], "fallbacks": {}},
        ]
        orig = avatars.list_avatars
        avatars.list_avatars = lambda: decls
        try:
            self.assertEqual(
                avatars.declared_motion_ids(), ["haru-m01", "haru-m12", "wave"]
            )
        finally:
            avatars.list_avatars = orig

    def test_declared_expression_ids_union(self):
        decls = [
            {"id": "a", "label": "A", "motions": [], "fallbacks": {},
             "expressions": ["zunda-exp-angry", "zunda-exp-smile"]},
            {"id": "b", "label": "B", "motions": [], "fallbacks": {},
             "expressions": ["zunda-exp-smile", "zunda-pose-cross"]},
        ]
        orig = avatars.list_avatars
        avatars.list_avatars = lambda: decls
        try:
            self.assertEqual(
                avatars.declared_expression_ids(),
                ["zunda-exp-angry", "zunda-exp-smile", "zunda-pose-cross"],
            )
        finally:
            avatars.list_avatars = orig

    def test_empty_when_no_avatars(self):
        orig = avatars.list_avatars
        avatars.list_avatars = lambda: []
        try:
            self.assertEqual(avatars.declared_motion_ids(), [])
        finally:
            avatars.list_avatars = orig


if __name__ == "__main__":
    unittest.main()
