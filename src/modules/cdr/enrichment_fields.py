"""The fields other sources add to the tests of a CDR after it is processed (enrichment), apart from its own fields.

The TMA Logs (``TMA_``), the Smart Orchestrator Logs (``SO_``) and the CA Appendix (``CA_``) write, in the background,
fields of their own in the CDRs whose tests they have (see tma_logs, smart_orchestrator.cdr_fields, ca_appendix). They
are not what the CDR measured: what is identified by the fields of a CDR (a Saved Scoring, the Scoring History) leaves
them out, so enriching the CDRs never makes their scorings outdated nor their history indexed again. What reads them
(the GAP by core node) keeps an identity of its own.
"""
from __future__ import annotations

from typing import Iterable

ENRICHMENT_PREFIXES = ('TMA_', 'SO_', 'CA_')


def is_enrichment_field(column: object) -> bool:
    return str(column or '').startswith(ENRICHMENT_PREFIXES)


def without_enrichment(columns: Iterable[object]) -> list[str]:
    """The columns of a CDR that are its own (the enrichment fields left out)."""
    return [str(column) for column in columns if not is_enrichment_field(column)]
