"""从已确认的章节目录生成可恢复的媒体和 NFO 计划。"""

from pathlib import Path

from fastapi import HTTPException

from ... import config
from ...domain.episode import empty_episode_metadata
from ...domain.library import encode_episode_ids
from ..metadata.nfo.nfo_xml import (
    generate_episode_nfo, generate_movie_nfo, generate_season_nfo, generate_tv_show_nfo,
)
from .paths import sanitize_path_name


def library_plan(item, directory, metadata, root):
    mapping = item["episode_mapping"]
    bgm = mapping["bangumi"]
    sid = bgm["subject_id"]
    kind = directory.get("library_type")
    if kind not in ("movie", "tv"):
        raise HTTPException(422, f"Bangumi {sid} 放送形式或正剧总数不明确，请检查条目并刷新预览")
    ids = item["episode_ids"]
    catalog = {ep["episode_id"]: ep for ep in directory["episodes"]}
    try:
        encode_episode_ids(ids)
        rows = [catalog[eid] for eid in ids]
    except (ValueError, KeyError) as exc:
        raise HTTPException(422, f"Bangumi {sid} 章节映射无效：{exc}") from exc
    if ids[0] != bgm["episode_id"] or len({ep["episode_type"] for ep in rows}) != 1:
        raise HTTPException(422, "合并章节须从所选章节开始，且不能混合正剧与 SP")
    identity = item["resource_identity"]
    has_series = identity.get("tmdb_series_id") or identity.get("tvdb_series_id")
    if kind == "tv" and has_series and len(ids) == 1:
        return None
    movie = kind == "movie"
    extra = rows[0]["episode_type"] == 1
    title = sanitize_path_name(directory.get("name") or item["tmdb_show_name"]).strip(". ")
    if not title:
        raise HTTPException(422, "缺少入库作品名称")
    base = Path(config.MOVIE_HARDLINK_PATH if movie else root)
    folder = base / title
    season = 0 if extra else 1
    numbers = [ep.get("episode_absolute") or ep.get("episode_number") for ep in rows]
    if not movie and has_series:
        ref = mapping[mapping["match_source"] or "tmdb"]
        if ref["season_number"] is not None and ref["episode_number"] is not None:
            season = ref["season_number"]
            offset = ref["episode_number"] - (numbers[0] or ref["episode_number"])
            numbers = [n + offset if n else None for n in numbers]
    if movie and not extra:
        stem = title
        number = 1
    else:
        if any(not n or n < 0 or not float(n).is_integer() for n in numbers):
            raise HTTPException(422, f"Bangumi {sid} 章节编号缺失或非整数，请检查映射")
        number = int(numbers[0])
        folder /= "extras" if movie else f"Season {season:02d}"
        stem = f"SP{number:02d}" if movie else f"{title} S{season:02d}E{number:02d}"
        if len(ids) > 1:
            if numbers == list(range(number, number + len(ids))):
                stem += f"-E{int(numbers[-1]):02d}"
            else:
                stem += " 合集 " + "+".join(str(int(n)) for n in numbers)
    if not movie and has_series:
        # 合并文件仍使用用户配置的番剧目录，避免与同季普通分集分离。
        from .paths import format_download_path
        from .planning import subscription_path_context
        from ...domain.episode_metadata_adapters import episode_path_parameters
        sub = subscription_path_context(item)
        relative = format_download_path(config.RSS_PATH_TEMPLATE, sub, **episode_path_parameters(item))
        folder = (base / relative.lstrip("/")).parent
        if len(folder.relative_to(base).parts) < 2 or ".." in folder.parts:
            raise HTTPException(422, "番剧模板必须包含作品和季目录")
    if not folder.resolve().is_relative_to(base.resolve()):
        raise HTTPException(422, "媒体目录超出入库根目录")
    details = dict(metadata.get(f"bangumi:{ids[0]}") or empty_episode_metadata())
    details["title"] = " / ".join(ep.get("name_cn") or ep.get("name") or str(eid)
                                  for ep, eid in zip(rows, ids))
    return dict(library_type=kind, folder=str(folder), stem=stem, title=title,
                summary=directory.get("summary", ""), premiered=directory.get("premiered", ""),
                movie_id=identity.get("tmdb_movie_id"), ids=ids, extra=extra,
                episode=dict(mapping=mapping, metadata=details, season_number=season, episode_number=number))


async def write_plan(plan, *, overwrite=False, metadata_ctx=None):
    folder = Path(plan["folder"])
    episode = plan["episode"]
    sid = episode["mapping"]["bangumi"]["subject_id"]
    title = plan["title"]
    if plan["library_type"] == "movie":
        if not plan["extra"]:
            generate_movie_nfo(plan["movie_id"] or 0, sid, str(folder), plan["ids"][0],
                               title=title, plot=plan["summary"], overwrite=overwrite)
            return
    else:
        from ..metadata.context import MetadataContext
        from ..metadata.plots import resolve_season_plot, resolve_series_plot
        ctx = metadata_ctx or MetadataContext()
        mapping = episode["mapping"]
        season = episode["season_number"]
        if not (folder.parent / "tvshow.nfo").exists():
            show_plot = await resolve_series_plot(
                tmdb_id=mapping["tmdb"]["series_id"], tvdb_id=mapping["tvdb"]["series_id"],
                title=title, season=season, bangumi_id=sid, bangumi_summary=plan["summary"], metadata_ctx=ctx,
                context=str(folder.parent / "tvshow.nfo"))
            if show_plot.text:
                generate_tv_show_nfo(title, title, show_plot.text, str(folder.parent))
        if not (folder / "season.nfo").exists():
            season_plot = await resolve_season_plot(
                plan["summary"], title=title, season=season, bangumi_id=sid, metadata_ctx=ctx,
                context=str(folder / "season.nfo"))
            if season_plot.text:
                generate_season_nfo(f"Season {season:02d}", "", season_plot.text, plan["premiered"],
                                    season, sid, str(folder))
    generate_episode_nfo(episode, show_name=title, bangumi_subject_name=title, output_dir=str(folder),
                         file_stem=plan["stem"], preserve_file_stem=True, episode_ids=plan["ids"], overwrite=overwrite)


def prepare_library(files, snapshot, root, replacement):
    reserved = set()
    for item in files:
        sid = item["episode_mapping"]["bangumi"]["subject_id"]
        directory = snapshot["episode_catalog"]["bangumi"].get(str(sid), {})
        plan = library_plan(item, directory, snapshot["episode_metadata"], root)
        if not plan:
            continue
        if replacement and len(plan["ids"]) > 1:
            raise HTTPException(422, "BD 替换必须逐集对应订阅记录，不能合并章节")
        item["library_plan"] = plan
        if not item.get("is_subtitle"):
            key = (plan["folder"], plan["stem"])
            if key in reserved:
                raise HTTPException(422, f"多个视频指向同一目标 {key[1]}，请检查章节选择")
            reserved.add(key)


def is_movie_path(media: Path) -> bool:
    """历史记录依照实际落盘位置识别，避免将电影库根目录视为剧集目录。"""
    return (media.parent.parent == Path(config.MOVIE_HARDLINK_PATH)
            or media.parent.name == media.stem and (media.parent / "movie.nfo").is_file())


async def movie_images(plan, seen):
    """每个目录只尝试一次电影图片，图片不可用不影响 NFO。"""
    from ...clients.tmdb import get_movie_detail, TMDB_IMAGE_BASE
    from ..metadata.nfo.images import _download_image
    import logging

    folder = Path(plan["folder"])
    if plan["extra"] or plan["library_type"] == "tv":
        folder = folder.parent
    movie_id = plan["movie_id"]
    if not movie_id or folder in seen:
        return
    seen.add(folder)
    try:
        response = await get_movie_detail(movie_id)
        response.raise_for_status()
        detail = response.json()
        for key, name in (("poster_path", "poster"), ("backdrop_path", "fanart")):
            if detail.get(key):
                await _download_image(TMDB_IMAGE_BASE + detail[key], str(folder / name))
    except Exception:
        logging.getLogger(__name__).exception("获取电影图片失败 tmdb=%s 目录=%s", movie_id, folder)
