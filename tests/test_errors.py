"""Tests for core errors and their presentation-layer translation."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.errors import CoreError, ErrorCode
from app.errors import describe_error


def test_core_error_is_a_developer_diagnostic():
    exc = CoreError(ErrorCode.ACCOUNT_NOT_FOUND, 7)
    assert isinstance(exc, ValueError)
    assert exc.code is ErrorCode.ACCOUNT_NOT_FOUND
    assert exc.params == (7,)
    assert str(exc) == "ACCOUNT_NOT_FOUND(7)"


def test_core_error_without_params():
    exc = CoreError(ErrorCode.ACCOUNT_NAME_REQUIRED)
    assert exc.params == ()
    assert str(exc) == "ACCOUNT_NAME_REQUIRED"


@pytest.mark.parametrize("code", list(ErrorCode))
def test_every_error_code_has_presentation_text(code):
    exc = CoreError(code, 1, 2, 3)
    text = describe_error(exc)
    assert text
    assert text != str(exc)


def test_describe_error_formats_params():
    assert (
        describe_error(CoreError(ErrorCode.ACCOUNT_NOT_FOUND, 7))
        == "Account 7 was not found"
    )
    assert (
        describe_error(
            CoreError(
                ErrorCode.RECONCILIATION_OUT_OF_BALANCE, Decimal("12.5")
            )
        )
        == "Reconciliation is out of balance by 12.50"
    )


def test_describe_error_falls_back_for_plain_value_error():
    assert describe_error(ValueError("boom")) == "boom"
