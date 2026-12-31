"""观看同步的独立数据表。"""

from contextlib import contextmanager
from time import time
from uuid import uuid4

from sqlalchemy import JSON, ForeignKey, Index, text
from sqlalchemy.orm import Mapped, Session, mapped_column

from .connection import get_engine
from .models import Base


def uid():
    return uuid4().hex


@contextmanager
def db(write=False):
    with Session(get_engine(), expire_on_commit=False) as session, session.begin():
        if write:
            session.execute(text("BEGIN IMMEDIATE"))
        yield session


class Server(Base):
    __tablename__ = "watch_server"
    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    url: Mapped[str]
    server: Mapped[str]
    key: Mapped[str]
    digest: Mapped[str] = mapped_column(default="")
    paths: Mapped[dict] = mapped_column(JSON)
    allow: Mapped[list] = mapped_column(JSON)
    retention: Mapped[int]
    events: Mapped[list] = mapped_column(JSON, default=list)


class Binding(Base):
    __tablename__ = "watch_bindings"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    jelly: Mapped[str] = mapped_column(unique=True)
    bgm: Mapped[int] = mapped_column(unique=True)
    mam_user_id: Mapped[str | None] = mapped_column(unique=True)
    name: Mapped[str]
    credential: Mapped[str]
    provider: Mapped[str] = mapped_column(default="personal")
    policy: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(default="active")
    revision: Mapped[int] = mapped_column(default=1)
    next_check: Mapped[float] = mapped_column(default=0)


class Job(Base):
    """终态任务同时充当历史，解绑保留时只保留原始随机绑定标识。"""

    __tablename__ = "watch_jobs"
    __table_args__ = (Index("watch_ready", "status", "due"),)
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    binding: Mapped[str]
    item: Mapped[str]
    kind: Mapped[str]
    created: Mapped[float] = mapped_column(default=time)
    status: Mapped[str] = mapped_column(default="queued")
    due: Mapped[float] = mapped_column(default=time)
    attempts: Mapped[int] = mapped_column(default=0)
    detail: Mapped[str] = mapped_column(default="")
    data: Mapped[dict] = mapped_column(JSON, default=dict)


class Override(Base):
    __tablename__ = "watch_overrides"
    path: Mapped[str] = mapped_column(primary_key=True)
    fingerprint: Mapped[str]
    targets: Mapped[list] = mapped_column(JSON)


class State(Base):
    __tablename__ = "watch_state"
    binding: Mapped[str] = mapped_column(
        ForeignKey("watch_bindings.id", ondelete="CASCADE"), primary_key=True
    )
    target: Mapped[str] = mapped_column(primary_key=True)
    owned: Mapped[bool] = mapped_column(default=False)
    sources: Mapped[list] = mapped_column(JSON, default=list)


class Run(Base):
    __tablename__ = "watch_runs"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    binding: Mapped[str] = mapped_column(
        ForeignKey("watch_bindings.id", ondelete="CASCADE"), index=True
    )
    created: Mapped[float] = mapped_column(default=time)
    revision: Mapped[int]
    rows: Mapped[list] = mapped_column(JSON)
    mode: Mapped[str]
