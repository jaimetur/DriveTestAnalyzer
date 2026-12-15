"""The private demo instance the module demo videos are recorded on (see src/modules/help/demo_videos.py).

It runs the same code as the server, in folders of its own, with fictitious data only, as if a team had used the tool
for months: four operators named Operator A to Operator D measured in fourteen cities and on four roads over eight
quarterly campaigns (NSA, and SA in the last three), Saved Scorings, a dozen users (User A to User L) with their App
Events, tickets and call analyses over the months, and the user Demo User who records the videos. Nothing of the
server's workspaces, users or settings reaches it, and its schedules (backups, Reporting, emails) never run
(DTA_DEMO_INSTANCE).

    python -m tools.demo_videos.demo_instance seed <root> <password>     # fills <root>/config and <root>/data
    python -m tools.demo_videos.demo_instance serve <root> <port>        # serves it on 127.0.0.1:<port>
"""
from __future__ import annotations

import os
import random
import secrets
import sys
import zlib
from datetime import datetime, timedelta
from pathlib import Path

DEMO_USERNAME = 'DEMO'
DEMO_FIRST_NAME = 'Demo'
DEMO_LAST_NAME = 'User'
DEMO_WORKSPACE = 'Demo Workspace'

OPERATORS = {'Operator A': .965, 'Operator B': .945, 'Operator C': .985, 'Operator D': .955}
# Each operator's own network, named as the operator (the modules match a network to its operator by name).
NETWORKS = {operator: operator for operator in OPERATORS}
BASELINE_OPERATOR = 'Operator C'
# The operator whose core network the demo delivery of E2E Analysis covers.
CORE_OPERATOR = 'Operator A'
CITIES = {
    'London': (51.507, -0.128), 'Birmingham': (52.486, -1.890), 'Manchester': (53.480, -2.242),
    'Leeds': (53.800, -1.549), 'Glasgow': (55.864, -4.252), 'Bristol': (51.454, -2.588),
    'Cardiff': (51.481, -3.179), 'Edinburgh': (55.953, -3.188), 'Liverpool': (53.408, -2.991),
    'Newcastle': (54.978, -1.618), 'Sheffield': (53.381, -1.470), 'Nottingham': (52.954, -1.158),
    'Southampton': (50.909, -1.404), 'Belfast': (54.597, -5.930),
}
ROUTES = {'London to Birmingham': ('London', 'Birmingham'), 'Manchester to Leeds': ('Manchester', 'Leeds'),
          'Glasgow to Edinburgh': ('Glasgow', 'Edinburgh'), 'Bristol to Cardiff': ('Bristol', 'Cardiff')}
# Eight quarterly campaigns, the last three measured in SA too.
CAMPAIGNS = {'2024-Q4': datetime(2024, 11, 4), '2025-Q1': datetime(2025, 2, 10), '2025-Q2': datetime(2025, 5, 12),
             '2025-Q3': datetime(2025, 8, 4), '2025-Q4': datetime(2025, 11, 3), '2026-Q1': datetime(2026, 2, 9),
             '2026-Q2': datetime(2026, 5, 11), '2026-Q3': datetime(2026, 8, 3)}
SA_CAMPAIGNS = ('2026-Q1', '2026-Q2', '2026-Q3')
SOUTH = {'London', 'Bristol', 'Cardiff', 'London to Birmingham', 'Bristol to Cardiff', 'Southampton', 'Nottingham'}
# The RAN Vendor of the sites of each network in the south and in the north.
VENDORS = {'Operator A': ('Ericsson', 'Nokia'), 'Operator B': ('Ericsson', 'Samsung'), 'Operator C': ('Nokia', 'Nokia'),
           'Operator D': ('Ericsson', 'Nokia')}
# Sites that fail many tests: (operator, place, site index) → the chance that a test served there fails.
BAD_SITES = {('Operator A', 'Leeds', 3): .45, ('Operator A', 'Manchester to Leeds', 2): .35,
             ('Operator B', 'Glasgow', 1): .5, ('Operator B', 'Glasgow to Edinburgh', 4): .4,
             ('Operator D', 'Birmingham', 5): .4, ('Operator B', 'London', 7): .3}
# (Named as in NetCheck CDRs, as the filters of the starter PPT Designs and the methodology read them.)
DATA_TESTS = (('FDFS HTTP DL ST', 'FDFS'), ('FDFS HTTP UL ST', 'FDFS'), ('FDTT http DL MT', 'FDTT'),
              ('FDTT UDP UL ST', 'UDP'), ('Browsing', 'httpBrowser'), ('YouTube', 'VideoStreaming'),
              ('Gaming', 'Interactivity'))
CALL_TYPES = ('CALL', 'CALL', 'MultiRAB CALL', 'WhatsApp CALL')
FAILURE_CAUSES = (('RF Problems', 'Coverage problem'), ('RF Problems', 'Interference'), ('Core Network', 'Paging'),
                  ('VoLTE Problems', 'IMS'), ('Device', 'UE problem'))

# The team that has used the tool (placeholders only): username, name, role.
USERS = (
    ('EUSER01', 'User', 'A', 'admin'), ('EUSER02', 'User', 'B', 'admin'), ('EUSER03', 'User', 'C', 'user-editor'),
    ('EUSER04', 'User', 'D', 'user-editor'), ('EUSER05', 'User', 'E', 'user-editor'), ('EUSER06', 'User', 'F', 'user-editor'),
    ('EUSER07', 'User', 'G', 'user-viewer'), ('EUSER08', 'User', 'H', 'user-viewer'), ('EUSER09', 'User', 'I', 'user-viewer'),
    ('EUSER10', 'User', 'J', 'user-viewer'), ('EUSER11', 'User', 'K', 'user-viewer'), ('EUSER12', 'User', 'L', 'user-viewer'),
)
ANALYSTS = ('EUSER03', 'EUSER04', 'EUSER05', 'EUSER06')
# What the team did over the months (App Events): action, details.
ACTIVITY = (
    ('login', 'Signed in to workspace Demo Workspace.'), ('open_saved_scoring', '{"name": "Latest campaign by City"}'),
    ('export_scoring_pptx', '{"name": "Latest campaign by City", "slides": 42}'), ('generate_report', '{"report": "Quarterly Benchmark"}'),
    ('nq_tracking_update', '{"calls": 3, "status": "Under Analysis"}'), ('nq_comment_added', '{"calls": 1}'),
    ('chart_builder_save', '{"chart": "Data rate by operator"}'), ('query_builder_run', '{"query": "Dropped calls per city"}'),
    ('ppt_design_saved', '{"design": "Quarterly Benchmark"}'), ('upload_dataset', '{"file": "Demo_CDR_Voice_NSA.xlsx"}'),
)
NQ_COMMENTS = (
    'Checked the logs: the call drops right after the handover to the neighbour cell.',
    'Coverage hole confirmed on the drive route; raising it with the planning team.',
    'Same site as last quarter. Waiting for the parameter change to be implemented.',
    'The UE reports high interference; the neighbour list looks incomplete.',
    'Paging failure in the core. Asked the core team for the traces.',
    'Fixed after the new software load, closing it.',
)
TICKET_TITLES = (
    ('bug', 'scoring', 'Trends chart shows the wrong week for one campaign'), ('improvement', 'scoring', 'Sort the GAP table by the biggest loss'),
    ('new_feature', 'ppt-designer', 'Add a waterfall chart type'), ('bug', 'ppt-designer', 'Legend overlaps the chart on small slides'),
    ('improvement', 'non-qualified-calls', 'Filter the calls by analyst'), ('bug', 'non-qualified-calls', 'Comment counter does not refresh'),
    ('improvement', 'reporting', 'Show the size of each generated report'), ('new_feature', 'reporting', 'Schedule a report on the first Monday of each month'),
    ('bug', 'workspace', 'Upload progress stops at 99%'), ('improvement', 'workspace', 'Show which CDRs are newer than the scoring'),
    ('improvement', 'network-insights', 'Compare two campaigns side by side'), ('bug', 'datasets-analysis', 'Histogram bins too wide for latency'),
    ('new_feature', 'assistant', 'Ask the assistant for the worst cities'), ('improvement', 'chart-builder', 'Duplicate a chart with one click'),
    ('bug', 'query-builder', 'Long queries are cut in the history'), ('improvement', '', 'Darker theme for presentations'),
)

TICKETS = (
    ('bug', 'P2', 'scoring', 'Export of the GAP tab misses the last campaign',
     'The **GAP** export of a Saved Scoring with three campaigns shows only the first two.\n\n1. Open a Saved Scoring\n2. Open GAP\n3. Export to PowerPoint'),
    ('improvement', 'P3', 'network-insights', 'Show the samples of each bar on hover',
     'In **Network Insights**, hovering a bar could show how many samples it is calculated from.'),
    ('new_feature', 'P3', 'reporting', 'Send the weekly report to a distribution list',
     'Reporting could send the scheduled report to a distribution list instead of one person at a time.'),
    ('bug', 'P1', 'non-qualified-calls', 'Map of a call opens centred on the wrong city',
     'The **Map** of a failed call in Glasgow opens centred on London.'),
    ('improvement', 'P4', 'datasets-analysis', 'Remember the last chart type chosen',
     'CDR Analysis could remember the last chart type chosen for each field.'),
)


def _environment(root: Path) -> None:
    """The demo instance writes only under ``root`` and reaches no service of the server."""
    os.environ['APP_CONFIG_DIR'] = str(root / 'config')
    os.environ['APP_DATA_DIR'] = str(root / 'data')
    # Its own copy of the assets, whose PowerPoint templates carry no real operator's logo.
    os.environ['APP_ASSETS_DIR'] = str(root / 'assets')
    os.environ['DTA_DEMO_INSTANCE'] = '1'
    for name in ('DATABASE_URL', 'REDIS_URL', 'DTA_CONTROL_IN_POSTGRESQL', 'DTA_WORKSPACES_IN_POSTGRESQL',
                 'DRIVETEST_ANALYZER_MIRROR_OF', 'DRIVETEST_ANALYZER_DEVELOPMENT_COPY_OF'):
        os.environ.pop(name, None)


def _places() -> list[tuple[str, str, float, float, int]]:
    """(place, G_Level_2, latitude, longitude, stretch index) of every test position."""
    positions = []
    for city, (latitude, longitude) in CITIES.items():
        positions.extend((city, 'City', latitude, longitude, 0) for _ in range(6))
    for route, (start, end) in ROUTES.items():
        (lat_a, lon_a), (lat_b, lon_b) = CITIES[start], CITIES[end]
        for step in range(1, 10):
            share = step / 10
            positions.append((route, 'Connecting Roads', lat_a + (lat_b - lat_a) * share, lon_a + (lon_b - lon_a) * share, step))
    return positions


def site_enodeb(network: str, place: str, index: int) -> int:
    """The eNodeB of site ``index`` (1–9) of a network at a place: the same in the CDRs and in the Network Inventory."""
    return (sorted(NETWORKS.values()).index(network) + 1) * 100000 + (zlib.crc32(place.encode()) % 900 + 100) * 10 + index


def site_position(place: str, index: int) -> tuple[float, float]:
    """Where site ``index`` of a place stands: around a city, or along a road at its stretch."""
    if place in ROUTES:
        (lat_a, lon_a), (lat_b, lon_b) = CITIES[ROUTES[place][0]], CITIES[ROUTES[place][1]]
        share = index / 10
        return lat_a + (lat_b - lat_a) * share + .004, lon_a + (lon_b - lon_a) * share - .004
    latitude, longitude = CITIES[place]
    angle = index * 0.785
    return latitude + .018 * __import__('math').sin(angle), longitude + .028 * __import__('math').cos(angle)


def demo_sites() -> list[dict]:
    """Every site of the fictitious networks with its three LTE cells (ECI = eNodeB × 256 + sector, PCI, EARFCN) and,
    where it has 5G, its NR cell: for the Network Inventory a tour seeds (seeds/<tour>.py)."""
    sites = []
    for network in sorted(set(NETWORKS.values())):
        south, north = VENDORS[network]
        for place in [*CITIES, *ROUTES]:
            for index in range(1, 10):
                enodeb = site_enodeb(network, place, index)
                latitude, longitude = site_position(place, index)
                earfcn, bandwidth = LTE_CARRIERS[(enodeb + index) % len(LTE_CARRIERS)]
                sites.append({
                    'network': network, 'place': place, 'site_id': f'{zlib.crc32(place.encode()) % 900 + 100}{index:02d}',
                    'enodeb': enodeb, 'vendor': south if place in SOUTH else north, 'latitude': round(latitude, 6),
                    'longitude': round(longitude, 6), 'nr': index % 3 != 0,
                    'cells': [{'eci': enodeb * 256 + sector, 'pci': (enodeb * 3 + sector) % 504, 'sector': sector,
                               'azimuth': (sector - 1) * 120, 'earfcn': earfcn, 'bandwidth': bandwidth} for sector in (1, 2, 3)],
                })
    return sites


def _cell(serving: dict, place: str, generator: random.Random) -> dict:
    """The cell that served a test: its ECI and PCI, as the Network Inventory has them."""
    sector = generator.randint(1, 3)
    enodeb = site_enodeb(serving['Serving_Network'], place, serving['_site_index'])
    return {'eci': enodeb * 256 + sector, 'pci': (enodeb * 3 + sector) % 504, 'enodeb': enodeb}


def _serving(operator: str, place: str, generator: random.Random, stretch: int) -> dict:
    network = NETWORKS[operator]
    south, north = VENDORS[network]
    index = (stretch or generator.randint(1, 9)) if place in ROUTES else generator.randint(1, 9)
    return {'Vendor': south if place in SOUTH else north, 'Serving_Network': network, 'Serving_Host_Network': network,
            'Serving_Site_ID': f'{zlib.crc32(place.encode()) % 900 + 100}{index:02d}', '_site_index': index}


def _failure_chance(operator: str, place: str, campaign_index: int, site_index: int) -> float:
    chance = (1 - OPERATORS[operator]) * (1.4 if place in ROUTES else 1.0) - campaign_index * .004
    bad = BAD_SITES.get((operator, place, site_index))
    if bad is not None and (campaign_index > 0 or site_index % 2):
        chance = bad
    return max(.0, chance)


# The LTE carriers (EARFCN, bandwidth MHz) and NR bands of the networks, for the radio fields of the tests.
LTE_CARRIERS = ((1300, 20), (6300, 10), (100, 15), (2850, 20))
NR_BANDS = (('n78', 100), ('n78', 80), ('n28', 20))


def _radio(generator: random.Random, quality: float, nr: bool) -> dict:
    """The radio a test was made with: RSRP (dBm) and SINR (dB) of LTE, and of NR when it was served by 5G, worse
    where the quality was poor."""
    clip = lambda value, low, high: round(max(low, min(high, value)), 1)  # noqa: E731
    rsrp = clip(generator.gauss(-122 + quality * 38, 7), -125, -60)
    sinr = clip(generator.gauss(-6 + quality * 22, 4.5), -10, 30)
    earfcn, bandwidth = generator.choice(LTE_CARRIERS)
    band, nr_bandwidth = generator.choice(NR_BANDS)
    return {'lte_rsrp': rsrp, 'lte_sinr': sinr, 'lte_rsrp_min': clip(rsrp - abs(generator.gauss(6, 3)), -130, -60),
            'lte_sinr_min': clip(sinr - abs(generator.gauss(4, 2)), -15, 30), 'earfcn': earfcn, 'bandwidth': bandwidth,
            'nr_rsrp': clip(rsrp - generator.uniform(2, 9), -130, -60) if nr else None,
            'nr_sinr': clip(sinr - generator.uniform(0, 4), -15, 30) if nr else None,
            'nr_band': band if nr else None, 'nr_bandwidth': nr_bandwidth if nr else None}


def _access_fields(generator: random.Random, quality: float, radio: dict, when: datetime, duration: float | None) -> dict:
    """What the device measured around a transfer: its end, the times it took to get going (s), the RAT and carriers it
    used and the share of its uplink retransmitted over the air (%), worse where the radio was worse."""
    poor = 1 - quality
    positive = lambda value, low: round(max(low, value), 3)  # noqa: E731
    access = positive(generator.gauss(.18 + poor * .9, .05), .05)
    nr = radio['nr_rsrp'] is not None
    end = when + timedelta(seconds=access + (duration if duration is not None else generator.uniform(4, 12)))
    return {'Test_End_Time': end.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3],
            'Transfer_Access_Duration': access, 'IP_Service_Access_Delay': positive(access * generator.uniform(.5, .8), .02),
            'TCP_RTT_Service_Access_Delay': positive(generator.gauss(.026 + poor * .06, .006), .008),
            'DNS_Service_Access_Delay': positive(generator.gauss(.030 + poor * .08, .008), .006),
            # (LTE_Carriers and NR_Carriers are auto-calculated from the timeline of the carriers.)
            'RAT': 'NR' if nr else 'LTE',
            'LTE_NR_DL_Carriers_Timeline': f'LTE {generator.choice((2, 3, 3, 4))}CC' + (f' NR {generator.choice((1, 1, 2))}CC' if nr else ''),
            'LTE_UL_Retransmission_Rate': positive(generator.gauss(4 + poor * 30, 1.6), .1),
            'NR_UL_Retransmission_Rate': positive(generator.gauss(5 + poor * 34, 2), .1) if nr else None}


def cdr_frames(campaign: str, campaign_index: int, seed: int = 11, repeats: int = 2, nr_mode: str = 'NSA'):
    """The fictitious CDR Data, Voice and Speech rows of a campaign, with a JOIN_ID per test and call."""
    import pandas as pd

    generator = random.Random(seed + campaign_index * 7 + (100 if nr_mode == 'SA' else 0))
    # (The fields E2E Analysis reads come from a generator of their own, so the rest of the CDRs stays as it was.)
    access = random.Random(seed + 1000 + campaign_index * 7 + (100 if nr_mode == 'SA' else 0))
    data, voice, speech = [], [], []
    start = CAMPAIGNS[campaign]
    for operator in OPERATORS:
        strength = OPERATORS[operator] + campaign_index * .004
        for _repeat in range(repeats):
            for place, level, latitude, longitude, stretch in _places():
                when = start + timedelta(days=generator.randint(0, 18), minutes=generator.randint(0, 600))
                base = {'Campaign': campaign, 'Operator': operator, 'G_Level_1': 'Drive', 'G_Level_2': level, 'City': place,
                        'Region': 'South' if place in SOUTH else 'North'}
                for name, kind in DATA_TESTS:
                    serving = _serving(operator, place, generator, stretch)
                    fails = generator.random() < _failure_chance(operator, place, campaign_index, serving['_site_index'])
                    quality = max(.05, min(1.0, generator.gauss(strength - (.15 if fails else 0), .08)))
                    rate = max(.3, generator.lognormvariate(4.6 + (quality - .9) * 6, .55))
                    cause = generator.choice(FAILURE_CAUSES) if fails else ('', '')
                    radio = _radio(generator, quality, nr_mode == 'SA' or generator.random() < .55)
                    cell = _cell(serving, place, generator)
                    row = {**base, **{key: value for key, value in serving.items() if not key.startswith('_')},
                           'Cell_ID': cell['eci'], 'LTE_DL_PCell_PCI_Info_List': str(cell['pci']),
                           'LTE_PCell_RSRP_Avg': radio['lte_rsrp'], 'LTE_PCell_SINR_Avg': radio['lte_sinr'],
                           'LTE_PCell_RSRP_Min': radio['lte_rsrp_min'], 'LTE_PCell_SINR_Min': radio['lte_sinr_min'],
                           'LTE_PCC_EARFCN': radio['earfcn'], 'LTE_DL_PCell_Bandwidth': radio['bandwidth'],
                           'NR_PCell_RSRP_Avg': radio['nr_rsrp'], 'NR_PCell_SINR_Avg': radio['nr_sinr'],
                           'NR_DL_PCell_Band': radio['nr_band'], 'NR_DL_PCell_Bandwidth': radio['nr_bandwidth'],
                           'Test_Name': name, 'Type_of_Test': kind, 'Test_Result': 'Failed' if fails else 'Completed',
                           'status': 'Failed' if fails else 'Completed',
                           'Failure_Classification': cause[0], 'Failure_Category': cause[1],
                           'Test_Start_Time': when.strftime('%Y-%m-%d %H:%M:%S'),
                           'Test_Start_Latitude': latitude + generator.uniform(-.03, .03),
                           'Test_Start_Longitude': longitude + generator.uniform(-.04, .04),
                           'Mean_Data_Rate': None if fails else round(rate / (8 if 'UL' in name else 1), 2),
                           'Transfer_Duration': None if fails else round(max(.4, 8 / max(rate, 1) * 4), 2),
                           'Measurement_System': f'Benchmarker ({len(data) % 2 + 1})',
                           **_access_fields(access, quality, radio, when, None if fails else max(.4, 8 / max(rate, 1) * 4))}
                    if kind == 'httpBrowser':
                        row.update(http_Browser_Transferred_Bytes=1_200_000,
                                   http_Browser_1MB_Reached_Duration=round(max(600, generator.gauss(2600 - quality * 900, 250))))
                    if kind == 'VideoStreaming':
                        row.update(VideoStream_Time_to_First_Picture=round(max(.5, generator.gauss(3 + (1 - quality) * 14, 1.5)), 2),
                                   Irritating_Video_Playout='Yes' if generator.random() < (1 - quality) * .4 else None)
                    if kind == 'Interactivity':
                        row.update(Packets_Sent=600, Packets_Lost=int(max(0, generator.gauss((1 - quality) * 40, 4))),
                                   Packets_Discarded=0, Packets_Corrupted=0, Packets_Not_Sent=0,
                                   Interactivity_RTT_Median=round(max(12, generator.gauss(26 + (1 - quality) * 50, 4)), 1))
                    data.append(row)
                for session in CALL_TYPES:
                    serving = _serving(operator, place, generator, stretch)
                    chance = _failure_chance(operator, place, campaign_index, serving['_site_index'])
                    draw = generator.random()
                    status = 'Failed' if draw < chance * .55 else 'Dropped' if draw < chance else 'Completed'
                    cause = generator.choice(FAILURE_CAUSES) if status != 'Completed' else ('', '')
                    radio = _radio(generator, max(.05, strength - (.35 if status != 'Completed' else 0) - (.25 if chance > .2 else 0)),
                                   nr_mode == 'SA' or generator.random() < .5)
                    cell = _cell(serving, place, generator)
                    call = {**base, **{key: value for key, value in serving.items() if not key.startswith('_')},
                            'Cell_ID_A': cell['eci'], 'PCI_A': cell['pci'], '_enodeb': cell['enodeb'],
                            '4G_RSRP_Avg_A': radio['lte_rsrp'], '4G_SINR_Avg_A': radio['lte_sinr'], 'ARFCN_A': radio['earfcn'],
                            'NR_RSRP_Avg_A': radio['nr_rsrp'], 'NR_SINR_Avg_A': radio['nr_sinr'], 'NR_BAND_A': radio['nr_band'],
                            'Session_Type': session, 'Call_Status': status, 'status': status,
                            'Failure_Classification': cause[0], 'Failure_Category': cause[1],
                            'Call_Start_Time': when.strftime('%Y-%m-%d %H:%M:%S'),
                            'Call_Start_Latitude_A': latitude + generator.uniform(-.03, .03),
                            'Call_Start_Longitude_A': longitude + generator.uniform(-.04, .04),
                            'Call_Setup_Time': round(max(.8, generator.gauss(1.7 + (1 - strength) * 6, .35)), 2) if status != 'Failed' else None,
                            'Disturbed_and_Impaired_Call': 'Yes' if generator.random() < (1 - strength) * .5 else 'No',
                            'Unsustainable_Call': 'Yes' if status == 'Completed' and generator.random() < .01 else 'No',
                            'Test_Status': ('Successful' if generator.random() > (1 - strength) * 1.2 else 'Failed') if session == 'MultiRAB CALL' else None,
                            'System_A': f'Benchmarker ({len(voice) % 2 + 1})'}
                    voice.append(call)
                    if status == 'Failed':
                        continue
                    for _sample in range(2):
                        lq = round(max(1.0, min(4.75, generator.gauss(3.6 + strength - (.9 if serving['_site_index'] == 3 else 0), .45))), 2)
                        speech.append({**base, 'Session_Type': session, 'Vendor': serving['Vendor'],
                                       'Serving_Network': serving['Serving_Network'], 'Serving_Host_Network': serving['Serving_Host_Network'],
                                       'Serving_Site_ID': serving['Serving_Site_ID'], 'Recording_Start_Time': call['Call_Start_Time'],
                                       'Recording_Latitude': call['Call_Start_Latitude_A'], 'Recording_Longitude': call['Call_Start_Longitude_A'],
                                       'Cell_IDs_A': str(call['Cell_ID_A']), 'PCI_A': call['PCI_A'], 'Recording_eNodeBId': call['_enodeb'],
                                       'Call_Status': status,
                                       'LQ': lq, 'Recording_RSRP_Avg': call['4G_RSRP_Avg_A'], 'Recording_SINR_Avg': call['4G_SINR_Avg_A'],
                                       'Recording_RSRP_NR_Avg': call['NR_RSRP_Avg_A'], 'Recording_SINR_NR_Avg': call['NR_SINR_Avg_A'], 'status': 'Completed' if lq > 1.6 else 'Failed', '_call': len(voice) - 1})
    tag = campaign.replace('-', '') + ('S' if nr_mode == 'SA' else '')
    data_frame, voice_frame, speech_frame = pd.DataFrame(data), pd.DataFrame(voice).drop(columns=['_enodeb']), pd.DataFrame(speech)
    data_frame['JOIN_ID'] = [f'{tag}D{index}' for index in range(len(data_frame))]
    # The SIM and address of each test of the operator whose core network a delivery covers (seeds/e2e-analysis.py): of the
    # test network 999-70 and a private range, each test its own.
    covered = data_frame['Operator'].eq(CORE_OPERATOR)
    first = (campaign_index * 2 + (nr_mode == 'SA')) * 100000
    data_frame['IMSI'] = [f'99970{first + index:010d}' if has else None for index, has in enumerate(covered)]
    data_frame['Source_IP'] = [f'10.{100 + index // 62500}.{index // 250 % 250 + 1}.{index % 250 + 1} (TCP)' if has else None
                               for index, has in enumerate(covered)]
    voice_frame['JOIN_ID'] = [f'{tag}V{index}' for index in range(len(voice_frame))]
    speech_frame['JOIN_ID'] = [f'{tag}V{index}' for index in speech_frame.pop('_call')]
    return {'data': data_frame, 'voice': voice_frame, 'speech': speech_frame}


def _assets(root: Path) -> None:
    """The assets of the demo instance: those of the application, with neutral logos in the PowerPoint templates."""
    import shutil

    source, target = Path(__file__).resolve().parents[2] / 'assets', root / 'assets'
    if target.exists():
        return
    try:
        from tools.demo_videos.seeds._neutral_template import neutralise
    except ImportError:
        shutil.copytree(source, target)
        return
    neutralise(source, target)


def _use_demo_assets(root: Path) -> None:
    """The starter content of the workspace (Favourite Scorings, Report Templates, PPT Designs…) and the operators of
    each country come from the instance's own copy of the assets, not from those of the application."""
    from src.modules.core import starter_content
    from src.modules.mapping import workspace_countries

    starter_content.ASSETS = root / 'assets'
    workspace_countries.OPERATORS_FILE = root / 'assets' / 'labels-operators' / 'operators-by-country.json'


def seed(root: Path, password: str) -> None:
    """A demo instance of fictitious data in ``root``, with the user Demo User (super-admin, ``password``)."""
    _assets(root)
    _environment(root)
    os.environ.setdefault('DTA_DATASET_WORKER_IN_PROCESS', '1')
    os.environ.setdefault('DTA_TASK_WORKERS_IN_PROCESS', '1')
    os.environ.setdefault('DTA_SCORING_RESULT_IN_PROCESS', '1')
    os.environ.setdefault('DTA_POINTS_LOSS_IN_PROCESS', '1')
    import json

    from fastapi.testclient import TestClient

    _use_demo_assets(root)
    import src.DriveTestAnalyzer as core
    from src.modules.core.repository import local_now_iso
    from src.modules.nq import non_qualified_calls as nq
    from src.modules.scoring import saved_scorings, scoring_history
    from src.modules.ticket_center import ticket_center

    with TestClient(core.app):
        # (The workspace is prepared in a thread of its own once the application starts: nothing is written before it ends,
        # or both write the same tables — on a slower server the seed failed with UNIQUE constraint errors.)
        core.STARTUP_READY.wait(900)
        _wait_until_idle(core)
        repository = core.repository
        # Demo User is the only account that shows: the shipped ones are taken away.
        for row in repository.list_users():
            if str(row['username']).casefold() == DEMO_USERNAME.casefold():
                repository.delete_user(int(row['id']))
        user_id = repository.create_user(DEMO_USERNAME, password, 'super-admin', first_name=DEMO_FIRST_NAME, last_name=DEMO_LAST_NAME)
        repository.set_user_workspace_access(user_id, [core.active_workspace.id])
        for row in repository.list_users():
            if row['username'] != DEMO_USERNAME:
                repository.delete_user(int(row['id']))
        core.workspace_registry.rename(core.active_workspace.id, DEMO_WORKSPACE)
        core.activate_workspace(core.active_workspace.id)
        repository = core.repository
        # Every main module, for every user.
        default = next(profile for profile in repository.list_modules_profiles() if profile['is_default'])
        repository.save_modules_profile(default['id'], default['name'], default['description'],
                                        sorted({*default['modules'], *core.MODULE_TABS}))
        core.invalidate_module_access_cache()
        # The team, with access to the workspace.
        for username, first, last, role in USERS:
            member = repository.create_user(username, secrets.token_urlsafe(16), role, first_name=first, last_name=last)
            repository.set_user_workspace_access(member, [core.active_workspace.id])
        team = [username for username, *_rest in USERS]
        _step('start')
        rng = random.Random(29)
        # The four operators in Operator Maps, each with its colour (Operator C, the leader, the reference of the GAP).
        repository.replace_operator_mapping_groups([
            {'canonical': name, 'aliases': [], 'color': color, 'nr_modes': ['NSA', 'SA']}
            for name, color in zip(OPERATORS, ('#E4002B', '#6D28D9', '#0EA5E9', '#16A34A'))])
        sources = root / 'sources'
        sources.mkdir(parents=True, exist_ok=True)
        # The CDRs of every campaign, uploaded by the team soon after each campaign.
        loaded = []
        for index, campaign in enumerate(CAMPAIGNS):
            for nr_mode in ('NSA', 'SA') if campaign in SA_CAMPAIGNS else ('NSA',):
                when = CAMPAIGNS[campaign] + timedelta(days=24 + rng.randint(0, 6), hours=rng.randint(8, 17))
                for kind, rows in cdr_frames(campaign, index, nr_mode=nr_mode).items():
                    name = f'Demo_CDR_{kind.title()}_{nr_mode}_{campaign.replace("-", "_")}.xlsx'
                    (sources / name).write_text('demo source', encoding='utf-8')
                    dataset_id, _created = repository.add_dataset(name, str(sources / name), rng.choice(team[:6]))
                    repository.replace_dataset_rows(dataset_id, rows)
                    # (Processed with the normalization of this version: the source is never read again.)
                    repository.update_dataset_profile(dataset_id, status='ready', progress=100, dataset_kind=kind, nr_mode=nr_mode,
                                                      row_count=len(rows), column_count=len(rows.columns),
                                                      processed_at=when.isoformat(timespec='seconds'),
                                                      normalization_version=core.DATASET_NORMALIZATION_VERSION)
                    loaded.append(dataset_id)
        _normalize_cdrs(core)
        _settle_cdrs(core)
        _step('CDRs loaded, normalized and settled')
        # (The application may still be indexing the same CDRs in the background: what both write is written again.)
        _once_settled(core, lambda: scoring_history.sync_history(repository))
        _once_settled(core, lambda: nq.sync_nq_calls(repository))
        _step('Scoring History and NQ calls')
        for nr_mode, levels in (('NSA', ['Operator', 'City', 'Campaign']), ('SA', ['Operator', 'City', 'Campaign'])):
            ids = saved_scorings.select_all_complete_cdrs(repository, nr_mode)
            if ids:
                job, _cached = _once_settled(core, lambda ids=ids, levels=levels, nr_mode=nr_mode: saved_scorings.save_saved_scoring(
                    repository, ids, levels, nr_mode, baseline_operator=BASELINE_OPERATOR, username=DEMO_USERNAME))
                _once_settled(core, lambda job=job: saved_scorings.calculate_saved_scoring(repository, job['id']))
        _calculate_favourites(repository)
        _step('Saved Scorings and Favourite Scorings')
        _seed_tickets(core, repository, team, rng)
        _step('tickets')
        _seed_call_analyses(repository, team, rng)
        _step('call analyses')
        _seed_activity(repository, team, rng)
        _step('App Events')
        # What each tour needs besides (tools/demo_videos/seeds/<tour>.py, each with seed(core, root)).
        import importlib
        seeded = []
        for module in sorted((Path(__file__).parent / 'seeds').glob('*.py')):
            if module.name.startswith('_'):
                continue
            importlib.import_module(f'tools.demo_videos.seeds.{module.stem}').seed(core, root)
            seeded.append(module.stem)
        repository.add_log(DEMO_USERNAME, 'demo_instance_seeded', json.dumps({'campaigns': list(CAMPAIGNS), 'seeds': seeded}))


def _normalize_cdrs(core) -> None:
    """The CDRs as processing leaves them: the columns of their source workbook kept (Preview Dataset reads them, not
    the placeholder file) and their rows with the fixed and derived fields of a processed CDR (Market, Period,
    Operator_Vendor, the success and throughput fields…), before the Scoring and the calls read them."""
    repository = core.repository
    source_columns: dict[str, list[str]] = {}
    for row in map(dict, repository.list_datasets()):
        dataset_id = int(row['id'])
        if str(row.get('dataset_kind') or '').casefold() not in core.CDR_DATASET_KINDS:
            continue
        if not repository.list_dataset_source_columns(dataset_id):
            repository.replace_dataset_source_columns(dataset_id, repository.list_dataset_row_columns(dataset_id))
        source_columns[str(row.get('stored_path') or '')] = repository.list_dataset_source_columns(dataset_id)
    read_source_columns = core.get_dataset_source_columns
    core.get_dataset_source_columns = lambda path, *_args, **_kwargs: list(source_columns.get(str(path), []))
    try:
        for row in repository.list_datasets():
            dataset = core.build_dataset_view_state(int(row['id']), None, core.CDR_DATASET_KINDS)[3]
            if not dataset or int(dataset['id']) != int(row['id']):
                continue
            if repository.resolve_dataset_row_column_name(int(dataset['id']), 'Operator_Vendor') is None:
                dataset['normalization_version'] = 1
            core.refresh_selected_dataset_if_stale(dataset)
    finally:
        core.get_dataset_source_columns = read_source_columns


# The idle work of the application that changes the CDRs (their columnar copies, the map area of each test, the values
# of the filters, the Scoring History and the calls…): done by the seed, so the instance finds nothing left to do and no
# calculation is made stale behind the recording.
IDLE_WORK_LEFT_TO_THE_INSTANCE = {'_calculate_favourite_scorings_when_idle', '_resume_stopped_points_loss_maps_when_idle',
                                  'pregenerate_when_idle', 'warm_up_when_idle', 'warm_views_when_idle',
                                  '_remove_leftovers_when_idle'}


def _settle_cdrs(core) -> None:
    import time

    for _round in range(2):
        for _seconds, callback in list(core.IDLE_TASK_CALLBACKS):
            if getattr(callback, '__name__', '') in IDLE_WORK_LEFT_TO_THE_INSTANCE:
                continue
            try:
                callback()
            except Exception as exc:  # noqa: BLE001 - what an idle task cannot do here, the instance does later
                print(f'demo seed: idle task {getattr(callback, "__name__", callback)} failed: {exc}', file=sys.stderr, flush=True)
        deadline = time.monotonic() + 600
        while core._server_busy() and time.monotonic() < deadline:
            time.sleep(1)
    # The filter catalogues of the CDRs and their cascading values (Reporting, PPT Designer, Scoring…), complete: the idle
    # work only fills them while nobody uses the instance, which never happens while it is recorded.
    from src.modules.cdr import cdr_facets

    repository = core.repository
    cdr_ids = [int(row['id']) for row in repository.list_datasets()
               if str(dict(row).get('dataset_kind') or '').casefold() in core.CDR_DATASET_KINDS]
    if (missing := repository.missing_cdr_catalogue_ids(cdr_ids)):
        core.backfill_cdr_catalogues(missing, repository)
    cdr_facets.fill_missing_facets(repository, cdr_ids)


def _calculate_favourites(repository) -> None:
    """Every Favourite Scoring calculated, as months of use leave them (the first one is what Scoring opens)."""
    from src.modules.scoring import saved_scorings

    for item in saved_scorings.list_saved_scorings(repository):
        if not item['pinned'] or item['status'] == 'completed':
            continue
        try:
            saved_scorings.calculate_saved_scoring(repository, item['id'])
        except Exception as exc:  # noqa: BLE001 - one that cannot be calculated stays to calculate
            print(f'demo seed: Favourite Scoring {item["id"]} not calculated: {exc}', file=sys.stderr, flush=True)


def _wait_until_idle(core, timeout: float = 600) -> None:
    import time

    deadline = time.monotonic() + timeout
    while core._server_busy() and time.monotonic() < deadline:
        time.sleep(1)


def _once_settled(core, work, attempts: int = 4):
    """What ``work`` gives; when the background work of the application wrote the same rows at the same time (a UNIQUE
    constraint, or the database locked), done again once that work ended."""
    import sqlite3
    import time

    for attempt in range(1, attempts + 1):
        try:
            return work()
        except (sqlite3.IntegrityError, sqlite3.OperationalError) as exc:
            if attempt == attempts:
                raise
            print(f'demo seed: tried again after: {exc}', file=sys.stderr, flush=True)
            time.sleep(2 * attempt)
            _wait_until_idle(core)


_STARTED = [0.0]


def _step(what: str) -> None:
    """How long each part of the seed took (on the error output, for whoever runs it by hand)."""
    import time
    now = time.monotonic()
    if _STARTED[0]:
        print(f'demo seed: {what} in {now - _STARTED[0]:.0f} s', file=sys.stderr, flush=True)
    _STARTED[0] = now


def _seed_tickets(core, repository, team: list[str], rng: random.Random) -> None:
    """The tickets of months of use: those the tours open first, then many more from the team, attended, commented and
    resolved over time."""
    from src.modules.ticket_center import ticket_center

    for ticket_type, priority, module, title, description in TICKETS:
        ticket_center.create_ticket(repository, title=title, description=description, module=module, priority=priority,
                                    username=DEMO_USERNAME, app_version=core.__version__, ticket_type=ticket_type)
    # 220 tickets over the last eight weeks, opened by the twelve users of the team with the eight versions of the tool
    # those weeks had, attended, commented and most of them resolved in a later version.
    now = datetime.now().replace(second=0, microsecond=0)
    start = now - timedelta(weeks=8)
    versions = ('0.12.4', '0.12.5', '0.12.6', '0.12.7', '0.12.8', '0.12.9', '0.12.10', core.__version__)
    adjectives = ('', ' again', ' in SA', ' on phones', ' with two campaigns', ' after the update', ' for Operator B', ' in Glasgow')
    total = 220
    for index in range(total):
        ticket_type, module, title = TICKET_TITLES[index % len(TICKET_TITLES)]
        title = f'{title}{adjectives[(index // len(TICKET_TITLES)) % len(adjectives)]}'
        reporter = team[index % len(team)] if index < len(team) else rng.choice(team)
        share = index / total
        opened = start + timedelta(minutes=int(share * 8 * 7 * 24 * 60) + rng.randint(0, 240))
        version = versions[min(len(versions) - 1, int(share * len(versions)))]
        ticket_id = ticket_center.create_ticket(
            repository, title=title, description=f'Found while working on the {CAMPAIGN_LABEL} campaign. Steps and screenshots in the comments.',
            module=module, priority=rng.choice(('P1', 'P2', 'P2', 'P3', 'P3', 'P3', 'P4', 'P5')), username=reporter, app_version=version,
            ticket_type=ticket_type)
        for _ in range(rng.randint(0, 3)):
            ticket_center.add_comment(repository, ticket_id, rng.choice(team), rng.choice((
                'I see it too. It happens every time with the latest campaign.', 'Attached a screenshot of what I get.',
                'Same here with the SA CDRs.', 'Is there a workaround meanwhile?')))
        fate = rng.random()
        recent = (now - opened).days < 4
        if fate < .14 or (recent and fate < .6):
            ticket_center.set_ticket_dates(repository, ticket_id, opened=opened.isoformat(timespec='minutes'))
            continue  # still new
        ticket_center.update_ticket(repository, ticket_id, DEMO_USERNAME, {'status': 'in_progress', 'assigned_to': rng.choice((DEMO_USERNAME, 'EUSER01', 'EUSER02'))})
        if fate < .27 or recent:
            if fate < .2:
                ticket_center.update_ticket(repository, ticket_id, DEMO_USERNAME, {'status': 'waiting_info'})
            ticket_center.set_ticket_dates(repository, ticket_id, opened=opened.isoformat(timespec='minutes'))
            continue
        ticket_center.add_comment(repository, ticket_id, DEMO_USERNAME, 'Fixed, it will be in the next version.')
        status = 'rejected' if fate > .95 else 'closed' if fate > .9 else 'resolved'
        resolved = min(now - timedelta(hours=2), opened + timedelta(days=rng.randint(0, 9), hours=rng.randint(1, 20)))
        fixed = versions[min(len(versions) - 1, versions.index(version) + 1)]
        ticket_center.update_ticket(repository, ticket_id, DEMO_USERNAME,
                                    {'status': status, **({'fixed_version': fixed} if status == 'resolved' else {})})
        ticket_center.set_ticket_dates(repository, ticket_id, opened=opened.isoformat(timespec='minutes'),
                                       resolved=resolved.isoformat(timespec='minutes'))


CAMPAIGN_LABEL = 'quarterly'


def _seed_call_analyses(repository, team: list[str], rng: random.Random) -> None:
    """The analyses of the failed calls by the analysts of the team: assigned, under analysis, finished or closed, with
    their root cause and comments."""
    from src.modules.nq import non_qualified_calls as nq

    with repository.connection() as connection:
        keys = [str(row[0]) for row in connection.execute(f'SELECT call_key FROM {nq.NQ_CALL_LATEST_TABLE} ORDER BY call_key')]
    if not keys:
        return
    taxonomy = nq.list_root_causes(repository)
    categories = [item['name'] for item in taxonomy.get('categories') or []]
    statuses = ('Assigned', 'Under Analysis', 'Under Analysis', 'Analysis Finished', 'Under Implementation', 'Closed')
    users = set(team) | {DEMO_USERNAME}
    chosen = rng.sample(keys, min(len(keys), 400))
    for position, call_key in enumerate(chosen):
        status = statuses[position % len(statuses)]
        changes = {'analyst': ANALYSTS[position % len(ANALYSTS)], 'status': status}
        if status in ('Analysis Finished', 'Under Implementation', 'Closed') and categories:
            changes['apply_recommendation'] = True
        try:
            nq.update_tracking(repository, [call_key], changes, DEMO_USERNAME, users)
        except (ValueError, LookupError):
            try:  # (a call that cannot be closed without a required field stays under analysis)
                nq.update_tracking(repository, [call_key], {'analyst': changes['analyst'], 'status': 'Under Analysis'}, DEMO_USERNAME, users)
            except (ValueError, LookupError):
                continue
        if position % 2 == 0:
            for comment in rng.sample(NQ_COMMENTS, rng.randint(1, 3)):
                nq.add_comment(repository, call_key, comment, rng.choice(ANALYSTS))


def _seed_activity(repository, team: list[str], rng: random.Random) -> None:
    """Months of App Events of the team, as each one used the tool."""
    rows = []
    moment = datetime(2025, 9, 1, 8, 0)
    now = datetime.now()
    while moment < now - timedelta(hours=2):
        if moment.weekday() < 5 and 8 <= moment.hour <= 18:
            for _ in range(rng.randint(0, 3)):
                action, details = rng.choice(ACTIVITY)
                rows.append((rng.choice(team), action, details, (moment + timedelta(minutes=rng.randint(0, 59))).isoformat(timespec='seconds'), ''))
        moment += timedelta(hours=1)
    with repository.connection() as connection:
        connection.executemany('INSERT INTO audit_logs (username, action, details, created_at, origin) VALUES (?, ?, ?, ?, ?)', rows)


def serve(root: Path, port: int) -> None:
    _environment(root)
    _use_demo_assets(root)
    import uvicorn

    uvicorn.run('src.DriveTestAnalyzer:app', host='127.0.0.1', port=port, log_level='warning')


if __name__ == '__main__':
    command, folder, value = sys.argv[1], Path(sys.argv[2]).resolve(), sys.argv[3]
    if command == 'seed':
        seed(folder, value)
    elif command == 'serve':
        serve(folder, int(value))
    else:
        raise SystemExit(__doc__)
