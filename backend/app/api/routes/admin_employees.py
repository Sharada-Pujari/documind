"""Administrator: employee accounts. Only EMPLOYEE accounts are reachable here (an admin's id is "not found"),
and no request can set a role, so this API cannot be used to create or modify administrators."""

from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.database.postgres import get_db
from app.models.audit import AuditEvent
from app.models.document import Document
from app.models.user import Role, User
from app.schemas.admin import EmployeeCreate, EmployeeDetail, EmployeeListOut, EmployeeOut, EmployeePatch
from app.schemas.document import DocumentOut
from app.services import access_service, admin_service, audit_service, user_service
from app.utils.time import utcnow

router = APIRouter(prefix="/admin/employees", tags=["admin: employees"], dependencies=[Depends(require_admin)])

_NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found.")


def _employee_or_404(db: Session, employee_id: uuid.UUID) -> User:
    employee = admin_service.get_employee(db, employee_id)
    if employee is None:
        raise _NOT_FOUND
    return employee


@router.get("", response_model=EmployeeListOut)
def list_employees(
    q: str | None = Query(None, max_length=100, description="Search name or e-mail."),
    department: str | None = Query(None, max_length=60),
    active: bool | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> EmployeeListOut:
    items, total, departments = admin_service.list_employees(
        db, search=q, department=department, active=active, limit=limit, offset=offset
    )
    return EmployeeListOut(items=items, total=total, departments=departments)


@router.post("", response_model=EmployeeOut, status_code=status.HTTP_201_CREATED)
def create_employee(body: EmployeeCreate, admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> EmployeeOut:
    """Create an employee account. The administrator chooses a first password and tells the employee, who can change
    it under Profile. Passwords are stored only as Argon2id hashes."""
    try:
        employee = user_service.create_user(
            db, body.email, body.password, name=body.name, role=Role.EMPLOYEE, department=body.department
        )
    except user_service.EmailAlreadyRegistered:
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this e-mail already exists.") from None
    audit_service.record(
        db, audit_service.EMPLOYEE_CREATED, admin,
        target_type="user", target_id=employee.id, target_label=employee.email,
    )
    return admin_service.employee_out(db, employee)


@router.get("/{employee_id}", response_model=EmployeeDetail)
def get_employee(employee_id: uuid.UUID, db: Session = Depends(get_db)) -> EmployeeDetail:
    employee = _employee_or_404(db, employee_id)
    usage = admin_service.employee_usage(db, [employee.id]).get(employee.id)
    documents = db.scalars(access_service.readable_documents(employee).order_by(Document.filename)).all()
    week = utcnow() - timedelta(days=7)
    recent = db.scalar(
        select(func.count()).select_from(AuditEvent).where(
            AuditEvent.actor_id == employee.id,
            AuditEvent.action == audit_service.QUESTION,
            AuditEvent.created_at >= week,
        )
    ) or 0
    return EmployeeDetail(
        **admin_service.employee_out(db, employee, usage).model_dump(),
        documents=[DocumentOut.model_validate(d) for d in documents],
        recent_questions=recent,
    )


@router.patch("/{employee_id}", response_model=EmployeeOut)
def update_employee(
    employee_id: uuid.UUID,
    body: EmployeePatch,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> EmployeeOut:
    """Edit name or department, activate / deactivate, or set a new password. Deactivating (or resetting the
    password of) an account also signs it out everywhere immediately."""
    employee = _employee_or_404(db, employee_id)
    sent = body.model_fields_set
    changes: list[str] = []
    revoke = False
    if "name" in sent and body.name is not None and body.name != employee.name:
        employee.name = body.name
        changes.append("name")
    if "department" in sent and body.department != employee.department:
        employee.department = body.department  # None clears it
        changes.append("department")
    if "is_active" in sent and body.is_active is not None and body.is_active != employee.is_active:
        employee.is_active = body.is_active
        revoke = revoke or not body.is_active
        changes.append("activated" if body.is_active else "deactivated")
    if "new_password" in sent and body.new_password:
        user_service.set_password(db, employee, body.new_password)  # also bumps the token version
        changes.append("password")
    if revoke:
        employee.token_version = (employee.token_version or 0) + 1
    db.commit()
    db.refresh(employee)

    if "activated" in changes:
        action = audit_service.EMPLOYEE_ACTIVATED
    elif "deactivated" in changes:
        action = audit_service.EMPLOYEE_DEACTIVATED
    else:
        action = audit_service.EMPLOYEE_UPDATED
    if changes:
        audit_service.record(
            db, action, admin, target_type="user", target_id=employee.id, target_label=employee.email,
            detail={"changed": changes},
        )
    usage = admin_service.employee_usage(db, [employee.id]).get(employee.id)
    return admin_service.employee_out(db, employee, usage)
