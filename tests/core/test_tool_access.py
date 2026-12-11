"""Ticket #247: which tools each user may enter (DT Analyzer, ETNA, GenBox...) and the requests to enter one."""
from __future__ import annotations

import pytest

from src.modules.core.repository import Repository
from src.modules.integration import tool_access


@pytest.fixture
def repository(tmp_path) -> Repository:
    tool_access.forget_schema()
    found = Repository(tmp_path / 'application.db')
    found.initialize()
    found.create_user('EUSERAA', 'secret123', 'user-viewer')
    return found


def test_every_user_keeps_dt_analyzer_and_the_other_tools_start_with_nobody(repository):
    tools = [item['tool'] for item in tool_access.catalog(repository)]
    assert tools[0] == tool_access.DT_ANALYZER and {'etna', 'genbox', 'atas', 'aura'} <= set(tools)
    assert tool_access.user_tools(repository, 'EUSERAA', 'user-viewer') == {tool_access.DT_ANALYZER: ''}
    # Super-admins have every tool; with the access off, everyone has.
    assert set(tool_access.user_tools(repository, 'super', 'super-admin')) == set(tools)
    tool_access.set_enforced(repository, False)
    assert set(tool_access.user_tools(repository, 'EUSERAA', 'user-viewer')) == set(tools)
    tool_access.set_enforced(repository, True)
    # A user created later enters DT Analyzer too, as every account did; the other tools wait until given.
    repository.create_user('EUSERBB', 'secret123', 'user-viewer')
    assert tool_access.user_tools(repository, 'EUSERBB', 'user-viewer') == {tool_access.DT_ANALYZER: ''}
    tool_access.revoke(repository, 'EUSERBB', tool_access.DT_ANALYZER, 'super')
    assert tool_access.user_tools(repository, 'EUSERBB', 'user-viewer') == {}


def test_golden_cluster_is_no_tool_and_what_an_earlier_version_kept_of_it_goes(repository):
    # (Golden Cluster is the network cluster where the changes of the tools are applied, not a tool to enter.)
    assert 'golden_cluster' not in {item['tool'] for item in tool_access.catalog(repository)}
    with repository.global_connection() as conn:
        conn.execute("INSERT INTO tool_catalog (tool, title, description, color, position, updated_at) "
                     "VALUES ('golden_cluster', 'Golden Cluster', '', '#2E8C58', 6, '2026-12-11T12:00:00+00:00')")
        conn.execute("INSERT INTO user_tool_access (username, tool, role, granted_by, granted_at) "
                     "VALUES ('EUSERAA', 'golden_cluster', '', 'super', '2026-12-11T12:00:00+00:00')")
        conn.execute("INSERT INTO tool_access_requests (username, tool, role, reason, status, requested_at) "
                     "VALUES ('EUSERAA', 'golden_cluster', '', '', 'pending', '2026-12-11T12:00:00+00:00')")
    tool_access.forget_schema()
    assert 'golden_cluster' not in {item['tool'] for item in tool_access.catalog(repository)}
    assert tool_access.granted_tools(repository, 'EUSERAA') == {tool_access.DT_ANALYZER: ''}
    assert tool_access.requests(repository, username='EUSERAA') == []


def test_tools_are_given_with_a_role_the_tool_knows_and_taken_away(repository):
    tool_access.update_tool(repository, 'etna', roles=['Viewer', 'Editor'], approvers=['EAPPROV'], by='super')
    changed = tool_access.grant(repository, 'EUSERAA', 'etna', 'editor', 'super')
    assert changed == {'etna': [None, 'Editor']}
    assert tool_access.has_tool(repository, 'EUSERAA', 'user-viewer', 'etna')
    # A role it does not know: its first one; a tool without roles: none.
    assert tool_access.grant(repository, 'EUSERAA', 'etna', 'owner', 'super') == {'etna': ['Editor', 'Viewer']}
    assert tool_access.grant(repository, 'EUSERAA', 'genbox', 'anything', 'super') == {'genbox': [None, '']}
    assert tool_access.revoke(repository, 'EUSERAA', 'etna', 'super') == {'etna': ['Viewer', None]}
    assert set(tool_access.user_tools(repository, 'EUSERAA', 'user-viewer')) == {tool_access.DT_ANALYZER, 'genbox'}
    # Several users at once.
    repository.create_user('EUSERBB', 'secret123', 'user-viewer')
    assert set(tool_access.bulk(repository, ['EUSERAA', 'EUSERBB'], 'atas', '', True, 'super')) == {'EUSERAA', 'EUSERBB'}
    assert tool_access.access_of_users(repository)['EUSERBB'] == {tool_access.DT_ANALYZER: '', 'atas': ''}


def test_a_request_is_decided_by_the_approvers_of_its_tool(repository):
    tool_access.update_tool(repository, 'etna', roles=['Viewer', 'Editor'], approvers=['EAPPROV'], by='super')
    asked = tool_access.request_tool(repository, 'EUSERAA', 'etna', 'Editor', 'Troubleshooting of the UK campaigns')
    # Asking again changes the same request.
    again = tool_access.request_tool(repository, 'EUSERAA', 'etna', 'Viewer', 'Only to look')
    assert again['id'] == asked['id'] and again['role'] == 'Viewer'
    assert [item['id'] for item in tool_access.requests(repository, status='pending', tools=['etna'])] == [asked['id']]
    assert tool_access.approvable_tools(repository, 'EAPPROV', 'user-viewer') == ['etna']
    assert tool_access.approvable_tools(repository, 'EOTHERS', 'admin') == []
    with pytest.raises(PermissionError):
        tool_access.decide(repository, asked['id'], True, 'EOTHERS', 'admin')
    decided = tool_access.decide(repository, asked['id'], True, 'EAPPROV', 'user-viewer', 'Welcome')
    assert decided['status'] == 'approved'
    assert tool_access.user_tools(repository, 'EUSERAA', 'user-viewer')['etna'] == 'Viewer'
    with pytest.raises(ValueError):
        tool_access.decide(repository, asked['id'], False, 'super', 'super-admin')
    # Refused, or withdrawn by the user.
    refused = tool_access.request_tool(repository, 'EUSERAA', 'aura')
    assert tool_access.decide(repository, refused['id'], False, 'super', 'super-admin', 'Not now')['status'] == 'refused'
    assert 'aura' not in tool_access.user_tools(repository, 'EUSERAA', 'user-viewer')
    withdrawn = tool_access.request_tool(repository, 'EUSERAA', 'genbox')
    assert tool_access.cancel(repository, withdrawn['id'], 'EUSERAA')['status'] == 'cancelled'


def test_the_catalog_and_the_access_travel_with_the_users(repository, tmp_path):
    tool_access.update_tool(repository, 'etna', launch_url='https://etna.example.test/', roles=['Viewer'], by='super')
    tool_access.grant(repository, 'EUSERAA', 'etna', 'Viewer', 'super')
    state = tool_access.export_state(repository)
    with pytest.raises(ValueError):
        tool_access.update_tool(repository, 'etna', launch_url='ftp://nowhere', by='super')

    tool_access.forget_schema()
    other = Repository(tmp_path / 'other.db')
    other.initialize()
    other.create_user('EUSERAA', 'secret123', 'user-viewer')
    assert tool_access.import_state(other, state, 'super') == {'tools': 1, 'users': 1}
    assert tool_access.tool(other, 'etna')['launch_url'] == 'https://etna.example.test/'
    assert tool_access.user_tools(other, 'EUSERAA', 'user-viewer') == {tool_access.DT_ANALYZER: '', 'etna': 'Viewer'}
    # Renamed or deleted users take their tools with them.
    tool_access.rename_user(other, 'EUSERAA', 'EUSERCC')
    assert tool_access.granted_tools(other, 'EUSERCC') == {tool_access.DT_ANALYZER: '', 'etna': 'Viewer'}
    tool_access.forget_user(other, 'EUSERCC')
    assert tool_access.granted_tools(other, 'EUSERCC') == {}
