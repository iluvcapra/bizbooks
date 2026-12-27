"""Capture UI screenshots for BizBooks documentation.

The script builds a temporary demo ``.books`` document, opens it in the real
``MainWindow``, and grabs each view and dialog to PNG files under
``docs/screenshots/``. It runs headless on Qt's offscreen platform by default;
set ``QT_QPA_PLATFORM`` to another platform (e.g. ``cocoa``) to capture with
the native window style.

Usage::

    uv run python scripts/screenshots.py
    uv run python scripts/screenshots.py --only ledger reports
    uv run python scripts/screenshots.py --list
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

# Qt reads these before QApplication is constructed, so set them before any
# PySide6 import. The offscreen platform keeps the script headless; a 2x
# scale factor gives crisp images on the offscreen platform (the native
# platform already reports the display's own scale factor).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
    os.environ.setdefault("QT_SCALE_FACTOR", "2")

# Keep the app's INI config out of the user's real config directory.
_CONFIG_DIR = tempfile.mkdtemp(prefix="bizbooks-screenshots-config-")
os.environ["XDG_CONFIG_HOME"] = _CONFIG_DIR

from PySide6.QtCore import QDate, QLocale, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFontDatabase,
    QImage,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtPdf import QPdfDocument
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QTableWidget,
)

from app.core.database import default_database, initialize, session_scope
from app.core.fetch import (
    fetch_account_rows,
    fetch_entries,
    fetch_imported_rows,
    fetch_receipts,
    fetch_reconciliation_view,
    fetch_report_templates,
)
from app.core.ingest.qfx import import_qfx
from app.core.ingest.receipts import import_receipts
from app.core.modify.accounts import (
    AccountData,
    create_account,
    set_account_bank_ids,
)
from app.core.modify.contacts import ContactData, create_contact
from app.core.modify.import_rules import (
    ImportRuleData,
    create_import_rule,
    preview_import_rules,
)
from app.core.modify.matching import (
    approve_tentative_match,
    balance_import,
    exclude_import,
)
from app.core.modify.receipts import (
    ReceiptDetails,
    match_receipt,
    save_receipt_details,
)
from app.core.modify.reconciliation import (
    finish_reconciliation,
    start_reconciliation,
    update_reconciliation,
)
from app.core.modify.transactions import (
    SplitLeg,
    create_transaction,
    set_entry_status,
)
from app.core.sample_data import SAMPLE_ACCOUNTS
from app.core.schema import Account
from app.core.settings import set_setting
from app.core.types import AccountSide, ContactKind, EntryStatus
from app.gui.sections.chart_of_accounts import ChartOfAccountsItem
from app.gui.sections.contacts import ContactsItem
from app.gui.sections.import_review import ImportReviewItem
from app.gui.sections.ledger import LedgerItem
from app.gui.sections.receipts import ReceiptsItem
from app.gui.sections.reconciliation import ReconciliationItem
from app.gui.sections.reports import ReportsItem
from app.gui.sections.statements import StatementsSourceItem
from app.gui.views.ledger_table import LedgerTable
from app.gui.windows.account_dialog import AccountDialog
from app.gui.windows.apply_rules_dialog import ApplyRulesDialog
from app.gui.windows.company_dialog import CompanyDialog
from app.gui.windows.contact_dialog import ContactDialog
from app.gui.windows.import_dialog import ImportDialog
from app.gui.windows.import_rules_dialog import ImportRulesDialog
from app.gui.windows.main_window import MainWindow
from app.gui.windows.match_dialog import MatchDialog
from app.gui.windows.receipt_dialog import ReceiptDialog
from app.gui.windows.report_template_dialog import ReportTemplateDialog
from app.gui.windows.startup import StartupDialog
from app.gui.windows.transaction_window import SplitDialog
from app.i18n import install_translators
from app.reports.profile import CompanyProfile, set_company_profile

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = REPO_ROOT / "docs" / "screenshots"

COMPANY_NAME = "Cedar & Co. Studio"
FISCAL_YEAR_END = date(2026, 12, 31)


class QfxLine(NamedTuple):
    fitid: str
    date: date
    amount: str
    name: str
    memo: str | None = None
    reference: str | None = None


QFX_LINES: list[QfxLine] = [
    QfxLine(
        "DEMO-001",
        date(2026, 1, 15),
        "-1200.00",
        "Oakwood Property Management",
        "January rent",
        "1042",
    ),
    QfxLine(
        "DEMO-002",
        date(2026, 2, 15),
        "-1200.00",
        "Oakwood Property Management",
        "February rent",
        "1077",
    ),
    QfxLine(
        "DEMO-003",
        date(2026, 2, 20),
        "-2500.00",
        "Payroll",
        "February payroll",
    ),
    QfxLine(
        "DEMO-004",
        date(2026, 2, 25),
        "-128.50",
        "City Electric",
        "February utilities",
    ),
    QfxLine(
        "DEMO-005",
        date(2026, 3, 15),
        "-1200.00",
        "Oakwood Property Management",
        "March rent",
    ),
    QfxLine(
        "DEMO-006",
        date(2026, 3, 25),
        "-2500.00",
        "Payroll",
        "March payroll",
    ),
    QfxLine(
        "DEMO-007",
        date(2026, 3, 31),
        "-18.50",
        "Rideshare",
        "Airport transfer",
    ),
    QfxLine(
        "DEMO-008",
        date(2026, 3, 31),
        "-12.99",
        "Cloud storage",
        "Monthly subscription",
    ),
    QfxLine(
        "DEMO-009",
        date(2026, 3, 31),
        "-45.00",
        "Team lunch",
        "Client meeting",
    ),
    QfxLine(
        "DEMO-010",
        date(2026, 3, 31),
        "35.00",
        "Vendor refund",
        "Refund from vendor",
    ),
    QfxLine(
        "DEMO-011",
        date(2026, 3, 31),
        "-27.50",
        "Bank service charge",
        "Monthly account fee",
    ),
]


@dataclass
class DemoState:
    book_path: Path
    qfx_path: Path
    accounts: dict[str, int]
    transactions: dict[str, int]
    receipts: dict[str, int]
    imports: dict[str, int]
    rules: list[int]
    templates: dict[str, int]
    contacts: dict[str, int]
    company_name: str = COMPANY_NAME
    fiscal_year_end: date = FISCAL_YEAR_END


@dataclass(frozen=True)
class Screenshot:
    name: str
    description: str
    capture: Callable[[], None]


def _account_ids() -> dict[str, int]:
    return {row.name: row.id for row in fetch_account_rows()}


def _cash_entry_id(
    transactions: dict[str, int],
    label: str,
    cash_id: int,
) -> int:
    txn_id = transactions[label]
    for row in fetch_entries(cash_id):
        if row.transaction_id == txn_id:
            return row.entry_id
    raise LookupError(f"no Cash entry for transaction {label!r}")


def _draw_receipt(
    path: Path,
    vendor: str,
    address: str,
    date_text: str,
    items: list[tuple[str, str]],
    total: str,
) -> None:
    width, height = 900, 1200
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor("#ffffff"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    pen = QPen(QColor("#222222"))
    pen.setWidth(3)
    painter.setPen(pen)
    painter.drawRect(40, 40, width - 80, height - 80)

    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    font.setPointSize(22)
    font.setBold(True)
    painter.setFont(font)
    y = 100
    painter.drawText(
        QRectF(80, y, width - 160, 60),
        Qt.AlignmentFlag.AlignHCenter,
        vendor,
    )
    y += 80
    font.setPointSize(14)
    font.setBold(False)
    painter.setFont(font)
    for line in address.splitlines():
        painter.drawText(
            QRectF(80, y, width - 160, 40),
            Qt.AlignmentFlag.AlignHCenter,
            line,
        )
        y += 40
    y += 10
    painter.drawText(
        QRectF(80, y, width - 160, 40),
        Qt.AlignmentFlag.AlignHCenter,
        date_text,
    )
    y += 60
    painter.drawLine(80, y, width - 80, y)
    y += 40
    for label, amount in items:
        painter.drawText(
            QRectF(80, y, width - 300, 40),
            Qt.AlignmentFlag.AlignLeft,
            label,
        )
        painter.drawText(
            QRectF(width - 300, y, 220, 40),
            Qt.AlignmentFlag.AlignRight,
            amount,
        )
        y += 50
    y += 20
    painter.drawLine(80, y, width - 80, y)
    y += 40
    font.setPointSize(20)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(
        QRectF(80, y, width - 300, 50),
        Qt.AlignmentFlag.AlignLeft,
        "TOTAL",
    )
    painter.drawText(
        QRectF(width - 300, y, 220, 50),
        Qt.AlignmentFlag.AlignRight,
        total,
    )
    y += 100
    font.setPointSize(14)
    font.setBold(False)
    painter.setFont(font)
    painter.drawText(
        QRectF(80, y, width - 160, 40),
        Qt.AlignmentFlag.AlignHCenter,
        "Thank you for your business!",
    )
    painter.end()
    image.save(str(path))


def _write_demo_qfx(path: Path, lines: list[QfxLine]) -> None:
    header = """OFXHEADER:100
DATA:OFXSGML
VERSION:102
SECURITY:NONE
ENCODING:USASCII
CHARSET:1252
COMPRESSION:NONE
OLDFILEUID:NONE
NEWFILEUID:NONE

<OFX>
<SIGNONMSGSRSV1>
<SONRS>
<STATUS><CODE>0</CODE><SEVERITY>INFO</SEVERITY></STATUS>
<DTSERVER>20260401000000[0:GMT]</DTSERVER>
<LANGUAGE>ENG</LANGUAGE>
<FI>
<ORG>Example Bank</ORG>
<FID>3000</FID>
</FI>
<INTU.BID>3000</INTU.BID>
</SONRS>
</SIGNONMSGSRSV1>
<BANKMSGSRSV1>
<STMTTRNRS>
<TRNUID>0</TRNUID>
<STATUS><CODE>0</CODE><SEVERITY>INFO</SEVERITY></STATUS>
<STMTRS>
<CURDEF>USD</CURDEF>
<BANKACCTFROM>
<BANKID>021000021</BANKID>
<ACCTID>******7890</ACCTID>
<ACCTTYPE>CHECKING</ACCTTYPE>
</BANKACCTFROM>
<BANKTRANLIST>
<DTSTART>20260101000000[0:GMT]</DTSTART>
<DTEND>20260331000000[0:GMT]</DTEND>
"""
    body: list[str] = []
    for line in lines:
        txn_type = "DEBIT" if line.amount.startswith("-") else "CREDIT"
        parts = [
            "<STMTTRN>",
            f"<TRNTYPE>{txn_type}</TRNTYPE>",
            f"<DTPOSTED>{line.date.strftime('%Y%m%d')}000000[0:GMT]</DTPOSTED>",
            f"<TRNAMT>{line.amount}</TRNAMT>",
            f"<FITID>{line.fitid}</FITID>",
        ]
        if line.reference:
            parts.append(f"<CHECKNUM>{line.reference}</CHECKNUM>")
        if line.name:
            parts.append(f"<NAME>{line.name}</NAME>")
        if line.memo:
            parts.append(f"<MEMO>{line.memo}</MEMO>")
        parts.append("</STMTTRN>")
        body.append("\n".join(parts))
    footer = """</BANKTRANLIST>
</STMTRS>
</STMTTRNRS>
</BANKMSGSRSV1>
</OFX>
"""
    path.write_text(header + "\n".join(body) + "\n" + footer, encoding="utf-8")


def _create_demo_transactions(accounts: dict[str, int]) -> dict[str, int]:
    transactions: dict[str, int] = {}

    def leg(
        account: str,
        amount: str,
        name: str | None = None,
        memo: str | None = None,
        reference: str | None = None,
    ) -> SplitLeg:
        return SplitLeg(
            account_id=accounts[account],
            amount=Decimal(amount),
            name=name,
            memo=memo,
            reference=reference,
        )

    def add(label: str, txn_date: date, legs: list[SplitLeg]) -> None:
        transactions[label] = create_transaction(txn_date, legs)

    add(
        "owner_investment",
        date(2026, 1, 2),
        [
            leg("Cash", "5000.00", "Owner investment", reference="WIRE-2601"),
            leg(
                "Contributed Capital",
                "-5000.00",
                "Owner investment",
                reference="WIRE-2601",
            ),
        ],
    )
    add(
        "jan_rent",
        date(2026, 1, 15),
        [
            leg(
                "Rent Expense",
                "1200.00",
                "January rent",
                memo="January rent, paid by check",
                reference="CHK-1042",
            ),
            leg(
                "Cash",
                "-1200.00",
                "Oakwood Property Management",
                memo="January rent",
                reference="CHK-1042",
            ),
        ],
    )
    add(
        "invoice_101",
        date(2026, 1, 20),
        [
            leg(
                "Accounts Receivable",
                "4200.00",
                "Consulting invoice #101",
                reference="INV-101",
            ),
            leg(
                "Service Revenue",
                "-4200.00",
                "Consulting invoice #101",
                reference="INV-101",
            ),
        ],
    )
    add(
        "payment_101",
        date(2026, 1, 28),
        [
            leg(
                "Cash",
                "4200.00",
                "Acme Consulting",
                memo="Invoice #101 payment",
                reference="DEP-7788",
            ),
            leg(
                "Accounts Receivable",
                "-4200.00",
                "Acme Consulting",
                memo="Invoice #101 payment",
                reference="DEP-7788",
            ),
        ],
    )
    add(
        "software_sub",
        date(2026, 2, 5),
        [
            leg(
                "Software Subscriptions",
                "59.00",
                "Design tools subscription",
                memo="Monthly plan",
            ),
            leg(
                "Cash",
                "-59.00",
                "Design tools subscription",
                memo="Monthly plan",
            ),
        ],
    )
    add(
        "invoice_102",
        date(2026, 2, 10),
        [
            leg(
                "Accounts Receivable",
                "1800.25",
                "Consulting invoice #102",
                memo="Half-day workshop",
                reference="INV-102",
            ),
            leg(
                "Service Revenue",
                "-1800.25",
                "Consulting invoice #102",
                memo="Half-day workshop",
                reference="INV-102",
            ),
        ],
    )
    add(
        "office_supplies_feb",
        date(2026, 2, 14),
        [
            leg(
                "Office Expense",
                "89.99",
                "Paper & Toner Supply",
                memo="Office supplies",
            ),
            leg(
                "Cash",
                "-89.99",
                "Paper & Toner Supply",
                memo="Office supplies",
            ),
        ],
    )
    add(
        "feb_rent",
        date(2026, 2, 15),
        [
            leg(
                "Rent Expense",
                "1200.00",
                "February rent",
                reference="CHK-1077",
            ),
            leg(
                "Cash",
                "-1200.00",
                "Oakwood Property Management",
                memo="February rent",
                reference="CHK-1077",
            ),
        ],
    )
    add(
        "payment_102",
        date(2026, 2, 20),
        [
            leg(
                "Cash",
                "1800.25",
                "Acme Consulting",
                memo="Invoice #102 payment",
                reference="DEP-7801",
            ),
            leg(
                "Accounts Receivable",
                "-1800.25",
                "Acme Consulting",
                memo="Invoice #102 payment",
                reference="DEP-7801",
            ),
        ],
    )
    add(
        "feb_payroll",
        date(2026, 2, 20),
        [
            leg(
                "Salaries Expense",
                "2500.00",
                "February payroll",
                memo="Staff salaries",
            ),
            leg("Cash", "-2500.00", "Payroll", memo="February payroll"),
        ],
    )
    add(
        "feb_utilities",
        date(2026, 2, 25),
        [
            leg(
                "Utilities Expense",
                "128.50",
                "City Electric",
                memo="February utilities",
            ),
            leg(
                "Cash",
                "-128.50",
                "City Electric",
                memo="February utilities",
            ),
        ],
    )
    add(
        "retainer",
        date(2026, 3, 5),
        [
            leg("Accounts Receivable", "950.00", "Retainer", reference="RET-0305"),
            leg("Service Revenue", "-950.00", "Retainer", reference="RET-0305"),
        ],
    )
    add(
        "invoice_103",
        date(2026, 3, 10),
        [
            leg(
                "Accounts Receivable",
                "3200.00",
                "Consulting invoice #103",
                memo="Brand refresh",
                reference="INV-103",
            ),
            leg(
                "Service Revenue",
                "-3200.00",
                "Consulting invoice #103",
                memo="Brand refresh",
                reference="INV-103",
            ),
        ],
    )
    add(
        "team_lunch",
        date(2026, 3, 12),
        [
            leg(
                "Meals & Entertainment",
                "45.00",
                "Greenline Coffee",
                memo="Client meeting",
            ),
            leg(
                "Cash",
                "-45.00",
                "Greenline Coffee",
                memo="Client meeting",
            ),
        ],
    )
    add(
        "mar_rent",
        date(2026, 3, 15),
        [
            leg(
                "Rent Expense",
                "1200.00",
                "March rent",
                memo="Increased by lease amendment",
            ),
            leg(
                "Cash",
                "-1200.00",
                "Oakwood Property Management",
                memo="March rent",
            ),
        ],
    )
    add(
        "payment_retainer",
        date(2026, 3, 15),
        [
            leg(
                "Cash",
                "950.00",
                "Harborview Design",
                memo="Retainer payment",
                reference="DEP-7815",
            ),
            leg(
                "Accounts Receivable",
                "-950.00",
                "Harborview Design",
                memo="Retainer payment",
                reference="DEP-7815",
            ),
        ],
    )
    add(
        "equipment",
        date(2026, 3, 18),
        [
            leg(
                "Equipment",
                "1800.00",
                "Tech Depot",
                memo="Equipment purchase",
            ),
            leg(
                "Cash",
                "-1800.00",
                "Tech Depot",
                memo="Equipment purchase",
            ),
        ],
    )
    add(
        "invoice_104",
        date(2026, 3, 20),
        [
            leg(
                "Accounts Receivable",
                "2400.00",
                "Consulting invoice #104",
                memo="Website audit",
                reference="INV-104",
            ),
            leg(
                "Service Revenue",
                "-2400.00",
                "Consulting invoice #104",
                memo="Website audit",
                reference="INV-104",
            ),
        ],
    )
    add(
        "owner_drawing",
        date(2026, 3, 20),
        [
            leg("Owner's Drawings", "500.00", "Owner draw"),
            leg("Cash", "-500.00", "Owner draw"),
        ],
    )
    add(
        "sales_return",
        date(2026, 3, 22),
        [
            leg(
                "Sales Returns",
                "150.00",
                "Client refund",
                memo="Refund for overbilling",
            ),
            leg(
                "Cash",
                "-150.00",
                "Client refund",
                memo="Refund for overbilling",
            ),
        ],
    )
    add(
        "mar_payroll",
        date(2026, 3, 25),
        [
            leg(
                "Salaries Expense",
                "2500.00",
                "March payroll",
                memo="Staff salaries",
            ),
            leg("Cash", "-2500.00", "Payroll", memo="March payroll"),
        ],
    )
    add(
        "payment_103",
        date(2026, 3, 25),
        [
            leg(
                "Cash",
                "3200.00",
                "Brightside Marketing",
                memo="Invoice #103 payment",
                reference="DEP-7825",
            ),
            leg(
                "Accounts Receivable",
                "-3200.00",
                "Brightside Marketing",
                memo="Invoice #103 payment",
                reference="DEP-7825",
            ),
        ],
    )
    add(
        "mar_utilities",
        date(2026, 3, 28),
        [
            leg(
                "Utilities Expense",
                "95.20",
                "City Electric",
                memo="March utilities",
            ),
            leg(
                "Cash",
                "-95.20",
                "City Electric",
                memo="March utilities",
            ),
        ],
    )
    add(
        "office_supplies_mar",
        date(2026, 3, 30),
        [
            leg(
                "Office Expense",
                "64.30",
                "Paper & Toner Supply",
                memo="Office supplies",
            ),
            leg(
                "Cash",
                "-64.30",
                "Paper & Toner Supply",
                memo="Office supplies",
            ),
        ],
    )
    add(
        "payment_104",
        date(2026, 3, 30),
        [
            leg(
                "Cash",
                "2400.00",
                "Harborview Design",
                memo="Invoice #104 payment",
                reference="DEP-7830",
            ),
            leg(
                "Accounts Receivable",
                "-2400.00",
                "Harborview Design",
                memo="Invoice #104 payment",
                reference="DEP-7830",
            ),
        ],
    )
    add(
        "bank_fee",
        date(2026, 3, 31),
        [
            leg(
                "Cash",
                "-25.00",
                "Bank service charge",
                memo="Monthly account fee",
            ),
        ],
    )
    return transactions


def _seed_jan_reconciliation(
    accounts: dict[str, int],
    transactions: dict[str, int],
) -> None:
    cash_id = accounts["Cash"]
    for label in ("owner_investment", "jan_rent", "payment_101"):
        set_entry_status(
            _cash_entry_id(transactions, label, cash_id),
            EntryStatus.CLEARED,
        )
    reconciliation_id = start_reconciliation(
        cash_id, date(2026, 1, 31), Decimal("8000.00")
    )
    finish_reconciliation(reconciliation_id)


def _mark_cleared_entries(
    accounts: dict[str, int],
    transactions: dict[str, int],
) -> None:
    cash_id = accounts["Cash"]
    for label in (
        "software_sub",
        "office_supplies_feb",
        "feb_rent",
        "payment_102",
        "feb_payroll",
        "feb_utilities",
        "team_lunch",
        "mar_rent",
        "payment_retainer",
        "equipment",
        "owner_drawing",
        "sales_return",
        "mar_payroll",
        "payment_103",
        "mar_utilities",
        "office_supplies_mar",
    ):
        set_entry_status(
            _cash_entry_id(transactions, label, cash_id),
            EntryStatus.CLEARED,
        )


def _seed_imports(
    accounts: dict[str, int],
    workdir: Path,
) -> tuple[Path, dict[str, int]]:
    qfx_path = workdir / "demo-bank-statement.qfx"
    _write_demo_qfx(qfx_path, QFX_LINES)
    cash_id = accounts["Cash"]
    set_account_bank_ids(cash_id, "021000021", "******7890")
    with session_scope() as session:
        cash = session.get(Account, cash_id)
    if cash is None:
        raise LookupError("Cash account was not found")
    db = default_database()
    if db is None:
        raise RuntimeError("demo database is not initialized")
    import_qfx(qfx_path, cash, db)
    rows = fetch_imported_rows()
    imports = {row.fitid: row.id for row in rows if row.fitid is not None}
    approve_tentative_match(imports["DEMO-002"])
    balance_import(imports["DEMO-007"], accounts["Travel"])
    exclude_import(imports["DEMO-008"])
    return qfx_path, imports


def _seed_march_reconciliation(accounts: dict[str, int]) -> None:
    cash_id = accounts["Cash"]
    reconciliation_id = start_reconciliation(
        cash_id, date(2026, 3, 31), Decimal(0)
    )
    view = fetch_reconciliation_view(
        cash_id, reconciliation_id=reconciliation_id
    )
    update_reconciliation(
        reconciliation_id, date(2026, 3, 31), view.cleared_balance
    )


def _seed_receipts(
    accounts: dict[str, int],
    transactions: dict[str, int],
    workdir: Path,
) -> dict[str, int]:
    receipts_dir = workdir / "receipts"
    receipts_dir.mkdir(parents=True, exist_ok=True)
    specs = [
        (
            "paper_toner",
            "receipt-paper-toner.png",
            "Paper & Toner Supply",
            "1420 NW Everett St\nPortland, OR 97209",
            "2026-02-14",
            [("Copy paper (case)", "42.99"), ("Toner cartridge", "47.00")],
            "89.99",
        ),
        (
            "city_electric",
            "receipt-city-electric.png",
            "City Electric",
            "500 Market St\nSpringfield, IL 62701",
            "2026-02-25",
            [("Electric service - February", "128.50")],
            "128.50",
        ),
        (
            "team_lunch",
            "receipt-team-lunch.png",
            "Greenline Coffee",
            "88 Oak Ave\nPortland, OR 97205",
            "2026-03-12",
            [("Team lunch - 4 guests", "45.00")],
            "45.00",
        ),
        (
            "cloud_storage",
            "receipt-cloud-storage.png",
            "Cloud Storage Inc.",
            "Online",
            "2026-03-31",
            [("Monthly subscription", "12.99")],
            "12.99",
        ),
    ]
    paths: list[Path] = []
    for _key, filename, vendor, address, date_text, items, total in specs:
        path = receipts_dir / filename
        _draw_receipt(path, vendor, address, date_text, items, total)
        paths.append(path)
    db = default_database()
    if db is None:
        raise RuntimeError("demo database is not initialized")
    import_receipts(paths, db)
    by_file = {row.file_name: row.id for row in fetch_receipts()}
    receipt_ids = {key: by_file[filename] for key, filename, *_ in specs}
    cash_id = accounts["Cash"]
    save_receipt_details(
        receipt_ids["city_electric"],
        ReceiptDetails(
            date=date(2026, 2, 25),
            account_id=cash_id,
            amount=Decimal("-128.50"),
            name="City Electric",
            memo="February utilities",
        ),
    )
    save_receipt_details(
        receipt_ids["team_lunch"],
        ReceiptDetails(
            date=date(2026, 3, 12),
            account_id=cash_id,
            amount=Decimal("-45.00"),
            name="Greenline Coffee",
            memo="Client meeting",
        ),
    )
    save_receipt_details(
        receipt_ids["cloud_storage"],
        ReceiptDetails(
            date=date(2026, 3, 31),
            account_id=cash_id,
            amount=Decimal("-12.99"),
            name="Cloud Storage Inc.",
            memo="Monthly subscription",
        ),
    )
    entry_id = _cash_entry_id(transactions, "office_supplies_feb", cash_id)
    match_receipt(
        receipt_ids["paper_toner"],
        entry_id,
        ReceiptDetails(
            date=date(2026, 2, 14),
            account_id=cash_id,
            amount=Decimal("-89.99"),
            name="Paper & Toner Supply",
            memo="Office supplies",
        ),
    )
    return receipt_ids


def _seed_contacts() -> dict[str, int]:
    contacts = [
        ContactData(
            name="Acme Consulting",
            kind=ContactKind.CLIENT,
            email="billing@acmeconsulting.example",
            website="https://acmeconsulting.example",
            main_phone="+1-555-0100",
            mobile_phone="+1-555-0101",
            address_line_1="12 Main St",
            address_line_2="Suite 300",
            city="Springfield",
            region="IL",
            postal_code="62701",
            country="USA",
            notes="Net-30 terms",
        ),
        ContactData(
            name="Brightside Marketing",
            kind=ContactKind.CLIENT,
            email="hello@brightside.example",
            website="https://brightside.example",
            main_phone="+1-555-0102",
            mobile_phone="+1-555-0103",
            address_line_1="400 Congress Ave",
            city="Austin",
            region="TX",
            postal_code="78701",
            country="USA",
            notes="Quarterly retainer",
        ),
        ContactData(
            name="Harborview Design",
            kind=ContactKind.CLIENT,
            email="studio@harborview.example",
            website="https://harborview.example",
            main_phone="+1-555-0104",
            mobile_phone="+1-555-0105",
            address_line_1="88 Pier Way",
            city="Seattle",
            region="WA",
            postal_code="98101",
            country="USA",
            notes="Preferred client",
        ),
        ContactData(
            name="Paper & Toner Supply",
            kind=ContactKind.VENDOR,
            email="orders@paperandtoner.example",
            website="https://paperandtoner.example",
            main_phone="+1-555-0106",
            mobile_phone="+1-555-0107",
            address_line_1="1420 NW Everett St",
            city="Portland",
            region="OR",
            postal_code="97209",
            country="USA",
            notes="Office supplies",
        ),
        ContactData(
            name="City Electric",
            kind=ContactKind.VENDOR,
            email="billing@cityelectric.example",
            website="https://cityelectric.example",
            main_phone="+1-555-0108",
            mobile_phone="+1-555-0109",
            address_line_1="500 Market St",
            city="Springfield",
            region="IL",
            postal_code="62701",
            country="USA",
            notes="Utilities",
        ),
        ContactData(
            name="Oakwood Property Management",
            kind=ContactKind.VENDOR,
            email="leasing@oakwoodpm.example",
            website="https://oakwoodpm.example",
            main_phone="+1-555-0110",
            mobile_phone="+1-555-0111",
            address_line_1="200 W Madison St",
            city="Chicago",
            region="IL",
            postal_code="60606",
            country="USA",
            notes="Office lease",
        ),
        ContactData(
            name="Tech Depot",
            kind=ContactKind.VENDOR,
            email="sales@techdepot.example",
            website="https://techdepot.example",
            main_phone="+1-555-0112",
            mobile_phone="+1-555-0113",
            address_line_1="1600 Broadway",
            city="Denver",
            region="CO",
            postal_code="80202",
            country="USA",
            notes="Equipment vendor",
        ),
        ContactData(
            name="Greenline Coffee",
            kind=ContactKind.BOTH,
            email="catering@greenline.example",
            website="https://greenline.example",
            main_phone="+1-555-0114",
            mobile_phone="+1-555-0115",
            address_line_1="88 Oak Ave",
            city="Portland",
            region="OR",
            postal_code="97205",
            country="USA",
            notes="Client meetings and catering",
        ),
    ]
    return {data.name: create_contact(data) for data in contacts}


def _seed_rules(accounts: dict[str, int]) -> list[int]:
    rules = [
        ImportRuleData(
            enabled=True,
            name_pattern="Bank service charge",
            memo_pattern=None,
            amount_min=None,
            amount_max=None,
            account_id=None,
            balancing_account_id=accounts["Office Expense"],
        ),
        ImportRuleData(
            enabled=True,
            name_pattern="Team lunch|Greenline Coffee",
            memo_pattern=None,
            amount_min=None,
            amount_max=None,
            account_id=None,
            balancing_account_id=accounts["Meals & Entertainment"],
        ),
        ImportRuleData(
            enabled=True,
            name_pattern="Vendor refund",
            memo_pattern=None,
            amount_min=None,
            amount_max=None,
            account_id=None,
            balancing_account_id=accounts["Office Expense"],
        ),
        ImportRuleData(
            enabled=True,
            name_pattern="Cloud storage",
            memo_pattern=None,
            amount_min=None,
            amount_max=None,
            account_id=None,
            balancing_account_id=accounts["Software Subscriptions"],
        ),
        ImportRuleData(
            enabled=True,
            name_pattern="Rideshare",
            memo_pattern=None,
            amount_min=None,
            amount_max=None,
            account_id=None,
            balancing_account_id=accounts["Travel"],
        ),
    ]
    return [create_import_rule(data) for data in rules]


def build_demo_document(workdir: Path) -> DemoState:
    book_path = workdir / "demo.books"
    initialize(book_path, SAMPLE_ACCOUNTS)
    set_company_profile(COMPANY_NAME, FISCAL_YEAR_END)

    accounts = _account_ids()
    for name in ("Software Subscriptions", "Meals & Entertainment", "Travel"):
        accounts[name] = create_account(
            AccountData(
                name=name,
                side=AccountSide.DEBIT,
                parent_id=accounts["Expenses"],
            )
        )

    transactions = _create_demo_transactions(accounts)
    _seed_jan_reconciliation(accounts, transactions)
    _mark_cleared_entries(accounts, transactions)
    qfx_path, imports = _seed_imports(accounts, workdir)
    _seed_march_reconciliation(accounts)
    receipts = _seed_receipts(accounts, transactions, workdir)
    contacts = _seed_contacts()
    rules = _seed_rules(accounts)
    templates = {row.name: row.id for row in fetch_report_templates()}
    set_setting("statements.import", {"account_id": accounts["Cash"]})
    return DemoState(
        book_path=book_path,
        qfx_path=qfx_path,
        accounts=accounts,
        transactions=transactions,
        receipts=receipts,
        imports=imports,
        rules=rules,
        templates=templates,
        contacts=contacts,
    )


class ScreenshotSession:
    def __init__(self, output_dir: Path, workdir: Path) -> None:
        self.output_dir = output_dir
        self.workdir = workdir
        self.state: DemoState | None = None
        self.window: MainWindow | None = None
        self.captured: list[Screenshot] = []
        self.screenshots: list[Screenshot] = [
            Screenshot(
                "01-chart-of-accounts",
                "Chart of Accounts with the account hierarchy and balances",
                self.capture_chart_of_accounts,
            ),
            Screenshot(
                "02-ledger",
                "Ledger showing transactions, entries, status flags, and the unbalanced badge",
                self.capture_ledger,
            ),
            Screenshot(
                "03-statements",
                "Statements view for the Cash account with running balance",
                self.capture_statements,
            ),
            Screenshot(
                "04-reconciliation",
                "Reconciliation view with an in-progress statement reconciliation",
                self.capture_reconciliation,
            ),
            Screenshot(
                "05-reports-income-statement",
                "Reports view with a generated Income Statement PDF preview",
                self.capture_reports_income_statement,
            ),
            Screenshot(
                "06-reports-balance-sheet",
                "Reports view with a generated Balance Sheet PDF preview",
                self.capture_reports_balance_sheet,
            ),
            Screenshot(
                "07-import-review",
                "Import review table with tentative matches, matched lines, and parked lines",
                self.capture_import_review,
            ),
            Screenshot(
                "08-receipts",
                "Receipts view with pending and booked receipts",
                self.capture_receipts,
            ),
            Screenshot(
                "09-contacts",
                "Contacts address book with clients and vendors",
                self.capture_contacts,
            ),
            Screenshot(
                "10-transaction-dialog",
                "Transaction split dialog editing a balanced transaction",
                self.capture_split_dialog,
            ),
            Screenshot(
                "11-receipt-dialog",
                "Receipt booking dialog with inline receipt preview",
                self.capture_receipt_dialog,
            ),
            Screenshot(
                "12-import-dialog",
                "Import dialog choosing the account for a statement file",
                self.capture_import_dialog,
            ),
            Screenshot(
                "13-match-dialog",
                "Match dialog picking an existing entry for an imported line",
                self.capture_match_dialog,
            ),
            Screenshot(
                "14-import-rules-dialog",
                "Import rules manager",
                self.capture_import_rules_dialog,
            ),
            Screenshot(
                "15-apply-rules-dialog",
                "Rule matches review dialog",
                self.capture_apply_rules_dialog,
            ),
            Screenshot(
                "16-report-template-dialog",
                "Report template editor with Typst source",
                self.capture_report_template_dialog,
            ),
            Screenshot(
                "17-company-dialog",
                "Company profile dialog",
                self.capture_company_dialog,
            ),
            Screenshot(
                "18-account-dialog",
                "Account properties dialog",
                self.capture_account_dialog,
            ),
            Screenshot(
                "19-contact-dialog",
                "Contact editor dialog",
                self.capture_contact_dialog,
            ),
            Screenshot(
                "20-startup-dialog",
                "Startup chooser dialog",
                self.capture_startup_dialog,
            ),
        ]

    def _window(self) -> MainWindow:
        if self.window is None:
            raise RuntimeError("main window is not built yet")
        return self.window

    def _state(self) -> DemoState:
        if self.state is None:
            raise RuntimeError("demo state is not built yet")
        return self.state

    def _select_source(self, source_type: type) -> object:
        window = self._window()
        for row in range(window.sources_list.count()):
            item = window.sources_list.item(row)
            source = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(source, source_type):
                window.sources_list.setCurrentRow(row)
                QApplication.processEvents()
                QTest.qWait(80)
                QApplication.processEvents()
                return source
        raise LookupError(f"source {source_type.__name__} not found")

    def _save_pixmap(self, pixmap: QPixmap, name: str) -> None:
        path = self.output_dir / f"{name}.png"
        pixmap.save(str(path), "PNG")
        print(f"wrote {path} ({pixmap.width()}x{pixmap.height()})")

    def _grab_window(self, name: str) -> None:
        window = self._window()
        QApplication.processEvents()
        QTest.qWait(80)
        QApplication.processEvents()
        self._save_pixmap(window.grab(), name)

    def _grab_dialog(
        self,
        dialog: QDialog,
        name: str,
        *,
        size: tuple[int, int] | None = None,
    ) -> None:
        if size is not None:
            dialog.resize(*size)
        dialog.show()
        QApplication.processEvents()
        QTest.qWait(80)
        QApplication.processEvents()
        self._save_pixmap(dialog.grab(), name)
        dialog.close()
        QApplication.processEvents()

    def _wait_for_preview(self, source: ReportsItem) -> None:
        preview = source._preview
        if preview is None:
            return
        document = preview._document
        if document is None:
            return
        waited = 0
        while (
            document.status()
            not in (
                QPdfDocument.Status.Ready,
                QPdfDocument.Status.Error,
            )
            and waited < 5000
        ):
            QTest.qWait(50)
            waited += 50
        QTest.qWait(500)
        QApplication.processEvents()
        preview._view.repaint()
        preview._view.viewport().repaint()
        QApplication.processEvents()

    def _capture_report(
        self,
        name: str,
        template_name: str,
        *,
        start: QDate | None = None,
        end: QDate | None = None,
        as_of: QDate | None = None,
    ) -> None:
        source = self._select_source(ReportsItem)
        if not isinstance(source, ReportsItem):
            raise TypeError("expected ReportsItem")
        window = self._window()
        window.resize(1280, 1400)
        QApplication.processEvents()
        QTest.qWait(80)
        if source._list is not None:
            for index in range(source._list.count()):
                item = source._list.item(index)
                if item.text() == template_name:
                    source._list.setCurrentRow(index)
                    break
        QApplication.processEvents()
        if start is not None and source._start_edit is not None:
            source._start_edit.setDate(start)
        if end is not None and source._end_edit is not None:
            source._end_edit.setDate(end)
        if as_of is not None and source._as_of_edit is not None:
            source._as_of_edit.setDate(as_of)
        if source._exclude_unbalanced_check is not None:
            source._exclude_unbalanced_check.setChecked(True)
        QApplication.processEvents()
        source._generate_selected()
        QApplication.processEvents()
        self._wait_for_preview(source)
        self._grab_window(name)
        window.resize(1280, 900)
        QApplication.processEvents()
        QTest.qWait(60)

    def capture_chart_of_accounts(self) -> None:
        self._select_source(ChartOfAccountsItem)
        self._grab_window("01-chart-of-accounts")

    def capture_ledger(self) -> None:
        self._select_source(LedgerItem)
        window = self._window()
        table = window.detail_pane.findChild(LedgerTable)
        if table is not None:
            table.setColumnWidth(LedgerTable.COL_NAME, 180)
            table._on_section_clicked(LedgerTable.COL_DATE)
            QApplication.processEvents()
            QTest.qWait(60)
        self._grab_window("02-ledger")

    def capture_statements(self) -> None:
        self._select_source(StatementsSourceItem)
        window = self._window()
        combo = window.detail_pane.findChild(QComboBox)
        if combo is not None:
            cash_id = self._state().accounts["Cash"]
            index = combo.findData(cash_id)
            if index >= 0:
                combo.setCurrentIndex(index)
                QApplication.processEvents()
                QTest.qWait(60)
        table = window.detail_pane.findChild(QTableWidget)
        if table is not None:
            table.setColumnWidth(2, 180)
            QApplication.processEvents()
        self._grab_window("03-statements")

    def capture_reconciliation(self) -> None:
        self._select_source(ReconciliationItem)
        window = self._window()
        combo = window.detail_pane.findChild(QComboBox)
        if combo is not None:
            cash_id = self._state().accounts["Cash"]
            index = combo.findData(cash_id)
            if index >= 0:
                combo.setCurrentIndex(index)
                QApplication.processEvents()
                QTest.qWait(80)
        table = window.detail_pane.findChild(QTableWidget)
        if table is not None:
            table.setColumnWidth(2, 180)
            QApplication.processEvents()
        self._grab_window("04-reconciliation")

    def capture_reports_income_statement(self) -> None:
        self._capture_report(
            "05-reports-income-statement",
            "Income Statement",
            start=QDate(2026, 1, 1),
            end=QDate(2026, 3, 31),
        )

    def capture_reports_balance_sheet(self) -> None:
        self._capture_report(
            "06-reports-balance-sheet",
            "Balance Sheet",
            as_of=QDate(2026, 3, 31),
        )

    def capture_import_review(self) -> None:
        self._select_source(ImportReviewItem)
        window = self._window()
        combo = window.detail_pane.findChild(QComboBox)
        if combo is not None:
            combo.setCurrentIndex(combo.count() - 1)
            QApplication.processEvents()
            QTest.qWait(60)
        table = window.detail_pane.findChild(QTableWidget)
        if table is not None:
            table.setColumnWidth(5, 160)
            QApplication.processEvents()
        self._grab_window("07-import-review")

    def capture_receipts(self) -> None:
        self._select_source(ReceiptsItem)
        window = self._window()
        table = window.detail_pane.findChild(QTableWidget)
        if table is not None:
            for row in range(table.rowCount()):
                status_item = table.item(row, 1)
                if status_item is not None and status_item.text() == "Pending":
                    table.selectRow(row)
                    break
            QApplication.processEvents()
            QTest.qWait(60)
        self._grab_window("08-receipts")

    def capture_contacts(self) -> None:
        self._select_source(ContactsItem)
        window = self._window()
        table = window.detail_pane.findChild(QTableWidget)
        if table is not None:
            table.setColumnWidth(2, 180)
            QApplication.processEvents()
        self._grab_window("09-contacts")

    def capture_split_dialog(self) -> None:
        state = self._state()
        dialog = SplitDialog(state.transactions["feb_rent"], self._window())
        self._grab_dialog(dialog, "10-transaction-dialog")

    def capture_receipt_dialog(self) -> None:
        state = self._state()
        dialog = ReceiptDialog(state.receipts["city_electric"], self._window())
        self._grab_dialog(dialog, "11-receipt-dialog")

    def capture_import_dialog(self) -> None:
        state = self._state()
        dialog = ImportDialog(
            self._window(),
            file_path=str(state.qfx_path),
            default_account_id=state.accounts["Cash"],
        )
        self._grab_dialog(dialog, "12-import-dialog", size=(480, 200))

    def capture_match_dialog(self) -> None:
        state = self._state()
        dialog = MatchDialog(
            self._window(),
            import_id=state.imports["DEMO-009"],
        )
        dialog._table.setColumnWidth(3, 160)
        self._grab_dialog(dialog, "13-match-dialog", size=(760, 420))

    def capture_import_rules_dialog(self) -> None:
        dialog = ImportRulesDialog(self._window())
        self._grab_dialog(dialog, "14-import-rules-dialog", size=(760, 420))

    def capture_apply_rules_dialog(self) -> None:
        proposals = preview_import_rules()
        dialog = ApplyRulesDialog(self._window(), proposals=proposals)
        dialog._table.setColumnWidth(4, 160)
        dialog._table.setColumnWidth(6, 400)
        self._grab_dialog(dialog, "15-apply-rules-dialog", size=(1400, 420))

    def capture_report_template_dialog(self) -> None:
        state = self._state()
        dialog = ReportTemplateDialog(
            self._window(),
            template_id=state.templates["Income Statement"],
        )
        self._grab_dialog(dialog, "16-report-template-dialog", size=(760, 560))

    def capture_company_dialog(self) -> None:
        state = self._state()
        dialog = CompanyDialog(
            self._window(),
            profile=CompanyProfile(
                name=state.company_name,
                fiscal_year_end=state.fiscal_year_end,
            ),
        )
        self._grab_dialog(dialog, "17-company-dialog", size=(480, 200))

    def capture_account_dialog(self) -> None:
        state = self._state()
        dialog = AccountDialog(
            self._window(),
            account_id=state.accounts["Current Assets"],
        )
        self._grab_dialog(dialog, "18-account-dialog", size=(480, 400))

    def capture_contact_dialog(self) -> None:
        state = self._state()
        dialog = ContactDialog(
            self._window(),
            contact_id=state.contacts["Acme Consulting"],
        )
        self._grab_dialog(dialog, "19-contact-dialog", size=(520, 800))

    def capture_startup_dialog(self) -> None:
        dialog = StartupDialog(
            self._window(),
            last_document=str(
                Path.home() / "Documents" / "Cedar & Co. Studio.books"
            ),
        )
        self._grab_dialog(dialog, "20-startup-dialog")

    def _write_index(self) -> None:
        lines = [
            "# BizBooks screenshots",
            "",
            "Generated by `uv run python scripts/screenshots.py`.",
            "",
            "| Screenshot | What it shows |",
            "| --- | --- |",
        ]
        for screenshot in self.captured:
            lines.append(
                f"| `{screenshot.name}.png` | {screenshot.description} |"
            )
        (self.output_dir / "README.md").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )

    def run(self, only: list[str] | None = None) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.state = build_demo_document(self.workdir)
        self.window = MainWindow()
        self.window.open_document(str(self.state.book_path))
        self.window.resize(1280, 900)
        self.window.show()
        QApplication.processEvents()
        QTest.qWait(200)
        QApplication.processEvents()

        selected = [
            screenshot
            for screenshot in self.screenshots
            if not only or any(token in screenshot.name for token in only)
        ]
        for screenshot in selected:
            print(f"capturing {screenshot.name}...")
            screenshot.capture()
            self.captured.append(screenshot)

        self.window.close()
        QApplication.processEvents()
        db = default_database()
        if db is not None:
            db.dispose()
        self._write_index()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Capture BizBooks UI screenshots from a demo document."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"directory to write PNGs to (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--only",
        nargs="+",
        metavar="NAME",
        help="capture only screenshots whose name contains one of these strings",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="list the available screenshots and exit",
    )
    parser.add_argument(
        "--keep-workdir",
        action="store_true",
        help="keep the temporary demo document and assets",
    )
    args = parser.parse_args()

    workdir = Path(tempfile.mkdtemp(prefix="bizbooks-screenshots-"))
    session = ScreenshotSession(args.output, workdir)

    if args.list:
        for screenshot in session.screenshots:
            print(f"{screenshot.name}: {screenshot.description}")
        shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(_CONFIG_DIR, ignore_errors=True)
        return 0

    app = QApplication(sys.argv[:1])
    locale = QLocale(QLocale.Language.English, QLocale.Country.UnitedStates)
    QLocale.setDefault(locale)
    install_translators(app, locale)

    try:
        session.run(args.only)
    finally:
        if args.keep_workdir:
            print(f"kept workdir: {workdir}")
        else:
            shutil.rmtree(workdir, ignore_errors=True)
        shutil.rmtree(_CONFIG_DIR, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
