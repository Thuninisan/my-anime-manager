"""Bangumi API client using httpx."""

import logging
import asyncio
import time
from urllib.parse import quote

import httpx

from .. import config
from ..utils.http_client import http_client_manager

logger = logging.getLogger(__name__)


def _get(path: str, **kwargs):
    return http_client_manager.get_client().get(
        f"https://api.bgm.tv{path}", headers={"User-Agent": config.BANGUMI_UA, "Accept": "application/json"}, timeout=30.0, follow_redirects=False, **kwargs,
    )


def _post(path: str, **kwargs):
    return http_client_manager.get_client().post(
        f"https://api.bgm.tv{path}", headers={"User-Agent": config.BANGUMI_UA, "Accept": "application/json"}, timeout=30.0, follow_redirects=False, **kwargs,
    )


_request_gate = asyncio.Lock()
_last_request_started = 0.0


async def _delay() -> None:
    """Space request starts globally while allowing responses to overlap."""
    global _last_request_started
    async with _request_gate:
        delay = config.API_DELAY_MS / 1000.0
        remaining = delay - (time.monotonic() - _last_request_started)
        if remaining > 0:
            await asyncio.sleep(remaining)
        _last_request_started = time.monotonic()


async def _retry(fn, *args, max_retries: int = 3, **kwargs):
    """Call *fn(*args, **kwargs)*, retrying up to *max_retries* times on failure."""
    last_err = None
    for attempt in range(max_retries):
        try:
            await _delay()
            return await fn(*args, **kwargs)
        except Exception as e:
            last_err = e
            if attempt < max_retries - 1:
                wait = (attempt + 1) * 1.5  # 1.5s, 3s, 4.5s backoff
                await asyncio.sleep(wait)
    raise last_err  # type: ignore[misc]


async def search_subjects(keyword: str) -> list[dict]:
    """Search Bangumi subjects (v0 API with legacy fallback).

    Args:
        keyword: Search keyword

    Returns:
        List of subject dicts
    """
    try:
        res = await _retry(
            _post,
            "/v0/search/subjects",
            json={"keyword": keyword, "filter": {"type": [2]}},
            params={"limit": 20},
        )
        data = res.json()
        return data.get("data", [])
    except Exception:
        # v0 search failed, try legacy API
        try:
            res = await _retry(
                _get,
                f"/search/subject/{quote(keyword)}?type=2",
            )
            data = res.json()
            raw_list = data.get("list", [])
            return [
                {
                    "id": item["id"],
                    "name": item["name"],
                    "name_cn": item.get("name_cn", ""),
                    "date": item.get("air_date", ""),
                    "eps": item.get("eps_count", 0),
                    "type": item.get("type", 2),
                    "images": item.get("images"),
                }
                for item in raw_list
            ]
        except Exception as e2:
            logger.error(f"   ❌ Bangumi 搜索完全失败: {e2}")
            return []


async def get_subject(subject_id: int) -> dict:
    """Get Bangumi subject details.

    Args:
        subject_id: Bangumi subject ID

    Returns:
        Subject data dict

    Raises:
        RuntimeError: If the API request fails
    """
    try:
        res = await _retry(_get, f"/v0/subjects/{subject_id}")
        res.raise_for_status()
        return res.json()
    except httpx.HTTPStatusError as e:
        raise RuntimeError(
            f"Bangumi API 返回 {e.response.status_code} (id={subject_id})"
        ) from e
    except Exception as e:
        raise RuntimeError(
            f"获取 Bangumi 条目失败 (id={subject_id}): {e}"
        ) from e


async def get_calendar() -> list[dict]:
    """Get Bangumi's public weekly anime broadcast calendar."""
    response = await _retry(_get, "/calendar")
    response.raise_for_status()
    return response.json()


async def get_relations(subject_id: int) -> list[dict]:
    """Get subject relations (prequel/sequel etc.).

    Args:
        subject_id: Bangumi subject ID

    Returns:
        List of relation dicts
    """
    try:
        res = await _retry(_get, f"/v0/subjects/{subject_id}/subjects")
        return res.json()
    except Exception as e:
        logger.warning(f"   ⚠️ 获取关系失败 (id={subject_id}): {e}")
        return []



async def get_episodes(subject_id: int, ep_type: int | None = 0, *, strict: bool = False) -> list[dict]:
    """Get episodes for a subject (paginated).

    Args:
        subject_id: Bangumi subject ID.
        ep_type: Episode type — 0 = main story, 1 = SP, 2 = OP, 3 = ED.
                 Pass None to fetch all types in a single request.

    Returns:
        Sorted list of episode dicts.
    """
    all_eps = []
    offset = 0
    limit = 100

    while True:
        params: dict = {
            "subject_id": subject_id,
            "limit": limit,
            "offset": offset,
        }
        if ep_type is not None:
            params["type"] = ep_type
        res = await _retry(
            _get,
            "/v0/episodes",
            params=params,
        )
        if strict:
            res.raise_for_status()
        data = res.json()
        if strict and (not isinstance(data, dict) or not isinstance(data.get("data"), list)
                       or type(data.get("total")) is not int):
            raise ValueError(f"Bangumi 条目 {subject_id} 的章节列表响应无效")
        eps = data.get("data", [])
        if strict and any(not isinstance(ep, dict) or ep.get("subject_id") != subject_id
                          or type(ep.get("id")) is not int or ep["id"] <= 0
                          or type(ep.get("type")) is not int for ep in eps):
            raise ValueError(f"Bangumi 条目 {subject_id} 的章节归属或标识无效")
        all_eps.extend(eps)

        if len(all_eps) >= (data.get("total") or 0):
            break
        if len(eps) < limit:
            break
        offset += limit

    if strict and len(all_eps) != data["total"]:
        raise ValueError(f"Bangumi 条目 {subject_id} 章节不完整，收到 {len(all_eps)}/{data['total']}")
    # Sort: prefer sort field, ep field as fallback
    all_eps.sort(key=lambda e: (e.get("sort") or e.get("ep") or 0))
    return all_eps


async def get_episode_subject(episode_id: int) -> int:
    """通过章节详情反查所属条目，拒绝不匹配的响应。"""
    res = await _retry(_get, f"/v0/episodes/{episode_id}")
    res.raise_for_status()
    data = res.json()
    if not isinstance(data, dict) or data.get("id") != episode_id:
        raise ValueError("章节详情与请求不匹配")
    return data["subject_id"]
