"""简介翻译服务：各层级共用中文校验与重试，仅缓存通过校验的译文。"""

import asyncio
import difflib
import logging
import re
import unicodedata

from ...clients.deepseek import chat

logger = logging.getLogger(__name__)

# 按简介范围和原文缓存，仅保存通过中文校验的译文。
_translation_cache: dict[tuple[str, str], str] = {}

# Titles have a different prompt and include show context; keep their cache separate.
_title_translation_cache: dict[tuple[str, str], str] = {}


async def resolve_episode_title(
    bangumi_name_cn: str, bangumi_name: str, tmdb_name: str,
    *, show_name: str = "", context: str = "episode.nfo",
    selected_source: list[str] | None = None,
) -> str:
    """Prefer Bangumi Chinese, then translated original, then TMDB verbatim.

    Translation failures are not cached. Bound title translation latency so
    an unavailable server does not prevent NFO generation and downloading.
    """
    if bangumi_name_cn.strip():
        if selected_source is not None:
            selected_source.append("Bangumi 中文")
        logger.info("NFO [%s 标题] Bangumi 中文：命中", context)
        return bangumi_name_cn.strip()
    logger.info("NFO [%s 标题] Bangumi 中文：无标题", context)
    source = bangumi_name.strip()
    fallback = tmdb_name.strip()
    if not source:
        if selected_source is not None:
            selected_source.append("TMDB" if fallback else "空标题")
        logger.info("NFO [%s 标题] Bangumi 原名：无标题；最终使用：%s", context,
                    "TMDB" if fallback else "空标题")
        return fallback
    key = (show_name, source)
    if key in _title_translation_cache:
        if selected_source is not None:
            selected_source.append("Bangumi 译文（缓存）")
        logger.info("NFO [%s 标题] Bangumi 原名 → DeepSeek：命中翻译缓存", context)
        return _title_translation_cache[key]
    logger.info("NFO [%s 标题] Bangumi 原名：尝试 DeepSeek 翻译", context)
    try:
        result = await asyncio.wait_for(chat(
            prompt=f"Anime: {show_name}\nEpisode title: {source}",
            system=(
                "Translate the Japanese anime episode title into Simplified Chinese. "
                "Use the anime name only as context. Preserve the title's meaning, "
                "tone and punctuation; do not expand it into a synopsis. "
                "Translate or transliterate Japanese kana into Chinese. "
                "Return ONLY the translated title on one line, without labels, "
                "explanations or surrounding quotation marks."
            ),
            temperature=0.2,
            max_tokens=512,
        ), timeout=20.0)
        title = result.strip()
        # Short titles can legitimately retain Latin names or unchanged Han text.
        if (not title or _kana_chars(title) or "\n" in title or "\r" in title
                or not any("\u3400" <= ch <= "\u9fff" for ch in title)):
            logger.warning("Invalid episode title translation; using TMDB title")
            if selected_source is not None:
                selected_source.append("TMDB" if fallback else "空标题")
            logger.info("NFO [%s 标题] DeepSeek：译文无效；最终使用：%s", context,
                        "TMDB" if fallback else "空标题")
            return fallback
    except Exception:
        logger.warning("Episode title translation failed; using TMDB title", exc_info=True)
        if selected_source is not None:
            selected_source.append("TMDB" if fallback else "空标题")
        logger.info("NFO [%s 标题] DeepSeek：翻译失败；最终使用：%s", context,
                    "TMDB" if fallback else "空标题")
        return fallback
    _title_translation_cache[key] = title
    if selected_source is not None:
        selected_source.append("Bangumi 译文")
    logger.info("NFO [%s 标题] DeepSeek：翻译成功；最终使用：Bangumi 译文", context)
    return title

# Bangumi descriptions mix narrative and credits without a consistent format.
# Ask the model to distinguish them semantically instead of truncating the input.
_ANIME_SYNOPSIS_RULES = (
    "- Translate ONLY the narrative synopsis. Omit all production, staff, "
    "cast, voice actor and production company credits, including their "
    "headings, roles and name lists. Credits may have no heading, mix "
    "Japanese and Chinese role labels, or span multiple lines and blank lines\n"
    "- Preserve every narrative paragraph, dialogue, meaning, tone and "
    "punctuation; do not summarize, expand or invent content\n"
    "- Preserve characters, titles or roles, organizations and proper nouns "
    "mentioned WITHIN the story; do not mistake them for production credits\n"
    "- Translate or transliterate Japanese kana in the narrative, including "
    "character names and proper nouns, into Chinese; never keep Japanese kana\n"
    "- Keep anime-specific terminology accurate\n"
    "- If the input contains only credits and no narrative synopsis, "
    "return an empty string\n"
    "- Output ONLY the Chinese narrative translation — no headings, "
    "explanations, furigana or romanized readings"
)

ANIME_TRANSLATION_SYSTEM = (
    "You are a professional anime subtitle translator. "
    "Translate the following anime synopsis from its source language into "
    "Simplified Chinese (zh-CN).\n\n"
    "Rules:\n"
    + _ANIME_SYNOPSIS_RULES
)

# Stricter prompt used on retries after a failed verification pass.
# The "input is already Chinese" escape hatch is deliberately absent —
# the caller decides whether translation is needed, never the model.
ANIME_TRANSLATION_RETRY_SYSTEM = (
    "You are a translation engine. "
    "Translate the following synopsis into Simplified "
    "Chinese (zh-CN).\n\n"
    "Rules:\n"
    "- Never output the original Japanese text\n"
    "- Return the complete translated narrative again, omitting any "
    "production or cast credits even if they appeared in a previous output\n"
    + _ANIME_SYNOPSIS_RULES
)

MAX_ATTEMPTS = 3

# An output sharing more than this fraction of the input is treated as
# an echo of the original Japanese text, not a translation.
_ECHO_SIMILARITY = 0.85

def _kana_chars(text: str) -> int:
    """Count hiragana / katakana characters.

    Covers U+3040–U+30FF (hiragana + katakana) and U+FF66–U+FF9F
    (halfwidth katakana).  Japanese text always contains kana
    (particles, okurigana, verb endings) while Chinese never does.
    """
    return sum(
        1 for ch in text
        if "぀" <= ch <= "ヿ" or "ｦ" <= ch <= "ﾟ"
    )


def usable_synopsis(value: str | None) -> str:
    """过滤平台的缺省提示，避免把翻译邀请当作剧情。"""
    text = (value or "").strip()
    normalized = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    if re.fullmatch(r"(?:n/a|none|null|tba|暂无(?:剧情)?(?:简介|介绍|概要)|"
                    r"(?:概要|简介)尚未翻译.*|请输入翻译版本.*|"
                    r"(?:概要|あらすじ)は(?:まだ)?(?:翻訳されていません|登録されていません|ありません).*|"
                    r"no (?:overview|synopsis)(?: available)?|"
                    r"(?:this|the) overview has not been translated.*|"
                    r"we (?:don't|don’t|do not) have an overview.*|"
                    r"help us expand our database.*)[。.!！]?", normalized):
        return ""
    return text


def is_chinese_plot(text: str) -> bool:
    """Conservative script check, not a language detector.

    Used for metadata explicitly requested in Chinese. Han-only Japanese
    cannot be distinguished here, so unlabelled Bangumi text still goes
    through translation even if it passes this check.
    """
    text = unicodedata.normalize("NFKC", text)
    letters = [ch for ch in text if ch.isalpha()]
    han = sum("\u3400" <= ch <= "\u9fff" for ch in letters)
    return bool(letters) and not _kana_chars(text) and han / len(letters) >= 0.5


def _looks_untranslated(input_text: str, output_text: str) -> bool:
    if not is_chinese_plot(output_text):
        return True
    # Chinese input may legitimately be returned unchanged. Kana in the
    # source provides independent evidence that an echo is Japanese.
    return bool(_kana_chars(input_text)) and difflib.SequenceMatcher(
        None, input_text, output_text, autojunk=False,
    ).ratio() > _ECHO_SIMILARITY


async def translate_synopsis_to_zh(text: str, *, scope: str = "episode") -> str:
    """Translate an unlabelled synopsis into Chinese.

    Return empty on exhausted retries; never publish the foreign source as
    a successful translation. Only accepted results enter the cache.
    """
    text = text.strip()
    if not text:
        return ""

    key = (scope, text)
    if key in _translation_cache:
        return _translation_cache[key]

    for attempt in range(1, MAX_ATTEMPTS + 1):
        system = (
            ANIME_TRANSLATION_SYSTEM
            if attempt == 1
            else ANIME_TRANSLATION_RETRY_SYSTEM
        )
        try:
            result = await asyncio.wait_for(chat(
                prompt=text,
                system=system + f"\nThe synopsis describes an anime {scope}. Preserve this scope.",
                temperature=0.2,
                max_tokens=min(max(len(text) * 3, 600), 8192),
            ), timeout=30.0)
            translated = result.strip()
        except Exception:
            logger.warning(
                "DeepSeek translation call failed (attempt %d/%d)",
                attempt, MAX_ATTEMPTS, exc_info=True,
            )
            continue

        logger.info(
            "DeepSeek synopsis translation output (attempt %d/%d): %s",
            attempt, MAX_ATTEMPTS, translated,
        )

        if not translated:
            logger.warning(
                "DeepSeek returned empty output (attempt %d/%d) — retrying",
                attempt, MAX_ATTEMPTS,
            )
            continue

        if scope in {"series", "season"} and not usable_synopsis(translated):
            logger.warning("DeepSeek %s 简介返回占位文本，跳过缓存并重试：第 %d 次", scope, attempt)
            continue
        if _looks_untranslated(text, translated):
            logger.warning(
                "DeepSeek output still looks Japanese on attempt %d/%d "
                "(%d input chars) — retrying with stricter prompt",
                attempt, MAX_ATTEMPTS, len(text),
            )
            continue

        # Verified Chinese translation — cache and return.
        _translation_cache[key] = translated
        logger.info(
            "DeepSeek translated synopsis (%d → %d chars)",
            len(text), len(translated),
        )
        return translated

    # Leave failures uncached so regeneration can retry.
    logger.error(
        "DeepSeek translation failed after %d attempts — "
        "no Chinese plot available",
        MAX_ATTEMPTS,
    )
    return ""


async def translate_ja_to_zh(text: str) -> str:
    """兼容现有单集简介翻译入口。"""
    return await translate_synopsis_to_zh(text, scope="episode")
