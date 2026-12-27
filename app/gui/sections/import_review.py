from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QPoint, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.database import default_database, session_scope
from app.core.fetch import (
    ImportedRow,
    fetch_account_by_bank_ids,
    fetch_accounts,
    fetch_import_rules,
    fetch_imported_rows,
    fetch_last_import_run,
)
from app.core.ingest.qfx import QfxAccountIds, import_qfx, parse_qfx_account_ids
from app.core.ingest.qif import import_qif
from app.core.ingest.result import ImportResult
from app.core.modify.accounts import set_account_bank_ids
from app.core.modify.import_rules import (
    RuleApplicationResult,
    create_import_rule,
    preview_import_rules,
)
from app.core.modify.matching import (
    approve_tentative_match,
    balance_import,
    book_import,
    exclude_import,
    match_import,
    restore_import,
    undo_import,
    unmatch_import,
)
from app.core.schema import Account
from app.core.settings import get_setting, set_setting
from app.core.types import (
    IMPORT_EXCLUDED_SYMBOL,
    IMPORT_MATCHED_SYMBOL,
    IMPORT_TENTATIVE_MATCH_SYMBOL,
    IMPORT_UNMATCHED_SYMBOL,
    Amount,
    ImportStatus,
)
from app.errors import describe_error
from app.gui.views.source_item import SourceItem
from app.gui.windows.apply_rules_dialog import ApplyRulesDialog
from app.gui.windows.import_dialog import ImportDialog
from app.gui.windows.import_rules_dialog import (
    ImportRuleDefaults,
    ImportRuleDialog,
    ImportRulesDialog,
)
from app.gui.windows.match_dialog import MatchDialog
from app.gui.windows.transaction_window import SplitDialog
from app.i18n import format_placeholders
from app.util import create_account_via_dialog, money_item

# Table columns.
_COL_DATE = 0
_COL_STATUS = 1
_COL_AMOUNT = 2
_COL_NAME = 3
_COL_ACCOUNT = 4
_COL_MEMO = 5
_COL_REFERENCE = 6
_COL_SOURCE = 7
_COLUMN_COUNT = 8

def _status_filters() -> list[tuple[str, list[ImportStatus] | None]]:
    """The status filter's entries: a label and the statuses it selects.

    The view opens on the lines awaiting a decision — the parked ones and
    the tentative matches the user has not approved yet. Built on each
    call so the labels follow the active translation.
    """
    return [
        (
            QCoreApplication.translate("ImportReviewItem", "Awaiting review"),
            [ImportStatus.UNMATCHED, ImportStatus.TENTATIVE_MATCH],
        ),
        (
            QCoreApplication.translate("ImportReviewItem", "Tentative match"),
            [ImportStatus.TENTATIVE_MATCH],
        ),
        (
            QCoreApplication.translate("ImportReviewItem", "Matched"),
            [ImportStatus.MATCHED],
        ),
        (
            QCoreApplication.translate("ImportReviewItem", "Excluded"),
            [ImportStatus.EXCLUDED],
        ),
        (QCoreApplication.translate("ImportReviewItem", "All"), None),
    ]


def _status_label(status: ImportStatus) -> str:
    """How *status* is spelled in the table's Status column tooltip."""
    if status is ImportStatus.UNMATCHED:
        return QCoreApplication.translate("ImportReviewItem", "Awaiting review")
    if status is ImportStatus.TENTATIVE_MATCH:
        return QCoreApplication.translate("ImportReviewItem", "Tentative match")
    if status is ImportStatus.MATCHED:
        return QCoreApplication.translate("ImportReviewItem", "Matched")
    return QCoreApplication.translate("ImportReviewItem", "Excluded")

# The icon drawn in the table's Status column for each status.
_STATUS_ICONS = {
    ImportStatus.UNMATCHED: IMPORT_UNMATCHED_SYMBOL,
    ImportStatus.TENTATIVE_MATCH: IMPORT_TENTATIVE_MATCH_SYMBOL,
    ImportStatus.MATCHED: IMPORT_MATCHED_SYMBOL,
    ImportStatus.EXCLUDED: IMPORT_EXCLUDED_SYMBOL,
}

# Settings key under which the import dialog stores the account the
# last import used, so the next import defaults to it. The key's
# historical name ("statements") predates the import flow moving here
# from the Statements view; the string is kept so saved defaults survive.
_KEY_IMPORT = "statements.import"

# Settings key under which the review table stores its active sort
# (column and direction), so it survives into the next session. The
# version suffix retires sorts saved before the Status column moved.
_KEY_SORT = "import_review.sort.v2"


def _pick_import_file(parent: QWidget) -> str | None:
    """Prompt for a QIF/QFX file to import; None if the user cancelled."""
    path, _ = QFileDialog.getOpenFileName(
        parent,
        QCoreApplication.translate("ImportReviewItem", "Import transactions"),
        "",
        QCoreApplication.translate(
            "ImportReviewItem", "Quicken files (*.qif *.qfx);;All files (*)"
        ),
    )
    return path or None


def _default_import_account(bank_ids: QfxAccountIds | None) -> int | None:
    """The account the import dialog should preselect, or None.

    When the file is a QFX carrying bank identifiers, an account
    recorded with the same pair wins; failing that, the account the last
    import used is the default, restored from the document's settings.
    With nothing to go on, the dialog falls back to its first account.
    """
    if bank_ids is not None:
        matched = fetch_account_by_bank_ids(bank_ids.bank_id, bank_ids.acct_id)
        if matched is not None:
            return matched
    saved = get_setting(_KEY_IMPORT)
    saved_id = saved.get("account_id") if saved is not None else None
    return saved_id if isinstance(saved_id, int) else None


def _rule_result_message(result: RuleApplicationResult) -> str:
    """The completion message for a rule application."""
    if result.applied == 1:
        message = QCoreApplication.translate(
            "ImportReviewItem", "Applied rules to 1 line"
        )
    else:
        message = format_placeholders(
            QCoreApplication.translate(
                "ImportReviewItem", "Applied rules to %1 lines"
            ),
            result.applied,
        )
    if result.left_unmatched:
        message += format_placeholders(
            QCoreApplication.translate(
                "ImportReviewItem", "; %1 left unmatched"
            ),
            result.left_unmatched,
        )
    if result.failed:
        message += format_placeholders(
            QCoreApplication.translate("ImportReviewItem", "; %1 failed"),
            len(result.failed),
        )
    return message + "."


def _import_message(result: ImportResult) -> str:
    """The completion message for an import result.

    Every imported line starts life awaiting the user's review — as a
    tentative match or parked for a decision — so the message reports
    only how many were imported and how many duplicates were skipped.
    """
    if result.imported == 1:
        message = QCoreApplication.translate(
            "ImportReviewItem", "Imported 1 transaction"
        )
    else:
        message = format_placeholders(
            QCoreApplication.translate(
                "ImportReviewItem", "Imported %1 transactions"
            ),
            result.imported,
        )
    if result.matched:
        if result.matched == 1:
            message += QCoreApplication.translate(
                "ImportReviewItem", ", matched 1 duplicate"
            )
        else:
            message += format_placeholders(
                QCoreApplication.translate(
                    "ImportReviewItem", ", matched %1 duplicates"
                ),
                result.matched,
            )
    return message + "."


class ImportReviewItem(SourceItem):
    """The Import view: importing QIF/QFX files and reviewing their lines.

    The Import button imports a QIF or QFX file into an account picked
    in a dialog; Undo last import reverses the most recent one as a
    whole, removing the records it created without touching entries.
    Below, a table of the lines the imports recorded, narrowed by a
    status filter and a search box, shows the decisions on them. Every
    imported line starts life awaiting a decision: a tentative-match
    line can be Approved (confirming the entry the import found),
    Matched to a different existing entry, started as a new split (the
    split dialog then opens so it can gain counterpart legs), balanced
    against another account with Balance With (booking the line and its
    counterpart at once), or Excluded; a parked line can be Matched,
    started as a new split, balanced, or Excluded; a matched line can
    be viewed in its transaction or Unmatched, which unlinks it,
    leaving the entry alive, and puts it back in review; an excluded
    line can be Restored. Clicking a column header sorts the table by
    that column.
    """

    def __init__(self) -> None:
        super().__init__(QStyle.StandardPixmap.SP_FileDialogDetailedView)
        # Set by the last detail() call: the table the rows live in, and
        # the reload the action handlers run after a database change.
        self._table: QTableWidget
        self._reload_imports: Callable[[], None]
        # Set by the host window to refresh the source's pending-review
        # badge after an import or a review action changes the counts.
        self.on_counts_changed: Callable[[], None] | None = None
        # The fetched rows and the active sort, kept on the instance so
        # the sort survives a detail-view rebuild; _on_header_clicked
        # persists it to the document.
        self._rows: list[ImportedRow] = []
        self._sort_column = _COL_DATE
        self._sort_ascending = True
        # The Undo button built by the last detail() call; enabled only
        # while an import run exists to undo.
        self._undo_button: QPushButton | None = None

    @property
    def name(self) -> str:
        return QCoreApplication.translate("sources", "Import")

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        search_edit = QLineEdit()
        search_edit.setPlaceholderText(
            QCoreApplication.translate(
                "ImportReviewItem", "Search imported transactions..."
            )
        )
        search_edit.setClearButtonEnabled(True)

        status_combo = QComboBox()
        for label, status in _status_filters():
            status_combo.addItem(label, status)

        filter_row = QHBoxLayout()
        filter_row.addWidget(search_edit, 1)
        filter_row.addWidget(status_combo)
        layout.addLayout(filter_row)

        table = QTableWidget(0, _COLUMN_COUNT)
        table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate("ImportReviewItem", "Date"),
                QCoreApplication.translate("ImportReviewItem", "Status"),
                QCoreApplication.translate("ImportReviewItem", "Amount"),
                QCoreApplication.translate("ImportReviewItem", "Name"),
                QCoreApplication.translate("ImportReviewItem", "Account"),
                QCoreApplication.translate("ImportReviewItem", "Memo"),
                QCoreApplication.translate("ImportReviewItem", "Reference"),
                QCoreApplication.translate("ImportReviewItem", "Source"),
            ]
        )
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        # The Status column holds a single icon, so let it shrink to fit
        # the icon and header rather than taking a full text column.
        header.setSectionResizeMode(
            _COL_STATUS, QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(_COL_NAME, QHeaderView.ResizeMode.Stretch)
        # Sorting is manual: the Amount column holds formatted currency,
        # which Qt would sort as text. Clicking a header sorts by that
        # column; the active sort is restored from the document.
        table.setSortingEnabled(False)
        saved_sort = get_setting(_KEY_SORT)
        if (
            isinstance(saved_sort, dict)
            and isinstance(saved_sort.get("column"), int)
            and 0 <= saved_sort["column"] < _COLUMN_COUNT
        ):
            self._sort_column = saved_sort["column"]
            self._sort_ascending = bool(saved_sort.get("ascending", True))
        header.setSortIndicatorShown(True)
        header.setSortIndicator(
            self._sort_column,
            Qt.SortOrder.AscendingOrder
            if self._sort_ascending
            else Qt.SortOrder.DescendingOrder,
        )
        header.sectionClicked.connect(self._on_header_clicked)
        layout.addWidget(table, 1)

        self._table = table

        def reload_imports() -> None:
            self._rows = fetch_imported_rows(
                status=status_combo.currentData(),
                search=search_edit.text().strip() or None,
            )
            self._fill_sorted()

        self._reload_imports = reload_imports

        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(
            lambda pos: self._show_context_menu(table, pos)
        )

        search_edit.textChanged.connect(lambda _text: reload_imports())
        status_combo.currentIndexChanged.connect(
            lambda _index: reload_imports()
        )

        reload_imports()

        undo_button = QPushButton(
            QCoreApplication.translate("ImportReviewItem", "Undo last import...")
        )
        undo_button.setObjectName("undo_import_button")
        self._undo_button = undo_button
        self._update_undo_enabled()
        rules_button = QPushButton(
            QCoreApplication.translate("ImportReviewItem", "Rules...")
        )
        rules_button.setObjectName("import_rules_button")
        apply_rules_button = QPushButton(
            QCoreApplication.translate("ImportReviewItem", "Apply Rules...")
        )
        apply_rules_button.setObjectName("apply_rules_button")
        import_button = QPushButton(
            QCoreApplication.translate("ImportReviewItem", "Import...")
        )
        import_button.setObjectName("import_button")
        rules_button.clicked.connect(self._open_rules)
        apply_rules_button.clicked.connect(self._apply_rules)
        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(rules_button)
        button_row.addWidget(apply_rules_button)
        button_row.addWidget(undo_button)
        button_row.addWidget(import_button)
        layout.addLayout(button_row)

        def run_import() -> None:
            """Import QIF/QFX transactions into an account picked in a dialog."""
            path = _pick_import_file(container)
            if path is None:
                return
            suffix = Path(path).suffix.lower()
            if suffix not in (".qfx", ".qif"):
                QMessageBox.warning(
                    container,
                    QCoreApplication.translate("ImportReviewItem", "Import"),
                    format_placeholders(
                        QCoreApplication.translate(
                            "ImportReviewItem", "Unsupported file type: %1"
                        ),
                        path,
                    ),
                )
                return
            db = default_database()
            if db is None:
                QMessageBox.warning(
                    container,
                    QCoreApplication.translate("ImportReviewItem", "Import"),
                    QCoreApplication.translate(
                        "ImportReviewItem", "No database is open."
                    ),
                )
                return

            # A QFX carries the bank identifiers of its source account;
            # they preselect a matching account and are recorded on the
            # account the import lands in.
            bank_ids: QfxAccountIds | None = None
            if suffix == ".qfx":
                try:
                    bank_ids = parse_qfx_account_ids(path)
                except OSError as exc:
                    QMessageBox.critical(
                        container,
                        QCoreApplication.translate("ImportReviewItem", "Import"),
                        format_placeholders(
                            QCoreApplication.translate(
                                "ImportReviewItem", "Could not read file:\n%1"
                            ),
                            exc,
                        ),
                    )
                    return

            dialog = ImportDialog(
                container,
                file_path=path,
                default_account_id=_default_import_account(bank_ids),
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            account_id = dialog.account_id()
            # Remember the pick as this document's default import account.
            set_setting(_KEY_IMPORT, {"account_id": account_id})

            with session_scope() as session:
                account = session.get(Account, account_id)
            if account is None:
                QMessageBox.warning(
                    container,
                    QCoreApplication.translate("ImportReviewItem", "Import"),
                    QCoreApplication.translate(
                        "ImportReviewItem",
                        "The selected account no longer exists.",
                    ),
                )
                return
            importer = import_qfx if suffix == ".qfx" else import_qif
            try:
                result = importer(path, account, db)
            except (OSError, ValueError, ArithmeticError) as exc:
                QMessageBox.critical(
                    container,
                    QCoreApplication.translate("ImportReviewItem", "Import"),
                    format_placeholders(
                        QCoreApplication.translate(
                            "ImportReviewItem", "Import failed:\n%1"
                        ),
                        describe_error(exc),
                    ),
                )
                return
            if bank_ids is not None and (bank_ids.bank_id or bank_ids.acct_id):
                set_account_bank_ids(
                    account_id, bank_ids.bank_id, bank_ids.acct_id
                )
            # The review table reflects what the import just recorded.
            reload_imports()
            self._update_undo_enabled()
            self._notify_counts()
            message = _import_message(result)
            rule_result = self._review_rules_after_import(
                container, result.run_id
            )
            if rule_result is not None:
                message = f"{message} {_rule_result_message(rule_result)}"
            QMessageBox.information(
                container,
                QCoreApplication.translate("ImportReviewItem", "Import"),
                message,
            )

        import_button.clicked.connect(run_import)
        undo_button.clicked.connect(self._undo_last_import)

        return container

    def _open_rules(self) -> None:
        """Open the import-rule manager."""
        ImportRulesDialog(self._table).exec()
        self._reload_imports()
        self._notify_counts()

    def _apply_rules(self) -> None:
        """Preview and apply rules to every eligible imported line."""
        self._apply_rules_for(None)

    def _apply_rules_to(self, import_id: int) -> None:
        """Preview and apply rules to one imported line."""
        self._apply_rules_for([import_id])

    def _apply_rules_for(self, record_ids: list[int] | None) -> None:
        """Open the rule-match review for the eligible lines."""
        proposals = preview_import_rules(record_ids=record_ids)
        if not proposals:
            QMessageBox.information(
                self._table,
                QCoreApplication.translate("ImportReviewItem", "Apply Rules"),
                QCoreApplication.translate(
                    "ImportReviewItem",
                    "No imported lines match any rule.",
                ),
            )
            return
        dialog = ApplyRulesDialog(self._table, proposals)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        result = dialog.application_result()
        self._reload_imports()
        self._update_undo_enabled()
        self._notify_counts()
        if result is not None:
            QMessageBox.information(
                self._table,
                QCoreApplication.translate("ImportReviewItem", "Apply Rules"),
                _rule_result_message(result),
            )

    def _review_rules_after_import(
        self, parent: QWidget, run_id: int | None
    ) -> RuleApplicationResult | None:
        """Open the rule-match step for a just-finished import, if any."""
        if run_id is None:
            return None
        if not any(rule.enabled for rule in fetch_import_rules()):
            return None
        proposals = preview_import_rules(import_run_id=run_id)
        if not proposals:
            return None
        dialog = ApplyRulesDialog(parent, proposals)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        result = dialog.application_result()
        self._reload_imports()
        self._update_undo_enabled()
        self._notify_counts()
        return result

    def _create_rule_from_line(self, imported: ImportedRow) -> None:
        """Open the rule editor prefilled from an imported line."""
        defaults = ImportRuleDefaults(
            name_pattern=re.escape(imported.name) if imported.name else None,
            memo_pattern=re.escape(imported.memo) if imported.memo else None,
            amount_min=imported.amount,
            amount_max=imported.amount,
            account_id=imported.account_id,
        )
        dialog = ImportRuleDialog(self._table, defaults=defaults)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            create_import_rule(dialog.rule_data())
        except ValueError as exc:
            QMessageBox.warning(
                self._table,
                QCoreApplication.translate("ImportReviewItem", "Import Rule"),
                describe_error(exc),
            )
            return

    def _fill_row(
        self, table: QTableWidget, row: int, imported: ImportedRow
    ) -> None:
        """Write one imported line into the table's *row*."""
        values = [
            imported.date.isoformat(),
            _STATUS_ICONS[imported.status],
            None,  # the amount cell is a money item
            imported.name or "",
            imported.account_name,
            imported.memo or "",
            imported.reference or "",
            imported.source,
        ]
        for column, value in enumerate(values):
            item = (
                money_item(imported.amount)
                if column == _COL_AMOUNT
                else QTableWidgetItem(value)
            )
            if column == _COL_STATUS:
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item.setToolTip(_status_label(imported.status))
            table.setItem(row, column, item)
        # Carry the whole line on the date cell so the context menu knows
        # the row's identity and status.
        table.item(row, _COL_DATE).setData(  # pyright: ignore[reportOptionalMemberAccess]
            Qt.ItemDataRole.UserRole, imported
        )

    def _fill_sorted(self) -> None:
        """Fill the table with the stored rows, in the current sort order."""
        rows = sorted(
            self._rows,
            key=self._sort_key,
            reverse=not self._sort_ascending,
        )
        self._table.setRowCount(len(rows))
        for row, imported in enumerate(rows):
            self._fill_row(self._table, row, imported)

    def _sort_key(self, imported: ImportedRow) -> date | Amount | str:
        """The value *imported* sorts by under the active sort column.

        Dates and amounts sort by their real values; text columns sort
        case-insensitively; the Status column sorts by its label.
        """
        if self._sort_column == _COL_DATE:
            return imported.date
        if self._sort_column == _COL_AMOUNT:
            return imported.amount
        if self._sort_column == _COL_NAME:
            return (imported.name or "").casefold()
        if self._sort_column == _COL_ACCOUNT:
            return imported.account_name.casefold()
        if self._sort_column == _COL_MEMO:
            return (imported.memo or "").casefold()
        if self._sort_column == _COL_REFERENCE:
            return (imported.reference or "").casefold()
        if self._sort_column == _COL_SOURCE:
            return imported.source.casefold()
        return _status_label(imported.status)

    def _on_header_clicked(self, column: int) -> None:
        """Sort by the clicked column, toggling direction on a repeat click."""
        if column == self._sort_column:
            self._sort_ascending = not self._sort_ascending
        else:
            self._sort_column = column
            self._sort_ascending = True
        order = (
            Qt.SortOrder.AscendingOrder
            if self._sort_ascending
            else Qt.SortOrder.DescendingOrder
        )
        self._table.horizontalHeader().setSortIndicator(column, order)
        set_setting(
            _KEY_SORT,
            {"column": column, "ascending": self._sort_ascending},
        )
        self._fill_sorted()

    def _show_context_menu(self, table: QTableWidget, pos: QPoint) -> None:
        """Show the per-line context menu at a viewport position."""
        item = table.itemAt(pos)
        if item is None:
            return
        # The line travels on the date cell, whatever column was hit.
        date_item = table.item(item.row(), _COL_DATE)
        if date_item is None:
            return
        imported = date_item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(imported, ImportedRow):
            return
        menu = self._build_context_menu(imported)
        menu.exec(table.viewport().mapToGlobal(pos))

    def _build_context_menu(self, imported: ImportedRow) -> QMenu:
        """The actions offered for one imported line.

        Which actions apply follows the line's status: a tentative-match
        line can be Approved (confirming the entry the import found) or
        moved off it by matching, starting a new split, balancing, or
        excluding; a parked line can be matched, started as a new split,
        balanced, or excluded; matched lines can be viewed in their
        transaction or unmatched; excluded lines can be restored to
        review. Balance With picks an account to book the counterpart
        leg against, booking the line first and balancing it at once.
        """
        menu = QMenu()
        awaiting_review = imported.status in (
            ImportStatus.UNMATCHED,
            ImportStatus.TENTATIVE_MATCH,
        )
        if imported.status is ImportStatus.TENTATIVE_MATCH:
            approve_action = menu.addAction(
                QCoreApplication.translate("ImportReviewItem", "Approve")
            )
            approve_action.setObjectName("approve_action")
            approve_action.triggered.connect(
                lambda: self._approve(imported.id)
            )
        if awaiting_review:
            if imported.status is ImportStatus.UNMATCHED:
                apply_rules_action = menu.addAction(
                    QCoreApplication.translate(
                        "ImportReviewItem", "Apply rules..."
                    )
                )
                apply_rules_action.setObjectName("apply_rules_action")
                apply_rules_action.triggered.connect(
                    lambda: self._apply_rules_to(imported.id)
                )
                menu.addSeparator()
            # A tentative-match line already has a suggested counterpart,
            # so matching picks a different one; a parked line has none.
            match_title = (
                QCoreApplication.translate(
                    "ImportReviewItem", "Select different match..."
                )
                if imported.status is ImportStatus.TENTATIVE_MATCH
                else QCoreApplication.translate(
                    "ImportReviewItem", "Select Match..."
                )
            )
            match_action = menu.addAction(match_title)
            match_action.setObjectName("match_action")
            # Booking and balancing both land a new transaction on the
            # line's account, which a locked account refuses outright.
            accounts = fetch_accounts()
            account_locked = any(
                account.id == imported.account_id and account.locked
                for account in accounts
            )
            book_action = menu.addAction(
                QCoreApplication.translate("ImportReviewItem", "New Split...")
            )
            book_action.setObjectName("book_action")
            book_action.setEnabled(not account_locked)
            balance_menu = menu.addMenu(
                QCoreApplication.translate("ImportReviewItem", "Balance With")
            )
            balance_menu.menuAction().setObjectName("balance_with_action")
            # Balancing books the line first, so a locked account or a
            # zero line leaves nothing for the counterpart to cancel.
            balance_menu.menuAction().setEnabled(
                not account_locked and imported.amount != 0
            )
            for account in accounts:
                balance_action = balance_menu.addAction(account.label)
                balance_action.setData(account.id)
                # A locked account refuses new transactions, so booking
                # a counterpart onto one is disabled.
                balance_action.setEnabled(not account.locked)
                balance_action.triggered.connect(
                    lambda checked=False, iid=imported.id, aid=account.id: (
                        self._balance_with(iid, aid)
                    )
                )
            # An account that doesn't exist yet can be created here and
            # balanced against straight away.
            balance_menu.addSeparator()
            new_account_action = balance_menu.addAction(
                QCoreApplication.translate(
                    "ImportReviewItem", "New Account..."
                )
            )
            new_account_action.setObjectName("new_account_action")
            new_account_action.triggered.connect(
                lambda checked=False, iid=imported.id: (
                    self._balance_with_new_account(iid)
                )
            )
            exclude_action = menu.addAction(
                QCoreApplication.translate("ImportReviewItem", "Exclude")
            )
            exclude_action.setObjectName("exclude_action")
            match_action.triggered.connect(
                lambda: self._match(imported.id)
            )
            book_action.triggered.connect(lambda: self._book(imported.id))
            exclude_action.triggered.connect(lambda: self._exclude(imported.id))
            if imported.status is ImportStatus.UNMATCHED:
                menu.addSeparator()
                create_rule_action = menu.addAction(
                    QCoreApplication.translate(
                        "ImportReviewItem", "Create rule from this line..."
                    )
                )
                create_rule_action.setObjectName("create_rule_action")
                create_rule_action.triggered.connect(
                    lambda: self._create_rule_from_line(imported)
                )
        elif imported.status is ImportStatus.MATCHED:
            view_action = menu.addAction(
                QCoreApplication.translate("ImportReviewItem", "View transaction")
            )
            view_action.setObjectName("view_transaction_action")
            view_action.triggered.connect(
                lambda: self._view_transaction(imported)
            )
            unmatch_action = menu.addAction(
                QCoreApplication.translate("ImportReviewItem", "Unmatch")
            )
            unmatch_action.setObjectName("unmatch_action")
            unmatch_action.triggered.connect(
                lambda: self._unmatch(imported.id)
            )
        elif imported.status is ImportStatus.EXCLUDED:
            restore_action = menu.addAction(
                QCoreApplication.translate("ImportReviewItem", "Restore")
            )
            restore_action.setObjectName("restore_action")
            restore_action.triggered.connect(
                lambda: self._restore(imported.id)
            )
        return menu

    def _notify_counts(self) -> None:
        """Tell the host window the pending-review counts may have moved."""
        if self.on_counts_changed is not None:
            self.on_counts_changed()

    def _view_transaction(self, imported: ImportedRow) -> None:
        """Open the line's counterpart transaction in the split dialog."""
        if imported.transaction_id is None:
            return
        dialog = SplitDialog(imported.transaction_id, self._table)
        dialog.exec()
        # The dialog may have removed or moved the counterpart entry, so
        # the line's matched state can have changed underneath it.
        self._reload_imports()
        self._notify_counts()

    def _update_undo_enabled(self) -> None:
        """Enable Undo only while an import run exists to undo."""
        if self._undo_button is not None:
            self._undo_button.setEnabled(fetch_last_import_run() is not None)

    def _undo_last_import(self) -> None:
        """Undo the most recent import run, after confirming what it did."""
        run = fetch_last_import_run()
        if run is None:
            self._update_undo_enabled()
            QMessageBox.information(
                self._table,
                QCoreApplication.translate("ImportReviewItem", "Undo Import"),
                QCoreApplication.translate(
                    "ImportReviewItem", "There are no imports to undo."
                ),
            )
            return
        if run.record_count == 1:
            record_phrase = QCoreApplication.translate(
                "ImportReviewItem", "1 record"
            )
        else:
            record_phrase = format_placeholders(
                QCoreApplication.translate("ImportReviewItem", "%1 records"),
                run.record_count,
            )
        answer = QMessageBox.question(
            self._table,
            QCoreApplication.translate("ImportReviewItem", "Undo Import"),
            format_placeholders(
                QCoreApplication.translate(
                    "ImportReviewItem",
                    "Undo the import of %1 into %2?\n\n"
                    "This removes %3. Entries are not modified: any entries "
                    "the lines were matched or booked to are left in place.",
                ),
                repr(run.file_name),
                run.account_name,
                record_phrase,
            ),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            removed = undo_import(run.id)
        except ValueError as exc:
            QMessageBox.warning(
                self._table,
                QCoreApplication.translate("ImportReviewItem", "Undo Import"),
                describe_error(exc),
            )
            return
        self._reload_imports()
        self._update_undo_enabled()
        self._notify_counts()
        if removed == 1:
            message = QCoreApplication.translate(
                "ImportReviewItem", "Undid the import; 1 record removed."
            )
        else:
            message = format_placeholders(
                QCoreApplication.translate(
                    "ImportReviewItem", "Undid the import; %1 records removed."
                ),
                removed,
            )
        QMessageBox.information(
            self._table,
            QCoreApplication.translate("ImportReviewItem", "Undo Import"),
            message,
        )

    def _approve(self, import_id: int) -> None:
        """Approve a tentative match, confirming the suggested entry."""
        try:
            approve_tentative_match(import_id)
        except ValueError as exc:
            QMessageBox.warning(
                self._table,
                QCoreApplication.translate("ImportReviewItem", "Approve Match"),
                describe_error(exc),
            )
            return
        self._reload_imports()
        self._notify_counts()

    def _match(self, import_id: int) -> None:
        """Open the picker for a line's counterpart entry."""
        dialog = MatchDialog(self._table, import_id=import_id)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            match_import(import_id, dialog.selected_entry_id())
        except ValueError as exc:
            QMessageBox.warning(
                self._table,
                QCoreApplication.translate("ImportReviewItem", "Match Transaction"),
                describe_error(exc),
            )
            return
        self._reload_imports()
        self._notify_counts()

    def _book(self, import_id: int) -> None:
        """Book a line as a fresh entry, then offer to add counterpart legs."""
        try:
            transaction_id = book_import(import_id)
        except ValueError as exc:
            QMessageBox.warning(
                self._table,
                QCoreApplication.translate("ImportReviewItem", "Book Transaction"),
                describe_error(exc),
            )
            return
        # The split dialog lets the booked line become a multi-leg
        # transaction; cancelling it keeps the single booked leg.
        dialog = SplitDialog(transaction_id, self._table)
        dialog.exec()
        self._reload_imports()
        self._notify_counts()

    def _balance_with(self, import_id: int, account_id: int) -> None:
        """Book a line and balance it against the chosen account at once."""
        try:
            balance_import(import_id, account_id)
        except ValueError as exc:
            QMessageBox.warning(
                self._table,
                QCoreApplication.translate("ImportReviewItem", "Balance With"),
                describe_error(exc),
            )
            return
        self._reload_imports()
        self._notify_counts()

    def _balance_with_new_account(self, import_id: int) -> None:
        """Create an account via the dialog and balance the line against it."""
        account_id = create_account_via_dialog(self._table)
        if account_id is not None:
            self._balance_with(import_id, account_id)

    def _exclude(self, import_id: int) -> None:
        """Mark a line as needing no counterpart entry."""
        try:
            exclude_import(import_id)
        except ValueError as exc:
            QMessageBox.warning(
                self._table,
                QCoreApplication.translate("ImportReviewItem", "Exclude Transaction"),
                describe_error(exc),
            )
            return
        self._reload_imports()
        self._notify_counts()

    def _unmatch(self, import_id: int) -> None:
        """Unlink a matched line; the entry survives, the line returns
        to review."""
        try:
            unmatch_import(import_id)
        except ValueError as exc:
            QMessageBox.warning(
                self._table,
                QCoreApplication.translate("ImportReviewItem", "Unmatch Transaction"),
                describe_error(exc),
            )
            return
        self._reload_imports()
        self._notify_counts()

    def _restore(self, import_id: int) -> None:
        """Return an excluded line to awaiting review."""
        try:
            restore_import(import_id)
        except ValueError as exc:
            QMessageBox.warning(
                self._table,
                QCoreApplication.translate("ImportReviewItem", "Restore Transaction"),
                describe_error(exc),
            )
            return
        self._reload_imports()
        self._notify_counts()