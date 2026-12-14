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


def parse_tags(raw: str) -> tuple[dict[str, str | None], str]:
    extracted: dict[str, str | None] = {
        "expression": None,
        "motion": None,
        "handL": None,
        "handR": None,
        "pose": None,
    }

    def _consume(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        # Markdownリンク等の誤爆防止: URLや長文括弧でなくタグっぽい時のみ抽出
        tokens = [t.strip() for t in re.split(r"[:,\s]+", inner) if t.strip()]
        for tok in tokens:
            low = tok.lower()
            if "=" in low:
                k, v = low.split("=", 1)
                if k in ("expr", "expression") and v in EXPRESSION_MAP:
                    extracted["expression"] = EXPRESSION_MAP[v]
                elif k == "motion" and v in MOTION_MAP:
                    extracted["motion"] = MOTION_MAP[v]
                elif k in ("handl", "hand_l") and v in HAND_MAP:
                    extracted["handL"] = HAND_MAP[v]
                elif k in ("handr", "hand_r") and v in HAND_MAP:
                    extracted["handR"] = HAND_MAP[v]
                elif k == "pose" and v in POSE_MAP:
                    extracted["pose"] = POSE_MAP[v]
                continue

            if low in EXPRESSION_MAP:
                extracted["expression"] = EXPRESSION_MAP[low]
            elif low in MOTION_MAP:
                extracted["motion"] = MOTION_MAP[low]
            elif low in POSE_MAP:
                extracted["pose"] = POSE_MAP[low]
            elif low in HAND_MAP:
                if low == "normal":
                    extracted["handL"] = "normal"
                    extracted["handR"] = "normal"
                else:
                    extracted["handR"] = HAND_MAP[low]
        return ""

    # [text](url) を先に壊さないよう Markdown リンクは除外してタグだけ処理
    protected = MD_LINK_RE.sub(lambda m: f"__MDLINK__{m.group(1)}__URL__", raw)
    cleaned = TAG_RE.sub(_consume, protected)
    # 復元は display 用だけ別途元文字列からやるため、ここではタグ除去済み本文だけ返す
    cleaned = cleaned.replace("__MDLINK__", "").replace("__URL__", "").strip()
    return extracted, cleaned


def strip_tags_keep_markdown(raw: str) -> str:
    def _only_known_or_bracket_tag(m: re.Match[str]) -> str:
        # [text](url) の後ろに (url) が続く場合は残す
        end = m.end()
        if end < len(raw) and raw[end : end + 1] == "(":
            return m.group(0)
        return ""

    return TAG_RE.sub(_only_known_or_bracket_tag, raw).strip()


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


def build_utterances(
    raw_text: str,
    tts_mode: str = "full",
    default_expression: str | None = None,
    default_motion: str | None = None,
    default_handL: str | None = None,
    default_handR: str | None = None,
    default_pose: str | None = None,
) -> tuple[str, list[UtteranceChunk]]:
    display_lines: list[str] = []
    chunks: list[UtteranceChunk] = []

    # API引数で直接渡された motion もタグと同じ辞書で正規化する
    # （nod -> Nod 等）。辞書に無いIDは将来のプリセット用にそのまま通す。
    if default_motion:
        default_motion = MOTION_MAP.get(default_motion.strip().lower(), default_motion)

    for line in [ln.strip() for ln in raw_text.splitlines() if ln.strip()]:
        tags, _ = parse_tags(line)
        disp = strip_tags_keep_markdown(line)
        if disp:
            display_lines.append(disp)

        if tts_mode == "none":
            continue

        speech_body = sanitize_for_speech(disp)
        if not speech_body:
            continue

        sentences = _split_sentences(speech_body)
        if tts_mode == "summary" and sentences:
            sentences = sentences[:1]

        for idx, sent in enumerate(sentences):
            chunks.append(
                UtteranceChunk(
                    display_text=disp if idx == 0 else sent,
                    speech_text=sent,
                    expression=tags["expression"] or (default_expression if idx == 0 else None),
                    motion=tags["motion"] or (default_motion if idx == 0 else None),
                    handL=tags["handL"] or (default_handL if idx == 0 else None),
                    handR=tags["handR"] or (default_handR if idx == 0 else None),
                    pose=tags["pose"] or (default_pose if idx == 0 else None),
                )
            )

    full_display = "\n".join(display_lines).strip() or raw_text.strip()
    return full_display, chunks