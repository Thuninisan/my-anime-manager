"""NFO XML file generator for Jellyfin metadata."""

import re
import hashlib
import logging
import os
import tempfile
from xml.etree import ElementTree
from pathlib import Path
from ....domain.episode import ResolvedEpisode
from ....domain.library import decode_episode_ids, encode_episode_ids

logger = logging.getLogger(__name__)


VERSION_TAGS = {"BD", "部分BD"}


def _serialize(root):
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True).decode("utf-8")


def set_version_tag(path: Path, value: str | None):
    """只维护版本标签，保留其他标签、标识及自定义元数据。"""
    if not path.is_file():
        return
    parser = ElementTree.XMLParser(target=ElementTree.TreeBuilder(insert_comments=True))
    root = ElementTree.parse(path, parser=parser).getroot()
    tags = [node for node in root.findall("tag") if node.text in VERSION_TAGS]
    if [node.text for node in tags] == ([value] if value else []):
        return
    for node in tags:
        root.remove(node)
    if value:
        ElementTree.SubElement(root, "tag").text = value
    _write_nfo(path, _serialize(root), preserve_tags=False)


def _write_nfo(file_path: Path, xml: str, *, preserve_tags=True) -> None:
    """Write and verify bytes, logging enough detail to diagnose mount/path issues."""
    def snapshot() -> dict:
        try:
            content = file_path.read_bytes()
            stat = file_path.stat()
        except FileNotFoundError:
            return {"exists": False}
        return {
            "exists": True, "size": len(content), "mtime_ns": stat.st_mtime_ns,
            "device": stat.st_dev, "inode": stat.st_ino,
            "sha256": hashlib.sha256(content).hexdigest(),
        }

    before = snapshot()
    if preserve_tags and not before["exists"] and file_path.name not in {"season.nfo", "tvshow.nfo"}:
        from ...media.versions import recorded_bd, videos
        if any(file_path.name == "movie.nfo" or video.stem == file_path.stem for video in videos(file_path.parent)):
            if recorded_bd(file_path):
                root = ElementTree.fromstring(xml)
                ElementTree.SubElement(root, "tag").text = "BD"
                xml = _serialize(root)
    if preserve_tags and before["exists"]:
        try:
            tags = ElementTree.parse(file_path).findall("tag")
        except ElementTree.ParseError:
            logger.exception("刷新元数据无法读取旧 NFO 标签：%s", file_path)
            raise
        if tags:
            root = ElementTree.fromstring(xml)
            root.extend(tags)
            xml = _serialize(root)
    expected = hashlib.sha256(xml.encode("utf-8")).hexdigest()
    logger.info("NFO write begin: path=%s resolved=%s before=%s expected_sha256=%s",
                file_path.absolute(), file_path.resolve(), before, expected)
    ElementTree.fromstring(xml)
    fd, temporary = tempfile.mkstemp(prefix=".nfo-", dir=file_path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(xml)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, file_path.stat().st_mode & 0o777 if file_path.exists() else 0o644)
        os.replace(temporary, file_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    after = snapshot()
    if after.get("sha256") != expected:
        raise OSError(f"NFO read-back verification failed: {file_path}")
    action = "created" if not before["exists"] else (
        "rewritten_same_content" if before.get("sha256") == expected else "updated"
    )
    logger.info("NFO write verified: path=%s action=%s after=%s",
                file_path.absolute(), action, after)


def _escape_xml(s: str | None) -> str:
    """Escape XML special characters.

    Args:
        s: Input string

    Returns:
        XML-safe string
    """
    if not s:
        return ""
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _sanitize_filename(name: str | None) -> str:
    """Remove illegal characters from a filename.

    Args:
        name: Input filename

    Returns:
        Sanitized filename
    """
    if not name:
        return "unknown"
    return re.sub(r'[<>:"/\\|?*]', "", name).strip()


def mam_ids(subject, episode=None):
    """仅输出有效的自定义标识，保留旧版 bangumiid。"""
    if isinstance(episode, list):
        episode = encode_episode_ids(episode)
    if isinstance(episode, str) and episode.startswith("m"):
        decode_episode_ids(episode)
    return "".join(
        f'  <uniqueid type="MamBangumi{key}">{value}</uniqueid>\n'
        for key, value in (("Subject", subject), ("Episode", episode))
        if value and ((key == "Episode" and str(value).startswith("m")) or
                      str(value).isascii() and str(value).isdecimal() and int(value) > 0)
    )


def generate_episode_nfo(
    episode: ResolvedEpisode,
    *,
    show_name: str,
    bangumi_subject_name: str,
    thumb_path: str = "",
    output_dir: str = ".",
    file_stem: str = "",
    overwrite: bool = False,
    preserve_file_stem: bool = False,
    episode_ids: list[int] | None = None,
) -> str:
    """Serialize resolved episode metadata; no provider queries or fallback."""
    metadata = episode["metadata"]
    episode_name = metadata["title"]
    original_name = metadata["original_title"] or ""
    plot = metadata["plot"] or ""
    air_date = metadata["air_date"] or ""
    runtime = metadata["runtime_minutes"]
    # Preserve the legacy XML representation of unknown/zero runtime. The
    # canonical value remains zero; serialization does not choose metadata.
    runtime_text = runtime if runtime is not None and runtime != 0 else ""
    season_number = episode["season_number"]
    episode_number = episode["episode_number"]
    bangumi_ep_id = episode["mapping"]["bangumi"]["episode_id"]
    tvdb_ep_id = episode["mapping"]["tvdb"]["episode_id"]
    rating = metadata["rating"] if metadata["rating"] is not None else 0.0
    # Filename: use template-derived stem if provided, else legacy pattern
    if file_stem:
        if preserve_file_stem:
            if Path(file_stem).name != file_stem or file_stem in {".", ".."}:
                raise ValueError("invalid_nfo_file_stem")
            file_base = file_stem
        else:
            file_base = _sanitize_filename(file_stem)
    else:
        file_base = _sanitize_filename(
            bangumi_subject_name or original_name or show_name
        )
        file_base = f"{file_base} {episode_number:02d}"
    filename = f"{file_base}.nfo"
    file_path = Path(output_dir) / filename

    # Skip if already exists (unless explicitly overwriting, e.g. regen)
    if file_path.exists() and not overwrite:
        logger.info("NFO skipped: existing file path=%s resolved=%s", file_path.absolute(), file_path.resolve())
        return str(file_path)

    # Ensure directory exists
    file_path.parent.mkdir(parents=True, exist_ok=True)

    # Year from air date
    year = air_date.split("-")[0] if air_date else ""

    # Build XML fragments
    rating_tag = f"  <rating>{rating:.1f}</rating>" if rating > 0 else ""
    thumb_tag = f"  <thumb>{_escape_xml(thumb_path)}</thumb>" if thumb_path else ""
    tvdbid_tag = f"  <tvdbid>{tvdb_ep_id}</tvdbid>" if tvdb_ep_id else ""

    xml = f"""<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<episodedetails>
  <title>{_escape_xml(episode_name)}</title>
  <originaltitle>{_escape_xml(original_name)}</originaltitle>
  <showtitle>{_escape_xml(show_name)}</showtitle>
  <season>{season_number}</season>
  <episode>{episode_number}</episode>
  <year>{year}</year>
  <bangumiid>{bangumi_ep_id if bangumi_ep_id is not None else ''}</bangumiid>
{mam_ids(episode["mapping"]["bangumi"]["subject_id"], episode_ids or bangumi_ep_id)}  <plot>{_escape_xml(plot)}</plot>
  <aired>{air_date or ''}</aired>
  <premiered>{air_date or ''}</premiered>
  <runtime>{runtime_text}</runtime>
{rating_tag + chr(10) if rating_tag else ''}{thumb_tag + chr(10) if thumb_tag else ''}{tvdbid_tag + chr(10) if tvdbid_tag else ''}</episodedetails>
"""
    _write_nfo(file_path, xml)
    return str(file_path)


def generate_tv_show_nfo(
    title: str,
    original_title: str,
    plot: str,
    output_dir: str = ".",
    tvdb_id: int = 0,
    tmdb_id: int = 0,
    overwrite: bool = False,
) -> str:
    """Generate a tvshow.nfo file.

    Args:
        title: Show title (zh-CN)
        original_title: Original show name
        plot: Show overview (zh-CN)
        output_dir: Output directory
        tvdb_id: TVDB series ID
        tmdb_id: TMDB show ID

    Returns:
        Path to the generated NFO file
    """
    tvdb_tag = f"  <tvdbid>{tvdb_id}</tvdbid>" if tvdb_id else ""
    tmdb_tag = f"  <tmdbid>{tmdb_id}</tmdbid>" if tmdb_id else ""

    xml = f"""<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<tvshow>
  <title>{_escape_xml(title)}</title>
  <originaltitle>{_escape_xml(original_title)}</originaltitle>
  <plot>{_escape_xml(plot)}</plot>
{tvdb_tag + chr(10) if tvdb_tag else ''}{tmdb_tag + chr(10) if tmdb_tag else ''}</tvshow>
"""
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    file_path = output_path / "tvshow.nfo"

    # Skip if already exists
    if file_path.exists() and not overwrite:
        logger.info("NFO skipped: existing file path=%s resolved=%s", file_path.absolute(), file_path.resolve())
        return str(file_path)

    _write_nfo(file_path, xml)
    return str(file_path)


def generate_season_nfo(
    title: str,
    original_title: str,
    plot: str,
    premiered: str,
    season_number: int,
    bangumi_id: int,
    output_dir: str = ".",
    tvdb_season_id: int = 0,
    overwrite: bool = False,
) -> str:
    """Generate a season.nfo file (data from Bangumi subject).

    Args:
        title: Bangumi Chinese name (name_cn)
        original_title: Bangumi original name
        plot: Bangumi subject summary
        premiered: Air date (YYYY-MM-DD)
        season_number: Season number
        bangumi_id: Bangumi subject ID
        output_dir: Output directory
        tvdb_season_id: TVDB season ID (0 if unavailable).

    Returns:
        Path to the generated NFO file
    """
    year = premiered.split("-")[0] if premiered else ""

    bangumi_tag = f"  <bangumiid>{bangumi_id or ''}</bangumiid>"
    tvdb_tag = f"  <tvdbid>{tvdb_season_id}</tvdbid>" if tvdb_season_id else ""

    xml = f"""<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<season>
  <title>{_escape_xml(title)}</title>
  <originaltitle>{_escape_xml(original_title)}</originaltitle>
  <plot>{_escape_xml(plot)}</plot>
  <premiered>{premiered or ''}</premiered>
  <year>{year}</year>
  <seasonnumber>{season_number}</seasonnumber>
{bangumi_tag}
{mam_ids(bangumi_id)}{tvdb_tag + chr(10) if tvdb_tag else ''}</season>
"""
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    file_path = output_path / "season.nfo"

    # Skip if already exists
    if file_path.exists() and not overwrite:
        logger.info("NFO skipped: existing file path=%s resolved=%s", file_path.absolute(), file_path.resolve())
        return str(file_path)

    _write_nfo(file_path, xml)
    return str(file_path)


def generate_movie_nfo(
    tmdb_id: int,
    bangumi_id: int = 0,
    output_dir: str = ".",
    bangumi_episode_id: int = 0,
    *, title: str = "", plot: str = "", overwrite: bool = False,
) -> str:
    """电影 NFO 始终保留 Bangumi 章节，只输出真实的 TMDB 电影 ID。"""
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    file_path = output_path / "movie.nfo"

    # Skip if already exists
    if file_path.exists() and not overwrite:
        logger.info("NFO skipped: existing file path=%s resolved=%s", file_path.absolute(), file_path.resolve())
        return str(file_path)

    tmdb_tag = f"  <tmdbid>{tmdb_id}</tmdbid>" if tmdb_id else ""
    bangumi_tag = f"  <bangumiid>{bangumi_id}</bangumiid>" if bangumi_id else ""

    xml = f"""<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<movie>
  <title>{_escape_xml(title or output_path.name)}</title>
  <plot>{_escape_xml(plot)}</plot>
{tmdb_tag}
{bangumi_tag + chr(10) if bangumi_tag else ""}{mam_ids(bangumi_id, bangumi_episode_id)}</movie>
"""
    _write_nfo(file_path, xml)
    return str(file_path)
