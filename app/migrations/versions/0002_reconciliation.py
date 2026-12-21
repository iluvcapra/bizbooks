"""Add account reconciliation records.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-21

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "reconciliations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("statement_date", sa.Date(), nullable=False),
        sa.Column("statement_balance", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "IN_PROGRESS",
                "COMPLETED",
                name="reconciliation_status",
            ),
            nullable=False,
        ),
        sa.Column("beginning_balance", sa.Integer(), nullable=True),
        sa.Column("cleared_balance", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_reconciliations"),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name="fk_reconciliations_account_id_accounts",
        ),
    )
    op.create_index(
        "ix_reconciliations_account_status",
        "reconciliations",
        ["account_id", "status"],
        unique=False,
    )

    op.create_table(
        "reconciliation_entries",
        sa.Column("reconciliation_id", sa.Integer(), nullable=False),
        sa.Column("entry_id", sa.Integer(), nullable=False),
        sa.Column("previous_status", sa.String(length=1), nullable=True),
        sa.PrimaryKeyConstraint(
            "reconciliation_id",
            "entry_id",
            name="pk_reconciliation_entries",
        ),
        sa.UniqueConstraint(
            "entry_id", name="uq_reconciliation_entries_entry_id"
        ),
        sa.ForeignKeyConstraint(
            ["reconciliation_id"],
            ["reconciliations.id"],
            name="fk_reconciliation_entries_reconciliation_id_reconciliations",
        ),
        sa.ForeignKeyConstraint(
            ["entry_id"],
            ["entries.id"],
            name="fk_reconciliation_entries_entry_id_entries",
        ),
    )


def downgrade() -> None:
    op.drop_table("reconciliation_entries")
    op.drop_index(
        "ix_reconciliations_account_status", table_name="reconciliations"
    )
    op.drop_table("reconciliations")
