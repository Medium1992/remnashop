"""Grace periods after a paid subscription runs out (docs/s/README.md)."""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "s0005"
down_revision: Union[str, None] = "s0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "s_grace",
        sa.Column("user_remna_id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("expire_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("until", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_s_grace_user_id", "s_grace", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_s_grace_user_id", table_name="s_grace")
    op.drop_table("s_grace")
