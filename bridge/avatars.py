"""アバターパッケージの宣言読み込みと配信用マニフェスト生成。

棲み分け:
- モーションID（salute / wave 等）は共通の語彙。フレーム素材は
  キャラクター固有なので、アバターパッケージ側に置く。
- アバターは avatar.json で「使えるモーション」を宣言する。
  宣言に無いモーションは引かず、fallbacks を辿って代替する。
  代替も無ければ None（何も再生しない）。
- 新規アバター追加 = public/avatars/<id>/ に avatar.json と素材を置く。
  モーションセット追加 = そのアバターの motions に項目を足す。
  スマホは GitHub ではなくこのブリッジからパッケージを取得する。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from config import DIST_DIR, PUBLIC_DIR

AVATAR_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
STATE_PATH = Path(__file__).resolve().parent / "avatar_state.json"


def _avatars_root() -> Path | None:
    # ビルド済み dist を優先し、無ければ public を直接配信する
    for base in (DIST_DIR, PUBLIC_DIR):
        root = base / "avatars"
        if root.is_dir():
            return root
    return None


def _load_declaration(avatar_dir: Path) -> dict[str, Any] | None:
    path = avatar_dir / "avatar.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    avatar_id = data.get("id")
    if not isinstance(avatar_id, str) or not AVATAR_ID_RE.fullmatch(avatar_id):
        return None
    if avatar_id != avatar_dir.name:
        return None
    motions = data.get("motions")
    if not isinstance(motions, dict):
        motions = {}
    # frames が空・不正なモーションは宣言から落とし、フォールバックに回す。
    # kind="cubism" のモーションは frames の代わりに cubismIndex を持つ。
    def _valid_motion(m: Any) -> bool:
        if not isinstance(m, dict):
            return False
        if isinstance(m.get("cubismIndex"), int) and not isinstance(
            m.get("cubismIndex"), bool
        ):
            return m["cubismIndex"] >= 0
        frames = m.get("frames")
        return (
            isinstance(frames, list)
            and bool(frames)
            and all(isinstance(f, dict) and isinstance(f.get("file"), str) for f in frames)
        )

    data["motions"] = {mid: m for mid, m in motions.items() if _valid_motion(m)}
    fallbacks = data.get("fallbacks")
    data["fallbacks"] = fallbacks if isinstance(fallbacks, dict) else {}
    # 表情ファイルのタグID→表情名（文字列）または {name, label, description}。
    # 不正な項目は落とす（タグ辞書の自動取り込み対象はキーだけ）
    expressions = data.get("expressions")
    def _valid_expression(v: Any) -> bool:
        if isinstance(v, str):
            return bool(v)
        return isinstance(v, dict) and isinstance(v.get("name"), str) and bool(v["name"])
    data["expressions"] = (
        {k: v for k, v in expressions.items()
         if isinstance(k, str) and k and _valid_expression(v)}
        if isinstance(expressions, dict)
        else {}
    )
    # ニュートラル表情は expressions 内のキーを指す場合だけ残す
    neutral = data.get("neutralExpression")
    if not (isinstance(neutral, str) and neutral in data["expressions"]):
        data.pop("neutralExpression", None)
    return data


def list_avatars() -> list[dict[str, Any]]:
    root = _avatars_root()
    if root is None:
        return []
    result = []
    for child in sorted(root.iterdir()):
        if child.is_symlink() or not child.is_dir():
            continue
        decl = _load_declaration(child)
        if decl is None:
            continue
        result.append(
            {
                "id": decl["id"],
                "label": decl.get("label", decl["id"]),
                "motions": sorted(decl["motions"].keys()),
                "fallbacks": decl["fallbacks"],
                "expressions": sorted(decl["expressions"].keys()),
            }
        )
    return result


_declared_ids_cache: tuple[tuple, list[str], list[str]] | None = None


def _declarations_stamp() -> tuple:
    """宣言ファイル群の変更検知用スタンプ（パスとmtime）。"""
    root = _avatars_root()
    if root is None:
        return ()
    stamp = []
    for child in sorted(root.iterdir()):
        path = child / "avatar.json"
        try:
            st = path.stat()
            stamp.append((str(path), st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    return tuple(stamp)


def _declared_ids() -> tuple[list[str], list[str]]:
    global _declared_ids_cache
    stamp = _declarations_stamp()
    if _declared_ids_cache is not None and _declared_ids_cache[0] == stamp:
        return list(_declared_ids_cache[1]), list(_declared_ids_cache[2])
    motion_ids: set[str] = set()
    expression_ids: set[str] = set()
    for avatar in list_avatars():
        motion_ids.update(avatar.get("motions") or ())
        expression_ids.update(avatar.get("expressions") or ())
    motions = sorted(motion_ids)
    expressions = sorted(expression_ids)
    _declared_ids_cache = (stamp, motions, expressions)
    return list(motions), list(expressions)


def declared_motion_ids() -> list[str]:
    """全アバター宣言のモーションID一覧（タグ辞書の自動取り込み用）。

    text_splitter の extra_motion_ids に渡す。宣言が読めなければ空。
    発話ごとに呼ばれるため、宣言ファイルのmtimeが変わるまでキャッシュする。
    """
    return _declared_ids()[0]


def declared_expression_ids() -> list[str]:
    """全アバター宣言の表情タグID一覧（zunda-exp-angry 等の自動取り込み用）。"""
    return _declared_ids()[1]


def get_avatar(avatar_id: str) -> tuple[Path, dict[str, Any]] | None:
    if not AVATAR_ID_RE.fullmatch(avatar_id):
        return None
    root = _avatars_root()
    if root is None:
        return None
    avatar_dir = root / avatar_id
    if avatar_dir.is_symlink() or not avatar_dir.is_dir():
        return None
    decl = _load_declaration(avatar_dir)
    if decl is None:
        return None
    return avatar_dir, decl


import threading as _threading

_sha256_cache: dict[tuple[str, int, int], str] = {}
_sha256_cache_lock = _threading.Lock()


def _cached_file_sha256(resolved: Path) -> tuple[int, str]:
    """(path, mtime_ns, size) スタンプでSHA-256をメモリキャッシュする。"""
    for _ in range(2):
        st = resolved.stat()
        key = (str(resolved), st.st_mtime_ns, st.st_size)
        with _sha256_cache_lock:
            cached = _sha256_cache.get(key)
        if cached is not None:
            return st.st_size, cached
        digest = hashlib.sha256()
        with resolved.open("rb") as fh:
            for chunk in iter(lambda: fh.read(64 * 1024), b""):
                digest.update(chunk)
        hexdigest = digest.hexdigest()
        st_after = resolved.stat()
        if (st_after.st_mtime_ns, st_after.st_size) != (st.st_mtime_ns, st.st_size):
            continue
        with _sha256_cache_lock:
            _sha256_cache[key] = hexdigest
        return st.st_size, hexdigest
    st = resolved.stat()
    digest = hashlib.sha256()
    with resolved.open("rb") as fh:
        for chunk in iter(lambda: fh.read(64 * 1024), b""):
            digest.update(chunk)
    return st.st_size, digest.hexdigest()


def package_manifest(avatar_dir: Path, decl: dict[str, Any]) -> dict[str, Any]:
    """ダウンロード用ファイル一覧（相対パス・サイズ・SHA-256）。

    シンボリックリンク経由でパッケージ外のファイルを配信しないよう、
    リンク自体と、解決先が avatar_dir の外に出るものは除外する。
    ハッシュはチャンク読みで計算し、全量をメモリに載せない。
    呼び出し側はイベントループを塞がないよう別スレッドで実行すること。
    """
    root = avatar_dir.resolve()
    files = []
    for path in sorted(avatar_dir.rglob("*")):
        if path.is_symlink() or not path.is_file() or path.name == "package.json":
            continue
        resolved = path.resolve()
        if root not in resolved.parents:
            continue
        size, sha256 = _cached_file_sha256(resolved)
        files.append(
            {
                "path": path.relative_to(avatar_dir).as_posix(),
                "size": size,
                "sha256": sha256,
            }
        )
    return {
        "id": decl["id"],
        "label": decl.get("label", decl["id"]),
        "motions": sorted(decl["motions"].keys()),
        "fallbacks": decl["fallbacks"],
        "declaration": decl,
        "files": files,
        "total_size": sum(f["size"] for f in files),
    }


def resolve_motion(decl: dict[str, Any], motion_id: str) -> str | None:
    """宣言にあるモーションだけを返し、無ければ fallbacks を辿る。"""
    motions = decl.get("motions", {})
    fallbacks = decl.get("fallbacks", {})
    seen: set[str] = set()
    current: str | None = motion_id
    while current and current not in seen:
        if current in motions:
            return current
        seen.add(current)
        nxt = fallbacks.get(current)
        current = nxt if isinstance(nxt, str) else None
    return None


def resolve_avatar_file(avatar_dir: Path, rel_path: str) -> Path | None:
    target = (avatar_dir / rel_path).resolve()
    root = avatar_dir.resolve()
    if root not in target.parents and target != root:
        return None
    if not target.is_file():
        return None
    return target


def _read_saved_current() -> str | None:
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(data, dict) and isinstance(data.get("current"), str):
        return data["current"]
    return None


def avatars_payload() -> dict[str, Any]:
    """一覧と現在のアバターを1回の走査で返す。"""
    avatars = list_avatars()
    saved = _read_saved_current()
    ids = {a["id"] for a in avatars}
    current = saved if saved in ids else (avatars[0]["id"] if avatars else None)
    return {"current": current, "avatars": avatars}


def load_current_avatar() -> str | None:
    return avatars_payload()["current"]


def save_current_avatar(avatar_id: str) -> bool:
    if get_avatar(avatar_id) is None:
        return False
    # 固定 tmp パスだと同時書込みで衝突するため、一意な一時ファイルを使う
    fd, tmp_name = tempfile.mkstemp(
        dir=STATE_PATH.parent, prefix=".avatar_state-", suffix=".tmp"
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"current": avatar_id}, ensure_ascii=False))
        tmp.replace(STATE_PATH)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return True
