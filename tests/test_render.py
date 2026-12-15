"""Tests for the report render pipeline."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtPdf import QPdfDocument
from sqlalchemy import select

from app.core.database import session_scope
from app.core.reports.render import RenderError, render_report
from app.core.reports.templates import BUILT_IN_TEMPLATES
from app.core.reports.trial_balance import collect_trial_balance
from app.core.schema import Account, Entry, Transaction

PAYLOAD = {
    "report": "trial_balance",
    "company": {"name": 'Acme, "Co"', "fiscal_year_end": "2025-12-31"},
    "as_of": "2026-03-31",
    "lines": [
        {
            "name": "Cash",
            "depth": 0,
            "side": "DEBIT",
            "debit": "500.00",
            "credit": None,
        },
        {
            "name": "Sales Revenue",
            "depth": 0,
            "side": "CREDIT",
            "debit": None,
            "credit": "500.00",
        },
    ],
    "totals": {"debits": "500.00", "credits": "500.00", "balanced": True},
}

TEMPLATE = """#set page(margin: 2cm)
= #data.company.name
Trial Balance as of #data.as_of

#for line in data.lines [
- #line.name: #line.debit #line.credit
]
Totals: #data.totals.debits / #data.totals.credits (balanced: #data.totals.balanced)
"""


def test_render_report_produces_pdf():
    pdf = render_report(TEMPLATE, PAYLOAD)
    assert isinstance(pdf, bytes)
    assert pdf.startswith(b"%PDF-")


def test_render_report_handles_scalar_types():
    payload = {
        "nothing": None,
        "yes": True,
        "no": False,
        "count": 42,
        "ratio": 1.5,
        "quote": 'say "hi"',
        "backslash": "a\\b",
        "newline": "a\nb",
    }
    pdf = render_report(
        "#data.nothing #data.yes #data.count #data.quote", payload
    )
    assert pdf.startswith(b"%PDF-")


def test_render_report_empty_and_single_lists():
    payload = {"empty": [], "single": [1], "many": [1, 2, 3]}
    pdf = render_report(
        "#data.empty.len() #data.single.len() #data.many.len()", payload
    )
    assert pdf.startswith(b"%PDF-")


def test_render_report_invalid_template_raises():
    with pytest.raises(RenderError):
        render_report("#let x = (", PAYLOAD)


def test_render_report_unserializable_value_raises():
    with pytest.raises(TypeError):
        render_report("#data", {"bad": object()})


def _pdf_text(pdf: bytes) -> str:
    """Extract the text of every page from *pdf*."""
    buffer = QBuffer()
    buffer.setData(QByteArray(pdf))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    document = QPdfDocument()
    document.load(buffer)
    return "\n".join(
        document.getAllText(page).text()
        for page in range(document.pageCount())
    )


def test_built_in_trial_balance_template_renders(initialized_db, qtbot):
    """The factory trial balance template compiles with collected data."""
    with session_scope() as session:
        txn = Transaction(date=date(2026, 1, 15))
        session.add(txn)
        for name, amount in (
            ("Cash", Decimal("500.00")),
            ("Sales Revenue", Decimal("500.00")),
        ):
            account = session.scalars(
                select(Account).where(Account.name == name)
            ).one()
            session.add(Entry(amount=amount, account=account, transaction=txn))

    with session_scope() as session:
        data = collect_trial_balance(session, date(2026, 3, 31))

    pdf = render_report(BUILT_IN_TEMPLATES[0].source, data)
    assert pdf.startswith(b"%PDF-")
    text = _pdf_text(pdf)
    assert "Trial Balance" in text
    assert "Cash" in text
    assert "500.00" in text
    # Table cells must render as cells, not as literal brackets and commas.
    assert "[" not in text
    assert "]" not in text
