from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, func, inspect, select, text

from app.core import migrations
from app.core.database import (
    Database,
    default_database,
    initialize,
    session_scope,
)
from app.core.migrations import (
    SchemaError,
    current_revision,
    head_revision,
    migrate,
)
from app.core.schema import Account, Base, ReportTemplate
from app.core.types import AccountSide


def _url(path: Path) -> str:
    return f"sqlite:///{path}"


def _create_legacy_document(path: Path) -> None:
    """Build a baseline-schema database without a version table.

    Mirrors what the app produced with ``Base.metadata.create_all`` before
    migration tracking existed: every table that existed at the baseline
    revision, and none added by later migrations.
    """
    engine = create_engine(_url(path))
    # The baseline schema is the current metadata minus tables introduced
    # by later revisions. Keep this list in step with new migrations.
    later_tables = {"reconciliations", "reconciliation_entries"}
    baseline_tables = [
        table
        for name, table in Base.metadata.tables.items()
        if name not in later_tables
    ]
    Base.metadata.create_all(engine, tables=baseline_tables)
    with engine.begin() as connection:
        connection.execute(
            Account.__table__.insert().values(name="Cash", side="DEBIT", locked=False)
        )
        # The baseline's import_rules table still carries the name column
        # that revision 0003 drops.
        connection.exec_driver_sql(
            "alter table import_rules "
            "add column name varchar(255) not null default ''"
        )
        # The baseline accounts table predates revision 0004's is_cash.
        connection.exec_driver_sql("alter table accounts drop column is_cash")
    engine.dispose()


def _set_revision(path: Path, revision: str) -> None:
    engine = create_engine(_url(path))
    with engine.begin() as connection:
        connection.execute(
            text("update alembic_version set version_num = :revision"),
            {"revision": revision},
        )
    engine.dispose()


def _install_extra_revision(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, upgrade_body: str
) -> str:
    """Point the migration runner at a copy with a synthetic revision.

    The synthetic revision sits after the current head and returns its
    revision id so callers can assert against it.
    """
    head = head_revision()
    revision = "9998"
    root = tmp_path / "migrations"
    shutil.copytree(migrations.MIGRATIONS_DIR, root)
    (root / "versions" / f"{revision}_test_change.py").write_text(
        f'''"""Synthetic test revision."""
from alembic import op
import sqlalchemy as sa

revision = "{revision}"
down_revision = "{head}"
branch_labels = None
depends_on = None


def upgrade() -> None:
{upgrade_body}


def downgrade() -> None:
    with op.batch_alter_table("contacts") as batch:
        batch.drop_column("nickname")
'''
    )
    monkeypatch.setattr(migrations, "MIGRATIONS_DIR", root)
    return revision


def test_fresh_document_is_created_at_head(tmp_path):
    path = tmp_path / "fresh.books"
    engine = create_engine(_url(path))

    outcome = migrate(engine, path)

    assert outcome.action == "created"
    assert outcome.from_revision is None
    assert outcome.to_revision == head_revision()
    assert outcome.backup is None
    with engine.connect() as connection:
        assert current_revision(connection) == head_revision()
        assert (
            compare_metadata(
                MigrationContext.configure(
                    connection, opts={"compare_type": True}
                ),
                Base.metadata,
            )
            == []
        )
    engine.dispose()


def test_database_create_migrates_then_reopen_is_a_noop(tmp_path):
    path = tmp_path / "book.books"
    db = Database.create(path)
    db.dispose()

    engine = create_engine(_url(path))
    outcome = migrate(engine, path)

    assert outcome.action == "unchanged"
    assert outcome.backup is None
    engine.dispose()


def test_legacy_document_is_adopted_with_backup(tmp_path):
    path = tmp_path / "legacy.books"
    _create_legacy_document(path)
    engine = create_engine(_url(path))

    outcome = migrate(engine, path)

    assert outcome.action == "adopted"
    assert outcome.from_revision is None
    assert outcome.to_revision == head_revision()
    assert outcome.backup is not None
    assert outcome.backup.exists()
    with engine.connect() as connection:
        assert current_revision(connection) == head_revision()
        assert (
            connection.execute(text("select name from accounts")).scalar_one()
            == "Cash"
        )
    backup_engine = create_engine(_url(outcome.backup))
    assert "alembic_version" not in inspect(backup_engine).get_table_names()
    backup_engine.dispose()
    engine.dispose()


def test_legacy_document_missing_a_column_is_refused_untouched(tmp_path):
    path = tmp_path / "legacy.books"
    _create_legacy_document(path)
    engine = create_engine(_url(path))
    with engine.begin() as connection:
        connection.exec_driver_sql("alter table accounts drop column bank_id")

    with pytest.raises(SchemaError, match="bank_id"):
        migrate(engine, path)

    assert not (tmp_path / "legacy.pre-migration-legacy.books").exists()
    with engine.connect() as connection:
        assert "alembic_version" not in inspect(connection).get_table_names()
    engine.dispose()


def test_newer_schema_revision_is_refused(tmp_path):
    path = tmp_path / "newer.books"
    db = Database.create(path)
    db.dispose()
    _set_revision(path, "9999")
    engine = create_engine(_url(path))

    with pytest.raises(SchemaError, match="newer version"):
        migrate(engine, path)

    engine.dispose()


def test_failed_open_leaves_active_database_usable(tmp_path):
    active = initialize(tmp_path / "active.books")
    newer_path = tmp_path / "newer.books"
    other = Database.create(newer_path)
    other.dispose()
    _set_revision(newer_path, "9999")

    with pytest.raises(SchemaError):
        initialize(newer_path)

    assert default_database() is active
    with session_scope() as session:
        assert session.scalar(select(func.count()).select_from(ReportTemplate)) >= 1


def test_upgrade_to_newer_revision_backs_up(tmp_path, monkeypatch):
    path = tmp_path / "book.books"
    db = Database.create(path)
    db.dispose()
    base_head = head_revision()
    extra_revision = _install_extra_revision(
        monkeypatch,
        tmp_path,
        '    op.add_column("contacts", sa.Column("nickname", sa.String(length=255), nullable=True))',
    )
    engine = create_engine(_url(path))

    outcome = migrate(engine, path)

    assert outcome.action == "upgraded"
    assert outcome.from_revision == base_head
    assert outcome.to_revision == extra_revision
    assert outcome.backup is not None
    assert outcome.backup.name == f"book.pre-migration-{base_head}.books"
    assert outcome.backup.exists()
    with engine.connect() as connection:
        columns = {col["name"] for col in inspect(connection).get_columns("contacts")}
        assert "nickname" in columns
        assert current_revision(connection) == extra_revision
    engine.dispose()


def test_failed_upgrade_rolls_back_to_previous_revision(tmp_path, monkeypatch):
    path = tmp_path / "book.books"
    db = Database.create(path)
    db.dispose()
    base_head = head_revision()
    _install_extra_revision(
        monkeypatch,
        tmp_path,
        '    op.add_column("contacts", sa.Column("nickname", sa.String(length=255), nullable=True))\n    raise RuntimeError("boom")',
    )
    engine = create_engine(_url(path))

    with pytest.raises(RuntimeError, match="boom"):
        migrate(engine, path)

    assert (tmp_path / f"book.pre-migration-{base_head}.books").exists()
    with engine.connect() as connection:
        columns = {col["name"] for col in inspect(connection).get_columns("contacts")}
        assert "nickname" not in columns
        assert current_revision(connection) == base_head
    engine.dispose()


def test_revision_0003_drops_import_rule_name(tmp_path):
    path = tmp_path / "book.books"
    db = Database.create(
        path, [Account(name="Cash", side=AccountSide.DEBIT)]
    )
    with db.session_scope() as session:
        account_id = session.scalars(select(Account.id)).one()
    db.dispose()
    engine = create_engine(_url(path))
    with engine.begin() as connection:
        # Simulate a 0002 document: restore the dropped column, stamp the
        # previous revision, and record a rule.
        connection.exec_driver_sql(
            "alter table import_rules "
            "add column name varchar(255) not null default ''"
        )
        connection.exec_driver_sql("alter table accounts drop column is_cash")
        connection.exec_driver_sql(
            "update alembic_version set version_num = '0002'"
        )
        connection.exec_driver_sql(
            "insert into import_rules "
            "(name, enabled, priority, name_pattern, balancing_account_id) "
            "values ('Old', 1, 0, 'rent', ?)",
            (account_id,),
        )

    outcome = migrate(engine, path)

    assert outcome.action == "upgraded"
    assert outcome.from_revision == "0002"
    assert outcome.to_revision == "0004"
    with engine.connect() as connection:
        columns = {
            col["name"]
            for col in inspect(connection).get_columns("import_rules")
        }
        assert "name" not in columns
        row = connection.execute(
            text(
                "select enabled, priority, name_pattern, balancing_account_id "
                "from import_rules"
            )
        ).one()
        assert tuple(row) == (1, 0, "rent", account_id)
    engine.dispose()


def test_revision_0004_adds_account_is_cash(tmp_path):
    path = tmp_path / "book.books"
    db = Database.create(
        path, [Account(name="Cash", side=AccountSide.DEBIT)]
    )
    db.dispose()
    engine = create_engine(_url(path))
    with engine.begin() as connection:
        connection.exec_driver_sql("alter table accounts drop column is_cash")
        connection.exec_driver_sql(
            "update alembic_version set version_num = '0003'"
        )

    outcome = migrate(engine, path)

    assert outcome.action == "upgraded"
    assert outcome.from_revision == "0003"
    assert outcome.to_revision == "0004"
    with engine.connect() as connection:
        columns = {
            col["name"]
            for col in inspect(connection).get_columns("accounts")
        }
        assert "is_cash" in columns
        assert (
            connection.execute(
                text("select is_cash from accounts")
            ).scalar_one()
            == 0
        )
    engine.dispose()
