"""シロ用限定トークン（peer_token）の範囲・IP分離テスト。"""
import base64
import io
import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config as bridge_config
import main
from chat_residents import ChatResidentStore
from fastapi.testclient import TestClient

SHIRO_CHAT = "11111111-1111-4111-8111-111111111111"
MAKUN_CHAT = "22222222-2222-4222-8222-222222222222"
SELECTED_SHIRO_CHAT = "33333333-3333-4333-8333-333333333333"
UNKNOWN_CHAT = "44444444-4444-4444-8444-444444444444"

ROLES = [
    {"role_id": "makun", "display_name": "マー君", "default_voice": "muse"},
    {"role_id": "opeko", "display_name": "オペ子", "default_voice": "muse"},
    {"role_id": "shiro", "display_name": "シロ", "default_voice": "muse"},
]


def _wav_b64(seconds=0.5, rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * int(rate * seconds))
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _peer_headers():
    return {"Authorization": f"Bearer {main.sec.peer_token}"}


def _muse_headers():
    return {"Authorization": f"Bearer {main.sec.muse_token}"}


class PeerTokenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_store = main.residents
        self.store = ChatResidentStore(Path(self.tmp.name) / "chat_residents.json")
        self.store._data = {"schema_version": 1, "chats": {}, "roles": {}}
        self.store.sync_roles(ROLES)
        self.store.upsert_chat(
            SHIRO_CHAT,
            {"name": "課長メイン", "mode": "fixed", "preset": "muse", "role": "shiro"},
            actor="app",
        )
        self.store.upsert_chat(
            MAKUN_CHAT,
            {"name": "開発", "mode": "fixed", "preset": "muse", "role": "makun"},
            actor="app",
        )
        self.store.upsert_chat(
            SELECTED_SHIRO_CHAT,
            {"name": "選択中", "mode": "selected", "role": "shiro"},
            actor="app",
        )
        main.residents = self.store
        main.broker.recent_turns.clear()
        self.orig_peer_ips = main.cfg.allowed_peer_ips
        self.orig_muse_ips = main.cfg.allowed_muse_ips
        main.cfg.allowed_peer_ips = []
        main.cfg.allowed_muse_ips = []
        self.client = TestClient(main.muse_app, client=("127.0.0.1", 12345))

    def tearDown(self):
        main.residents = self.orig_store
        main.cfg.allowed_peer_ips = self.orig_peer_ips
        main.cfg.allowed_muse_ips = self.orig_muse_ips
        self.tmp.cleanup()

    def _prepare(self, body, headers=None, client=None):
        return (client or self.client).post(
            "/api/speak/prepare", headers=headers or _peer_headers(), json=body
        )

    def _audio(self, body, headers=None):
        payload = {
            "chunks": [
                {
                    "display_text": "hi",
                    "speech_text": "hi",
                    "wav_base64": _wav_b64(),
                }
            ],
            **body,
        }
        with (
            patch.object(main.broker, "broadcast", new=AsyncMock()),
            patch.object(
                main.broker, "enqueue_audio_chunks", new=AsyncMock()
            ) as m_enq,
        ):
            r = self.client.post(
                "/api/speak-audio", headers=headers or _peer_headers(), json=payload
            )
        return r, m_enq

    def test_peer_allowed_on_prepare_and_audio_for_shiro_chat(self):
        r = self._prepare({"text": "こんにちは", "chat_id": SHIRO_CHAT})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])
        self.assertEqual(r.json()["role"], "shiro")

        r, m_enq = self._audio({"chat_id": SHIRO_CHAT, "turn_id": "peer-audio-1"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])
        m_enq.assert_awaited_once()

    def test_peer_rejected_on_other_muse_routes(self):
        cases = [
            ("POST", "/api/speak", {"text": "hi", "chat_id": SHIRO_CHAT}),
            ("GET", "/api/chats", None),
            ("GET", "/api/roles", None),
            ("POST", "/api/roles/sync", {"roles": []}),
            ("PUT", f"/api/chats/{SHIRO_CHAT}", {"mode": "selected"}),
            ("GET", "/api/voice", None),
            ("POST", "/api/voice", {"preset": "muse"}),
            ("POST", "/api/voice/register", {"id": "x", "label": "x", "engine": "external"}),
            ("DELETE", "/api/voice/x", None),
            ("POST", "/api/approval", {"title": "t"}),
            ("GET", "/api/approval/abc", None),
        ]
        for method, path, body in cases:
            with self.subTest(method=method, path=path):
                r = self.client.request(
                    method, path, headers=_peer_headers(), json=body
                )
                self.assertEqual(r.status_code, 401)

    def test_peer_other_role_chat_forbidden(self):
        r = self._prepare({"text": "hi", "chat_id": MAKUN_CHAT})
        self.assertEqual(r.status_code, 403)
        r, m_enq = self._audio({"chat_id": MAKUN_CHAT})
        self.assertEqual(r.status_code, 403)
        m_enq.assert_not_called()

    def test_peer_unknown_chat_forbidden_and_not_auto_registered(self):
        r = self._prepare({"text": "hi", "chat_id": UNKNOWN_CHAT})
        self.assertEqual(r.status_code, 403)
        # peer経由では未登録チャットを住人表へ自動登録しない
        self.assertIsNone(self.store.peek_chat(UNKNOWN_CHAT))

    def test_peer_selected_mode_shiro_chat_forbidden(self):
        # selectedはアプリ選択中の声になるため、シロ固定でないものは弾く
        r = self._prepare({"text": "hi", "chat_id": SELECTED_SHIRO_CHAT})
        self.assertEqual(r.status_code, 403)

    def test_peer_resident_id_scope(self):
        # 他住人の resident_id 直指定は403
        r = self._prepare({"text": "hi", "resident_id": "makun"})
        self.assertEqual(r.status_code, 403)
        # resident_id=shiro でも他ロールchatと組み合わせたら403
        r = self._prepare(
            {"text": "hi", "chat_id": MAKUN_CHAT, "resident_id": "shiro"}
        )
        self.assertEqual(r.status_code, 403)
        # シロchatでも resident_id が他住人なら403
        r = self._prepare(
            {"text": "hi", "chat_id": SHIRO_CHAT, "resident_id": "opeko"}
        )
        self.assertEqual(r.status_code, 403)
        # resident_id=shiro 単独は許可（カタログの既定ボイスで解決）
        r = self._prepare({"text": "hi", "resident_id": "shiro"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])
        self.assertEqual(r.json()["role"], "shiro")
        # chat_idもresident_idも無ければ403
        r = self._prepare({"text": "hi"})
        self.assertEqual(r.status_code, 403)

    def test_peer_ip_allowlist_is_separate_from_muse(self):
        main.cfg.allowed_peer_ips = ["100.100.9.9"]
        other_ip_client = TestClient(main.muse_app, client=("100.100.1.2", 12345))
        allowed_ip_client = TestClient(main.muse_app, client=("100.100.9.9", 12345))

        r = self._prepare(
            {"text": "hi", "chat_id": SHIRO_CHAT}, client=other_ip_client
        )
        self.assertEqual(r.status_code, 403)

        r = self._prepare(
            {"text": "hi", "chat_id": SHIRO_CHAT}, client=allowed_ip_client
        )
        self.assertEqual(r.status_code, 200)

        # muse_tokenはpeer用リストの影響を受けない
        r = self._prepare(
            {"text": "hi", "chat_id": MAKUN_CHAT},
            headers=_muse_headers(),
            client=other_ip_client,
        )
        self.assertEqual(r.status_code, 200)

    def _sync(self, chats, headers=None):
        with patch.object(main.broker, "broadcast", new=AsyncMock()):
            return self.client.post(
                "/api/chats/sync",
                headers=headers or _peer_headers(),
                json={"chats": chats},
            )

    def test_peer_sync_registers_shiro_chat_then_prepare_works(self):
        # 未登録は403のまま（自動登録しない）
        r = self._prepare({"text": "hi", "chat_id": UNKNOWN_CHAT})
        self.assertEqual(r.status_code, 403)
        # peer syncでシロ担当として登録すると発話できる
        r = self._sync(
            [
                {
                    "chat_id": UNKNOWN_CHAT,
                    "name": "新規サイド",
                    "mode": "fixed",
                    "preset": "muse",
                    "role": "shiro",
                }
            ]
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["summary"]["created"], 1)
        entry = self.store.peek_chat(UNKNOWN_CHAT)
        self.assertEqual(entry["role"], "shiro")
        r = self._prepare({"text": "hi", "chat_id": UNKNOWN_CHAT})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])

    def test_peer_sync_other_role_entry_rejected_atomically(self):
        r = self._sync(
            [
                {
                    "chat_id": UNKNOWN_CHAT,
                    "name": "新規",
                    "mode": "fixed",
                    "preset": "muse",
                    "role": "shiro",
                },
                {
                    "chat_id": SELECTED_SHIRO_CHAT,
                    "name": "乗っ取り",
                    "mode": "fixed",
                    "preset": "muse",
                    "role": "makun",
                },
            ]
        )
        self.assertEqual(r.status_code, 403)
        # 部分適用なし: 先頭の正常エントリも登録されていない
        self.assertIsNone(self.store.peek_chat(UNKNOWN_CHAT))
        # role未指定エントリも403
        r = self._sync([{"chat_id": UNKNOWN_CHAT, "name": "無ロール"}])
        self.assertEqual(r.status_code, 403)
        self.assertIsNone(self.store.peek_chat(UNKNOWN_CHAT))

    def test_peer_sync_cannot_overwrite_other_role_chat(self):
        r = self._sync(
            [
                {
                    "chat_id": MAKUN_CHAT,
                    "name": "改名",
                    "mode": "fixed",
                    "preset": "muse",
                    "role": "shiro",
                }
            ]
        )
        self.assertEqual(r.status_code, 403)
        entry = self.store.peek_chat(MAKUN_CHAT)
        self.assertEqual(entry["role"], "makun")
        self.assertEqual(entry["name"], "開発")

    def test_peer_sync_cannot_claim_unassigned_chat(self):
        # 役割未設定の既存登録（社長側の割当待ち）は引き取れない
        self.store._data["chats"][UNKNOWN_CHAT] = {
            "chat_id": UNKNOWN_CHAT,
            "name": "割当待ち",
            "mode": "unassigned",
            "preset": None,
            "avatar": None,
            "role": None,
        }
        r = self._sync(
            [
                {
                    "chat_id": UNKNOWN_CHAT,
                    "name": "引き取り",
                    "mode": "fixed",
                    "preset": "muse",
                    "role": "shiro",
                }
            ]
        )
        self.assertEqual(r.status_code, 403)
        self.assertIsNone(self.store.peek_chat(UNKNOWN_CHAT)["role"])

    def test_peer_resident_audio_ignores_request_preset(self):
        # resident_id単独でもリクエスト側presetは無視され対応表で強制される
        r, m_enq = self._audio(
            {"resident_id": "shiro", "preset": "muse-male-low", "turn_id": "peer-res-1"}
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["preset"], "muse")
        self.assertEqual(m_enq.call_args.args[1], "muse")
        self.assertIsNone(m_enq.call_args.args[2])

    def test_peer_sync_keeps_entries_not_in_payload(self):
        r = self._sync(
            [
                {
                    "chat_id": UNKNOWN_CHAT,
                    "name": "新規",
                    "mode": "fixed",
                    "preset": "muse",
                    "role": "shiro",
                    "is_default": True,
                }
            ]
        )
        self.assertEqual(r.status_code, 200)
        # syncに含まれない既存登録は消えず、is_defaultも奪われない
        self.assertIsNotNone(self.store.peek_chat(MAKUN_CHAT))
        self.assertIsNotNone(self.store.peek_chat(SHIRO_CHAT))
        self.assertFalse(self.store.peek_chat(UNKNOWN_CHAT)["is_default"])

    def test_muse_sync_still_works_for_any_role(self):
        r = self._sync(
            [
                {
                    "chat_id": UNKNOWN_CHAT,
                    "name": "マー君新規",
                    "mode": "fixed",
                    "preset": "muse",
                    "role": "makun",
                }
            ],
            headers=_muse_headers(),
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.store.peek_chat(UNKNOWN_CHAT)["role"], "makun")

    def test_muse_token_still_works_on_prepare(self):
        r = self._prepare(
            {"text": "hi", "chat_id": MAKUN_CHAT}, headers=_muse_headers()
        )
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])


class PeerSecretGenerationTest(unittest.TestCase):
    def test_peer_token_auto_generated_and_existing_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "secrets.json"
            existing = {
                "local_token": "local-x",
                "muse_token": "muse-x",
                "phone_token": "phone-x",
                "space_token": "space-x",
            }
            path.write_text(json.dumps(existing), encoding="utf-8")
            with patch.object(bridge_config, "SECRETS_PATH", path):
                sec = bridge_config.load_or_create_secrets()
                self.assertTrue(sec.peer_token)
                self.assertEqual(sec.muse_token, "muse-x")
                self.assertEqual(sec.space_token, "space-x")
                # 再読込で同じ値が保持される
                sec2 = bridge_config.load_or_create_secrets()
                self.assertEqual(sec2.peer_token, sec.peer_token)


if __name__ == "__main__":
    unittest.main()
