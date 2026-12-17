"""SQLAlchemy ORM models.

Importing every model here guarantees they are registered on ``Base.metadata`` before
Alembic or ``create_all`` inspects it.
"""

from app.models.audit import AuditEvent
from app.models.conversation import Conversation, Message
from app.models.document import Chunk, Document, DocumentPermission, DocumentStatus, Visibility
from app.models.evaluation import EvaluationRun
from app.models.user import Role, User

__all__ = [
    "AuditEvent",
    "Chunk",
    "Conversation",
    "Document",
    "DocumentPermission",
    "DocumentStatus",
    "EvaluationRun",
    "Message",
    "Role",
    "User",
    "Visibility",
]
