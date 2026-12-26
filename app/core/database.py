from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import Engine, create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.migrations import migrate
from app.core.schema import Account, Entry, ReportTemplate, Transaction

if TYPE_CHECKING:
    from app.reports.templates import BuiltInTemplate


def _built_in_templates() -> list[BuiltInTemplate]:
    """The built-in report templates, imported lazily to avoid a cycle.

    Loading the templates imports the report classes, which read the
    company profile through app.core.settings, which imports this module.
    """
    from app.reports.templates import BUILT_IN_TEMPLATES

    return BUILT_IN_TEMPLATES


def has_accounts(session: Session) -> bool:
    """True if the accounts table holds at least one row."""
    return bool(session.scalar(select(func.count()).select_from(Account)))


def seed_accounts(session: Session, roots: Sequence[Account]) -> None:
    """Persist a tree of transient accounts, preserving parent links."""

    def persist(source: Account, parent: Account | None) -> None:
        # A transient source account carries None for locked until it is
        # flushed, so bool() normalizes it to False.
        row = Account(
            name=source.name,
            side=source.side,
            locked=bool(source.locked),
            is_cash=bool(source.is_cash),
            account_class=source.account_class,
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


def has_report_templates(session: Session) -> bool:
    """True if the report_templates table holds at least one row."""
    return bool(
        session.scalar(select(func.count()).select_from(ReportTemplate))
    )


def seed_report_templates(session: Session) -> None:
    """Persist the app's built-in report templates into the document."""
    for template in _built_in_templates():
        session.add(
            ReportTemplate(
                name=template.name, source=template.source, built_in=True
            )
        )


def ensure_report_templates(session: Session) -> None:
    """Add any missing built-in templates.

    Documents created before a report type existed gain its built-in
    template on open; existing templates keep their edits.
    """
    existing_names = set(session.scalars(select(ReportTemplate.name)))
    for template in _built_in_templates():
        if template.name not in existing_names:
            session.add(
                ReportTemplate(
                    name=template.name, source=template.source, built_in=True
                )
            )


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
        """Open (creating if needed) the SQLite database at *path*, bring
        its schema to the current revision, and seed it when it holds no
        accounts."""
        path = Path(path).expanduser().resolve()
        url = f"sqlite:///{path}"
        engine = create_engine(url)
        try:
            migrate(engine, path)
            session_factory = sessionmaker(bind=engine, expire_on_commit=False)
            db = cls(engine, session_factory)
            with db.session_scope() as session:
                if (
                    (seed_roots is not None or entries is not None)
                    and not has_accounts(session)
                ):
                    if seed_roots is not None:
                        seed_accounts(session, seed_roots)
                    if entries is not None:
                        seed_entries(session, entries)
                # Built-in report templates are seeded into every document on
                # first open, mirroring how the sample chart seeds new ones.
                if not has_report_templates(session):
                    seed_report_templates(session)
                # Existing documents gain newly introduced built-in templates
                # and pick up factory fixes without losing user edits.
                ensure_report_templates(session)
        except Exception:
            engine.dispose()
            raise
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
    return it. Seeding happens when the database holds no accounts.

    The new database is opened before the previous one is disposed, so a
    failed open or migration leaves the active document untouched.
    """
    global _default_db
    new_db = Database.create(path, seed_roots, entries)
    previous = _default_db
    _default_db = new_db
    if previous is not None:
        previous.dispose()
    return new_db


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