"""Builders for real test documents (PDF, DOCX) so extraction is tested on genuine files."""

from __future__ import annotations

import io
from pathlib import Path

import pymupdf
from docx import Document
from docx.enum.text import WD_BREAK


def make_pdf(
    pages: list[str],
    header: str | None = None,
    footer: bool = False,
    password: str | None = None,
    path: Path | None = None,
) -> bytes:
    doc = pymupdf.open()
    for number, text in enumerate(pages, start=1):
        page = doc.new_page()
        if header:
            page.insert_text((72, 40), header, fontsize=9)
        if text:
            overflow = page.insert_textbox(pymupdf.Rect(72, 72, 523, 760), text, fontsize=11)
            assert overflow >= 0, "test page text does not fit on the page"
        if footer:
            page.insert_text((72, 810), f"Page {number} of {len(pages)}", fontsize=9)
    kwargs = {}
    if password:
        kwargs = {"encryption": pymupdf.PDF_ENCRYPT_AES_256, "user_pw": password, "owner_pw": password + "x"}
    data = doc.tobytes(**kwargs)
    doc.close()
    if path is not None:
        path.write_bytes(data)
    return data


def make_docx(
    paragraphs: list[str],
    table: list[list[str]] | None = None,
    page_break_after: set[int] | None = None,
) -> bytes:
    document = Document()
    for i, text in enumerate(paragraphs):
        paragraph = document.add_paragraph(text)
        if page_break_after and i in page_break_after:
            paragraph.add_run().add_break(WD_BREAK.PAGE)
    if table:
        grid = document.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, value in enumerate(row):
                grid.cell(r, c).text = value
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


LEAVE_POLICY_TEXT = (
    "1. Annual Leave\n\n"
    "Employees receive 24 days of paid annual leave per calendar year. Leave accrues monthly "
    "and must be approved by the line manager in advance.\n\n"
    "2. Sick Leave\n\n"
    "Employees receive 12 days of paid sick leave per year. A medical certificate is required "
    "for absences longer than three consecutive days.\n\n"
    "3. Maternity Leave\n\n"
    "Eligible employees receive 26 weeks of paid maternity leave. Notice must be given at least "
    "eight weeks before the expected start date."
)


def upload_text(client, headers, name: str, text: str, visibility: str = "restricted") -> str:
    """Upload a TXT document as an ADMINISTRATOR through the real API and return its id (processing runs inline in
    tests). Documents are admin-only until shared, unless ``visibility="company"``."""
    res = client.post(
        "/api/admin/documents/upload",
        headers=headers,
        data={"visibility": visibility},
        files=[("files", (name, io.BytesIO(text.encode()), "text/plain"))],
    )
    assert res.status_code == 202, res.text
    result = res.json()["results"][0]
    assert result["outcome"] == "accepted", result
    status = client.get(f"/api/admin/documents/{result['document']['id']}/status", headers=headers).json()["status"]
    assert status == "ready", status
    return result["document"]["id"]


EXPENSE_POLICY_TEXT = (
    "1. Travel Expenses\n\n"
    "Employees may claim train and flight tickets. Hotel stays are reimbursed up to 150 euros per night "
    "when booked through the company portal.\n\n"
    "2. Equipment\n\n"
    "A laptop replacement is allowed every four years. Quote reference EXP-4417 on the purchase request "
    "so finance can match the invoice."
)


def user_id(client, headers) -> str:
    """The id of the signed-in user."""
    return client.get("/api/auth/me", headers=headers).json()["id"]


def grant(client, admin_headers, document_id: str, *, users=(), departments=(), visibility: str = "restricted"):
    """Set who may read a document (administrator action). ``users`` are user ids."""
    res = client.post(
        f"/api/admin/documents/{document_id}/permissions",
        headers=admin_headers,
        json={"visibility": visibility, "user_ids": list(users), "departments": list(departments)},
    )
    assert res.status_code == 200, res.text
    return res.json()
