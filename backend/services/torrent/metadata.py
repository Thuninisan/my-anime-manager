"""在下载开始前生成常规番剧及独立入库计划的元数据。"""

import logging
from pathlib import Path

from ..media.library import movie_images, write_plan

logger = logging.getLogger(__name__)


async def pre_generate_nfo(preview_snapshot, files, torrent_name, hardlink_root, series_name):
    seen = set()
    nfo_episodes = []
    for item in files:
        if item.get("is_subtitle"):
            continue
        if plan := item.get("library_plan"):
            try:
                await write_plan(plan)
                await movie_images(plan, seen)
            except Exception:
                logger.exception("预生成 NFO 失败，整理时重试 %s/%s", plan["folder"], plan["stem"])
                item["retry_plan"] = plan
        else:
            nfo_episodes.append({"episode_mapping": item["episode_mapping"], "download_path": item["download_path"]})
    if not nfo_episodes:
        return True
    try:
        from ..metadata.nfo.generator import batch_nfo_generator
        from ..metadata.context import MetadataContext
        metadata_ctx = MetadataContext()
        metadata_ctx.preview_snapshot = preview_snapshot
        for mapping in (entry["episode_mapping"] for entry in nfo_episodes):
            tm = mapping["tmdb"]
            if tm["series_id"] and tm["season_number"] is not None:
                metadata_ctx.tmdb_selected_seasons.setdefault(tm["series_id"], set()).add(tm["season_number"])
            metadata_ctx.tvdb_series[(mapping["tvdb"]["series_id"], "jpn")] = {}
            metadata_ctx.bgm_episodes[mapping["bangumi"]["subject_id"]] = []
        summary = await batch_nfo_generator(
            hardlink_root, nfo_episodes, series_name=series_name, metadata_ctx=metadata_ctx,
        )
        logger.info(
            "预生成元数据完成 [%s]: NFO=%d, images=%d",
            torrent_name,
            summary.get("nfoGenerated", 0),
            summary.get("imagesDownloaded", 0),
        )
        return True
    except Exception:
        logger.exception("预生成番剧元数据失败，整理时重试 %s", torrent_name)
        return False

async def retry_metadata(processing, linked):
    """正常整理和重启恢复均按照提交时确定的目标文件补写。"""
    from ..metadata.nfo.generator import batch_nfo_generator

    for operation in processing["files"]:
        path = Path(operation["target_path"])
        if path not in linked:
            continue
        if operation.get("retry_plan"):
            await write_plan(operation["retry_plan"])
        elif "retry_series" in operation:
            mapping = operation["episode_mapping_snapshot"]["episode_mapping"]
            media = str(path).removesuffix(".mam-bd-pending")
            await batch_nfo_generator(str(path.parent.parent.parent),
                                      [{"episode_mapping": mapping, "download_path": media}],
                                      series_name=operation["retry_series"])
