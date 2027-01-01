"""解析 Jellyfin 标识，附加内容缺失标识时按本地同名 NFO 补充。"""

import logging
from pathlib import Path

from ... import config
from ...domain.library import decode_episode_ids, encode_episode_ids


def positive_id(value):
    raw = str(value).strip()
    if raw.isascii() and raw.isdecimal() and len(raw) <= 18:
        return int(raw)
    return 0


def extra_ids(item):
    from .nfo import read, ERRORS

    media = Path(item.get("Path") or "")
    root = Path(config.MOVIE_HARDLINK_PATH)
    if (not root.is_absolute() or media.parent.name != "extras"
            or media.parent.parent.parent != root or not media.is_file()
            or not media.resolve().is_relative_to(root.resolve())):
        return {}
    try:
        info, *_ = read(media.with_suffix(".nfo"))
        if info["episode"] and all(info["ids"]):
            return dict(MamBangumiSubject=info["ids"][0], MamBangumiEpisode=info["ids"][1])
    except ERRORS as exc:
        logging.getLogger(__name__).warning("读取附加视频章节失败 %s：%s", media, exc)
    return {}


def resolve_ids(item):
    ids = item.get("ProviderIds") or {}
    if isinstance(ids, dict) and not any(key.lower() == "mambangumiepisode" for key in ids):
        local = extra_ids(item)
        if local:
            if any(key.lower() == "mambangumisubject" and positive_id(value) != local["MamBangumiSubject"]
                   for key, value in ids.items()):
                return "", [], "附加视频条目与本地 NFO 冲突"
            ids = local
    if not isinstance(ids, dict):
        return "", [], "Jellyfin 未返回 ProviderIds"
    values = {}
    for name, raw in ids.items():
        key = name.lower()
        if key in ("mambangumisubject", "mambangumiepisode"):
            try:
                value = decode_episode_ids(raw) if key == "mambangumiepisode" else positive_id(raw)
            except ValueError as exc:
                return "", [], str(exc)
            if key in values and values[key] != value:
                return "", [], f"{name} 存在冲突"
            if not value:
                return "", [], f"{name} 不是有效的正整数"
            values[key] = value
    subject = values.get("mambangumisubject")
    movie = item.get("Type") == "Movie"
    episode = values.get("mambangumiepisode", 0)
    if not subject:
        return "", [], "缺少 MamBangumiSubject"
    if not movie and not episode:
        return "", [], "分集缺少 MamBangumiEpisode"
    token = encode_episode_ids(episode) if episode else "0"
    return f"mam:{subject}:{token}", [[subject, eid] for eid in episode or [0]], ""
