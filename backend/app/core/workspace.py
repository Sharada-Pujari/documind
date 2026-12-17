"""The one company workspace.

DocuMind AI serves a single organisation: every document belongs to the same knowledge base. The retrieval layer
(PostgreSQL chunks, Qdrant payloads, the BM25 cache) is scoped by an ``owner_id`` key, and that key is this
constant. Who may *read* which document is a separate, per-user decision made before retrieval
(``app.services.access_service``); the person who uploaded a document is recorded in ``documents.uploaded_by``.

The value is derived from a fixed name so it is identical on every machine and in every database, which keeps
vectors and chunk rows consistent across restarts, migrations and test runs. It is not a secret.
"""

from __future__ import annotations

import uuid

WORKSPACE_ID: uuid.UUID = uuid.uuid5(uuid.NAMESPACE_URL, "https://documind.ai/workspace/default")
