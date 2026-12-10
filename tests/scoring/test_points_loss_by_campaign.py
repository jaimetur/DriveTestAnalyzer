"""The Points Lost Map of several campaigns put together from the parts of each campaign (ticket #241): the same points
lost, tests and positions as drawing every campaign at once, the samples of the map shared among the campaigns, and the
parts of a campaign reused by any other selection of campaigns."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.modules.core.repository import Repository
from src.modules.scoring import saved_scorings
from src.modules.scoring import scoring
from src.modules.scoring import scoring_points_loss
from src.modules.scoring.scoring_points_loss import MAX_AREA_POINTS, share_samples
from tests.scoring.test_scoring_impact import _add_cdrs
from tests.support.scoring_cdr_synthetic import netcheck_2026_configuration, synthetic_cdr_frames

CAMPAIGNS = ('2026-Q1', '2026-Q2', '2026-Q3')


def _by_campaign_document(frames, levels, configuration):
    parts = []
    for index, campaign in enumerate(CAMPAIGNS):
        chosen = {kind: frame[frame['Campaign'] == campaign] for kind, frame in frames.items()}
        for part in scoring.points_loss_parts(chosen, levels, configuration=configuration):
            scoring_points_loss.compact_contribution(part['places'])
            parts.append(((list(frames).index(part['kind']), index), part))
    ordered = [part for _key, part in sorted(parts, key=lambda item: item[0])]
    return scoring.points_loss_document(share_samples(ordered))


def _sorted(rows):
    return sorted(json.dumps(row, sort_keys=True, default=str) for row in rows)


def test_the_map_put_together_by_campaign_has_the_points_lost_tests_and_positions_of_the_map_at_once():
    frames = synthetic_cdr_frames(campaigns=CAMPAIGNS, repeats=1)
    configuration = netcheck_2026_configuration()
    levels = ['Operator', 'Campaign']
    at_once = scoring.calculate_points_loss(frames, levels, configuration=configuration)
    by_campaign = _by_campaign_document(frames, levels, configuration)
    # The points lost of every campaign, KPI, area and operator, and the serving tests: the same.
    assert at_once['shares'] and _sorted(by_campaign['shares']) == _sorted(at_once['shares'])
    assert _sorted(by_campaign['serving_tests']) == _sorted(at_once['serving_tests'])
    # Every area with the same tests, position and counts.
    assert set(by_campaign['areas']) == set(at_once['areas'])
    for field, areas in at_once['areas'].items():
        if field == 'background':
            continue
        assert set(by_campaign['areas'][field]) == set(areas), field
        for name, area in areas.items():
            other = by_campaign['areas'][field][name]
            assert other['tests'] == area['tests'], (field, name)
            assert other['latitude'] == pytest.approx(area['latitude'], abs=1e-5)
            assert other['longitude'] == pytest.approx(area['longitude'], abs=1e-5)
            assert {key: value for key, value in other.items() if key not in ('points', 'latitude', 'longitude')} \
                == {key: value for key, value in area.items() if key not in ('points', 'latitude', 'longitude')}
            # The points of a route come from every campaign, as many as at once.
            assert len(other.get('points') or []) <= MAX_AREA_POINTS
    # The background sample: about as many points as at once, from every campaign.
    background, joint = by_campaign['background'], at_once['background']
    assert background and abs(len(background) - len(joint)) <= len(CAMPAIGNS) * len(frames)


def test_a_selection_of_campaigns_draws_only_the_campaigns_it_lacks(tmp_path: Path, monkeypatch):
    repository = Repository(tmp_path / 'workspace.db', global_db_path=tmp_path / 'global.db')
    repository.initialize()
    from tests.support.scoring_fixtures import load_initial_scoring_configuration
    repository.replace_scoring_configuration(load_initial_scoring_configuration())
    frames = synthetic_cdr_frames(campaigns=CAMPAIGNS, repeats=1)
    ids = [dataset_id for campaign in CAMPAIGNS for dataset_id in _add_cdrs(repository, tmp_path, frames, campaign)]
    saved, _cached = saved_scorings.save_saved_scoring(repository, ids, ['Operator', 'Campaign'], 'NSA')
    saved_scoring = saved_scorings.get_saved_scoring(repository, saved['id'], include_internal_snapshot=True)
    sources, _campaigns, _fingerprint = saved_scorings._source_snapshot(repository, ids, expected_nr_mode='NSA')
    configuration = saved_scorings.validate_scoring_configuration(saved_scoring['configuration'])
    drawn = []
    original = saved_scorings.draw_points_loss_parts

    def recorded(repository, saved_scoring, sources, configuration, filters, kinds, progress=lambda *_args: None):
        drawn.append(tuple(filters.get('Campaign') or ()))
        return original(repository, saved_scoring, sources, configuration, filters, kinds, progress)
    monkeypatch.setattr(saved_scorings, 'draw_points_loss_parts', recorded)
    monkeypatch.setattr(saved_scorings, 'POINTS_LOSS_APART', False)
    engine = saved_scorings._scoring_engine()
    assert saved_scorings._map_campaigns(sources, {'Campaign': ['2026-Q2', '2026-Q3']}) == ['2026-Q2', '2026-Q3']
    two = saved_scorings._points_loss_of(repository, saved_scoring, [dict(source) for source in sources], configuration,
                                         {'Campaign': ['2026-Q2', '2026-Q3']}, engine)
    assert sorted(drawn) == [('2026-Q2',), ('2026-Q3',)] and two['shares']
    # Every campaign: only the one not drawn yet is drawn.
    drawn.clear()
    every = saved_scorings._points_loss_of(repository, saved_scoring, [dict(source) for source in sources], configuration,
                                           {}, engine)
    assert drawn == [('2026-Q1',)]
    assert {row.get('campaign') for row in every['shares']} >= set(CAMPAIGNS)
    # Drawn again, nothing is drawn: the map of the same campaigns is kept, and so are those of each one.
    drawn.clear()
    saved_scorings._points_loss_of(repository, saved_scoring, [dict(source) for source in sources], configuration,
                                   {'Campaign': ['2026-Q1', '2026-Q3']}, engine)
    assert drawn == []


def test_each_campaign_of_a_map_drawn_by_methodology_takes_a_place_of_its_own_in_the_queue(monkeypatch):
    """The place planned for the Data tests of a methodology (NSA vs SA: one thread per methodology) is used by its first
    campaign only: the next campaign used to wait for ever for that place, already taken."""
    room = saved_scorings._ProcessRoom(1)
    monkeypatch.setattr(saved_scorings, '_points_loss_room', room)
    monkeypatch.setattr(saved_scorings, '_points_loss_rows', lambda *_args: 10)
    planned = {('data',): room.ticket(100)}
    saved_scorings._points_loss_tickets.tickets = planned
    try:
        first = saved_scorings._points_loss_ticket([], {'Campaign': ['2026-Q1']}, ['data'])
        assert room.take(first) and not planned
        room.give_back()
        second = saved_scorings._points_loss_ticket([], {'Campaign': ['2026-Q2']}, ['data'])
        assert second != first and room.take(second)
    finally:
        saved_scorings._points_loss_tickets.tickets = None
