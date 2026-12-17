from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.schemas.auth import _clean_name, clean_department
from app.schemas.document import DocumentOut

Visibility = Literal["company", "restricted"]


# --------------------------------------------------------------------------- activity and dashboard
class ActivityOut(BaseModel):
    id: uuid.UUID
    action: str
    message: str  # a readable sentence built on the server from stored facts
    actor_name: str | None
    actor_role: str | None
    target_label: str | None
    created_at: datetime


class DashboardOut(BaseModel):
    documents_total: int
    documents_ready: int
    documents_processing: int  # pending + processing
    documents_failed: int
    chunks_total: int
    employees_total: int
    employees_active: int
    questions_total: int
    questions_last_7_days: int
    recent_activity: list[ActivityOut]


# --------------------------------------------------------------------------- documents
class EmployeeBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    email: EmailStr
    department: str | None


class AdminDocumentOut(DocumentOut):
    visibility: Visibility
    uploaded_by_name: str | None = None
    granted_users: int = 0
    granted_departments: int = 0


class AdminDocumentListOut(BaseModel):
    items: list[AdminDocumentOut]
    total: int


class AdminDocumentDetail(AdminDocumentOut):
    times_cited: int  # how often an answer cited this document (from the activity log)
    users: list[EmployeeBrief]
    departments: list[str]


class AdminUploadResult(BaseModel):
    filename: str
    outcome: Literal["accepted", "duplicate", "rejected"]
    document: AdminDocumentOut | None = None
    error: str | None = None


class AdminUploadResponse(BaseModel):
    results: list[AdminUploadResult]


class PermissionsRequest(BaseModel):
    """The COMPLETE access list of one document. Sending it replaces the previous one (so it is idempotent)."""

    model_config = ConfigDict(extra="forbid")

    visibility: Visibility
    user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    departments: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("departments")
    @classmethod
    def _departments(cls, values: list[str]) -> list[str]:
        out: dict[str, str] = {}
        for value in values:
            cleaned = clean_department(value)
            if cleaned:
                out.setdefault(cleaned.lower(), cleaned)
        return list(out.values())


class PermissionsOut(BaseModel):
    document_id: uuid.UUID
    visibility: Visibility
    users: list[EmployeeBrief]
    departments: list[str]


# --------------------------------------------------------------------------- employees
class EmployeeOut(BaseModel):
    id: uuid.UUID
    name: str
    email: EmailStr
    department: str | None
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None
    questions_asked: int
    accessible_documents: int


class EmployeeListOut(BaseModel):
    items: list[EmployeeOut]
    total: int
    departments: list[str]  # every department in use: feeds the filters and the permission pickers


class EmployeeDetail(EmployeeOut):
    documents: list[DocumentOut]  # what this employee can read right now (ready documents)
    recent_questions: int  # in the last 7 days


class EmployeeCreate(BaseModel):
    """An administrator creating an employee. There is no ``role`` field: this endpoint only makes employees."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    department: str | None = Field(None, max_length=60)

    _name = field_validator("name")(_clean_name)
    _department = field_validator("department")(clean_department)


class EmployeePatch(BaseModel):
    """Only these fields can change. ``role`` is not among them, and unknown fields are rejected."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=120)
    # Send null (or "") to clear the department.
    department: str | None = Field(None, max_length=60)
    is_active: bool | None = None
    new_password: str | None = Field(None, min_length=8, max_length=128)

    @field_validator("name")
    @classmethod
    def _n(cls, value: str | None) -> str | None:
        return None if value is None else _clean_name(value)

    @field_validator("department")
    @classmethod
    def _d(cls, value: str | None) -> str | None:
        return clean_department(value)

    @model_validator(mode="after")
    def _something_to_change(self) -> "EmployeePatch":
        if not self.model_fields_set:
            raise ValueError("Nothing to update.")
        return self


# --------------------------------------------------------------------------- analytics
class DayCount(BaseModel):
    day: date
    questions: int


class DocumentUsageOut(BaseModel):
    document_id: uuid.UUID
    filename: str
    citations: int


class ActiveEmployeeOut(BaseModel):
    id: uuid.UUID
    name: str
    email: EmailStr
    questions: int
    last_active: datetime | None


class ProcessingStatsOut(BaseModel):
    ready: int
    failed: int
    in_progress: int
    total_size_bytes: int
    total_pages: int
    avg_chunks_per_document: float | None


class AnalyticsOut(BaseModel):
    days: int
    questions_total: int
    answered: int  # questions the system answered from the documents
    unanswered: int  # questions refused for lack of evidence
    questions_per_day: list[DayCount]
    most_used_documents: list[DocumentUsageOut]
    least_used_documents: list[DocumentUsageOut]
    most_active_employees: list[ActiveEmployeeOut]
    processing: ProcessingStatsOut
    recent_activity: list[ActivityOut]
    events_considered: int
    truncated: bool  # True if there were more question events in the window than were analysed
