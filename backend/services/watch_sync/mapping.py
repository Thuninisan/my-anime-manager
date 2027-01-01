"""同步只使用 Jellyfin 返回的 MAM 自定义标识。"""


def positive_id(value):
    raw = str(value).strip()
    if raw.isascii() and raw.isdecimal() and len(raw) <= 18:
        return int(raw)
    return 0


def resolve_ids(item):
    ids = item.get("ProviderIds")
    if not isinstance(ids, dict):
        return "", [], "Jellyfin 未返回 ProviderIds"
    values = {}
    for name, raw in ids.items():
        key = name.lower()
        if key in ("mambangumisubject", "mambangumiepisode"):
            value = positive_id(raw)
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
    return f"mam:{subject}:{episode}", [[subject, episode]], ""
