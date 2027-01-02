"""本地账号、首次初始化和会话校验。"""

import hashlib
import os
import secrets
from threading import BoundedSemaphore
from time import time
from typing import Literal
from uuid import uuid4

from starlette.concurrency import run_in_threadpool
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError

from .. import config
from ..db.connection import new_session
from ..db.watch import Binding
from ..services.watch_sync.bindings import detach
from ..services.watch_sync.worker import lock
from ..db.models import Account, LoginSession
from ..utils.paths import USER_DATA_DIR
from .safe_route import SafeRoute

router = APIRouter(prefix="/api/auth", route_class=SafeRoute)
COOKIE = "mam_session"
TTL = 7 * 86400
PASSWORD_SLOTS = BoundedSemaphore(3)
SETUP = USER_DATA_DIR / "mam-setup.key"
Role = Literal["admin", "user"]


def initialized(s):
    return s.scalar(select(Account.id).limit(1)) is not None


def prepare_setup():
    with new_session() as s:
        if initialized(s):
            return
        try:
            fd = os.open(SETUP, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(24) + "\n")


def derive(password: SecretStr, salt: str):
    value = password.get_secret_value()
    if not 10 <= len(value) <= 128:
        raise HTTPException(400, "密码长度应为 10 至 128 个字符")
    # 限制并发密码计算的内存占用。
    if not PASSWORD_SLOTS.acquire(blocking=False):
        raise HTTPException(429, "登录请求繁忙，请稍后重试")
    try:
        key = hashlib.scrypt(value.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=3,
                             maxmem=64 * 1024**2)
    finally:
        PASSWORD_SLOTS.release()
    return salt + ":" + key.hex()


def digest(token: str):
    return hashlib.sha256(token.encode()).hexdigest()


def public(a):
    return dict(id=a.id, username=a.username, role=a.role, enabled=a.enabled)


def lookup(request: Request, s):
    session = s.get(LoginSession, digest(request.cookies.get(COOKIE, "")))
    if session and session.expires > time():
        account = s.get(Account, session.account_id)
        if account and account.enabled:
            return account
    return None


def current(request: Request) -> Account:
    with new_session() as s:
        account = lookup(request, s)
        if not account:
            raise HTTPException(401, "请先登录")
        return account


def admin(account: Account = Depends(current)):
    if account.role != "admin":
        raise HTTPException(403, "仅管理员可操作")
    return account


def business_access(request: Request, account: Account = Depends(current)):
    # 统一保护业务路由的删除操作，非 DELETE 的清理入口另行标注。
    if request.method == "DELETE":
        admin(account)
    return account


class Credentials(BaseModel):
    username: str = Field(pattern=r"^[\p{L}\p{N}_.-]{1,40}$")
    password: SecretStr


class Setup(Credentials):
    key: SecretStr


class Create(Credentials):
    role: Role = "user"


class Edit(BaseModel):
    role: Role | None = None
    enabled: bool | None = None
    password: SecretStr | None = None


class ChangePassword(BaseModel):
    old: SecretStr
    password: SecretStr


def create(s, body, role):
    account = Account(id=uuid4().hex, username=body.username.casefold(), role=role,
                      password_hash=derive(body.password, secrets.token_hex(16)))
    s.add(account)
    try:
        s.flush()
    except IntegrityError:
        raise HTTPException(409, "用户名已存在") from None
    return account


def sign_in(request, response, s, account):
    token = secrets.token_urlsafe(32)
    s.execute(delete(LoginSession).where(LoginSession.expires <= time()))
    s.add(LoginSession(account_id=account.id, digest=digest(token), expires=int(time()) + TTL))
    s.commit()
    response.set_cookie(COOKIE, token, max_age=TTL, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https")
    return public(account)


@router.get("/session")
def session(request: Request):
    with new_session() as s:
        account = lookup(request, s)
        return {"account": public(account) if account else None, "setup": not initialized(s),
                "media_setup_required": account is not None and not config.MEDIA_ROOT}


@router.post("/setup")
def setup(body: Setup, request: Request, response: Response):
    with new_session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        if initialized(s):
            raise HTTPException(409, "已完成初始化")
        key = SETUP.read_bytes().strip()
        if not key or not secrets.compare_digest(key, body.key.get_secret_value().strip().encode()):
            raise HTTPException(403, "初始化密钥错误")
        result = sign_in(request, response, s, create(s, body, "admin"))
        SETUP.unlink(missing_ok=True)
        return result


@router.post("/login")
def login(body: Credentials, request: Request, response: Response):
    with new_session() as s:
        a = s.scalar(select(Account).where(Account.username == body.username.casefold()))
        encoded = a.password_hash if a else secrets.token_hex(16)
        candidate = derive(body.password, encoded.split(":")[0])
        if not a or not a.enabled or not secrets.compare_digest(candidate, encoded):
            raise HTTPException(401, "用户名或密码错误，或账号已停用")
        s.execute(text("BEGIN IMMEDIATE"))
        a = s.get(Account, a.id, populate_existing=True)
        if not a or not a.enabled or a.password_hash != encoded:
            raise HTTPException(401, "账号已变更")
        return sign_in(request, response, s, a)


@router.post("/logout")
def logout(request: Request, response: Response):
    with new_session() as s:
        s.execute(delete(LoginSession).where(LoginSession.digest == digest(request.cookies.get(COOKIE, ""))))
        s.commit()
    response.delete_cookie(COOKIE)
    return {"ok": True}


def revoke(s, identity):
    s.execute(delete(LoginSession).where(LoginSession.account_id == identity))


@router.post("/password")
def password(body: ChangePassword, account: Account = Depends(current)):
    with new_session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        a = s.get(Account, account.id)
        if not a or not a.enabled:
            raise HTTPException(401, "账号已失效")
        if not secrets.compare_digest(derive(body.old, a.password_hash.split(":")[0]), a.password_hash):
            raise HTTPException(400, "原密码错误")
        a.password_hash = derive(body.password, secrets.token_hex(16))
        revoke(s, a.id)
        s.commit()
    return {"ok": True}


@router.get("/accounts")
def accounts(_: Account = Depends(admin)):
    with new_session() as s:
        return [public(a) for a in s.scalars(select(Account).order_by(Account.username))]


@router.post("/accounts")
def add(body: Create, _: Account = Depends(admin)):
    with new_session() as s:
        result = public(create(s, body, body.role))
        s.commit()
        return result


def managed_account(s, request: Request, identity: str):
    # 写锁内复核管理员身份，禁止并发操作导致最后一个管理员被停用或删除。
    s.execute(text("BEGIN IMMEDIATE"))
    actor = lookup(request, s)
    if not actor:
        raise HTTPException(401, "请重新登录")
    admin(actor)
    if actor.id == identity:
        raise HTTPException(400, "不能通过管理接口修改自己")
    account = s.get(Account, identity)
    if not account:
        raise HTTPException(404, "账号不存在")
    return account


@router.delete("/accounts/{identity}", dependencies=[Depends(admin)])
async def remove_account(identity: str, request: Request):
    async with lock:
        with new_session() as s:
            account = managed_account(s, request, identity)
            revoke(s, identity)
            binding = s.scalar(select(Binding).filter_by(mam_user_id=identity))
            if binding:
                detach(s, binding)
            s.delete(account)
            s.commit()
        return {"ok": True}


@router.patch("/accounts/{identity}", dependencies=[Depends(admin)])
async def edit(identity: str, body: Edit, request: Request):
    password_hash = None
    if body.password is not None:
        password_hash = await run_in_threadpool(derive, body.password, secrets.token_hex(16))
    async with lock:
        with new_session() as s:
            a = managed_account(s, request, identity)
            if body.role is not None:
                a.role = body.role
            if body.enabled is not None:
                a.enabled = body.enabled
            if password_hash is not None:
                a.password_hash = password_hash
            revoke(s, identity)
            s.commit()
            return public(a)
