from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.schema import Account, Base

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def init_db(path: str | Path) -> Engine:
    """Open (creating if needed) the SQLite database at *path* and ensure
    the schema exists. Call once at startup, before any queries."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    url = f"sqlite:///{Path(path).expanduser().resolve()}"
    _engine = create_engine(url)
    Base.metadata.create_all(_engine)
    _session_factory = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def initialize(
    path: str | Path, seed_roots: Sequence[Account] | None = None
) -> Engine:
    """Activate the database at *path*: open/create it, ensure the schema,
    and seed it from *seed_roots* when it holds no accounts."""
    engine = init_db(path)
    if seed_roots is not None:
        with session_scope() as session:
            if not has_accounts(session):
                seed_accounts(session, seed_roots)
    return engine


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope: commits on success, rolls back on error."""
    if _session_factory is None:
        raise RuntimeError("Database not initialized; call init_db() first")
    session = _session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def has_accounts(session: Session) -> bool:
    """True if the accounts table holds at least one row."""
    return bool(session.scalar(select(func.count()).select_from(Account)))


def seed_accounts(session: Session, roots: Sequence[Account]) -> None:
    """Persist a tree of transient accounts, preserving parent links."""

    def persist(source: Account, parent: Account | None) -> None:
        row = Account(name=source.name, side=source.side)
        if parent is not None:
            row.parent = parent
        session.add(row)
        for child in source.children:
            persist(child, row)

    for root in roots:
        persist(root, None)