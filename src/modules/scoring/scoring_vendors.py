"""Vendor identities for scoring, leaving persisted CDR identities unchanged."""
from __future__ import annotations

import copy
import re
from collections.abc import Iterable
from typing import Any

from src.modules.cdr.column_names import column_identity, vendor_only_value


def plain_copy(value: Any) -> Any:
    """A copy of a result or a part of it (JSON: dicts, lists and plain values), as copy.deepcopy makes it and several
    times faster; anything else is copied by copy.deepcopy."""
    kind = type(value)
    if kind is dict:
        return {key: plain_copy(item) for key, item in value.items()}
    if kind is list:
        return [plain_copy(item) for item in value]
    if value is None or kind in (str, int, float, bool):
        return value
    return copy.deepcopy(value)


def scoring_vendor_name(value: object, operators: Iterable[object] = ()) -> str:
    """Remove known operator prefixes, including operator names with underscores."""
    text = re.sub(r'\s+- All(?: Vendors)?$', '', '' if value is None else str(value).strip(), flags=re.IGNORECASE)
    names = sorted({str(operator).strip() for operator in operators if operator}, key=len, reverse=True)
    if text.casefold() in {name.casefold() for name in names}:
        return text
    for name in names:
        prefix = f'{name}_'
        if text.casefold().startswith(prefix.casefold()):
            return text[len(prefix):]
    for name in names:
        stripped = vendor_only_value(text, name)
        if stripped != text:
            return stripped
    return text


def scoring_vendor_group(value: object, operators: Iterable[object]) -> str:
    """Label operators without an assigned vendor as All in vendor aggregation."""
    operators = list(operators)
    name = scoring_vendor_name(value, operators)
    if not name or name.casefold() in {str(operator).strip().casefold() for operator in operators if operator}:
        return 'All'
    return name


def scoring_vendor_names(values: Iterable[object], operators: Iterable[object]) -> list[str]:
    """List actual vendors, excluding CDR operator-only fallback identities."""
    operators = list(operators)
    operator_identities = {str(name).strip().casefold() for name in operators if name}
    return sorted({
        name for value in values
        if (name := scoring_vendor_name(value, operators))
        and name.casefold() not in operator_identities
    }, key=str.casefold)


def scoring_vendor_operators(catalogues: dict, groups: list[dict] | None = None) -> list[str]:
    """Collect catalogue operators and configured aliases without reading CDR rows."""
    names = [name for catalogue in catalogues.values() for name in catalogue.get('operators', [])]
    for group in groups or []:
        names.extend([group.get('canonical', ''), *(group.get('aliases') or [])])
    return names


def normalize_scoring_vendor_result(result: dict[str, Any], groups: list[dict] | None = None, *,
                                    shared: Iterable[str] = ()) -> dict[str, Any]:
    """Copy saved result rows for consistent vendor labels in web and exports. ``shared``: the parts of the result given
    as they are instead of copied (for whom only reads them)."""
    normalized = {key: value if key in shared else plain_copy(value) for key, value in result.items()}
    operators = scoring_vendor_operators({}, groups)
    # (The same few columns and vendors in every row: each worked out once.)
    identities: dict[Any, str] = {}
    labels: dict[str, str] = {}

    def identity(key: Any) -> str:
        found = identities.get(key)
        if found is None:
            found = identities[key] = column_identity(key)
        return found
    for rows in normalized.values():
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    operators.extend(value for key, value in row.items() if identity(key) == 'operator' and value)
    for rows in normalized.values():
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    for key, value in row.items():
                        if identity(key) == 'vendor' and value is not None:
                            name = str(value)
                            if name not in labels:
                                labels[name] = scoring_vendor_group(value, operators)
                            row[key] = labels[name]
    return normalized
