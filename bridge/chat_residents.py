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


class ChatResidentStore:
    """チャット住人対応表（bridge/chat_residents.json）の一元ストア。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path: Path = path or CHAT_RESIDENTS_PATH
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {"schema_version": 1, "chats": {}}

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
                    chats[cid] = copied
                self._data = {"schema_version": 1, "chats": chats}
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

            self._data = {"schema_version": 1, "chats": chats}
            self._save_locked()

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
            )
            chats[cid] = entry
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

        changed = name_changed or assignment_changed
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
            existing["updated_at"] = now_iso

        if kept_app_assignment:
            action = "kept_app"
            reason: str | None = "assignment_owned_by_app"
        elif assignment_changed:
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
    ) -> dict[str, Any]:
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
            for item in items:
                raw_cid = item.get("chat_id")
                patch = {k: v for k, v in item.items() if k != "chat_id"}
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
                entries.append(copied)
            return {
                "schema_version": 1,
                "unassigned_count": unassigned_count,
                "chats": entries,
            }
