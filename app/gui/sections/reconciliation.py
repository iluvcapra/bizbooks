from __future__ import annotations

import mimetypes
from datetime import date
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QDate, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from app.core.fetch import (
    ReconciliationView,
    fetch_account,
    fetch_accounts,
    fetch_attachment_content,
    fetch_in_progress_reconciliation,
    fetch_reconciliation_attachments,
    fetch_reconciliation_view,
    fetch_reconciliations,
)
from app.core.modify.reconciliation import (
    add_reconciliation_attachment,
    delete_reconciliation,
    finish_reconciliation,
    set_reconciliation_entry,
    start_reconciliation,
    update_reconciliation,
)
from app.core.settings import get_setting, set_setting
from app.core.types import PAPERCLIP_SYMBOL, ReconciliationStatus
from app.errors import describe_error
from app.gui.views.reconciliation_table import ReconciliationTable
from app.gui.views.source_item import SourceItem
from app.i18n import format_placeholders
from app.util import (
    open_attachment_file,
    parse_money,
    qdate_to_date,
)

# Settings key under which the view stores its last selected account.
_KEY_VIEW = "reconciliation.view"


class ReconciliationItem(SourceItem):
    """The Reconciliation view.

    Select an account to resume its in-progress reconciliation or start a
    new one. The table lists every un-reconciled entry on the account;
    clicking an entry's status cell stages it in the draft. The summary
    compares the cleared balance with the statement balance, and Finish
    is enabled only when they agree. Completed reconciliations are kept
    in the history list below.
    """

    def __init__(self) -> None:
        super().__init__(QStyle.StandardPixmap.SP_FileIcon)
        # Account to restore on the next detail build.
        self._saved_account_id: int | None = None

    @property
    def name(self) -> str:
        return QCoreApplication.translate("sources", "Reconciliation")

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        account_row = QHBoxLayout()
        account_row.addWidget(
            QLabel(QCoreApplication.translate("ReconciliationItem", "Account:"))
        )
        account_combo = QComboBox()
        account_row.addWidget(account_combo, 1)
        layout.addLayout(account_row)

        form_row = QHBoxLayout()
        form_row.addWidget(
            QLabel(
                QCoreApplication.translate(
                    "ReconciliationItem", "Statement date:"
                )
            )
        )
        date_edit = QDateEdit()
        date_edit.setCalendarPopup(True)
        date_edit.setDisplayFormat("yyyy-MM-dd")
        date_edit.setDate(QDate.currentDate())
        form_row.addWidget(date_edit)
        form_row.addSpacing(16)
        form_row.addWidget(
            QLabel(
                QCoreApplication.translate(
                    "ReconciliationItem", "Statement balance:"
                )
            )
        )
        balance_edit = QLineEdit()
        balance_edit.setObjectName("balance_edit")
        balance_edit.setPlaceholderText("0.00")
        form_row.addWidget(balance_edit)
        form_row.addStretch()
        layout.addLayout(form_row)

        summary_row = QHBoxLayout()
        beginning_label = QLabel()
        beginning_label.setObjectName("beginning_label")
        cleared_label = QLabel()
        cleared_label.setObjectName("cleared_label")
        difference_label = QLabel()
        difference_label.setObjectName("difference_label")
        self._beginning_label = beginning_label
        self._cleared_label = cleared_label
        self._difference_label = difference_label
        summary_row.addWidget(beginning_label)
        summary_row.addSpacing(16)
        summary_row.addWidget(cleared_label)
        summary_row.addSpacing(16)
        summary_row.addWidget(difference_label)
        summary_row.addStretch()
        layout.addLayout(summary_row)

        message_label = QLabel()
        message_label.setObjectName("message_label")
        layout.addWidget(message_label)

        table = ReconciliationTable()
        layout.addWidget(table, 1)

        button_row = QHBoxLayout()
        start_button = QPushButton(
            QCoreApplication.translate(
                "ReconciliationItem", "Start Reconciliation"
            )
        )
        start_button.setObjectName("start_reconciliation_button")
        save_button = QPushButton(
            QCoreApplication.translate("ReconciliationItem", "Save Progress")
        )
        save_button.setObjectName("save_reconciliation_button")
        finish_button = QPushButton(
            QCoreApplication.translate(
                "ReconciliationItem", "Finish Reconciliation"
            )
        )
        finish_button.setObjectName("finish_reconciliation_button")
        delete_button = QPushButton(
            QCoreApplication.translate(
                "ReconciliationItem", "Delete Reconciliation..."
            )
        )
        delete_button.setObjectName("delete_reconciliation_button")
        attach_button = QPushButton(
            QCoreApplication.translate(
                "ReconciliationItem", "Attach Statement..."
            )
        )
        attach_button.setObjectName("attach_statement_button")
        view_statement_button = QPushButton(
            QCoreApplication.translate(
                "ReconciliationItem", "View Statement"
            )
        )
        view_statement_button.setObjectName("view_statement_button")
        button_row.addWidget(start_button)
        button_row.addWidget(save_button)
        button_row.addWidget(finish_button)
        button_row.addWidget(delete_button)
        button_row.addStretch()
        button_row.addWidget(attach_button)
        button_row.addWidget(view_statement_button)
        layout.addLayout(button_row)

        layout.addWidget(
            QLabel(
                QCoreApplication.translate(
                    "ReconciliationItem", "Completed reconciliations:"
                )
            )
        )
        history_list = QListWidget()
        history_list.setMaximumHeight(120)
        layout.addWidget(history_list)

        for account in fetch_accounts():
            account_combo.addItem(account.label, account.id)

        # State for the currently loaded account/reconciliation.
        current_account_id: int | None = None
        current_reconciliation_id: int | None = None
        current_locked = False

        def selected_account_id() -> int | None:
            data = account_combo.currentData()
            return data if isinstance(data, int) else None

        def selected_date() -> date:
            return qdate_to_date(date_edit.date())

        def parse_balance() -> Decimal | None:
            text = balance_edit.text().strip()
            if not text:
                return Decimal(0)
            return parse_money(text)

        def set_message(text: str) -> None:
            message_label.setText(text)

        def update_summary(view: ReconciliationView | None) -> None:
            if view is None:
                beginning_label.setText("")
                cleared_label.setText("")
                difference_label.setText("")
                return
            beginning_label.setText(
                format_placeholders(
                    QCoreApplication.translate(
                        "ReconciliationItem", "Beginning: %1"
                    ),
                    f"{view.beginning_balance:,.2f}",
                )
            )
            cleared_label.setText(
                format_placeholders(
                    QCoreApplication.translate(
                        "ReconciliationItem", "Cleared: %1"
                    ),
                    f"{view.cleared_balance:,.2f}",
                )
            )
            difference_label.setText(
                format_placeholders(
                    QCoreApplication.translate(
                        "ReconciliationItem", "Difference: %1"
                    ),
                    f"{view.difference:,.2f}",
                )
            )

        def refresh_history(account_id: int) -> None:
            history_list.clear()
            for record in fetch_reconciliations(
                account_id, status=ReconciliationStatus.COMPLETED
            ):
                text = (
                    f"{record.statement_date.isoformat()} — "
                    f"{record.statement_balance:,.2f}"
                )
                if record.has_attachment:
                    text = f"{text} {PAPERCLIP_SYMBOL}"
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, record.id)
                history_list.addItem(item)

        def refresh_attachment_button() -> None:
            if current_reconciliation_id is None:
                view_statement_button.setEnabled(False)
                return
            attachments = fetch_reconciliation_attachments(
                current_reconciliation_id
            )
            view_statement_button.setEnabled(bool(attachments))

        def reload_view() -> None:
            if current_account_id is None:
                table.load_entries([])
                update_summary(None)
                return
            if current_reconciliation_id is not None:
                view = fetch_reconciliation_view(
                    current_account_id,
                    reconciliation_id=current_reconciliation_id,
                )
            else:
                view = fetch_reconciliation_view(
                    current_account_id,
                    reconciliation_id=None,
                    statement_date=selected_date(),
                    statement_balance=parse_balance() or Decimal(0),
                )
            table.load_entries(view.entries)
            update_summary(view)
            finish_button.setEnabled(
                current_reconciliation_id is not None
                and not current_locked
                and view.difference == Decimal(0)
            )
            refresh_attachment_button()

        def load_account() -> None:
            nonlocal current_account_id, current_reconciliation_id
            nonlocal current_locked
            account_id = selected_account_id()
            if account_id is None:
                current_account_id = None
                current_reconciliation_id = None
                current_locked = False
                table.load_entries([])
                update_summary(None)
                history_list.clear()
                for button in (
                    start_button,
                    save_button,
                    finish_button,
                    delete_button,
                    attach_button,
                    view_statement_button,
                ):
                    button.setEnabled(False)
                date_edit.setEnabled(False)
                balance_edit.setEnabled(False)
                table.set_interactive(False)
                set_message("")
                return

            current_account_id = account_id
            self._saved_account_id = account_id
            set_setting(_KEY_VIEW, {"account_id": account_id})
            account = fetch_account(account_id)
            current_locked = bool(account.locked) if account is not None else False

            in_progress = fetch_in_progress_reconciliation(account_id)
            if in_progress is not None:
                current_reconciliation_id = in_progress.id
                date_edit.blockSignals(True)
                date_edit.setDate(
                    QDate(
                        in_progress.statement_date.year,
                        in_progress.statement_date.month,
                        in_progress.statement_date.day,
                    )
                )
                date_edit.blockSignals(False)
                balance_edit.blockSignals(True)
                balance_edit.setText(
                    f"{in_progress.statement_balance:,.2f}"
                )
                balance_edit.blockSignals(False)
            else:
                current_reconciliation_id = None
                date_edit.blockSignals(True)
                date_edit.setDate(QDate.currentDate())
                date_edit.blockSignals(False)
                balance_edit.blockSignals(True)
                balance_edit.clear()
                balance_edit.blockSignals(False)

            date_edit.setEnabled(not current_locked)
            balance_edit.setEnabled(not current_locked)
            start_button.setEnabled(
                current_reconciliation_id is None and not current_locked
            )
            save_button.setEnabled(
                current_reconciliation_id is not None and not current_locked
            )
            finish_button.setEnabled(False)
            delete_button.setEnabled(current_reconciliation_id is not None)
            attach_button.setEnabled(
                current_reconciliation_id is not None and not current_locked
            )
            table.set_interactive(
                current_reconciliation_id is not None and not current_locked
            )
            reload_view()
            refresh_history(account_id)
            if current_locked:
                set_message(
                    QCoreApplication.translate(
                        "ReconciliationItem",
                        "Locked accounts cannot be reconciled.",
                    )
                )
            else:
                set_message("")

        def persist_fields() -> bool:
            if current_reconciliation_id is None:
                return True
            balance = parse_balance()
            if balance is None:
                QMessageBox.warning(
                    container,
                    QCoreApplication.translate(
                        "ReconciliationItem", "Reconciliation"
                    ),
                    QCoreApplication.translate(
                        "ReconciliationItem",
                        "Enter a valid statement balance.",
                    ),
                )
                return False
            try:
                update_reconciliation(
                    current_reconciliation_id, selected_date(), balance
                )
            except ValueError as exc:
                QMessageBox.warning(
                    container,
                    QCoreApplication.translate(
                        "ReconciliationItem", "Reconciliation"
                    ),
                    describe_error(exc),
                )
                return False
            return True

        def on_date_or_balance_changed() -> None:
            if (
                current_reconciliation_id is not None
                and not current_locked
                and not persist_fields()
            ):
                return
            reload_view()

        def start() -> None:
            account_id = selected_account_id()
            if account_id is None:
                return
            balance = parse_balance()
            if balance is None:
                QMessageBox.warning(
                    container,
                    QCoreApplication.translate(
                        "ReconciliationItem", "Reconciliation"
                    ),
                    QCoreApplication.translate(
                        "ReconciliationItem",
                        "Enter a valid statement balance.",
                    ),
                )
                return
            try:
                start_reconciliation(account_id, selected_date(), balance)
            except ValueError as exc:
                QMessageBox.warning(
                    container,
                    QCoreApplication.translate(
                        "ReconciliationItem", "Reconciliation"
                    ),
                    describe_error(exc),
                )
                return
            load_account()

        def save_progress() -> None:
            if not persist_fields():
                return
            reload_view()
            set_message(
                QCoreApplication.translate(
                    "ReconciliationItem", "Progress saved."
                )
            )

        def finish() -> None:
            if current_reconciliation_id is None:
                return
            if not persist_fields():
                return
            answer = QMessageBox.question(
                container,
                QCoreApplication.translate(
                    "ReconciliationItem", "Finish Reconciliation"
                ),
                QCoreApplication.translate(
                    "ReconciliationItem",
                    "Finish this reconciliation? The selected entries will "
                    "be marked reconciled and locked.",
                ),
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            try:
                finish_reconciliation(current_reconciliation_id)
            except ValueError as exc:
                QMessageBox.warning(
                    container,
                    QCoreApplication.translate(
                        "ReconciliationItem", "Reconciliation"
                    ),
                    describe_error(exc),
                )
                return
            load_account()
            set_message(
                QCoreApplication.translate(
                    "ReconciliationItem", "Reconciliation completed."
                )
            )

        def delete_current() -> None:
            if current_reconciliation_id is None:
                return
            answer = QMessageBox.question(
                container,
                QCoreApplication.translate(
                    "ReconciliationItem", "Abandon Reconciliation"
                ),
                QCoreApplication.translate(
                    "ReconciliationItem",
                    "Abandon this reconciliation? No entries will be changed.",
                ),
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            try:
                delete_reconciliation(current_reconciliation_id)
            except ValueError as exc:
                QMessageBox.warning(
                    container,
                    QCoreApplication.translate(
                        "ReconciliationItem", "Reconciliation"
                    ),
                    describe_error(exc),
                )
                return
            load_account()

        def attach_statement(reconciliation_id: int) -> None:
            path, _ = QFileDialog.getOpenFileName(
                container,
                QCoreApplication.translate(
                    "ReconciliationItem", "Attach Statement"
                ),
                "",
                QCoreApplication.translate(
                    "ReconciliationItem", "All files (*)"
                ),
            )
            if not path:
                return
            try:
                content = Path(path).read_bytes()
            except OSError as exc:
                QMessageBox.warning(
                    container,
                    QCoreApplication.translate(
                        "ReconciliationItem", "Attach Statement"
                    ),
                    format_placeholders(
                        QCoreApplication.translate(
                            "ReconciliationItem",
                            "Could not read file:\n%1",
                        ),
                        exc,
                    ),
                )
                return
            mime_type, _ = mimetypes.guess_type(path)
            try:
                add_reconciliation_attachment(
                    reconciliation_id,
                    Path(path).name,
                    content,
                    mime_type or "application/octet-stream",
                )
            except ValueError as exc:
                QMessageBox.warning(
                    container,
                    QCoreApplication.translate(
                        "ReconciliationItem", "Attach Statement"
                    ),
                    describe_error(exc),
                )
                return
            if current_account_id is not None:
                refresh_history(current_account_id)
            refresh_attachment_button()
            set_message(
                QCoreApplication.translate(
                    "ReconciliationItem", "Statement attached."
                )
            )

        def view_statement(reconciliation_id: int) -> None:
            attachments = fetch_reconciliation_attachments(reconciliation_id)
            if not attachments:
                return
            content = fetch_attachment_content(attachments[0].id)
            if content is None:
                return
            title, data = content
            open_attachment_file(title, data)

        def on_entry_toggled(entry_id: int, selected: bool) -> None:
            if (
                current_reconciliation_id is None
                or current_locked
            ):
                return
            try:
                set_reconciliation_entry(
                    current_reconciliation_id, entry_id, selected
                )
            except ValueError as exc:
                QMessageBox.warning(
                    container,
                    QCoreApplication.translate(
                        "ReconciliationItem", "Reconciliation"
                    ),
                    describe_error(exc),
                )
                return
            reload_view()

        def show_history_menu(pos) -> None:
            item = history_list.itemAt(pos)
            if item is None:
                return
            reconciliation_id = item.data(Qt.ItemDataRole.UserRole)
            if not isinstance(reconciliation_id, int):
                return
            menu = QMenu(history_list)
            view_action = menu.addAction(
                QCoreApplication.translate(
                    "ReconciliationItem", "View Statement"
                )
            )
            view_action.setObjectName("view_statement_action")
            view_action.setEnabled(
                bool(fetch_reconciliation_attachments(reconciliation_id))
            )
            attach_action = menu.addAction(
                QCoreApplication.translate(
                    "ReconciliationItem", "Attach Statement..."
                )
            )
            attach_action.setObjectName("attach_statement_action")
            menu.addSeparator()
            delete_action = menu.addAction(
                QCoreApplication.translate(
                    "ReconciliationItem", "Delete Reconciliation..."
                )
            )
            delete_action.setObjectName("delete_history_action")
            view_action.triggered.connect(
                lambda checked=False, rid=reconciliation_id: view_statement(rid)
            )
            attach_action.triggered.connect(
                lambda checked=False, rid=reconciliation_id: attach_statement(rid)
            )
            delete_action.triggered.connect(
                lambda checked=False, rid=reconciliation_id: delete_history(rid)
            )
            menu.exec(history_list.viewport().mapToGlobal(pos))

        def delete_history(reconciliation_id: int) -> None:
            answer = QMessageBox.question(
                container,
                QCoreApplication.translate(
                    "ReconciliationItem", "Delete Reconciliation"
                ),
                QCoreApplication.translate(
                    "ReconciliationItem",
                    "Delete this reconciliation? Reconciled entries will "
                    "revert to their previous cleared status.",
                ),
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            try:
                delete_reconciliation(reconciliation_id)
            except ValueError as exc:
                QMessageBox.warning(
                    container,
                    QCoreApplication.translate(
                        "ReconciliationItem", "Reconciliation"
                    ),
                    describe_error(exc),
                )
                return
            load_account()

        account_combo.currentIndexChanged.connect(
            lambda _index: load_account()
        )
        date_edit.dateChanged.connect(
            lambda _date: on_date_or_balance_changed()
        )
        balance_edit.editingFinished.connect(on_date_or_balance_changed)
        table.entry_toggled.connect(on_entry_toggled)
        start_button.clicked.connect(start)
        save_button.clicked.connect(save_progress)
        finish_button.clicked.connect(finish)
        delete_button.clicked.connect(delete_current)
        attach_button.clicked.connect(
            lambda: current_reconciliation_id is not None
            and attach_statement(current_reconciliation_id)
        )
        view_statement_button.clicked.connect(
            lambda: current_reconciliation_id is not None
            and view_statement(current_reconciliation_id)
        )
        history_list.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )
        history_list.customContextMenuRequested.connect(show_history_menu)

        # Restore the last selected account, or start with the first one.
        saved_account_id = self._saved_account_id
        if saved_account_id is None:
            persisted = get_setting(_KEY_VIEW)
            if persisted is not None and "account_id" in persisted:
                saved_account_id = int(persisted["account_id"])
                self._saved_account_id = saved_account_id
        if saved_account_id is not None:
            index = account_combo.findData(saved_account_id)
            if index >= 0:
                account_combo.blockSignals(True)
                account_combo.setCurrentIndex(index)
                account_combo.blockSignals(False)

        load_account()
        return container
