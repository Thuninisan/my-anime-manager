"""观看同步管理入口。"""

import json
import secrets
from hashlib import sha256
from ipaddress import ip_address, ip_network
from pathlib import PurePosixPath
from time import time
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, PositiveInt, SecretStr
from sqlalchemy import delete, func, select, update

from .safe_route import SafeRoute
from .routes_auth import admin, current
from ..db.models import Account
from ..services.watch_sync.bindings import detach
from ..clients.watch import authenticate, bgm, guid, jelly, views
from ..db.watch import Binding, Job, Override, Run, Server, db
from ..services.watch_sync.auth import seal, token
from ..services.watch_sync.worker import ACTIONS, enqueue, lock


webhook_router = APIRouter(prefix="/api/watch-sync", route_class=SafeRoute)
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


@router.get("/server", dependencies=[Depends(admin)])
@router.get("/diagnostics", dependencies=[Depends(admin)])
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


@router.post("/server/check", dependencies=[Depends(admin)])
async def check():
    c = server()
    info = await jelly(c, "/System/Info")
    if guid(info["Id"]) != c.server:
        raise HTTPException(409, "服务器身份已变化")
    return {"name": info["ServerName"]}


@router.patch("/server", dependencies=[Depends(admin)])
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


@router.post("/webhook/rotate", dependencies=[Depends(admin)])
def rotate():
    secret = secrets.token_urlsafe(32)
    with db(True) as s:
        need(s.get(Server, 1)).digest = sha256(secret.encode()).hexdigest()
    return {"secret": secret}


@webhook_router.post("/webhook", status_code=202)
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
            and b.status in ("active", "expired")
            and (b.mam_user_id is None or s.get(Account, b.mam_user_id).enabled)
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
                    Job(mam_user_id=b.mam_user_id, binding=b.id, item=item, kind=kind, data={"expected": expected})
                )
    return {"received": True}


@router.get("/users", dependencies=[Depends(admin)])
async def users():
    return [
        {"id": guid(u["Id"]), "name": u["Name"]}
        for u in await jelly(server(), "/Users")
    ]


def owned(s, identity, account):
    b = need(s.get(Binding, identity))
    if b.mam_user_id != account.id:
        raise HTTPException(403, "仅绑定本人可操作")
    return b


def scope(account=Depends(current), manage: bool = False):
    if manage:
        admin(account)
        return None
    return account.id


@router.get("/libraries")
async def libraries(account=Depends(current)):
    with db() as s:
        b = need(s.scalar(select(Binding).filter_by(mam_user_id=account.id)))
    return await views(server(), b.jelly)


class Identity(BaseModel):
    token: SecretStr


@router.post("/identity/verify")
async def verify(body: Identity):
    info = await bgm(body.token.get_secret_value().strip(), "/me")
    return {"id": info["id"], "name": info["nickname"]}


class Defaults(BaseModel):
    add: bool = True
    finish: bool = False
    manual: bool = True
    held: Literal["resume", "keep", "skip"] = "keep"
    undo: bool = False
    undo_mode: Literal["owned", "all"] = "owned"
    hours: int = Field(0, ge=0, le=8760)
    strategy: Literal["add", "all", "report"] = "add"


class Policy(Defaults):
    libraries: list[str] = Field(min_length=1)


@router.get("/defaults", dependencies=[Depends(admin)])
def defaults():
    return Defaults(**server().default_policy)


@router.patch("/defaults", dependencies=[Depends(admin)])
def save_defaults(body: Defaults):
    with db(True) as s:
        need(s.get(Server, 1)).default_policy = body.model_dump()
    return {}


class Login(BaseModel):
    username: str = Field(min_length=1)
    password: SecretStr


class Assignment(BaseModel):
    account_id: str
    jelly: str


def create_pending(owner, user, name):
    with db(True) as s:
        if not need(s.get(Account, owner)).enabled:
            raise HTTPException(409, "账号已禁用")
        policy = Defaults(**need(s.get(Server, 1)).default_policy).model_dump()
        b = Binding(mam_user_id=owner, jelly=user, name=name,
                    policy={**policy, "libraries": []}, status="pending")
        s.add(b)
        s.flush()
        return {"id": b.id}


@router.post("/bindings/login")
async def login(body: Login, account=Depends(current)):
    user, name = await authenticate(server(), body.username, body.password.get_secret_value())
    return create_pending(account.id, user, name)


@router.post("/bindings/assign", dependencies=[Depends(admin)])
async def assign(body: Assignment):
    user = guid(body.jelly)
    name = next((u["name"] for u in await users() if u["id"] == user), None)
    if name is None:
        raise HTTPException(400, "未知 Jellyfin 用户")
    return create_pending(body.account_id, user, name)


@router.post("/bindings/{identity}/claim", dependencies=[Depends(admin)])
async def claim(identity: str, account_id: str):
    async with lock:
        with db(True) as s:
            b = need(s.get(Binding, identity))
            if b.mam_user_id is not None or not need(s.get(Account, account_id)).enabled:
                raise HTTPException(409, "已分配或账号已禁用")
            b.mam_user_id = account_id
            s.execute(update(Job).filter_by(binding=identity).values(mam_user_id=account_id))
    return {}


@router.get("/bindings")
def bindings(owner=Depends(scope)):
    query = select(Binding)
    if owner:
        query = query.filter_by(mam_user_id=owner)
    with db() as s:
        return [
            {
                "id": b.id, "mam_user_id": b.mam_user_id,
                "username": username,
                "name": b.name, "jelly": b.jelly, "bgm": b.bgm,
                "status": b.status, "policy": b.policy,
            }
            for b, username in s.execute(query.add_columns(Account.username).outerjoin(Account, Account.id == Binding.mam_user_id))
        ]


class Edit(BaseModel):
    policy: Policy | None = None
    paused: bool | None = None


@router.patch("/bindings/{identity}")
async def edit(identity: str, body: Edit, account=Depends(current)):
    with db() as s:
        user = owned(s, identity, account).jelly
    if body.policy:
        choices = {v["id"] for v in await views(server(), user)}
        if not set(body.policy.libraries) <= choices:
            raise HTTPException(400, "用户无法访问所选媒体库")
    async with lock:
        with db(True) as s:
            b = owned(s, identity, account)
            if body.paused is not None and b.status in ("active", "paused"):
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
                b.revision += 1
    return {}


@router.post("/bindings/{identity}/reauthorize")
async def reauthorize(identity: str, body: Identity, account=Depends(current)):
    with db() as s:
        owned(s, identity, account)
    bg = await verify(body)
    async with lock:
        with db(True) as s:
            b = owned(s, identity, account)
            if not b.policy["libraries"]:
                raise HTTPException(409, "请先选择同步媒体库")
            if b.status == "pending":
                b.bgm = bg["id"]
                b.name += " → " + bg["name"]
                b.provider = "personal"
                b.status = "active"
            elif b.bgm != bg["id"]:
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


@router.post("/bindings/{identity}/detach")
async def remove(identity: str, keep_jelly: bool = False, account=Depends(current)):
    async with lock:
        with db(True) as s:
            b = need(s.get(Binding, identity))
            if b.mam_user_id != account.id:
                admin(account)
            if keep_jelly and (not b.bgm or not b.mam_user_id):
                raise HTTPException(409, "无法单独解绑")
            detach(s, b, keep_jelly)
    return {}


@router.get("/overview")
def overview(owner=Depends(scope)):
    jobs = select(Job.status, func.count()).group_by(Job.status)
    expired = select(func.count()).select_from(Binding).filter_by(status="expired")
    if owner:
        jobs = jobs.where(Job.mam_user_id == owner)
        expired = expired.where(Binding.mam_user_id == owner)
    with db() as s:
        return {
            "server_configured": s.get(Server, 1) is not None,
            "counts": dict(s.execute(jobs).all()),
            "expired": s.scalar(expired),
        }


@router.get("/mappings")
def mappings():
    with db() as s:
        return [{"path": row.path, "targets": row.targets}
                for row in s.scalars(select(Override).order_by(Override.path))]


@router.get("/history")
@router.get("/pending")
def history(
    request: Request, binding: str = "", status: str = "", page: int = Query(0, ge=0),
    owner=Depends(scope),
):
    query = select(Job)
    if owner:
        query = query.filter_by(mam_user_id=owner)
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


@router.delete("/history/{identity}", dependencies=[Depends(admin)])
def delete_history(identity: str):
    with db(True) as s:
        job = need(s.get(Job, identity))
        if job.status not in ("succeeded", "skipped", "cancelled", "failed"):
            raise HTTPException(409, "只能删除已结束的任务")
        s.delete(job)
    return {}


@router.post("/jobs/{identity}/retry")
def retry(identity: str, account=Depends(current)):
    with db(True) as s:
        j = need(s.get(Job, identity))
        owned(s, j.binding, account)
        if j.status not in ("failed", "retry"):
            raise HTTPException(409, "当前状态不能重试")
        j.attempts, j.status, j.due = 0, "queued", time()
    return {}


class Correction(BaseModel):
    targets: list[tuple[PositiveInt, int]] = Field(min_length=1, max_length=100)


@router.post("/pending/{identity}/resolve", dependencies=[Depends(admin)])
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
def preview(identity: str, mode: Literal["history", "diff"] = "history", account=Depends(current)):
    with db(True) as s:
        if owned(s, identity, account).status != "active":
            raise HTTPException(409, "请先恢复绑定")
        j = Job(mam_user_id=account.id, binding=identity, kind=mode, item="")
        s.add(j)
        s.flush()
        return {"id": j.id}


@router.get("/previews/{identity}")
def rows(identity: str, account=Depends(current)):
    with db() as s:
        run = need(s.get(Run, identity))
        owned(s, run.binding, account)
        if run.mode == "baseline":
            raise HTTPException(404)
        return {"rows": run.rows, "binding": run.binding, "mode": run.mode}


@router.post("/previews/{identity}/apply", status_code=202)
def apply(identity: str, indices: list[int], account=Depends(current)):
    with db(True) as s:
        run = need(s.get(Run, identity))
        b = owned(s, run.binding, account)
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
