from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from decimal import Decimal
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
        row = Account(name=source.name, side=source.side)
        if parent is not None:
            row.parent = parent
        session.add(row)
        for child in source.children:
            persist(child, row)

    for root in roots:
        persist(root, None)


def seed_entries(
    session: Session, entries_by_account: Mapping[str, Sequence[Entry]]
) -> None:
    """Attach transient sample entries to persisted accounts, matched by name."""
    accounts = {account.name: account for account in session.scalars(select(Account))}
    for name, entries in entries_by_account.items():
        account = accounts.get(name)
        if account is not None:
            account.entries.extend(entries)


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
        entries: Mapping[str, Sequence[Entry]] | None = None,
    ) -> Database:
        """Open (creating if needed) the SQLite database at *path*, ensure
        the schema exists, and seed it when it holds no accounts."""
        url = f"sqlite:///{Path(path).expanduser().resolve()}"
        engine = create_engine(url)
        Base.metadata.create_all(engine)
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
    entries: Mapping[str, Sequence[Entry]] | None = None,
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


def cleanup_unbalanced_transactions(db: Database) -> int:
    """Delete every transaction whose entries do not sum to zero.

    The ORM's before_flush check stops unbalanced transactions from
    being written through the application, but rows that reached the
    database by other means — raw SQL, or a schema predating the check —
    could still be unbalanced. This runs on application exit to remove
    them. Deleting a transaction cascades to its entries.

    Returns the number of transactions deleted.
    """
    with db.session_scope() as session:
        unbalanced_ids = session.execute(
            select(Entry.transaction_id)
            .where(Entry.transaction_id.is_not(None))
            .group_by(Entry.transaction_id)
            # Decimal, not int: the amount column is a Cents type, whose
            # process_bind_param expects a Decimal and would reject a bare 0.
            .having(func.sum(Entry.amount) != Decimal(0))
        ).scalars().all()
        if not unbalanced_ids:
            return 0
        txns = session.scalars(
            select(Transaction).where(Transaction.id.in_(unbalanced_ids))
        ).all()
        for txn in txns:
            session.delete(txn)
        return len(txns)