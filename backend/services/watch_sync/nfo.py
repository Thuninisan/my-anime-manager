"""管理员维护本地 NFO，下载记录仅用于旧文件补写。"""

import hashlib
import json
import logging
import os
from collections import defaultdict
from pathlib import Path
from threading import Lock
from xml.etree import ElementTree as ET
from xml.parsers import expat

from sqlalchemy import select

from ... import config
from ...db.models import DownloadEpisode, TorrentCard
from ...db.watch import db
from ..metadata.nfo.nfo_xml import _write_nfo, mam_ids
from .mapping import positive_id

log = logging.getLogger(__name__)
maintenance = Lock()
KEYS = ("mambangumisubject", "mambangumiepisode")


class Catalog:
    def __init__(self):
        self.files = defaultdict(set)
        with db() as s:
            for r in s.scalars(
                select(DownloadEpisode).where(
                    DownloadEpisode.status == "downloaded",
                    DownloadEpisode.mapping_initialized,
                )
            ):
                if r.download_path:
                    self.files[r.download_path].add(
                        (r.bangumi_id, r.bangumi_episode_id or 0)
                    )
            for raw in s.scalars(
                select(TorrentCard.completion_snapshot_json).where(
                    TorrentCard.status == "completed"
                )
            ):
                if not raw:
                    continue
                try:
                    files = json.loads(raw)["files"]
                except (ValueError, KeyError, TypeError):
                    continue
                for f in files:
                    if f.get("action") != "hardlink" or not f.get("target_path"):
                        continue
                    snapshot = f.get("episode_mapping_snapshot") or {}
                    bg = (snapshot.get("episode_mapping") or {}).get("bangumi") or {}
                    if bg.get("subject_id"):
                        self.files[f["target_path"]].add(
                            (bg["subject_id"], bg.get("episode_id") or 0)
                        )


def roots():
    for raw in (config.RSS_DOWNLOAD_PATH or config.QBITTORRENT_SAVE_PATH,
                config.TORRENT_HARDLINK_PATH, config.MOVIE_HARDLINK_PATH):
        if raw and Path(raw).is_absolute():
            root = Path(raw).resolve()
            if root != Path("/") and root.is_dir():
                yield root


def files():
    seen = set()
    for root in sorted(set(roots())):
        for folder, dirs, names in os.walk(root):
            dirs.sort()
            if folder in seen:
                dirs.clear()
                continue
            seen.add(folder)
            for name in sorted(names):
                if name.lower().endswith(".nfo") and name.lower() != "tvshow.nfo":
                    yield Path(folder) / name


def read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4_000_000:
        raise ValueError("文件不可用")
    raw = path.read_bytes()
    xml = raw.decode("utf-8")
    if "<!DOCTYPE" in xml.upper():
        raise ValueError("不支持 DTD")
    root = ET.fromstring(xml)
    if root.tag not in ("episodedetails", "movie", "season"):
        raise ValueError("不支持的 NFO 类型")
    tags = {}
    for node in root.findall("uniqueid"):
        key = node.get("type", "").lower()
        if key in KEYS:
            if key in tags:
                raise ValueError("重复的 MAM ID")
            tags[key] = node
    info = dict(path=str(path), version=hashlib.sha256(raw).hexdigest(),
                episode=root.tag == "episodedetails",
                ids=[positive_id(tags[k].text) if k in tags else 0 for k in KEYS])
    return info, xml, root, tags


ERRORS = (ValueError, OSError, ET.ParseError, expat.ExpatError, RuntimeError)


def search(query, offset):
    rows = []
    for path in files():
        if query.casefold() not in str(path).casefold():
            continue
        try:
            info, *_ = read(path)
        except ERRORS:
            continue
        if offset:
            offset -= 1
            continue
        rows.append(info)
        if len(rows) == 51:
            break
    return rows


def save(path, xml, version):
    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != version:
        raise ValueError("文件已变更，请重新查询")
    _write_nfo(path, xml)


def patch_ids(xml, extra, replace=False):
    """用 XML 解析器给出的字节位置编辑，保留注释、CDATA 和其他标签原文。"""
    raw = xml.encode("utf-8")
    parser = expat.ParserCreate("utf-8")
    depth = 0
    start = None
    edits = []

    def opened(name, attrs):
        nonlocal depth, start
        depth += 1
        if replace and depth == 2 and name == "uniqueid" and attrs.get("type", "").lower() in KEYS:
            start = parser.CurrentByteIndex

    def closed(name):
        nonlocal depth, start
        pos = parser.CurrentByteIndex
        if depth == 2 and start is not None:
            # 自闭合元素的结束位置已在标签之后。
            end = pos if raw[start:pos].endswith(b"/>") else raw.index(b">", pos) + 1
            if raw[start - 2:start] == b"  " and raw[end:end + 1] == b"\n":
                start -= 2
                end += 1
            edits.append((start, end, b""))
            start = None
        if depth == 1:
            if not raw.startswith(b"</", pos):
                raise ValueError("缺少根结束标签")
            edits.append((pos, pos, extra.encode("utf-8")))
        depth -= 1

    parser.StartElementHandler = opened
    parser.EndElementHandler = closed
    parser.Parse(raw, True)
    for begin, end, replacement in reversed(edits):
        raw = raw[:begin] + replacement + raw[end:]
    return raw.decode("utf-8")


def correct(path, version, subject, episode):
    path = Path(path)
    if (path.suffix.lower() != ".nfo" or path.resolve() != path
            or not any(path.is_relative_to(root) for root in roots())):
        raise ValueError("文件不在媒体目录内")
    with maintenance:
        info, xml, _, _ = read(path)
        if info["episode"] != bool(episode):
            raise ValueError("请检查章节 ID")
        save(path, patch_ids(xml, mam_ids(subject, episode), replace=True), version)


def fill(path, catalog):
    info, xml, root, tags = read(path)
    count = 2 if info["episode"] else 1
    if all(info["ids"][:count]):
        return "complete"
    legacy = positive_id(root.findtext("bangumiid"))
    if info["episode"]:
        candidates = catalog.get(path, set())
        if len(candidates) != 1:
            return "skipped"
        subject, episode = next(iter(candidates))
        if legacy and legacy != episode:
            return "skipped"
    else:
        subject, episode = legacy, 0
    values = (subject, episode)
    for i in range(count):
        if not positive_id(values[i]) or (KEYS[i] in tags and info["ids"][i] != values[i]):
            return "skipped"
    extra = mam_ids(subject if KEYS[0] not in tags else None,
                    episode if KEYS[1] not in tags else None)
    save(path, patch_ids(xml, extra), info["version"])
    return "updated"


def backfill():
    with maintenance:
        catalog = defaultdict(set)
        for video, ids in Catalog().files.items():
            catalog[Path(video).with_suffix(".nfo")].update(ids)
        result = dict(updated=0, complete=0, skipped=0, failed=0)
        for path in files():
            try:
                status = fill(path, catalog)
                if status == "skipped":
                    log.info("NFO 缺少唯一映射或标识冲突，跳过 %s", path)
                result[status] += 1
            except ERRORS:
                log.exception("补写 NFO 失败 %s", path)
                result["failed"] += 1
        return result
