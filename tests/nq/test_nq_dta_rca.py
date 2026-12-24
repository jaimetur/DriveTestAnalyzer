"""DT Analyzer RCA of Non-Qualified Calls: the engine and its default rules, the inputs read from the CDR while
indexing, the results in every place the RCA sources are listed, the editable rules and their transfer."""

import hashlib
import io
import json

import pandas as pd
import pytest

import src.DriveTestAnalyzer as core
from src.modules.nq import non_qualified_calls as nq
from src.modules.nq import nq_catalog, nq_dta_rca, nq_rca
from tests.nq.test_non_qualified_calls import add_cdr, enable_module, login, query, workspace_user


@pytest.fixture(autouse=True)
def indexing_runs_at_once(monkeypatch):
    monkeypatch.setattr(core, 'submit_background_task', lambda callback, *args: callback(*args))


def evaluate(call: dict, inputs: dict, rules=None):
    compiled = nq_dta_rca.compile_rules(rules or nq_dta_rca.default_rules(), nq_catalog.default_root_catalog())
    return nq_dta_rca.evaluate(compiled, {'service': 'data', 'result': 'Failed', **call}, inputs)


def test_every_default_rule_is_valid_and_gives_a_domain_of_the_default_catalog():
    rules = nq_dta_rca.default_rules()
    assert nq_dta_rca.normalize_rules(rules, strict=True) == rules
    compiled = nq_dta_rca.compile_rules(rules, nq_catalog.default_root_catalog())
    assert all(entry['result']['domain'] for entry in compiled), [entry['rule']['name'] for entry in compiled if not entry['result']['domain']]
    # The last rule takes every call the others leave.
    assert rules[-1]['name'] == 'Not identified' and not rules[-1]['conditions']


def v10_default_rules() -> list[dict]:
    """The default rules as engine 10 had them, before ticket #226 moved, added and changed some of them."""
    former = {key: [{'input': item, 'op': op, 'value': value} for item, op, value in conditions]
              for key, conditions in nq_dta_rca.CHANGED_RULES[11].items()}
    rules = [{**rule, 'conditions': former.get(rule['key'], rule['conditions'])} for rule in nq_dta_rca.default_rules()
             if rule['key'] not in nq_dta_rca.ADDED_RULES[11]]

    def move(block, after):
        taken = sorted((rule for rule in rules if rule['key'] in block), key=lambda rule: block.index(rule['key']))
        rules[:] = [rule for rule in rules if rule['key'] not in block]
        place = [rule['key'] for rule in rules].index(after) + 1
        rules[place:place] = taken
    move(('radio-link',), 'handover')
    move(('authentication',), 'access-rejected')
    move(nq_dta_rca.TEXT_RULE_KEYS, nq_dta_rca.SIDE_RULE_KEYS[-1])
    return rules


def test_workspaces_with_the_rules_of_engine_10_take_those_of_ticket_226_and_keep_their_own_changes(client, tmp_path):
    setup_calls(client, tmp_path)
    former = v10_default_rules()
    # An admin's own threshold is kept.
    mine = next(rule for rule in former if rule['key'] == 'lte-bler')
    mine['conditions'] = [{'input': 'lte_bler', 'op': 'gt', 'value': 15}]
    core.repository.set_workspace_state(nq_dta_rca.RULES_STATE_KEY, json.dumps(former))
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V54_STATE_KEY, '')
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(core.repository)
    loaded = nq_dta_rca.load_rules(core.repository)
    defaults = nq_dta_rca.default_rules()
    assert [rule['key'] for rule in loaded] == [rule['key'] for rule in defaults]
    assert [rule['key'] for rule in loaded if rule != next(item for item in defaults if item['key'] == rule['key'])] == ['lte-bler']
    assert next(rule for rule in loaded if rule['key'] == 'lte-bler')['conditions'] == [{'input': 'lte_bler', 'op': 'gt', 'value': 15}]
    messages = [json.loads(row['details'])['message'] for row in core.repository.list_logs(limit=50) if row['action'] == 'nq_dta_rca_rules']
    assert {'Default rules of the DT Analyzer RCA moved in the rules of the workspace.',
            'New default rules of the DT Analyzer RCA added to the rules of the workspace.',
            'Default rules of the DT Analyzer RCA renewed in the rules of the workspace.'} <= set(messages)


def test_the_radio_comes_before_what_the_provider_reports_outside_it():
    # A UE attached to a foreign network near a border: interference, not authentication.
    foreign = {'failure_classification': 'AAA Problems', 'failure_category': 'Authentication/Authorization Failure',
               'failure_comment': 'UE accepted Attach but with MCC/MNC from Three Ireland'}
    assert evaluate(foreign, {})['rule_key'] == 'foreign-network'
    assert evaluate({**foreign, 'failure_comment': ''}, {})['rule_key'] == 'authentication'
    # Paging not received in poor coverage is coverage; with good radio, paging.
    paging = {'service': 'voice', 'failure_comment': 'Paging Not Received on MT'}
    assert evaluate(paging, {'lte_rsrp': -118.0})['rule_key'] == 'lte-coverage'
    assert evaluate(paging, {'lte_rsrp': -85.0, 'lte_sinr': 10.0})['rule_key'] == 'paging'
    # A TAU reject with cause #9 is a TAU reject; a bare "RRC" is no radio link failure.
    tau = {'failure_comment': 'Tracking area update reject Cause: UE identity cannot be derived by the network (9)'}
    assert evaluate(tau, {})['rule_key'] == 'tracking-area-update'
    assert evaluate({'failure_comment': 'MT is paged and initiates RRC'}, {})['rule_key'] != 'radio-link'
    # A weak NR leg with a low SINR is interference; a high BLER with a good SINR is not the radio link.
    assert evaluate({}, {'nr_rsrp': -117.0, 'nr_sinr': -3.6, 'lte_rsrp': -82.0, 'lte_sinr': 19.0})['rule_key'] == 'nr-interference'
    assert evaluate({}, {'nr_rsrp': -117.0, 'nr_sinr': 2.0})['rule_key'] == 'nr-coverage'
    assert evaluate({'service': 'data'}, {'lte_bler': 25.0, 'lte_sinr': 9.0, 'lte_rsrp': -82.0})['rule_key'] != 'lte-bler'
    assert evaluate({'service': 'data'}, {'lte_bler': 25.0, 'lte_sinr': 1.0, 'lte_rsrp': -82.0})['rule_key'] == 'lte-bler'
    # The UE at maximum power with a negative SINR is interference.
    assert evaluate({}, {'lte_tx_power': 23.0, 'lte_rsrp': -104.0, 'lte_sinr': -3.0})['rule_key'] == 'lte-interference'
    # A call that lost the service is a coverage hole, before the 2G it fell to.
    found = evaluate({'failure_category': 'Coverage gaps (PLMN lost)', 'failure_subcategory': 'NoService (UE in PLMN CellSearch)'},
                     {'rat': 'LTE/GSM'})
    assert (found['rule_key'], found['category'], found['cause']) == ('no-service', 'Coverage', 'Coverage hole (no service)')


def test_the_first_rule_that_holds_gives_the_root_cause_with_its_evidence():
    # The radio comes before the service: a DNS failure in poor coverage is a coverage problem.
    dns = {'failure_classification': 'Protocol Problems', 'failure_category': 'DNS', 'failure_subcategory': 'No response from DNS'}
    result = evaluate(dns, {'lte_rsrp': -118.4, 'lte_sinr': 4})
    assert (result['rule'], result['category'], result['cause'], result['domain'], result['technology']) == (
        'Poor LTE coverage', 'Coverage', 'DL coverage', 'RF', '4G - LTE')
    assert result['evidence'] == ('LTE RSRP (average) −118.4 dBm (< −110 dBm)\nCall average (CDR): LTE RSRP −118.4 dBm, SINR 4 dB\n'
                                  'Confidence: Medium, nothing in the radio of the call or around it confirms it.')
    assert result['confidence'] == 'Medium' and result['shared_failure'] == ''
    result = evaluate(dns, {'lte_rsrp': -85, 'lte_sinr': 12})
    assert (result['rule'], result['cause'], result['domain']) == ('DNS', 'DNS', 'Protocol')
    assert 'No response from DNS' in result['evidence']
    # What the provider reports outside the radio comes after the radio (ticket #226): no QCI1 in poor coverage is coverage,
    # with good radio it still needs evidence of the fault location.
    voice = evaluate({'service': 'voice', 'failure_subcategory': 'No QCI1 bearer activation'}, {'lte_rsrp': -120})
    assert voice['cause'] == 'DL coverage'
    voice = evaluate({'service': 'voice', 'failure_subcategory': 'No QCI1 bearer activation'}, {'lte_rsrp': -90, 'lte_sinr': 10})
    assert voice['cause'] == 'Potential E2E Issue'
    # A Voice failure with good radio and nothing else is a potential E2E issue; a Data one is not identified.
    assert evaluate({'service': 'voice', 'result': 'Dropped'}, {'lte_rsrp': -80, 'lte_sinr': 15})['cause'] == 'Potential E2E Issue'
    assert evaluate({'test_name': 'Ping 40'}, {'lte_rsrp': -80})['rule'] == 'Not identified'
    # Any condition: a packet loss above 5 % holds without a failure description.
    assert evaluate({}, {'packet_loss': 12.5})['rule'] == 'Packet loss'
    # A Cutoff test with good radio has a low throughput.
    assert evaluate({'result': 'Cutoff'}, {'lte_rsrp': -80, 'lte_sinr': 15})['cause'] == 'Low throughput'


def test_good_radio_needs_the_radio_measured_and_reported_radio_takes_the_category_of_its_technology():
    # Without radio values, a Cutoff test or a Voice failure says nothing about the radio.
    assert evaluate({'result': 'Cutoff'}, {})['rule'] == 'Not identified'
    assert evaluate({'service': 'voice', 'result': 'Dropped'}, {})['rule'] == 'Not identified'
    assert evaluate({'service': 'voice', 'result': 'Dropped'}, {'nr_sinr': 12})['cause'] == 'Potential E2E Issue'
    interference = {'failure_classification': 'RF Problems', 'failure_category': 'Interference problem',
                    'failure_subcategory': 'DL interference problems'}
    # The category is generic; the technology of the call is a value of its own.
    # Several technologies: the most recent one; none named: none (the analysts choose it).
    for technology, found in (('5G', '5G - NR'), ('5G/4G', '5G - NR'), ('2G', '2G - GSM'), ('', '')):
        result = evaluate({**interference, 'failure_technology': technology}, {})
        assert (result['category'], result['cause'], result['technology']) == ('Interference', 'DL interference', found), technology
    # A rule without a technology of its own gives that of the radio measured at the failure before the most recent one.
    assert evaluate({**interference, 'failure_technology': '5G/4G'}, {'lte_rsrp': -95})['technology'] == '4G - LTE'
    assert evaluate({**interference, 'failure_technology': '5G/4G'}, {'nr_rsrp': -90})['technology'] == '5G - NR'
    # Without a Failure Technology, the technology of the call decides.
    assert evaluate({**interference, 'technology': 'NR SA'}, {})['technology'] == '5G - NR'
    coverage = evaluate({'failure_category': 'Coverage gaps (PLMN lost)', 'failure_technology': '5G SA'}, {})
    assert (coverage['category'], coverage['cause'], coverage['technology']) == ('Coverage', 'Coverage hole (no service)', '5G - NR')
    uplink = evaluate({'failure_subcategory': 'UL interference problems', 'failure_technology': '4G'}, {})
    assert (uplink['category'], uplink['cause'], uplink['technology']) == ('Interference', 'UL interference', '4G - LTE')


def test_rules_keep_to_their_services_and_disabled_rules_are_skipped():
    rules = nq_dta_rca.default_rules()
    voice_only = [dict(rule, services=['voice']) if rule['key'] == 'lte-coverage' else rule for rule in rules]
    assert evaluate({}, {'lte_rsrp': -120}, voice_only)['rule'] != 'Poor LTE coverage'
    disabled = [dict(rule, enabled=False) if rule['key'] == 'lte-coverage' else rule for rule in rules]
    assert evaluate({}, {'lte_rsrp': -120}, disabled)['rule'] != 'Poor LTE coverage'
    assert nq_dta_rca.compile_rules(disabled, nq_catalog.default_root_catalog())[0]['rule']['key'] == rules[0]['key']


def test_invalid_rules_say_what_is_wrong():
    rule = {'name': 'Weak', 'services': ['data'], 'match': 'all', 'category': 'Coverage', 'cause': '',
            'conditions': [{'input': 'lte_rsrp', 'op': 'lt', 'value': '-100'}]}
    assert nq_dta_rca.normalize_rules([rule], strict=True)[0]['conditions'][0]['value'] == -100
    for change, message in (({'conditions': [{'input': 'unknown', 'op': 'lt', 'value': 1}]}, 'choose the value'),
                            ({'conditions': [{'input': 'lte_rsrp', 'op': 'contains', 'value': 'x'}]}, 'how LTE RSRP'),
                            ({'conditions': [{'input': 'lte_rsrp', 'op': 'lt', 'value': 'weak'}]}, 'with a number'),
                            ({'conditions': [{'input': 'failure_text', 'op': 'contains', 'value': ' , '}]}, 'write the words'),
                            ({'category': '', 'cause': ''}, 'Root Category or the Root Cause')):
        with pytest.raises(ValueError, match=message):
            nq_dta_rca.normalize_rules([{**rule, **change}], strict=True)
    with pytest.raises(ValueError, match='repeated'):
        nq_dta_rca.normalize_rules([rule, rule], strict=True)
    with pytest.raises(ValueError, match='at least one rule'):
        nq_dta_rca.normalize_rules([], strict=True)


def voice_frame() -> pd.DataFrame:
    """Three Non-Qualified Voice calls: one in poor LTE coverage, one with a VoLTE core failure in good radio, one with good
    radio and no failure description; and a completed call."""
    return pd.DataFrame({
        'JOIN_ID': ['0xA1', '0xB2', '0xC3', '0xD4'],
        'Session_ID_A': [1, 2, 3, 4],
        'Operator': ['EE'] * 4,
        'Campaign': ['UK_Q3_2026'] * 4,
        'Session_Type': ['CALL'] * 4,
        'Call_Status': ['Failed', 'Failed', 'Dropped', 'Completed'],
        'status': ['Failed', 'Failed', 'Dropped', 'Completed'],
        'Call_Start_Time': ['2026-09-01 10:00:00', '2026-09-02 11:00:00', '2026-09-03 12:00:00', '2026-09-03 13:00:00'],
        'Technology': ['LTE'] * 4,
        'Failure_Classification': ['', 'VoLTE Problems', '', ''],
        'Failure_Category': ['', 'VoLTE Core', '', ''],
        'Failure_Subcategory': ['', 'VoLTE Core Failure', '', ''],
        '4G_RSRP_Avg_A': [-121.5, -80.0, -82.0, -75.0],
        '4G_SINR_Avg_A': [2.0, 15.0, 14.0, 20.0],
        'Cell_ID_A': ['123456', '123457', '123458', '1'],
    })


def setup_calls(client, tmp_path) -> dict[str, dict]:
    enable_module()
    add_cdr(tmp_path, 'UK_Voice_Q3.xlsx', 'voice', voice_frame())
    login(client)
    return {call['join_id']: call for call in query(client)['calls']}


def detail(client, call) -> dict:
    response = client.get(f"/api/non-qualified-calls/calls/{call['call_key']}")
    assert response.status_code == 200, response.text
    return response.json()['call']


def test_every_call_gets_the_dta_rca_in_its_fields_recommendation_and_panels(client, tmp_path):
    calls = setup_calls(client, tmp_path)
    assert set(calls) == {'0xA1', '0xB2', '0xC3'}
    # The inputs of the RCA are read from the CDR while indexing, in the units of the RCA.
    with core.repository.connection() as connection:
        inputs = {str(row['join_id']): json.loads(row['rca_inputs_json']) for row in connection.execute(
            'SELECT join_id, rca_inputs_json FROM nq_calls')}
    assert inputs['0xA1']['lte_rsrp'] == -121.5 and inputs['0xA1']['lte_sinr'] == 2.0
    coverage, core_failure, good = (detail(client, calls[key]) for key in ('0xA1', '0xB2', '0xC3'))
    # Its five fields come first in the RCA section, before those of the NetCheck RCA.
    state = client.get('/api/non-qualified-calls/state').json()
    keys = [field['key'] for field in state['fields']]
    assert keys[keys.index('netcheck_failure_classification') - 7:keys.index('netcheck_failure_classification')] == [
        'dta_rca_domain', 'dta_rca_category', 'dta_rca_cause', 'dta_rca_rule', 'dta_rca_confidence', 'shared_failure', 'dta_rca_evidence']
    assert state['dta_refs'] == nq_catalog.DTA_REFS and state['rca_sources']['dta'] == 'DT Analyzer RCA'
    assert (coverage['values']['dta_rca_domain'], coverage['values']['dta_rca_category'], coverage['values']['dta_rca_cause']) == (
        'RF', 'Coverage', 'DL coverage')
    assert coverage['values']['dta_rca_rule'] == 'Poor LTE coverage'
    assert '−121.5 dBm' in coverage['values']['dta_rca_evidence']
    assert core_failure['values']['dta_rca_cause'] == 'VoLTE core'
    assert (good['values']['dta_rca_category'], good['values']['dta_rca_cause']) == ('End-to-End', 'Potential E2E Issue')
    # The recommendation has its card after the NetCheck RCA, with the rule and the evidence.
    sources = {source['source']: source for source in coverage['rca_recommendation']['sources']}
    assert sources['dta']['label'] == 'DT Analyzer RCA' and sources['dta']['raw_category'] == 'Poor LTE coverage'
    assert sources['dta']['evidence'] and coverage['rca_recommendation']['recommendation']['category'] == 'Coverage'
    # The Root Cause Analysis counts the calls with it, and its root domain filters them.
    response = client.post('/api/non-qualified-calls/root-causes/stats', json={'filters': {}, 'source': 'dta'})
    assert response.status_code == 200, response.text
    stats = response.json()
    assert stats['source'] == 'dta' and stats['summary']['labelled'] == 3
    assert {item['value']: item['count'] for item in stats['domains']} == {'RF': 1, 'CORE': 1, 'E2E': 1}
    filtered = query(client, filters={'dta_domain': ['RF']})['calls']
    assert [call['join_id'] for call in filtered] == ['0xA1']
    # RCA Insights compares it with the other sources.
    insights = client.post('/api/non-qualified-calls/rca/insights', json={'filters': {}}).json()
    assert insights['coverage']['dta'] == 3
    assert {item['domain'] for item in insights['domains']['dta']} == {'RF', 'CORE', 'E2E'}
    assert {'selected_dta', 'netcheck_dta', 'script_dta'} <= set(insights['agreement']) and 'dta' in insights['confusion']
    # The table column of a field of the RCA reads it in the query, and the Excel export has it.
    columns = nq.field_sql({'source': 'dta', 'source_ref': 'dta_cause', 'key': 'dta_rca_cause'})
    assert columns == "COALESCE(dta_cause, '')"


def test_admins_change_the_rules_and_every_call_follows_them(client, tmp_path):
    calls = setup_calls(client, tmp_path)
    payload = client.get('/api/non-qualified-calls/dta-rca/rules').json()
    assert payload['rules'] == nq_dta_rca.default_rules() and payload['counts']['Poor LTE coverage'] == 1
    # A stricter coverage threshold leaves the call to the Voice rule of good radio.
    rules = [dict(rule, conditions=[{'input': 'lte_rsrp', 'op': 'lt', 'value': -125}]) if rule['key'] == 'lte-coverage' else rule
             for rule in payload['rules']]
    response = client.put('/api/non-qualified-calls/dta-rca/rules', json={'rules': rules})
    assert response.status_code == 200, response.text
    assert response.json()['calculated'] == 3 and 'Poor LTE coverage' not in response.json()['counts']
    assert detail(client, calls['0xA1'])['values']['dta_rca_cause'] == 'Potential E2E Issue'
    log = next(row for row in core.repository.list_logs(limit=50) if row['action'] == 'nq_dta_rca_rules')
    details = json.loads(log['details'])
    assert details['message'] == 'DT Analyzer RCA rules updated.'
    assert any(line.startswith('Rule changed: Poor LTE coverage') and '−125 dBm' in line for line in details['changes'])
    # A rule the editor cannot save tells why.
    response = client.put('/api/non-qualified-calls/dta-rca/rules',
                          json={'rules': [{'name': 'Broken', 'conditions': [], 'category': '', 'cause': ''}]})
    assert response.status_code == 400 and 'Root Category or the Root Cause' in response.json()['detail']
    # Default Rules brings the default rules back.
    response = client.put('/api/non-qualified-calls/dta-rca/rules', json={'rules': [], 'defaults': True})
    assert response.status_code == 200 and response.json()['rules'] == nq_dta_rca.default_rules()
    assert detail(client, calls['0xA1'])['values']['dta_rca_cause'] == 'DL coverage'
    # Only admins and super-admins change them; every user reads them.
    workspace_user('analyst', 'user-editor')
    login(client, 'analyst', 'analyst123')
    assert client.get('/api/non-qualified-calls/dta-rca/rules').status_code == 200
    assert client.put('/api/non-qualified-calls/dta-rca/rules', json={'rules': rules}).status_code == 403


def test_the_rules_travel_with_the_nq_calls_configuration(client, tmp_path):
    setup_calls(client, tmp_path)
    rules = [dict(rule, enabled=False) if rule['key'] == 'voice-e2e' else rule for rule in nq_dta_rca.default_rules()]
    nq_dta_rca.save_rules(core.repository, rules, 'super')
    document = json.loads(nq.export_configuration_document(core.repository))
    assert document['dta_rca_rules'] == rules
    current = json.loads(nq.export_configuration_document(core.repository))
    changed = dict(document, dta_rca_rules=nq_dta_rca.default_rules())
    lines = nq.configuration_changes(current, nq.predicted_configuration(current, changed))
    assert any(line.startswith('DT Analyzer RCA rules · Rule changed: Voice failure with good radio') for line in lines)
    nq.import_configuration_document(core.repository, json.dumps(changed))
    assert nq_dta_rca.load_rules(core.repository) == nq_dta_rca.default_rules()
    # The results follow the imported rules as soon as the calls are read.
    calls = {call['join_id']: call for call in query(client)['calls']}
    assert detail(client, calls['0xC3'])['values']['dta_rca_cause'] == 'Potential E2E Issue'


def test_a_change_of_the_catalog_calculates_the_calls_again(client, tmp_path):
    calls = setup_calls(client, tmp_path)
    catalog = nq.list_root_causes(core.repository)
    for item in catalog['domains']:
        item['previous'] = item['name']
        if item['name'] == 'RF':
            item['name'] = 'Radio'
    nq.save_root_causes(core.repository, catalog, False, 'super')
    # The rule gives Coverage, whose domain is renamed.
    values = detail(client, calls['0xA1'])['values']
    assert (values['dta_rca_category'], values['dta_rca_domain']) == ('Coverage', 'Radio')
    with core.repository.connection() as connection:
        tables = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert nq_dta_rca.RESULTS_TABLE in tables and nq.NQ_TABLE_TITLES[nq_dta_rca.RESULTS_TABLE] == 'NQ DT Analyzer RCA Results'


def test_the_catalog_keeps_the_values_the_rules_give(client, tmp_path):
    setup_calls(client, tmp_path)
    payload = client.get('/api/non-qualified-calls/root-causes').json()
    given = payload['dta_rules']
    assert {'Poor LTE coverage', 'LTE uplink at maximum power'} <= set(given['categories']['Coverage'])
    assert 'Device or test setup' in given['causes']['Device or test setup'] and 'Device' in given['domains']
    assert 'Configuration & Planning' not in given['categories']
    base = {kind: [{**item, 'previous': item['name']} for item in payload[kind]] for kind in ('domains', 'categories', 'causes')}

    def put(**changes):
        return client.put('/api/non-qualified-calls/root-causes', json={**base, 'require_to_close': False, **changes})

    def renamed(kind, name, new_name):
        return [dict(item, name=new_name) if item['name'] == name else item for item in base[kind]]

    # A category or cause a rule gives can be neither renamed nor removed, and a domain it gives cannot be removed.
    refused = put(categories=renamed('categories', 'Radio Link Quality', 'Link Quality'))
    assert refused.status_code == 400
    rules = given['categories']['Radio Link Quality']
    assert refused.json()['detail'] == (f'The Root Category "Radio Link Quality" is given by the DT Analyzer RCA rules "{rules[0]}", '
                                        f'"{rules[1]}", "{rules[2]}" and {len(rules) - 3} more; change those rules first to rename it.')
    refused = put(domains=[item for item in base['domains'] if item['name'] != 'Device'])
    assert refused.status_code == 400 and refused.json()['detail'].startswith('The domain "Device" is given by the DT Analyzer RCA rule ')
    # Also when the rule is disabled.
    nq_dta_rca.save_rules(core.repository, [dict(rule, enabled=rule['key'] != 'device') for rule in nq_dta_rca.load_rules(core.repository)], 'super')
    refused = put(causes=[item for item in base['causes'] if item['name'] != 'Device or test setup'])
    assert refused.status_code == 400 and refused.json()['detail'] == (
        'The Root Cause "Device or test setup" is given by the DT Analyzer RCA rule "Device or test setup"; '
        'change the rule first to remove it.')
    # Nothing changed; a change of case keeps the name the rules read, a domain is renamed with its categories and
    # causes, and a value no rule gives is renamed.
    assert nq.list_root_causes(core.repository)['domains'] == payload['domains']
    saved = put(domains=renamed('domains', 'RF', 'Radio'),
                categories=renamed('categories', 'Configuration & Planning', 'Configuration and Planning'),
                causes=renamed('causes', 'Device or test setup', 'Device or Test Setup'))
    assert saved.status_code == 200, saved.text
    assert saved.json()['dta_rules']['categories']['Radio Link Quality'] == given['categories']['Radio Link Quality']
    assert {item['name']: item['domain'] for item in saved.json()['categories']}['Radio Link Quality'] == 'Radio'
    # Once no rule gives it, it can go.
    rules = [dict(rule, category='Coverage') if rule['category'] == 'Radio Link Quality' else rule
             for rule in nq_dta_rca.load_rules(core.repository)]
    nq_dta_rca.save_rules(core.repository, rules, 'super')
    payload = client.get('/api/non-qualified-calls/root-causes').json()
    assert 'Radio Link Quality' not in payload['dta_rules']['categories']
    categories = [{**item, 'previous': item['name']} for item in payload['categories'] if item['name'] != 'Radio Link Quality']
    assert client.put('/api/non-qualified-calls/root-causes', json={**payload, 'categories': categories}).status_code == 200


def test_workspaces_with_the_former_name_of_its_fields_take_the_short_name(client, tmp_path):
    setup_calls(client, tmp_path)
    fields = nq.list_fields(core.repository)
    for field in fields:
        if field['key'] in nq.V27_FIELD_KEYS:
            field['label'] = field['label'].replace('DT Analyzer RCA', 'DriveTest Analyzer RCA')
            field['description'] = field['description'].replace('DT Analyzer RCA', 'DriveTest Analyzer RCA')
    nq._store_fields(core.repository, fields)
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V28_STATE_KEY, '')
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(core.repository)
    renamed = {field['key']: field for field in nq.list_fields(core.repository) if field['key'] in nq.V27_FIELD_KEYS}
    assert renamed['dta_rca_category']['label'] == 'DT Analyzer RCA Root Category'
    assert all('DriveTest Analyzer RCA' not in field['label'] + field['description'] for field in renamed.values())


def test_workspaces_with_the_ericsson_rca_name_take_the_radiologs_rca_name(client, tmp_path):
    setup_calls(client, tmp_path)
    fields = nq.list_fields(core.repository)
    for field in fields:
        if field['key'] == 'rca_suggested_category':
            field['label'] = 'Ericsson RCA Suggested Category'
            field['description'] = field['description'].replace('RadioLogs RCA', 'Ericsson RCA')
        if field['key'] == 'rca_evidence':
            field['label'] = 'My RCA Evidence'
    nq._store_fields(core.repository, fields)
    with core.repository.connection() as connection:
        connection.execute(f'INSERT OR REPLACE INTO {nq.NQ_DTA_RESULTS_TABLE} (dataset_id, source_row_id, evidence) VALUES (999, 1, ?)',
                           ('RSRP -118 dBm (Ericsson RCA, before the failure)',))
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V56_STATE_KEY, '')
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(core.repository)
    renamed = {field['key']: field for field in nq.list_fields(core.repository)}
    assert renamed['rca_suggested_category']['label'] == 'RadioLogs RCA Suggested Category'
    assert 'Ericsson RCA' not in renamed['rca_suggested_category']['description']
    assert renamed['rca_evidence']['label'] == 'My RCA Evidence'
    with core.repository.connection() as connection:
        evidence = connection.execute(f'SELECT evidence FROM {nq.NQ_DTA_RESULTS_TABLE} WHERE dataset_id = 999').fetchone()[0]
    assert evidence == 'RSRP -118 dBm (RadioLogs RCA, before the failure)'


def test_workspaces_with_the_logs_rca_name_take_the_radiologs_rca_name(client, tmp_path):
    setup_calls(client, tmp_path)
    fields = nq.list_fields(core.repository)
    for field in fields:
        if field['key'] == 'rca_suggested_category':
            field['label'] = 'Logs RCA Suggested Category'
            field['description'] = field['description'].replace('RadioLogs RCA', 'Logs RCA')
        if field['key'] == 'rca_evidence':
            field['label'] = 'My RCA Evidence'
    nq._store_fields(core.repository, fields)
    with core.repository.connection() as connection:
        connection.execute(f'INSERT OR REPLACE INTO {nq.NQ_DTA_RESULTS_TABLE} (dataset_id, source_row_id, evidence) VALUES (998, 1, ?)',
                           ('RSRP -118 dBm (Logs RCA, before the failure); SINR (RadioLogs RCA)',))
        connection.execute(f'INSERT OR REPLACE INTO {nq.NQ_RCA_RESULTS_TABLE} (join_id, original_join_id, values_json, source_file, '
                           "imported_by, imported_at) VALUES ('0xr1', '0xR1', '{}', 'Logs RCA run 20261209-111844.csv', 'x', 'y')")
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V58_STATE_KEY, '')
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(core.repository)
    renamed = {field['key']: field for field in nq.list_fields(core.repository)}
    assert renamed['rca_suggested_category']['label'] == 'RadioLogs RCA Suggested Category'
    assert 'RadioLogs RCA' in renamed['rca_suggested_category']['description']
    assert renamed['rca_evidence']['label'] == 'My RCA Evidence'
    with core.repository.connection() as connection:
        evidence = connection.execute(f'SELECT evidence FROM {nq.NQ_DTA_RESULTS_TABLE} WHERE dataset_id = 998').fetchone()[0]
        source = connection.execute(f"SELECT source_file FROM {nq.NQ_RCA_RESULTS_TABLE} WHERE join_id = '0xr1'").fetchone()[0]
    assert evidence == 'RSRP -118 dBm (RadioLogs RCA, before the failure); SINR (RadioLogs RCA)'
    assert source == 'RadioLogs RCA run 20261209-111844.csv'


def test_radiologs_rca_categories_without_a_root_cause_map_to_indeterminate(client, tmp_path):
    setup_calls(client, tmp_path)
    # A workspace catalog from before: Indeterminate without the RadioLogs RCA keywords nor its three causes.
    with core.repository.connection() as connection:
        current = nq_catalog.stored_root_catalog(nq._read_root_catalog(connection))
        for item in current['categories']:
            if item['name'] == 'Indeterminate':
                item['keywords'] = ['unclear', 'my word']
        current['causes'] = [item for item in current['causes']
                             if item['name'] not in {name for name, _category, _words in nq_catalog.RADIOLOGS_RCA_INDETERMINATE_CAUSES}]
        nq._write_root_catalog(connection, nq_catalog.normalize_root_catalog(current))
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V59_STATE_KEY, '')
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(core.repository)
    with core.repository.connection() as connection:
        catalog = nq_catalog.stored_root_catalog(nq._read_root_catalog(connection))
    category = next(item for item in catalog['categories'] if item['name'] == 'Indeterminate')
    assert category['keywords'][:2] == ['unclear', 'my word'] and 'other lte' in category['keywords'] and 'unknown' in category['keywords']
    causes = {item['name']: item for item in catalog['causes']}
    assert causes['No radio logs for the call']['category'] == 'Indeterminate'
    # The values of the RadioLogs RCA map: V1.2 (with the reason) to a cause, V1.1 (no subcategory) to the category.
    mapped = nq_rca.map_to_catalog('UNKNOWN', 'No logfile matched', catalog)
    assert (mapped['category'], mapped['cause']) == ('Indeterminate', 'No radio logs for the call')
    assert nq_rca.map_to_catalog('Other LTE', 'No radio rule matched', catalog)['cause'] == 'Radio OK: no radio cause found'
    assert nq_rca.map_to_catalog('Other GSM', 'GSM not analysed', catalog)['cause'] == 'Not analysed (GSM/UMTS)'
    assert nq_rca.map_to_catalog('Other NR', '', catalog)['category'] == 'Indeterminate'
    assert nq_rca.map_to_catalog('DL Interference LTE', '', catalog)['category'] == 'Interference'


def test_every_rule_gives_a_root_category_and_workspaces_get_its_categories(client, tmp_path):
    compiled = nq_dta_rca.compile_rules(nq_dta_rca.default_rules(), nq_catalog.normalize_root_catalog(nq_catalog.default_root_catalog()))
    assert all(entry['result']['category'] for entry in compiled), [entry['rule']['name'] for entry in compiled if not entry['result']['category']]
    setup_calls(client, tmp_path)
    # A former catalog (before ticket #139) of before V29, without the categories of the DT Analyzer RCA and with DNS
    # mapped to no category.
    catalog = nq_catalog.legacy_root_catalog()
    catalog['categories'] = [item for item in catalog['categories'] if item['name'] not in nq_catalog.LEGACY_DTA_CATEGORIES]
    for item in catalog['causes']:
        if item['name'] in nq_catalog.LEGACY_CAUSE_CATEGORIES:
            item['category'] = ''
    # Stored as it was then: today the catalog keeps the categories the rules give.
    with core.repository.connection() as connection:
        nq._write_root_catalog(connection, nq_catalog.normalize_root_catalog(catalog))
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V29_STATE_KEY, '')
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(core.repository)
    root = nq.list_root_causes(core.repository)
    assert set(nq_catalog.LEGACY_DTA_CATEGORIES) <= {item['name'] for item in root['categories']}
    causes = {item['name']: item for item in root['causes']}
    assert causes['DNS']['category'] == 'Protocol / Server' and causes['DNS']['domain'] == 'Protocol'
    assert causes['Low throughput']['category'] == 'RAN Performance'
    log = next(row for row in core.repository.list_logs(limit=50) if row['action'] == 'nq_root_causes' and 'DT Analyzer' in row['details'])
    assert json.loads(log['details'])['causes_mapped'] == len(nq_catalog.LEGACY_CAUSE_CATEGORIES)
    # V47 then moves the completed former catalog onto the current one.
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V47_STATE_KEY, '')
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(core.repository)
    causes = {item['name']: item for item in nq.list_root_causes(core.repository)['causes']}
    assert causes['DNS']['category'] == 'Server & Protocol' and causes['Low throughput']['category'] == 'Capacity'
    # A current catalog takes nothing from V29.
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V29_STATE_KEY, '')
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    before = nq.list_root_causes(core.repository)
    nq.ensure_nq_tables(core.repository)
    assert nq.list_root_causes(core.repository)['categories'] == before['categories']


def test_the_netcheck_values_find_their_root_category_in_the_catalog(client, tmp_path):
    setup_calls(client, tmp_path)
    root = nq.list_root_causes(core.repository)
    rule = {**(root.get('rule') or nq.DEFAULT_ROOT_CAUSE_RULE), 'comments': False, 'comment_domain': False}

    def suggest(classification, category, subcategory='', comment='', technology='LTE'):
        return nq_rca.suggest_from_text({'failure_classification': classification, 'failure_category': category,
                                         'failure_subcategory': subcategory, 'failure_comment': comment, 'technology': technology,
                                         'failure_technology': ''}, root, rule)
    # A cause of the catalog gives its Root Category (ticket #139: the category of the cause found).
    assert suggest('Protocol_Problems', 'DNS', 'No response from DNS')['category'] == 'Server & Protocol'
    found = suggest('AAA Problems', 'Registration reject')
    assert (found['domain'], found['category'], found['cause']) == ('CORE', 'Registration & Authentication', 'Registration or attach reject')
    assert suggest('AAA Problems', 'Tracking Area Update', 'No response')['cause'] == 'Potential E2E Issue'
    assert suggest('VoLTE Problems', 'VoLTE Core', 'VoLTE Core Failure')['category'] == 'Voice Core (IMS)'
    # The Failure Comment counts only when the Failure Category and Subcategory give nothing.
    found = suggest('RAN Problems', 'RRC layer', 'No answer to RRC Connection Request', 'LTE(P): EARFCN 6300 / PCI 63')
    assert (found['category'], found['cause'], found['technology']) == ('Radio Signalling', 'No answer to RRC connection request', '4G - LTE')
    assert suggest('RAN Problems', '', '', 'no answer to RRC conn req')['cause'] == 'No answer to RRC connection request'
    # The RadioLogs RCA too: a cause without a category of its own takes that of the catalog.
    assert nq_rca.map_to_catalog('', 'DNS', root)['category'] == 'Server & Protocol'
    # A former catalog (before ticket #139) whose categories have no keywords gets the defaults once (V32); those it gave
    # them stay.
    catalog = nq_catalog.legacy_root_catalog()
    for item in catalog['categories']:
        if item['name'] in nq_catalog.LEGACY_DTA_CATEGORY_KEYWORDS:
            item['keywords'] = ['my words'] if item['name'] == 'Core Network' else []
    with core.repository.connection() as connection:
        nq._write_root_catalog(connection, nq_catalog.normalize_root_catalog(catalog))
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V32_STATE_KEY, '')
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(core.repository)
    keywords = {item['name']: item['keywords'] for item in nq.list_root_causes(core.repository)['categories']}
    assert keywords['Authentication & Registration'] == list(nq_catalog.LEGACY_DTA_CATEGORY_KEYWORDS['Authentication & Registration'])
    assert keywords['Core Network'] == ['my words']
    log = next(row for row in core.repository.list_logs(limit=50) if row['action'] == 'nq_root_causes' and 'Keywords' in row['details'])
    assert 'Core Network' not in json.loads(log['details'])['categories']
    # The current catalog takes no keywords from V32.
    with core.repository.connection() as connection:
        nq._write_root_catalog(connection, nq_catalog.normalize_root_catalog(nq_catalog.default_root_catalog()))
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V32_STATE_KEY, '')
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(core.repository)
    assert {item['name']: item['keywords'] for item in nq.list_root_causes(core.repository)['categories']} == {
        name: list(words) for name, _domain, words in nq_catalog.DEFAULT_CATEGORIES}


def test_the_netcheck_bler_problems_of_the_ran_find_their_root_category(client, tmp_path):
    # NetCheck classifies the BLER problems as RAN Problems; the catalog must still give them a Root Category.
    setup_calls(client, tmp_path)
    root = nq.list_root_causes(core.repository)
    rule = {**(root.get('rule') or nq.DEFAULT_ROOT_CAUSE_RULE), 'comments': False, 'comment_domain': False}
    found = nq_rca.suggest_from_text({'failure_classification': 'RAN_Problems', 'failure_category': 'BLER Problems',
                                      'failure_subcategory': 'High UL BLER', 'failure_comment': '', 'technology': 'LTE',
                                      'failure_technology': ''}, root, rule)
    # No cause matches in the domain of the Failure Classification: the whole catalog is read, and the domain is that of
    # the category found.
    assert (found['domain'], found['category'], found['cause']) == ('RF', 'Radio Link Quality', 'High UL BLER'), found


def test_it_learns_from_the_decisions_of_the_analysts_when_asked(client, tmp_path):
    enable_module()
    frame = pd.DataFrame({
        'JOIN_ID': [f'0xE{index}' for index in range(4)], 'Session_ID_A': [1, 2, 3, 4], 'Operator': ['EE'] * 4,
        'Campaign': ['UK_Q3_2026'] * 4, 'Session_Type': ['CALL'] * 4, 'Call_Status': ['Dropped'] * 4, 'status': ['Dropped'] * 4,
        'Call_Start_Time': [f'2026-09-0{index + 1} 10:00:00' for index in range(4)], 'Technology': ['LTE'] * 4,
        '4G_RSRP_Avg_A': [-80.0] * 4, '4G_SINR_Avg_A': [15.0] * 4, 'Cell_ID_A': ['1', '2', '3', '4'],
    })
    add_cdr(tmp_path, 'UK_Voice_Q3.xlsx', 'voice', frame)
    login(client)
    calls = {call['join_id']: call for call in query(client)['calls']}
    for key in ('0xE0', '0xE1', '0xE2'):
        response = client.patch(f"/api/non-qualified-calls/calls/{calls[key]['call_key']}",
                                json={'changes': {'root_category': 'Coverage', 'root_cause': 'LOS but weak signal'}})
        assert response.status_code == 200, response.text
    # Off by default: the rule gives every call its root cause.
    assert detail(client, calls['0xE3'])['values']['dta_rca_cause'] == 'Potential E2E Issue'
    payload = client.get('/api/non-qualified-calls/dta-rca/rules').json()
    assert payload['settings'] == {'learn': False} and payload['learned'] == 0
    response = client.put('/api/non-qualified-calls/dta-rca/rules', json={'rules': payload['rules'], 'learn': True})
    assert response.status_code == 200 and response.json()['settings'] == {'learn': True}
    # The undecided call takes what the analysts gave the three others of its pattern; a decided one learns from the
    # two others only (its own decision never counts).
    learned = detail(client, calls['0xE3'])
    assert (learned['values']['dta_rca_category'], learned['values']['dta_rca_cause'], learned['values']['dta_rca_domain']) == (
        'Coverage', 'LOS but weak signal', 'RF')
    assert learned['values']['dta_rca_rule'] == 'Voice failure with good radio'
    assert learned['values']['dta_rca_evidence'].startswith('Learned from the analysts: 3 of the 3 other calls')
    source = next(item for item in learned['rca_recommendation']['sources'] if item['source'] == 'dta')
    assert source['learned'] and source['category'] == 'Coverage'
    assert detail(client, calls['0xE0'])['values']['dta_rca_evidence'].startswith('Learned from the analysts: 2 of the 2 other calls')
    assert client.get('/api/non-qualified-calls/dta-rca/rules').json()['learned'] == 4
    log = next(row for row in core.repository.list_logs(limit=50) if row['action'] == 'nq_dta_rca_learning')
    assert json.loads(log['details'])['learn'] is True
    # Learning again writes only the rows that change (rewriting every one made the next change of an analyst wait).
    with core.repository.connection() as connection:
        connection.execute(f"CREATE TRIGGER kept_rows BEFORE DELETE ON {nq.NQ_DTA_LEARNED_TABLE} "
                           "BEGIN SELECT RAISE(ABORT, 'a row that did not change was written again'); END")
    core.repository.set_workspace_state(nq_dta_rca.LEARNED_FINGERPRINT_STATE_KEY, 'another')
    assert nq._refresh_dta_learning(core.repository) == 4
    with core.repository.connection() as connection:
        connection.execute('DROP TRIGGER kept_rows')
    # A decision less leaves two others for the undecided call, and one for each decided call: they go back to the rule.
    client.patch(f"/api/non-qualified-calls/calls/{calls['0xE2']['call_key']}", json={'changes': {'root_category': '', 'root_cause': ''}})
    assert detail(client, calls['0xE3'])['values']['dta_rca_cause'] == 'LOS but weak signal'
    assert detail(client, calls['0xE0'])['values']['dta_rca_cause'] == 'Potential E2E Issue'
    # The setting travels with the configuration; off again, every call takes its rule.
    assert json.loads(nq.export_configuration_document(core.repository))['dta_rca_settings'] == {'learn': True}
    client.put('/api/non-qualified-calls/dta-rca/rules', json={'rules': payload['rules'], 'learn': False})
    assert detail(client, calls['0xE3'])['values']['dta_rca_cause'] == 'Potential E2E Issue'


def test_what_it_learned_comes_back_after_a_reindex(client, tmp_path):
    enable_module()
    frame = pd.DataFrame({
        'JOIN_ID': [f'0xE{index}' for index in range(4)], 'Session_ID_A': [1, 2, 3, 4], 'Operator': ['EE'] * 4,
        'Campaign': ['UK_Q3_2026'] * 4, 'Session_Type': ['CALL'] * 4, 'Call_Status': ['Dropped'] * 4, 'status': ['Dropped'] * 4,
        'Call_Start_Time': [f'2026-09-0{index + 1} 10:00:00' for index in range(4)], 'Technology': ['LTE'] * 4,
        '4G_RSRP_Avg_A': [-80.0] * 4, '4G_SINR_Avg_A': [15.0] * 4, 'Cell_ID_A': ['1', '2', '3', '4'],
    })
    add_cdr(tmp_path, 'UK_Voice_Q3.xlsx', 'voice', frame)
    login(client)
    calls = {call['join_id']: call for call in query(client)['calls']}
    for key in ('0xE0', '0xE1', '0xE2'):
        client.patch(f"/api/non-qualified-calls/calls/{calls[key]['call_key']}",
                     json={'changes': {'root_category': 'Coverage', 'root_cause': 'LOS but weak signal'}})
    rules = client.get('/api/non-qualified-calls/dta-rca/rules').json()['rules']
    client.put('/api/non-qualified-calls/dta-rca/rules', json={'rules': rules, 'learn': True})
    assert client.get('/api/non-qualified-calls/dta-rca/rules').json()['learned'] == 4
    # A Reindex removes what the rows of every CDR learned and gives their results the same count and row numbers: the
    # calls learn again.
    assert client.post('/api/non-qualified-calls/reindex').status_code == 200
    calls = {call['join_id']: call for call in query(client)['calls']}
    assert client.get('/api/non-qualified-calls/dta-rca/rules').json()['learned'] == 4
    assert detail(client, calls['0xE3'])['values']['dta_rca_cause'] == 'LOS but weak signal'
    # A workspace a Reindex left without what it learned, with the fingerprint of before (without the indexed CDRs),
    # learns again once.
    with core.repository.connection() as connection:
        connection.execute(f'DELETE FROM {nq.NQ_DTA_LEARNED_TABLE}')
        decisions = connection.execute(f"SELECT call_key, root_category, root_cause FROM {nq.NQ_CALL_TRACKING_TABLE} "
                                       "WHERE root_category <> '' OR root_cause <> '' ORDER BY call_key").fetchall()
        results = tuple(connection.execute(f'SELECT COUNT(*), MAX(rowid) FROM {nq.NQ_DTA_RESULTS_TABLE}').fetchone())
    before = json.dumps([core.repository.get_workspace_state(nq_dta_rca.FINGERPRINT_STATE_KEY), results,
                         [tuple(row) for row in decisions]], default=str)
    core.repository.set_workspace_state(nq_dta_rca.LEARNED_FINGERPRINT_STATE_KEY, hashlib.sha1(before.encode('utf-8')).hexdigest())
    query(client)
    assert client.get('/api/non-qualified-calls/dta-rca/rules').json()['learned'] == 4


def test_the_lack_of_resources_is_found_from_the_provider_and_from_the_cdr_itself():
    # The provider reports insufficient resources of the core: before the reject is taken for an authentication one.
    found = evaluate({'failure_category': 'PDU Session Establishment Reject', 'failure_subcategory': 'Insufficient resources'}, {})
    assert (found['rule_key'], found['category'], found['cause']) == ('core-resources', 'Session & Mobility Management', 'Insufficient resources')
    # The signalling of the CDR itself, without any RCA of the provider: the network rejected the RRC connection.
    found = evaluate({}, {'failure_events': '[RRCConnectionRequest]->[RRCConnectionReject]'})
    assert (found['rule_key'], found['category'], found['cause']) == ('access-rejected', 'Capacity', 'Access rejected (no resources)')
    assert found['evidence'].startswith('Signalling events contains “rrcconnectionreject”')
    assert evaluate({}, {'failure_events': '[RRCConnectionReestablishmentReject]'})['rule_key'] != 'access-rejected'
    # A test cut off with good radio on a carrier that gave it few of its resource blocks: a loaded cell.
    radio = {'lte_rsrp': -85.0, 'lte_sinr': 15.0}
    found = evaluate({'result': 'Cutoff'}, {**radio, 'lte_dl_rbs': 12.0, 'lte_dl_bandwidth': 20.0})
    assert (found['rule_key'], found['category'], found['cause']) == ('cell-load', 'Capacity', 'Cell overload')
    assert 'LTE DL resource blocks used 12 % (< 25 %)' in found['evidence']
    assert evaluate({'result': 'Cutoff'}, {**radio, 'lte_dl_rbs': 80.0, 'lte_dl_bandwidth': 20.0})['rule_key'] == 'low-throughput'
    # The resource blocks of the carrier: LTE by its bandwidth, NR at 30 kHz in TDD bands and wide carriers, else 15 kHz.
    assert nq_dta_rca.resource_block_share(50, 20, 'LTE') == 50.0
    assert nq_dta_rca.resource_block_share(136.5, 100, 'NR', 'n78') == 50.0
    assert nq_dta_rca.resource_block_share(26, 10, 'NR', 'n28') == 50.0
    assert nq_dta_rca.resource_block_share(None, 20, 'LTE') is None and nq_dta_rca.resource_block_share(10, 7, 'NR') is None


def test_the_network_around_the_call_finds_holes_overshooting_pci_collisions_outages_and_ping_pongs():
    weak = {'lte_rsrp': -116.0, 'lte_sinr': 1.0}
    note = 'Network Inventory: nearest site 12 (Vodafone) at 7.00 km'
    found = evaluate({}, {**weak, 'nearest_site_distance': 7.0, 'nearest_site_isd_ratio': 2.3, 'network_note': note})
    assert (found['rule_key'], found['category'], found['cause'], found['technology']) == (
        'coverage-hole', 'Coverage', 'Large distance to the nearest site', '4G - LTE')
    assert found['evidence'].endswith(f'\n{note}\nConfidence: Medium, nothing in the radio of the call or around it confirms it.')
    assert evaluate({}, {'nearest_site_isd_ratio': 2.3})['rule_key'] == 'no-service-hole'
    # Served from beyond twice the inter-site distance of its site: overshooting, in NR alone too; not where sites are far apart.
    far = {'serving_distance': 3.0, 'serving_isd_ratio': 2.5, 'nearest_site_isd_ratio': .4}
    # With interference and a fair signal, overshooting; with a weak signal, coverage served from a far site (ticket #226).
    found = evaluate({}, {'lte_rsrp': -100.0, 'lte_sinr': 1.0, **far})
    assert (found['rule_key'], found['category'], found['cause'], found['technology']) == (
        'overshooting', 'Interference', 'Overshooting or excessive cell overlap', '4G - LTE')
    found = evaluate({}, {**weak, **far})
    assert (found['rule_key'], found['category'], found['cause']) == ('overshooting-coverage', 'Coverage', 'Served from a far site (overshooting)')
    found = evaluate({'failure_technology': '5G SA'}, {'nr_rsrp': -100.0, 'nr_sinr': -2.0, **far})
    assert (found['rule_key'], found['category'], found['technology']) == ('nr-overshooting', 'Interference', '5G - NR')
    assert evaluate({}, {**weak, **far, 'serving_isd_ratio': 1.2})['rule_key'] == 'lte-coverage'
    # A cell around with the PCI and channel of its own, with interference.
    found = evaluate({}, {'lte_rsrp': -95.0, 'lte_sinr': .5, 'pci_collisions': 2})
    assert (found['rule_key'], found['cause']) == ('pci-collision', 'PCI Collision/PCI MOD 3 Collision')
    # Cells out of service on its sites, when its radio suffered.
    found = evaluate({}, {'lte_rsrp': -108.0, 'lte_sinr': 8.0, 'cells_out_of_service': 3})
    assert (found['rule_key'], found['category'], found['cause']) == ('cell-outage', 'Network Operations', 'Cell/Site Outage')
    assert evaluate({}, {'lte_rsrp': -90.0, 'lte_sinr': 12.0, 'cells_out_of_service': 3})['rule_key'] != 'cell-outage'
    # Back and forth between two cells, once the radio is not the cause.
    found = evaluate({'service': 'voice', 'result': 'Dropped'}, {'lte_rsrp': -90.0, 'lte_sinr': 12.0, 'ping_pong': 2})
    assert (found['rule_key'], found['category'], found['cause'], found['technology']) == ('ping-pong', 'Mobility', 'Ping-pong handover', '4G - LTE')


def test_workspaces_with_rules_of_their_own_take_the_new_default_rules_and_catalog_values(client, tmp_path):
    setup_calls(client, tmp_path)
    added = nq_dta_rca.ADDED_RULES[2]
    custom = {'key': 'mine', 'name': 'My rule', 'enabled': True, 'services': [], 'match': 'all',
              'conditions': [{'input': 'failure_text', 'op': 'contains', 'value': 'my failure'}], 'category': 'End-to-End', 'cause': ''}
    before = [custom, *(rule for rule in v10_default_rules() if rule['key'] not in added)]
    core.repository.set_workspace_state(nq_dta_rca.RULES_STATE_KEY, json.dumps(before))
    # A former catalog (before ticket #139) without the category and causes V31 adds to it.
    catalog = nq_catalog.legacy_root_catalog()
    catalog['categories'] = [item for item in catalog['categories'] if item['name'] != 'RAN Capacity']
    catalog['causes'] = [item for item in catalog['causes'] if item['name'] not in nq_catalog.LEGACY_DTA_CAUSES]
    with core.repository.connection() as connection:
        nq._write_root_catalog(connection, nq_catalog.normalize_root_catalog(catalog))
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V31_STATE_KEY, '')
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(core.repository)
    keys = [rule['key'] for rule in nq_dta_rca.load_rules(core.repository)]
    # Its own rule stays first; each new rule follows the default rule before it.
    assert keys[0] == 'mine' and set(added) <= set(keys)
    assert keys[keys.index('device') + 1:keys.index('device') + 3] == ['core-resources', 'access-rejected']
    assert keys[keys.index('timeout') + 1:keys.index('timeout') + 3] == ['nr-cell-load', 'cell-load']
    root = nq.list_root_causes(core.repository)
    causes = {item['name']: item for item in root['causes']}
    assert 'RAN Capacity' in {item['name'] for item in root['categories']}
    assert causes['Access rejected (no resources)']['category'] == 'RAN Capacity' and causes['Ping-pong handover']['category'] == 'Mobility LTE'
    log = next(row for row in core.repository.list_logs(limit=50) if row['action'] == 'nq_dta_rca_rules')
    assert json.loads(log['details'])['message'] == 'New default rules of the DT Analyzer RCA added to the rules of the workspace.'
    # Once: the rules a workspace removes afterwards do not come back.
    core.repository.set_workspace_state(nq_dta_rca.RULES_STATE_KEY, json.dumps(before))
    nq.ensure_nq_tables(core.repository)
    assert [rule['key'] for rule in nq_dta_rca.load_rules(core.repository)] == [rule['key'] for rule in before]


def test_the_network_inventory_gives_the_calls_the_network_around_them(client, tmp_path):
    from tests.nq.test_nq_call_map import prepare

    calls = prepare(client, tmp_path)
    # V1 started on a cell whose PCI and channel a cell of the next site has, and its SINR is low: a PCI collision.
    values = detail(client, calls['V1'])['values']
    assert (values['dta_rca_rule'], values['dta_rca_category'], values['dta_rca_cause']) == (
        'PCI collision', 'Interference', 'PCI Collision/PCI MOD 3 Collision')
    assert 'PCI collisions around 1 (≥ 1)' in values['dta_rca_evidence']
    assert 'Network Inventory: served from Site 70002 (Vodafone)' in values['dta_rca_evidence']
    # The cells of the call and its PCIs were indexed with it.
    with core.repository.connection() as connection:
        inputs = json.loads(connection.execute(f"SELECT rca_inputs_json FROM {nq.NQ_CALLS_TABLE} WHERE join_id = 'V1'").fetchone()[0])
    assert inputs['cell_pcis'] == '[101]->[206]' and inputs['end_latitude'] == 51.511 and 'LTE E-UTRA 3' in inputs['cell_trace']


def test_the_help_lists_every_default_rule_in_its_order():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / 'help' / 'dt-analyzer-rca.md').read_text(encoding='utf-8')
    section = text.split('\n## Default rules\n', 1)[1].split('\n## ', 1)[0]
    for number, rule in enumerate(nq_dta_rca.default_rules(), 1):
        assert f"| {number} | {rule['name']} |" in section, rule['name']


def test_the_evidence_shows_the_radio_of_each_source_on_its_own_line():
    # The NetCheck comment gives the averages of the whole call per technology; the RadioLogs RCA the LTE PCell before the failure.
    call = {'failure_classification': 'E2E Trace Required', 'failure_category': 'Packet Loss',
            'failure_subcategory': 'No answer to Hello Message',
            'failure_comment': 'IPADDR=3.5.245.241 (ENDC-5G)Mean RSRP, Mean SINR, %RSRP<=-115dBm, %SINR<=0dB : -71.54dBm 6.77dB 0% 12% '
                               '(ENDC-4G)Mean RSRP, Mean SINR, %RSRP<=-115dBm, %SINR<=0dB : -80,2dBm 4,10dB 1% 20%'}
    ericsson = nq_dta_rca.ericsson_inputs('LTE PCell RSRP=-82.8 dBm, SINR=5.2375, TxPower=-13.0; none of the Poor Coverage / '
                                          'Mobility Issue / DL Interference / UL Interference LTE conditions matched.')
    assert ericsson == {'eri_lte_rsrp': -82.8, 'eri_lte_sinr': 5.24, 'eri_tx_power': -13.0}
    found = evaluate(call, {'lte_rsrp': -80.2, 'lte_sinr': 4.1, **ericsson})
    assert found['rule'] == 'Packet loss'
    assert found['evidence'].split('\n') == [
        'Failure description contains “packet loss”',
        'Provider description: E2E Trace Required · Packet Loss · No answer to Hello Message · IPADDR=3.5.245.241',
        'Radio (RadioLogs RCA, before the failure): LTE PCell RSRP −82.8 dBm, SINR 5.24 dB, UE Tx Power −13 dBm',
        'Call average (provider comment): ENDC-5G mean RSRP −71.54 dBm, mean SINR 6.77 dB (RSRP ≤ −115 dBm in 0 %, SINR ≤ 0 dB in '
        '12 % of the samples) · ENDC-4G mean RSRP −80.2 dBm, mean SINR 4.1 dB (RSRP ≤ −115 dBm in 1 %, SINR ≤ 0 dB in 20 % of the samples)',
        'Confidence: Low, only descriptions of the failure decided it.']
    # Both sides: the worst radio of each technology, the highest power; no value of a side without measurements.
    assert nq_dta_rca.ericsson_inputs('A: NR PCell RSRP=-110.0 dBm < RSRP_Low=-107 dBm; no NCell found. | B: LTE PCell RSRP=-90.8 dBm, '
                                      'SINR=5.25, TxPower=nan; none matched. | C: Anchor Access = GSM; no radio') == {
        'eri_nr_rsrp': -110.0, 'eri_lte_rsrp': -90.8, 'eri_lte_sinr': 5.25,
        'eri_sides': {'A': {'nr_rsrp': -110.0}, 'B': {'lte_rsrp': -90.8, 'lte_sinr': 5.25}}}
    assert nq_dta_rca.ericsson_inputs('') == {} and nq_dta_rca.provider_averages('No SYNCACK') == []
    # The Layer3 Log at the failure comes before the RadioLogs RCA, which comes before the average of the CDR.
    logged = evaluate({}, {'l3_lte_rsrp_end': -119.0, 'l3_tx_max': 23.0, 'eri_lte_rsrp': -100.0, 'lte_rsrp': -90.0})
    assert 'Radio (Layer3 Log, at the failure): LTE PCell RSRP −119 dBm, UE Tx Power (maximum) 23 dBm' in logged['evidence']


def test_the_rsrp_at_the_failure_reads_the_most_precise_source():
    outage = {'cells_out_of_service': 1}
    # The average of the CDR is good, the RadioLogs RCA measured a weak coverage before the failure: a cell out of service.
    found = evaluate({}, {**outage, 'lte_rsrp': -80.0, 'eri_lte_rsrp': -112.0})
    assert found['rule_key'] == 'cell-outage'
    assert found['evidence'].startswith('Cells out of service on its sites 1 (≥ 1); RSRP at the failure (LTE, RadioLogs RCA, before '
                                        'the failure) −112 dBm (< −105 dBm)')
    # The Layer3 Log at the failure goes first, and the CDR average when nothing else measured it.
    assert evaluate({}, {**outage, 'l3_lte_rsrp_end': -80.0, 'eri_lte_rsrp': -112.0})['rule_key'] != 'cell-outage'
    assert 'RSRP at the failure (LTE, CDR, call average) −110 dBm' in evaluate({}, {**outage, 'lte_rsrp': -110.0})['evidence']
    # The RadioLogs RCA values are inputs of the rules editor, never read from the CDR.
    groups = {item['key']: item['group'] for item in nq_dta_rca.inputs_catalog()}
    assert {key for key, group in groups.items() if group == 'RadioLogs RCA'} == set(nq_dta_rca.ERICSSON_INPUTS) == {
        'eri_lte_rsrp', 'eri_lte_sinr', 'eri_nr_rsrp', 'eri_nr_sinr', 'eri_tx_power', 'eri_neighbour_delta'}
    assert not set(nq_dta_rca.ERICSSON_INPUTS) & set(nq_dta_rca.CDR_INPUTS)


def test_the_radio_of_each_side_is_read_and_shown_apart():
    # The RadioLogs RCA writes each side of the call apart: A failed in LTE with a stronger neighbour, B measured NR.
    ericsson = nq_dta_rca.ericsson_inputs(
        'A: LTE PCell RSRP=-108.5 dBm < RSRP_Low=-107 dBm; stronger inter-freq LTE NCell: EARFCN=1363.0, PCI=455.0, RSRP diff=15.5 dB '
        '> thr=10 dB. | B: NR PCell RSRP=-105.8 dBm >= RSRP_Low, SINR=-0.8 dB < SINR_Low=0 dB; no stronger intra-frequency NR NCell found.')
    assert ericsson['eri_neighbour_delta'] == 15.5
    assert ericsson['eri_sides'] == {'A': {'lte_rsrp': -108.5, 'lte_neighbour_delta': 15.5}, 'B': {'nr_rsrp': -105.8, 'nr_sinr': -0.8}}
    # The Failure Side of the CDR (MO = A, MT = B), else the failure description when it names one side only.
    assert nq_dta_rca.failed_side({}, {'failure_side': 'MT'}) == 'B'
    assert nq_dta_rca.failed_side({'failure_comment': 'MO active 4G AAA TAU reject. MO during call'}, {}) == 'A'
    assert nq_dta_rca.failed_side({'failure_comment': 'MO and MT dropped'}, {}) == ''
    assert nq_dta_rca.radio_line(ericsson, 'A') == ('Radio (RadioLogs RCA, before the failure): A (failed side): LTE PCell RSRP −108.5 dBm; '
                                                    'strongest LTE neighbour 15.5 dB above the PCell | B: NR PCell RSRP −105.8 dBm, SINR −0.8 dB')
    # The Layer3 Log of each UE goes first; the RSRP at the failure is that of the side that failed, not the worst of both.
    sides = {'l3_sides': {'A': {'lte_rsrp': -95.0}, 'B': {'lte_rsrp': -120.0}}, 'l3_lte_rsrp_end': -120.0, 'cells_out_of_service': 1}
    assert evaluate({}, {**sides, 'failure_side': 'MO'})['rule_key'] != 'cell-outage'
    found = evaluate({}, {**sides, 'failure_side': 'MT'})
    assert found['rule_key'] == 'cell-outage'
    assert 'RSRP at the failure (LTE, UE B, Layer3 Log, at the failure) −120 dBm' in found['evidence']
    assert 'Radio (Layer3 Log, at the failure): A: LTE PCell RSRP −95 dBm | B (failed side): LTE PCell RSRP −120 dBm' in found['evidence']
    # Without a known side, the worst of both as before.
    assert evaluate({}, sides)['rule_key'] == 'cell-outage'


def test_importing_or_deleting_the_ericsson_rca_calculates_its_calls_again(client, tmp_path):
    calls = setup_calls(client, tmp_path)
    assert 'RadioLogs RCA' not in detail(client, calls['0xC3'])['values']['dta_rca_evidence']
    csv = ('JOIN_ID,RCA_Suggested_Category,RCA_Suggested_Cause,RCA_Evidence\n'
           '0xC3,Poor Coverage LTE,Coverage,"LTE PCell RSRP=-118.0 dBm < RSRP_Low=-107 dBm, SINR=1.5, TxPower=21.0; no NCell found."\n')
    response = client.post('/api/non-qualified-calls/rca/import', files={'file': ('rca.csv', io.BytesIO(csv.encode()), 'text/csv')})
    assert response.status_code == 200, response.text
    assert json.loads(core.repository.get_workspace_state(nq.DTA_ERICSSON_STATE_KEY)) == ['0xc3']
    evidence = detail(client, calls['0xC3'])['values']['dta_rca_evidence']
    assert 'Radio (RadioLogs RCA, before the failure): LTE PCell RSRP −118 dBm, SINR 1.5 dB, UE Tx Power 21 dBm' in evidence
    assert not core.repository.get_workspace_state(nq.DTA_ERICSSON_STATE_KEY)
    assert 'RadioLogs RCA' not in detail(client, calls['0xA1'])['values']['dta_rca_evidence']
    nq.clear_rca_results(core.repository, 'admin')
    query(client)
    assert 'RadioLogs RCA' not in detail(client, calls['0xC3'])['values']['dta_rca_evidence']


def test_the_radio_of_the_failed_and_the_other_side_decides_before_the_causes_the_provider_reports():
    lte_handover = {'l3_sides': {'A': {'lte_rsrp': -108.48, 'lte_sinr': -3.57, 'tx_power': 17.7, 'lte_neighbour_delta': 4.9},
                                 'B': {'nr_rsrp': -105.84, 'nr_sinr': -0.83, 'tx_power': 21.5}}}
    ericsson = nq_dta_rca.ericsson_inputs('A: LTE PCell RSRP=-108.5 dBm < RSRP_Low=-107 dBm; stronger inter-freq LTE NCell: EARFCN=1363.0, '
                                          'PCI=455.0, RSRP diff=15.5 dB > thr=10 dB. | B: NR PCell RSRP=-105.8 dBm >= RSRP_Low, SINR=-0.8 dB')
    # A TAU reject on the caller (MO) whose radio had a much stronger neighbour: a missing handover, before the IMSI issue.
    tau = {'service': 'voice', 'failure_classification': 'AAA Problems', 'failure_category': 'Tracking Area Update',
           'failure_subcategory': 'UE identity cannot be derived by the network', 'failure_comment': 'MO active 4G AAA TAU reject.'}
    found = evaluate(tau, {**ericsson, **lte_handover})
    assert (found['rule_key'], found['category'], found['cause'], found['technology']) == (
        'side-lte-handover', 'Mobility', 'Missing or late handover', '4G - LTE')
    lines = found['evidence'].split('\n')
    # The highest neighbour of both sources (the RadioLogs RCA found one on another frequency), the SINR of the log.
    assert lines[0] == ('Strongest LTE neighbour above the PCell of the failed side (UE A, RadioLogs RCA, before the failure) 15.5 dB '
                        '(≥ 3 dB); LTE SINR of the failed side (UE A, Layer3 Log, at the failure) −3.57 dB (< 3 dB)')
    assert lines[1].startswith('Provider description: AAA Problems · Tracking Area Update')
    assert lines[2].startswith('Radio (Layer3 Log, at the failure): A (failed side): ') and lines[3].startswith('Radio (RadioLogs RCA')
    # No QCI1 on the caller with good radio, the called side (B) with a neighbour as strong as its PCell and a low SINR.
    qci1 = {'service': 'voice', 'failure_classification': 'VoLTE Problems', 'failure_category': 'VoLTE Core',
            'failure_subcategory': 'No QCI1 bearer activation'}
    sides = {'failure_side': 'MO', 'l3_sides': {'A': {'lte_rsrp': -68.08, 'lte_sinr': 3.66, 'tx_power': -10, 'lte_neighbour_delta': 0.35},
                                                'B': {'lte_rsrp': -100.28, 'lte_sinr': -1.54, 'tx_power': 19, 'lte_neighbour_delta': -2.6}}}
    found = evaluate(qci1, sides)
    assert (found['rule_key'], found['category'], found['cause']) == ('peer-lte-dominance', 'Interference', 'Lack of dominant cell')
    assert 'strongest LTE neighbour 2.6 dB below the PCell' in found['evidence']
    # Without a neighbour as strong, a low SINR is interference; with good radio on both sides the provider's cause stays.
    sides['l3_sides']['B'].pop('lte_neighbour_delta')
    assert evaluate(qci1, sides)['rule_key'] == 'peer-lte-interference'
    sides['l3_sides']['B'].update(lte_sinr=6.0)
    assert evaluate(qci1, sides)['rule_key'] == 'qci1'
    # The other side only counts when the failed side is known; a Data test reads the worst of its sides.
    assert evaluate(qci1, {'l3_sides': {'B': {'lte_rsrp': -100.0, 'lte_sinr': -1.5}}})['rule_key'] == 'side-lte-interference'
    assert evaluate({'service': 'data'}, {'l3_lte_rsrp_end': -112.0})['rule_key'] == 'side-lte-coverage'
    # The UE at high power with good coverage: uplink interference.
    assert evaluate({}, {'failure_side': 'MT', 'l3_sides': {'B': {'lte_rsrp': -90.0, 'lte_sinr': 8.0, 'tx_power': 23.0}}})['rule_key'] == (
        'side-uplink-interference')


def test_workspaces_with_rules_of_their_own_take_the_radio_of_the_sides_in_the_default_order(client, tmp_path):
    setup_calls(client, tmp_path)
    defaults = nq_dta_rca.default_rules()
    # The rules as the default rules were before engine 8: the network after Session in GSM, the identity after the log rule.
    former = [rule for rule in v10_default_rules() if rule['key'] not in nq_dta_rca.SIDE_RULE_KEYS]
    keys = [rule['key'] for rule in former]
    network = [rule for rule in former if rule['key'] in nq_dta_rca.NETWORK_RULE_KEYS]
    former = [rule for rule in former if rule['key'] not in nq_dta_rca.NETWORK_RULE_KEYS]
    gsm = [rule['key'] for rule in former].index('session-in-gsm') + 1
    former[gsm:gsm] = network
    identity = former.pop([rule['key'] for rule in former].index('subscriber-identity'))
    former.insert([rule['key'] for rule in former].index('device') + 1, identity)
    assert [rule['key'] for rule in former] != keys
    core.repository.set_workspace_state(nq_dta_rca.RULES_STATE_KEY, json.dumps(former))
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V45_STATE_KEY, '')
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V46_STATE_KEY, '')
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V54_STATE_KEY, '')
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(core.repository)
    assert [rule['key'] for rule in nq_dta_rca.load_rules(core.repository)] == [rule['key'] for rule in defaults]
    messages = [json.loads(row['details'])['message'] for row in core.repository.list_logs(limit=50) if row['action'] == 'nq_dta_rca_rules']
    assert 'Default rules of the DT Analyzer RCA moved in the rules of the workspace.' in messages
    assert 'New default rules of the DT Analyzer RCA added to the rules of the workspace.' in messages


def test_a_weak_signal_with_a_low_sinr_is_coverage_not_interference():
    # NetCheck: coverage problem, UE at maximum power; the log of the caller: −107.37 dBm, SINR −3.3 dB, a neighbour as strong.
    call = {'service': 'voice', 'failure_classification': 'RF Problems', 'failure_category': 'Coverage problem',
            'failure_subcategory': 'UE UL Max Power Reached'}
    weak = {'l3_sides': {'A': {'lte_rsrp': -107.37, 'lte_sinr': -3.3, 'tx_power': 16, 'lte_neighbour_delta': 0.05}}}
    found = evaluate(call, weak)
    assert (found['rule_key'], found['category'], found['cause'], found['technology']) == (
        'side-lte-weak-coverage', 'Coverage', 'Weak signal with low SINR', '4G - LTE')
    # With a good signal, the same SINR and neighbour are a lack of dominant cell, and without the neighbour interference.
    weak['l3_sides']['A']['lte_rsrp'] = -95.0
    assert evaluate(call, weak)['rule_key'] == 'side-lte-dominance'
    weak['l3_sides']['A'].pop('lte_neighbour_delta')
    assert evaluate(call, weak)['rule_key'] == 'side-lte-interference'


def test_workspaces_with_rules_of_their_own_take_the_weak_coverage_of_the_sides(client, tmp_path):
    setup_calls(client, tmp_path)
    defaults = nq_dta_rca.default_rules()
    former = {key: [{'input': item, 'op': op, 'value': value} for item, op, value in conditions]
              for key, conditions in nq_dta_rca.CHANGED_RULES[9].items()}
    rules = [{**rule, 'conditions': former.get(rule['key'], rule['conditions'])} for rule in defaults
             if not rule['key'].endswith('-weak-coverage')]
    # An admin's own threshold is kept.
    mine = next(rule for rule in rules if rule['key'] == 'peer-nr-interference')
    mine['conditions'] = [{'input': 'peer_nr_sinr', 'op': 'lt', 'value': -2}]
    core.repository.set_workspace_state(nq_dta_rca.RULES_STATE_KEY, json.dumps(rules))
    core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V46_STATE_KEY, '')
    core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(core.repository)
    loaded = nq_dta_rca.load_rules(core.repository)
    assert [rule['key'] for rule in loaded] == [rule['key'] for rule in defaults]
    by_key = {rule['key']: rule for rule in loaded}
    assert by_key['side-lte-dominance']['conditions'] == next(rule for rule in defaults if rule['key'] == 'side-lte-dominance')['conditions']
    assert by_key['peer-nr-interference']['conditions'] == [{'input': 'peer_nr_sinr', 'op': 'lt', 'value': -2}]


def test_the_confidence_tells_whether_the_radio_confirms_the_root_cause():
    weak = {'lte_rsrp': -116.0, 'lte_sinr': 4.0}
    # A coverage failure the other operators had too, or at a place always weak, is confirmed; alone it is not.
    shared = evaluate({}, {**weak, 'around_operators': 3, 'around_failed': 2, 'shared_failure': 'Yes', 'around_note': 'Tests around: …'})
    assert (shared['category'], shared['confidence'], shared['shared_failure']) == ('Coverage', 'High', 'Yes')
    assert shared['evidence'].endswith('\nTests around: …\nConfidence: High, the radio confirms it: the other operators failed there too.')
    place = evaluate({}, {**weak, 'area_tests': 12, 'area_lte_rsrp': -113.0, 'area_lte_sinr': 3.0})
    assert place['confidence'] == 'High' and 'a weak place (LTE RSRP median −113 dBm at other times)' in place['evidence']
    # Too few tests at the place tell nothing.
    assert evaluate({}, {**weak, 'area_tests': 3, 'area_lte_rsrp': -113.0})['confidence'] == 'Medium'
    # Interference is confirmed by a SINR below 0 dB at the failure or at the place.
    assert evaluate({}, {'lte_tx_power': 23.0, 'lte_rsrp': -104.0, 'lte_sinr': -3.0})['confidence'] == 'High'
    # Another root category: Medium when measurements decided it, Low when only descriptions did or no rule explains it.
    dns = {'failure_classification': 'Protocol Problems', 'failure_category': 'DNS', 'failure_subcategory': 'No response from DNS'}
    assert evaluate(dns, {'lte_rsrp': -85, 'lte_sinr': 12})['confidence'] == 'Low'
    assert evaluate({}, {'lte_rsrp': -85, 'lte_sinr': 2, 'lte_bler': 30.0})['confidence'] == 'Medium'
    assert evaluate({}, {})['confidence'] == 'Low'


def shared_frame() -> pd.DataFrame:
    """EE fails in a weak place where Vodafone and O2 fail at the same moment and Three completes; EE completed there on
    other days; EE fails alone elsewhere."""
    rows = [
        ('0xS1', 'EE', 'Failed', '2026-09-01 10:00:00', 51.5000, -0.1200, -116.0, 4.0),
        ('0xS2', 'Vodafone', 'Failed', '2026-09-01 10:01:00', 51.5010, -0.1205, -118.0, 3.0),
        ('0xS3', 'O2', 'Dropped', '2026-09-01 10:00:30', 51.5005, -0.1195, -117.0, 2.0),
        ('0xS4', 'Three', 'Completed', '2026-09-01 10:00:10', 51.5002, -0.1201, -100.0, 6.0),
        ('0xS5', 'EE', 'Failed', '2026-09-02 15:00:00', 52.2000, -1.1000, -116.0, 4.0),
        *((f'0xP{day}', 'EE', 'Completed', f'2026-09-{day:02d} 09:00:00', 51.5003, -0.1199, -114.0, 3.0) for day in range(3, 9)),
    ]
    return pd.DataFrame({
        'JOIN_ID': [row[0] for row in rows], 'Session_ID_A': list(range(1, len(rows) + 1)), 'Operator': [row[1] for row in rows],
        'Campaign': ['UK_Q3_2026'] * len(rows), 'Session_Type': ['CALL'] * len(rows), 'Call_Status': [row[2] for row in rows],
        'status': [row[2] for row in rows], 'Call_Start_Time': [row[3] for row in rows], 'Technology': ['LTE'] * len(rows),
        'Call_Start_Latitude_A': [row[4] for row in rows], 'Call_Start_Longitude_A': [row[5] for row in rows],
        '4G_RSRP_Avg_A': [row[6] for row in rows], '4G_SINR_Avg_A': [row[7] for row in rows],
    })


def test_the_tests_around_tell_a_failure_shared_by_the_other_operators_and_how_the_place_is(client, tmp_path):
    enable_module()
    add_cdr(tmp_path, 'UK_Voice_Shared.xlsx', 'voice', shared_frame())
    login(client)
    calls = {call['join_id']: call for call in query(client)['calls']}
    shared = detail(client, calls['0xS1'])
    values = shared['values']
    assert (values['dta_rca_category'], values['dta_rca_confidence'], values['shared_failure']) == ('Coverage', 'High', 'Yes')
    assert ('Tests around: 2 of 3 other operators failed too within 2 min and 500 m (shared failure) · 6 tests of the operator '
            'within 300 m at other times: LTE RSRP median −114 dBm, LTE SINR median 3 dB') in values['dta_rca_evidence']
    source = next(item for item in shared['rca_recommendation']['sources'] if item['source'] == 'dta')
    assert (source['confidence'], source['shared_failure']) == ('High', 'Yes')
    # Alone, with no tests around: nothing confirms its coverage.
    alone = detail(client, calls['0xS5'])['values']
    assert (alone['dta_rca_confidence'], alone['shared_failure']) == ('Medium', '')
    # Both are filters of the calls.
    assert {call['join_id'] for call in query(client, filters={'fields': {'shared_failure': ['Yes']}})['calls']} == {'0xS1', '0xS2', '0xS3'}


def test_core_attribution_requires_evidence_and_trace_requests_are_provisional():
    def classify(text):
        return evaluate({'service': 'voice', 'failure_subcategory': text}, {'lte_rsrp': -80, 'lte_sinr': 15})

    assert classify('SIP 500 Server Internal Error')['cause'] == 'Potential E2E Issue'
    assert classify('SIP 500 IMS server failure')['domain'] == 'CORE'
    assert classify('SIP 500 E2E trace required')['cause'] == 'E2E trace required'
    assert classify('EPS fallback failure')['domain'] == 'E2E'


def test_the_values_of_the_filters_are_the_same_in_one_group_or_in_several(client, monkeypatch):
    """In PostgreSQL the filters are answered by several connections at once, each with a group of them."""
    expressions = {'a': "json_extract(rca_jsonb, '$.x')", 'b': "json_extract(rca_jsonb, '$.y')", **{f'f{n}': f'field_{n}' for n in range(8)}}
    groups = nq._value_groups(expressions, 4)
    assert sorted(key for keys in groups for key in keys) == sorted(expressions) and len(groups) == 4
    assert any({'a', 'b'} <= set(keys) for keys in groups)  # (one document is read in one group only)
    repository = core.repository
    nq.ensure_nq_tables(repository)
    before = nq.available_filter_values(repository, {'nr_mode': ['NSA']}, 'super')
    monkeypatch.setattr(nq, '_groups_at_once', lambda _repository: 4)
    nq.kept_reads._kept.clear()
    assert nq.available_filter_values(repository, {'nr_mode': ['NSA']}, 'super') == before and before


def test_what_it_learns_is_worked_out_after_the_request_and_once(tmp_path, monkeypatch):
    """Ticket #279: an analyst who gave a root cause to one call after another waited at every save for it."""
    import threading
    import time
    from types import SimpleNamespace

    repository = SimpleNamespace(db_path=tmp_path / 'workspace.db', get_workspace_state=lambda _key: 'before')
    calls, started = [], threading.Event()
    monkeypatch.setattr(nq, 'LEARNING_IN_PROCESS', False)
    monkeypatch.setattr(nq, 'LEARNING_WAIT_SECONDS', 0.2)
    monkeypatch.setattr(nq, 'kept', lambda *_args, **_kwargs: False)
    monkeypatch.setattr(nq, '_dta_outdated', lambda _repository: False)
    monkeypatch.setattr(nq, '_dta_learning_fingerprint', lambda _repository: 'changed')
    monkeypatch.setattr(nq, '_learn_now', lambda _repository: (calls.append(threading.current_thread().name), started.set()))
    began = time.monotonic()
    for _ in range(5):
        nq._dta_ready(repository)
    # The reads of the calls go on at once, and the saves of these moments are learned from together.
    assert time.monotonic() - began < 0.15 and calls == []
    assert started.wait(3) and calls == ['nq-dta-learning']
    time.sleep(0.1)
    # Whoever asks for it (the rules of the DT Analyzer RCA) has it at once.
    nq._dta_ready(repository, wait=True)
    assert len(calls) == 2 and calls[1] != 'nq-dta-learning'


def test_every_call_is_calculated_again_after_the_request_and_once(tmp_path, monkeypatch):
    """Ticket #284: the first user to open the module after the Root Cause Catalog changed waited 103 s for it."""
    import threading
    import time
    from types import SimpleNamespace

    events, calls, ended = [], [], threading.Event()
    repository = SimpleNamespace(db_path=tmp_path / 'workspace.db', get_workspace_state=lambda _key: 'before',
                                 try_add_log=lambda _user, action, details: (events.append((action, details)), ended.set()))
    monkeypatch.setattr(nq, 'LEARNING_IN_PROCESS', False)
    monkeypatch.setattr(nq, 'LEARNING_WAIT_SECONDS', 0.2)
    monkeypatch.setattr(nq, '_dta_retry_at', {})
    monkeypatch.setattr(nq, 'kept', lambda *_args, **_kwargs: False)
    monkeypatch.setattr(nq, '_dta_outdated', lambda _repository: True)

    def calculate(_repository):
        calls.append(threading.current_thread().name)
        if len(calls) > 1:
            raise RuntimeError('no room left')
        return 7
    monkeypatch.setattr(nq, 'DTA_CALCULATE', calculate)

    def wait_until_idle():
        deadline = time.monotonic() + 3
        while nq._dta_calculating and time.monotonic() < deadline:
            time.sleep(0.02)
    began = time.monotonic()
    for wait in (False, False, True):
        nq._dta_ready(repository, wait=wait)
    assert time.monotonic() - began < 0.15 and calls == []
    assert ended.wait(3)
    wait_until_idle()
    assert calls == ['nq-dta-rca'] and events[0][0] == 'nq_dta_rca_calculated' and '"rows": 7' in events[0][1]
    # One that fails is told, and not tried again by every read of the calls.
    nq._dta_ready(repository)
    wait_until_idle()
    nq._dta_ready(repository)
    assert len(calls) == 2 and not nq._dta_calculating and events[1][0] == 'nq_dta_rca_failed' and 'no room left' in events[1][1]


def no_measurements_rule(**changes):
    conditions, category, cause = nq_dta_rca.REMOVED_RULES[14]['l3-no-measurements']
    return {'key': 'l3-no-measurements', 'name': 'No measurements in the drivetest log', 'enabled': True, 'services': [], 'match': 'all',
            'conditions': [{'input': key, 'op': op, 'value': value} for key, op, value in conditions], 'category': category,
            'cause': cause, 'technology': '', **changes}


def test_a_log_without_measurements_is_no_root_cause_the_cdr_tells_it():
    call = {'service': 'data', 'result': 'Failed'}
    empty_log = {'l3_no_measurements': 1}
    found = evaluate(call, {'lte_rsrp': -118.0, 'lte_sinr': 4.0, **empty_log})
    assert found['category'] == 'Coverage' and 'no measurements for this call' in found['evidence']
    # Nothing known of the call: not identified, not the device.
    assert evaluate(call, empty_log)['rule_key'] == 'not-identified'
    assert 'no measurements for this call' not in evaluate(call, {**empty_log, 'l3_lte_rsrp_end': -118.0})['evidence']


def test_workspaces_with_rules_of_their_own_lose_the_rule_of_the_logs_without_measurements(client, tmp_path):
    setup_calls(client, tmp_path)
    for rule, kept in ((no_measurements_rule(), False), (no_measurements_rule(cause='Device or test setup'), True)):
        rules = nq_dta_rca.default_rules()
        core.repository.set_workspace_state(nq_dta_rca.RULES_STATE_KEY, json.dumps([*rules[:1], rule, *rules[1:]]))
        core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V62_STATE_KEY, '')
        core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
        nq.ensure_nq_tables(core.repository)
        keys = [item['key'] for item in nq_dta_rca.load_rules(core.repository)]
        assert ('l3-no-measurements' in keys) is kept and len(keys) == len(rules) + kept


def test_ping_pong_handovers_explain_a_call_only_when_nothing_more_specific_does():
    radio = {'lte_rsrp': -90.0, 'lte_sinr': 12.0, 'ping_pong': 1}
    call = {'service': 'data', 'result': 'Failed'}
    assert evaluate({**call, 'failure_category': 'Interference problem'}, radio)['category'] == 'Interference'
    assert evaluate(call, {**radio, 'packet_loss': 20.0})['rule_key'] == 'packet-loss'
    for result in ('Failed', 'Cutoff'):
        assert evaluate({**call, 'result': result}, radio)['rule_key'] == 'ping-pong'


def test_a_call_in_2g_is_coverage_only_where_the_lte_of_the_operator_is_weak():
    call = {'service': 'data', 'result': 'Failed'}
    found = evaluate(call, {'rat': 'GSM', 'area_lte_rsrp': -114.0, 'area_tests': 8})
    assert (found['rule_key'], found['category'], found['cause']) == ('legacy-technology-coverage', 'Coverage', 'DL coverage')
    for around in ({}, {'area_lte_rsrp': -95.0, 'area_tests': 8}, {'area_lte_rsrp': -114.0, 'area_tests': 2}):
        assert evaluate(call, {'rat': 'GSM', **around})['rule_key'] == 'legacy-technology'


def test_workspaces_with_rules_of_their_own_take_the_new_place_of_the_ping_pongs_once(client, tmp_path):
    setup_calls(client, tmp_path)
    pongs = ('nr-ping-pong', 'ping-pong')
    defaults = nq_dta_rca.default_rules()
    former = [rule for rule in defaults if rule['key'] not in (*pongs, 'legacy-technology-coverage')]
    place = [rule['key'] for rule in former].index('nr-bler') + 1
    former[place:place] = [rule for rule in defaults if rule['key'] in pongs]
    # An admin who had moved them keeps their place.
    moved = [rule for rule in former if rule['key'] in pongs] + [rule for rule in former if rule['key'] not in pongs]
    for rules, first in ((former, False), (moved, True)):
        core.repository.set_workspace_state(nq_dta_rca.RULES_STATE_KEY, json.dumps(rules))
        core.repository.set_workspace_state(nq.ANALYSIS_CENTER_V63_STATE_KEY, '')
        core.repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
        nq.ensure_nq_tables(core.repository)
        keys = [rule['key'] for rule in nq_dta_rca.load_rules(core.repository)]
        assert keys.index('legacy-technology-coverage') + 1 == keys.index('legacy-technology')
        if first:
            assert tuple(keys[:2]) == pongs
        else:
            assert keys == [rule['key'] for rule in defaults]
