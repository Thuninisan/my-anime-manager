"""按章节比较状态，只在目标存在明确差异时写入。"""

from datetime import date

from ...clients.watch import bgm
from ...db.watch import State, db


class Ambiguous(Exception):
    pass


async def collection(b, sid):
    record = await bgm(b, f"/users/{b.bgm}/collections/{sid}", missing=True)
    return record["type"] if record else 0


async def episode(b, sid, eid):
    record = await bgm(b, f"/users/-/collections/-/episodes/{eid}", missing=True)
    if not record or record["episode"]["subject_id"] != sid:
        raise Ambiguous
    return record["type"]


async def complete(b, sid):
    subject = await bgm(b, f"/subjects/{sid}")
    count = subject.get("eps") or 0
    if count <= 0 or (subject.get("total_episodes") or 0) > count:
        return False
    offset = 0
    while offset < count:
        result = await bgm(
            b,
            f"/users/-/collections/{sid}/episodes",
            params={"episode_type": 0, "offset": offset, "limit": 100},
        )
        if result["total"] != count or not result["data"]:
            return False
        for row in result["data"]:
            air = row["episode"].get("airdate")
            if row["type"] != 2 or not air or air > date.today().isoformat():
                return False
        offset += len(result["data"])
    return offset == count


async def sync_target(b, item, target, played, preview=False):
    sid, eid = target
    p = b.policy
    key = (b.id, f"{sid}:{eid}")
    with db() as s:
        state = s.get(State, key)
    sources = set(state.sources if state else [])
    owned = bool(state and state.owned)
    subject = await collection(b, sid)
    base = f"/users/-/collections/{sid}"
    ep = f"/users/-/collections/-/episodes/{eid}"
    if not eid:
        if (
            not played
            or not p["finish"]
            or subject == 2
            or (not subject and not p["add"])
            or (subject in (4, 5) and p["held"] != "resume")
        ):
            return "跳过作品"
        if not preview:
            await bgm(b, base, method="PATCH" if subject else "POST", json={"type": 2})
        return "作品看过"
    if subject in (4, 5) and p["held"] == "skip":
        return "跳过搁置或抛弃"
    if not subject:
        if not played or not p["add"]:
            return "跳过未收藏"
        info = await bgm(b, f"/episodes/{eid}", missing=True)
        if not info or info["subject_id"] != sid:
            raise Ambiguous
        if preview:
            return "加入在看并标记"
        await bgm(b, base, method="POST", json={"type": 3})
        subject = 3
    current = await episode(b, sid, eid)
    if played:
        sources.add(item)
        result = "已有记录" if current == 2 else "标记已看"
        if preview:
            return result
        if current != 2:
            if subject in (4, 5) and p["held"] == "resume":
                await bgm(b, base, method="PATCH", json={"type": 3})
                subject = 3
            await bgm(b, ep, method="PUT", json={"type": 2})
            owned = True
    else:
        sources.discard(item)
        result = "保留原状态"
        if (
            current == 2
            and not sources
            and p["undo"]
            and (owned or p["undo_mode"] == "all")
        ):
            result = "取消已看"
            if not preview:
                await bgm(b, ep, method="PUT", json={"type": 0})
                owned = False
        if current != 2:
            owned = False
        if preview:
            return result
    with db(True) as s:
        s.merge(
            State(binding=b.id, target=key[1], owned=owned, sources=sorted(sources))
        )
    if played and p["finish"] and subject in (1, 3) and await complete(b, sid):
        await bgm(b, base, method="PATCH", json={"type": 2})
        return "正片全部看过"
    return result
