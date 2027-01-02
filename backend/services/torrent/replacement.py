"""Finalize a manually supplied torrent after every selected video is linked."""

import asyncio
import errno
import logging
import os
from pathlib import Path

from fastapi import HTTPException

from ... import config, data
from ...db.download_history import finish_source_removal
from ..subscriptions import cleanup
from ..media.versions import check_siblings
from ...clients.qbittorrent import get_torrent_files, get_torrents_by_hashes, login as qb_login, rename_file
from ..subscriptions.paths import resolve_episode_paths

logger = logging.getLogger(__name__)


def validate_mapping(bangumi_id: int, files: list[dict]) -> dict[str, dict]:
    """Require one video for every recorded episode of this subscription."""
    from ...db.mapping_changes import ensure_idle
    ensure_idle(bangumi_id)
    sub, _, _ = resolve_episode_paths(bangumi_id, 1)
    if sub.get("active") != 0:
        raise HTTPException(409, "连载中的订阅不允许替换")
    episodes = data.get_all_episodes(bangumi_id)
    if not episodes:
        raise HTTPException(400, "此订阅没有可替换的下载记录")
    expected = {int(sort) for sort in episodes}
    mapped = [int(f["episode_mapping"]["bangumi"]["episode_absolute"] or 0) for f in files if not f.get("is_subtitle")]
    if any(int(f["episode_mapping"]["bangumi"]["subject_id"] or 0) != bangumi_id for f in files):
        raise HTTPException(400, "新文件包含其他 Bangumi 条目的映射")
    if len(mapped) != len(set(mapped)) or set(mapped) != expected:
        raise HTTPException(400, "新视频必须逐集覆盖全部 RSS 下载记录，且不能重复映射")
    if any(not ep.get("info_hash") for ep in episodes.values()):
        raise HTTPException(400, "部分 RSS 下载记录没有种子哈希，无法安全清理")
    return episodes


async def old_files(qb, bangumi_id: int, episodes: dict[str, dict], new_hash: str) -> tuple[list[str], set[Path]]:
    """Find old qBittorrent data and its media hardlinks before linking."""
    hashes = sorted({str(ep["info_hash"]) for ep in episodes.values()})
    if new_hash in hashes:
        raise HTTPException(400, "新种子与现有 RSS 种子相同")
    torrents = await get_torrents_by_hashes(qb, hashes)
    if set(torrents) != set(hashes):
        raise HTTPException(400, "部分 RSS 种子已不在 qBittorrent 中")
    old_inodes: set[tuple[int, int]] = set()
    for h in hashes:
        base = Path(torrents[h]["save_path"])
        for item in await get_torrent_files(qb, h):
            path = base / item["name"]
            if path.is_file():
                stat = path.stat()
                old_inodes.add((stat.st_dev, stat.st_ino))
    if not old_inodes:
        raise HTTPException(400, "未找到 RSS 本地文件")
    links: set[Path] = set()
    for sort in episodes:
        _, season_dir, _ = resolve_episode_paths(bangumi_id, int(sort))
        root = Path(season_dir)
        if root.is_dir():
            for path in root.iterdir():
                if path.is_file():
                    stat = path.stat()
                    if (stat.st_dev, stat.st_ino) in old_inodes:
                        links.add(path)
    return hashes, links


def prune_empty_directories(media_paths: set[Path]) -> None:
    """仅尝试移除旧番剧的空季目录和作品目录，不向上删除媒体库。"""
    root = Path(config.RSS_DOWNLOAD_PATH or config.QBITTORRENT_SAVE_PATH)
    folders = set()
    for path in media_paths:
        if path.is_relative_to(root) and len(path.relative_to(root).parts) >= 3:
            folders.update((path.parent, path.parent.parent))
    for folder in sorted(folders, key=lambda path: len(path.parts), reverse=True):
        try:
            cleanup.safe_path(folder).rmdir()
        except FileNotFoundError:
            continue
        except OSError as exc:
            if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                logger.warning("版本替换后无法移除旧目录 %s: %s", folder, exc)


async def finalize(info_hash: str, bangumi_id: int, expected: dict[str, dict],
                   linked: set[Path] | None, required: int, *, job) -> bool:
    """新视频就绪后复用 RSS 清理流程，最后确认媒体路径并移除订阅。"""
    from ..subscriptions.source_removal import locked_subscription

    if not linked or len(linked) != required:
        logger.error("版本替换未完成: bangumi=%s linked=%s required=%s", bangumi_id, len(linked or ()), required)
        return False
    async with locked_subscription(bangumi_id):
        if data.get_all_episodes(bangumi_id) != expected:
            logger.error("版本替换期间 RSS 历史已变化: bangumi=%s", bangumi_id)
            return False
        client = await qb_login(config.QBITTORRENT_URL, config.QBITTORRENT_USERNAME, config.QBITTORRENT_PASSWORD)
        _, old_links = await old_files(client, bangumi_id, expected, info_hash)
        # 历史记录可能缺少实际路径，补入按旧种子文件识别出的媒体硬链接。
        media_paths = {cleanup.safe_path(row["download_path"]) for row in expected.values() if row.get("download_path")}
        for media in media_paths - old_links:
            if cleanup.identity(media):
                raise ValueError(f"RSS 记录与旧种子文件不一致，停止清理：{media}")
        episodes = dict(expected)
        for path in old_links - media_paths:
            if path.suffix.lower() in cleanup.MEDIA:
                episodes[str(path)] = {"download_path": str(path)}
                media_paths.add(path)
        plan = await cleanup.plan(bangumi_id, {"episodes": episodes}, replacement_hash=info_hash)
        for warning in plan["warnings"]:
            logger.info("版本替换清理: bangumi=%s %s", bangumi_id, warning)
        targets = {}
        for path in linked:
            if not path.name.endswith(".mam-bd-pending") or not cleanup.identity(path):
                raise ValueError(f"替换临时文件缺失或路径无效：{path}")
            target = path.with_name(path.name.removesuffix(".mam-bd-pending"))
            if cleanup.identity(target) and target not in old_links:
                raise ValueError(f"替换目标已有非本订阅文件：{target}")
            check_siblings(target, old_links)
            targets[path] = target
        planned = {Path(item["path"]) for item in plan["files"]}
        if any(target not in planned and cleanup.identity(target) for target in targets.values()):
            raise ValueError("替换目标与受保护的媒体文件重叠，停止替换")
        task = {"bangumi_id": bangumi_id, "replacement_hash": info_hash, "plan": plan, "results": []}
        if job.checkpoint["processing"].get("direct_root"):
            # 下载器必须知道最终文件名，清理后不能直接在本地改名。
            job.checkpoint["direct_replace"] = {
                "task": task, "targets": [[str(src), str(dst), cleanup.identity(src)] for src, dst in targets.items()],
                "old_paths": [str(path) for path in media_paths],
            }
            job.save(stage="direct_replace")
            await _finish_direct(job, client, info_hash)
            return True
        await cleanup.execute(task, lambda _: None)
        for path, target in targets.items():
            os.replace(path, target)
        prune_empty_directories(media_paths)
        finish_source_removal(bangumi_id, "primary", expected, last_source=True)
        return True

async def resume_direct(job, info_hash):
    from ..subscriptions.source_removal import locked_subscription

    processing = job.checkpoint["processing"]
    async with locked_subscription(processing["replace_bangumi_id"]):
        client = await qb_login(config.QBITTORRENT_URL, config.QBITTORRENT_USERNAME, config.QBITTORRENT_PASSWORD)
        await _finish_direct(job, client, info_hash)


async def _finish_direct(job, client, info_hash):
    processing = job.checkpoint["processing"]
    state = job.checkpoint["direct_replace"]
    root = Path(processing["direct_root"])
    subject = processing["replace_bangumi_id"]
    expected = processing["replaced_history"]
    if data.get_all_episodes(subject) != expected:
        raise ValueError("直接下载替换期间订阅记录已变化，停止清理")
    names = {item["name"] for item in await get_torrent_files(client, info_hash)}
    if not state.get("cleaned"):
        for src, _, signature in state["targets"]:
            if cleanup.identity(src) != signature or Path(src).relative_to(root).as_posix() not in names:
                raise ValueError(f"待替换视频与下载器记录不一致：{src}")
        await cleanup.execute(state["task"], lambda _: job.save())
        state["cleaned"] = True
        job.save()
    for src, dst, signature in state["targets"]:
        old = Path(src).relative_to(root).as_posix()
        new = Path(dst).relative_to(root).as_posix()
        if new not in names:
            if old not in names or cleanup.identity(src) != signature or cleanup.identity(dst):
                raise ValueError(f"替换文件状态变化，停止改名：{src} → {dst}")
            if not await rename_file(client, info_hash, old, new):
                raise RuntimeError(f"qBittorrent 替换文件改名失败：{old} → {new}")
        for _ in range(20):
            if cleanup.identity(dst) == signature:
                break
            await asyncio.sleep(0.25)
        else:
            raise RuntimeError(f"等待 qBittorrent 确认替换路径超时：{dst}")
    for op in processing["files"]:
        if op["action"] == "hardlink":
            op["direct_path"] = op["target_path"].removesuffix(".mam-bd-pending")
            op["torrent_path"] = Path(op["direct_path"]).relative_to(root).as_posix()
    prune_empty_directories({Path(value) for value in state["old_paths"]})
    finish_source_removal(subject, "primary", expected, last_source=True)
