"""Drop the user-authored import rule name.

Rules are identified by a label generated from their conditions and
balancing account instead.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-21

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("import_rules") as batch_op:
        batch_op.drop_column("name")


def downgrade() -> None:
    with op.batch_alter_table("import_rules") as batch_op:
        batch_op.add_column(
            sa.Column(
                "name",
                sa.String(length=255),
                nullable=False,
                server_default="",
            )
        )
