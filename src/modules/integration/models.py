"""The contract of the Integration API v1 (``schema: dta.handoff/v1``), as Pydantic models: FastAPI turns them into
the OpenAPI document handed to the owners of the tools.

One resource, the hand-off: a piece of work DT Analyzer hands to one tool (an analysis for GenBox, ETNA or ATAS; an
ad hoc drive test for AURA, ``kind = adhoc_test``). Its status says where it is (ready → claimed → done, or
cancelled); what the tool concluded is its ``outcome.verdict``. v1 only ever gains fields.
"""
from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

SCHEMA = 'dta.handoff/v1'


class Tool(str, Enum):
    genbox = 'genbox'
    etna = 'etna'
    atas = 'atas'
    spectre = 'spectre'
    aura = 'aura'


class Kind(str, Enum):
    analysis = 'analysis'
    adhoc_test = 'adhoc_test'


class Status(str, Enum):
    ready = 'ready'
    claimed = 'claimed'
    done = 'done'
    cancelled = 'cancelled'


class Verdict(str, Enum):
    rca_defined = 'rca_defined'
    forward = 'forward'
    inconclusive = 'inconclusive'
    completed = 'completed'


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Period(Strict):
    from_: str | None = Field(None, alias='from', description='First day, ISO 8601 (YYYY-MM-DD).')
    to: str | None = Field(None, description='Last day, ISO 8601 (YYYY-MM-DD).')
    model_config = ConfigDict(extra='forbid', populate_by_name=True)


class Scope(Strict):
    """What the hand-off is about: always a workspace, and optionally a campaign, NR mode, operator, region and period."""
    workspace: str = Field(..., description='Name of the workspace the hand-off reads; it decides the node that builds its files.')
    campaign: str | None = None
    nr_mode: str | None = Field(None, description='NSA or SA.')
    operator: str | None = Field(None, description='Operator code (never its name).')
    region: str | None = None
    period: Period | None = None


class HandoffFile(Strict):
    """A file of a hand-off: ``in`` files are built by DT Analyzer for the tool, ``out`` files are uploaded by the tool."""
    name: str = Field(..., examples=['nq_calls.parquet'])
    direction: str = Field(..., description='in: DT Analyzer gives it to the tool; out: the tool uploads it.', examples=['in'])
    rows: int | None = None
    size: int | None = None
    sha256: str | None = None
    url: str | None = Field(None, description='Signed link at the portal, valid until expires_at (in files only, once built).')
    expires_at: str | None = None
    dataset_id: int | None = Field(None, description='For an out file DT Analyzer processes (AURA cdrs.zip): its dataset.')


class RootCause(Strict):
    domain: str | None = Field(None, examples=['RAN'])
    category: str | None = None
    cause: str | None = None


class AdhocRequest(Strict):
    """What an inconclusive analysis asks AURA to drive again."""
    services: list[str] = Field(default_factory=list, examples=[['Data']])
    operators: list[str] = Field(default_factory=list, description='Operator codes.')
    area_file: str | None = Field(None, description='Name of a file of the hand-off with the area (GeoJSON).')
    repeat_tests: int | None = Field(None, description='How many of the hand-off tests to repeat.')


class Outcome(Strict):
    """What the tool concluded. ``verdict`` decides what DT Analyzer does next: nothing more (``rca_defined``,
    ``completed``), a child hand-off for ``forward_to`` (``forward``), or an ad hoc test for AURA (``inconclusive`` with
    ``request_adhoc``)."""
    verdict: Verdict
    summary: str | None = Field(None, max_length=4000)
    root_cause: RootCause | None = None
    golden_cluster_ref: str | None = None
    forward_to: Tool | None = Field(None, description='With verdict forward: the tool DT Analyzer opens the child for.')
    problem_type: str | None = Field(None, description='Problem type of the child hand-off.')
    request_adhoc: AdhocRequest | None = Field(None, description='With verdict inconclusive: DT Analyzer opens an ad hoc test for AURA.')
    join_ids: list[str] | None = Field(None, description='The tests (JOIN_ID) the outcome is about, when not all.')
    model_config = ConfigDict(extra='forbid', json_schema_extra={'examples': [
        {'verdict': 'rca_defined', 'summary': 'Coverage hole on the A1 at junction 12',
         'root_cause': {'domain': 'RAN', 'category': 'Coverage', 'cause': 'Missing neighbour'}},
        {'verdict': 'forward', 'forward_to': 'etna', 'problem_type': 'suspected_e2e', 'summary': 'Radio fine; failures after attach'},
        {'verdict': 'inconclusive', 'summary': 'Not enough logs',
         'request_adhoc': {'services': ['Data'], 'operators': ['OP-A'], 'area_file': 'area.geojson', 'repeat_tests': 37}},
        {'verdict': 'completed', 'summary': 'Ad hoc drive test done; CDRs uploaded as cdrs.zip'},
    ]})


_HANDOFF_EXAMPLE = {
    'schema': 'dta.handoff/v1', 'id': '01JF3Q8V6Y2K4M7N9P1R3S5T7V', 'chain_id': '01JF3Q8V6Y2K4M7N9P1R3S5T7A', 'parent_id': None,
    'tool': 'genbox', 'kind': 'analysis', 'problem_type': 'non_qualifier', 'status': 'ready',
    'scope': {'workspace': 'UK', 'campaign': '2026 Q4', 'nr_mode': 'NSA', 'operator': 'OP-A'},
    'description': 'Data NQ calls of OP-A in the North region',
    'files': [{'name': 'nq_calls.parquet', 'direction': 'in', 'rows': 412, 'size': 183552,
               'sha256': '9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08',
               'url': '/api/v1/integration/handoffs/01JF3Q8V6Y2K4M7N9P1R3S5T7V/files/nq_calls.parquet', 'expires_at': '2026-12-11T18:00:00+00:00'}],
    'outcome': None, 'claimed_by': None, 'case_url': 'https://genbox.example.com/cases/01JF3Q8V6Y2K4M7N9P1R3S5T7V', 'created_by': 'EUSER01', 'created_at': '2026-12-10T18:00:00+00:00',
    'updated_at': '2026-12-10T18:00:00+00:00', 'expires_at': '2026-12-24T18:00:00+00:00',
}


class Handoff(BaseModel):
    """The envelope of a hand-off."""
    schema_: str = Field(SCHEMA, alias='schema')
    id: str = Field(..., description='ULID, global: the portal routes by it.')
    chain_id: str
    parent_id: str | None = None
    tool: Tool
    kind: Kind
    problem_type: str | None = None
    status: Status
    scope: Scope
    description: str | None = None
    files: list[HandoffFile] = Field(default_factory=list)
    outcome: Outcome | None = None
    claimed_by: str | None = None
    case_url: str | None = Field(None, description='Where the case opens in the tool ("Open in <tool>"), from the deep-link template of its client.')
    created_by: str
    created_at: str
    updated_at: str
    expires_at: str | None = Field(None, description='A ready hand-off not claimed by then is cancelled (reason expired).')
    model_config = ConfigDict(populate_by_name=True, json_schema_extra={'examples': [_HANDOFF_EXAMPLE]})


class HandoffCreate(Strict):
    tool: Tool
    kind: Kind = Kind.analysis
    problem_type: str | None = None
    scope: Scope
    description: str | None = Field(None, max_length=4000)
    parent_id: str | None = Field(None, description='The hand-off this one continues (its chain).')
    join_ids: list[str] | None = Field(None, description='The tests (JOIN_ID) it is about; all of the scope when none.')
    request_adhoc: AdhocRequest | None = None
    model_config = ConfigDict(extra='forbid', json_schema_extra={'examples': [
        {'tool': 'genbox', 'kind': 'analysis', 'problem_type': 'non_qualifier',
         'scope': {'workspace': 'UK', 'campaign': '2026 Q4', 'nr_mode': 'NSA', 'operator': 'OP-A'},
         'description': 'Data NQ calls of OP-A in the North region', 'join_ids': ['J-000123', 'J-000124']},
        {'tool': 'aura', 'kind': 'adhoc_test', 'scope': {'workspace': 'UK', 'region': 'North'},
         'request_adhoc': {'services': ['Data'], 'operators': ['OP-A'], 'repeat_tests': 20}},
    ]})


class Claim(Strict):
    """Optional body of a claim."""
    model_config = ConfigDict(extra='forbid', json_schema_extra={'examples': [{'analyst': 'EUSER02'}]})
    analyst: str | None = Field(None, description='Username of the analyst who takes it, when a back end claims it.')


class HandoffPage(BaseModel):
    """A page of hand-offs, oldest first; ``next_cursor`` is the ``cursor`` of the next page (none at the end)."""
    items: list[Handoff]
    next_cursor: str | None = None
    model_config = ConfigDict(json_schema_extra={'examples': [{'items': [_HANDOFF_EXAMPLE], 'next_cursor': None}]})


class OutcomeResult(BaseModel):
    id: str
    status: Status
    child_id: str | None = Field(None, description='The hand-off DT Analyzer opened for a forward or an ad hoc request.')
    model_config = ConfigDict(json_schema_extra={'examples': [{'id': '01JF3Q8V6Y2K4M7N9P1R3S5T7V', 'status': 'done',
                                                               'child_id': '01JF3QB2C4D6E8F0G2H4J6K8M0'}]})


class UploadResult(BaseModel):
    name: str
    received: int = Field(..., description='Bytes received so far (resume from here with Upload-Offset).')
    complete: bool
    sha256: str | None = None
    dataset_id: int | None = None
    model_config = ConfigDict(json_schema_extra={'examples': [
        {'name': 'cdrs.zip', 'received': 1048576, 'complete': False, 'sha256': None, 'dataset_id': None},
        {'name': 'cdrs.zip', 'received': 7340032, 'complete': True,
         'sha256': '2c26b46b68ffc68ff99b453c1d30413413422d706483bfa0f98a5e886266e7ae', 'dataset_id': None},
    ]})


class CatalogWorkspace(BaseModel):
    name: str
    campaigns: list[str] = Field(default_factory=list)
    operators: list[str] = Field(default_factory=list, description='Operator codes.')
    regions: list[str] = Field(default_factory=list)
    clusters: list[str] = Field(default_factory=list)
    api_url: str | None = Field(None, description='The server of the customer that has this workspace: its hand-offs, files and events are at '
                                                  'the Integration API of that address, with the same token. None: this one.')


class Catalog(BaseModel):
    """The workspaces the caller may read, with what a scope can name in each."""
    workspaces: list[CatalogWorkspace]
    model_config = ConfigDict(json_schema_extra={'examples': [{'workspaces': [
        {'name': 'UK', 'campaigns': ['2026 Q3', '2026 Q4'], 'operators': ['OP-A', 'OP-B', 'OP-C'], 'regions': [], 'clusters': [], 'api_url': None}]}]})


class Event(BaseModel):
    cursor: str
    event: str = Field(..., examples=['handoff.created'])
    id: str
    chain_id: str
    tool: Tool
    created_at: str


class EventPage(BaseModel):
    """Events after a cursor, oldest first; poll again with ``after`` = the last ``cursor`` seen."""
    items: list[Event]
    next_cursor: str | None = None
    model_config = ConfigDict(json_schema_extra={'examples': [{'items': [
        {'cursor': '1041', 'event': 'handoff.created', 'id': '01JF3Q8V6Y2K4M7N9P1R3S5T7V', 'chain_id': '01JF3Q8V6Y2K4M7N9P1R3S5T7A',
         'tool': 'genbox', 'created_at': '2026-12-10T18:00:00+00:00'}], 'next_cursor': None}]})


class WebhookEvent(BaseModel):
    """The body of a webhook: what changed; the tool reads the hand-off with GET /handoffs/{id}."""
    event: str = Field(..., description='handoff.created, handoff.updated or handoff.cancelled.')
    id: str = Field(..., description='The hand-off.')
    chain_id: str
    tool: Tool
    created_at: str
    model_config = ConfigDict(json_schema_extra={'examples': [
        {'event': 'handoff.created', 'id': '01JF3Q8V6Y2K4M7N9P1R3S5T7V', 'chain_id': '01JF3Q8V6Y2K4M7N9P1R3S5T7A', 'tool': 'genbox',
         'created_at': '2026-12-10T18:00:00+00:00'}]})


class TokenAnswer(BaseModel):
    """The tokens of a client (client credentials) or of a user (authorization code, refresh token)."""
    access_token: str
    token_type: str = 'Bearer'
    expires_in: int = Field(..., description='Seconds (3600).')
    scope: str
    refresh_token: str | None = Field(None, description='Users only: 30 days, spent by its first use.')
    id_token: str | None = Field(None, description='Users only, with the scope openid.')
    model_config = ConfigDict(json_schema_extra={'examples': [
        {'access_token': 'eyJhbGciOiJSUzI1NiIsImtpZCI6Ii4uLiJ9…', 'token_type': 'Bearer', 'expires_in': 3600,
         'scope': 'integration:read integration:write'}]})


class TokenError(BaseModel):
    """An error of /oauth/token, as OAuth 2.0 (RFC 6749) gives it."""
    error: str = Field(..., examples=['invalid_client', 'invalid_grant', 'unsupported_grant_type'])
    error_description: str | None = None


class Problem(BaseModel):
    """An error, as RFC 9457 describes it (``application/problem+json``)."""
    type: str = 'about:blank'
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None
    errors: list[dict[str, Any]] | None = Field(None, description='422 only: the fields that are not valid.')
    model_config = ConfigDict(json_schema_extra={'examples': [
        {'type': 'about:blank', 'title': 'Conflict', 'status': 409, 'detail': 'The hand-off is claimed, not ready.',
         'instance': '/api/v1/integration/handoffs/01JF3Q8V6Y2K4M7N9P1R3S5T7V/claim'}]})


def problem_response(status: int, title: str, detail: str | None = None, instance: str | None = None,
                     headers: dict[str, str] | None = None, errors: list[dict[str, Any]] | None = None) -> Any:
    from fastapi.responses import JSONResponse
    return JSONResponse(Problem(title=title, status=status, detail=detail, instance=instance, errors=errors).model_dump(exclude_none=True),
                        status_code=status, media_type='application/problem+json', headers=headers)
