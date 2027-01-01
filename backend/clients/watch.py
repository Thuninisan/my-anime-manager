"""每次操作独立使用目标账号的授权头，禁止跨站重定向。"""

from contextlib import AsyncExitStack
from uuid import UUID

import httpx
from fastapi import HTTPException

from ..services.watch_sync.auth import token
from ..utils.http_client import http_client_manager


def guid(value):
    try:
        return UUID(str(value)).hex
    except ValueError:
        raise HTTPException(400, "无效 Jellyfin ID") from None


class Remote(HTTPException):
    def __init__(self, site, status, delay=0):
        self.site, self.code, self.delay = site, status, delay
        super().__init__(502, f"{site} 请求失败 ({status})")


async def call(site, url, headers, method="GET", missing=False, read_json=False, **kwargs):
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
                url,
                headers=headers,
                follow_redirects=False,
                timeout=15,
                **kwargs,
            )
            if missing and r.status_code == 404:
                return None
            if not r.is_success:
                delay = r.headers.get("retry-after", "")
                raise Remote(site, r.status_code, int(delay) if delay.isdigit() else 0)
            return r.json() if method == "GET" or read_json else None
    except (httpx.HTTPError, ValueError, UnicodeError):
        raise Remote(site, 503) from None


async def jelly(server, path, **params):
    return await call(
        "Jellyfin", server.url + path, {"X-Emby-Token": token(server)}, params=params
    )


async def bgm(account, path, **kwargs):
    key = account if isinstance(account, str) else token(account)
    return await call(
        "Bangumi",
        "https://api.bgm.tv/v0" + path,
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
                includeItemTypes="Episode,Movie",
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
    from uuid import uuid4

    auth = f'MediaBrowser Client="MAM", Device="MAM", DeviceId="{uuid4().hex}", Version="1.0"'
    info = await call(
        "Jellyfin", server.url + "/Users/AuthenticateByName",
        {"Authorization": auth}, "POST", read_json=True,
        json={"Username": username, "Pw": password},
    )
    await call(
        "Jellyfin", server.url + "/Sessions/Logout",
        {"X-Emby-Token": info["AccessToken"]}, "POST",
    )
    if guid(info["ServerId"]) != server.server:
        raise HTTPException(409, "Jellyfin 服务器身份已变化")
    return guid(info["User"]["Id"]), info["User"]["Name"]
