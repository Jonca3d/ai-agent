"""initial receipt domain schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-06-21

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "receipts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("thread_id", sa.String(length=128), nullable=False),
        sa.Column("channel", sa.String(length=32), nullable=False, server_default="web"),
        sa.Column("content_type", sa.String(length=16), nullable=False, server_default="text"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="extracted"),
        sa.Column("store_name", sa.String(length=512), nullable=True),
        sa.Column("purchase_datetime", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purchase_datetime_text", sa.String(length=128), nullable=True),
        sa.Column("purchase_datetime_source", sa.String(length=64), nullable=True),
        sa.Column("receipt_total", sa.String(length=64), nullable=True),
        sa.Column("sum_matches", sa.Boolean(), nullable=True),
        sa.Column("sum_validation", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("source_text", sa.Text(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("purchase_probability", sa.Float(), nullable=True),
        sa.Column("final_answer", sa.Text(), nullable=True),
        sa.Column("edited_by_user", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_receipts_thread_id", "receipts", ["thread_id"])
    op.create_index("ix_receipts_status", "receipts", ["status"])

    op.create_table(
        "receipt_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("receipt_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("raw_name", sa.String(length=512), nullable=True),
        sa.Column("name", sa.String(length=512), nullable=True),
        sa.Column("quantity", sa.Float(), nullable=True),
        sa.Column("unit", sa.String(length=64), nullable=True),
        sa.Column("unit_price", sa.String(length=64), nullable=True),
        sa.Column("price", sa.String(length=64), nullable=True),
        sa.Column("expense_category_id", sa.String(length=64), nullable=True),
        sa.Column("expense_category_name", sa.String(length=128), nullable=True),
        sa.Column("source_lines", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("source_text", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["receipt_id"], ["receipts.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_receipt_items_receipt_id", "receipt_items", ["receipt_id"])

    op.create_table(
        "media_objects",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("receipt_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=True),
        sa.Column("filename", sa.String(length=512), nullable=True),
        sa.Column("storage", sa.String(length=16), nullable=True),
        sa.Column("bucket", sa.String(length=256), nullable=True),
        sa.Column("object_key", sa.String(length=1024), nullable=True),
        sa.Column("local_path", sa.String(length=1024), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=True),
        sa.Column("ocr_text", sa.Text(), nullable=True),
        sa.Column("transcript", sa.Text(), nullable=True),
        sa.Column("html_content", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["receipt_id"], ["receipts.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_media_objects_receipt_id", "media_objects", ["receipt_id"])

    op.create_table(
        "receipt_edits",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("receipt_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("item_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("field", sa.String(length=128), nullable=False),
        sa.Column("old_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column("edited_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["receipt_id"], ["receipts.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_receipt_edits_receipt_id", "receipt_edits", ["receipt_id"])


def downgrade() -> None:
    op.drop_index("ix_receipt_edits_receipt_id", table_name="receipt_edits")
    op.drop_table("receipt_edits")
    op.drop_index("ix_media_objects_receipt_id", table_name="media_objects")
    op.drop_table("media_objects")
    op.drop_index("ix_receipt_items_receipt_id", table_name="receipt_items")
    op.drop_table("receipt_items")
    op.drop_index("ix_receipts_status", table_name="receipts")
    op.drop_index("ix_receipts_thread_id", table_name="receipts")
    op.drop_table("receipts")
