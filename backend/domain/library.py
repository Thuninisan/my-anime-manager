"""Jellyfin 入库分类与 MAM 章节标识。"""

import re


def library_info(subject: dict, episodes: list[dict]) -> dict:
    platform = (subject.get("platform") or "").strip()
    count = len({ep["id"] for ep in episodes if ep.get("type") == 0 and ep.get("id")})
    expected = subject.get("eps") or 0
    if not expected and subject.get("total_episodes") == 1:
        expected = 1
    kind = "unknown"
    if platform.upper() in {"TV", "WEB", "OVA", "OAD", "ONA", "TVSP", "其他"}:
        kind = "tv"
    elif platform in {"剧场版", "劇場版"}:
        if count > 1 or (count and expected > 1):
            kind = "tv"
        elif count == 1 and expected == 1:
            kind = "movie"
    return dict(library_type=kind, main_episode_count=count, platform=platform,
                summary=subject.get("summary") or "", premiered=subject.get("date") or "")


def decode_episode_ids(value: str | int) -> list[int]:
    raw = str(value).strip()
    if not re.fullmatch(r"(?:[1-9][0-9]{0,17}|m[1-9][0-9]{0,17}(?:\+[1-9][0-9]{0,17})+)", raw):
        raise ValueError("章节 ID 格式错误")
    ids = [int(part) for part in raw.removeprefix("m").split("+")]
    if len(ids) != len(set(ids)):
        raise ValueError("章节 ID 重复")
    return ids


def encode_episode_ids(ids: list[int]) -> str:
    raw = ("m" if len(ids) > 1 else "") + "+".join(map(str, ids))
    if decode_episode_ids(raw) != ids:
        raise ValueError("章节 ID 无效")
    return raw
