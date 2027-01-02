"""每次操作独立使用目标账号的授权头，禁止跨站重定向。"""

import logging
import re
from contextlib import AsyncExitStack
from uuid import UUID, uuid4

import httpx
from fastapi import HTTPException

from ..version import current_version
from ..services.watch_sync.auth import token
from ..utils.http_client import http_client_manager


log = logging.getLogger(__name__)


def _authorization(key=None, device_id="MAM"):
    auth = (
        f'MediaBrowser Client="MAM", Device="MAM", '
        f'DeviceId="{device_id}", Version="{current_version()}"'
    )
    if key is not None:
        if not key or not key.isascii() or not key.isprintable() or any(c in key for c in '",\\'):
            log.warning("Jellyfin 凭证格式错误，无法构造 Authorization 请求头")
            raise HTTPException(400, "Jellyfin 凭证格式错误，请检查密钥")
        auth += f', Token="{key}"'
    return {"Authorization": auth}


def _failure_reason(response, endpoint):
    # 仅识别已知错误，避免将代理页面、凭证或用户信息写入日志。
    if response.status_code == 401:
        if response.headers.get("www-authenticate", "").lower().startswith("basic "):
            return "服务要求 Basic 认证，请检查反向代理"
        if b"invalid token" in response.content[:1024].lower():
            return "服务返回 Invalid token，请检查令牌和 Authorization 头转发"
        if endpoint == "/Users/AuthenticateByName":
            return "登录被拒绝，请检查用户名、密码及登录权限"
        if endpoint == "/System/Info":
            return "服务器验证失败，请检查 API Key 和代理是否转发 Authorization 头"
        return "认证被拒绝"
    if response.is_redirect:
        return "收到重定向，请检查服务地址"
    return {403: "访问被拒绝", 404: "接口不存在", 429: "触发限流"}.get(
        response.status_code, "上游请求失败"
    )


def guid(value):
    try:
        return UUID(str(value)).hex
    except ValueError:
        raise HTTPException(400, "无效 Jellyfin ID") from None


class Remote(HTTPException):
    def __init__(self, site, status, delay=0):
        self.site, self.code, self.delay = site, status, delay
        super().__init__(502, f"{site} 请求失败 ({status})")


async def call(
    site, base_url, endpoint, headers, method="GET", *, missing=False, read_json=False, **kwargs
):
    # 只记录内部接口路径，隐藏用户和媒体 ID，不记录服务器地址或查询参数。
    route = re.sub(r"/(?:[0-9a-fA-F]{32}|[0-9]+)(?=/|$)", "/{id}", endpoint)
    response_status = None
    try:
        async with AsyncExitStack() as stack:
            if site == "Bangumi":
                client = http_client_manager.get_client()
            else:
                client = await stack.enter_async_context(
                    httpx.AsyncClient(timeout=15, trust_env=False)
                )
            r = await client.request(
                method,
                base_url + endpoint,
                headers=headers,
                follow_redirects=False,
                timeout=15,
                **kwargs,
            )
            response_status = r.status_code
            if missing and r.status_code == 404:
                return None
            if not r.is_success:
                log.warning(
                    "观看同步 %s %s %s HTTP %d：%s",
                    site, method, route, r.status_code, _failure_reason(r, endpoint),
                )
                delay = r.headers.get("retry-after", "")
                raise Remote(site, r.status_code, int(delay) if delay.isdigit() else 0)
            return r.json() if method == "GET" or read_json else None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        log.warning(
            "观看同步 %s %s %s %s：%s",
            site, method, route,
            f"HTTP {response_status} 响应解析失败" if response_status else "请求未完成",
            type(exc).__name__,
        )
        raise Remote(site, 503) from None


async def jelly(server, path, **params):
    return await call(
        "Jellyfin", server.url, path, _authorization(token(server)), params=params,
    )


async def bgm(account, path, **kwargs):
    key = account if isinstance(account, str) else token(account)
    return await call(
        "Bangumi",
        "https://api.bgm.tv/v0",
        path,
        {
            "Authorization": "Bearer " + key,
            "User-Agent": "Thuninisan/my-anime-manager (https://github.com/Thuninisan/my-anime-manager)",
        },
        **kwargs,
    )


async def views(server, user):
    result = await jelly(server, "/UserViews", userId=user)
    return [{"id": guid(i["Id"]), "name": i["Name"]} for i in result["Items"]]


async def items(server, b):
    for library in b.policy["libraries"]:
        offset = 0
        while True:
            page = await jelly(
                server,
                "/Items",
                userId=b.jelly,
                parentId=library,
                recursive=True,
                includeItemTypes="Episode,Movie,Video",
                fields="ProviderIds,Path",
                enableUserData=True,
                startIndex=offset,
                limit=200,
            )
            for item in page["Items"]:
                yield library, item
            offset += len(page["Items"])
            if not page["Items"] or offset >= page["TotalRecordCount"]:
                break


async def authenticate(server, username, password):
    """用独立设备会话验证身份，验证后注销，不持久化登录凭据。"""
    device_id = uuid4().hex
    login = "/Users/AuthenticateByName"
    logout = "/Sessions/Logout"
    info = await call(
        "Jellyfin", server.url, login,
        _authorization(device_id=device_id), "POST", read_json=True,
        json={"Username": username, "Pw": password},
    )
    await call(
        "Jellyfin", server.url, logout,
        _authorization(info["AccessToken"], device_id), "POST",
    )
    if guid(info["ServerId"]) != server.server:
        raise HTTPException(409, "Jellyfin 服务器身份已变化")
    return guid(info["User"]["Id"]), info["User"]["Name"]
