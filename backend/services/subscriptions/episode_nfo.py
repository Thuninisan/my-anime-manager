"""Regenerate one downloaded episode's metadata from its historical mapping.

The API retains ownership of the shared NFO write lock and conflict checks.
This workflow never renames files in qBittorrent.
"""

import logging
from pathlib import Path

from fastapi import HTTPException

from ..media.library import is_movie_path
from ... import config
from ...data import get_all_episodes
from ...db.download_episode_mapping import episode_mapping
from ..metadata.nfo.generator import batch_nfo_generator
from .paths import resolve_episode_paths

logger = logging.getLogger(__name__)


async def regen_episode_nfo(bangumi_id: int, sort: int) -> None:
    """Regenerate NFO using relational mapping and the recorded media path.

    The stored episode mapping and media destination identify the output.
    Callers only need to identify the episode.
    NFO-only: rewrites NFO + images on disk and never touches qBittorrent
    (no rename), so it works even after the torrent has been removed.
    Raises HTTPException(4xx) on missing data, HTTPException(500) on failure.
    """
    sub, _, _ = resolve_episode_paths(bangumi_id, sort)
    ep = get_all_episodes(bangumi_id).get(str(sort))
    if not ep:
        raise HTTPException(404, "该集的下载记录不存在")

    stored_mapping = ep.get("mapping")
    if ep.get("download_path") and is_movie_path(Path(ep["download_path"])):
        from ..metadata.nfo.nfo_xml import generate_movie_nfo
        media = Path(ep["download_path"])
        if not media.is_absolute() or ".." in media.parts or media.parent.is_symlink():
            raise HTTPException(409, "记录的电影路径无效")
        eid = (stored_mapping or {}).get("bangumi_episode_id")
        if not eid:
            raise HTTPException(409, "缺少电影章节 ID，保留现有 NFO")
        generate_movie_nfo(sub["resource_identity"].get("tmdb_movie_id") or 0, bangumi_id,
                           str(media.parent), eid, title=media.stem, overwrite=True)
        return
    if (stored_mapping and stored_mapping.get("bangumi_episode_id") and ep.get("download_path")
            and not any(stored_mapping.get(f"{p}_series_id") for p in ("tmdb", "tvdb"))):
        from ...clients import bangumi
        from ...domain.episode_metadata_adapters import provider_metadata_candidates
        from ..metadata.nfo.nfo_xml import generate_episode_nfo
        media = Path(ep["download_path"])
        if not media.is_absolute() or ".." in media.parts or not media.parent.name.startswith("Season "):
            raise HTTPException(409, "无法确认历史番剧路径，请保留原 NFO")
        eid = stored_mapping["bangumi_episode_id"]
        rows = await bangumi.get_episodes(bangumi_id, ep_type=0, strict=True)
        row = next((e for e in rows if e["id"] == eid), None)
        if not row:
            raise HTTPException(409, "原章节已不在条目中，保留原 NFO")
        details = provider_metadata_candidates(bangumi=row)["bangumi"]
        details["title"] = details["title"] or row.get("name") or str(eid)
        title = media.parent.parent.name
        generate_episode_nfo(
            dict(mapping=episode_mapping(bangumi_id, sort, stored_mapping), metadata=details,
                 season_number=1, episode_number=sort),
            show_name=title, bangumi_subject_name=title, output_dir=str(media.parent),
            file_stem=media.stem, preserve_file_stem=True, overwrite=True,
        )
        return
    if stored_mapping is None or not any(stored_mapping.get(f"{p}_series_id") for p in ("tmdb", "tvdb")):
        raise HTTPException(409, "episode_mapping_unresolved: 下载记录缺少作品映射")
    historical_mapping = episode_mapping(bangumi_id, sort, stored_mapping)
    series_name = sub.get("series_name") or sub.get("name", str(bangumi_id))

    summary = await batch_nfo_generator(
        Path(ep["download_path"]).anchor if ep.get("download_path") else (config.RSS_DOWNLOAD_PATH or config.QBITTORRENT_SAVE_PATH),
        [{"episode_mapping": historical_mapping, "download_path": ep.get("download_path")}],
        series_name=series_name, overwrite=True,
    )
    if not summary.get("episodesProcessed", summary.get("nfoGenerated", 0)):
        raise HTTPException(500, "NFO 生成失败")
    logger.info("regen-nfo: NFO regenerated for bangumi=%d sort=%d", bangumi_id, sort)
