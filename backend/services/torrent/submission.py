"""Submit a confirmed Torrent preview and dispatch its persisted processing plan."""

# 职责边界：本文件负责手动 Torrent 下载提交，从可信预览恢复请求、校验选择，
# 协调 qBittorrent 添加/文件优先级、下载前元数据生成、业务记录与检查点保存，
# 最后调用 recovery.start_monitor() 启动后处理；调用方是下载 API。
# 本文件不管理后台任务注册表、恢复调度、租约或后处理阶段，也不实现文件整理、
# 字体处理和预览搜索。API 仅转发请求；这里不导入 backend.api。
# 本轮保留既有 HTTPException、响应结构和外部副作用顺序；异常分层另行迁移。

import logging
import os
import re
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException

from ... import config, data
from ...clients import bangumi as bgm_client
from ...clients.qbittorrent import (
    add_torrent,
    delete_torrent,
    rename_file,
    get_torrent_files,
    login as qb_login,
    resume_torrent,
    set_file_priority,
)
from ...db import torrents as torrent_store
from ...utils.torrent_file_reader import read_torrent_file_list
from ...utils.torrent_hash import compute_info_hash
from . import replacement
from ..metadata import posters as rss_poster
from ..subscriptions.paths import resolve_episode_paths
from ..media.paths import format_download_path
from . import recovery
from .metadata import pre_generate_nfo
from ..media.planning import build_processing
from .preview import derive_series_name
from ..media import versions

logger = logging.getLogger(__name__)


async def _torrent_card_meta(bangumi_id: int) -> dict:
    """Resolve card metadata once at submission; reads never contact Bangumi."""
    if bangumi_id <= 0:
        return {}
    try:
        subject = await bgm_client.get_subject(bangumi_id)
        poster_path = await rss_poster.get_poster(bangumi_id)
        return {
            "show_name": subject.get("name_cn") or subject.get("name") or "",
            "bgm_rating": (subject.get("rating") or {}).get("score") or 0,
            "poster_url": rss_poster.poster_url(bangumi_id) if poster_path else "",
        }
    except Exception:
        logger.exception("Torrent 卡片元数据获取失败: Bangumi %s", bangumi_id)
        return {}


def _torrent_tags(torrent_name: str, files: list[dict]) -> tuple[str, str]:
    text = " ".join([torrent_name, *(f.get("torrent_path", "") for f in files if not f.get("is_subtitle"))])
    group = "ktnbytes" if re.search(r"ktnbytes|343-labs", torrent_name, re.I) else ""
    codec = "av1" if re.search(r"(?<![a-z0-9])(?:av1|av01)(?![a-z0-9])", text, re.I) else (
        "h265" if re.search(r"(?<![a-z0-9])(?:h[. _-]?265|x265|hevc)(?![a-z0-9])", text, re.I) else ""
    )
    return group, codec


def _torrent_show_name(snapshot: dict, files: list[dict]) -> str:
    videos = [item for item in files if not item.get("is_subtitle")]
    return next((item["bangumi_show_name"] for item in videos if item.get("bangumi_show_name")), "")


def resource_download_options(body: dict, *, is_admin: bool) -> dict | None:
    """按用户确认的映射检查资源与 RSS 订阅的重叠情况。"""
    from .preview_session import restore_download_request

    request = restore_download_request(body)
    if request["preview_snapshot"]["torrent"].get("resource_id") is None:
        return None
    files = request["files"]
    videos = [item for item in files if not item["is_subtitle"]]
    ids = {item["episode_mapping"]["bangumi"]["subject_id"] for item in videos}
    matches = [sub for sub in data.list_subscriptions() if sub["bangumi_id"] in ids]
    if not matches:
        return None

    histories = {sub["bangumi_id"]: data.get_all_episodes(sub["bangumi_id"]) for sub in matches}
    overlap = any(
        str(int(ref["episode_absolute"])) in histories.get(ref["subject_id"], {})
        for item in videos
        if (ref := item["episode_mapping"]["bangumi"])["episode_absolute"] is not None
    )
    reason = None
    if not is_admin:
        reason = "仅管理员可替换 RSS 资源"
    elif len(ids) != 1:
        reason = "替换时只能选择同一部番剧的视频"
    elif any(len(item["episode_ids"]) > 1 for item in videos):
        reason = "替换时不能合并章节，请逐集匹配"
    else:
        try:
            replacement.validate_mapping(matches[0]["bangumi_id"], files)
        except HTTPException as exc:
            if exc.status_code >= 500:
                raise
            reason = str(exc.detail)

    return {
        "subscriptions": [{"bangumi_id": sub["bangumi_id"], "name": sub["name"],
                           "count": len(histories[sub["bangumi_id"]])}
                          for sub in matches],
        "video_count": len(videos),
        "overlap": overlap,
        "disabled_reason": reason,
    }


def _prepare_request(body: dict) -> tuple[dict, dict | None]:
    """Restore trusted preview data and validate the selected download."""
    if "preview_id" not in body:
        raise HTTPException(409, "preview_schema_outdated: create a canonical preview")
    from .preview_session import restore_download_request
    body = restore_download_request(body)
    torrent_path = body.get("torrent_path", "")
    resource_id = body.get("resource_id")
    if resource_id is not None:
        from ...db import resources as resource_store
        try:
            source_record = resource_store.get_resource(int(resource_id))
        except (TypeError, ValueError):
            raise HTTPException(400, "无效的资源 ID")
        if source_record is None:
            raise HTTPException(404, "资源不存在")
        expected = resource_store.torrent_file_path(source_record["source"], source_record["source_id"])
        if Path(source_record["torrent_path"]) != expected:
            raise HTTPException(400, "资源种子路径无效")
        torrent_path = str(expected)
    files: list[dict] = body.get("files", [])
    replace_bangumi_id = body.get("replace_bangumi_id")

    if not torrent_path or not Path(torrent_path).is_file():
        raise HTTPException(400, "种子文件不存在")
    if not files:
        raise HTTPException(400, "文件列表为空")
    episodes = None
    if replace_bangumi_id is not None:
        try:
            replace_bangumi_id = int(replace_bangumi_id)
        except (TypeError, ValueError):
            raise HTTPException(400, "无效的订阅 ID")
        episodes = replacement.validate_mapping(replace_bangumi_id, files)

    body["torrent_path"] = torrent_path
    body["replace_bangumi_id"] = replace_bangumi_id
    return body, episodes


async def _build_record(
    info_hash: str, torrent_name: str, files: list[dict],
    preview_snapshot: dict, processing: dict,
) -> dict:
    """Build the business card and processing checkpoint saved in one transaction."""
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    encoding_group, video_codec = _torrent_tags(torrent_name, files)
    bangumi_ids = sorted({int(f["episode_mapping"]["bangumi"]["subject_id"]) for f in files if f["episode_mapping"]["bangumi"]["subject_id"]})
    card_meta = await _torrent_card_meta(bangumi_ids[0]) if bangumi_ids else {}
    record = {
        "info_hash": info_hash,
        "torrent_name": torrent_name,
        "show_name": card_meta.get("show_name") or _torrent_show_name(preview_snapshot, files),
        "bgm_rating": card_meta.get("bgm_rating", 0),
        "poster_url": card_meta.get("poster_url", ""),
        "status": "downloading",
        "created_at": now,
        "updated_at": now,
        "encoding_group": encoding_group,
        "video_codec": video_codec,
        "bangumi_ids": bangumi_ids,
    }
    record["is_bd"] = processing["is_bd"]
    record["processing"] = processing
    return record


def _direct_paths(processing, tv_root, info_hash):
    """在同一保存目录下为选中文件生成 qBittorrent 相对路径。"""
    roots = set()
    destinations = set()
    for op in processing["files"]:
        if "torrent_path" not in op:
            continue
        dest = Path(op["target_path"])
        root = next((Path(base) for base in (tv_root, config.MOVIE_HARDLINK_PATH)
                     if dest.is_relative_to(base)), None)
        if not root or not root.is_absolute() or ".." in dest.parts or not dest.resolve().is_relative_to(root.resolve()):
            raise HTTPException(422, f"下载目标超出媒体目录：{dest}")
        roots.add(root)
        # 需加工的字幕保留做种原件，避免改写下载器校验的内容。
        if op["action"] == "copy" and (processing.get("replace_bangumi_id") is not None
                or (config.FONTINASS_ENABLED and dest.suffix.lower() == ".ass")):
            dest = dest.parent / ".mam-subtitles" / info_hash / dest.name
        if dest in destinations:
            raise HTTPException(409, f"多个种子文件指向相同下载目标：{dest}")
        destinations.add(dest)
        if dest.exists() or dest.is_symlink():
            raise HTTPException(409, f"下载目标已存在：{dest}")
        op["direct_path"] = str(dest)
    base = Path(os.path.commonpath(roots))
    processing["direct_root"] = str(base)
    return str(base)


async def _rename_selected(client, info_hash, processing):
    base = Path(processing["direct_root"])
    for op in processing["files"]:
        if "direct_path" not in op:
            continue
        name = Path(op["direct_path"]).relative_to(base).as_posix()
        old = op["torrent_path"]
        if old != name and not await rename_file(client, info_hash, old, name):
            raise RuntimeError(f"qBittorrent 文件重命名冲突：{old} → {name}")
        op["torrent_path"] = name


async def submit_download(body: dict) -> dict:
    async with versions.submission_lock:
        return await _submit_download(body)


async def _submit_download(body: dict) -> dict:
    """选择性下载，按提交时配置直写媒体目录或完成后建立硬链接。"""
    body, episodes = _prepare_request(body)
    torrent_path = body["torrent_path"]
    resource_id = body.get("resource_id")
    torrent_name = body.get("torrent_name", "")
    files: list[dict] = body.get("files", [])
    uploaded_subtitles: list[dict] = body.get("uploaded_subtitles", [])
    preview_snapshot = body["preview_snapshot"]
    replace_bangumi_id = body.get("replace_bangumi_id")

    use_links = config.HARDLINK_ENABLED
    hardlink_root = config.RSS_DOWNLOAD_PATH or config.QBITTORRENT_SAVE_PATH

    from ..media.library import prepare_library
    prepare_library(files + uploaded_subtitles, preview_snapshot, hardlink_root, replace_bangumi_id)

    # ── Read the full file list from the torrent ──
    try:
        full_file_list = read_torrent_file_list(torrent_path)
    except Exception as e:
        raise HTTPException(400, f"无法读取种子文件: {e}")

    # Build a set of torrent paths that should be downloaded
    download_set: set[str] = {f["torrent_path"] for f in files}

    # ── Login to qBittorrent ──
    try:
        client = await qb_login(
            config.QBITTORRENT_URL,
            config.QBITTORRENT_USERNAME,
            config.QBITTORRENT_PASSWORD,
        )
    except Exception as e:
        raise HTTPException(500, f"qBittorrent 连接失败: {e}")

    old_links = set()
    if replace_bangumi_id is not None:
        _, old_links = await replacement.old_files(
            client, replace_bangumi_id, episodes, compute_info_hash(torrent_path),
        )
        for item in files + uploaded_subtitles:
            if item.get("library_plan"):
                continue
            sort = int(item["episode_mapping"]["bangumi"]["episode_absolute"])
            recorded = episodes.get(str(sort), {}).get("download_path")
            if recorded and Path(recorded).is_relative_to(hardlink_root):
                item["replacement_target"] = str(Path(recorded).relative_to(hardlink_root))
                continue
            sub, _, _ = resolve_episode_paths(replace_bangumi_id, sort)
            tvdb_episode_number = sort + (sub.get("tvdb", {}).get("ep_offset") or 0)
            rel = format_download_path(config.RSS_PATH_TEMPLATE, sub, sort=sort, tvdb_episode=tvdb_episode_number).lstrip("/")
            item["replacement_target"] = str(Path(rel).with_suffix(Path(item["torrent_path"]).suffix))

    # ── Derive series name for path template ──
    series_name = derive_series_name(preview_snapshot, files)

    context = {
        "torrent_name": torrent_name,
        "files": files,
        "uploaded_subtitles": uploaded_subtitles,
        "hardlink_root": hardlink_root,
        "series_name": series_name,
        "is_bd": body.get("is_bd", False),
        "replace_bangumi_id": replace_bangumi_id,
        "replaced_history": episodes if replace_bangumi_id is not None else None,
    }
    processing = build_processing(context)
    operations = processing["files"]
    versions.check_targets(operations, old_links, replace_bangumi_id)
    for item, op in zip(files, operations):
        if op["action"] == "hardlink":
            item["download_path"] = str(versions.target(op))
    if use_links:
        try:
            download_path = str(config.download_source())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    else:
        download_path = _direct_paths(processing, hardlink_root, compute_info_hash(torrent_path))
    # ── Add torrent (paused) ──
    try:
        submission = {}
        info_hash = await add_torrent(client, torrent_path, download_path, torrent_name, submission_result=submission)
        logger.info("种子已添加 [%s]: hash=%s", torrent_name, info_hash[:12])
    except Exception as e:
        raise HTTPException(500, f"添加种子失败: {e}")

    if not submission["created_new"]:
        raise HTTPException(409, "该种子已在 qBittorrent 中，未修改已有下载任务")

    # ── Set file priorities: 1 for files we want, 0 for the rest ──
    try:
        # Get file list from qBittorrent to map paths → indices
        qb_files = await get_torrent_files(client, info_hash)
        skip_indices: list[int] = []
        download_indices: list[int] = []
        for idx, f in enumerate(qb_files):
            fname = f.get("name", "")
            if fname in download_set:
                download_indices.append(idx)
            else:
                skip_indices.append(idx)

        if {qb_files[i]["name"] for i in download_indices} != download_set:
            raise ValueError("qBittorrent 文件列表与选中文件不一致")
        if skip_indices:
            await set_file_priority(client, info_hash, skip_indices, 0)
            logger.info("跳过 %d 个文件", len(skip_indices))

        if download_indices:
            await set_file_priority(client, info_hash, download_indices, 1)
            logger.info("下载 %d 个文件", len(download_indices))
        if not use_links:
            await _rename_selected(client, info_hash, processing)
    except Exception as e:
        logger.exception("设置选择性下载或文件保存路径失败：%s", info_hash)
        try:
            await delete_torrent(client, info_hash, delete_files=False)
        except Exception:
            logger.exception("清理路径配置失败的暂停任务失败：%s", info_hash)
        raise HTTPException(502, f"设置 qBittorrent 文件下载路径或优先级失败：{e}") from e

    # ── Generate NFO + images BEFORE resuming (if metadata provided) ──
    nfo_generated = await pre_generate_nfo(
        preview_snapshot, files, torrent_name, hardlink_root, series_name,
    )

    for item, op in zip(files, operations):
        if item.get("retry_plan"):
            op["retry_plan"] = item["retry_plan"]
        elif not nfo_generated and op["action"] == "hardlink" and not item.get("library_plan"):
            op["retry_series"] = series_name

    # ── Resume download ──
    try:
        await resume_torrent(client, info_hash)
        logger.info("下载已恢复 [%s]", torrent_name)
    except Exception as e:
        raise HTTPException(500, f"恢复下载失败: {e}")

    # Persist the card and minimal file operations together before dispatching.
    record = await _build_record(info_hash, torrent_name, files, preview_snapshot, processing)
    try:
        torrent_store.save_torrent(record)
    except Exception as e:
        logger.exception("保存 Torrent 记录失败: %s", info_hash)
        raise HTTPException(500, f"种子已开始下载，但保存记录失败: {e}")
    recovery.start_monitor(record, resumed=False)

    # Clean up the temp torrent file (already added to qBittorrent)
    if resource_id is None:
        Path(torrent_path).unlink(missing_ok=True)

    return {
        "ok": True,
        "info_hash": info_hash,
        "message": f"种子已添加，选择性下载 {len(download_indices)}/{len(qb_files)} 个文件。"
                   + ("下载完成后自动创建硬链接。" if use_links else "直接下载到媒体目录。"),
    }
