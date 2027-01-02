"""删除 RSS 来源及其单集文件，保留作品和季的共用元数据。"""

import logging
from contextlib import asynccontextmanager

from ... import data
from ...db.download_history import finish_source_removal
from ...db.mapping_changes import rss_cleanup
from ..metadata import refresh
from . import cleanup, episode_download, initial_poll, worker

logger = logging.getLogger(__name__)


@asynccontextmanager
async def locked_subscription(bangumi_id: int):
    """清理期间暂停轮询，等待该订阅的下载提交和元数据写入完成。"""
    async with worker.maintenance(), episode_download.subscription_lock(bangumi_id):
        await initial_poll.cancel(bangumi_id)
        with rss_cleanup(bangumi_id):
            sub = next((item for item in data.list_subscriptions() if item["bangumi_id"] == bangumi_id), None)
            if sub is None:
                raise LookupError("订阅不存在")
            refresh.ensure_idle(bangumi_id)
            await episode_download.wait_for_subscription(bangumi_id)
            async with refresh.write_lock:
                yield sub


async def remove_source(bangumi_id: int, source: str) -> dict:
    if source not in {"primary", "backup"}:
        raise ValueError("RSS 来源必须是 primary 或 backup")
    async with locked_subscription(bangumi_id) as sub:
        other = "backup" if source == "primary" else "primary"
        last_source = not sub.get(other, {}).get("rss_url")
        episodes = data.get_all_episodes(bangumi_id)
        selected = {sort: row for sort, row in episodes.items()
                    if last_source or row.get("source") == source}
        retained = {sort: row for sort, row in episodes.items() if sort not in selected}
        plan = await cleanup.plan(
            bangumi_id, {"episodes": selected}, retained_episodes=retained,
            include_series_metadata=False,
        )
        # 清理失败保留配置和历史，下次可用相同记录重新定位并重试。
        task = {"bangumi_id": bangumi_id, "plan": plan,
                "retained_episodes": retained, "results": []}
        await cleanup.execute(task, lambda _: None)
        finish_source_removal(bangumi_id, source, selected, last_source=last_source)
        for warning in plan["warnings"]:
            logger.warning("RSS 来源清理: bangumi_id=%s source=%s %s", bangumi_id, source, warning)
        logger.info("RSS 来源已删除: bangumi_id=%s source=%s episodes=%s", bangumi_id, source, list(selected))
        return {"ok": True, "deleted": last_source, "warnings": plan["warnings"]}
