"""共有契約（CONTRACT.md / contract.json）と実装の一致を機械で確かめる。

正本はリポジトリ直下の CONTRACT.md と contract.json。MuseVoiceBridge 側にも
同一コピーがあり、そちらの ContractTest がスマホ側の呼び出しと照合する。
契約に触れる変更をしたら両リポジトリの契約ファイルを両方更新すること。
"""
import ast
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import text_splitter

REPO = Path(__file__).resolve().parents[2]
CONTRACT = json.loads((REPO / "contract.json").read_text(encoding="utf-8"))
CONTRACT_MD = (REPO / "CONTRACT.md").read_text(encoding="utf-8")
MAIN_PY = (REPO / "bridge" / "main.py").read_text(encoding="utf-8")


class RoutesTest(unittest.TestCase):
    def test_routes_match_main_py(self):
        found = {}
        for app, method, path in re.findall(
            r'@(\w+_app)\.(get|post|delete|put)\("([^"]+)"\)', MAIN_PY
        ):
            surface = app.removesuffix("_app")
            found.setdefault(surface, set()).add((method.upper(), path))
        for surface, routes in CONTRACT["routes"].items():
            expected = {(r["method"], r["path"]) for r in routes}
            self.assertEqual(
                found.get(surface, set()),
                expected,
                f"{surface} のルートが契約とずれている。CONTRACT.md/contract.json "
                "（両リポジトリ）を更新すること",
            )
        self.assertEqual(set(found), set(CONTRACT["routes"]))

    def test_contract_md_route_tables_match_json(self):
        rows = re.findall(r"^\| (GET|POST|DELETE|PUT) \| `([^`]+)` \| ([^ |]+) \|$",
                          CONTRACT_MD, re.M)
        expected = [(r["method"], r["path"], r["auth"])
                    for routes in CONTRACT["routes"].values() for r in routes]
        self.assertEqual(sorted(rows), sorted(expected))
        for event in CONTRACT["sse_events"]:
            self.assertIn(f"`{event}`", CONTRACT_MD)

    def test_phone_native_calls_are_phone_routes(self):
        phone = {(r["method"], r["path"]) for r in CONTRACT["routes"]["phone"]}
        for method, path in CONTRACT["phone_native_calls"]:
            self.assertIn((method, path), phone)


class SseEventsTest(unittest.TestCase):
    def test_broadcast_events_match_contract(self):
        found = set(re.findall(r'broadcast\(\s*"([a-z_]+)"', MAIN_PY))
        found |= set(re.findall(r'event: ([a-z_]+)\\n', MAIN_PY))
        self.assertEqual(found, set(CONTRACT["sse_events"]))

    def test_phone_native_partition_covers_all_events(self):
        handled = set(CONTRACT["phone_native_sse_handled"])
        ignored = set(CONTRACT["phone_native_sse_ignored"])
        self.assertFalse(handled & ignored)
        self.assertEqual(handled | ignored, set(CONTRACT["sse_events"]))


class SsePayloadKeysTest(unittest.TestCase):
    def test_literal_broadcast_payload_keys_within_contract(self):
        tree = ast.parse(MAIN_PY)
        checked = 0
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "broadcast" and len(node.args) >= 2
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[1], ast.Dict)):
                continue
            event = node.args[0].value
            keys = {k.value for k in node.args[1].keys
                    if isinstance(k, ast.Constant)}
            spec = CONTRACT["sse_events"][event]
            allowed = set(spec["keys"]) | set(spec.get("optional_keys", []))
            self.assertLessEqual(keys, allowed, f"{event}: 契約に無いキー {keys - allowed}")
            checked += 1
        self.assertGreaterEqual(checked, 8)


class TagDictionaryTest(unittest.TestCase):
    def test_tag_maps_match_contract(self):
        tags = CONTRACT["tags"]
        self.assertEqual(text_splitter.EXPRESSION_MAP, tags["expressions"])
        head = {k: v for k, v in text_splitter.MOTION_MAP.items()
                if k not in text_splitter.PRESET_MOTION_IDS}
        self.assertEqual(head, tags["head_motions"])
        self.assertEqual(list(text_splitter.PRESET_MOTION_IDS), tags["preset_motion_ids"])
        self.assertEqual(text_splitter.HAND_MAP, tags["hands"])
        self.assertEqual(text_splitter.POSE_MAP, tags["poses"])


class AvatarDeclarationTest(unittest.TestCase):
    def _decls(self):
        root = REPO / "public" / "avatars"
        index = json.loads((root / "index.json").read_text(encoding="utf-8"))
        decls = {}
        for entry in index["avatars"]:
            decl = json.loads(
                (root / entry["id"] / "avatar.json").read_text(encoding="utf-8"))
            decls[entry["id"]] = (entry, decl)
        return index, decls

    def test_index_and_declarations_agree(self):
        index, decls = self._decls()
        self.assertEqual(index["schema"], 1)
        self.assertTrue(decls, "index.json が空（宣言検査が空振りする）")
        root = REPO / "public" / "avatars"
        on_disk = {d.name for d in root.iterdir()
                   if d.is_dir() and (d / "avatar.json").is_file()}
        self.assertEqual(on_disk, set(decls),
                         "index.json とディスク上の宣言がずれている")
        for avatar_id, (entry, decl) in decls.items():
            self.assertEqual(decl["schema"], 1)
            self.assertEqual(decl["id"], avatar_id)
            self.assertRegex(avatar_id, r"^[a-z0-9][a-z0-9-]{0,31}$")
            self.assertEqual(entry["label"], decl["label"])
            self.assertEqual(sorted(entry["motions"]), sorted(decl["motions"]),
                             f"{avatar_id}: index.json と宣言の motions がずれている")

    def test_declaration_schema(self):
        spec = CONTRACT["avatar_declaration"]["avatar"]
        _, decls = self._decls()
        for avatar_id, (_, decl) in decls.items():
            for key in spec["required"]:
                self.assertIn(key, decl, f"{avatar_id}: {key} が無い")
            unknown = set(decl) - set(spec["required"]) - set(spec["optional"])
            self.assertFalse(
                unknown,
                f"{avatar_id}: 契約に無い宣言キー {unknown}。"
                "契約（両リポジトリ）を先に更新すること")
            self.assertGreater(decl["stage"]["width"], 0)
            self.assertGreater(decl["stage"]["height"], 0)
            self.assertIn(decl.get("kind"), (None, "cubism"))
            if decl.get("kind") == "cubism":
                self.assertIsInstance(decl.get("model"), str)
            view = decl.get("view")
            if view is not None:
                self.assertEqual(set(view), set(spec["view_keys"]),
                                 f"{avatar_id}: view のキーが契約と違う")
                for key in spec["view_keys"]:
                    self.assertIsInstance(view[key], (int, float))
                    self.assertNotIsInstance(view[key], bool)
                    self.assertGreater(view[key], 0)
                # 中心はキャンバス内、大きさはキャンバス比1以下。
                # 絵柄自体はキャンバス外へはみ出してよい（ずんだもんの
                # 足先等）ため、範囲がキャンバス内に収まることは要求しない
                self.assertLessEqual(view["centerX"], 1)
                self.assertLessEqual(view["centerY"], 1)
                self.assertLessEqual(view["width"], 1)
                self.assertLessEqual(view["height"], 1)
            for motion_id, motion in decl["motions"].items():
                self.assertIsInstance(motion.get("label"), str,
                                      f"{avatar_id}/{motion_id}: label が無い")
                unknown_m = set(motion) - set(spec["motion_keys"])
                self.assertFalse(unknown_m,
                                 f"{avatar_id}/{motion_id}: 契約に無いキー {unknown_m}")
                playable = (
                    isinstance(motion.get("cubismIndex"), int)
                    and not isinstance(motion.get("cubismIndex"), bool)
                    and motion["cubismIndex"] >= 0
                ) or (
                    isinstance(motion.get("frames"), list)
                    and bool(motion["frames"])
                    and all(isinstance(f, dict) and isinstance(f.get("file"), str)
                            for f in motion["frames"])
                )
                self.assertTrue(playable,
                                f"{avatar_id}/{motion_id}: 再生可能判定を満たさない")
                for frame in motion.get("frames", []):
                    self.assertFalse(set(frame) - set(spec["frame_keys"]))
                    for axis in ("x", "y"):
                        self.assertIsInstance(frame.get(axis), (int, float))
                for ms in ("frameMs", "holdMs", "durationMs"):
                    if ms in motion:
                        self.assertGreater(motion[ms], 0)
            for expr_id, expr in (decl.get("expressions") or {}).items():
                self.assertFalse(
                    set(expr) - set(spec["expression_keys"]),
                    f"{avatar_id}/{expr_id}: 契約に無いキー {set(expr)}")
                self.assertIsInstance(expr.get("name"), str,
                                      f"{avatar_id}/{expr_id}: name が無い")
                self.assertIsInstance(expr.get("label"), str,
                                      f"{avatar_id}/{expr_id}: label が無い")

    def test_fallback_targets_exist(self):
        _, decls = self._decls()
        for avatar_id, (_, decl) in decls.items():
            motions = decl["motions"]
            for src, dst in (decl.get("fallbacks") or {}).items():
                self.assertTrue(
                    src in CONTRACT["tags"]["preset_motion_ids"] or src in motions,
                    f"{avatar_id}: fallbacks のキー {src} が共通語彙でも宣言でもない")
                self.assertIn(dst, motions,
                              f"{avatar_id}: fallbacks {src}->{dst} の行き先が無い")
            for expr, dst in (decl.get("expressionMotions") or {}).items():
                self.assertIn(expr, CONTRACT["tags"]["expressions"])
                self.assertIn(dst, motions,
                              f"{avatar_id}: expressionMotions {expr}->{dst} の行き先が無い")
            idle = decl.get("idleMotion")
            if idle is not None:
                self.assertIn(idle, motions, f"{avatar_id}: idleMotion が宣言に無い")


if __name__ == "__main__":
    unittest.main()
