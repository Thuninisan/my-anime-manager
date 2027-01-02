"""批量移交章节。只处理已核实归属的文件，按种子剩余章节决定是否保留做种。"""

import asyncio
import json
import os
from contextlib import AsyncExitStack
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import delete, select

from ... import config
from ...clients import qbittorrent as qb
from ...db.connection import new_session
from ...db.mapping_changes import rss_cleanup
from ...db.models import DownloadEpisode, Subscription, SubscriptionFeed, TorrentCard
from ..media import versions
from ..media.fonts import copy_subtitle
from ..subscriptions.cleanup import identity, safe_path, sidecars
from .download_options import coordinates, inventory


async def manifest(client, key, info):
    root = Path(info["save_path"])
    result = {}
    for item in await qb.get_torrent_files(client, key):
        name = Path(item["name"])
        if name.is_absolute() or ".." in name.parts:
            raise ValueError("旧种子文件路径越界")
        path = safe_path(root / name)
        result[str(path)] = identity(path)
    return result


async def check_sources(client, owners, new_hash):
    hashes = {o["hash"] for o in owners}
    if not new_hash or new_hash in hashes:
        raise HTTPException(409, "新种子哈希无效或与已有资源相同")
    tasks = await qb.get_torrents_by_hashes(client, sorted(hashes), raise_on_error=True)
    manifests = {}
    for key in hashes:
        if key not in tasks or tasks[key].get("progress", 0) < 1:
            raise HTTPException(409, f"旧种子不存在或尚未完成：{key[:12]}")
        files = await manifest(client, key, tasks[key])
        for owner in owners:
            if owner["hash"] != key:
                continue
            if identity(owner["path"]) != owner["media"] or owner["media"] not in files.values():
                raise HTTPException(409, f"媒体与旧种子文件不一致：{owner['path']}")
        manifests[key] = files
    return tasks, manifests


def verify_owners(session, owners):
    records = list(inventory(session))
    for owner in owners:
        expected = {k: v for k, v in owner.items() if k != "media"}
        if expected not in records:
            raise ValueError(f"下载期间章节归属或订阅状态发生变化：{owner['path']}")
        records.remove(expected)
    if {o["path"] for o in records} & {o["path"] for o in owners}:
        raise ValueError("待替换媒体仍由其他记录使用")
    return records


async def prepare(client, job):
    processing = job.checkpoint["processing"]
    owners = processing["owners"]
    key = job.business_key
    tasks, manifests = await check_sources(client, owners, key)
    new = (await qb.get_torrents_by_hashes(client, [key], raise_on_error=True))[key]
    new_files = await manifest(client, key, new)
    with new_session() as session:
        retained = verify_owners(session, owners)
        retired = {card.info_hash: json.loads(card.completion_snapshot_json).get("retired_sources", {})
                   for card in session.scalars(select(TorrentCard).where(TorrentCard.info_hash.in_(manifests)))
                   if card.completion_snapshot_json}
    old_paths = {safe_path(o["path"]) for o in owners}
    protected = {Path(o["path"]) for o in retained if o["path"]}
    folders = {p.parent for p in old_paths}
    for path in tuple(protected):
        if path.parent in folders:
            protected.update(sidecars(path))
    targets = {}
    subtitles = []
    for op in processing["files"]:
        src = safe_path(op.get("source_path") or Path(new["save_path"]) / op["torrent_path"])
        dst = safe_path(versions.target(op))
        if not identity(src) or ("torrent_path" in op and str(src) not in new_files):
            raise ValueError(f"待入库源文件缺失：{src}")
        if op["action"] == "copy":
            subtitles.append([str(src), str(dst), identity(src)])
            continue
        staged = safe_path(op["target_path"])
        if not staged.name.endswith(versions.PENDING) or identity(staged) != identity(src):
            raise ValueError(f"新视频临时文件与种子不符：{staged}")
        versions.check_siblings(dst, old_paths)
        if identity(dst) and dst not in old_paths:
            raise ValueError(f"替换路径已被占用：{dst}")
        targets[str(dst)] = [str(staged), identity(staged)]
    remove = {o["path"]: o["media"] for o in owners}
    for media in old_paths:
        for path in sidecars(media) - protected:
            if path in old_paths or not identity(path):
                continue
            if path.suffix.lower() == ".nfo" or "-thumb." in path.name:
                if any(Path(dest).with_suffix("") == media.with_suffix("") for dest in targets):
                    continue
            remove[str(path)] = identity(path)
    if len({dst for _, dst, _ in subtitles}) != len(subtitles):
        raise ValueError("多个字幕文件指向相同的入库路径")
    for _, dst, _ in subtitles:
        if identity(dst) and dst not in remove:
            raise ValueError(f"字幕目标已被其他文件占用：{dst}")
    sources = {}
    for h, files in manifests.items():
        root = Path(tasks[h]["save_path"])
        partial = any(o["hash"] == h for o in retained)
        moves = {}
        preserved = retired.get(h, {})
        signatures = [o["media"] for o in owners if o["hash"] == h]
        for name, sig in files.items():
            if not sig:
                continue
            path = Path(name)
            if path in protected or name in new_files:
                if name in remove:
                    raise ValueError(f"旧文件仍由其他资源使用：{name}")
                continue
            if partial:
                if sig in signatures:
                    preserved[name] = sig
                if name in remove:
                    # 直写文件仍属于旧种子，通过下载器移出媒体路径以保留做种。
                    dest = path.parent / ".mam-retired" / h / (path.name + ".retired")
                    if identity(dest):
                        raise ValueError(f"旧种子保留路径已被占用：{dest}")
                    moves[name] = str(dest)
                    preserved.pop(name, None)
                    preserved[str(dest)] = sig
            elif sig in signatures or preserved.get(name) == sig:
                remove[name] = sig
        sources[h] = dict(root=str(root), files=files, moves=moves, partial=partial, preserved=preserved)
    if set(remove) & {str(p) for p in protected}:
        raise ValueError("待清理文件与保留章节重叠")
    job.checkpoint["takeover"] = dict(sources=sources, targets=targets, remove=remove,
                                      subtitles=subtitles, root=new["save_path"])
    job.save(stage="takeover")


async def rename(client, key, root, src, dst, sig):
    if identity(dst) == sig and not identity(src):
        return
    if identity(src) != sig or identity(dst):
        raise ValueError(f"下载器改名前文件已变化：{src} → {dst}")
    if not await qb.rename_file(client, key, Path(src).relative_to(root).as_posix(),
                                Path(dst).relative_to(root).as_posix()):
        raise RuntimeError(f"下载器改名失败：{src} → {dst}")
    for _ in range(40):
        if identity(dst) == sig and not identity(src):
            return
        await asyncio.sleep(.25)
    raise TimeoutError(f"等待下载器改名超时：{dst}")


async def release_sources(client, job, state):
    for h, source in state["sources"].items():
        tasks = await qb.get_torrents_by_hashes(client, [h], raise_on_error=True)
        if h not in tasks:
            if source.get("deleting"):
                continue
            raise ValueError(f"旧种子已消失：{h}")
        files = await manifest(client, h, tasks[h])
        expected = dict(source["files"])
        for src, dst in source["moves"].items():
            if dst in files:
                expected[dst] = expected.pop(src)
        if expected != files:
            raise ValueError(f"旧种子文件清单发生变化：{h}")
        if source["partial"]:
            for src, dst in source["moves"].items():
                await rename(client, h, source["root"], src, dst, source["files"][src])
            continue
        source["deleting"] = True
        job.save()
        await qb.delete_torrent(client, h, delete_files=False)
        for _ in range(30):
            if not await qb.get_torrents_by_hashes(client, [h], raise_on_error=True):
                break
            await asyncio.sleep(.5)
        else:
            raise TimeoutError(f"等待旧种子移除超时：{h}")
    state["released"] = True
    job.save()


def commit(job, state):
    processing = job.checkpoint["processing"]
    owners = processing["owners"]
    removed = {o["path"] for o in owners}
    with new_session() as session, session.begin():
        job.guard(session)
        retained = verify_owners(session, owners)
        for h, source in state["sources"].items():
            if source["partial"] != any(o["hash"] == h for o in retained):
                raise ValueError("旧种子剩余章节已变化")
            card = session.scalar(select(TorrentCard).where(TorrentCard.info_hash == h))
            if not card or not any(o["hash"] == h and o["kind"] == "Torrent" for o in owners):
                continue
            if not source["partial"]:
                session.delete(card)
                continue
            snapshot = json.loads(card.completion_snapshot_json)
            snapshot["retired_sources"] = source["preserved"]
            snapshot["files"] = [op for op in snapshot["files"] if op["target_path"] not in removed
                                 and op["target_path"] not in state["remove"]]
            card.bangumi = sorted({coordinates(op)["subject_id"] for op in snapshot["files"]
                                   if op["action"] == "hardlink"})
            card.completion_snapshot_json = json.dumps(snapshot, ensure_ascii=False)
        for sid in {o["sid"] for o in owners if o["kind"] == "RSS"}:
            sorts = [o["sort"] for o in owners if o["kind"] == "RSS" and o["sid"] == sid]
            session.execute(delete(DownloadEpisode).where(DownloadEpisode.bangumi_id == sid,
                                                          DownloadEpisode.episode_number.in_(sorts)))
            if not any(o["kind"] == "RSS" and o["sid"] == sid for o in retained):
                for model in (DownloadEpisode, SubscriptionFeed, Subscription):
                    session.execute(delete(model).where(model.bangumi_id == sid))
        job.checkpoint.pop("takeover")
        processing.pop("owners")
        job.checkpoint["media_status"] = "completed"
        job.save_in_session(session, "version_tags")


async def finish(job):
    from ..subscriptions import episode_download, worker, initial_poll
    from ..metadata import refresh
    processing = job.checkpoint["processing"]
    owners = processing["owners"]
    key = job.business_key
    async with AsyncExitStack() as stack:
        subjects = sorted({o["sid"] for o in owners if o["kind"] == "RSS"})
        if subjects:
            await stack.enter_async_context(worker.maintenance())
        for sid in subjects:
            await stack.enter_async_context(episode_download.subscription_lock(sid))
            await initial_poll.cancel(sid)
            stack.enter_context(rss_cleanup(sid))
            refresh.ensure_idle(sid)
            await episode_download.wait_for_subscription(sid)
        await stack.enter_async_context(versions.submission_lock)
        await stack.enter_async_context(refresh.write_lock)
        client = await qb.login(config.QBITTORRENT_URL, config.QBITTORRENT_USERNAME, config.QBITTORRENT_PASSWORD)
        if "takeover" not in job.checkpoint:
            await prepare(client, job)
        state = job.checkpoint["takeover"]
        with new_session() as session:
            retained = verify_owners(session, owners)
        for h, source in state["sources"].items():
            if source["partial"] != any(o["hash"] == h for o in retained):
                raise ValueError("旧种子共享状态发生变化")
        # 每次恢复都核对新任务、旧文件及目标路径，避免上次检查后发生的外部修改。
        current = await qb.get_torrents_by_hashes(client, [key], raise_on_error=True)
        if key not in current or current[key]["progress"] < 1 or current[key]["save_path"] != state["root"]:
            raise ValueError("新种子缺失、未完成或保存路径发生变化")
        new_files = await manifest(client, key, current[key])
        allowed = {Path(o["path"]) for o in owners}
        for dst, (src, sig) in state["targets"].items():
            if sig not in new_files.values():
                raise ValueError(f"新视频已不在下载器文件清单中：{src}")
            versions.check_siblings(Path(dst), allowed | {Path(dst)})
            if identity(src) != sig and identity(dst) != sig:
                raise ValueError(f"新视频已丢失：{src}")
            if identity(dst) not in (None, sig, state["remove"].get(dst)):
                raise ValueError(f"替换目标发生变化：{dst}")
        for src, dst, sig in state["subtitles"]:
            if identity(src) != sig:
                raise ValueError(f"待复制的字幕已变化：{src}")
            if identity(dst) not in (None, state["remove"].get(dst), state.get("copied", {}).get(dst)):
                raise ValueError(f"目标字幕已变化：{dst}")
        if not state.get("released"):
            for path, sig in state["remove"].items():
                if identity(path) not in (None, sig):
                    raise ValueError(f"旧文件在清理前发生变化：{path}")
            await release_sources(client, job, state)
        for op in processing["files"]:
            if op["action"] != "hardlink":
                continue
            dst = str(versions.target(op))
            src, sig = state["targets"][dst]
            current = identity(dst)
            if current and current != sig:
                if current != state["remove"].get(dst):
                    raise ValueError(f"替换目标已被其他文件占用：{dst}")
                Path(dst).unlink()
            if processing.get("direct_root"):
                await rename(client, key, state["root"], src, dst, sig)
                op["direct_path"] = dst
                op["torrent_path"] = Path(dst).relative_to(state["root"]).as_posix()
            else:
                if not identity(dst):
                    os.link(src, dst)
                if identity(dst) != sig:
                    raise ValueError(f"新视频入库路径冲突：{dst}")
                if identity(src) == sig:
                    Path(src).unlink()
            op["target_path"] = dst
            op["media_identity"] = sig
        for name, sig in state["remove"].items():
            current = identity(name)
            if not current or current == state["targets"].get(name, [None, None])[1]:
                continue
            if current == state.get("copied", {}).get(name):
                continue
            if current != sig:
                raise ValueError(f"待清理文件已变化：{name}")
            Path(name).unlink()
        for src, dst, sig in state["subtitles"]:
            if dst in state.get("copied", {}):
                continue
            if identity(src) != sig or identity(dst):
                raise ValueError(f"字幕文件已经变化：{src} → {dst}")
            copy_subtitle(key, Path(src), Path(dst))
            state.setdefault("copied", {})[dst] = identity(dst)
            job.save()
        commit(job, state)
