"""company announcements

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-31 00:10:00
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0004'
down_revision: str | None = '0003'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('company_announcements',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('instrument_id', sa.Integer(), nullable=True),
    sa.Column('company_name', sa.String(length=256), nullable=False),
    sa.Column('announced_at', sa.DateTime(), nullable=False),
    sa.Column('subject', sa.String(length=256), nullable=True),
    sa.Column('detail', sa.Text(), nullable=True),
    sa.Column('kind', sa.String(length=256), nullable=False),
    sa.Column('routine', sa.Boolean(), nullable=False),
    sa.Column('url', sa.Text(), nullable=True),
    sa.Column('content_hash', sa.String(length=64), nullable=False),
    sa.Column('source', sa.String(length=32), nullable=False),
    sa.Column('ingested_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['instrument_id'], ['instruments.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('content_hash')
    )
    op.create_index('ix_announcements_lookup', 'company_announcements', ['instrument_id', 'announced_at'], unique=False)
    op.create_index('ix_announcements_time', 'company_announcements', ['announced_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_announcements_time', table_name='company_announcements')
    op.drop_index('ix_announcements_lookup', table_name='company_announcements')
    op.drop_table('company_announcements')
