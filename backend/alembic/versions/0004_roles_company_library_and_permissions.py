"""roles, shared company library, document permissions, audit log

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-17 20:00:00

Turns the per-user workspaces into ONE company library with two roles.

Schema:
  * users: name, role (admin | employee), department, token_version, last_login_at
  * documents: uploaded_by (the uploader), visibility (company | restricted); owner_id becomes the workspace key
  * document_permissions: per-employee and per-department read grants
  * audit_events: activity log (the source of recent activity and analytics)

Data (existing rows):
  * every existing user becomes an EMPLOYEE; nobody is promoted automatically. Create the first administrator with
    ``python -m scripts.create_admin --promote`` (run from ``backend/``).
  * every existing document moves into the workspace, keeps its uploader in ``uploaded_by`` and becomes
    ``restricted`` (readable by admins only until shared).
  * a file uploaded by two different users collapsed into one document (the earliest is kept), because the
    library holds one copy per file.
  * the vectors in Qdrant carry the OLD owner key, so existing documents are marked ``failed`` with a message and
    their chunk rows are dropped; an administrator re-indexes them with "Reprocess". Re-indexing also removes
    nothing from Qdrant that is still needed: the old vectors are simply never matched again (delete the
    collection to reclaim the space).
"""
import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: Union[str, Sequence[str], None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Must equal app.core.workspace.WORKSPACE_ID (copied, so the migration never changes if the app code does).
WORKSPACE_ID = str(uuid.uuid5(uuid.NAMESPACE_URL, "https://documind.ai/workspace/default"))
REINDEX_MESSAGE = "Re-indexing required after the upgrade to the shared company library. Use Reprocess."


def _json() -> sa.types.TypeEngine:
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    # ---------------------------------------------------------------- users
    op.add_column("users", sa.Column("name", sa.String(length=120), nullable=False, server_default=""))
    op.add_column("users", sa.Column("role", sa.String(length=20), nullable=False, server_default="employee"))
    op.add_column("users", sa.Column("department", sa.String(length=60), nullable=True))
    op.add_column("users", sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("users", sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_users_role", "users", ["role"])
    op.create_check_constraint("ck_users_role", "users", "role IN ('admin', 'employee')")
    op.execute("UPDATE users SET name = split_part(email, '@', 1) WHERE name = ''")

    # ---------------------------------------------------------------- documents
    op.add_column("documents", sa.Column("uploaded_by", sa.Uuid(), nullable=True))
    op.add_column(
        "documents", sa.Column("visibility", sa.String(length=12), nullable=False, server_default="restricted")
    )
    op.create_foreign_key(
        "fk_documents_uploaded_by_users", "documents", "users", ["uploaded_by"], ["id"], ondelete="SET NULL"
    )
    op.create_index("ix_documents_uploaded_by", "documents", ["uploaded_by"])
    op.create_index("ix_documents_visibility", "documents", ["visibility"])
    op.create_check_constraint("ck_documents_visibility", "documents", "visibility IN ('company', 'restricted')")
    op.execute("UPDATE documents SET uploaded_by = owner_id")

    # One copy per file: keep the earliest of identical files uploaded by different people.
    duplicates = (
        "SELECT id FROM (SELECT id, row_number() OVER (PARTITION BY content_hash ORDER BY created_at, id) AS rn "
        "FROM documents) ranked WHERE rn > 1"
    )
    op.execute(f"DELETE FROM chunks WHERE document_id IN ({duplicates})")
    op.execute(f"DELETE FROM documents WHERE id IN ({duplicates})")

    # owner_id stops being a user reference and becomes the workspace key.
    op.drop_constraint("documents_owner_id_fkey", "documents", type_="foreignkey")
    op.execute(
        sa.text(
            "UPDATE documents SET owner_id = CAST(:ws AS uuid), status = 'failed', "
            "error_message = :message, chunk_count = 0"
        ).bindparams(ws=WORKSPACE_ID, message=REINDEX_MESSAGE)
    )
    op.execute("DELETE FROM chunks")  # re-created by Reprocess; the vectors they pointed to are stale

    # ---------------------------------------------------------------- new tables
    op.create_table(
        "document_permissions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("department", sa.String(length=60), nullable=True),
        sa.Column("access_level", sa.String(length=10), nullable=False, server_default="read"),
        sa.Column("granted_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["granted_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document_id", "user_id", name="uq_document_permissions_user"),
        sa.UniqueConstraint("document_id", "department", name="uq_document_permissions_department"),
        sa.CheckConstraint(
            "(user_id IS NOT NULL AND department IS NULL) OR (user_id IS NULL AND department IS NOT NULL)",
            name="ck_document_permissions_one_target",
        ),
        sa.CheckConstraint("access_level IN ('read')", name="ck_document_permissions_level"),
    )
    op.create_index("ix_document_permissions_document_id", "document_permissions", ["document_id"])
    op.create_index("ix_document_permissions_user_id", "document_permissions", ["user_id"])
    op.create_index("ix_document_permissions_department", "document_permissions", ["department"])

    op.create_table(
        "audit_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("target_type", sa.String(length=20), nullable=True),
        sa.Column("target_id", sa.String(length=64), nullable=True),
        sa.Column("target_label", sa.String(length=255), nullable=True),
        sa.Column("detail", _json(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_audit_events_actor_id", "audit_events", ["actor_id"])
    op.create_index("ix_audit_events_created_at", "audit_events", ["created_at"])
    op.create_index("ix_audit_events_action_created", "audit_events", ["action", "created_at"])


def downgrade() -> None:
    op.drop_table("audit_events")
    op.drop_table("document_permissions")
    # Documents go back to belonging to their uploader; documents without one cannot be restored and are removed.
    op.execute("DELETE FROM chunks WHERE document_id IN (SELECT id FROM documents WHERE uploaded_by IS NULL)")
    op.execute("DELETE FROM documents WHERE uploaded_by IS NULL")
    op.execute("UPDATE documents SET owner_id = uploaded_by")
    op.execute("UPDATE chunks SET owner_id = (SELECT owner_id FROM documents WHERE documents.id = chunks.document_id)")
    op.create_foreign_key("documents_owner_id_fkey", "documents", "users", ["owner_id"], ["id"])
    op.drop_constraint("ck_documents_visibility", "documents", type_="check")
    op.drop_index("ix_documents_visibility", table_name="documents")
    op.drop_index("ix_documents_uploaded_by", table_name="documents")
    op.drop_constraint("fk_documents_uploaded_by_users", "documents", type_="foreignkey")
    op.drop_column("documents", "visibility")
    op.drop_column("documents", "uploaded_by")
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.drop_index("ix_users_role", table_name="users")
    op.drop_column("users", "last_login_at")
    op.drop_column("users", "token_version")
    op.drop_column("users", "department")
    op.drop_column("users", "role")
    op.drop_column("users", "name")
