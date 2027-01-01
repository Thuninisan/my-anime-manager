"""持久化队列。单个进程串行写入，操作前重新读取 Jellyfin。"""

import asyncio
import logging
from time import time

from fastapi import HTTPException
from sqlalchemy import delete, exists, select

from ...clients.watch import Remote, guid, items, jelly
from ...db.models import Account
from ...db.watch import Binding, Job, Run, Server, db
from .mapping import resolve_ids
from .sync import Ambiguous, sync_target

log = logging.getLogger(__name__)
lock = asyncio.Lock()
ACTIONS = {"标记已看", "加入在看并标记", "取消已看", "作品看过"}
SCANS = ("scheduled", "history", "diff")
TERMINAL = ("succeeded", "skipped", "cancelled")


def enabled_owner():
    return Binding.mam_user_id.is_(None) | Binding.mam_user_id.in_(
        select(Account.id).where(Account.enabled)
    )


def enqueue(s, b, row):
    s.add(
        Job(
            mam_user_id=b.mam_user_id,
            binding=b.id,
            item=row["item"],
            kind="selected",
            data={**row, "revision": b.revision},
        )
    )


async def scan(server, b, mode):
    rows = []
    seen = {}
    with db() as s:
        baseline = s.scalar(select(Run).filter_by(binding=b.id, mode="baseline"))
    previous = baseline.rows if baseline else {}
    scanned = 0
    async for library, item in items(server, b):
        played = item.get("UserData", {}).get("Played")
        if not isinstance(played, bool):
            continue
        scanned += 1
        if scanned % 50 == 0:
            with db() as s:
                current = s.scalar(select(Binding).where(Binding.id == b.id, enabled_owner()))
                if (
                    not current
                    or current.status != "active"
                    or current.revision != b.revision
                    or current.credential != b.credential
                ):
                    raise HTTPException(409, "绑定已更改，请重新预览")
        ident = guid(item["Id"])
        path = item.get("Path", "")
        fingerprint, targets, reason = resolve_ids(item)
        if not fingerprint:
            log.info("观看同步扫描跳过 binding=%s item=%s 原因=%s", b.id, ident, reason)
            continue
        seen[ident] = played
        if mode == "scheduled" and (
            not baseline or previous.get(ident, False) == played
        ):
            continue
        if not played and mode == "history":
            continue
        for target in targets or [None]:
            reason = ""
            try:
                action = (
                    await sync_target(b, ident, target, played, True)
                    if target
                    else "待修正"
                )
            except Ambiguous as exc:
                reason = str(exc) or "章节不存在或不属于此条目"
                action = "待修正"
            if action not in ACTIONS:
                log.info("观看同步预览 binding=%s item=%s mapping=%s played=%s 原因=%s",
                         b.id, ident, fingerprint, played, reason or action)
            rows.append(
                {
                    "library": library,
                    "movie": item["Type"] == "Movie",
                    "item": ident,
                    "path": path,
                    "fingerprint": fingerprint,
                    "target": target,
                    "played": played,
                    "action": action,
                    "reason": reason,
                    "name": item.get("SeriesName") or item["Name"],
                    "title": item["Name"],
                }
            )
    with db(True) as s:
        current = s.scalar(select(Binding).where(Binding.id == b.id, enabled_owner()))
        if (
            not current
            or current.status != "active"
            or current.revision != b.revision
            or current.credential != b.credential
        ):
            raise HTTPException(409, "绑定已更改，请重新预览")
        # 预览发现的问题只创建修正待办，修正后由用户重新预览决定是否写入。
        pending = {
            j.item
            for j in s.scalars(select(Job).filter_by(binding=b.id, status="pending"))
        }
        for row in rows:
            if row["action"] == "待修正" and row["item"] not in pending:
                s.add(
                    Job(
                        mam_user_id=current.mam_user_id,
                        binding=b.id,
                        kind="review",
                        item=row["item"],
                        status="pending",
                        detail=row["reason"] or "预览映射待修正",
                        data=row,
                    )
                )
                pending.add(row["item"])
        if mode == "scheduled":
            if baseline:
                s.delete(s.get(Run, baseline.id))
            s.add(Run(binding=b.id, mode="baseline", rows=seen, revision=b.revision))
            for row in rows:
                if (
                    b.policy["manual"]
                    and row["action"] in ACTIONS
                    and (
                        b.policy["strategy"] == "all"
                        or b.policy["strategy"] == "add"
                        and row["played"]
                    )
                ):
                    enqueue(s, current, row)
        run = Run(binding=b.id, mode=mode, rows=rows, revision=b.revision)
        s.add(run)
        s.flush()
        return run


async def execute(server, b, j):
    if j.kind in SCANS:
        run = await scan(server, b, j.kind)
        return "succeeded", f"预览 {len(run.rows)} 项", {"run": run.id}
    if j.kind not in ("PlaybackStop", "selected") and not b.policy["manual"]:
        return "skipped", "已关闭手动标记", {}
    item = await jelly(server, f"/Items/{j.item}", userId=b.jelly, fields="ProviderIds,Path")
    if item.get("Type") not in ("Movie", "Episode", "Video"):
        return "skipped", "非视频", {}
    ancestors = await jelly(server, f"/Items/{j.item}/Ancestors", userId=b.jelly)
    if not any(guid(a["Id"]) in b.policy["libraries"] for a in ancestors):
        return "skipped", "不在媒体库范围", {}
    played = item.get("UserData", {}).get("Played")
    context = {"path": item.get("Path", ""), "played": played, "movie": item["Type"] == "Movie"}
    if not isinstance(played, bool):
        return "skipped", "Jellyfin 未返回有效的观看状态", context
    if not played and j.kind == "PlaybackStop":
        return "skipped", "播放结束时 Jellyfin 尚未标记已看", context
    if not played and not b.policy["undo"]:
        return "skipped", "Jellyfin 标记未看，已关闭取消已看", context
    if (
        j.kind != "selected"
        and j.data.get("expected") is not None
        and played != j.data["expected"]
    ):
        return "skipped", "事件状态已过期", context
    fingerprint, targets, reason = resolve_ids(item)
    if not fingerprint:
        return "skipped", reason, context
    data = {**j.data, **context, "fingerprint": fingerprint}
    if j.kind == "selected":
        if (
            fingerprint != j.data["fingerprint"]
            or b.revision != j.data["revision"]
            or played != j.data["played"]
            or j.data["target"] not in targets
        ):
            return "skipped", "预览已过期", {}
        targets = [j.data["target"]]
    if j.kind == "selected":
        try:
            action = await sync_target(b, j.item, targets[0], played, True)
        except Ambiguous as exc:
            return "pending", str(exc) or "章节不存在或不属于此条目", data
        if action != j.data["action"] and not (
            j.data["action"] == "加入在看并标记" and action == "标记已看"
        ):
            return "skipped", "远端状态已变化，请重新预览", {}
    results = []
    # 同一事件重试时跳过已完成章节，映射或播放状态变化则重新核对。
    done = j.data.get("completed", {}) if (
        j.data.get("fingerprint") == fingerprint and j.data.get("played") == played
    ) else {}
    j.data.update(fingerprint=fingerprint, played=played, completed=done)
    data["completed"] = done
    try:
        for target in targets:
            key = str(target[1])
            if key not in done:
                try:
                    done[key] = await sync_target(b, j.item, target, played)
                except Remote as exc:
                    log.warning("同步章节失败 job=%s target=%s 原因=%s", j.id, target, exc.detail)
                    raise
            results.append(done[key])
    except Ambiguous as exc:
        return "pending", str(exc) or "章节不属于该条目或不存在", data
    return (
        "succeeded"
        if any(x in ACTIONS or x == "正片全部看过" for x in results)
        else "skipped",
        "、".join(results),
        data,
    )


def maintain():
    now = time()
    with db(True) as s:
        server = s.get(Server, 1)
        if not server:
            return
        if server.retention:
            s.execute(
                delete(Job).where(
                    Job.status.in_(TERMINAL),
                    Job.created < now - server.retention * 86400,
                )
            )
        s.execute(delete(Run).where(Run.mode != "baseline", Run.created < now - 86400))
        for b in s.scalars(
            select(Binding).where(Binding.status == "active", enabled_owner(), Binding.next_check <= now)
        ):
            if b.policy["hours"]:
                if not s.scalar(
                    select(
                        exists().where(
                            Job.binding == b.id,
                            Job.kind == "scheduled",
                            Job.status.in_(("queued", "running", "retry")),
                        )
                    )
                ):
                    s.add(Job(mam_user_id=b.mam_user_id, binding=b.id, kind="scheduled", item=""))
                b.next_check = now + b.policy["hours"] * 3600


async def step(scans=None):
    with db() as s:
        query = (
            select(Job)
            .join(Binding, Binding.id == Job.binding)
            .where(
                Binding.status == "active", enabled_owner(),
                Job.status.in_(("queued", "retry", "running")),
                Job.due <= time(),
            )
            .order_by(Job.due)
            .limit(1)
        )
        if scans is not None:
            query = query.where(
                Job.kind.in_(SCANS) if scans else Job.kind.not_in(SCANS)
            )
        if not s.scalar(query):
            return False
    with db(True) as s:
        j = s.scalar(query)
        if not j:
            return False
        b = s.get(Binding, j.binding)
        server = s.get(Server, 1)
        j.status = "running"
        j.attempts += 1
        j.due = time() + 1800
    status, detail, data = "failed", "处理失败", j.data
    delay = 0
    try:
        async with asyncio.timeout(1700):
            status, detail, data = await execute(server, b, j)
    except asyncio.CancelledError:
        # 正常退出时立即交还租约，重启后重新核对远端。
        with db(True) as s:
            row = s.get(Job, j.id)
            if row and row.status == "running" and row.due == j.due:
                row.status, row.due = "queued", time()
        raise
    except Remote as e:
        detail = e.detail
        if e.site == "Bangumi" and e.code == 401:
            status = "blocked"
        elif (e.code in (408, 429) or e.code >= 500) and j.attempts < 6:
            status = "retry"
            delay = max(e.delay, 2**j.attempts * 5)
    except HTTPException as e:
        detail = e.detail
    except TimeoutError:
        detail = "处理超时，请缩小媒体库范围"
    except Exception as e:  # noqa: BLE001 - 后台任务边界隔离故障，仅记录类型以免暴露凭证
        log.error("观看同步异常 job=%s type=%s", j.id, type(e).__name__)
    if status != "succeeded":
        log.log(logging.INFO if status in ("skipped", "pending") else logging.WARNING,
                "观看同步 job=%s binding=%s item=%s event=%s mapping=%s played=%s status=%s 原因=%s",
                j.id, j.binding, j.item, j.kind, data.get("fingerprint"), data.get("played"), status, detail)
    with db(True) as s:
        row = s.get(Job, j.id)
        if row and row.status == "running" and row.due == j.due:
            row.status, row.detail, row.data, row.due = (
                status,
                detail,
                data,
                time() + delay,
            )
            if status == "blocked":
                current = s.get(Binding, b.id)
                if current and current.credential == b.credential and current.status == "active":
                    current.status = "expired"
                else:
                    row.status = "queued"
    return True


async def drain(scans):
    next_run = 0
    while True:
        try:
            if not scans and time() >= next_run:
                maintain()
                next_run = time() + 60
            if scans:
                busy = await step(True)
            else:
                async with lock:
                    busy = await step(False)
            await asyncio.sleep(0.05 if busy else 2)
        except Exception as e:  # noqa: BLE001 - 后台任务边界隔离故障，仅记录类型以免暴露凭证
            log.error("观看同步队列异常 %s", type(e).__name__)
            await asyncio.sleep(5)


async def worker():
    # 只读扫描独立执行，避免大媒体库预览阻塞事件、暂停和解绑。
    async with asyncio.TaskGroup() as group:
        group.create_task(drain(True))
        group.create_task(drain(False))
