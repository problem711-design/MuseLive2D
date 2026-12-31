from __future__ import annotations

import copy
import json
import logging
import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from config import BridgeConfig, CHAT_RESIDENTS_PATH

logger = logging.getLogger(__name__)

CHAT_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
AVATAR_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
PRESET_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

NAME_MAX_LEN = 80
ROLE_MAX_LEN = 32
VALID_MODES = frozenset({"unassigned", "fixed", "selected"})
VALID_ACTORS = frozenset({"app", "muse"})
ROLE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
VALID_SCOPES = frozenset({"resident", "common"})
VALID_CHAT_STATUSES = frozenset({"active", "archived", "missing"})
VALID_ROLE_SOURCES = frozenset({"manual", "inferred", "none"})
# 街（スペース）に出さない既定のチャット名。移行時に expose_to_space=false。
SPACE_HIDDEN_NAMES = frozenset({"二人の部屋"})


def _default_expose(name: str | None) -> bool:
    return name not in SPACE_HIDDEN_NAMES


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def validate_chat_id(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("missing_chat_id")
    cid = raw.strip()
    if not CHAT_ID_RE.fullmatch(cid):
        raise ValueError("invalid_chat_id")
    return cid


def normalize_name(raw: Any, *, truncate_for_auto: bool = False) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("name must be a string")
    if truncate_for_auto:
        cleaned = " ".join("".join(ch if ord(ch) >= 0x20 and ord(ch) != 0x7f else " " for ch in raw).split()).strip()
        if not cleaned:
            return None
        return cleaned[:NAME_MAX_LEN]
    val = raw.strip()
    if not val:
        return None
    if _has_control_chars(val):
        raise ValueError("name must not contain control characters")
    if len(val) > NAME_MAX_LEN:
        raise ValueError(f"name must be at most {NAME_MAX_LEN} characters")
    return val


def normalize_role(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("role must be a string")
    val = raw.strip()
    if not val:
        return None
    if _has_control_chars(val):
        raise ValueError("role must not contain control characters")
    if len(val) > ROLE_MAX_LEN:
        raise ValueError(f"role must be at most {ROLE_MAX_LEN} characters")
    return val


def normalize_preset(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("preset must be a string")
    val = raw.strip()
    if not val:
        return None
    if _has_control_chars(val) or not PRESET_ID_RE.fullmatch(val):
        raise ValueError("invalid_preset_id")
    return val


def normalize_avatar(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("avatar must be a string")
    val = raw.strip()
    if not val:
        return None
    if not AVATAR_ID_RE.fullmatch(val):
        raise ValueError("invalid_avatar_id")
    return val


def normalize_scope(raw: Any) -> str:
    if not isinstance(raw, str) or raw not in VALID_SCOPES:
        raise ValueError("invalid_scope")
    return raw


def normalize_chat_status(raw: Any) -> str:
    if not isinstance(raw, str) or raw not in VALID_CHAT_STATUSES:
        raise ValueError("invalid_chat_status")
    return raw


def normalize_role_source(raw: Any) -> str:
    if not isinstance(raw, str) or raw not in VALID_ROLE_SOURCES:
        raise ValueError("invalid_role_source")
    return raw


def normalize_bool(raw: Any, field: str) -> bool:
    if not isinstance(raw, bool):
        raise ValueError(f"invalid_{field}")
    return raw


def normalize_sort_order(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not -10000 <= raw <= 10000:
        raise ValueError("invalid_sort_order")
    return raw


class ChatResidentStore:
    """チャット住人対応表（bridge/chat_residents.json）の一元ストア。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path: Path = path or CHAT_RESIDENTS_PATH
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {"schema_version": 1, "chats": {}, "roles": {}}

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=self.path.parent, prefix=".chat_residents-", suffix=".tmp"
        )
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(self._data, ensure_ascii=False, indent=2) + "\n")
            tmp.replace(self.path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def _make_entry(
        self,
        chat_id: str,
        *,
        name: str | None = None,
        mode: str = "unassigned",
        preset: str | None = None,
        avatar: str | None = None,
        role: str | None = None,
        assignment_source: str | None = None,
        name_source: str | None = None,
        now_iso: str | None = None,
        last_seen_at: str | None = None,
        last_blocked_at: str | None = None,
        blocked_count: int = 0,
        scope: str = "resident",
        sort_order: int = 0,
        is_default: bool = False,
        expose_to_space: bool | None = None,
        chat_status: str = "active",
        role_source: str | None = None,
    ) -> dict[str, Any]:
        ts = now_iso or _now_iso()
        return {
            "chat_id": chat_id,
            "name": name,
            "mode": mode,
            "preset": preset,
            "avatar": avatar,
            "role": role,
            "assignment_source": assignment_source,
            "name_source": name_source,
            "created_at": ts,
            "updated_at": ts,
            "last_seen_at": last_seen_at,
            "last_blocked_at": last_blocked_at,
            "blocked_count": blocked_count,
            "scope": scope,
            "sort_order": sort_order,
            "is_default": is_default,
            "expose_to_space": _default_expose(name)
            if expose_to_space is None
            else expose_to_space,
            "chat_status": chat_status,
            "role_source": role_source
            if role_source is not None
            else ("manual" if role else "none"),
        }

    def load_or_migrate(self, cfg: BridgeConfig) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as e:
                    raise RuntimeError(
                        f"Failed to load {self.path}: {e}"
                    ) from e
                if (
                    not isinstance(raw, dict)
                    or raw.get("schema_version") != 1
                    or not isinstance(raw.get("chats"), dict)
                ):
                    raise RuntimeError(
                        f"Invalid schema in {self.path}; refusing to overwrite"
                    )
                chats: dict[str, dict[str, Any]] = {}
                for cid, entry in raw["chats"].items():
                    if not isinstance(cid, str) or not CHAT_ID_RE.fullmatch(cid):
                        raise RuntimeError(
                            f"Invalid chat_id key in {self.path}: {cid!r}"
                        )
                    if not isinstance(entry, dict):
                        raise RuntimeError(
                            f"Invalid entry for {cid} in {self.path}"
                        )
                    copied = copy.deepcopy(entry)
                    copied["chat_id"] = cid
                    copied.setdefault("name", None)
                    copied.setdefault("mode", "unassigned")
                    copied.setdefault("preset", None)
                    copied.setdefault("avatar", None)
                    copied.setdefault("role", None)
                    copied.setdefault("assignment_source", None)
                    copied.setdefault("name_source", None)
                    copied.setdefault("last_seen_at", None)
                    copied.setdefault("last_blocked_at", None)
                    copied.setdefault("blocked_count", 0)
                    copied.setdefault("scope", "resident")
                    copied.setdefault("sort_order", 0)
                    copied.setdefault("is_default", False)
                    copied.setdefault(
                        "expose_to_space", _default_expose(copied.get("name"))
                    )
                    copied.setdefault("chat_status", "active")
                    copied.setdefault(
                        "role_source", "manual" if copied.get("role") else "none"
                    )
                    chats[cid] = copied
                roles_raw = raw.get("roles") or {}
                if not isinstance(roles_raw, dict):
                    raise RuntimeError(
                        f"Invalid roles in {self.path}; refusing to overwrite"
                    )
                roles: dict[str, dict[str, Any]] = {}
                for rid, rentry in roles_raw.items():
                    if (
                        not isinstance(rid, str)
                        or not ROLE_ID_RE.fullmatch(rid)
                        or not isinstance(rentry, dict)
                    ):
                        raise RuntimeError(
                            f"Invalid role entry in {self.path}: {rid!r}"
                        )
                    rcopied = copy.deepcopy(rentry)
                    rcopied["role_id"] = rid
                    rcopied.setdefault("display_name", rid)
                    rcopied.setdefault("default_voice", None)
                    rcopied.setdefault("default_avatar", None)
                    rcopied.setdefault("active", True)
                    roles[rid] = rcopied
                self._data = {"schema_version": 1, "chats": chats, "roles": roles}
                return

            # 初回移行（chat_residents.json が存在しない場合のみ）
            now_iso = _now_iso()
            chats = {}

            # 1) 音声窓口チャンネルを mode="selected" として移行
            voice_ch = next(
                (c for c in cfg.channels if c.get("id") == cfg.default_channel),
                None,
            ) or next((c for c in cfg.channels if c.get("id") == "voice"), None)
            if isinstance(voice_ch, dict):
                suuid = voice_ch.get("session_uuid")
                if isinstance(suuid, str) and CHAT_ID_RE.fullmatch(suuid.strip()):
                    cid = suuid.strip()
                    label = normalize_name(
                        voice_ch.get("label"), truncate_for_auto=True
                    )
                    chats[cid] = self._make_entry(
                        cid,
                        name=label,
                        mode="selected",
                        preset=None,
                        avatar=None,
                        role=None,
                        assignment_source="migrated",
                        name_source="migrated" if label is not None else None,
                        now_iso=now_iso,
                    )

            # 2) chat_voice_map から ID 形式のエントリのみ移行
            for raw_key, raw_val in (cfg.chat_voice_map or {}).items():
                if not isinstance(raw_key, str) or not CHAT_ID_RE.fullmatch(
                    raw_key.strip()
                ):
                    logger.warning(
                        "Skipping non-ID chat_voice_map key during migration: %r",
                        raw_key,
                    )
                    continue
                if not isinstance(raw_val, dict):
                    continue
                cid = raw_key.strip()
                if cid in chats:
                    # 既に音声窓口等として登録済みなら上書きしない
                    continue
                try:
                    preset = normalize_preset(raw_val.get("preset"))
                except ValueError:
                    preset = None
                if not preset:
                    continue
                try:
                    avatar = normalize_avatar(raw_val.get("avatar"))
                except ValueError:
                    avatar = None
                chats[cid] = self._make_entry(
                    cid,
                    name=None,
                    mode="fixed",
                    preset=preset,
                    avatar=avatar,
                    role=None,
                    assignment_source="migrated",
                    name_source=None,
                    now_iso=now_iso,
                )

            self._data = {"schema_version": 1, "chats": chats, "roles": {}}
            self._save_locked()

    def peek_chat(self, chat_id: Any) -> dict[str, Any] | None:
        """副作用なしでチャット割り当てを引く（未登録ならNone）。

        resolve_for_speak と違い、未登録チャットの自動登録や
        last_seen_at 更新をしない。peer_token の範囲判定用。
        """
        if not isinstance(chat_id, str) or not chat_id.strip():
            return None
        with self._lock:
            entry = self._data["chats"].get(chat_id.strip())
            return dict(entry) if entry is not None else None

    def resolve_for_speak(
        self,
        chat_id: Any,
        chat_name: Any,
        valid_presets: set[str],
        current_preset: str,
    ) -> dict[str, Any]:
        if not isinstance(chat_id, str) or not chat_id.strip():
            return {
                "ok": False,
                "spoken": False,
                "reason": "missing_chat_id",
                "chat_id": None,
                "registered": False,
                "changed": False,
                "message": "chat_id が指定されていないため発話を止めました。",
            }
        cid = chat_id.strip()
        if not CHAT_ID_RE.fullmatch(cid):
            return {
                "ok": False,
                "spoken": False,
                "reason": "invalid_chat_id",
                "chat_id": cid,
                "registered": False,
                "changed": False,
                "message": "chat_id の形式が不正なため発話を止めました。",
            }

        auto_name = normalize_name(chat_name, truncate_for_auto=True)
        now_iso = _now_iso()

        with self._lock:
            chats: dict[str, dict[str, Any]] = self._data["chats"]
            entry = chats.get(cid)
            if entry is None:
                chats[cid] = self._make_entry(
                    cid,
                    name=auto_name,
                    mode="unassigned",
                    preset=None,
                    avatar=None,
                    role=None,
                    assignment_source="auto",
                    name_source="auto" if auto_name is not None else None,
                    now_iso=now_iso,
                    last_seen_at=now_iso,
                    last_blocked_at=now_iso,
                    blocked_count=1,
                )
                self._save_locked()
                return {
                    "ok": False,
                    "spoken": False,
                    "reason": "unassigned",
                    "chat_id": cid,
                    "registered": True,
                    "changed": True,
                    "message": "このチャットは住人未設定のため発話を止めました。アプリまたは /api/chats で割り当ててください。",
                }

            name_filled = False
            prev_seen = entry.get("last_seen_at")
            entry["last_seen_at"] = now_iso
            # last_seen_at だけの更新で毎回ディスク書き込みしない（5分間隔）
            seen_stale = True
            if isinstance(prev_seen, str):
                try:
                    seen_stale = (
                        datetime.fromisoformat(now_iso)
                        - datetime.fromisoformat(prev_seen)
                    ).total_seconds() >= 300
                except ValueError:
                    seen_stale = True
            if (
                entry.get("name") is None
                and auto_name is not None
                and entry.get("name_source") != "app"
            ):
                entry["name"] = auto_name
                entry["name_source"] = "auto"
                entry["updated_at"] = now_iso
                name_filled = True

            mode = entry.get("mode")
            if mode == "unassigned":
                entry["last_blocked_at"] = now_iso
                entry["blocked_count"] = int(entry.get("blocked_count") or 0) + 1
                self._save_locked()
                return {
                    "ok": False,
                    "spoken": False,
                    "reason": "unassigned",
                    "chat_id": cid,
                    "registered": False,
                    "changed": True,
                    "message": "このチャットは住人未設定のため発話を止めました。アプリまたは /api/chats で割り当ててください。",
                }

            if mode == "selected":
                if name_filled or seen_stale:
                    self._save_locked()
                return {
                    "ok": True,
                    "chat_id": cid,
                    "mode": "selected",
                    "preset": current_preset,
                    "avatar": None,
                    "role": entry.get("role"),
                    "changed": name_filled,
                }

            if mode == "fixed":
                preset = entry.get("preset")
                if not isinstance(preset, str) or preset not in valid_presets:
                    entry["last_blocked_at"] = now_iso
                    entry["blocked_count"] = int(entry.get("blocked_count") or 0) + 1
                    self._save_locked()
                    return {
                        "ok": False,
                        "spoken": False,
                        "reason": "invalid_preset",
                        "chat_id": cid,
                        "preset": preset,
                        "registered": False,
                        "changed": True,
                        "message": f"設定されたボイスプリセット '{preset}' が未登録のため発話を止めました。",
                    }
                if name_filled or seen_stale:
                    self._save_locked()
                return {
                    "ok": True,
                    "chat_id": cid,
                    "mode": "fixed",
                    "preset": preset,
                    "avatar": entry.get("avatar"),
                    "role": entry.get("role"),
                    "changed": name_filled,
                }

            # 想定外 mode のフェイルクローズ
            entry["last_blocked_at"] = now_iso
            entry["blocked_count"] = int(entry.get("blocked_count") or 0) + 1
            self._save_locked()
            return {
                "ok": False,
                "spoken": False,
                "reason": "unassigned",
                "chat_id": cid,
                "registered": False,
                "changed": True,
                "message": "このチャットの種別が不正なため発話を止めました。",
            }

    def _role_active(self, role: str | None) -> bool:
        if not role:
            return False
        entry = self._data.get("roles", {}).get(role)
        return bool(entry and entry.get("active", True))

    def _validate_role_and_expose(
        self, *, role: str | None, scope: str, expose: bool, role_touched: bool
    ) -> None:
        """カタログ同期後は未知ロール保存を拒否。公開ONはactiveロールかcommon必須。

        カタログ未同期（空）の間は移行期として従来値を許す。既存の未知値は
        触らなければ保持され、snapshot の role_valid=false で警告対象になる。
        """
        roles = self._data.get("roles", {})
        if role_touched and role is not None and roles and role not in roles:
            raise ValueError("unknown_role")
        if expose and scope != "common" and roles and not self._role_active(role):
            raise ValueError("expose_requires_active_role_or_common")

    def _upsert_locked(
        self,
        chat_id: str,
        patch: dict[str, Any],
        actor: str,
        *,
        valid_presets: set[str] | None = None,
    ) -> dict[str, Any]:
        if actor not in VALID_ACTORS:
            raise ValueError(f"invalid actor: {actor}")
        cid = validate_chat_id(chat_id)

        has_name = "name" in patch
        has_mode = "mode" in patch
        has_preset = "preset" in patch
        has_avatar = "avatar" in patch
        has_role = "role" in patch
        # null値だけのキーは割り当てとみなさない（sourceを立てない）
        has_assignment = any(
            patch.get(k) is not None for k in ("mode", "preset", "avatar", "role")
        )

        norm_name = normalize_name(patch["name"]) if has_name else None
        norm_mode: str | None = None
        if has_mode and patch["mode"] is not None:
            raw_mode = patch["mode"]
            if not isinstance(raw_mode, str) or raw_mode not in VALID_MODES:
                raise ValueError("invalid_mode")
            norm_mode = raw_mode
        norm_preset = normalize_preset(patch["preset"]) if has_preset else None
        norm_avatar = normalize_avatar(patch["avatar"]) if has_avatar else None
        norm_role = normalize_role(patch["role"]) if has_role else None
        meta: dict[str, Any] = {}
        if "scope" in patch and patch["scope"] is not None:
            meta["scope"] = normalize_scope(patch["scope"])
        if "sort_order" in patch and patch["sort_order"] is not None:
            meta["sort_order"] = normalize_sort_order(patch["sort_order"])
        if "is_default" in patch and patch["is_default"] is not None:
            meta["is_default"] = normalize_bool(patch["is_default"], "is_default")
        if "expose_to_space" in patch and patch["expose_to_space"] is not None:
            meta["expose_to_space"] = normalize_bool(
                patch["expose_to_space"], "expose_to_space"
            )
        if "chat_status" in patch and patch["chat_status"] is not None:
            meta["chat_status"] = normalize_chat_status(patch["chat_status"])
        if "role_source" in patch and patch["role_source"] is not None:
            meta["role_source"] = normalize_role_source(patch["role_source"])

        chats: dict[str, dict[str, Any]] = self._data["chats"]
        existing = chats.get(cid)
        now_iso = _now_iso()

        if existing is None:
            mode = norm_mode
            if mode is None:
                mode = "fixed" if norm_preset else "unassigned"
            preset = norm_preset if mode == "fixed" else None
            avatar = norm_avatar if mode == "fixed" else None
            role = norm_role
            if mode == "fixed":
                if not preset:
                    raise ValueError("preset_required_for_fixed")
                if valid_presets is not None and preset not in valid_presets:
                    raise ValueError("invalid_preset")
            self._validate_role_and_expose(
                role=role,
                scope=meta.get("scope", "resident"),
                expose=meta.get("expose_to_space", _default_expose(norm_name)),
                role_touched=has_role,
            )
            entry = self._make_entry(
                cid,
                name=norm_name,
                mode=mode,
                preset=preset,
                avatar=avatar,
                role=role,
                assignment_source=actor if has_assignment else None,
                name_source=actor if has_name and norm_name is not None else None,
                now_iso=now_iso,
                scope=meta.get("scope", "resident"),
                sort_order=meta.get("sort_order", 0),
                is_default=meta.get("is_default", False),
                expose_to_space=meta.get("expose_to_space"),
                chat_status=meta.get("chat_status", "active"),
                role_source=meta.get("role_source"),
            )
            chats[cid] = entry
            if entry["is_default"]:
                self._clear_other_defaults(cid)
            return {
                "chat_id": cid,
                "action": "created",
                "reason": None,
                "changed": True,
                "entry": copy.deepcopy(entry),
            }

        # 既存エントリ更新（ロールバックできるよう先に値を計算・検証してから反映）
        next_name = existing.get("name")
        next_name_source = existing.get("name_source")
        name_changed = False
        name_blocked_by_app = False

        if has_name:
            if actor == "muse" and existing.get("name_source") == "app":
                name_blocked_by_app = True
            else:
                if next_name != norm_name or next_name_source != actor:
                    name_changed = True
                next_name = norm_name
                next_name_source = actor

        next_mode = existing.get("mode", "unassigned")
        next_preset = existing.get("preset")
        next_avatar = existing.get("avatar")
        next_role = existing.get("role")
        next_assignment_source = existing.get("assignment_source")
        next_blocked_count = int(existing.get("blocked_count") or 0)
        next_last_blocked_at = existing.get("last_blocked_at")
        assignment_changed = False
        kept_app_assignment = False
        demote_ignored = False

        if has_assignment:
            if actor == "muse" and existing.get("assignment_source") == "app":
                kept_app_assignment = True
            elif (
                actor == "muse"
                and norm_mode == "unassigned"
                and existing.get("mode") in ("fixed", "selected")
            ):
                demote_ignored = True
            else:
                target_mode = norm_mode if has_mode and norm_mode is not None else next_mode
                if (
                    not has_mode
                    and target_mode == "unassigned"
                    and has_preset
                    and norm_preset is not None
                ):
                    target_mode = "fixed"
                candidate_preset = norm_preset if has_preset else next_preset
                candidate_avatar = norm_avatar if has_avatar else next_avatar
                candidate_role = norm_role if has_role else next_role

                if target_mode == "fixed":
                    if not candidate_preset:
                        raise ValueError("preset_required_for_fixed")
                    if valid_presets is not None and candidate_preset not in valid_presets:
                        raise ValueError("invalid_preset")
                    next_preset = candidate_preset
                    next_avatar = candidate_avatar
                else:
                    next_preset = None
                    next_avatar = None
                if (
                    target_mode != existing.get("mode", "unassigned")
                    or next_preset != existing.get("preset")
                    or next_avatar != existing.get("avatar")
                    or candidate_role != existing.get("role")
                    or existing.get("assignment_source") != actor
                ):
                    assignment_changed = True
                next_mode = target_mode
                next_role = candidate_role
                next_assignment_source = actor
                if next_mode != "unassigned":
                    next_blocked_count = 0
                    next_last_blocked_at = None

        # メタデータ（scope/公開/状態等）は割り当て所有権と独立に反映する。
        # 名前syncでarchived化やcommon化を流せるようにするため。
        next_meta = {
            "scope": existing.get("scope", "resident"),
            "sort_order": existing.get("sort_order", 0),
            "is_default": existing.get("is_default", False),
            "expose_to_space": existing.get(
                "expose_to_space", _default_expose(existing.get("name"))
            ),
            "chat_status": existing.get("chat_status", "active"),
            "role_source": existing.get(
                "role_source", "manual" if existing.get("role") else "none"
            ),
        }
        next_meta.update(meta)
        if has_role and not kept_app_assignment and "role_source" not in meta:
            next_meta["role_source"] = "manual" if next_role else "none"
        if not next_role:
            next_meta["role_source"] = "none"
        meta_changed = any(
            next_meta[k] != existing.get(k) for k in next_meta
        )
        # 公開検証は、公開/範囲/ロールに触れた時だけ行う（既存の移行状態で
        # 名前だけの更新まで弾かない）。
        if meta.keys() & {"expose_to_space", "scope"} or (
            has_role and not kept_app_assignment
        ):
            self._validate_role_and_expose(
                role=next_role,
                scope=next_meta["scope"],
                expose=bool(next_meta["expose_to_space"]),
                role_touched=has_role and not kept_app_assignment,
            )

        changed = name_changed or assignment_changed or meta_changed
        if changed:
            existing["name"] = next_name
            existing["name_source"] = next_name_source
            existing["mode"] = next_mode
            existing["preset"] = next_preset
            existing["avatar"] = next_avatar
            existing["role"] = next_role
            existing["assignment_source"] = next_assignment_source
            existing["blocked_count"] = next_blocked_count
            existing["last_blocked_at"] = next_last_blocked_at
            existing.update(next_meta)
            existing["updated_at"] = now_iso
            if existing.get("is_default"):
                self._clear_other_defaults(cid)

        if kept_app_assignment:
            action = "kept_app"
            reason: str | None = "assignment_owned_by_app"
        elif assignment_changed or meta_changed:
            action = "updated"
            reason = None
        elif name_changed:
            action = "name_updated"
            reason = "demote_to_unassigned_ignored" if demote_ignored else None
        elif demote_ignored:
            action = "skipped"
            reason = "demote_to_unassigned_ignored"
        elif name_blocked_by_app:
            action = "kept_app"
            reason = "name_owned_by_app"
        else:
            action = "skipped"
            reason = "no_changes"

        return {
            "chat_id": cid,
            "action": action,
            "reason": reason,
            "changed": changed,
            "entry": copy.deepcopy(existing),
        }

    def _clear_other_defaults(self, keep_chat_id: str) -> None:
        for cid, entry in self._data["chats"].items():
            if cid != keep_chat_id and entry.get("is_default"):
                entry["is_default"] = False

    def sync_roles(
        self, items: list[dict[str, Any]], *, force: bool = False
    ) -> dict[str, Any]:
        """ロールカタログ同期（Muse専用経路から呼ぶ）。

        全件を正として upsert し、載っていない既存ロールは物理削除せず
        active=false にする。空配列・active大幅減は force 無しでは中断。
        """
        if not items:
            raise ValueError("empty_role_catalog")
        normalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in items:
            rid = item.get("role_id")
            if not isinstance(rid, str) or not ROLE_ID_RE.fullmatch(rid.strip()):
                raise ValueError("invalid_role_id")
            rid = rid.strip()
            if rid in seen:
                raise ValueError("duplicate_role_id")
            seen.add(rid)
            display = normalize_name(item.get("display_name"))
            if display is None:
                raise ValueError("display_name_required")
            normalized.append(
                {
                    "role_id": rid,
                    "display_name": display,
                    "default_voice": normalize_preset(item.get("default_voice")),
                    "default_avatar": normalize_avatar(item.get("default_avatar")),
                    "active": normalize_bool(item.get("active", True), "active"),
                }
            )
        with self._lock:
            roles: dict[str, dict[str, Any]] = self._data.setdefault("roles", {})
            existing_active = sum(1 for r in roles.values() if r.get("active", True))
            new_active = sum(1 for r in normalized if r["active"])
            if (
                not force
                and existing_active >= 2
                and new_active * 2 < existing_active
            ):
                raise ValueError("role_catalog_shrink_requires_force")
            changed = False
            now_iso = _now_iso()
            for entry in normalized:
                prev = roles.get(entry["role_id"])
                merged = {**entry, "updated_at": now_iso}
                if prev is None or any(
                    prev.get(k) != merged[k]
                    for k in ("display_name", "default_voice", "default_avatar", "active")
                ):
                    roles[entry["role_id"]] = merged
                    changed = True
            deactivated = 0
            for rid, entry in roles.items():
                if rid not in seen and entry.get("active", True):
                    entry["active"] = False
                    entry["updated_at"] = now_iso
                    deactivated += 1
                    changed = True
            if changed:
                self._save_locked()
            return {
                "ok": True,
                "changed": changed,
                "roles": self.roles_snapshot(),
                "active_count": sum(
                    1 for r in roles.values() if r.get("active", True)
                ),
                "deactivated": deactivated,
            }

    def roles_snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                copy.deepcopy(r)
                for r in sorted(
                    self._data.get("roles", {}).values(),
                    key=lambda r: (not r.get("active", True), r["role_id"]),
                )
            ]

    def role_default_voice(self, role_id: str | None) -> str | None:
        with self._lock:
            entry = self._data.get("roles", {}).get(role_id or "")
            if entry and entry.get("active", True):
                voice = entry.get("default_voice")
                return voice if isinstance(voice, str) else None
            return None

    def _space_visible(self, entry: dict[str, Any]) -> bool:
        if not entry.get("expose_to_space", _default_expose(entry.get("name"))):
            return False
        if entry.get("chat_status", "active") != "active":
            return False
        if entry.get("scope", "resident") == "common":
            return True
        roles = self._data.get("roles", {})
        if not roles:  # カタログ未同期の移行期
            return bool(entry.get("role"))
        return self._role_active(entry.get("role"))

    def space_snapshot(self) -> dict[str, Any]:
        """スペース限定トークン向け最小列（公開・activeのみ）。"""
        with self._lock:
            chats = [
                {
                    "chat_id": e["chat_id"],
                    "name": e.get("name"),
                    "role": e.get("role"),
                    "scope": e.get("scope", "resident"),
                    "sort_order": e.get("sort_order", 0),
                    "is_default": bool(e.get("is_default", False)),
                }
                for e in self._data["chats"].values()
                if self._space_visible(e)
            ]
            chats.sort(
                key=lambda c: (c["sort_order"], (c["name"] or "").lower(), c["chat_id"])
            )
            roles = [
                {
                    "role_id": r["role_id"],
                    "display_name": r.get("display_name"),
                    "default_voice": r.get("default_voice"),
                    "default_avatar": r.get("default_avatar"),
                }
                for r in self.roles_snapshot()
                if r.get("active", True)
            ]
            return {"schema_version": 1, "chats": chats, "roles": roles}

    def space_talk_guard(self, chat_id: str) -> tuple[int, str] | None:
        """スペース経由talkの宛先検査。Noneなら可、(status, 日本語)なら拒否。"""
        with self._lock:
            entry = self._data["chats"].get(chat_id)
            if entry is None or not entry.get(
                "expose_to_space", _default_expose(entry.get("name") if entry else None)
            ):
                return (409, "この話題は街に公開されていないため送信できません。話題を選び直してください。")
            if entry.get("chat_status", "active") != "active":
                return (410, "この話題のチャットはアーカイブ済みか見つからないため送信できません。話題を選び直してください。")
            if not self._space_visible(entry):
                return (409, "この話題は住人が未設定のため送信できません。話題を選び直してください。")
            return None

    def space_visible_chat_ids(self) -> set[str]:
        with self._lock:
            return {
                cid
                for cid, e in self._data["chats"].items()
                if self._space_visible(e)
            }

    def upsert_chat(
        self,
        chat_id: str,
        patch: dict[str, Any],
        actor: str,
        *,
        valid_presets: set[str] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            res = self._upsert_locked(
                chat_id, patch, actor, valid_presets=valid_presets
            )
            if res["changed"]:
                self._save_locked()
            return res

    def sync_chats(
        self,
        items: list[dict[str, Any]],
        *,
        valid_presets: set[str] | None = None,
        restrict_role: str | None = None,
    ) -> dict[str, Any]:
        """チャット一覧sync（upsertのみ。含まれない既存登録は消さない）。

        restrict_role 指定時（peer_token経由）は、そのロールのエントリだけを
        受け付ける。全件を先に検証し、他ロールエントリの混入・他ロール既存
        登録の上書きは PermissionError で全体を拒否する（部分適用なし）。
        適用中のエラーも全体をロールバックして ValueError にする。
        メタデータ（scope/is_default/expose_to_space等）は peer 経由では
        受け付けず、name/mode/preset/avatar/role だけを反映する
        （is_default の他エントリ解除など sync 外への副作用を防ぐ）。
        """
        summary = {
            "created": 0,
            "updated": 0,
            "name_updated": 0,
            "kept_app": 0,
            "skipped": 0,
            "error": 0,
        }
        results: list[dict[str, Any]] = []
        any_changed = False

        with self._lock:
            backup: dict[str, Any] | None = None
            if restrict_role is not None:
                # 全件検証を先に行う（1件でも範囲外なら何も適用しない）
                for item in items:
                    if item.get("role") != restrict_role:
                        raise PermissionError(
                            f"peer sync may only register role={restrict_role}"
                        )
                    cid = validate_chat_id(item.get("chat_id"))
                    existing = self._data["chats"].get(cid)
                    # 役割未設定（None）の既存登録も引き取らせない。
                    # 未設定は社長側の新規チャットが割当待ちの状態であり、
                    # 課長側チャットは表に無い状態から新規登録される。
                    if existing is not None and existing.get("role") != restrict_role:
                        raise PermissionError(
                            "peer sync may not overwrite another role's chat"
                        )
                backup = copy.deepcopy(self._data)
            for item in items:
                raw_cid = item.get("chat_id")
                patch = {k: v for k, v in item.items() if k != "chat_id"}
                if restrict_role is not None:
                    patch = {
                        k: v
                        for k, v in patch.items()
                        if k in ("name", "mode", "preset", "avatar", "role")
                    }
                try:
                    res = self._upsert_locked(
                        raw_cid,  # type: ignore[arg-type]
                        patch,
                        actor="muse",
                        valid_presets=valid_presets,
                    )
                    action = res["action"]
                    summary[action] = summary.get(action, 0) + 1
                    if res["changed"]:
                        any_changed = True
                    results.append(
                        {
                            "chat_id": res["chat_id"],
                            "action": action,
                            "reason": res["reason"],
                        }
                    )
                except ValueError as e:
                    summary["error"] += 1
                    results.append(
                        {
                            "chat_id": raw_cid if isinstance(raw_cid, str) else None,
                            "action": "error",
                            "reason": str(e),
                        }
                    )
            if backup is not None and summary["error"]:
                # peer経由は全体をロールバックし、部分適用を残さない
                self._data = backup
                reasons = [
                    r["reason"] for r in results if r["action"] == "error"
                ]
                raise ValueError(
                    "peer sync rejected: " + ", ".join(str(r) for r in reasons)
                )
            if any_changed:
                self._save_locked()
            unassigned_count = sum(
                1
                for e in self._data["chats"].values()
                if e.get("mode") == "unassigned"
            )

        return {
            "ok": True,
            "changed": any_changed,
            "summary": summary,
            "results": results,
            "unassigned_count": unassigned_count,
        }

    def delete_chat(self, chat_id: str) -> bool:
        cid = validate_chat_id(chat_id)
        with self._lock:
            chats: dict[str, dict[str, Any]] = self._data["chats"]
            if cid not in chats:
                return False
            del chats[cid]
            self._save_locked()
            return True

    def snapshot(self, valid_presets: set[str] | None = None) -> dict[str, Any]:
        with self._lock:
            entries: list[dict[str, Any]] = []
            unassigned_count = 0
            for entry in self._data["chats"].values():
                copied = copy.deepcopy(entry)
                mode = copied.get("mode")
                if mode == "unassigned":
                    unassigned_count += 1
                if valid_presets is None or mode != "fixed":
                    copied["preset_valid"] = True
                else:
                    copied["preset_valid"] = copied.get("preset") in valid_presets
                role = copied.get("role")
                copied["role_valid"] = (
                    True
                    if role is None
                    else role in self._data.get("roles", {})
                    and bool(
                        self._data["roles"][role].get("active", True)
                    )
                )
                entries.append(copied)
            return {
                "schema_version": 1,
                "unassigned_count": unassigned_count,
                "chats": entries,
                "roles": self.roles_snapshot(),
            }
