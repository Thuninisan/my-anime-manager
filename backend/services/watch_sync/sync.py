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
        # 旧电影缺少章节时，仅允许无章节或单正片作品沿用作品级同步。
        if not played:
            return "电影无章节映射，不自动撤销作品看过"
        if subject == 2:
            return "Bangumi 作品已看过"
        if not p["finish"]:
            return "电影缺少章节 ID，且未开启自动标记作品看过，请补写 NFO"
        if not subject and not p["add"]:
            return "Bangumi 作品未收藏，已关闭自动添加"
        if subject in (4, 5) and p["held"] != "resume":
            return "作品已搁置或抛弃，未允许恢复在看"
        chapters = await bgm(b, "/episodes", params={"subject_id": sid, "type": 0, "limit": 2})
        if chapters.get("total") == 0:
            chapters = await bgm(b, "/episodes", params={"subject_id": sid, "limit": 1})
            if chapters.get("total") != 0:
                raise Ambiguous("电影只有特殊章节，请手动选择对应章节")
        elif chapters.get("total") != 1:
            raise Ambiguous("电影正片不唯一，请先修正 NFO 章节 ID")
        if not preview:
            await bgm(b, base, method="PATCH" if subject else "POST", json={"type": 2})
        return "作品看过"
    if subject in (4, 5) and p["held"] == "skip":
        return "作品已搁置，策略为跳过" if subject == 4 else "作品已抛弃，策略为跳过"
    if not subject:
        if not played or not p["add"]:
            return "Bangumi 未收藏，已关闭自动添加" if played else "Bangumi 未收藏，无需撤销"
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
        result = "Bangumi 章节已看过" if current == 2 else "标记已看"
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
        if current != 2:
            result = "Bangumi 章节未看，无需撤销"
        elif sources:
            result = "仍有其他已看视频关联此章节"
        elif not p["undo"]:
            result = "已关闭取消已看"
        elif not owned and p["undo_mode"] != "all":
            result = "仅允许撤销 MAM 写入的章节记录"
        else:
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
