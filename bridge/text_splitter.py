from __future__ import annotations

import re
from dataclasses import dataclass

EXPRESSION_MAP = {
    "smile": "smile",
    "laugh": "laugh",
    "angry": "angry",
    "sad": "sad",
    "surprised": "surprised",
    "nervous": "nervous",
    "relieved": "relieved",
    "shy": "shy",
    "normal": "normal",
}

MOTION_MAP = {
    "nod": "Nod",
    "shake": "Shake",
    "tilt": "Tilt",
    "flinch": "Flinch",
    "bounce": "Bounce",
    "droop": "Droop",
}

# アバターのモーションプリセットID（avatar.json の motions 宣言と同名）。
# ビューア側は model.motions に無い motion を avatarMotions.play() へ渡すため、
# プリセットIDはそのままの文字列で送る。
# 宣言にあるモーションIDは呼び出し側（main.py）が avatar.json から集めて
# extra_motion_ids で渡すため、アバター追加時の手作業登録は不要。
# ここの固定一覧は宣言が読めない場合のフォールバック。
PRESET_MOTION_IDS = (
    "peace-chest",
    "point-front",
    "thumbs-up",
    "thinking",
    "clasped",
    "guts",
    "wave",
    "double-peace",
    "salute",
    "stretch",
)
MOTION_MAP.update({preset_id: preset_id for preset_id in PRESET_MOTION_IDS})

HAND_MAP = {
    "point": "point",
    "fist": "fist",
    "peace": "peace",
    "open": "open",
    "normal": "normal",
}

POSE_MAP = {
    "crossed": "crossed",
    "hips": "hips",
    "normal": "normal",
}

TAG_RE = re.compile(r"\[([^\[\]]+)\]")
CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```")
MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
URL_RE = re.compile(r"(https?://\S+|www\.\S+)")
INLINE_CODE_RE = re.compile(r"`([^`]*)`")
CODE_SPAN_RE = re.compile(r"```[\s\S]*?```|``[\s\S]*?``|`[^`\n]*`")
PARENS_RE = re.compile(r"（[^（）]*）|\([^()]*\)")
QUOTES_RE = re.compile(r"[「」『』]")
NUMBER_COMMA_RE = re.compile(r"(?<=\d),(?=\d{3}\b)")
LONG_ASCII_RE = re.compile(r"\b[A-Za-z0-9_-]{10,}\b")
MD_SYMBOL_RE = re.compile(r"(^|\n)\s*[#>*\-]+\s+|\*{1,3}|_{1,2}|[|*_~^/\\]")
EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002700-\U000027BF"
    "\U00002600-\U000026FF"
    "]+",
    flags=re.UNICODE,
)


@dataclass
class UtteranceChunk:
    display_text: str
    speech_text: str
    expression: str | None = None
    motion: str | None = None
    handL: str | None = None
    handR: str | None = None
    pose: str | None = None


MOTION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def _motion_map(extra_motion_ids=None) -> dict[str, str]:
    """固定辞書に、avatar.json 宣言由来のモーションIDを足した辞書。

    宣言IDはそのままの文字列で送る（ビューア側 avatarMotions.play が
    宣言と照合する）。不正なIDと既存キーの上書きはしない。
    """
    if not extra_motion_ids:
        return MOTION_MAP
    merged = dict(MOTION_MAP)
    for mid in extra_motion_ids:
        if isinstance(mid, str):
            original = mid.strip()
            # タグ側は小文字化して引くが、ビューアの宣言照合は
            # 大文字小文字を区別するため、値は宣言の表記のまま送る
            if MOTION_ID_RE.fullmatch(original):
                merged.setdefault(original.lower(), original)
    return merged


def _expression_map(extra_expression_ids=None) -> dict[str, str]:
    """固定の表情辞書に、avatar.json 宣言由来の表情タグIDを足した辞書。

    ずんだもんの zunda-exp-angry 等、表情ファイル直指定タグ用。
    不正なIDと既存キーの上書きはしない。
    """
    if not extra_expression_ids:
        return EXPRESSION_MAP
    merged = dict(EXPRESSION_MAP)
    for eid in extra_expression_ids:
        if isinstance(eid, str):
            original = eid.strip()
            if MOTION_ID_RE.fullmatch(original):
                merged.setdefault(original.lower(), original)
    return merged


def parse_tags(
    raw: str,
    extra_motion_ids=None,
    extra_expression_ids=None,
    *,
    motion_map=None,
    expression_map=None,
) -> tuple[dict[str, str | None], str]:
    if motion_map is None:
        motion_map = _motion_map(extra_motion_ids)
    if expression_map is None:
        expression_map = _expression_map(extra_expression_ids)
    extracted: dict[str, str | None] = {
        "expression": None,
        "motion": None,
        "handL": None,
        "handR": None,
        "pose": None,
    }

    def _consume(match: re.Match[str]) -> str:
        # 未知タグは本文として保持する（既知のモーション/表情タグのみ抽出）
        if not _is_known_tag(match.group(1), motion_map, expression_map):
            return match.group(0)
        inner = match.group(1).strip()
        # Markdownリンク等の誤爆防止: URLや長文括弧でなくタグっぽい時のみ抽出
        tokens = [t.strip() for t in re.split(r"[:,\s]+", inner) if t.strip()]
        for tok in tokens:
            low = tok.lower()
            if "=" in low:
                k, v = low.split("=", 1)
                if k in ("expr", "expression") and v in expression_map:
                    extracted["expression"] = expression_map[v]
                elif k == "motion" and v in motion_map:
                    extracted["motion"] = motion_map[v]
                elif k in ("handl", "hand_l") and v in HAND_MAP:
                    extracted["handL"] = HAND_MAP[v]
                elif k in ("handr", "hand_r") and v in HAND_MAP:
                    extracted["handR"] = HAND_MAP[v]
                elif k == "pose" and v in POSE_MAP:
                    extracted["pose"] = POSE_MAP[v]
                continue

            if low in expression_map:
                extracted["expression"] = expression_map[low]
            elif low in motion_map:
                extracted["motion"] = motion_map[low]
            elif low in POSE_MAP:
                extracted["pose"] = POSE_MAP[low]
            elif low in HAND_MAP:
                if low == "normal":
                    extracted["handL"] = "normal"
                    extracted["handR"] = "normal"
                else:
                    extracted["handR"] = HAND_MAP[low]
        return ""

    # コードスパン/ブロック内はタグとして扱わないよう保護する
    protected_parts: list[str] = []

    def _protect(m: re.Match[str]) -> str:
        protected_parts.append(m.group(0))
        return f"\x00{len(protected_parts) - 1}\x00"

    protected_code = CODE_SPAN_RE.sub(_protect, raw)
    # [text](url) を先に壊さないよう Markdown リンクは除外してタグだけ処理
    protected = MD_LINK_RE.sub(lambda m: f"__MDLINK__{m.group(1)}__URL__", protected_code)
    cleaned = TAG_RE.sub(_consume, protected)
    # 復元は display 用だけ別途元文字列からやるため、ここではタグ除去済み本文だけ返す
    cleaned = cleaned.replace("__MDLINK__", "").replace("__URL__", "").strip()
    for idx, part in enumerate(protected_parts):
        cleaned = cleaned.replace(f"\x00{idx}\x00", part)
    return extracted, cleaned.strip()


def _is_known_tag(
    inner: str, motion_map: dict[str, str], expression_map: dict[str, str]
) -> bool:
    tokens = [t.strip() for t in re.split(r"[:,\s]+", inner) if t.strip()]
    for tok in tokens:
        low = tok.lower()
        if "=" in low:
            k, v = low.split("=", 1)
            if k in ("expr", "expression") and v in expression_map:
                return True
            if k == "motion" and v in motion_map:
                return True
            if k in ("handl", "hand_l") and v in HAND_MAP:
                return True
            if k in ("handr", "hand_r") and v in HAND_MAP:
                return True
            if k == "pose" and v in POSE_MAP:
                return True
            continue
        if (
            low in expression_map
            or low in motion_map
            or low in POSE_MAP
            or low in HAND_MAP
        ):
            return True
    return False


def _code_spans(text: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in CODE_SPAN_RE.finditer(text)]


def strip_tags_keep_markdown(
    raw: str, motion_map=None, expression_map=None
) -> str:
    if motion_map is None:
        motion_map = _motion_map()
    if expression_map is None:
        expression_map = _expression_map()
    # コードスパン/ブロック内はタグとして扱わないよう保護する
    protected_parts: list[str] = []

    def _protect(m: re.Match[str]) -> str:
        protected_parts.append(m.group(0))
        return f"\x00{len(protected_parts) - 1}\x00"

    protected = CODE_SPAN_RE.sub(_protect, raw)

    def _only_known_tag(m: re.Match[str]) -> str:
        # [text](url) の後ろに (url) が続く場合は残す
        end = m.end()
        if end < len(protected) and protected[end : end + 1] == "(":
            return m.group(0)
        if _is_known_tag(m.group(1), motion_map, expression_map):
            return ""
        return m.group(0)

    cleaned = TAG_RE.sub(_only_known_tag, protected)
    for idx, part in enumerate(protected_parts):
        cleaned = cleaned.replace(f"\x00{idx}\x00", part)
    return cleaned.strip()


def sanitize_for_speech(text: str) -> str:
    s = CODE_BLOCK_RE.sub(" ", text)
    s = MD_LINK_RE.sub(r"\1", s)
    s = URL_RE.sub(" ", s)
    s = INLINE_CODE_RE.sub(r"\1", s)
    s = EMOJI_RE.sub(" ", s)
    s = PARENS_RE.sub(" ", s)
    s = QUOTES_RE.sub("", s)
    s = NUMBER_COMMA_RE.sub("", s)
    s = s.replace("%", "パーセント").replace("％", "パーセント")
    s = s.replace("〜", "から").replace("・", "、")
    s = MD_SYMBOL_RE.sub(" ", s)
    s = LONG_ASCII_RE.sub(" ", s)
    s = re.sub(r"[、,]{2,}", "、", s)
    s = re.sub(r"[。]{2,}", "。", s)
    s = re.sub(r"\s+", " ", s).strip()
    # 記号しか残らなかった場合は空扱い
    if not re.search(r"[ぁ-んァ-ヶ一-龠々A-Za-z0-9]", s):
        return ""
    return s


def _meaningful_len(text: str) -> int:
    return len(re.findall(r"[ぁ-んァ-ヶ一-龠々A-Za-z0-9]", text))


def _split_sentences(body: str, max_chars: int = 42) -> list[str]:
    parts = re.split(r"(?<=[。！？!?])", body)
    merged: list[str] = []
    buf = ""
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if not buf:
            buf = p
        elif len(buf) + len(p) <= max_chars or _meaningful_len(buf) <= 4 or _meaningful_len(p) <= 4:
            buf += p
        else:
            merged.append(buf)
            buf = p
    if buf:
        merged.append(buf)

    final_parts: list[str] = []
    for m in merged:
        if len(m) <= max_chars + 15:
            final_parts.append(m)
            continue
        sub = re.split(r"(?<=、)", m)
        cur = ""
        for s in sub:
            if not cur:
                cur = s
            elif len(cur) + len(s) <= max_chars or _meaningful_len(cur) <= 4:
                cur += s
            else:
                final_parts.append(cur)
                cur = s
        if cur:
            if final_parts and _meaningful_len(cur) <= 4:
                final_parts[-1] += cur
            else:
                final_parts.append(cur)

    # 先頭・末尾の極短チャンクが残っていれば隣接と結合（0.1BモデルのEOS失敗回避）
    stabilized: list[str] = []
    for part in final_parts:
        if stabilized and _meaningful_len(part) <= 4 and len(stabilized[-1]) + len(part) <= max_chars + 20:
            stabilized[-1] += part
        elif stabilized and _meaningful_len(stabilized[-1]) <= 4 and len(stabilized[-1]) + len(part) <= max_chars + 20:
            stabilized[-1] += part
        else:
            stabilized.append(part)
    return stabilized


def _shorten_first_sentences(sentences: list[str]) -> list[str]:
    """返答の先頭チャンクだけを短く切る（TTFA短縮）。

    18〜25字の範囲で句点・読点を優先する。無ければ探索を12〜32字へ
    広げて読点を探し、それでも無ければ文字種境界（ひらがな/カタカナ/
    漢字/英数）の切替位置のうち25字に最も近い位置で切る。文字種境界
    では漢字語幹＋送り仮名を分断しないよう kanji -> hiragana を除外し、
    hiragana -> kanji / katakana / alnum の境界を優先する。優先候補が
    無ければその他の境界（kanji -> hiragana 以外）を次点として使う。
    境界も無ければ語中の強制分割はせず切らずにそのまま返す。
    数文字だけの断片を作らないよう、残りが短すぎる場合は
    結合後42字以下なら次の文と結合し、超える場合は
    remainderを単独チャンクにせず切らずにそのまま返す。
    """
    if not sentences:
        return sentences
    first = sentences[0]
    if len(first) <= 25:
        return sentences
    cut: int | None = None
    for i, ch in enumerate(first):
        if 18 <= i + 1 <= 25 and ch in "。！？!?":
            cut = i + 1
            break
    if cut is None:
        candidates = [
            i + 1 for i, ch in enumerate(first) if 18 <= i + 1 <= 25 and ch in "、，,"
        ]
        if candidates:
            cut = candidates[-1]
    if cut is None:
        candidates = [
            i + 1 for i, ch in enumerate(first) if 12 <= i + 1 <= 32 and ch in "、，,"
        ]
        if candidates:
            cut = min(candidates, key=lambda c: (abs(c - 25), -c))
    if cut is None:
        def _char_type(ch: str) -> str | None:
            o = ord(ch)
            if 0x3040 <= o <= 0x309F:
                return "hiragana"
            if 0x30A0 <= o <= 0x30FF:
                return "katakana"
            if 0x3400 <= o <= 0x9FFF or 0xF900 <= o <= 0xFAFF:
                return "kanji"
            if ch.isascii() and ch.isalnum():
                return "alnum"
            return None

        boundaries = [
            i
            for i in range(12, min(32, len(first) - 1) + 1)
            if _char_type(first[i - 1]) is not None
            and _char_type(first[i]) is not None
            and _char_type(first[i - 1]) != _char_type(first[i])
            and not (
                _char_type(first[i - 1]) == "kanji"
                and _char_type(first[i]) == "hiragana"
            )
        ]
        if not boundaries:
            return sentences
        preferred = [
            i
            for i in boundaries
            if _char_type(first[i - 1]) == "hiragana"
            and _char_type(first[i]) in ("kanji", "katakana", "alnum")
        ]
        pool = preferred if preferred else boundaries
        cut = min(pool, key=lambda c: (abs(c - 25), -c))
    remainder = first[cut:].strip()
    if not remainder or len(remainder) < 10:
        if len(sentences) > 1 and remainder:
            combined = remainder + sentences[1]
            if len(combined) <= 42:
                return [first[:cut], combined, *sentences[2:]]
            return sentences
        return sentences
    return [first[:cut], remainder, *sentences[1:]]


def _split_line_segments(
    line: str, motion_map=None, expression_map=None, in_fenced_block: bool = False
) -> list[tuple[dict[str, str | None], str]]:
    """1行をタグ出現位置で区切る。

    従来は行全体で最後のタグだけが効き、複数文が1チャンク（1音声）に
    合体していたため、文ごとのモーションが音声タイミングと合わなかった
    （2026-12-14 実機: 敬礼→ガッツポーズのタイミングズレ）。
    タグは出現位置から後ろの文に効かせ、区切りごとにチャンクを分ける。
    """
    segments: list[tuple[dict[str, str | None], str]] = []
    current: dict[str, str | None] = {
        "expression": None,
        "motion": None,
        "handL": None,
        "handR": None,
        "pose": None,
    }
    if in_fenced_block:
        return [(dict(current), line)]
    code_spans = _code_spans(line)
    pos = 0
    for m in TAG_RE.finditer(line):
        # コードスパン/ブロック内はタグとして扱わない
        if any(start <= m.start() < end for start, end in code_spans):
            continue
        # Markdown リンク [text](url) はタグではない
        if line[m.end() : m.end() + 1] == "(":
            continue
        tags, _ = parse_tags(
            m.group(0), motion_map=motion_map, expression_map=expression_map
        )
        if all(v is None for v in tags.values()):
            continue
        before = line[pos : m.start()]
        if strip_tags_keep_markdown(before, motion_map, expression_map):
            segments.append((dict(current), before))
        for key, value in tags.items():
            if value is not None:
                current[key] = value
        pos = m.end()
    tail = line[pos:]
    if strip_tags_keep_markdown(tail, motion_map, expression_map):
        segments.append((dict(current), tail))
    elif segments:
        # 末尾タグだけの行（「文。[guts]」）は直前区切りに効かせる
        prev_tags, prev_text = segments[-1]
        for key, value in current.items():
            if value is not None:
                prev_tags[key] = value
    if not segments:
        segments.append((current, line))
    return segments


def build_utterances(
    raw_text: str,
    tts_mode: str = "full",
    default_expression: str | None = None,
    default_motion: str | None = None,
    default_handL: str | None = None,
    default_handR: str | None = None,
    default_pose: str | None = None,
    extra_motion_ids=None,
    extra_expression_ids=None,
    max_chars: int = 42,
) -> tuple[str, list[UtteranceChunk]]:
    display_lines: list[str] = []
    chunks: list[UtteranceChunk] = []

    motion_map = _motion_map(extra_motion_ids)
    expression_map = _expression_map(extra_expression_ids)
    # API引数で直接渡された motion もタグと同じ辞書で正規化する
    # （nod -> Nod 等）。辞書に無いIDは将来のプリセット用にそのまま通す。
    if default_motion:
        default_motion = motion_map.get(
            default_motion.strip().lower(), default_motion
        )

    in_fenced_block = False
    is_first_chunk = True
    for line in [ln.strip() for ln in raw_text.splitlines() if ln.strip()]:
        is_fence_delim = line.startswith("```")
        inside_code_block = in_fenced_block or is_fence_delim
        if is_fence_delim and line.count("```") % 2 == 1:
            in_fenced_block = not in_fenced_block
        disp = strip_tags_keep_markdown(line, motion_map, expression_map)
        if disp:
            display_lines.append(disp)

        # フェンス内（開始/終了フェンス行を含む）は読み上げない
        if inside_code_block:
            continue

        if tts_mode == "none":
            continue

        # タグ出現位置で区切り、区切りごとに音声チャンクを分ける。
        # 区切りを跨いで文を合体させると、後の文のモーションが
        # 音声の文タイミングと合わなくなる。
        line_chunk_idx = 0
        for tags, segment in _split_line_segments(
            line, motion_map, expression_map, in_fenced_block=inside_code_block
        ):
            speech_body = sanitize_for_speech(
                strip_tags_keep_markdown(segment, motion_map, expression_map)
            )
            if not speech_body:
                continue
            sentences = _split_sentences(speech_body, max_chars=max_chars)
            if is_first_chunk and sentences and tts_mode != "summary":
                sentences = _shorten_first_sentences(sentences)
                is_first_chunk = False
            if tts_mode == "summary":
                # 要約は行の先頭文だけ（従来仕様）
                sentences = sentences[:1] if line_chunk_idx == 0 else []
            for sent in sentences:
                first = line_chunk_idx == 0
                chunks.append(
                    UtteranceChunk(
                        display_text=disp if first else sent,
                        speech_text=sent,
                        expression=tags["expression"]
                        or (default_expression if first else None),
                        motion=tags["motion"] or (default_motion if first else None),
                        handL=tags["handL"] or (default_handL if first else None),
                        handR=tags["handR"] or (default_handR if first else None),
                        pose=tags["pose"] or (default_pose if first else None),
                    )
                )
                line_chunk_idx += 1

    full_display = "\n".join(display_lines).strip() or raw_text.strip()
    return full_display, chunks