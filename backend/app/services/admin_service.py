"""Everything the administrator dashboards need, computed from real tables.

Nothing here is estimated or hard-coded: counts come from ``documents``, ``chunks``, ``users`` and the activity
log (``audit_events``). Question analytics are built from the log of questions asked by *employees*; the log
stores which documents each answer cited, never the question or answer text.
"""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.core.workspace import WORKSPACE_ID
from app.models.audit import AuditEvent
from app.models.document import Chunk, Document, DocumentPermission, DocumentStatus, Visibility
from app.models.user import Role, User
from app.schemas.admin import (
    ActiveEmployeeOut,
    ActivityOut,
    AnalyticsOut,
    DashboardOut,
    DayCount,
    DocumentUsageOut,
    EmployeeBrief,
    EmployeeOut,
    PermissionsOut,
    PermissionsRequest,
    ProcessingStatsOut,
)
from app.services import access_service, audit_service
from app.utils.time import utcnow

# Most question events analysed for one analytics view. Beyond this the oldest are left out and the response says so.
MAX_EVENTS = 20_000
_IN_PROGRESS = (DocumentStatus.PENDING.value, DocumentStatus.PROCESSING.value)


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------- activity feed
_VERBS = {
    audit_service.LOGIN: "signed in",
    audit_service.REGISTER: "created an account",
    audit_service.PASSWORD_CHANGED: "changed their password",
    audit_service.DOCUMENT_UPLOADED: "uploaded",
    audit_service.DOCUMENT_DELETED: "deleted",
    audit_service.DOCUMENT_REPROCESSED: "reprocessed",
    audit_service.DOCUMENT_PERMISSIONS: "changed who can read",
    audit_service.EMPLOYEE_CREATED: "created the employee account",
    audit_service.EMPLOYEE_UPDATED: "updated the employee account",
    audit_service.EMPLOYEE_ACTIVATED: "activated the employee account",
    audit_service.EMPLOYEE_DEACTIVATED: "deactivated the employee account",
    audit_service.QUESTION: "asked a question",
}


def _message(actor: str | None, action: str, label: str | None) -> str:
    who = actor or "Someone"
    verb = _VERBS.get(action, action)
    return f"{who} {verb} {label}".strip() if label and action not in (audit_service.QUESTION,) else f"{who} {verb}"


def recent_activity(db: Session, limit: int = 15) -> list[ActivityOut]:
    rows = db.execute(
        select(AuditEvent, User.name, User.role)
        .outerjoin(User, User.id == AuditEvent.actor_id)
        .where(AuditEvent.action != audit_service.LOGOUT)
        .order_by(AuditEvent.created_at.desc())
        .limit(limit)
    ).all()
    return [
        ActivityOut(
            id=e.id,
            action=e.action,
            message=_message(name, e.action, e.target_label),
            actor_name=name,
            actor_role=role,
            target_label=e.target_label,
            created_at=_utc(e.created_at),
        )
        for e, name, role in rows
    ]


# --------------------------------------------------------------------------- dashboard
def _question_filter():
    return (AuditEvent.action == audit_service.QUESTION, User.role == Role.EMPLOYEE.value)


def count_questions(db: Session, since: datetime | None = None) -> int:
    query = (
        select(func.count()).select_from(AuditEvent).join(User, User.id == AuditEvent.actor_id).where(*_question_filter())
    )
    if since is not None:
        query = query.where(AuditEvent.created_at >= since)
    return db.scalar(query) or 0


def dashboard(db: Session) -> DashboardOut:
    by_status = dict(
        db.execute(
            select(Document.status, func.count()).where(Document.owner_id == WORKSPACE_ID).group_by(Document.status)
        ).all()
    )
    employees = db.execute(
        select(func.count(), func.coalesce(func.sum(case((User.is_active.is_(True), 1), else_=0)), 0)).where(
            User.role == Role.EMPLOYEE.value
        )
    ).one()
    chunks = db.scalar(select(func.count()).select_from(Chunk).where(Chunk.owner_id == WORKSPACE_ID)) or 0
    return DashboardOut(
        documents_total=sum(by_status.values()),
        documents_ready=by_status.get(DocumentStatus.READY.value, 0),
        documents_processing=sum(by_status.get(s, 0) for s in _IN_PROGRESS),
        documents_failed=by_status.get(DocumentStatus.FAILED.value, 0),
        chunks_total=chunks,
        employees_total=employees[0],
        employees_active=int(employees[1]),
        questions_total=count_questions(db),
        questions_last_7_days=count_questions(db, utcnow() - timedelta(days=7)),
        recent_activity=recent_activity(db, 10),
    )


# --------------------------------------------------------------------------- analytics
def _question_rows(db: Session, since: datetime | None) -> tuple[list, bool]:
    query = (
        select(AuditEvent.actor_id, AuditEvent.created_at, AuditEvent.detail)
        .join(User, User.id == AuditEvent.actor_id)
        .where(*_question_filter())
        .order_by(AuditEvent.created_at.desc())
        .limit(MAX_EVENTS + 1)
    )
    if since is not None:
        query = query.where(AuditEvent.created_at >= since)
    rows = db.execute(query).all()
    return rows[:MAX_EVENTS], len(rows) > MAX_EVENTS


def citation_counts(db: Session, since: datetime | None = None) -> Counter[str]:
    counts: Counter[str] = Counter()
    rows, _ = _question_rows(db, since)
    for _, _, detail in rows:
        counts.update((detail or {}).get("cited") or [])
    return counts


def analytics(db: Session, days: int) -> AnalyticsOut:
    now = utcnow()
    since = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    rows, truncated = _question_rows(db, since)

    per_day: Counter = Counter()
    cited: Counter[str] = Counter()
    per_user: Counter = Counter()
    last_seen: dict = {}
    answered = 0
    for actor_id, created_at, detail in rows:
        created = _utc(created_at)
        per_day[created.date()] += 1
        per_user[actor_id] += 1
        if actor_id not in last_seen or created > last_seen[actor_id]:
            last_seen[actor_id] = created
        detail = detail or {}
        cited.update(detail.get("cited") or [])
        answered += 1 if detail.get("answered") else 0

    series = [
        DayCount(day=(since + timedelta(days=i)).date(), questions=per_day.get((since + timedelta(days=i)).date(), 0))
        for i in range(days)
    ]

    docs = db.execute(
        select(Document.id, Document.filename, Document.status).where(Document.owner_id == WORKSPACE_ID)
    ).all()
    usage = [DocumentUsageOut(document_id=i, filename=n, citations=cited.get(str(i), 0)) for i, n, _ in docs]
    most = sorted((u for u in usage if u.citations > 0), key=lambda u: (-u.citations, u.filename.lower()))[:5]
    ready_ids = {i for i, _, s in docs if s == DocumentStatus.READY.value}
    least = sorted((u for u in usage if u.document_id in ready_ids), key=lambda u: (u.citations, u.filename.lower()))[:5]

    people = {
        u.id: u
        for u in db.scalars(select(User).where(User.id.in_([a for a in per_user if a is not None]))).all()
    }
    active = [
        ActiveEmployeeOut(
            id=uid, name=people[uid].name, email=people[uid].email, questions=count, last_active=last_seen.get(uid)
        )
        for uid, count in per_user.most_common(5)
        if uid in people
    ]

    totals = db.execute(
        select(
            func.coalesce(func.sum(Document.size_bytes), 0),
            func.coalesce(func.sum(Document.page_count), 0),
            func.avg(case((Document.status == DocumentStatus.READY.value, Document.chunk_count), else_=None)),
        ).where(Document.owner_id == WORKSPACE_ID)
    ).one()
    by_status = Counter(s for _, _, s in docs)
    processing = ProcessingStatsOut(
        ready=by_status[DocumentStatus.READY.value],
        failed=by_status[DocumentStatus.FAILED.value],
        in_progress=sum(by_status[s] for s in _IN_PROGRESS),
        total_size_bytes=int(totals[0]),
        total_pages=int(totals[1]),
        avg_chunks_per_document=round(float(totals[2]), 1) if totals[2] is not None else None,
    )
    return AnalyticsOut(
        days=days,
        questions_total=len(rows),
        answered=answered,
        unanswered=len(rows) - answered,
        questions_per_day=series,
        most_used_documents=most,
        least_used_documents=least,
        most_active_employees=active,
        processing=processing,
        recent_activity=recent_activity(db, 20),
        events_considered=len(rows),
        truncated=truncated,
    )


# --------------------------------------------------------------------------- documents and permissions
def brief(user: User) -> EmployeeBrief:
    return EmployeeBrief(id=user.id, name=user.name, email=user.email, department=user.department)


def permissions_of(db: Session, document: Document) -> PermissionsOut:
    rows = db.scalars(select(DocumentPermission).where(DocumentPermission.document_id == document.id)).all()
    user_ids = [r.user_id for r in rows if r.user_id is not None]
    users = (
        db.scalars(select(User).where(User.id.in_(user_ids)).order_by(User.name)).all() if user_ids else []
    )
    keys = [r.department for r in rows if r.department]
    # Stored lower-cased for matching; show it the way the employees' own departments are spelled.
    spelling = {}
    if keys:
        for d in db.scalars(select(User.department).where(User.department.is_not(None)).distinct()).all():
            spelling.setdefault(access_service.department_key(d), d)
    departments = sorted((spelling.get(k, k) for k in keys), key=str.lower)
    return PermissionsOut(
        document_id=document.id,
        visibility=document.visibility,  # type: ignore[arg-type]
        users=[brief(u) for u in users],
        departments=departments,
    )


class UnknownEmployees(Exception):
    def __init__(self, missing: list[uuid.UUID]) -> None:
        super().__init__("Unknown employees")
        self.missing = missing


def set_permissions(db: Session, document: Document, request: PermissionsRequest, actor: User) -> PermissionsOut:
    """Replace the document's access list. Only existing *employees* can be granted access (admins can already
    read everything), and a company-wide document needs no list, so any entries sent with it are dropped."""
    wanted = list(dict.fromkeys(request.user_ids))
    if request.visibility == Visibility.COMPANY.value:
        wanted_users: list[uuid.UUID] = []
        departments: list[str] = []
    else:
        found = set(
            db.scalars(select(User.id).where(User.id.in_(wanted), User.role == Role.EMPLOYEE.value)).all()
        ) if wanted else set()
        missing = [u for u in wanted if u not in found]
        if missing:
            raise UnknownEmployees(missing)
        wanted_users = wanted
        departments = request.departments

    db.query(DocumentPermission).filter(DocumentPermission.document_id == document.id).delete()
    for user_id in wanted_users:
        db.add(DocumentPermission(document_id=document.id, user_id=user_id, granted_by=actor.id))
    for department in departments:
        db.add(
            DocumentPermission(
                document_id=document.id, department=access_service.department_key(department), granted_by=actor.id
            )
        )
    document.visibility = request.visibility
    db.commit()
    audit_service.record(
        db,
        audit_service.DOCUMENT_PERMISSIONS,
        actor,
        target_type="document",
        target_id=document.id,
        target_label=document.filename,
        detail={"visibility": request.visibility, "users": len(wanted_users), "departments": len(departments)},
    )
    return permissions_of(db, document)


def permission_counts(db: Session, document_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, int]]:
    """``document id -> (granted users, granted departments)``."""
    if not document_ids:
        return {}
    rows = db.execute(
        select(
            DocumentPermission.document_id,
            func.coalesce(func.sum(case((DocumentPermission.user_id.is_not(None), 1), else_=0)), 0),
            func.coalesce(func.sum(case((DocumentPermission.department.is_not(None), 1), else_=0)), 0),
        )
        .where(DocumentPermission.document_id.in_(document_ids))
        .group_by(DocumentPermission.document_id)
    ).all()
    return {doc_id: (int(u), int(d)) for doc_id, u, d in rows}


def uploader_names(db: Session, documents: list[Document]) -> dict[uuid.UUID, str]:
    ids = {d.uploaded_by for d in documents if d.uploaded_by}
    if not ids:
        return {}
    return dict(db.execute(select(User.id, User.name).where(User.id.in_(ids))).all())


# --------------------------------------------------------------------------- employees
def employee_usage(db: Session, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, datetime | None]]:
    if not user_ids:
        return {}
    rows = db.execute(
        select(AuditEvent.actor_id, func.count(), func.max(AuditEvent.created_at))
        .where(AuditEvent.action == audit_service.QUESTION, AuditEvent.actor_id.in_(user_ids))
        .group_by(AuditEvent.actor_id)
    ).all()
    return {uid: (count, last) for uid, count, last in rows}


def employee_out(db: Session, user: User, usage: tuple[int, datetime | None] | None = None) -> EmployeeOut:
    asked = usage[0] if usage else 0
    return EmployeeOut(
        id=user.id,
        name=user.name,
        email=user.email,
        department=user.department,
        is_active=user.is_active,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
        questions_asked=asked,
        accessible_documents=access_service.count_readable(db, user),
    )


def list_employees(
    db: Session, *, search: str | None, department: str | None, active: bool | None, limit: int, offset: int
) -> tuple[list[EmployeeOut], int, list[str]]:
    where = [User.role == Role.EMPLOYEE.value]
    if search:
        like = f"%{search.strip().replace('%', '').replace('_', '')}%"
        where.append(or_(User.name.ilike(like), User.email.ilike(like)))
    if department:
        where.append(func.lower(User.department) == department.strip().lower())
    if active is not None:
        where.append(User.is_active.is_(active))
    total = db.scalar(select(func.count()).select_from(User).where(*where)) or 0
    users = db.scalars(select(User).where(*where).order_by(User.created_at.desc()).limit(limit).offset(offset)).all()
    usage = employee_usage(db, [u.id for u in users])
    departments = sorted(
        {d for d in db.scalars(select(User.department).where(User.role == Role.EMPLOYEE.value).distinct()).all() if d},
        key=str.lower,
    )
    return [employee_out(db, u, usage.get(u.id)) for u in users], total, departments


def get_employee(db: Session, employee_id: uuid.UUID) -> User | None:
    """Only EMPLOYEE accounts are reachable through the employee-management API: an admin id is "not found"."""
    return db.scalar(select(User).where(User.id == employee_id, User.role == Role.EMPLOYEE.value))
