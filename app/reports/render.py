"""Render a report template and its data into a PDF.

The reporting engine prepends a generated ``#let data = ...`` binding to the
user's Typst template source, built from the report's payload, and compiles
the result to PDF bytes. The payload is rendered as Typst literals directly:
Typst arrays use parentheses and its null is ``none``, so a small serializer
maps Python values to Typst syntax.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import typst


class RenderError(Exception):
    """Raised when a report template fails to compile.

    The message is the Typst compiler's error message, suitable for showing
    to the user.
    """


def _typst_string(value: str) -> str:
    """Render a Python string as a Typst string literal, escaping as needed."""
    escaped: list[str] = []
    for char in value:
        if char == '"':
            escaped.append('\\"')
        elif char == "\\":
            escaped.append("\\\\")
        elif char == "\n":
            escaped.append("\\n")
        elif char == "\t":
            escaped.append("\\t")
        elif char == "\r":
            escaped.append("\\r")
        else:
            escaped.append(char)
    return '"' + "".join(escaped) + '"'


def _typst_list(items: list[Any] | tuple[Any, ...]) -> str:
    """Render a Python list as a Typst array.

    An empty array is ``()``; a single-element array needs a trailing comma
    to distinguish it from a parenthesized expression.
    """
    if not items:
        return "()"
    parts = [_typst_value(item) for item in items]
    if len(parts) == 1:
        return f"({parts[0]},)"
    return "(" + ", ".join(parts) + ")"


def _typst_dict(mapping: Mapping[str, Any]) -> str:
    """Render a Python dict as a Typst dictionary with identifier keys."""
    parts = [f"{key}: {_typst_value(val)}" for key, val in mapping.items()]
    return "(" + ", ".join(parts) + ")"


def _typst_value(value: Any) -> str:
    """Render a Python value as a Typst literal.

    Only JSON-like values are supported: None, bool, int, float, str, list,
    tuple, and dict. Anything else raises TypeError so a non-serializable
    payload fails loudly rather than producing a broken template.
    """
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return _typst_string(value)
    if isinstance(value, (list, tuple)):
        return _typst_list(value)
    if isinstance(value, Mapping):
        return _typst_dict(value)
    raise TypeError(f"cannot render {type(value).__name__} as a Typst value")


def _build_source(template_source: str, payload: Mapping[str, Any]) -> str:
    """Prepend the ``#let data = ...`` binding to the template source."""
    return f"#let data = {_typst_value(payload)}\n{template_source}"


def render_report(template_source: str, payload: Mapping[str, Any]) -> bytes:
    """Compile *template_source* with *payload* bound to ``data`` into PDF bytes.

    The template receives the payload as a Typst dictionary named ``data``.
    System fonts are ignored so compilation uses Typst's embedded fonts and
    renders consistently across machines. A Typst compile error is raised as
    RenderError carrying the compiler's message; a payload value that cannot
    be rendered as a Typst literal raises TypeError.
    """
    source = _build_source(template_source, payload)
    try:
        result = typst.compile(source.encode("utf-8"), ignore_system_fonts=True)
    except typst.TypstError as exc:
        raise RenderError(exc.message) from exc
    if not isinstance(result, bytes):
        raise RenderError("Typst compilation did not produce a PDF")
    return result
