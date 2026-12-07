"""数据库连接与会话。

设计规格 §5.1「DB 并发」红线（M0 之后放宽：并发发言不再互等一条连接）：
1. SQLite 用 NullPool + connect_args={"timeout": 30} —— 每个会话一条短连接，
   写事务靠 busy_timeout 排队；非 SQLite 用常规连接池，size=5；
2. connect_args={"check_same_thread": False} —— FastAPI 线程池跨线程借还；
3. busy_timeout=30000 + WAL + synchronous=NORMAL；
4. 序号竞争与偶发写锁由上层短事务 + 重试兜住（见 app/meeting/store.py:add_turn）。
**SSE 生成器绝不持有 session，node_token 不落库。**

schema 演进不在这里：P1-4 起补列是显式的一次性迁移
（``app/db/migrate_legacy.py`` + ``backend/scripts/migrate_legacy_schema.py``），
启动只建缺失的表。
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool, QueuePool

from app.config import settings


class Base(DeclarativeBase):
    pass


_SQLITE = settings.db_url.startswith("sqlite")

engine = create_engine(
    settings.db_url,
    # SQLite 走 NullPool：每个会话一条短连接，写事务之间靠 busy_timeout 排队，
    # 不再被 pool_size=1 串成「并发发言互等 60s」；非 SQLite 用常规连接池，size=5。
    **(
        {"poolclass": NullPool,
         "connect_args": {"check_same_thread": False, "timeout": 30}}
        if _SQLITE else
        {"poolclass": QueuePool, "pool_size": 5, "max_overflow": 0, "pool_timeout": 60}
    ),
    future=True,
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:  # pragma: no cover
    if not settings.db_url.startswith("sqlite"):
        return
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


SessionLocal = sessionmaker(
    bind=engine, class_=Session, autoflush=False, expire_on_commit=False, future=True
)


@contextmanager
def session_scope() -> Iterator[Session]:
    """短借短还。禁止在 with 块内 await。"""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db() -> None:
    """只建缺失的表；不改已有表的列。

    老库要先跑 ``scripts/migrate_legacy_schema.py``（一次性、带版本号、可重入）。
    把补列留在启动路径里会让「启动」和「改 schema」两件事互相绑死——P1-4 之前每
    次启动都 inspect 全表，失败面大且没人知道库升到哪一版。
    """
    from app.db import models  # noqa: F401  确保 ORM 已注册

    settings.ensure_dirs()
    Base.metadata.create_all(bind=engine)
