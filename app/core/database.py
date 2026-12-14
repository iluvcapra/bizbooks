from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from sqlalchemy import Engine, create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.schema import Account, Base, Entry, Transaction


def has_accounts(session: Session) -> bool:
    """True if the accounts table holds at least one row."""
    return bool(session.scalar(select(func.count()).select_from(Account)))


def seed_accounts(session: Session, roots: Sequence[Account]) -> None:
    """Persist a tree of transient accounts, preserving parent links."""

    def persist(source: Account, parent: Account | None) -> None:
        # A transient source account carries None for locked until it is
        # flushed, so bool() normalizes it to False.
        row = Account(
            name=source.name, side=source.side, locked=bool(source.locked)
        )
        if parent is not None:
            row.parent = parent
        session.add(row)
        for child in source.children:
            persist(child, row)

    for root in roots:
        persist(root, None)


def seed_entries(
    session: Session,
    entries_by_account: Mapping[str, Sequence[tuple[date, Entry]]],
) -> None:
    """Attach transient sample entries to persisted accounts, matched by
    name. Each entry is wrapped in its own transaction carrying the date,
    mirroring how imports create a transaction per imported item."""
    accounts = {account.name: account for account in session.scalars(select(Account))}
    for name, dated_entries in entries_by_account.items():
        account = accounts.get(name)
        if account is None:
            continue
        for entry_date, entry in dated_entries:
            entry.transaction = Transaction(date=entry_date)
            account.entries.append(entry)


def _backfill_account_columns(engine: Engine) -> None:
    """Add columns to accounts that were introduced after the schema shipped.

    create_all never alters an existing table, so a document created
    before the column landed would open without it and fail every
    accounts query. accounts.locked is the one such column; older
    files get it in place here.
    """
    with engine.connect() as conn:
        columns = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(accounts)")
        }
        if "locked" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE accounts ADD COLUMN locked BOOLEAN NOT NULL DEFAULT 0"
            )
            conn.commit()


class Database:
    """An open SQLite database: its engine, session factory, and schema.

    Code that needs a database receives one explicitly rather than
    reaching for module-level globals, so the dependency is visible at
    the call site.
    """

    def __init__(
        self, engine: Engine, session_factory: sessionmaker[Session]
    ) -> None:
        self._engine = engine
        self._session_factory = session_factory

    @classmethod
    def create(
        cls,
        path: str | Path,
        seed_roots: Sequence[Account] | None = None,
        entries: Mapping[str, Sequence[tuple[date, Entry]]] | None = None,
    ) -> Database:
        """Open (creating if needed) the SQLite database at *path*, ensure
        the schema exists, and seed it when it holds no accounts."""
        url = f"sqlite:///{Path(path).expanduser().resolve()}"
        engine = create_engine(url)
        Base.metadata.create_all(engine)
        _backfill_account_columns(engine)
        session_factory = sessionmaker(bind=engine, expire_on_commit=False)
        db = cls(engine, session_factory)
        if seed_roots is not None or entries is not None:
            with db.session_scope() as session:
                if not has_accounts(session):
                    if seed_roots is not None:
                        seed_accounts(session, seed_roots)
                    if entries is not None:
                        seed_entries(session, entries)
        return db

    @contextmanager
    def session_scope(self) -> Iterator[Session]:
        """Transactional scope: commits on success, rolls back on error."""
        session = self._session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def dispose(self) -> None:
        """Release the engine's connections."""
        self._engine.dispose()


_default_db: Database | None = None


def initialize(
    path: str | Path,
    seed_roots: Sequence[Account] | None = None,
    entries: Mapping[str, Sequence[tuple[date, Entry]]] | None = None,
) -> Database:
    """Activate the database at *path* as the process-wide default and
    return it. Seeding happens when the database holds no accounts."""
    global _default_db
    if _default_db is not None:
        _default_db.dispose()
    _default_db = Database.create(path, seed_roots, entries)
    return _default_db


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope against the default database."""
    if _default_db is None:
        raise RuntimeError("Database not initialized; call initialize() first")
    with _default_db.session_scope() as session:
        yield session


def default_database() -> Database | None:
    """The process-wide default database, or None if none is active.

    For callers that need the Database object itself (e.g. the ingest
    helpers) rather than just a session against it.
    """
    return _default_db