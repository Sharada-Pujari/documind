"""Generate the sample documents in ``<repo>/sample_docs``.

Two versions of a fictional company's leave policy whose numbers differ on purpose. They are
used for manual testing now, and later for the comparison feature and the evaluation dataset
(the ground-truth answers in ``eval/`` are derived from the exact values below).

Run from ``backend/``:  python -m scripts.make_sample_docs
"""

from __future__ import annotations

from pathlib import Path

import pymupdf
from docx import Document
from docx.enum.text import WD_BREAK

OUT_DIR = Path(__file__).resolve().parents[2] / "sample_docs"

VALUES = {
    2023: {
        "annual": 18, "carry": 5, "carry_expiry": "31 March", "sick": 8, "cert_days": 3,
        "maternity": 12, "paternity": 5, "approval_days": 5, "effective": "1 January 2023",
    },
    2024: {
        "annual": 24, "carry": 10, "carry_expiry": "30 June", "sick": 12, "cert_days": 2,
        "maternity": 26, "paternity": 15, "approval_days": 3, "effective": "1 January 2024",
    },
}


def sections(year: int) -> list[tuple[str, str]]:
    v = VALUES[year]
    return [
        (
            "1. Purpose and Scope",
            f"This policy describes the leave entitlements of all full-time employees of Acme Corp. "
            f"It is effective from {v['effective']} and replaces all earlier leave guidelines.",
        ),
        (
            "2. Annual Leave",
            f"Every full-time employee is entitled to {v['annual']} days of paid annual leave per calendar year. "
            "Leave accrues monthly and may be taken in blocks of at least half a day. "
            "Employees who join part-way through the year receive a pro-rated entitlement.",
        ),
        (
            "3. Carry Forward",
            f"Employees may carry forward up to {v['carry']} unused annual leave days into the next year. "
            f"Carried-forward days must be used by {v['carry_expiry']} or they expire without payment.",
        ),
        (
            "4. Sick Leave",
            f"Employees receive {v['sick']} days of paid sick leave per year. "
            f"A medical certificate is required for any absence longer than {v['cert_days']} consecutive days. "
            "Unused sick leave does not carry forward.",
        ),
        (
            "5. Maternity and Paternity Leave",
            f"Eligible employees receive {v['maternity']} weeks of paid maternity leave. "
            f"Paternity leave is {v['paternity']} working days, to be taken within three months of the birth. "
            "Notice must be given to HR at least eight weeks before the expected start date.",
        ),
        (
            "6. Leave Approval",
            f"All leave requests are submitted through the HR portal. The line manager must approve or "
            f"decline a request within {v['approval_days']} working days. Leave may not be taken before approval.",
        ),
        (
            "7. Unpaid Leave",
            "Unpaid leave of up to 30 days may be granted at the discretion of the department head "
            "for exceptional personal circumstances. It requires written approval from HR.",
        ),
    ]


def write_txt(year: int) -> Path:
    body = "\n\n".join(f"{title}\n{text}" for title, text in sections(year))
    path = OUT_DIR / f"hr_leave_policy_{year}.txt"
    path.write_text(f"Acme Corp HR Leave Policy {year}\n\n{body}\n", encoding="utf-8")
    return path


def write_pdf(year: int, sections_per_page: int = 2) -> Path:
    doc = pymupdf.open()
    secs = sections(year)
    groups = [secs[i : i + sections_per_page] for i in range(0, len(secs), sections_per_page)]
    for number, group in enumerate(groups, start=1):
        page = doc.new_page()
        page.insert_text((72, 40), f"Acme Corp - HR Leave Policy {year}", fontsize=9)
        text = "\n\n".join(f"{title}\n\n{body}" for title, body in group)
        overflow = page.insert_textbox(pymupdf.Rect(72, 72, 523, 760), text, fontsize=11)
        assert overflow >= 0, "sample text does not fit on the page"
        page.insert_text((72, 810), f"Page {number} of {len(groups)}", fontsize=9)
    path = OUT_DIR / f"hr_leave_policy_{year}.pdf"
    doc.save(path)
    doc.close()
    return path


def write_docx(year: int) -> Path:
    document = Document()
    document.add_heading(f"Acme Corp HR Leave Policy {year}", level=0)
    for i, (title, body) in enumerate(sections(year)):
        document.add_heading(title, level=1)
        paragraph = document.add_paragraph(body)
        if i == 3:  # an explicit page break mid-document, to exercise page handling
            paragraph.add_run().add_break(WD_BREAK.PAGE)
    path = OUT_DIR / f"hr_leave_policy_{year}.docx"
    document.save(path)
    return path


def main() -> None:
    OUT_DIR.mkdir(exist_ok=True)
    written = [write_pdf(2023), write_pdf(2024), write_docx(2024), write_txt(2023)]
    for path in written:
        print(f"wrote {path.relative_to(OUT_DIR.parent)} ({path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
