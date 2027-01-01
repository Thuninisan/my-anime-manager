"""同步只使用 Jellyfin 返回的 MAM 自定义标识。"""


def positive_id(value):
    raw = str(value).strip()
    if raw.isascii() and raw.isdecimal() and len(raw) <= 18:
        return int(raw)
    return 0


def resolve_ids(item):
    ids = item.get("ProviderIds")
    if not isinstance(ids, dict):
        return "", []
    values = {}
    for name, raw in ids.items():
        key = name.lower()
        if key in ("mambangumisubject", "mambangumiepisode"):
            value = positive_id(raw)
            if key in values and values[key] != value:
                return "", []
            values[key] = value
    subject = values.get("mambangumisubject")
    movie = item.get("Type") == "Movie"
    episode = 0 if movie else values.get("mambangumiepisode")
    if not subject or (not movie and not episode):
        return "", []
    return f"mam:{subject}:{episode}", [[subject, episode]]
