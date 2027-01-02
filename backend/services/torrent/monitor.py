"""Torrent download monitor — poll qBittorrent, create hardlinks, copy subtitles.

File processing is invoked by ``torrent.recovery``, which owns the task
registry, checkpoint stages and cancellation. This module only waits for
downloads and executes media/subtitle file operations, independently of the API.
"""

import asyncio
import logging
from pathlib import Path

from ... import config
from ...clients.qbittorrent import get_torrents_by_hashes, login as qb_login
from ..media.fonts import copy_subtitle
from ..media.linking import install_hardlink

logger = logging.getLogger(__name__)


async def monitor_processing(info_hash: str, torrent_name: str, processing: dict) -> set[Path] | None:
    """Resume a compact processing plan using qBittorrent's download path."""
    try:
        client = await qb_login(config.QBITTORRENT_URL, config.QBITTORRENT_USERNAME, config.QBITTORRENT_PASSWORD)
    except Exception:
        logger.exception("下载监控登录失败: %s", torrent_name)
        return None

    import time
    deadline = time.monotonic() + 86400
    while time.monotonic() < deadline:
        await asyncio.sleep(5)
        try:
            torrent = (await get_torrents_by_hashes(client, [info_hash])).get(info_hash)
        except Exception:
            logger.exception("下载监控轮询失败: %s", torrent_name)
            continue
        if not torrent or torrent.get("progress", 0) < 1.0:
            continue

        base = Path(torrent["save_path"])
        linked: set[Path] = set()
        for operation in processing["files"]:
            src = Path(operation["source_path"]) if "source_path" in operation else base / operation["torrent_path"]
            dest = Path(operation["target_path"])
            try:
                if "direct_path" in operation and src != Path(operation["direct_path"]):
                    raise ValueError(f"qBittorrent 保存路径与提交时不符：{src}")
                if not src.is_file():
                    logger.error("Torrent 源文件不存在: %s", src)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                if operation["action"] == "hardlink":
                    if processing.get("direct_root"):
                        if src != dest:
                            raise ValueError(f"直接下载路径与媒体目标不符：{src} → {dest}")
                    else:
                        install_hardlink(src, dest)
                    linked.add(dest)
                elif src != dest and not processing.get("owners"):
                    copy_subtitle(info_hash, src, dest)
            except (OSError, ValueError):
                logger.exception("Torrent 后处理失败: %s → %s", src, dest)
        return linked
    logger.warning("下载监控超时 [%s] (24h)", torrent_name)
    return None
