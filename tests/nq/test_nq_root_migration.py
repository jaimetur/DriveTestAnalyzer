"""The move of the root cause catalog to generic Root Categories, specific Root Causes and the Root Technology (ticket
#139): the translation of the former values, the one-time migration of a workspace (V47) and the import of a tracking
document written with the former catalog."""

import json

import pytest

import src.DriveTestAnalyzer as core
from src.modules.nq import non_qualified_calls as nq
from src.modules.nq import nq_catalog, nq_dta_rca, nq_root_migration
from tests.nq.test_nq_analysis_center import setup_calls


@pytest.fixture(autouse=True)
def indexing_runs_at_once(monkeypatch):
    monkeypatch.setattr(core, 'submit_background_task', lambda callback, *args: callback(*args))


@pytest.mark.parametrize(('category', 'cause', 'technology', 'expected'), [
    # A category with a technology gives the generic category and the technology; a former cause is renamed.
    ('Poor Coverage LTE', 'Coverage', '', ('Coverage', 'DL coverage', '4G - LTE')),
    ('Poor Coverage NR', 'LOS but weak signal', '', ('Coverage', 'LOS but weak signal', '5G - NR')),
    # A category that implied a cause gives it when the decision has none.
    ('DL Interference LTE', '', '', ('Interference', 'DL interference', '4G - LTE')),
    ('UL Interference 2G/3G', '', '', ('Interference', 'UL interference', '')),
    ('BLER NR', 'BLER', '', ('Radio Link Quality', 'High DL BLER', '5G - NR')),
    ('Other GSM', '', '', ('Indeterminate', 'Unclear', '2G - GSM')),
    ('Additional Investigation LTE', '', '', ('Indeterminate', 'Further investigation required', '4G - LTE')),
    ('Invalidated', '', '', ('Invalid', 'Invalid', '')),
    # The Validation category of the first step of ticket #139: the category of its cause.
    ('Validation', 'Invalidated', '', ('Invalid', 'Invalid', '')),
    ('Validation', 'Unclear', '', ('Indeterminate', 'Unclear', '')),
    ('Validation', '', '', ('Indeterminate', '', '')),
    # A category split by the cause of the decision: the category of the cause, else the fallback.
    ('IMS / VoLTE', 'No QCI1 established', '', ('Voice Core (IMS)', 'No QCI1 established', '')),
    ('Core Network', 'Insufficient resources', '', ('Session & Mobility Management', 'Insufficient resources', '')),
    ('Core Network', '', '', ('Session & Mobility Management', '', '')),
    ('RAN Performance', 'RRC layer', '', ('Radio Signalling', 'Radio link failure', '')),
    ('RAN Capacity', 'Access rejected (no resources)', '', ('Capacity', 'Access rejected (no resources)', '')),
    ('Protocol / Server', 'DNS', '', ('Server & Protocol', 'DNS', '')),
    ('Authentication & Registration', 'TAU reject', '', ('Session & Mobility Management', 'TAU reject', '')),
    ('E2E', '', '', ('End-to-End', '', '')),
    # A technology given is kept; the case of the former name does not matter.
    ('poor coverage lte', '', 'NR', ('Coverage', '', '5G - NR')),
    # The category of a cause of the catalog wins over the one the former category gives.
    ('Poor Coverage LTE', 'Lack of dominant cell', '', ('Interference', 'Lack of dominant cell', '4G - LTE')),
    ('Invalidated', 'Overshooting or excessive cell overlap', '', ('Interference', 'Overshooting or excessive cell overlap', '')),
    # Current values and a workspace's own ones stay as they are.
    ('Coverage', 'DL coverage', 'NR', ('Coverage', 'DL coverage', '5G - NR')),
    ('My category', 'My cause', '', ('My category', 'My cause', '')),
])
def test_former_pairs_translate_onto_the_current_catalog(category, cause, technology, expected):
    found = nq_root_migration.translate(category, cause, technology)
    assert (found['category'], found['cause'], found['technology']) == expected
    # Every current category it gives is a category of the catalog.
    if found['category'] not in {'My category'}:
        assert found['category'] in {name for name, _domain, _keywords in nq_catalog.DEFAULT_CATEGORIES}


def test_former_catalogs_are_recognised_and_replaced_keeping_the_values_of_the_workspace():
    former = nq_catalog.legacy_root_catalog()
    assert nq_root_migration.is_former_catalog(former) and not nq_root_migration.is_former_catalog(nq_catalog.default_root_catalog())
    former['categories'].append({'name': 'My category', 'domain': 'AAA', 'keywords': []})
    former['causes'].append({'name': 'Backhaul', 'domain': 'Core EPSFB', 'keywords': ['backhaul'], 'category': 'Core Network'})
    translated = nq_root_migration.translate_catalog(former)
    names = [item['name'] for item in translated['categories']]
    assert names[:len(nq_catalog.DEFAULT_CATEGORIES)] == [name for name, _domain, _keywords in nq_catalog.DEFAULT_CATEGORIES]
    assert names[len(nq_catalog.DEFAULT_CATEGORIES):] == ['My category']
    assert {item['name'] for item in translated['domains']} == {name for name, _color, _keywords in nq_catalog.DEFAULT_DOMAINS}
    causes = {item['name']: item for item in translated['causes']}
    assert 'Coverage' not in causes and 'RRC layer' not in causes
    assert (causes['Backhaul']['category'], causes['Backhaul']['domain']) == ('Session & Mobility Management', 'CORE')
    assert next(item for item in translated['categories'] if item['name'] == 'My category')['domain'] == 'CORE'


def tracking_of(call_keys):
    with core.repository.connection() as connection:
        rows = connection.execute(f'SELECT call_key, root_domain, root_category, root_cause, root_technology FROM {nq.NQ_CALL_TRACKING_TABLE}')
        found = {str(row['call_key']): (row['root_domain'], row['root_category'], row['root_cause'], row['root_technology']) for row in rows}
    return {name: found.get(key) for name, key in call_keys.items()}


def initial_values(call_key):
    with core.repository.connection() as connection:
        return {str(row['field_key']): str(row['value']) for row in connection.execute(
            f'SELECT field_key, value FROM {nq.NQ_FIELD_VALUES_TABLE} WHERE call_key = ?', (call_key,))
            if row['field_key'] in nq.ROOT_TEXT_FIELDS}


def test_a_workspace_with_the_former_catalog_moves_to_the_current_one_once(client, tmp_path):
    calls = setup_calls(client, tmp_path)
    keys = {join_id: call['call_key'] for join_id, call in calls.items()}
    repository = core.repository
    # A workspace of v0.12.4: the former catalog, decisions and Initial Root Category / Cause with its names, a status
    # rule on the root category, DT Analyzer RCA rules of its own and no Selected Root Technology field.
    former_rule = {'key': 'mine', 'name': 'My NR coverage', 'enabled': True, 'services': [], 'match': 'all',
                   'conditions': [{'input': 'failure_text', 'op': 'contains', 'value': 'my failure'}],
                   'category': 'Poor Coverage NR', 'cause': 'Coverage'}
    with repository.connection() as connection:
        nq._write_root_catalog(connection, nq_catalog.normalize_root_catalog(nq_catalog.legacy_root_catalog()))
        for join_id, (domain, category, cause) in {'0xA1': ('RF', 'Poor Coverage LTE', 'Coverage'),
                                                   '0xB2': ('IMS/E2E', 'IMS / VoLTE', 'No QCI1 established'),
                                                   '0xC3': ('RF', 'DL Interference NR', '')}.items():
            connection.execute(
                f"INSERT INTO {nq.NQ_CALL_TRACKING_TABLE} (call_key, status, status_mode, root_domain, root_category, root_cause, version, "
                "updated_by, updated_at) VALUES (?, 'Not Attended', 'auto', ?, ?, ?, 1, 'super', '2026-10-01T10:00:00') "
                "ON CONFLICT(call_key) DO UPDATE SET root_domain = excluded.root_domain, root_category = excluded.root_category, "
                "root_cause = excluded.root_cause", (keys[join_id], domain, category, cause))
        for field_key, value in (('initial_root_category', 'BLER LTE'), ('initial_root_cause', 'BLER')):
            connection.execute(f'INSERT INTO {nq.NQ_FIELD_VALUES_TABLE} (call_key, field_key, value, updated_by, updated_at) '
                               "VALUES (?, ?, ?, 'super', '2026-10-01T10:00:00')", (keys['0xA1'], field_key, value))
    rules = nq.status_rules(repository)
    rules.insert(0, {'status': 'Closed', 'conditions': [{'field': '@root_category', 'op': 'in', 'values': ['Unclear', 'Invalidated']}]})
    repository.set_workspace_state(nq.STATUS_RULES_STATE_KEY, json.dumps(rules))
    repository.set_workspace_state(nq_dta_rca.RULES_STATE_KEY, json.dumps([former_rule, *nq_dta_rca.default_rules()]))
    nq._store_fields(repository, [field for field in nq.list_fields(repository) if field['key'] != 'selected_root_technology'])
    # The backup rows of the migration of the new workspace come first.
    with repository.connection() as connection:
        first = connection.execute(f'SELECT COALESCE(MAX(id), 0) FROM {nq.NQ_ROOT_MIGRATION_TABLE}').fetchone()[0]
    repository.set_workspace_state(nq.ANALYSIS_CENTER_V47_STATE_KEY, '')
    repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(repository)
    # The decisions, with their technology and the domain of the current catalog.
    assert tracking_of(keys) == {'0xA1': ('RF', 'Coverage', 'DL coverage', '4G - LTE'),
                                 '0xB2': ('CORE', 'Voice Core (IMS)', 'No QCI1 established', ''),
                                 '0xC3': ('RF', 'Interference', 'DL interference', '5G - NR')}
    assert initial_values(keys['0xA1']) == {'initial_root_category': 'Radio Link Quality', 'initial_root_cause': 'High DL BLER'}
    # The catalog, the status rule and the DT Analyzer RCA rules.
    root = nq.list_root_causes(repository)
    assert [item['name'] for item in root['categories']] == [name for name, _domain, _keywords in nq_catalog.DEFAULT_CATEGORIES]
    assert 'AAA' not in {item['name'] for item in root['domains']}
    assert {'field': '@root_category', 'op': 'in', 'values': ['Indeterminate', 'Invalid']} in nq.status_rules(repository)[0]['conditions']
    mine = next(rule for rule in nq_dta_rca.load_rules(repository) if rule['key'] == 'mine')
    assert (mine['category'], mine['cause'], mine.get('technology')) == ('Coverage', 'DL coverage', '5G - NR')
    assert 'selected_root_technology' in {field['key'] for field in nq.list_fields(repository)}
    # The values they had are kept in the backup table.
    with repository.connection() as connection:
        backup = [dict(row) for row in connection.execute(f'SELECT kind, item_key, value_json FROM {nq.NQ_ROOT_MIGRATION_TABLE} WHERE id > ?', (first,))]
    assert nq.NQ_ROOT_MIGRATION_TABLE == 'nq_root_migration_backup'
    kinds = [row['kind'] for row in backup]
    assert kinds.count('catalog') == 1 and kinds.count('tracking') == 3 and kinds.count('field_value') == 2
    assert {row['item_key'] for row in backup if row['kind'] == 'state'} >= {nq_dta_rca.RULES_STATE_KEY, nq.STATUS_RULES_STATE_KEY}
    tracked = {row['item_key']: json.loads(row['value_json']) for row in backup if row['kind'] == 'tracking'}
    assert (tracked[keys['0xA1']]['root_category'], tracked[keys['0xA1']]['root_cause']) == ('Poor Coverage LTE', 'Coverage')
    catalog = json.loads(next(row['value_json'] for row in backup if row['kind'] == 'catalog'))
    assert 'Poor Coverage LTE' in {item['name'] for item in catalog['categories']}
    assert {json.loads(row['value_json']) for row in backup if row['kind'] == 'field_value'} == {'BLER LTE', 'BLER'}
    # And the App Events tell what was done.
    log = next(row for row in repository.list_logs(limit=50) if row['action'] == 'nq_root_catalog_migrated')
    details = json.loads(log['details'])
    assert details['catalog_replaced'] is True and details['calls_translated'] == 3 and details['initial_values_translated'] == 2
    assert details['dta_rules_translated'] is True and details['backup_table'] == 'nq_root_migration_backup'
    # Once: a later start changes nothing.
    nq.ensure_nq_tables(repository)
    with repository.connection() as connection:
        assert connection.execute(f'SELECT COUNT(*) FROM {nq.NQ_ROOT_MIGRATION_TABLE} WHERE id > ?', (first,)).fetchone()[0] == len(backup)


def test_a_tracking_document_of_the_former_catalog_imports_on_the_current_one(client, tmp_path):
    calls = setup_calls(client, tmp_path)
    keys = {join_id: call['call_key'] for join_id, call in calls.items()}
    response = client.patch(f"/api/non-qualified-calls/calls/{keys['0xA1']}",
                            json={'changes': {'root_category': 'Coverage', 'root_cause': 'DL coverage',
                                              'fields': {'initial_root_category': 'Coverage'}}})
    assert response.status_code == 200, response.text
    document = json.loads(nq.export_tracking_document(core.repository))
    # As v0.12.4 wrote it: the former catalog and its names on the decisions and the Initial Root Category.
    document['root_causes'] = {**document['root_causes'], **nq_catalog.legacy_root_catalog()}
    row = next(item for item in document['tracking'] if item['call_key'] == keys['0xA1'])
    row.update(root_domain='RF', root_category='Poor Coverage NR', root_cause='Coverage')
    row.pop('root_technology', None)
    document['field_values'] = [dict(item, value='DL Interference LTE') if item.get('field_key') == 'initial_root_category' else item
                                for item in document.get('field_values') or []]
    with core.repository.connection() as connection:
        for table in (nq.NQ_CALL_TRACKING_TABLE, nq.NQ_FIELD_VALUES_TABLE):
            connection.execute(f'DELETE FROM {table}')
    assert nq.import_tracking_document(core.repository, json.dumps(document)) >= 1
    assert tracking_of({'0xA1': keys['0xA1']})['0xA1'] == ('RF', 'Coverage', 'DL coverage', '5G - NR')
    assert initial_values(keys['0xA1']) == {'initial_root_category': 'Interference', 'initial_root_cause': 'DL interference'}
    root = nq.list_root_causes(core.repository)
    assert 'Poor Coverage NR' not in {item['name'] for item in root['categories']} and 'Coverage' in {item['name'] for item in root['categories']}


def test_a_workspace_with_the_validation_category_takes_the_indeterminate_and_invalid_domains_once(client, tmp_path):
    calls = setup_calls(client, tmp_path)
    keys = {join_id: call['call_key'] for join_id, call in calls.items()}
    repository = core.repository
    # A workspace the first step of ticket #139 moved: its Validation category of the Operational domain with the cause
    # Invalidated, and decisions on them.
    catalog = nq_catalog.default_root_catalog()
    catalog['domains'] = [item for item in catalog['domains'] if item['name'] not in {'Indeterminate', 'Invalid'}]
    catalog['categories'] = [item for item in catalog['categories'] if item['name'] not in {'Indeterminate', 'Invalid'}]
    catalog['categories'].append({'name': 'Validation', 'domain': 'Operational', 'keywords': []})
    catalog['causes'] = [{**item, 'category': 'Validation', 'domain': ''} if item['category'] in {'Indeterminate', 'Invalid'} else item
                         for item in catalog['causes'] if item['name'] != 'Invalid']
    catalog['causes'].append({'name': 'Invalidated', 'domain': '', 'keywords': ['invalidated'], 'category': 'Validation'})
    with repository.connection() as connection:
        nq._write_root_catalog(connection, nq_catalog.normalize_root_catalog(catalog))
        for join_id, cause in (('0xA1', 'Invalidated'), ('0xB2', 'Unclear'), ('0xC3', '')):
            connection.execute(
                f"INSERT INTO {nq.NQ_CALL_TRACKING_TABLE} (call_key, status, status_mode, root_domain, root_category, root_cause, version, "
                "updated_by, updated_at) VALUES (?, 'Not Attended', 'auto', 'Operational', 'Validation', ?, 1, 'super', '2026-11-13T04:00:00') "
                "ON CONFLICT(call_key) DO UPDATE SET root_domain = excluded.root_domain, root_category = excluded.root_category, "
                "root_cause = excluded.root_cause", (keys[join_id], cause))
    repository.set_workspace_state(nq.ANALYSIS_CENTER_V48_STATE_KEY, '')
    repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(repository)
    assert tracking_of(keys) == {'0xA1': ('Invalid', 'Invalid', 'Invalid', ''), '0xB2': ('Indeterminate', 'Indeterminate', 'Unclear', ''),
                                 '0xC3': ('Indeterminate', 'Indeterminate', '', '')}
    root = nq.list_root_causes(repository)
    assert {'Indeterminate', 'Invalid'} <= {item['name'] for item in root['domains']}
    assert 'Validation' not in {item['name'] for item in root['categories']}
    causes = {item['name']: item['category'] for item in root['causes']}
    assert 'Invalidated' not in causes and causes['Invalid'] == 'Invalid' and causes['Unclear'] == 'Indeterminate'


def test_every_default_domain_has_a_colour_of_its_own_and_former_defaults_take_it_once(client, tmp_path):
    colors = [color.casefold() for _name, color, _keywords in nq_catalog.DEFAULT_DOMAINS]
    assert len(set(colors)) == len(colors)
    setup_calls(client, tmp_path)
    repository = core.repository
    with repository.connection() as connection:
        connection.execute(f"UPDATE {nq.NQ_ROOT_CATALOG_TABLE} SET color = '#b08a3e' WHERE kind = 'domain' AND name = 'Indeterminate'")
        connection.execute(f"UPDATE {nq.NQ_ROOT_CATALOG_TABLE} SET color = '#123456' WHERE kind = 'domain' AND name = 'Invalid'")
    repository.set_workspace_state(nq.ANALYSIS_CENTER_V49_STATE_KEY, '')
    repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(repository)
    domains = {item['name']: item['color'] for item in nq.list_root_causes(repository)['domains']}
    # The former default colour takes the new one; a colour chosen by hand stays.
    assert domains['Indeterminate'] == dict((name, color) for name, color, _keywords in nq_catalog.DEFAULT_DOMAINS)['Indeterminate']
    assert domains['Invalid'] == '#123456'


def catalog_before_core_e2e():
    """The default catalog as v0.12.9 had it before ticket #238: the domains Core and IMS/E2E apart."""
    catalog = nq_catalog.stored_root_catalog(nq_catalog.default_root_catalog())
    domains = []
    for item in catalog['domains']:
        if item['name'] == 'E2E':
            continue
        if item['name'] == 'CORE':
            domains += [{'name': 'Core', 'color': '#6941a4', 'keywords': ['core', 'gsm']},
                        {'name': 'IMS/E2E', 'color': '#d6409f', 'keywords': ['volte', 'ims']}]
        else:
            domains.append(item)
    ims = {'Voice Core (IMS)', 'End-to-End'}
    catalog['domains'] = domains
    catalog['categories'] = [dict(item, domain=('IMS/E2E' if item['name'] in ims else 'Core')) if item['domain'] in ('CORE', 'E2E') else item
                             for item in catalog['categories']]
    catalog['causes'] = [dict(item, domain='IMS/E2E' if item['category'] in ims else 'Core')
                         if item['domain'] in ('CORE', 'E2E') else item for item in catalog['causes']
                         if item['name'] != 'E2E Unclear']
    return catalog


def test_the_legacy_core_domains_split_by_category_once(client, tmp_path):
    calls = setup_calls(client, tmp_path)
    keys = {join_id: call['call_key'] for join_id, call in calls.items()}
    repository = core.repository
    with repository.connection() as connection:
        nq._write_root_catalog(connection, nq_catalog.normalize_root_catalog(catalog_before_core_e2e()))
        for join_id, (domain, category, cause) in {'0xA1': ('Core', 'Session & Mobility Management', 'Tunnel Issue'),
                                                   '0xB2': ('IMS/E2E', 'Voice Core (IMS)', 'No QCI1 established'),
                                                   '0xC3': ('RF', 'Coverage', 'DL coverage')}.items():
            connection.execute(
                f"INSERT INTO {nq.NQ_CALL_TRACKING_TABLE} (call_key, status, status_mode, root_domain, root_category, root_cause, version, "
                "updated_by, updated_at) VALUES (?, 'Not Attended', 'auto', ?, ?, ?, 1, 'super', '2026-12-01T10:00:00') "
                "ON CONFLICT(call_key) DO UPDATE SET root_domain = excluded.root_domain, root_category = excluded.root_category, "
                "root_cause = excluded.root_cause", (keys[join_id], domain, category, cause))
    repository.set_workspace_state(nq.SAVED_FILTERS_STATE_KEY, json.dumps(
        {'root_domain': ['IMS/E2E', 'Core', 'RF'], 'root_pair': ['IMS/E2E||No QCI1 established']}))
    repository.set_workspace_state(nq.ANALYSES_EQUIVALENCES_STATE_KEY, json.dumps(
        {'tracking:root_cause': {'ims issue': {'to': 'MME/PCRF/IMS issue', 'domain': 'IMS/E2E'}}}))
    repository.set_workspace_state(nq.ANALYSIS_CENTER_V57_STATE_KEY, '')
    repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(repository)
    root = nq.list_root_causes(repository)
    domains = {item['name']: item for item in root['domains']}
    assert 'CORE' in domains and not {'Core', 'IMS/E2E'} & set(domains)
    # Preserve the previous Core colour and separate the keywords.
    assert [item['name'] for item in root['domains']].index('CORE') == 2 and domains['CORE']['color'] == '#6941a4'
    assert {'core', 'volte', 'ims'} <= set(domains['CORE']['keywords']) and 'gsm' in domains['E2E']['keywords']
    # Every Root Category and Root Cause kept, distributed by category.
    categories = {item['name']: item['domain'] for item in root['categories']}
    assert list(categories) == [name for name, _domain, _keywords in nq_catalog.DEFAULT_CATEGORIES]
    assert {categories[name] for name in ('Registration & Authentication', 'Session & Mobility Management', 'Fallback & Legacy',
                                          'Voice Core (IMS)', 'End-to-End')} == {'CORE', 'E2E'}
    assert {item['name'] for item in root['causes']} == {name for name, _category, _keywords in nq_catalog.DEFAULT_CAUSE_ENTRIES}
    assert tracking_of(keys) == {'0xA1': ('CORE', 'Session & Mobility Management', 'Tunnel Issue', ''),
                                 '0xB2': ('CORE', 'Voice Core (IMS)', 'No QCI1 established', ''),
                                 '0xC3': ('RF', 'Coverage', 'DL coverage', '')}
    assert json.loads(repository.get_workspace_state(nq.SAVED_FILTERS_STATE_KEY)) == {
        'root_domain': ['CORE', 'E2E', 'RF'], 'root_pair': ['CORE||No QCI1 established']}
    equivalences = json.loads(repository.get_workspace_state(nq.ANALYSES_EQUIVALENCES_STATE_KEY))
    assert equivalences['tracking:root_cause']['ims issue']['domain'] == 'CORE'
    log = next(row for row in repository.list_logs(limit=50) if row['action'] == 'nq_root_catalog_migrated')
    details = json.loads(log['details'])
    assert details['catalog_replaced'] is True and details['calls_moved'] == 2
    # Once: a later start changes nothing.
    with repository.connection() as connection:
        backups = connection.execute(f'SELECT COUNT(*) FROM {nq.NQ_ROOT_MIGRATION_TABLE}').fetchone()[0]
    nq.ensure_nq_tables(repository)
    with repository.connection() as connection:
        assert connection.execute(f'SELECT COUNT(*) FROM {nq.NQ_ROOT_MIGRATION_TABLE}').fetchone()[0] == backups


def test_a_configuration_of_before_core_e2e_imports_with_split_domains(client, tmp_path):
    setup_calls(client, tmp_path)
    document = json.loads(nq.export_tracking_document(core.repository))
    document['root_causes'] = {**document['root_causes'], **catalog_before_core_e2e()}
    nq.import_tracking_document(core.repository, json.dumps(document))
    root = nq.list_root_causes(core.repository)
    names = [item['name'] for item in root['domains']]
    assert 'CORE' in names and not {'Core', 'IMS/E2E'} & set(names)
    assert {item['domain'] for item in root['categories'] if item['name'] in {'Voice Core (IMS)', 'End-to-End', 'Fallback & Legacy'}} == {'CORE', 'E2E'}


def test_combined_domain_tracking_and_filters_split_without_rewriting_history():
    catalog = nq_catalog.default_root_catalog()
    catalog['domains'] = [dict(item, name='CORE/E2E') if item['name'] == 'CORE' else item
                          for item in catalog['domains'] if item['name'] != 'E2E']
    for group in ('categories', 'causes'):
        catalog[group] = [dict(item, domain='CORE/E2E') if item['domain'] in ('CORE', 'E2E') else item
                          for item in catalog[group] if item['name'] != 'E2E Unclear']
    history = [{'old_value': 'CORE/E2E'}]
    document = {'root_causes': catalog, 'history': history, 'tracking': [
        {'root_domain': 'CORE/E2E', 'root_category': category, 'root_cause': cause}
        for category, cause in [('Voice Core (IMS)', 'VoLTE core'), ('Fallback & Legacy', 'Legacy core failure'),
                                ('', 'E2E trace required'), ('', '')]]}
    upgraded = nq.upgrade_legacy_document(document)
    assert [row['root_domain'] for row in upgraded['tracking']] == ['CORE', 'E2E', 'E2E', 'E2E']
    assert upgraded['history'] == history and nq.upgrade_legacy_document(upgraded) == upgraded
    causes = upgraded['root_causes']['causes']
    assert sum(c['domain'] == 'CORE' for c in causes) == 15
    assert sum(c['domain'] == 'E2E' for c in causes) == 8
    assert {c['name']: c['category'] for c in causes if c['name'].endswith('Unclear')} == {
        'Unclear': 'Indeterminate', 'E2E Unclear': 'End-to-End'}
    assert nq._translated_filters({'root_domain': ['CORE/E2E'], 'effective_cause': ['CORE/E2E||TAU reject']}) == {
        'root_domain': ['CORE', 'E2E'], 'effective_cause': ['CORE||TAU reject']}


def catalog_before_tunnel_in_coverage():
    """The default catalog as it was before ticket #283: Tunnel Issue a Root Cause of Session & Mobility Management."""
    catalog = nq_catalog.default_root_catalog()
    for item in catalog['categories']:
        if item['name'] == 'Coverage':
            item['keywords'] = [word for word in item['keywords'] if word != 'tunnel']
        elif item['name'] == 'Session & Mobility Management':
            item['keywords'].append('tunnel')
    tunnel = next(item for item in catalog['causes'] if item['name'] == 'Tunnel Issue')
    catalog['causes'].remove(tunnel)
    catalog['causes'].append(dict(tunnel, domain='CORE', category='Session & Mobility Management'))
    return catalog


def test_tunnel_issue_is_a_root_cause_of_coverage_by_default():
    root = nq_catalog.resolve_root_catalog(nq_catalog.default_root_catalog())
    tunnel = next(item for item in root['causes'] if item['name'] == 'Tunnel Issue')
    assert (tunnel['category'], tunnel['domain']) == ('Coverage', 'RF')
    keywords = {item['name']: item['keywords'] for item in root['categories']}
    assert 'tunnel' in keywords['Coverage'] and 'tunnel' not in keywords['Session & Mobility Management']
    # The former catalog moves to the current one, and a catalog that has it elsewhere is left as it is.
    moved, moves = nq_catalog.move_causes(catalog_before_tunnel_in_coverage())
    assert moves == [{'cause': 'Tunnel Issue', 'from': 'Session & Mobility Management', 'to': 'Coverage'}]
    assert [(item['name'], item['category'], item['domain'], item['keywords']) for item in moved['causes']] == [
        (item['name'], item['category'], item['domain'], item['keywords']) for item in nq_catalog.default_root_catalog()['causes']]
    assert moved['categories'] == nq_catalog.default_root_catalog()['categories']
    assert nq_catalog.move_causes(moved) == (moved, [])
    by_hand = catalog_before_tunnel_in_coverage()
    next(item for item in by_hand['causes'] if item['name'] == 'Tunnel Issue')['category'] = 'Mobility'
    assert nq_catalog.move_causes(by_hand) == (by_hand, [])


def test_a_workspace_with_tunnel_issue_in_session_management_moves_it_to_coverage_once(client, tmp_path):
    calls = setup_calls(client, tmp_path)
    keys = {join_id: call['call_key'] for join_id, call in calls.items()}
    repository = core.repository
    with repository.connection() as connection:
        nq._write_root_catalog(connection, nq_catalog.normalize_root_catalog(catalog_before_tunnel_in_coverage()))
        for join_id, (domain, category, cause) in {'0xA1': ('CORE', 'Session & Mobility Management', 'Tunnel Issue'),
                                                   '0xB2': ('CORE', 'Session & Mobility Management', 'TAU reject'),
                                                   '0xC3': ('RAN', 'Mobility', 'Tunnel Issue')}.items():
            connection.execute(
                f"INSERT INTO {nq.NQ_CALL_TRACKING_TABLE} (call_key, status, status_mode, root_domain, root_category, root_cause, version, "
                "updated_by, updated_at) VALUES (?, 'Not Attended', 'auto', ?, ?, ?, 1, 'super', '2026-12-01T10:00:00') "
                "ON CONFLICT(call_key) DO UPDATE SET root_domain = excluded.root_domain, root_category = excluded.root_category, "
                "root_cause = excluded.root_cause", (keys[join_id], domain, category, cause))
        for field, value in (('initial_root_category', 'Session & Mobility Management'), ('initial_root_cause', 'Tunnel Issue')):
            connection.execute(
                f"INSERT INTO {nq.NQ_FIELD_VALUES_TABLE} (call_key, field_key, value, updated_by, updated_at) VALUES (?, ?, ?, 'super', "
                "'2026-12-01T10:00:00') ON CONFLICT(call_key, field_key) DO UPDATE SET value = excluded.value", (keys['0xA1'], field, value))
    repository.set_workspace_state(nq.SAVED_FILTERS_STATE_KEY, json.dumps(
        {'root_pair': ['CORE||Tunnel Issue', 'CORE||TAU reject'], 'root_category': ['Session & Mobility Management']}))
    repository.set_workspace_state(nq.ANALYSES_EQUIVALENCES_STATE_KEY, json.dumps(
        {'tracking:root_cause': {'tunnel': {'to': 'Tunnel Issue', 'domain': 'CORE'}, 'tau': {'to': 'TAU reject', 'domain': 'CORE'}}}))
    repository.set_workspace_state(nq.ANALYSIS_CENTER_V61_STATE_KEY, '')
    repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(repository)
    root = nq.list_root_causes(repository)
    tunnel = next(item for item in root['causes'] if item['name'] == 'Tunnel Issue')
    assert (tunnel['category'], tunnel['domain']) == ('Coverage', 'RF')
    # First among the causes of Coverage: a tunnel says why the coverage was lost.
    assert next(item['name'] for item in root['causes'] if item['category'] == 'Coverage') == 'Tunnel Issue'
    keywords = {item['name']: item['keywords'] for item in root['categories']}
    assert 'tunnel' in keywords['Coverage'] and 'tunnel' not in keywords['Session & Mobility Management']
    # The calls that had both follow; a call with the cause in a category chosen by hand keeps it.
    assert tracking_of(keys) == {'0xA1': ('RF', 'Coverage', 'Tunnel Issue', ''),
                                 '0xB2': ('CORE', 'Session & Mobility Management', 'TAU reject', ''),
                                 '0xC3': ('RAN', 'Mobility', 'Tunnel Issue', '')}
    assert initial_values(keys['0xA1']) == {'initial_root_category': 'Coverage', 'initial_root_cause': 'Tunnel Issue'}
    assert json.loads(repository.get_workspace_state(nq.SAVED_FILTERS_STATE_KEY)) == {
        'root_pair': ['RF||Tunnel Issue', 'CORE||TAU reject'], 'root_category': ['Session & Mobility Management']}
    equivalences = json.loads(repository.get_workspace_state(nq.ANALYSES_EQUIVALENCES_STATE_KEY))['tracking:root_cause']
    assert (equivalences['tunnel']['domain'], equivalences['tau']['domain']) == ('RF', 'CORE')
    log = next(row for row in repository.list_logs(limit=50) if row['action'] == 'nq_root_catalog_migrated')
    details = json.loads(log['details'])
    assert (details['calls_moved'], details['initial_values_moved']) == (1, 1) and 'Tunnel Issue' in details['message']
    # Once: a cause moved back by hand stays where it was put.
    with repository.connection() as connection:
        backups = connection.execute(f'SELECT COUNT(*) FROM {nq.NQ_ROOT_MIGRATION_TABLE}').fetchone()[0]
        nq._write_root_catalog(connection, nq_catalog.normalize_root_catalog(catalog_before_tunnel_in_coverage()))
    repository.set_workspace_state(nq.SCHEMA_STATE_KEY, '')
    nq.ensure_nq_tables(repository)
    with repository.connection() as connection:
        assert connection.execute(f'SELECT COUNT(*) FROM {nq.NQ_ROOT_MIGRATION_TABLE}').fetchone()[0] == backups
    assert next(item for item in nq.list_root_causes(repository)['causes']
                if item['name'] == 'Tunnel Issue')['category'] == 'Session & Mobility Management'


def test_a_document_of_before_tunnel_in_coverage_imports_with_it_in_coverage(client, tmp_path):
    calls = setup_calls(client, tmp_path)
    document = json.loads(nq.export_tracking_document(core.repository))
    assert document['version'] == nq.TRACKING_FORMAT_VERSION == 6
    former = nq_catalog.resolve_root_catalog(catalog_before_tunnel_in_coverage())
    document['root_causes'] = {**document['root_causes'], **former}
    document['tracking'] = [{'call_key': calls['0xA1']['call_key'], 'root_domain': 'CORE',
                             'root_category': 'Session & Mobility Management', 'root_cause': 'Tunnel Issue'}]
    # A document of this version is taken as it is: the cause may have been put there by hand.
    assert nq.upgrade_legacy_document(document)['tracking'] == document['tracking']
    upgraded = nq.upgrade_legacy_document({**document, 'version': 5})
    tunnel = next(item for item in upgraded['root_causes']['causes'] if item['name'] == 'Tunnel Issue')
    assert (tunnel['category'], tunnel['domain'], tunnel['manual_domain']) == ('Coverage', 'RF', 'RF')
    assert [(row['root_domain'], row['root_category'], row['root_cause']) for row in upgraded['tracking']] == [
        ('RF', 'Coverage', 'Tunnel Issue')]
    configuration = {'format': nq.CONFIGURATION_FORMAT, 'version': 3, 'root_causes': former}
    assert next(item for item in nq.upgrade_legacy_document(configuration)['root_causes']['causes']
                if item['name'] == 'Tunnel Issue')['category'] == 'Coverage'
