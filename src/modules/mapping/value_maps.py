"""Operator, Vendor and Operator_Vendor values as the workspace maps show them.

Every filter, table, chart and report shows the canonical labels of the Operator Maps
and Vendor Maps (Campaigns follow the Campaign Maps, see ``column_names``). Modules
whose data keep the source spellings show the mapped values and, to filter, expand a
mapped selection to the source values it stands for. Only Preview Dataset shows the
source values as they are.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from src.modules.cdr_analysis.cdr_reporting import _normalise_operator_label, _normalise_vendor
from src.modules.mapping.mapping_order import dimension_order_key, split_vendor_operator, swap_operator_vendor, swap_operator_vendors, swap_vendor_operator

# The kind of value each filter field holds.
FIELD_KINDS = {
    'operator': 'operator', 'operators': 'operator',
    'vendor': 'vendor', 'vendors_only': 'vendor',
    'operator_vendor': 'operator_vendor', 'operator_vendors': 'operator_vendor',
    'vendor_operator': 'vendor_operator', 'vendor_operators': 'vendor_operator',
}


def field_kind(field: str) -> str | None:
    """'operator', 'vendor' or 'operator_vendor' for a filter field, or None when it is not mapped."""
    key = ''.join(character for character in str(field or '').casefold() if character.isalnum() or character == '_')
    return FIELD_KINDS.get(key)


class ValueMapper:
    """Maps source Operator, Vendor and Operator_Vendor values to their canonical labels."""

    def __init__(self, operator_mappings: dict[str, str] | None = None, vendor_mappings: dict[str, str] | None = None,
                 operator_groups: list[dict[str, Any]] | None = None, vendor_groups: list[dict[str, Any]] | None = None) -> None:
        self.operator_mappings = {str(key).strip().casefold(): str(value) for key, value in (operator_mappings or {}).items()}
        self.vendor_mappings = {str(key).strip().casefold(): str(value) for key, value in (vendor_mappings or {}).items()}
        self.operator_groups = list(operator_groups or [])
        self.vendor_groups = list(vendor_groups or [])
        # The operators the Operator Maps exclude (their labels and the names of the CDRs they stand for): no list offers them.
        from src.modules.mapping.operator_roles import excluded_operators
        self.excluded_operators = {name.casefold() for name in excluded_operators(self.operator_groups)}
        # (Each value mapped, ordered and swapped once per mapper: a page maps the same values for each of its CDRs, Scoring
        # thousands of times per visit, ticket #244.)
        self._mapped: dict[tuple[str | None, Any], Any] = {}
        self._order_keys: dict[tuple[str, Any], Any] = {}
        self._swapped: dict[Any, str] = {}

    @classmethod
    def from_settings(cls, settings: dict[str, Any]) -> 'ValueMapper':
        return cls(settings.get('operator_mappings'), settings.get('vendor_mappings'),
                   settings.get('operator_mapping_groups'), settings.get('vendor_mapping_groups'))

    @classmethod
    def from_repository(cls, repository: Any) -> 'ValueMapper':
        return cls.from_settings(repository.chart_mapping_settings())

    def map(self, kind: str | None, value: Any) -> Any:
        """The canonical label of one value; blanks and unmapped kinds stay as they are."""
        if value is None or not str(value).strip() or kind is None:
            return value
        try:
            return self._mapped[kind, value]
        except KeyError:
            pass
        except TypeError:
            return self._map(kind, value)
        mapped = self._mapped[kind, value] = self._map(kind, value)
        return mapped

    def _map(self, kind: str, value: Any) -> Any:
        if kind == 'operator':
            return _normalise_operator_label(value, self.operator_mappings)
        if kind == 'vendor_operator':
            vendor, operator = split_vendor_operator(value, self.operator_groups)
            operator = _normalise_operator_label(operator, self.operator_mappings)
            if not vendor:
                return f'{operator} - All'
            # The whole Vendor is one label (Ericsson (Mixed)), never an Operator_Vendor value.
            return f'{_normalise_operator_label(vendor, self.vendor_mappings)}_{operator}'
        if kind == 'vendor' and not re.search(r'\s+- All(?: Vendors)?$', str(value).strip(), flags=re.IGNORECASE):
            # The Vendor alone is one label, never split as an Operator_Vendor value (Operator "VF" with Vendor "Mixed").
            return _normalise_operator_label(value, self.vendor_mappings)
        return _normalise_vendor(value, self.operator_mappings, self.vendor_mappings)

    def vendor_operators(self, operator_vendors: Iterable[Any]) -> list[str]:
        """The Vendor_Operator values of some Operator_Vendor values (the same identities the other way round)."""
        values = [value for value in operator_vendors if value is not None and str(value).strip()]
        try:
            new = [value for value in dict.fromkeys(values) if value not in self._swapped]
        except TypeError:  # (a value that cannot be a key)
            return swap_operator_vendors(values, self.operator_groups)
        if new:
            self._swapped.update(zip(new, swap_operator_vendors(new, self.operator_groups)))
        return [self._swapped[value] for value in values]

    def operator_vendors(self, vendor_operators: Iterable[Any]) -> list[str]:
        """The Operator_Vendor values a Vendor_Operator selection stands for."""
        return [swap_vendor_operator(value, self.operator_groups) for value in vendor_operators
                if value is not None and str(value).strip()]

    def excludes_operator(self, *names: Any) -> bool:
        """Whether one of the names of an Operator (its label or a name of the CDRs) is an operator the Operator Maps
        exclude."""
        return bool(self.excluded_operators) and any(
            str(name).strip().casefold() in self.excluded_operators for name in names if name is not None)

    def excluded_value(self, kind: str | None, value: Any, names: Iterable[str] | None = None) -> bool:
        """Whether a mapped Operator, Operator_Vendor or Vendor_Operator value is (or belongs to) an excluded operator, or
        to one of ``names`` when given (such as the operators out of scope in the NR Mode of a CDR)."""
        excluded = self.excluded_operators if names is None else {str(name).strip().casefold() for name in names}
        if not excluded or value is None:
            return False
        text = str(value).strip().casefold()
        if kind == 'operator':
            return text in excluded
        if kind == 'operator_vendor':
            return any(text == name or text.startswith(f'{name} - all') or text.startswith(f'{name}_') for name in excluded)
        if kind == 'vendor_operator':
            return any(text == name or text.startswith(f'{name} - all') or text.endswith(f'_{name}') for name in excluded)
        return False

    def values(self, kind: str | None, values: Iterable[Any]) -> list[Any]:
        """The distinct mapped values in the order of the Operator and Vendor Maps (see ``mapping_order``), without the
        operators the Operator Maps exclude."""
        mapped = list(dict.fromkeys(self.map(kind, value) for value in values if value is not None and str(value).strip()))
        if kind is None:
            return mapped
        mapped = [value for value in mapped if not self.excluded_value(kind, value)]
        return sorted(mapped, key=lambda value: self._order_key(kind, value))

    def _order_key(self, kind: str, value: Any) -> Any:
        try:
            return self._order_keys[kind, value]
        except KeyError:
            key = self._order_keys[kind, value] = dimension_order_key(kind, value, self.operator_groups, self.vendor_groups)
            return key
        except TypeError:
            return dimension_order_key(kind, value, self.operator_groups, self.vendor_groups)

    def expand(self, kind: str | None, selected: Iterable[Any], source_values: Iterable[Any]) -> list[Any]:
        """The source values a mapped selection stands for (the selection itself is kept too); a pattern (VF*) stands for
        those whose value or label it takes (-Lebara: every one but Lebara)."""
        from src.modules.cdr.value_patterns import ValueSet

        wanted = ValueSet(value for value in selected if value is not None)
        if kind is None or not wanted:
            return list(selected)
        expanded = [value for value in source_values if wanted.accepts([value, self.map(kind, value)])]
        return list(dict.fromkeys([*expanded, *selected]))

    def _aliases(self, mappings: dict[str, str]) -> dict[str, list[str]]:
        aliases: dict[str, list[str]] = {}
        for alias, canonical in mappings.items():
            aliases.setdefault(canonical.casefold(), [canonical]).append(alias)
        return aliases

    def sources(self, kind: str | None, selected: Iterable[Any]) -> list[str]:
        """Every spelling a mapped selection stands for, from the maps alone (no data is read).

        Operator_Vendor combines the spellings of its Operator and of its Vendor, and
        "<Operator> - All" those of its Operator.
        """
        selected = [str(value).strip() for value in selected if value is not None and str(value).strip()]
        if kind is None:
            return selected
        operators = self._aliases(self.operator_mappings)
        vendors = self._aliases(self.vendor_mappings)
        result = list(selected)
        for value in selected:
            if kind == 'operator':
                result.extend(operators.get(value.casefold(), []))
                continue
            all_vendors = re.match(r'^(.*?)\s+- All(?: Vendors)?$', value, flags=re.IGNORECASE)
            if all_vendors:
                result.extend(f'{alias} - All' for alias in operators.get(all_vendors.group(1).casefold(), []))
                continue
            if kind == 'vendor':
                result.extend(vendors.get(value.casefold(), []))
                continue
            for index, character in enumerate(value):
                operator, vendor = value[:index], value[index + 1:]
                if character == '_' and operator.casefold() in operators and vendor:
                    result.extend(f'{operator_alias}_{vendor_alias}' for operator_alias in operators[operator.casefold()]
                                  for vendor_alias in vendors.get(vendor.casefold(), [vendor]))
        return list(dict.fromkeys(result))
