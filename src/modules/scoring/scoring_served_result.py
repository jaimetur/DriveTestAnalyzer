"""The result of a Saved Scoring as the Scoring page is served it: the views of both scorings, their National & area
summaries and, with NSA vs SA, each NR Mode on its own (ticket #188).

Building it takes from seconds to a minute of pure Python for a large Saved Scoring, so the application builds it in a
process of its own (see scoring_result_worker): the other users are answered meanwhile.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import marshal
import re
from typing import Any, Callable, NamedTuple

from fastapi.encoders import jsonable_encoder

from src.modules.mapping.operator_roles import out_of_scope_pairs
from src.modules.scoring.saved_scorings import POINTS_LOSS_STOPPED
from src.modules.scoring.scoring_vendors import normalize_scoring_vendor_result


# The version of the results kept as served: another one builds them again (2: Saved Filters renamed Saved Scorings;
# 3: the Campaign Comparison of All Environments with the points of each environment, ticket #236; 4: the group of each
# Campaign Comparison, which GAP Analysis against another campaign needs, ticket #278; 5: each area with its own split and
# each operator with its own maximum points, ticket #299; 6: the Points Lost Map of Most Reliable once, ticket #302;
# 7: every site and stretch, ticket #303).
SCORING_RESULTS_VERSION = 7

# Gives a piece of a result kept by its key, else works it out (a function without arguments) and keeps it.
Keep = Callable[[str, Callable[[], bytes]], bytes]
# What the National & Geographical Areas Trends do not use of a result: its Points Lost Map and its GAP by Core Node
# arrive after its scores, and the areas are not built again for them (ticket #295).
_NOT_IN_AREAS = ('points_loss', 'core_nodes')
# What changes in a Saved Scoring without changing its areas (its counters change between its scores and its map, ticket #298).
_NOT_OF_AREAS = ('result', 'status', 'progress', 'message', 'error', 'last_error', 'updated_at', 'name', 'pinned', 'unavailable',
                 'started_at', 'finished_at', 'use_count', 'last_used_at', 'calculation_count', 'position')

# Works out the pieces of a result (functions without arguments) and gives what each returns, in their order.
Run = Callable[[list[Callable[[], Any]]], list[Any]]
# Where the views of a piece go in the JSON of its result (see packed_saved_scoring): no name or text can be like it.
_PLACE = '\x01scoring-views-'
_PLACE_IN_JSON = json.dumps(_PLACE)[1:-1].encode()


class ResultViewsError(ValueError):
    """The views of a saved result cannot be built (shown as a conflict: the result no longer matches its methodology)."""


def packed_payload(payload: dict[str, Any]) -> bytes:
    """A result as served: JSON compressed with gzip."""
    return gzip.compress(_json(payload), 5)


def _json(value: Any) -> bytes:
    try:
        # (A saved result and its views are already plain values: converting each of them first took longer than this.)
        text = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    except TypeError:
        text = json.dumps(jsonable_encoder(value), ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    return text.encode('utf-8')


def packed_saved_scoring(saved_scoring: dict[str, Any], operator_groups: list[dict], vendor_groups: list[dict],
                         fallback: dict[str, Any] | None, run: Run, keep: Keep | None = None) -> bytes:
    """``packed_payload(saved_scoring_payload(…))`` with its views worked out by ``run``, each as JSON where it is built:
    the large pieces are only put in their place here. ``keep`` keeps the areas for the next time it is built."""
    pieces: list[bytes] = []

    def placed(views: bytes) -> str:
        pieces.append(views)
        return f'{_PLACE}{len(pieces) - 1}'
    payload = saved_scoring_payload(saved_scoring, operator_groups, vendor_groups, fallback, run=run, encode=_json, placed=placed,
                                    keep=keep)
    text = _json(payload)
    found = re.split(rb'"' + re.escape(_PLACE_IN_JSON) + rb'(\d+)"', text)
    # (What is between the places, then the number of each place, in turns.)
    return gzip.compress(b''.join(pieces[int(part)] if index % 2 else part for index, part in enumerate(found)), 5)


def saved_scoring_payload(saved_scoring: dict[str, Any], operator_groups: list[dict], vendor_groups: list[dict],
                          fallback: dict[str, Any] | None, *, run: Run | None = None,
                          encode: Callable[[Any], Any] = lambda value: value,
                          placed: Callable[[Any], Any] = lambda value: value, keep: Keep | None = None) -> dict[str, Any]:
    """The saved result of a Saved Scoring with the views of both scorings and their National & area summaries.

    NSA vs SA also gives the results of each NR Mode on their own (``nr_mode_parts``, NSA then SA), which the page shows
    one below the other in every tab. The views of each part and scoring need nothing of the others: ``run`` works them
    out, and the parts of their areas (one after the other when it is not given), ``encode`` is applied to each where it
    is built and ``placed`` to what comes back."""
    from src.modules.scoring.scoring_views import normalize_result_gaps, nr_mode_result
    from src.modules.cdr.nr_mode import NR_MODES, NSA_VS_SA, normalize_scoring_nr_mode, nr_modes_of

    def out_of_scope(nr_mode: Any) -> dict[str, Any]:
        # The NR Mode · operator pairs out of scope in the NR Modes of a result (the NR Modes of the Operator Maps), which
        # the headings of its panels name.
        modes = nr_modes_of(nr_mode)
        pairs = [f"{pair['nr_mode']} · {pair['operator']}" for pair in out_of_scope_pairs(operator_groups) if pair['nr_mode'] in modes]
        return {'out_of_scope': pairs} if pairs else {}

    read_only = ('area_summary', 'geographical', 'points_loss')
    result = normalize_scoring_vendor_result(normalize_result_gaps(saved_scoring.get('result') or {}, shared=read_only),
                                             operator_groups, shared=read_only)
    # The whole result, then each NR Mode of NSA vs SA: (its Saved Scoring, its result, its NR Mode).
    parts: list[tuple[dict[str, Any], dict[str, Any], Any]] = [(saved_scoring, result, saved_scoring.get('nr_mode'))]
    if normalize_scoring_nr_mode(saved_scoring.get('nr_mode')) == NSA_VS_SA and _scored(result):
        own = {key: value for key, value in saved_scoring.items() if key != 'result'}
        for mode in NR_MODES:
            part_result = nr_mode_result(result, mode)
            if part_result.get('totals'):
                parts.append(({**nr_mode_result(own, mode), 'nr_mode': mode}, part_result, mode))
    tasks = [(index, kind) for index, (_filter, part_result, _mode) in enumerate(parts) if _scored(part_result)
             for kind in _PIECES]
    # (The largest first: the whole result takes as long as its NR Modes together.)
    built = dict(zip(tasks, (run or _one_by_one)([
        _Task(_kept_areas if keep is not None else kind, (*((keep, kind) if keep is not None else ()), *parts[index][:2],
                                                          operator_groups, vendor_groups, fallback, encode, run))
        if kind not in (_best, _reliable)
        else _Task(kind, (*parts[index][:2], operator_groups, vendor_groups, fallback, encode)) for index, kind in tasks])))
    payloads = []
    for index, (part_filter, part_result, mode) in enumerate(parts):
        pieces = [built.get((index, kind)) for kind in _PIECES]
        for views, places in ((pieces[0], pieces[2]), (pieces[3], pieces[5])):
            if views is not None:
                _with_places(views['views'], places)
        del pieces[5], pieces[2]
        payloads.append({**_result_payload(part_filter, part_result, *pieces, placed), **out_of_scope(mode)})
    payload = payloads[0]
    if len(payloads) > 2:
        payload['nr_mode_parts'] = [{'nr_mode': mode, **part} for (_filter, _result, mode), part in zip(parts[1:], payloads[1:])]
    return payload


class _Task(NamedTuple):
    """A piece of a result: a function and what it is given."""
    function: Callable[..., Any]
    arguments: tuple

    def __call__(self) -> Any:
        return self.function(*self.arguments)


def _one_by_one(tasks: list[_Task]) -> list[Any]:
    return [task() for task in tasks]


def _scored(result: dict[str, Any]) -> bool:
    return bool(result.get('scoring') or result.get('score_rows'))


def _best(saved_scoring: dict[str, Any], result: dict[str, Any], operator_groups: list[dict], vendor_groups: list[dict],
          fallback: dict[str, Any] | None, encode: Callable[[Any], Any]) -> dict[str, Any]:
    """The views of the Best Network scoring of a result, and its warnings with them."""
    from src.modules.scoring.scoring_views import build_scoring_views, refresh_baseline_warning
    try:
        views = build_scoring_views(saved_scoring, result, operator_groups, fallback, vendor_mapping_groups=vendor_groups,
                                    without_areas=True)
        told = {'warnings': result.get('warnings', [])}
        refresh_baseline_warning(told, views, _baseline(saved_scoring))
    except ValueError as exc:
        raise ResultViewsError(str(exc)) from exc
    return {'views': _encoded(views, encode), 'warnings': told['warnings']}


def _best_areas(saved_scoring: dict[str, Any], result: dict[str, Any], operator_groups: list[dict], vendor_groups: list[dict],
                fallback: dict[str, Any] | None, encode: Callable[[Any], Any], run: Run | None = None) -> Any:
    """The National & Geographical Areas Trends of a result, shown in Scoring Trends."""
    from src.modules.scoring.scoring_area_summary import build_area_summary
    try:
        return encode(build_area_summary(
            saved_scoring if saved_scoring.get('configuration') or result.get('configuration') else {**saved_scoring, 'configuration': fallback},
            result, operator_groups, vendor_mapping_groups=vendor_groups, run=run))
    except ValueError as exc:
        raise ResultViewsError(str(exc)) from exc


def _best_places(saved_scoring: dict[str, Any], result: dict[str, Any], operator_groups: list[dict], vendor_groups: list[dict],
                 fallback: dict[str, Any] | None, encode: Callable[[Any], Any], run: Run | None = None) -> Any:
    """The insights of a result that come from its Geographical Areas and its National trend: its Points Lost Map changes
    nothing of them, so they are kept as the areas are."""
    return _places(saved_scoring, result, operator_groups, vendor_groups, fallback, encode)


def _reliable_places(saved_scoring: dict[str, Any], result: dict[str, Any], operator_groups: list[dict], vendor_groups: list[dict],
                     fallback: dict[str, Any] | None, encode: Callable[[Any], Any], run: Run | None = None) -> Any:
    """``_best_places`` of the Most Reliable scoring of a result (None without one)."""
    from src.modules.scoring.scoring import most_reliable_result
    try:
        reliable = most_reliable_result(result, _baseline(saved_scoring), saved_scoring.get('configuration') or fallback)
    except ValueError as exc:
        raise ResultViewsError(str(exc)) from exc
    return None if reliable is None else _places(saved_scoring, reliable, operator_groups, vendor_groups, None, encode)


def _places(saved_scoring: dict[str, Any], result: dict[str, Any], operator_groups: list[dict], vendor_groups: list[dict],
            fallback: dict[str, Any] | None, encode: Callable[[Any], Any]) -> Any:
    from src.modules.scoring.scoring_views import build_scoring_views
    try:
        views = build_scoring_views(saved_scoring, result, operator_groups, fallback, vendor_mapping_groups=vendor_groups, only='areas')
    except ValueError as exc:
        raise ResultViewsError(str(exc)) from exc
    return encode(views.get('insights') or {})


def _with_places(views: dict[str, Any], places: Any) -> None:
    """Put the insights of ``_places`` (encoded or not) in the place of those of the views they belong to."""
    if not places or 'insights' not in views:
        return
    if isinstance(places, bytes):
        # (Each insight goes in its place as JSON: these come together, so they are read and written again; they are small.)
        places = {key: _json(value) for key, value in json.loads(places).items()}
    views['insights'].update(places)


def _kept_areas(keep: Keep, kind: Callable[..., Any], saved_scoring: dict[str, Any], result: dict[str, Any],
                operator_groups: list[dict], vendor_groups: list[dict], fallback: dict[str, Any] | None,
                encode: Callable[[Any], Any], run: Run | None = None) -> Any:
    """The areas of a scoring as they were built last time when nothing they show has changed, else built and kept."""
    from src.modules.cdr.column_names import current_campaign_map
    left_out = _NOT_IN_AREAS if kind in (_best_places, _reliable_places) else (*_NOT_IN_AREAS, 'geographical')
    result = {key: value for key, value in result.items() if key not in left_out}
    arguments = (saved_scoring, result, operator_groups, vendor_groups, fallback, encode, run)
    own = {key: value for key, value in saved_scoring.items() if key not in _NOT_OF_AREAS}
    try:
        # (marshal, version 2: the same values give the same bytes, several times faster than as JSON.)
        used = marshal.dumps([SCORING_RESULTS_VERSION, kind.__name__, own, result, operator_groups, vendor_groups, fallback,
                              current_campaign_map()], 2)
    except ValueError:
        return kind(*arguments)
    # (None, a result without a Most Reliable scoring, is kept as nothing.)
    return keep(hashlib.sha1(used).hexdigest(), lambda: kind(*arguments) or b'') or None


def _encoded(views: dict[str, Any], encode: Callable[[Any], Any]) -> dict[str, Any]:
    """The views, each encoded apart (and each of its insights), so the area summaries are put among the insights."""
    return {**{key: encode(value) for key, value in views.items() if key != 'insights'},
            'insights': {key: encode(value) for key, value in (views.get('insights') or {}).items()}}


def _placed(views: dict[str, Any], areas: Any, placed: Callable[[Any], Any]) -> dict[str, Any]:
    return {**{key: placed(value) for key, value in views.items() if key != 'insights'},
            'insights': {**{key: placed(value) for key, value in views['insights'].items()}, 'area_summaries': placed(areas)}}


def _reliable(saved_scoring: dict[str, Any], result: dict[str, Any], operator_groups: list[dict], vendor_groups: list[dict],
              fallback: dict[str, Any] | None, encode: Callable[[Any], Any]) -> dict[str, Any] | None:
    """The Most Reliable scoring of a result, derived from the same saved KPI scores and filters (None without one)."""
    from src.modules.scoring.scoring import most_reliable_result
    from src.modules.scoring.scoring_config import MOST_RELIABLE_SCORING, SCORING_LABELS
    from src.modules.scoring.scoring_views import build_scoring_views, refresh_baseline_warning, scoring_coverage_notes
    baseline = _baseline(saved_scoring)
    try:
        reliable = most_reliable_result(result, baseline, saved_scoring.get('configuration') or fallback)
        if reliable is None:
            return None
        views = build_scoring_views(saved_scoring, reliable, operator_groups, vendor_mapping_groups=vendor_groups, without_areas=True)
        refresh_baseline_warning(reliable, views, baseline)
    except ValueError as exc:
        raise ResultViewsError(str(exc)) from exc
    return {'label': SCORING_LABELS[MOST_RELIABLE_SCORING], 'views': _encoded(views, encode),
            'configuration': reliable['configuration'], 'notices': reliable['notices'],
            'warnings': reliable['warnings'], 'environment_scaling': reliable['environment_scaling'],
            'totals': reliable['totals'], 'gap_totals': reliable['gap_totals'],
            'coverage_notes': scoring_coverage_notes(reliable)}


def _reliable_areas(saved_scoring: dict[str, Any], result: dict[str, Any], operator_groups: list[dict], vendor_groups: list[dict],
                    fallback: dict[str, Any] | None, encode: Callable[[Any], Any], run: Run | None = None) -> Any:
    """The National & Geographical Areas Trends of the Most Reliable scoring of a result (None without one)."""
    from src.modules.scoring.scoring import most_reliable_result
    from src.modules.scoring.scoring_area_summary import build_area_summary
    try:
        reliable = most_reliable_result(result, _baseline(saved_scoring), saved_scoring.get('configuration') or fallback)
        return None if reliable is None else encode(build_area_summary(
            {**saved_scoring, 'configuration': reliable['configuration']}, reliable, operator_groups, vendor_mapping_groups=vendor_groups,
            run=run))
    except ValueError as exc:
        raise ResultViewsError(str(exc)) from exc


# The pieces of each scoring of a result: its views, its areas and the insights of its places.
_PIECES = (_best, _best_areas, _best_places, _reliable, _reliable_areas, _reliable_places)


def _baseline(saved_scoring: dict[str, Any]) -> str:
    return str(saved_scoring.get('baseline_operator') or 'EE')


def _result_payload(saved_scoring: dict[str, Any], result: dict[str, Any], best: dict[str, Any] | None, best_areas: Any,
                    reliable: dict[str, Any] | None, reliable_areas: Any, placed: Callable[[Any], Any]) -> dict[str, Any]:
    """A result with the views of both scorings and their National & area summaries."""
    from src.modules.scoring.scoring_config import MOST_RELIABLE_SCORING
    from src.modules.scoring.scoring_views import scoring_coverage_notes
    scorings = {}
    if best is not None:
        # (A warning the Best Network views make unneeded is unneeded in the Most Reliable scoring too.)
        unneeded = [warning for warning in result.get('warnings', []) if warning not in best['warnings']]
        if 'warnings' in result:
            result['warnings'] = best['warnings']
        if reliable is not None:
            scorings[MOST_RELIABLE_SCORING] = {
                **reliable, 'views': _placed(reliable['views'], reliable_areas, placed),
                'warnings': [warning for warning in reliable['warnings'] if warning not in unneeded]}
    result['coverage_notes'] = scoring_coverage_notes(result)
    # The points-lost shares and polygons reach the page through the views' insights and the boundaries endpoint.
    points_loss = result.get('points_loss')
    return {'saved_scoring': {key: value for key, value in saved_scoring.items() if key != 'result'},
            **{key: value for key, value in result.items() if key not in {'points_loss', 'area_summary'}},
            # A result from the Scoring History gets its Points Lost Map once the rows of the tests are read.
            'points_loss_pending': bool(isinstance(points_loss, dict) and points_loss.get('pending')),
            # Why the map is missing: stopped by a user (it is drawn again once the application is idle), or its error.
            'points_loss_error': points_loss.get('error') if isinstance(points_loss, dict) else None,
            'points_loss_stopped': bool(isinstance(points_loss, dict) and points_loss.get('error') == POINTS_LOSS_STOPPED),
            'views': _placed(best['views'], best_areas, placed) if best is not None else {}, 'scorings': scorings}
