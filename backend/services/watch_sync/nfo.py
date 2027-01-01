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

import httpx
from anyio import from_thread
from sqlalchemy import select

from ... import config
from ...clients import bangumi
from ...db.models import DownloadEpisode, TorrentCard
from ...db.watch import db
from ..metadata.nfo.nfo_xml import _write_nfo, mam_ids
from .mapping import positive_id
from ...domain.library import decode_episode_ids, encode_episode_ids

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
                        ids = f.get("episode_ids") or []
                        value = encode_episode_ids(ids) if len(ids) > 1 else bg.get("episode_id") or 0
                        self.files[f["target_path"]].add((bg["subject_id"], value))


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
                episode=root.tag == "episodedetails", movie=root.tag == "movie",
                ids=[positive_id(tags[k].text) if k in tags else 0 for k in KEYS])
    if KEYS[1] in tags:
        raw = (tags[KEYS[1]].text or "").strip()
        if raw.startswith("m"):
            try:
                decode_episode_ids(raw)
                info["ids"][1] = raw
            except ValueError as exc:
                log.warning("读取复合章节失败 %s：%s", path, exc)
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
        if isinstance(episode, str):
            episode = encode_episode_ids(decode_episode_ids(episode))
        if (info["movie"] or info["episode"]) and episode:
            try:
                lookup = EpisodeLookup()
                for eid in decode_episode_ids(episode):
                    if lookup.subject_for(eid) != subject:
                        raise Skip(f"章节 {eid} 不属于条目 {subject}")
            except Skip as exc:
                log.warning("修正 NFO %s 失败：%s", path, exc)
                raise ValueError(str(exc)) from exc
        elif info["movie"] and info["ids"][1]:
            raise ValueError("不能清除已有电影章节 ID")
        elif info["episode"] != bool(episode):
            raise ValueError("请检查章节 ID")
        save(path, patch_ids(xml, mam_ids(subject, episode), replace=True), version)


class Skip(Exception):
    """无法安全补写，保留原文件。"""


def unique_id(label, *values):
    ids = {positive_id(value) for value in values} - {0}
    if len(ids) > 1:
        raise Skip(f"{label}冲突，候选值 {sorted(ids)}")
    return next(iter(ids), 0)


class EpisodeLookup:
    """同步路由在工作线程扫描文件，网络请求回到应用事件循环。"""

    def __init__(self):
        self.episodes = {}
        self.movies = {}

    def movie_episode(self, subject):
        if subject not in self.movies:
            try:
                rows = from_thread.run(self.fetch_main, subject)
            except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
                reason = f"HTTP {exc.response.status_code}" if isinstance(exc, httpx.HTTPStatusError) else type(exc).__name__
                raise Skip(f"电影 {subject} 正片查询失败（{reason}），请重试") from exc
            self.movies[subject] = rows
        rows = self.movies[subject]
        if not rows:
            return 0
        if len(rows) != 1:
            raise Skip(f"电影 {subject} 有 {len(rows)} 个正片章节，无法唯一定位，请手动修正")
        row = rows[0]
        episode = positive_id(row.get("id"))
        if not episode or row.get("type") != 0 or row.get("subject_id") != subject:
            raise Skip(f"电影 {subject} 返回的章节 ID、类型或归属无效")
        return episode

    @staticmethod
    async def fetch_main(subject):
        return await bangumi.get_episodes(subject, ep_type=0, strict=True)

    def subject_for(self, episode):
        if episode not in self.episodes:
            try:
                subject = positive_id(from_thread.run(bangumi.get_episode_subject, episode))
            except httpx.HTTPStatusError as exc:
                raise Skip(f"章节 {episode} 查询失败（HTTP {exc.response.status_code}）") from exc
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
                raise Skip(f"章节 {episode} 查询失败（{type(exc).__name__}）") from exc
            if not subject:
                raise Skip(f"Bangumi 未返回章节 {episode} 的有效所属条目")
            self.episodes[episode] = subject
        return self.episodes[episode]


def fill(path, catalog, lookup):
    info, xml, root, tags = read(path)
    count = 2 if info["episode"] or info["movie"] else 1
    if all(info["ids"][:count]):
        return "complete"
    for i in range(count):
        if KEYS[i] in tags and not info["ids"][i]:
            raise Skip(f"已有 {KEYS[i]} 无效，请手动修正")
    legacy = unique_id("旧版 bangumiid", *(node.text for node in root.findall("bangumiid")))
    if info["episode"]:
        candidates = catalog.get(path, set())
        if len(candidates) > 1:
            raise Skip(f"数据库中存在 {len(candidates)} 组不同的章节映射")
        db_subject, db_episode = next(iter(candidates), (0, 0))
        subject = unique_id("数据库与分集条目 ID", db_subject, info["ids"][0])
        merged = [value for value in (db_episode, info["ids"][1]) if isinstance(value, str)]
        if merged:
            ids = decode_episode_ids(merged[0])
            if len(set(merged)) != 1 or any(v and v not in ids for v in (legacy, db_episode, info["ids"][1]) if isinstance(v, int)):
                raise Skip("复合章节与现有记录冲突")
            if not subject:
                subject = unique_id("复合章节所属条目", *(lookup.subject_for(eid) for eid in ids))
            if not subject:
                raise Skip("缺少复合章节所属条目")
            extra = mam_ids(subject if KEYS[0] not in tags else None, ids if KEYS[1] not in tags else None)
            save(path, patch_ids(xml, extra), info["version"])
            return "updated"
        episode = unique_id("数据库、旧版或已有章节 ID", db_episode, legacy, info["ids"][1])
        if not episode:
            raise Skip("数据库和分集 NFO 均缺少有效章节 ID")
        if not (positive_id(db_subject) and positive_id(db_episode)):
            # 同一季可包含多个条目，按章节反查，保留分集自身的冲突检查。
            subject = unique_id("章节归属与分集或数据库条目 ID", lookup.subject_for(episode), subject)
    elif info["movie"]:
        candidates = catalog.get(path, set())
        subject = unique_id("电影条目 ID", legacy, info["ids"][0], *(s for s, _ in candidates))
        episode = unique_id("电影章节 ID", info["ids"][1], *(e for _, e in candidates))
        if episode:
            subject = unique_id("电影章节归属", subject, lookup.subject_for(episode))
        elif subject:
            episode = lookup.movie_episode(subject)
            if not episode and info["ids"][0]:
                raise Skip(f"电影 {subject} 没有正片章节，保留条目 ID，特殊章节请手动修正")
        else:
            raise Skip("电影缺少有效的 Bangumi 条目 ID")
    else:
        subject, episode = legacy, 0
        if not subject:
            raise Skip("季或电影 NFO 缺少有效的旧版 bangumiid")
    extra = mam_ids(subject if KEYS[0] not in tags else None,
                    episode if KEYS[1] not in tags else None)
    save(path, patch_ids(xml, extra), info["version"])
    return "updated"


def backfill():
    with maintenance:
        catalog = defaultdict(set)
        for video, ids in Catalog().files.items():
            catalog[Path(video).with_suffix(".nfo")].update(ids)
            catalog[Path(video).with_name("movie.nfo")].update(ids)
        result = dict(updated=0, complete=0, skipped=0, failed=0)
        result["issues"] = []
        lookup = EpisodeLookup()
        for path in files():
            try:
                result[fill(path, catalog, lookup)] += 1
            except Skip as exc:
                log.info("跳过 NFO %s，原因：%s", path, exc)
                result["skipped"] += 1
                if len(result["issues"]) < 50:
                    result["issues"].append({"path": str(path), "reason": str(exc)})
            except ERRORS:
                log.exception("补写 NFO 失败 %s", path)
                result["failed"] += 1
        return result
