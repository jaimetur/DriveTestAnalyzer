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
    golden_cluster = 'golden_cluster'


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
    workspace: str = Field(..., description='Name of the workspace the hand-off reads; it decides the node that builds its files.')
    campaign: str | None = None
    nr_mode: str | None = Field(None, description='NSA or SA.')
    operator: str | None = Field(None, description='Operator code (never its name).')
    region: str | None = None
    period: Period | None = None


class HandoffFile(Strict):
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
    services: list[str] = Field(default_factory=list, examples=[['Data']])
    operators: list[str] = Field(default_factory=list, description='Operator codes.')
    area_file: str | None = Field(None, description='Name of a file of the hand-off with the area (GeoJSON).')
    repeat_tests: int | None = Field(None, description='How many of the hand-off tests to repeat.')


class Outcome(Strict):
    verdict: Verdict
    summary: str | None = Field(None, max_length=4000)
    root_cause: RootCause | None = None
    golden_cluster_ref: str | None = None
    forward_to: Tool | None = Field(None, description='With verdict forward: the tool DT Analyzer opens the child for.')
    problem_type: str | None = Field(None, description='Problem type of the child hand-off.')
    request_adhoc: AdhocRequest | None = Field(None, description='With verdict inconclusive: DT Analyzer opens an ad hoc test for AURA.')
    join_ids: list[str] | None = Field(None, description='The tests (JOIN_ID) the outcome is about, when not all.')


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
    created_by: str
    created_at: str
    updated_at: str
    expires_at: str | None = Field(None, description='A ready hand-off not claimed by then is cancelled (reason expired).')
    model_config = ConfigDict(populate_by_name=True)


class HandoffCreate(Strict):
    tool: Tool
    kind: Kind = Kind.analysis
    problem_type: str | None = None
    scope: Scope
    description: str | None = Field(None, max_length=4000)
    parent_id: str | None = Field(None, description='The hand-off this one continues (its chain).')
    join_ids: list[str] | None = Field(None, description='The tests (JOIN_ID) it is about; all of the scope when none.')
    request_adhoc: AdhocRequest | None = None


class Claim(Strict):
    analyst: str | None = Field(None, description='Username of the analyst who takes it, when a back end claims it.')


class HandoffPage(BaseModel):
    items: list[Handoff]
    next_cursor: str | None = None


class OutcomeResult(BaseModel):
    id: str
    status: Status
    child_id: str | None = Field(None, description='The hand-off DT Analyzer opened for a forward or an ad hoc request.')


class UploadResult(BaseModel):
    name: str
    received: int = Field(..., description='Bytes received so far (resume from here with Upload-Offset).')
    complete: bool
    sha256: str | None = None
    dataset_id: int | None = None


class CatalogWorkspace(BaseModel):
    name: str
    campaigns: list[str] = Field(default_factory=list)
    operators: list[str] = Field(default_factory=list, description='Operator codes.')
    regions: list[str] = Field(default_factory=list)
    clusters: list[str] = Field(default_factory=list)


class Catalog(BaseModel):
    workspaces: list[CatalogWorkspace]


class Event(BaseModel):
    cursor: str
    event: str = Field(..., examples=['handoff.created'])
    id: str
    chain_id: str
    tool: Tool
    created_at: str


class EventPage(BaseModel):
    items: list[Event]
    next_cursor: str | None = None


class Problem(BaseModel):
    """An error, as RFC 9457 describes it."""
    type: str = 'about:blank'
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None


def problem_response(status: int, title: str, detail: str | None = None, instance: str | None = None,
                     headers: dict[str, str] | None = None) -> Any:
    from fastapi.responses import JSONResponse
    return JSONResponse(Problem(title=title, status=status, detail=detail, instance=instance).model_dump(),
                        status_code=status, media_type='application/problem+json', headers=headers)
