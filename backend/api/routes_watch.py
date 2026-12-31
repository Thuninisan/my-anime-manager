"""观看同步管理入口。"""

import json
import secrets
from hashlib import sha256
from ipaddress import ip_address, ip_network
from pathlib import PurePosixPath
from time import time
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, PositiveInt, SecretStr
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from ..clients.watch import bgm, guid, jelly, views
from ..db.watch import Binding, Job, Override, Run, Server, db
from ..services.watch_sync.auth import seal, token
from ..services.watch_sync.worker import ACTIONS, enqueue, lock


class SafeRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                response = await handler(request)
                response.headers["Cache-Control"] = "no-store"
                return response
            except RequestValidationError as err:
                raise HTTPException(
                    422, "请检查参数 " + str(err.errors()[0]["loc"][-1])
                ) from None
            except IntegrityError:
                raise HTTPException(409, "账号已绑定或数据已变更") from None

        return handle


router = APIRouter(prefix="/api/watch-sync", tags=["Watch Sync"], route_class=SafeRoute)


def need(value):
    if value is None:
        raise HTTPException(404, "记录不存在或尚未配置 Jellyfin")
    return value


def server():
    with db() as s:
        return need(s.get(Server, 1))


class Config(BaseModel):
    url: str
    key: SecretStr = SecretStr("")
    paths: dict[str, str] = {}
    allow: list[str] = []
    retention: int = Field(90, ge=0, le=36500)


@router.get("/server")
@router.get("/diagnostics")
def settings():
    with db() as s:
        c = s.get(Server, 1)
        if not c:
            return {}
        return {
            "url": c.url,
            "server": c.server,
            "paths": c.paths,
            "allow": c.allow,
            "retention": c.retention,
            "events": c.events,
            "configured": bool(c.digest),
        }


@router.post("/server/check")
async def check():
    c = server()
    info = await jelly(c, "/System/Info")
    if guid(info["Id"]) != c.server:
        raise HTTPException(409, "服务器身份已变化")
    return {"name": info["ServerName"]}


@router.patch("/server")
async def save(config: Config):
    url = config.url.strip().rstrip("/")
    try:
        parsed = urlsplit(url)
        _ = parsed.port
    except ValueError:
        raise HTTPException(400, "Jellyfin 地址格式错误") from None
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
    ):
        raise HTTPException(400, "请填写不含凭证的 Jellyfin 地址")
    try:
        allow = [str(ip_network(x, strict=False)) for x in config.allow]
    except ValueError:
        raise HTTPException(400, "无效 IP 或网段") from None
    for p in [*config.paths, *config.paths.values()]:
        if not PurePosixPath(p).is_absolute() or ".." in PurePosixPath(p).parts:
            raise HTTPException(400, "路径规则须为绝对路径")
    with db() as s:
        old = s.get(Server, 1)
    if old:
        token(old)
    key = config.key.get_secret_value().strip()
    if not key and (not old or url != old.url):
        raise HTTPException(400, "首次配置或修改地址时须提供 API Key")
    c = Server(
        id=1,
        url=url,
        key=seal(key, old is None) if key else old.key,
        paths=config.paths,
        allow=allow,
        retention=config.retention,
    )
    info = await jelly(c, "/System/Info")
    c.server = guid(info["Id"])
    async with lock:
        with db(True) as s:
            current = s.get(Server, 1)
            if current and current.server != c.server:
                raise HTTPException(409, "服务器身份不符，已阻止旧账号迁移")
            if current and current.paths != c.paths:
                s.execute(update(Binding).values(revision=Binding.revision + 1))
                s.execute(delete(Run).filter_by(mode="baseline"))
            s.merge(c)
    return {"name": info["ServerName"]}


@router.post("/webhook/rotate")
def rotate():
    secret = secrets.token_urlsafe(32)
    with db(True) as s:
        need(s.get(Server, 1)).digest = sha256(secret.encode()).hexdigest()
    return {"secret": secret}


@router.post("/webhook", status_code=202)
async def hook(request: Request):
    c = server()
    secret = request.headers.get("X-MAM-Secret", "")
    if not c.digest or not secrets.compare_digest(
        c.digest, sha256(secret.encode()).hexdigest()
    ):
        raise HTTPException(403, "Webhook 授权失败")
    if c.allow:
        try:
            if not any(
                ip_address(request.client.host) in ip_network(rule) for rule in c.allow
            ):
                raise ValueError()
        except (ValueError, AttributeError):
            raise HTTPException(403, "来源不在白名单") from None
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 65536:
            raise HTTPException(413)
        raw.extend(chunk)
    try:
        body = json.loads(raw)
        user = guid(body["UserId"])
        item = guid(body["ItemId"])
        kind = body["NotificationType"]
        if guid(body["ServerId"]) != c.server or kind not in (
            "PlaybackStop",
            "UserDataSaved",
            "UserDataChanged",
            "UserDataSave",
        ):
            raise ValueError()
    except (ValueError, KeyError, TypeError, RecursionError):
        raise HTTPException(400, "请检查事件模板与服务器 ID") from None
    expected = (
        {"true": True, "false": False}.get(str(body.get("Played")).lower())
        if kind != "PlaybackStop"
        else None
    )
    with db(True) as s:
        live = s.get(Server, 1)
        if live.digest != c.digest:
            raise HTTPException(403)
        b = s.scalar(select(Binding).filter_by(jelly=user))
        live.events = [
            {"at": time(), "kind": kind, "user": user, "item": item, "bound": bool(b)},
            *live.events[:19],
        ]
        if (
            b
            and b.status != "paused"
            and (kind == "PlaybackStop" or expected is not None)
        ):
            existing = s.scalar(
                select(Job).filter_by(
                    binding=b.id, item=item, kind=kind, status="queued"
                )
            )
            if existing:
                existing.data = {"expected": expected}
            else:
                s.add(
                    Job(binding=b.id, item=item, kind=kind, data={"expected": expected})
                )
    return {"received": True}


@router.get("/users")
async def users():
    return [
        {"id": guid(u["Id"]), "name": u["Name"]}
        for u in await jelly(server(), "/Users")
    ]


@router.get("/libraries")
async def libraries(user: str):
    return await views(server(), guid(user))


class Identity(BaseModel):
    token: SecretStr


@router.post("/identity/verify")
async def verify(body: Identity):
    info = await bgm(body.token.get_secret_value().strip(), "/me")
    return {"id": info["id"], "name": info["nickname"]}


class Policy(BaseModel):
    libraries: list[str] = Field(min_length=1)
    add: bool = True
    finish: bool = False
    manual: bool = True
    held: Literal["resume", "keep", "skip"] = "keep"
    undo: bool = False
    undo_mode: Literal["owned", "all"] = "owned"
    hours: int = Field(0, ge=0, le=8760)
    strategy: Literal["add", "all", "report"] = "add"


class Create(Identity):
    user: str
    bgm: PositiveInt
    policy: Policy


async def validate_policy(user, policy):
    choices = {v["id"] for v in await libraries(user)}
    if not set(policy.libraries) <= choices:
        raise HTTPException(400, "用户无法访问所选媒体库")


@router.post("/bindings")
async def create(body: Create):
    user = guid(body.user)
    name = next((u["name"] for u in await users() if u["id"] == user), None)
    if name is None:
        raise HTTPException(400, "未知 Jellyfin 用户")
    await validate_policy(user, body.policy)
    bg = await verify(body)
    if bg["id"] != body.bgm:
        raise HTTPException(409, "Bangumi 身份已变化")
    with db(True) as s:
        b = Binding(
            jelly=user,
            bgm=bg["id"],
            name=f"{name} → {bg['name']}",
            credential=seal(body.token.get_secret_value().strip()),
            policy=body.policy.model_dump(),
        )
        s.add(b)
        s.flush()
        return {"id": b.id}


@router.get("/bindings")
def bindings():
    with db() as s:
        return [
            {
                "id": b.id,
                "name": b.name,
                "jelly": b.jelly,
                "bgm": b.bgm,
                "status": b.status,
                "policy": b.policy,
            }
            for b in s.scalars(select(Binding))
        ]


class Edit(BaseModel):
    policy: Policy | None = None
    paused: bool | None = None


@router.patch("/bindings/{identity}")
async def edit(identity: str, body: Edit):
    with db() as s:
        user = need(s.get(Binding, identity)).jelly
    if body.policy:
        await validate_policy(user, body.policy)
    async with lock:
        with db(True) as s:
            b = need(s.get(Binding, identity))
            if body.paused is not None and b.status != "expired":
                b.status = "paused" if body.paused else "active"
            if body.policy:
                if (
                    b.policy["libraries"] != body.policy.libraries
                    or not b.policy["hours"]
                    or not body.policy.hours
                ):
                    s.execute(delete(Run).filter_by(binding=b.id, mode="baseline"))
                b.policy = body.policy.model_dump()
                b.next_check = 0
            if body.policy:
                b.revision += 1
    return {}


@router.post("/bindings/{identity}/reauthorize")
async def reauthorize(identity: str, body: Identity):
    bg = await verify(body)
    async with lock:
        with db(True) as s:
            b = need(s.get(Binding, identity))
            if b.bgm != bg["id"]:
                raise HTTPException(409, "必须使用原 Bangumi 账号")
            b.credential = seal(body.token.get_secret_value().strip())
            if b.status == "expired":
                b.status = "active"
            s.execute(
                update(Job)
                .filter_by(binding=b.id, status="blocked")
                .values(status="queued", attempts=0)
            )
    return {}


@router.delete("/bindings/{identity}")
async def remove(identity: str, keep: bool):
    async with lock:
        with db(True) as s:
            b = need(s.get(Binding, identity))
            if keep:
                s.execute(update(Job).filter_by(binding=b.id).values(data={}, item=""))
                s.execute(
                    update(Job)
                    .where(
                        Job.binding == b.id,
                        Job.status.in_(
                            [
                                "queued",
                                "retry",
                                "running",
                                "pending",
                                "blocked",
                                "failed",
                            ]
                        ),
                    )
                    .values(status="cancelled")
                )
            else:
                s.execute(delete(Job).filter_by(binding=b.id))
            c = s.get(Server, 1)
            c.events = [e for e in c.events if e["user"] != b.jelly]
            s.delete(b)
    return {}


@router.get("/overview")
def overview():
    with db() as s:
        return {
            "counts": dict(
                s.execute(select(Job.status, func.count()).group_by(Job.status)).all()
            ),
            "expired": s.scalar(
                select(func.count()).select_from(Binding).filter_by(status="expired")
            ),
        }


@router.get("/history")
@router.get("/pending")
def history(
    request: Request, binding: str = "", status: str = "", page: int = Query(0, ge=0)
):
    query = select(Job)
    if binding:
        query = query.filter_by(binding=binding)
    if request.url.path.endswith("/pending"):
        status = "pending"
    if status:
        query = query.filter_by(status=status)
    with db() as s:
        return [
            {
                "id": j.id,
                "binding": j.binding,
                "kind": j.kind,
                "status": j.status,
                "at": j.created,
                "detail": j.detail,
                "item": j.item,
                "path": j.data.get("path"),
                "run": j.data.get("run"),
                "movie": j.data.get("movie"),
            }
            for j in s.scalars(
                query.order_by(Job.created.desc()).offset(page * 50).limit(50)
            )
        ]


@router.post("/jobs/{identity}/retry")
def retry(identity: str):
    with db(True) as s:
        j = need(s.get(Job, identity))
        if j.status not in ("failed", "retry"):
            raise HTTPException(409, "当前状态不能重试")
        j.attempts, j.status, j.due = 0, "queued", time()
    return {}


class Correction(BaseModel):
    targets: list[tuple[PositiveInt, int]] = Field(min_length=1, max_length=100)


@router.post("/pending/{identity}/resolve")
async def resolve(identity: str, body: Correction):
    async with lock:
        with db(True) as s:
            j = need(s.get(Job, identity))
            if j.status != "pending" or any(
                e < 0 or (not e and not j.data.get("movie")) for _, e in body.targets
            ):
                raise HTTPException(409, "请检查待处理状态和章节 ID")
            path = j.data["path"]
            s.merge(
                Override(
                    path=path,
                    fingerprint=j.data["fingerprint"],
                    targets=sorted(set(body.targets)),
                )
            )
            for row in s.scalars(select(Job).filter_by(status="pending")):
                if row.data.get("path") == path:
                    if row.kind in ("review", "selected"):
                        row.status = "skipped"
                        row.detail = "已修正，请重新预览"
                    else:
                        row.status = "queued"
                        row.attempts = 0
    return {}


@router.post("/bindings/{identity}/previews", status_code=202)
def preview(identity: str, mode: Literal["history", "diff"] = "history"):
    with db(True) as s:
        if need(s.get(Binding, identity)).status != "active":
            raise HTTPException(409, "请先恢复绑定")
        j = Job(binding=identity, kind=mode, item="")
        s.add(j)
        s.flush()
        return {"id": j.id}


@router.get("/previews/{identity}")
def rows(identity: str):
    with db() as s:
        run = need(s.get(Run, identity))
        if run.mode == "baseline":
            raise HTTPException(404)
        return {"rows": run.rows, "binding": run.binding, "mode": run.mode}


@router.post("/previews/{identity}/apply", status_code=202)
def apply(identity: str, indices: list[int]):
    with db(True) as s:
        run = need(s.get(Run, identity))
        b = need(s.get(Binding, run.binding))
        if (
            run.mode not in ("history", "diff")
            or time() - run.created > 86400
            or run.revision != b.revision
            or b.status != "active"
        ):
            raise HTTPException(409, "请重新预览")
        for index in set(indices):
            if (
                not 0 <= index < len(run.rows)
                or run.rows[index]["action"] not in ACTIONS
            ):
                raise HTTPException(400, "选择包含不可执行项")
            enqueue(s, b, run.rows[index])
        run.mode = "applied"
    return {}
