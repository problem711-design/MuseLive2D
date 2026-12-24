"""ロールカタログ同期・公開メタデータ・スペース隔離のテスト。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from chat_residents import ChatResidentStore

CID_A = "11111111-1111-4111-8111-111111111111"
CID_B = "22222222-2222-4222-8222-222222222222"
CID_C = "33333333-3333-4333-8333-333333333333"

ROLES = [
    {"role_id": "makun", "display_name": "マー君", "default_voice": "muse-male-low"},
    {"role_id": "opeko", "display_name": "オペ子", "default_voice": "muse"},
    {"role_id": "zundamon", "display_name": "ずんだもん", "default_voice": "zundamon"},
]


class RoleCatalogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ChatResidentStore(Path(self.tmp.name) / "chat_residents.json")
        self.store._data = {"schema_version": 1, "chats": {}, "roles": {}}

    def tearDown(self):
        self.tmp.cleanup()

    def test_sync_empty_rejected(self):
        with self.assertRaises(ValueError):
            self.store.sync_roles([])

    def test_sync_upsert_rename_and_deactivate(self):
        res = self.store.sync_roles(ROLES)
        self.assertEqual(res["active_count"], 3)
        renamed = [dict(r) for r in ROLES[:2]]
        renamed[0]["display_name"] = "マー君（開発）"
        # 3→2 は半減未満なので force 不要。zundamon は物理削除されず無効化
        res = self.store.sync_roles(renamed)
        self.assertEqual(res["active_count"], 2)
        self.assertEqual(res["deactivated"], 1)
        roles = {r["role_id"]: r for r in self.store.roles_snapshot()}
        self.assertEqual(roles["makun"]["display_name"], "マー君（開発）")
        self.assertFalse(roles["zundamon"]["active"])
        self.assertIsNone(self.store.role_default_voice("zundamon"))
        self.assertEqual(self.store.role_default_voice("makun"), "muse-male-low")

    def test_sync_shrink_requires_force(self):
        self.store.sync_roles(ROLES)
        with self.assertRaises(ValueError):
            self.store.sync_roles(ROLES[:1])
        res = self.store.sync_roles(ROLES[:1], force=True)
        self.assertEqual(res["active_count"], 1)

    def test_unknown_role_rejected_after_catalog_sync(self):
        self.store.sync_roles(ROLES)
        with self.assertRaises(ValueError):
            self.store.upsert_chat(
                CID_A,
                {"name": "x", "mode": "fixed", "preset": "muse", "role": "unknown"},
                "app",
            )

    def test_existing_unknown_role_kept_and_warned(self):
        self.store.upsert_chat(
            CID_A,
            {"name": "x", "mode": "fixed", "preset": "muse", "role": "legacy"},
            "app",
        )
        self.store.sync_roles(ROLES)
        snap = self.store.snapshot()
        entry = snap["chats"][0]
        self.assertEqual(entry["role"], "legacy")
        self.assertFalse(entry["role_valid"])
        # 名前だけの更新は弾かれない
        res = self.store.upsert_chat(CID_A, {"name": "y"}, "app")
        self.assertTrue(res["changed"])

    def test_expose_requires_active_role_or_common(self):
        self.store.sync_roles(ROLES)
        with self.assertRaises(ValueError):
            self.store.upsert_chat(
                CID_A, {"name": "雑談", "expose_to_space": True}, "app"
            )
        res = self.store.upsert_chat(
            CID_A,
            {"name": "雑談", "scope": "common", "expose_to_space": True},
            "muse",
        )
        self.assertEqual(res["entry"]["scope"], "common")

    def test_space_snapshot_isolation_and_guard(self):
        self.store.sync_roles(ROLES)
        self.store.upsert_chat(
            CID_A,
            {"name": "開発", "mode": "fixed", "preset": "muse-male-low",
             "role": "makun", "is_default": True, "sort_order": 1},
            "app",
        )
        self.store.upsert_chat(
            CID_B,
            {"name": "二人の部屋", "mode": "fixed", "preset": "muse",
             "role": "opeko", "expose_to_space": False},
            "app",
        )
        self.store.upsert_chat(
            CID_C,
            {"name": "旧", "mode": "fixed", "preset": "muse-male-low",
             "role": "makun", "chat_status": "archived"},
            "muse",
        )
        snap = self.store.space_snapshot()
        self.assertEqual([c["chat_id"] for c in snap["chats"]], [CID_A])
        self.assertEqual(
            set(snap["chats"][0]),
            {"chat_id", "name", "role", "scope", "sort_order", "is_default"},
        )
        self.assertIsNone(self.store.space_talk_guard(CID_A))
        self.assertEqual(self.store.space_talk_guard(CID_B)[0], 409)
        self.assertEqual(self.store.space_talk_guard(CID_C)[0], 410)
        self.assertEqual(self.store.space_talk_guard(CID_A[:-1] + "9")[0], 409)

    def test_archived_sync_updates_app_owned_entry(self):
        self.store.sync_roles(ROLES)
        self.store.upsert_chat(
            CID_A,
            {"name": "開発", "mode": "fixed", "preset": "muse-male-low",
             "role": "makun"},
            "app",
        )
        res = self.store.sync_chats(
            [{"chat_id": CID_A, "name": "開発", "chat_status": "archived"}]
        )
        self.assertEqual(res["summary"]["updated"], 1)
        entry = self.store.snapshot()["chats"][0]
        self.assertEqual(entry["chat_status"], "archived")
        self.assertEqual(entry["role"], "makun")  # アプリ割り当ては保護

    def test_load_migration_defaults(self):
        path = Path(self.tmp.name) / "chat_residents.json"
        path.write_text(json.dumps({
            "schema_version": 1,
            "chats": {
                CID_A: {"chat_id": CID_A, "name": "二人の部屋", "mode": "fixed",
                        "preset": "muse", "role": "opeko"},
                CID_B: {"chat_id": CID_B, "name": "開発", "mode": "fixed",
                        "preset": "muse-male-low", "role": None},
            },
        }), encoding="utf-8")
        store = ChatResidentStore(path)
        store.load_or_migrate(cfg=None)  # type: ignore[arg-type]
        entries = {e["chat_id"]: e for e in store.snapshot()["chats"]}
        self.assertFalse(entries[CID_A]["expose_to_space"])
        self.assertTrue(entries[CID_B]["expose_to_space"])
        self.assertEqual(entries[CID_B]["scope"], "resident")
        self.assertEqual(entries[CID_B]["chat_status"], "active")
        self.assertEqual(entries[CID_B]["role_source"], "none")
        self.assertEqual(entries[CID_A]["role_source"], "manual")


if __name__ == "__main__":
    unittest.main()
