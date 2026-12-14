from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Any

_VALID_LEVELS = frozenset({"L1", "L2", "L3"})
_VALID_DECISIONS = frozenset({"approve", "reject"})
_VALID_VIA = frozenset({"voice", "tap"})
_TTL_SECONDS = 60.0
_CLEANUP_SECONDS = 600.0
_MAX_L2_ATTEMPTS = 3


class ApprovalRegistry:
    def __init__(self, log_path: Path | None = None) -> None:
        self._log_path = log_path
        self._lock = threading.Lock()
        self._entries: dict[str, dict[str, Any]] = {}

    def create(self, title: str, detail: str, level: str) -> dict[str, Any]:
        if level not in _VALID_LEVELS:
            raise ValueError(f"Invalid level: {level!r}")

        now = time.time()
        approval_id = uuid.uuid4().hex[:12]
        code = f"{secrets.randbelow(10000):04d}"
        code_salt = secrets.token_hex(16)
        code_hash = self._hash_code(code, code_salt)
        expires_at = now + _TTL_SECONDS

        entry: dict[str, Any] = {
            "id": approval_id,
            "title": title,
            "detail": detail,
            "level": level,
            "code_hash": code_hash,
            "code_salt": code_salt,
            "expires_at": expires_at,
            "status": "pending",
            "attempts": 0,
            "resolved_at": None,
        }

        with self._lock:
            self._cleanup_locked(now)
            self._entries[approval_id] = entry
            self._write_audit_locked(
                ts=now,
                entry=entry,
                event="create",
                via=None,
            )

        return {
            "id": approval_id,
            "title": title,
            "detail": detail,
            "level": level,
            "code": code,
            "expires_at": expires_at,
            "status": "pending",
        }

    def get(self, approval_id: str) -> dict[str, Any] | None:
        now = time.time()
        with self._lock:
            entry = self._entries.get(approval_id)
            if entry is None:
                return None
            self._expire_if_needed_locked(entry, now)
            return self._public_view(entry)

    def respond(
        self,
        approval_id: str,
        decision: str,
        code: str | None = None,
        via: str = "voice",
    ) -> tuple[dict[str, Any], int]:
        if decision not in _VALID_DECISIONS:
            return {
                "id": approval_id,
                "status": "invalid_decision",
                "level": None,
                "via": via,
            }, 400
        if via not in _VALID_VIA:
            return {
                "id": approval_id,
                "status": "invalid_via",
                "level": None,
                "via": via,
            }, 400

        now = time.time()
        with self._lock:
            entry = self._entries.get(approval_id)
            if entry is None:
                return {
                    "id": approval_id,
                    "status": "not_found",
                    "level": None,
                    "via": via,
                }, 404

            self._expire_if_needed_locked(entry, now)

            if entry["status"] == "expired":
                return self._response_view(entry, via), 410

            if entry["status"] != "pending":
                return self._response_view(entry, via), 409

            if decision == "reject":
                entry["status"] = "rejected"
                entry["resolved_at"] = now
                self._write_audit_locked(ts=now, entry=entry, event="reject", via=via)
                return self._response_view(entry, via), 200

            level = entry["level"]
            if level == "L3" and via == "voice":
                self._write_audit_locked(ts=now, entry=entry, event="deny_voice_l3", via=via)
                return self._response_view(entry, via), 403

            if level == "L2":
                candidate_hash = (
                    self._hash_code(code, entry.get("code_salt", ""))
                    if isinstance(code, str)
                    else ""
                )
                if not hmac.compare_digest(candidate_hash, entry["code_hash"]):
                    entry["attempts"] += 1
                    if entry["attempts"] >= _MAX_L2_ATTEMPTS:
                        entry["status"] = "rejected"
                        entry["resolved_at"] = now
                        self._write_audit_locked(
                            ts=now,
                            entry=entry,
                            event="reject_max_attempts",
                            via=via,
                        )
                        return self._response_view(entry, via), 409
                    self._write_audit_locked(
                        ts=now,
                        entry=entry,
                        event="deny_invalid_code",
                        via=via,
                    )
                    return self._response_view(entry, via), 403

            entry["status"] = "approved"
            entry["resolved_at"] = now
            self._write_audit_locked(ts=now, entry=entry, event="approve", via=via)
            return self._response_view(entry, via), 200

    @staticmethod
    def _hash_code(code: str, salt: str = "") -> str:
        return hashlib.sha256(f"{salt}:{code}".encode("utf-8")).hexdigest()

    @staticmethod
    def _public_view(entry: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": entry["id"],
            "title": entry["title"],
            "detail": entry["detail"],
            "level": entry["level"],
            "expires_at": entry["expires_at"],
            "status": entry["status"],
        }

    @staticmethod
    def _response_view(entry: dict[str, Any], via: str) -> dict[str, Any]:
        return {
            "id": entry["id"],
            "status": entry["status"],
            "level": entry["level"],
            "via": via,
        }

    def _expire_if_needed_locked(self, entry: dict[str, Any], now: float) -> None:
        if entry["status"] == "pending" and now >= entry["expires_at"]:
            entry["status"] = "expired"
            entry["resolved_at"] = now
            self._write_audit_locked(ts=now, entry=entry, event="expire", via=None)

    def _cleanup_locked(self, now: float) -> None:
        expired_ids: list[str] = []
        for approval_id, entry in self._entries.items():
            self._expire_if_needed_locked(entry, now)
            resolved_at = entry["resolved_at"]
            if resolved_at is not None and (now - resolved_at) >= _CLEANUP_SECONDS:
                expired_ids.append(approval_id)
        for approval_id in expired_ids:
            del self._entries[approval_id]

    def _write_audit_locked(
        self,
        *,
        ts: float,
        entry: dict[str, Any],
        event: str,
        via: str | None,
    ) -> None:
        if self._log_path is None:
            return
        record = {
            "ts": ts,
            "id": entry["id"],
            "level": entry["level"],
            "title": entry["title"],
            "event": event,
            "via": via,
            "code_hash": entry["code_hash"],
        }
        try:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception:
            pass
