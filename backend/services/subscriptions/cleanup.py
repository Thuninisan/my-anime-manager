"""按已记录的文件归属清理旧订阅，不递归删除作品目录。"""

import asyncio
import logging
from pathlib import Path

from sqlalchemy import select

from ..media.library import is_movie_path
from ... import config
from ...clients import qbittorrent as qb
from ...db.connection import new_session
from ...db.models import DownloadEpisode, TorrentCard, WorkflowRecovery
from ...db.download_episode_mapping import as_dict

MEDIA = {".mkv", ".mp4", ".mka", ".avi", ".m2ts", ".ts", ".mov", ".wmv", ".flv", ".webm"}
SIDECARS = {".nfo", ".ass", ".ssa", ".srt", ".sub", ".idx", ".vtt", ".sup"}
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


def safe_path(value):
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or len(path.parts) < 3:
        raise ValueError(f"无法安全确认文件路径：{path}")
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise ValueError(f"文件路径包含符号链接，已保留：{path}")
    return path


async def delete_episode_files(client, episode):
    """仅移除与下载源身份一致的媒体库硬链接，旧任务仍由下载器直接删除。"""
    info_hash = episode["info_hash"]
    media = safe_path(episode["download_path"]) if episode.get("download_path") else None
    signature = None
    if media and media.is_file():
        tasks = await qb.get_torrents_by_hashes(client, [info_hash], raise_on_error=True)
        root = Path(tasks[info_hash]["save_path"]) if info_hash in tasks else None
        if root and root.name == info_hash:
            for item in await qb.get_torrent_files(client, info_hash):
                source = safe_path(root / item["name"])
                if source.is_relative_to(root) and source != media and source.is_file() and source.samefile(media):
                    signature = identity(media)
                    break
            if signature is None:
                raise ValueError(f"媒体文件与下载源不一致，停止删除：{media}")
    await qb.delete_torrent(client, info_hash, delete_files=True)
    if signature and media.exists():
        if identity(media) != signature:
            raise ValueError(f"媒体文件已变化，保留文件：{media}")
        media.unlink()


def ownership(bangumi_id, retained_episodes=None, *, replacement_hash=None):
    with new_session() as session:
        rows = list(session.scalars(select(DownloadEpisode).where(DownloadEpisode.bangumi_id != bangumi_id)))
        paths = {str(Path(row.download_path)) for row in rows if row.download_path}
        for value in tuple(paths):
            if Path(value).suffix.lower() in MEDIA:
                paths.update(str(path) for path in sidecars(Path(value)))
        hashes = {row.info_hash.lower() for row in rows if row.info_hash}
        # Torrent 合集的任务和媒体路径也不能被 RSS 清理误删。
        cards = list(session.scalars(select(TorrentCard)))
        hashes.update(card.info_hash.lower() for card in cards)
        def collect(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    if isinstance(child, str) and "path" in key and Path(child).is_absolute():
                        paths.add(str(Path(child)))
                    else:
                        collect(child)
            elif isinstance(value, list):
                for child in value:
                    collect(child)
        for card in cards:
            collect(card.extra_data)
            if card.completion_snapshot_json:
                import json
                collect(json.loads(card.completion_snapshot_json))
        replacement_found = False
        for job in session.scalars(select(WorkflowRecovery).where(WorkflowRecovery.workflow_type == "torrent_processing")):
            processing = job.checkpoint.get("processing") or {}
            if any(o["sid"] == bangumi_id and o["kind"] == "RSS" for o in processing.get("owners", [])):
                raise ValueError("当前订阅正在进行章节替换，请等待完成后再修改映射")
            if processing.get("replace_bangumi_id") == bangumi_id:
                if replacement_hash and job.business_key == replacement_hash:
                    # 当前任务的历史快照指向待清理的旧文件，只保护新目标及其元数据。
                    replacement_found = True
                    collect(processing["files"])
                    for operation in processing["files"]:
                        if operation["action"] == "hardlink":
                            target = Path(operation["target_path"].removesuffix(".mam-bd-pending"))
                            paths.update(str(p) for p in sidecars(target) if p.suffix.lower() == ".nfo"
                                         or p.suffix.lower() in IMAGES)
                    continue
                raise ValueError("当前订阅正在进行版本替换，请等待完成后再修改映射")
            collect(job.checkpoint)
        if replacement_hash and not replacement_found:
            raise ValueError("未找到当前版本替换任务，停止清理")
    for row in (retained_episodes or {}).values():
        if row.get("download_path"):
            media = Path(row["download_path"])
            paths.update(str(path) for path in sidecars(media))
        if row.get("info_hash"):
            hashes.add(row["info_hash"].lower())
    return paths, hashes


def shared(path, protected):
    path = Path(path)
    for value in protected:
        other = Path(value)
        if path == other or path.is_relative_to(other):
            return True
        if path.name in {"tvshow.nfo", "season.nfo"} and other.is_relative_to(path.parent):
            return True
    return False


def nfo_conflict(bangumi_id, path, mapping):
    """共享的剧集或季元数据只有在平台坐标兼容时才能重建。"""
    protected, _ = ownership(bangumi_id)
    if not shared(path, protected):
        return False
    with new_session() as session:
        rows = session.scalars(select(DownloadEpisode).where(DownloadEpisode.bangumi_id != bangumi_id))
        owners = [row for row in rows if row.download_path and Path(row.download_path).is_relative_to(path.parent)]
        if not owners:
            return True
        for row in owners:
            old = as_dict(row) or {}
            for provider in ("tmdb", "tvdb"):
                if old.get(f"{provider}_series_id") != mapping[provider]["series_id"]:
                    return True
                if path.name == "season.nfo" and old.get(f"{provider}_season_number") != mapping[provider]["season_number"]:
                    return True
    return False


def sidecars(media):
    """仅接纳与媒体同 stem 的已知字幕、NFO 和缩略图。"""
    found = {media, media.with_suffix(".nfo")}
    if media.parent.is_dir():
        for path in media.parent.iterdir():
            if path.name.startswith(media.stem + ".") and path.suffix.lower() in SIDECARS:
                found.add(path)
            if path.name.startswith(media.stem + "-thumb.") and path.suffix.lower() in IMAGES:
                found.add(path)
    return found


def identity(path):
    safe_path(path)
    try:
        stat = Path(path).stat()
    except FileNotFoundError:
        return None
    if not Path(path).is_file():
        raise ValueError(f"目标不是普通文件：{path}")
    return [stat.st_dev, stat.st_ino]


async def plan(bangumi_id, snapshot, *, retained_episodes=None, include_series_metadata=True, replacement_hash=None):
    protected, protected_hashes = ownership(bangumi_id, retained_episodes, replacement_hash=replacement_hash)
    files, warnings, torrents = set(), [], []
    hashes = sorted({row["info_hash"].lower() for row in snapshot["episodes"].values() if row.get("info_hash")})
    if any(value in protected_hashes for value in hashes):
        raise ValueError("旧订阅的种子也被其他下载记录或 Torrent 合集使用，不能自动清理")
    if replacement_hash:
        # 手动入库的其他季或视频可能没有数据库记录，也应保留共用元数据。
        media_paths = {safe_path(row["download_path"]) for row in snapshot["episodes"].values()
                       if row.get("download_path")}
        seasons = {path.parent for path in media_paths}
        for folder in seasons | {season.parent for season in seasons}:
            if folder.is_dir():
                for entry in folder.iterdir():
                    if (entry.is_dir() and entry not in seasons) or (
                            entry.suffix.lower() in MEDIA and entry not in media_paths):
                        protected.add(str(entry))
    for row in snapshot["episodes"].values():
        if row.get("download_path"):
            media = safe_path(row["download_path"])
            files.update(sidecars(media))
            if not include_series_metadata:
                continue
            if is_movie_path(media):
                # 电影可能包含分别下载的附加内容，保留共享图片与元数据。
                continue
            season, show = media.parent, media.parent.parent
            for folder, names in ((season, {"season.nfo"}), (show, {"tvshow.nfo"})):
                if any(Path(value).is_relative_to(folder) for value in protected):
                    warnings.append(f"共享目录元数据保留：{folder}")
                    continue
                files.update(folder / name for name in names)
                if folder.is_dir():
                    for path in folder.iterdir():
                        image_names = {"folder", "poster", "fanart", "backdrop", "landscape", "logo", "clearlogo", "banner"}
                        if path.suffix.lower() in IMAGES and (path.stem in image_names or (
                                folder == season and path.stem.startswith("season") and path.stem.endswith("-poster"))):
                            files.add(path)
        elif not row.get("info_hash"):
            warnings.append("下载记录缺少实际媒体路径与种子信息，无法定位的文件将保留")
    if hashes:
        client = await qb.login(config.QBITTORRENT_URL, config.QBITTORRENT_USERNAME, config.QBITTORRENT_PASSWORD)
        info = await qb.get_torrents_by_hashes(client, hashes, raise_on_error=True)
        for info_hash in hashes:
            if info_hash not in info:
                continue
            root = safe_path(str(Path(info[info_hash]["save_path"]) / "placeholder")).parent
            listed = await qb.get_torrent_files(client, info_hash)
            torrent_paths = []
            for item in listed:
                relative = Path(item["name"])
                if relative.is_absolute() or ".." in relative.parts:
                    raise ValueError("qBittorrent 文件清单包含越界路径，已停止清理")
                path = safe_path(str(root / relative))
                if shared(path, protected):
                    raise ValueError(f"种子包含共享文件，无法删除：{path}")
                torrent_paths.append(str(path))
                if include_series_metadata or (
                        path.suffix.lower() in MEDIA | SIDECARS
                        and path.name not in {"tvshow.nfo", "season.nfo"}):
                    files.add(path)
                if path.suffix.lower() in MEDIA:
                    files.update(sidecars(path))
            # 种子夹带作品/季元数据时，改为仅移除任务并按单集清单删除文件。
            torrents.append({"hash": info_hash, "files": torrent_paths,
                             "delete_files": include_series_metadata or all(Path(value) in files for value in torrent_paths)})
    output = []
    for path in sorted(files):
        if shared(path, protected):
            warnings.append(f"共享文件保留：{path}")
            continue
        output.append({"path": str(path), "identity": identity(path)})
    return {"files": output, "torrents": torrents, "warnings": sorted(set(warnings)),
            "media_count": sum(Path(item["path"]).suffix.lower() in MEDIA for item in output),
            "nfo_count": sum(Path(item["path"]).suffix.lower() == ".nfo" for item in output)}


async def execute(task, persist):
    plan = task["plan"]
    retained = task.get("retained_episodes")
    replacement_hash = task.get("replacement_hash")
    protected, protected_hashes = ownership(task["bangumi_id"], retained, replacement_hash=replacement_hash)
    for torrent in plan["torrents"]:
        if torrent["hash"] in protected_hashes:
            raise ValueError("种子在预览后被其他记录使用，停止删除")
    # 删除前一次性检查整个清单，拒绝新出现或被替换的文件。
    for item in plan["files"]:
        current = identity(item["path"])
        if current is not None and current != item["identity"]:
            raise ValueError(f"文件在预览后被替换或新建，请重新预览：{item['path']}")
        if shared(item["path"], protected):
            raise ValueError(f"文件在预览后被其他记录使用：{item['path']}")
    task["deletion_started"] = True
    persist(task)
    if plan["torrents"]:
        client = await qb.login(config.QBITTORRENT_URL, config.QBITTORRENT_USERNAME, config.QBITTORRENT_PASSWORD)
        for torrent in plan["torrents"]:
            info_hash = torrent["hash"]
            if info_hash in task.get("deleted_hashes", []):
                continue
            current_paths, current_hashes = ownership(task["bangumi_id"], retained, replacement_hash=replacement_hash)
            if info_hash in current_hashes or any(shared(path, current_paths) for path in torrent["files"]):
                raise ValueError("旧种子或文件已被其他记录使用，停止清理")
            current = await qb.get_torrents_by_hashes(client, [info_hash], raise_on_error=True)
            if current:
                listed = await qb.get_torrent_files(client, info_hash)
                root = Path(current[info_hash]["save_path"])
                actual = sorted(str(safe_path(str(root / item["name"]))) for item in listed)
                if actual != sorted(torrent["files"]):
                    raise ValueError("种子文件清单在预览后发生变化，停止删除")
                # 新版本可能复用原视频路径，避免下载器异步删除刚安装的新硬链接。
                delete_files = not replacement_hash and torrent.get("delete_files", True)
                await qb.delete_torrent(client, info_hash, delete_files=delete_files)
                for _ in range(20):
                    if not await qb.get_torrents_by_hashes(client, [info_hash], raise_on_error=True):
                        break
                    await asyncio.sleep(0.5)
                else:
                    raise ValueError(f"qBittorrent 任务未删除：{info_hash}")
            task.setdefault("deleted_hashes", []).append(info_hash)
            task["results"].append({"path": info_hash, "status": "success", "message": "种子任务已删除"})
            persist(task)
    for item in plan["files"]:
        path = safe_path(item["path"])
        try:
            current_paths, _ = ownership(task["bangumi_id"], retained, replacement_hash=replacement_hash)
            if shared(path, current_paths):
                raise ValueError("文件已被其他记录使用，停止清理")
            current = identity(path)
            if current is not None and current != item["identity"]:
                raise ValueError("文件已被替换，停止删除")
            path.unlink(missing_ok=True)
            task["results"].append({"path": str(path), "status": "success", "message": "文件已清理"})
        except Exception as exc:
            task["results"].append({"path": str(path), "status": "failed", "message": str(exc)})
            persist(task)
            raise
        persist(task)
    if not replacement_hash:
        from ..media.versions import refresh_show
        for show in {Path(item["path"]).parent.parent for item in plan["files"]
                     if Path(item["path"]).suffix.lower() in MEDIA}:
            if (show / "tvshow.nfo").is_file():
                try:
                    refresh_show(show)
                except Exception:
                    logging.getLogger(__name__).exception("订阅清理后更新版本标签失败：%s", show)
