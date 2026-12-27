"""Schema versioning for BizBooks documents.

Every ``.books`` file carries its own Alembic revision in an
``alembic_version`` table. ``migrate`` is called when a document is
opened, before any session is created, and brings the file to the
current schema head:

* new files are created by running the migrations from base;
* legacy files carrying the baseline schema but no version table are
  backed up, stamped as the baseline revision, and upgraded;
* versioned files behind head are backed up and upgraded;
* files at a revision this build does not know (typically created by a
  newer version of the app) are refused before anything is modified.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import Connection, Engine, create_engine, inspect

VERSION_TABLE = "alembic_version"
BASELINE_REVISION = "0001"
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


class SchemaError(Exception):
    """The document's schema cannot be opened or migrated safely."""


@dataclass(frozen=True)
class MigrationOutcome:
    """What opening a document did to its schema."""

    action: Literal["created", "adopted", "upgraded", "unchanged"]
    from_revision: str | None
    to_revision: str
    backup: Path | None = None


def _config() -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    return config


def _script_directory(config: Config) -> ScriptDirectory:
    return ScriptDirectory.from_config(config)


def _head(script: ScriptDirectory) -> str:
    heads = script.get_heads()
    if len(heads) != 1:
        raise SchemaError(
            f"Expected one schema revision head, found {len(heads)}"
        )
    return heads[0]


def head_revision() -> str:
    """The revision this build of the app expects."""
    return _head(_script_directory(_config()))


def current_revision(connection: Connection) -> str | None:
    """The revision recorded in *connection*, or None when unversioned."""
    return MigrationContext.configure(connection).get_current_revision()


def _revision_is_known(script: ScriptDirectory, revision: str) -> bool:
    try:
        return script.get_revision(revision) is not None
    except CommandError:
        return False


@contextmanager
def _migration_transaction(engine: Engine) -> Iterator[Connection]:
    """A connection with one real transaction around schema changes.

    pysqlite's legacy transaction handling commits before DDL unless its
    isolation level is disabled and BEGIN is emitted explicitly, which
    would leave a failed migration half-applied. Restore the connection's
    driver setting before it returns to the pool.
    """
    with engine.connect() as connection:
        raw: sqlite3.Connection | None = None
        previous_isolation = None
        if connection.dialect.name == "sqlite":
            raw = cast(
                sqlite3.Connection, connection.connection.dbapi_connection
            )
            previous_isolation = raw.isolation_level
            raw.isolation_level = None
            connection.exec_driver_sql("BEGIN")
        else:
            connection.begin()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            if raw is not None:
                raw.isolation_level = previous_isolation


def _upgrade_to(config: Config, engine: Engine, revision: str) -> None:
    """Run migrations up to *revision* in one transaction when possible."""
    with _migration_transaction(engine) as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, revision)


def _schema_signature(connection: Connection) -> dict[str, frozenset[str]]:
    inspector = inspect(connection)
    return {
        table: frozenset(
            column["name"] for column in inspector.get_columns(table)
        )
        for table in inspector.get_table_names()
        if table != VERSION_TABLE
    }


def _baseline_schema() -> dict[str, frozenset[str]]:
    """The table/column layout of the baseline revision.

    Built by applying revision 0001 to a throwaway in-memory database so
    legacy adoption stays correct even after later migrations change the
    live models.
    """
    config = _config()
    engine = create_engine("sqlite://")
    try:
        _upgrade_to(config, engine, BASELINE_REVISION)
        with engine.connect() as connection:
            return _schema_signature(connection)
    finally:
        engine.dispose()


def _legacy_mismatches(connection: Connection) -> list[str]:
    expected = _baseline_schema()
    actual = _schema_signature(connection)
    problems: list[str] = []
    for table in sorted(expected.keys() - actual.keys()):
        problems.append(f"missing table {table!r}")
    for table in sorted(actual.keys() - expected.keys()):
        problems.append(f"unexpected table {table!r}")
    for table in sorted(expected.keys() & actual.keys()):
        for column in sorted(expected[table] - actual[table]):
            problems.append(f"missing column {table}.{column}")
        for column in sorted(actual[table] - expected[table]):
            problems.append(f"unexpected column {table}.{column}")
    return problems


def _backup_path(path: Path, revision: str | None) -> Path:
    tag = revision or "legacy"
    candidate = path.with_name(
        f"{path.stem}.pre-migration-{tag}{path.suffix}"
    )
    counter = 1
    while candidate.exists():
        candidate = path.with_name(
            f"{path.stem}.pre-migration-{tag}-{counter}{path.suffix}"
        )
        counter += 1
    return candidate


def _backup_database(path: Path, revision: str | None) -> Path:
    """Write a consistent copy of the SQLite file beside it."""
    destination = _backup_path(path, revision)
    source = None
    target = None
    try:
        source = sqlite3.connect(str(path))
        target = sqlite3.connect(str(destination))
        source.backup(target)
    except (OSError, sqlite3.Error) as exc:
        if target is not None:
            target.close()
        if source is not None:
            source.close()
        destination.unlink(missing_ok=True)
        raise SchemaError(
            f"Could not back up {path.name} before migrating: {exc}"
        ) from exc
    target.close()
    source.close()
    return destination


def _check_known(script: ScriptDirectory, revision: str) -> None:
    if not _revision_is_known(script, revision):
        raise SchemaError(
            "This book was created by a newer version of BizBooks "
            f"(unknown schema revision {revision!r})."
        )


def migrate(engine: Engine, path: str | Path) -> MigrationOutcome:
    """Bring the document's schema at *path* to the current head."""
    path = Path(path).expanduser().resolve()
    config = _config()
    script = _script_directory(config)
    head = _head(script)

    with engine.connect() as connection:
        tables = set(inspect(connection).get_table_names())
        versioned = VERSION_TABLE in tables
        app_tables = tables - {VERSION_TABLE}

        if versioned:
            recorded = current_revision(connection)
            if recorded is None:
                if app_tables:
                    raise SchemaError(
                        "This book has no recorded schema revision."
                    )
                action = "created"
                from_revision = None
            else:
                _check_known(script, recorded)
                if recorded == head:
                    return MigrationOutcome("unchanged", recorded, head)
                action = "upgraded"
                from_revision = recorded
        elif not app_tables:
            action = "created"
            from_revision = None
        else:
            problems = _legacy_mismatches(connection)
            if problems:
                raise SchemaError(
                    "This book predates schema versioning and does not "
                    "match the baseline schema: " + "; ".join(problems)
                )
            action = "adopted"
            from_revision = None

    if action == "created":
        _upgrade_to(config, engine, head)
        return MigrationOutcome("created", None, head)

    backup = _backup_database(path, from_revision)
    if action == "adopted":
        with _migration_transaction(engine) as connection:
            MigrationContext.configure(connection).stamp(
                script, BASELINE_REVISION
            )
    _upgrade_to(config, engine, head)
    return MigrationOutcome(
        "adopted" if action == "adopted" else "upgraded",
        from_revision,
        head,
        backup,
    )
