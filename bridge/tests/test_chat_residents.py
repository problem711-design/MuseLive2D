import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from chat_residents import ChatResidentStore
from config import BridgeConfig


class MigrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store_path = Path(self.tmp.name) / "chat_residents.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_initial_migration_from_config(self):
        cfg = BridgeConfig(
            channels=[
                {
                    "id": "voice",
                    "label": "音声会話（専用）",
                    "session_uuid": "448e369f-9c69-4eb1-8b76-b7f61ac078e3",
                    "tts_mode": "full",
                }
            ],
            chat_voice_map={
                "43bd52b6-6ccc-4cf4-8db1-27c0050e6fa4": {"preset": "muse"},
                "a89ececf-f01d-446f-a023-3dda84a5c6d0": {
                    "preset": "muse-male-low",
                    "avatar": "haru-greeter",
                },
                "日本語チャット名": {"preset": "muse"},
            },
        )
        store = ChatResidentStore(self.store_path)
        with self.assertLogs("chat_residents", level="WARNING") as cm:
            store.load_or_migrate(cfg)
        self.assertTrue(any("日本語チャット名" in msg for msg in cm.output))
        self.assertTrue(self.store_path.is_file())

        snap = store.snapshot(valid_presets={"muse", "muse-male-low"})
        by_id = {c["chat_id"]: c for c in snap["chats"]}
        self.assertEqual(set(by_id), {
            "448e369f-9c69-4eb1-8b76-b7f61ac078e3",
            "43bd52b6-6ccc-4cf4-8db1-27c0050e6fa4",
            "a89ececf-f01d-446f-a023-3dda84a5c6d0",
        })

        voice_entry = by_id["448e369f-9c69-4eb1-8b76-b7f61ac078e3"]
        self.assertEqual(voice_entry["mode"], "selected")
        self.assertEqual(voice_entry["name"], "音声会話（専用）")
        self.assertEqual(voice_entry["assignment_source"], "migrated")
        self.assertEqual(voice_entry["name_source"], "migrated")

        main_entry = by_id["43bd52b6-6ccc-4cf4-8db1-27c0050e6fa4"]
        self.assertEqual(main_entry["mode"], "fixed")
        self.assertEqual(main_entry["preset"], "muse")
        self.assertEqual(main_entry["assignment_source"], "migrated")

        dev_entry = by_id["a89ececf-f01d-446f-a023-3dda84a5c6d0"]
        self.assertEqual(dev_entry["mode"], "fixed")
        self.assertEqual(dev_entry["preset"], "muse-male-low")
        self.assertEqual(dev_entry["avatar"], "haru-greeter")

    def test_existing_file_not_overwritten_and_corrupt_raises(self):
        self.store_path.write_text("{corrupt json", encoding="utf-8")
        store = ChatResidentStore(self.store_path)
        with self.assertRaises(RuntimeError):
            store.load_or_migrate(BridgeConfig())
        self.assertEqual(self.store_path.read_text(encoding="utf-8"), "{corrupt json")


class ResolveForSpeakTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store_path = Path(self.tmp.name) / "chat_residents.json"
        self.store = ChatResidentStore(self.store_path)
        self.store.load_or_migrate(
            BridgeConfig(
                channels=[
                    {
                        "id": "voice",
                        "label": "音声会話（専用）",
                        "session_uuid": "448e369f-9c69-4eb1-8b76-b7f61ac078e3",
                        "tts_mode": "full",
                    }
                ],
                chat_voice_map={
                    "43bd52b6-6ccc-4cf4-8db1-27c0050e6fa4": {"preset": "muse"},
                    "a89ececf-f01d-446f-a023-3dda84a5c6d0": {"preset": "missing-voice"},
                },
            )
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_and_invalid_chat_id_blocked_without_registration(self):
        for bad in (None, "", "   ", "bad id with spaces", "bad\nline", "x" * 65):
            res = self.store.resolve_for_speak(bad, "テスト", {"muse"}, "muse")
            self.assertFalse(res["ok"])
            self.assertFalse(res["spoken"])
            self.assertFalse(res["registered"])
            self.assertIn(res["reason"], ("missing_chat_id", "invalid_chat_id"))
        self.assertEqual(len(self.store.snapshot()["chats"]), 3)

    def test_unknown_chat_id_auto_registered_as_unassigned_and_blocked(self):
        res1 = self.store.resolve_for_speak("new-side-chat-1", "新規チャット", {"muse"}, "muse")
        self.assertFalse(res1["ok"])
        self.assertFalse(res1["spoken"])
        self.assertEqual(res1["reason"], "unassigned")
        self.assertTrue(res1["registered"])
        self.assertTrue(res1["changed"])

        res2 = self.store.resolve_for_speak("new-side-chat-1", None, {"muse"}, "muse")
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["reason"], "unassigned")
        self.assertFalse(res2["registered"])

        snap = self.store.snapshot({"muse"})
        entry = next(c for c in snap["chats"] if c["chat_id"] == "new-side-chat-1")
        self.assertEqual(entry["name"], "新規チャット")
        self.assertEqual(entry["mode"], "unassigned")
        self.assertEqual(entry["assignment_source"], "auto")
        self.assertEqual(entry["blocked_count"], 2)
        self.assertIsNotNone(entry["last_blocked_at"])
        self.assertEqual(snap["unassigned_count"], 1)

    def test_invalid_preset_blocked_without_fallback(self):
        res = self.store.resolve_for_speak(
            "a89ececf-f01d-446f-a023-3dda84a5c6d0", None, {"muse"}, "muse"
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "invalid_preset")
        self.assertEqual(res["preset"], "missing-voice")

        snap = self.store.snapshot({"muse"})
        entry = next(c for c in snap["chats"] if c["chat_id"] == "a89ececf-f01d-446f-a023-3dda84a5c6d0")
        self.assertFalse(entry["preset_valid"])
        self.assertEqual(entry["blocked_count"], 1)

    def test_selected_and_fixed_resolution_and_no_name_fallback(self):
        # chat_nameが同じでもchat_idが違えば一致しない
        res_unknown = self.store.resolve_for_speak(
            "another-id", "音声会話（専用）", {"muse", "muse-male"}, "muse-male"
        )
        self.assertFalse(res_unknown["ok"])
        self.assertEqual(res_unknown["reason"], "unassigned")

        # selected は current_preset に追従
        res_sel = self.store.resolve_for_speak(
            "448e369f-9c69-4eb1-8b76-b7f61ac078e3", None, {"muse", "muse-male"}, "muse-male"
        )
        self.assertTrue(res_sel["ok"])
        self.assertEqual(res_sel["mode"], "selected")
        self.assertEqual(res_sel["preset"], "muse-male")
        self.assertIsNone(res_sel["avatar"])

        # fixed は登録済みの声
        res_fix = self.store.resolve_for_speak(
            "43bd52b6-6ccc-4cf4-8db1-27c0050e6fa4", None, {"muse", "muse-male"}, "muse-male"
        )
        self.assertTrue(res_fix["ok"])
        self.assertEqual(res_fix["mode"], "fixed")
        self.assertEqual(res_fix["preset"], "muse")


class ConflictAndSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store_path = Path(self.tmp.name) / "chat_residents.json"
        self.store = ChatResidentStore(self.store_path)
        self.store.load_or_migrate(BridgeConfig(channels=[], chat_voice_map={}))
        self.presets = {"muse", "muse-male", "muse-male-low", "zundamon"}

    def tearDown(self):
        self.tmp.cleanup()

    def test_app_assignment_protected_from_muse_but_name_and_assignment_sources_separate(self):
        # まずアプリで割り当て（名前は未指定）
        self.store.upsert_chat(
            "chat-1",
            {"mode": "fixed", "preset": "muse-male", "role": "兄貴"},
            actor="app",
            valid_presets=self.presets,
        )
        # Muse側syncで割り当て変更＋名前指定を送る -> 割り当ては保護され、名前だけ反映
        sync_res = self.store.sync_chats(
            [
                {
                    "chat_id": "chat-1",
                    "name": "開発チャット",
                    "mode": "fixed",
                    "preset": "zundamon",
                    "role": "部下",
                }
            ],
            valid_presets=self.presets,
        )
        self.assertEqual(sync_res["summary"]["kept_app"], 1)
        entry = self.store.snapshot(self.presets)["chats"][0]
        self.assertEqual(entry["preset"], "muse-male")
        self.assertEqual(entry["role"], "兄貴")
        self.assertEqual(entry["assignment_source"], "app")
        self.assertEqual(entry["name"], "開発チャット")
        self.assertEqual(entry["name_source"], "muse")

        # アプリで名前も編集した後は、Museから名前も上書きできない
        self.store.upsert_chat("chat-1", {"name": "大事な開発"}, actor="app")
        sync_res2 = self.store.sync_chats(
            [{"chat_id": "chat-1", "name": "別名", "mode": "fixed", "preset": "muse"}],
            valid_presets=self.presets,
        )
        self.assertEqual(sync_res2["summary"]["kept_app"], 1)
        entry2 = self.store.snapshot(self.presets)["chats"][0]
        self.assertEqual(entry2["name"], "大事な開発")
        self.assertEqual(entry2["name_source"], "app")

    def test_migrated_and_muse_entries_overwritten_by_app_and_muse_can_update_migrated(self):
        self.store.load_or_migrate(
            BridgeConfig(
                channels=[],
                chat_voice_map={"chat-mig": {"preset": "muse"}},
            )
        )
        # ファイルが既に存在していたので別パスで移行確認
        mig_path = Path(self.tmp.name) / "mig.json"
        mig_store = ChatResidentStore(mig_path)
        mig_store.load_or_migrate(
            BridgeConfig(channels=[], chat_voice_map={"chat-mig": {"preset": "muse"}})
        )
        # muse は migrated を上書きできる
        r1 = mig_store.sync_chats(
            [{"chat_id": "chat-mig", "name": "移行済み", "mode": "fixed", "preset": "muse-male-low"}],
            valid_presets=self.presets,
        )
        self.assertEqual(r1["summary"]["updated"], 1)
        # muse は fixed を unassigned に戻せない
        r2 = mig_store.sync_chats(
            [{"chat_id": "chat-mig", "mode": "unassigned"}],
            valid_presets=self.presets,
        )
        self.assertEqual(r2["summary"]["skipped"], 1)
        self.assertEqual(mig_store.snapshot(self.presets)["chats"][0]["mode"], "fixed")

        # app は muse を上書きできる
        mig_store.upsert_chat(
            "chat-mig", {"mode": "selected"}, actor="app", valid_presets=self.presets
        )
        e = mig_store.snapshot(self.presets)["chats"][0]
        self.assertEqual(e["mode"], "selected")
        self.assertIsNone(e["preset"])
        self.assertEqual(e["assignment_source"], "app")

    def test_sync_partial_error_does_not_drop_valid_items(self):
        res = self.store.sync_chats(
            [
                {"chat_id": "ok-1", "name": "正常1", "mode": "fixed", "preset": "muse"},
                {"chat_id": "bad-1", "name": "不正", "mode": "fixed", "preset": "nope"},
                {"chat_id": "ok-2", "name": "正常2", "mode": "selected"},
            ],
            valid_presets=self.presets,
        )
        self.assertEqual(res["summary"]["created"], 2)
        self.assertEqual(res["summary"]["error"], 1)
        self.assertEqual(len(self.store.snapshot(self.presets)["chats"]), 2)

    def test_assigning_clears_blocked_count_and_delete_works(self):
        self.store.resolve_for_speak("c-del", "削除予定", self.presets, "muse")
        self.store.resolve_for_speak("c-del", "削除予定", self.presets, "muse")
        e1 = self.store.snapshot(self.presets)["chats"][0]
        self.assertEqual(e1["blocked_count"], 2)

        self.store.upsert_chat(
            "c-del", {"mode": "fixed", "preset": "muse"}, actor="app", valid_presets=self.presets
        )
        e2 = self.store.snapshot(self.presets)["chats"][0]
        self.assertEqual(e2["blocked_count"], 0)
        self.assertIsNone(e2["last_blocked_at"])

        self.assertTrue(self.store.delete_chat("c-del"))
        self.assertFalse(self.store.delete_chat("c-del"))
        self.assertEqual(self.store.snapshot(self.presets)["chats"], [])


class MainSpeakIntegrationTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import main
        from fastapi.testclient import TestClient

        self.main = main
        self.TestClient = TestClient
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_store = main.residents
        self.store = ChatResidentStore(Path(self.tmp.name) / "chat_residents.json")
        self.store.load_or_migrate(
            BridgeConfig(
                channels=[
                    {
                        "id": "voice",
                        "label": "音声会話（専用）",
                        "session_uuid": "448e369f-9c69-4eb1-8b76-b7f61ac078e3",
                        "tts_mode": "full",
                    }
                ],
                chat_voice_map={
                    "43bd52b6-6ccc-4cf4-8db1-27c0050e6fa4": {
                        "preset": "muse",
                        "avatar": "haru-greeter",
                    }
                },
            )
        )
        main.residents = self.store
        main.broker.recent_turns.clear()
        self.muse_client = TestClient(main.muse_app)
        self.phone_client = TestClient(main.phone_app)

    async def asyncTearDown(self):
        self.main.residents = self.orig_store
        self.tmp.cleanup()

    def _muse_headers(self):
        return {"Authorization": f"Bearer {self.main.sec.muse_token}"}

    def _phone_headers(self):
        return {"Authorization": f"Bearer {self.main.sec.phone_token}"}

    async def test_blocked_speak_emits_no_subtitle_and_allows_retry_same_turn_id(self):
        with (
            patch.object(self.main.broker, "broadcast", new=AsyncMock()) as m_bcast,
            patch.object(self.main.broker, "enqueue_chunks", new=AsyncMock()) as m_enq,
        ):
            r = self.muse_client.post(
                "/api/speak",
                headers=self._muse_headers(),
                json={
                    "text": "こんにちは",
                    "turn_id": "turn-retry-1",
                    "chat_id": "unknown-chat-99",
                    "chat_name": "謎チャット",
                },
            )
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertFalse(body["ok"])
            self.assertFalse(body["spoken"])
            self.assertEqual(body["reason"], "unassigned")
            self.assertTrue(body["registered"])
            m_enq.assert_not_called()
            subtitle_calls = [
                c for c in m_bcast.await_args_list if c.args[0] == "subtitle"
            ]
            self.assertEqual(subtitle_calls, [])

            # アプリ側から割り当てた後、同じ turn_id で再送して通ること
            r_put = self.phone_client.put(
                "/api/chats/unknown-chat-99",
                headers=self._phone_headers(),
                json={"mode": "fixed", "preset": "muse", "role": "作業"},
            )
            self.assertEqual(r_put.status_code, 200)

            r2 = self.muse_client.post(
                "/api/speak",
                headers=self._muse_headers(),
                json={
                    "text": "こんにちは",
                    "turn_id": "turn-retry-1",
                    "chat_id": "unknown-chat-99",
                },
            )
            self.assertEqual(r2.status_code, 200)
            self.assertTrue(r2.json()["ok"])
            self.assertEqual(r2.json()["preset"], "muse")
            m_enq.assert_awaited_once()

    async def test_speak_audio_cannot_bypass_resident_registry(self):
        import base64
        import io
        import wave

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00\x00" * 3200)
        wav_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        with patch.object(self.main.broker, "enqueue_audio_chunks", new=AsyncMock()) as m_enq:
            # 1) chat_id 未指定はブロック
            r_missing = self.muse_client.post(
                "/api/speak-audio",
                headers=self._muse_headers(),
                json={
                    "preset": "muse",
                    "chunks": [
                        {"display_text": "hi", "speech_text": "hi", "wav_base64": wav_b64}
                    ],
                },
            )
            self.assertEqual(r_missing.status_code, 200)
            self.assertFalse(r_missing.json()["ok"])
            self.assertEqual(r_missing.json()["reason"], "missing_chat_id")
            m_enq.assert_not_called()

            # 2) fixed チャットに偽 preset/avatar を渡しても対応表の値で強制上書き
            r_fixed = self.muse_client.post(
                "/api/speak-audio",
                headers=self._muse_headers(),
                json={
                    "chat_id": "43bd52b6-6ccc-4cf4-8db1-27c0050e6fa4",
                    "preset": "zundamon",
                    "avatar": "zundamon",
                    "chunks": [
                        {"display_text": "hi", "speech_text": "hi", "wav_base64": wav_b64}
                    ],
                },
            )
            self.assertEqual(r_fixed.status_code, 200)
            self.assertEqual(r_fixed.json()["preset"], "muse")
            self.assertEqual(m_enq.await_args.args[1], "muse")
            self.assertEqual(m_enq.await_args.args[2], "haru-greeter")

    async def test_tts_worker_does_not_overwrite_avatar_state_and_emits_speak_avatar(self):
        from text_splitter import UtteranceChunk

        with (
            patch.object(self.main, "_set_current_avatar", new=AsyncMock()) as m_set_av,
            patch.object(self.main.tts, "synthesize_to_wav", new=AsyncMock()),
            patch.object(self.main.router, "resolve_target", return_value="pc"),
            patch.object(self.main.broker, "broadcast", new=AsyncMock()) as m_bcast,
        ):
            chunk = UtteranceChunk(display_text="やあ", speech_text="やあ")
            await self.main.broker.enqueue_chunks(
                [chunk],
                preset_id="muse",
                avatar_id="haru-greeter",
                chat_id="43bd52b6-6ccc-4cf4-8db1-27c0050e6fa4",
            )
            worker = self.main.asyncio.create_task(self.main.broker.tts_worker())
            try:
                await self.main.asyncio.wait_for(self.main.broker.tts_queue.join(), timeout=2.0)
            finally:
                worker.cancel()
                try:
                    await worker
                except self.main.asyncio.CancelledError:
                    pass
            m_set_av.assert_not_called()
            speak_calls = [c for c in m_bcast.await_args_list if c.args[0] == "speak"]
            self.assertEqual(len(speak_calls), 1)
            payload = speak_calls[0].args[1]
            self.assertEqual(payload["avatar"], "haru-greeter")
            self.assertEqual(payload["preset"], "muse")
            self.assertEqual(payload["chat_id"], "43bd52b6-6ccc-4cf4-8db1-27c0050e6fa4")


class ReviewFixRegressionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ChatResidentStore(Path(self.tmp.name) / "chat_residents.json")
        self.store.load_or_migrate(BridgeConfig(channels=[], chat_voice_map={}))
        self.presets = {"muse", "muse-male-low"}

    def tearDown(self):
        self.tmp.cleanup()

    def test_name_only_create_does_not_lock_assignment(self):
        self.store.upsert_chat("chat-1", {"name": "仮名"}, actor="app")
        entry = self.store.snapshot(self.presets)["chats"][0]
        self.assertIsNone(entry["assignment_source"])
        res = self.store.sync_chats(
            [{"chat_id": "chat-1", "mode": "fixed", "preset": "muse"}],
            valid_presets=self.presets,
        )
        self.assertEqual(res["summary"]["updated"], 1)

    def test_sync_idempotent(self):
        item = {"chat_id": "chat-1", "name": "メイン", "mode": "fixed", "preset": "muse"}
        self.store.sync_chats([item], valid_presets=self.presets)
        res = self.store.sync_chats([dict(item)], valid_presets=self.presets)
        self.assertEqual(res["results"][0]["action"], "skipped")
        self.assertEqual(res["summary"]["updated"], 0)

    def test_auto_name_strips_control_chars(self):
        self.store.resolve_for_speak("chat-9", "悪\x00い\x1b名前", self.presets, "muse")
        entry = self.store.snapshot(self.presets)["chats"][0]
        self.assertNotIn("\x00", entry["name"])
        self.assertNotIn("\x1b", entry["name"])

    def test_null_assignment_keys_do_not_lock(self):
        self.store.upsert_chat(
            "chat-2",
            {"name": "仮名", "mode": None, "preset": None, "avatar": None, "role": None},
            actor="app",
        )
        entry = self.store.snapshot(self.presets)["chats"][0]
        self.assertIsNone(entry["assignment_source"])


if __name__ == "__main__":
    unittest.main()
