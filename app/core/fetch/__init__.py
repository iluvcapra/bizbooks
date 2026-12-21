"""Read-only queries that back the detail views."""

from __future__ import annotations

from app.core.fetch.accounts import (
    AccountMenuItem,
    AccountRow,
    fetch_account,
    fetch_account_by_bank_ids,
    fetch_account_lookup,
    fetch_account_rows,
    fetch_accounts,
    fetch_deletable_account_ids,
)
from app.core.fetch.contacts import (
    ContactRow,
    fetch_contact,
    fetch_contacts,
)
from app.core.fetch.entries import (
    EntryRow,
    fetch_entries,
)
from app.core.fetch.import_rules import (
    ImportRuleRow,
    RuleCandidateRow,
    fetch_import_rule,
    fetch_import_rules,
    fetch_rule_candidates,
)
from app.core.fetch.imports import (
    ImportedRow,
    ImportRunRow,
    MatchCandidate,
    fetch_imported_record,
    fetch_imported_rows,
    fetch_last_import_run,
    fetch_match_candidates,
    fetch_matched_entry_ids,
    fetch_pending_review_count,
)
from app.core.fetch.receipts import (
    ReceiptContent,
    ReceiptRow,
    fetch_pending_receipt_count,
    fetch_receipt,
    fetch_receipt_content,
    fetch_receipt_match_candidates,
    fetch_receipts,
)
from app.core.fetch.report_templates import (
    ReportTemplateRow,
    fetch_report_template,
    fetch_report_templates,
)
from app.core.fetch.transactions import (
    LedgerEntry,
    LedgerTransaction,
    TransactionEntryRow,
    fetch_ledger_transactions,
    fetch_transaction_date,
    fetch_transaction_entries,
    fetch_transaction_ids_with_attachments,
    fetch_unbalanced_transaction_count,
)

__all__ = [
    "AccountMenuItem",
    "AccountRow",
    "ContactRow",
    "EntryRow",
    "ImportRuleRow",
    "ImportRunRow",
    "ImportedRow",
    "LedgerEntry",
    "LedgerTransaction",
    "MatchCandidate",
    "ReceiptContent",
    "ReceiptRow",
    "ReportTemplateRow",
    "RuleCandidateRow",
    "TransactionEntryRow",
    "fetch_account",
    "fetch_account_by_bank_ids",
    "fetch_account_lookup",
    "fetch_account_rows",
    "fetch_accounts",
    "fetch_contact",
    "fetch_contacts",
    "fetch_deletable_account_ids",
    "fetch_entries",
    "fetch_import_rule",
    "fetch_import_rules",
    "fetch_imported_record",
    "fetch_imported_rows",
    "fetch_last_import_run",
    "fetch_ledger_transactions",
    "fetch_match_candidates",
    "fetch_matched_entry_ids",
    "fetch_pending_receipt_count",
    "fetch_pending_review_count",
    "fetch_receipt",
    "fetch_receipt_content",
    "fetch_receipt_match_candidates",
    "fetch_receipts",
    "fetch_report_template",
    "fetch_report_templates",
    "fetch_rule_candidates",
    "fetch_transaction_date",
    "fetch_transaction_entries",
    "fetch_transaction_ids_with_attachments",
    "fetch_unbalanced_transaction_count",
]
