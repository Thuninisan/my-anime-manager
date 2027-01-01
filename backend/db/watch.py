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
    allow: Mapped[list] = mapped_column(JSON)
    default_policy: Mapped[dict] = mapped_column(JSON, default=dict)
    retention: Mapped[int]
    events: Mapped[list] = mapped_column(JSON, default=list)


class Binding(Base):
    __tablename__ = "watch_bindings"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    jelly: Mapped[str] = mapped_column(unique=True)
    bgm: Mapped[int | None] = mapped_column(unique=True)
    mam_user_id: Mapped[str | None] = mapped_column(ForeignKey("mam_accounts.id", ondelete="RESTRICT"), unique=True)
    name: Mapped[str]
    credential: Mapped[str | None]
    provider: Mapped[str | None]
    policy: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(default="active")
    revision: Mapped[int] = mapped_column(default=1)
    next_check: Mapped[float] = mapped_column(default=0)


class Job(Base):
    """终态任务同时充当历史，解绑保留时只保留原始随机绑定标识。"""

    __tablename__ = "watch_jobs"
    __table_args__ = (Index("watch_ready", "status", "due"),)
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    mam_user_id: Mapped[str | None] = mapped_column(ForeignKey("mam_accounts.id", ondelete="SET NULL"), index=True)
    binding: Mapped[str]
    item: Mapped[str]
    kind: Mapped[str]
    created: Mapped[float] = mapped_column(default=time)
    status: Mapped[str] = mapped_column(default="queued")
    due: Mapped[float] = mapped_column(default=time)
    attempts: Mapped[int] = mapped_column(default=0)
    detail: Mapped[str] = mapped_column(default="")
    data: Mapped[dict] = mapped_column(JSON, default=dict)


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


def migrate_watch(connection):
    """在启动事务中重建旧绑定表，先保留会被外键级联清除的两张子表。"""
    sql = connection.exec_driver_sql
    columns = {r[1]: r for r in sql("PRAGMA table_info(watch_bindings)")}
    if columns["bgm"][3]:
        for table in ("watch_bindings", "watch_state", "watch_runs"):
            sql(f"CREATE TEMP TABLE old_{table} AS SELECT * FROM {table}")
        sql("DROP TABLE watch_bindings")
        Binding.__table__.create(connection)
        names = ", ".join(c.name for c in Binding.__table__.columns if c.name in columns)
        sql(f"INSERT INTO watch_bindings ({names}) SELECT {names} FROM old_watch_bindings")
        for table in ("watch_state", "watch_runs"):
            sql(f"INSERT INTO {table} SELECT * FROM old_{table}")
        for table in ("watch_bindings", "watch_state", "watch_runs"):
            sql(f"DROP TABLE old_{table}")
    if "mam_user_id" not in {r[1] for r in sql("PRAGMA table_info(watch_jobs)")}:
        sql("ALTER TABLE watch_jobs ADD COLUMN mam_user_id VARCHAR REFERENCES mam_accounts(id) ON DELETE SET NULL")
        sql("CREATE INDEX ix_watch_jobs_mam_user_id ON watch_jobs(mam_user_id)")
        sql("UPDATE watch_jobs SET mam_user_id = (SELECT mam_user_id FROM watch_bindings WHERE id = watch_jobs.binding)")
    if "default_policy" not in {r[1] for r in sql("PRAGMA table_info(watch_server)")}:
        sql("ALTER TABLE watch_server ADD COLUMN default_policy JSON NOT NULL DEFAULT '{}'")
    if "paths" in {r[1] for r in sql("PRAGMA table_info(watch_server)")}:
        sql("ALTER TABLE watch_server DROP COLUMN paths")
        sql("UPDATE watch_bindings SET revision = revision + 1")
        sql("DELETE FROM watch_runs WHERE mode = 'baseline'")
    sql("DROP TABLE IF EXISTS watch_overrides")
