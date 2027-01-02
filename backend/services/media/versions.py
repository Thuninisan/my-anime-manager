"""共享媒体目录中的版本冲突检查与入库标签。"""

import asyncio
import logging
import re
from pathlib import Path
from xml.etree import ElementTree as ET

from fastapi import HTTPException
from sqlalchemy import select

from ...db import recovery
from ...db.connection import new_session
from ...db.models import DownloadEpisode, WorkflowRecovery
from ...db.torrents import media_operations
from ..torrent.preview_files import VIDEO_EXTENSIONS
from ..metadata.nfo.nfo_xml import generate_season_nfo, generate_tv_show_nfo, set_version_tag

logger = logging.getLogger(__name__)
submission_lock = asyncio.Lock()
PENDING = ".mam-bd-pending"


def target(op):
    return Path(op["target_path"].removesuffix(PENDING))


def videos(folder):
    if folder.is_dir():
        for path in folder.iterdir():
            if path.suffix.lower() in VIDEO_EXTENSIONS and path.is_file():
                yield path


def keys(path, ids):
    yield ("path", str(path.with_suffix("")).casefold())
    for eid in ids:
        if eid:
            yield ("episode", int(eid))
    match = re.search(r"(?i)S(\d+)E(\d+)(?:-E(\d+))?", path.stem)
    if match:
        season, first, last = match.groups()
        for number in range(int(first), min(int(last or first), int(first) + 10000) + 1):
            yield ("slot", path.parent, int(season), number)


def check_targets(files, allowed, replacing=None, rss_sort=None, *, owners=()):
    """在添加种子前同时检查路径、章节、待处理任务和已有视频。"""
    requested = {}
    for op in files:
        if op["action"] != "hardlink":
            continue
        path = target(op)
        for key in keys(path, op.get("episode_ids", [])):
            if key in requested:
                raise HTTPException(409, f"所选视频重复映射到同一集：{path.name}")
            requested[key] = path
    if not requested:
        raise HTTPException(422, "请至少选择一个视频")

    def check(path, ids=()):
        if any(key in requested for key in keys(path, ids)):
            raise HTTPException(409, f"该集已有视频或下载任务，请使用替换功能：{path.name}")

    for folder in {p.parent for p in requested.values()}:
        for path in videos(folder):
            if path not in allowed:
                check(path)
    with new_session() as session:
        for job in session.scalars(select(WorkflowRecovery).where(WorkflowRecovery.workflow_type == "direct_version")):
            for op in job.checkpoint.get("batch", []):
                check(target(op), op["episode_ids"])
        for row in session.scalars(select(DownloadEpisode).where(DownloadEpisode.download_path.is_not(None))):
            if any(o["kind"] == "RSS" and (o["sid"], o["sort"], o["path"]) ==
                   (row.bangumi_id, row.episode_number, row.download_path) for o in owners):
                continue
            if row.bangumi_id == replacing and (rss_sort is None or row.episode_number == rss_sort):
                continue
            if row.download_path:
                check(Path(row.download_path), [row.bangumi_episode_id])
    for op, pending in media_operations():
        path = target(op)
        if not pending and path in allowed and any(o["kind"] == "Torrent" and o["path"] == str(path) for o in owners):
            continue
        ids = op.get("episode_ids", [])
        if any(key in requested for key in keys(path, ids)) and (pending or path.is_file()):
            check(path, ids)


def recorded_bd(nfo):
    """单集或电影 NFO 丢失后，仅恢复与原视频身份一致的 BD 标记。"""
    for op, pending in media_operations():
        if pending or not op.get("is_bd"):
            continue
        media = target(op)
        if media.parent != nfo.parent or (nfo.name != "movie.nfo" and media.stem != nfo.stem):
            continue
        if media.is_file():
            stat = media.stat()
            if op.get("media_identity") == [stat.st_dev, stat.st_ino]:
                return True
    return False


def check_siblings(dest, allowed):
    requested = set(keys(dest, ()))
    for existing in videos(dest.parent):
        if existing not in allowed and requested.intersection(keys(existing, ())):
            raise FileExistsError(f"入库目标已有其他版本：{existing}")


def aggregate(flags):
    if not any(flags):
        return None
    return "BD" if all(flags) else "部分BD"


def refresh_show(show, completed=()):
    # qBittorrent 可能在下载时即创建完整大小的文件，不能提前计入版本统计。
    pending = set()
    with new_session() as session:
        for job in session.scalars(select(WorkflowRecovery).where(WorkflowRecovery.workflow_type == "direct_version")):
            if "path" in job.checkpoint:
                pending.add(Path(job.checkpoint["path"]))
            pending.update(target(op) for op in job.checkpoint.get("batch", []))
    pending.difference_update(completed)
    flags = []
    for folder in show.iterdir():
        if not folder.is_dir() or folder.is_symlink() or folder.name == "extras":
            continue
        season = []
        episode = None
        for media in videos(folder):
            if media in pending:
                continue
            nfo = media.with_suffix(".nfo")
            if not nfo.is_file():
                season.append(False)
                continue
            try:
                episode = ET.parse(nfo).getroot()
            except ET.ParseError:
                logger.exception("汇总版本时无法解析单集 NFO，按未确认 BD 处理：%s", nfo)
                season.append(False)
                continue
            season.append(any(tag.text == "BD" for tag in episode.findall("tag")))
        season_tag = aggregate(season)
        # 简介缺失时预生成可能跳过季和作品，用已入库单集中的季号补全。
        if season_tag and episode is not None and not (folder / "season.nfo").exists():
            number = episode.findtext("season", "")
            if number.isdecimal():
                subject = episode.findtext("uniqueid[@type='MamBangumiSubject']", "")
                generate_season_nfo(folder.name, "", "", "", int(number),
                                    int(subject) if subject.isdecimal() else 0, str(folder))
        if season:
            set_version_tag(folder / "season.nfo", season_tag)
        if not re.fullmatch(r"(?i)Season\s*0+|Specials", folder.name):
            flags.extend(season)
    if any(flags) and not (show / "tvshow.nfo").exists():
        generate_tv_show_nfo(show.name, "", "", str(show))
    set_version_tag(show / "tvshow.nfo", aggregate(flags))


def apply_version(files, is_bd):
    shows = set()
    updates = []
    for op in files:
        if op["action"] != "hardlink":
            continue
        path = target(op)
        stat = path.stat()
        signature = [stat.st_dev, stat.st_ino]
        if op.get("media_identity", signature) != signature:
            raise ValueError(f"视频已被替换，停止修改版本：{path}")
        op["media_identity"] = signature
        op["is_bd"] = is_bd
        if op.get("library_type") == "movie" and path.parent.name != "extras":
            nfo = path.parent / "movie.nfo"
        else:
            nfo = path.with_suffix(".nfo")
            if op.get("library_type") != "movie":
                shows.add(path.parent.parent)
        if not nfo.is_file():
            raise FileNotFoundError(f"入库版本更新缺少 NFO：{nfo}")
        updates.append(nfo)
    for nfo in updates:
        set_version_tag(nfo, "BD" if is_bd else None)
    for show in shows:
        refresh_show(show, [target(op) for op in files if op["action"] == "hardlink"])


def edit_version(info_hash, is_bd):
    """仅修改已有版本信息且仍指向原媒体的已完成任务。"""
    import json
    from ...db.models import TorrentCard

    with new_session() as session, session.begin():
        card = session.scalar(select(TorrentCard).where(TorrentCard.info_hash == info_hash))
        if card is None:
            raise HTTPException(404, "未找到种子记录")
        if (card.status != "completed" or "is_bd" not in card.extra_data
                or not card.completion_snapshot_json or recovery.read(session, "torrent_processing", info_hash)):
            raise HTTPException(409, "仅支持修改已完成入库的新任务")
        snapshot = json.loads(card.completion_snapshot_json)
        try:
            apply_version(snapshot["files"], is_bd)
        except (OSError, ValueError, ET.ParseError) as exc:
            logger.exception("修改 Torrent 版本时检查媒体或更新 NFO 失败：%s", info_hash)
            raise HTTPException(409, "媒体或 NFO 已变化，更新未完成，请检查日志后重试") from exc
        card.extra_data = {**card.extra_data, "is_bd": is_bd}
        card.completion_snapshot_json = json.dumps(snapshot, ensure_ascii=False)


def _install_downloads(state):
    # 旧任务直接下载至媒体目录，没有硬链接清单。
    from .linking import install_hardlink
    from ..subscriptions.cleanup import safe_path
    for source, destination in state.get("links", []):
        src, dest = safe_path(source), safe_path(destination)
        if not src.is_file():
            raise FileNotFoundError(f"源文件不存在，请检查 qBittorrent 和 MAM 的挂载路径：{src}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        install_hardlink(src, dest)


async def sync_completed_versions():
    """只处理新 RSS 和目录扫描任务，下载完成后按实际媒体重算季和作品标签。"""
    from ... import config
    from ...clients.qbittorrent import login as qb_login, get_torrents_by_hashes
    from ..metadata.refresh import write_lock
    from .library import is_movie_path

    pending = recovery.pending("direct_version")
    if not pending:
        return
    qb = await qb_login(config.QBITTORRENT_URL, config.QBITTORRENT_USERNAME, config.QBITTORRENT_PASSWORD)
    torrents = await get_torrents_by_hashes(qb, pending, raise_on_error=True)
    for info_hash in pending:
        torrent = torrents.get(info_hash)
        if torrent and torrent.get("progress", 0) < 1:
            continue
        async with write_lock:
            with recovery.new_session() as session, session.begin():
                job = recovery.read(session, "direct_version", info_hash)
                if not job:
                    continue
                state = job.checkpoint
                if "batch" in state:
                    if torrent:
                        try:
                            _install_downloads(state)
                        except (OSError, ValueError):
                            logger.exception("批量下载硬链接入库失败，稍后重试：%s", info_hash)
                            continue
                        for show in {target(op).parent.parent for op in state["batch"]}:
                            if show.is_dir():
                                refresh_show(show, [target(op) for op in state["batch"]])
                    session.delete(job)
                    continue
                row = session.get(DownloadEpisode, (state["subject"], state["sort"]))
                if torrent and row and row.info_hash == info_hash and row.download_path == state["path"]:
                    path = Path(row.download_path)
                    try:
                        _install_downloads(state)
                        apply_version([{
                            "action": "hardlink", "target_path": str(path),
                            "library_type": "movie" if is_movie_path(path) or path.parent.name == "extras" else "tv",
                        }], False)
                    except Exception:
                        logger.exception("RSS 硬链接入库或更新普通版标签失败，稍后重试：%s", path)
                        continue
                session.delete(job)


async def run_scheduler():
    while True:
        try:
            await sync_completed_versions()
        except Exception:
            logger.exception("检查直接下载任务完成状态以更新版本标签失败")
        await asyncio.sleep(60)
