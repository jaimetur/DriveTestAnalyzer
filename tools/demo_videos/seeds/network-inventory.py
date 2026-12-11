"""The fictitious Network Inventory of the demo workspace (see tools/demo_videos/demo_instance.py).

One Network Inventory per network (each operator's own network) with the sites of ``demo_sites()``: three LTE cells each
and, on the sites with 5G, three NR cells, as a processed inventory upload leaves them (a ready ``network_inventory``
dataset whose cells are normalised into the inventory snapshot). Besides, the Serving Networks of the operators
(each operator is served by its own network) and the licensed Spectrum Holdings of each operator, so the Network & Spectrum
panels of Network Insights, its Serving Cells and 5G Availability read them as in a real workspace.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from tools.demo_videos import demo_instance as demo

SNAPSHOT_DATE = '2026-09-01'
# The LTE band of each EARFCN of the demo carriers.
LTE_BANDS = {1300: 'B3', 6300: 'B20', 100: 'B1', 2850: 'B7'}
# The NR carrier of the 5G sites of each network, in the order of the network names: band, NR-ARFCN and MHz.
NR_CARRIERS = (('n78', 636666, 100), ('n78', 641280, 80), ('n78', 650016, 100), ('n78', 627264, 60))
# Licensed spectrum of each operator (band, MHz): fictitious but plausible holdings.
SPECTRUM = {
    'Operator A': (('B20', 20), ('B8', 10), ('B3', 40), ('B1', 30), ('B7', 50), ('n78', 100)),
    'Operator B': (('B20', 20), ('B8', 20), ('B3', 30), ('B1', 20), ('B7', 40), ('n78', 80)),
    'Operator C': (('B20', 20), ('B28', 20), ('B3', 60), ('B1', 40), ('B7', 40), ('n78', 100)),
    'Operator D': (('B20', 10), ('B28', 20), ('B3', 30), ('B1', 20), ('B38', 30), ('n78', 60)),
}


def _rows(network: str, sites: list[dict], carrier: tuple) -> pd.DataFrame:
    """The rows of the inventory of a network, as its Cell Configuration export would list them."""
    bad = {demo.site_enodeb(demo.NETWORKS[operator], place, index) for operator, place, index in demo.BAD_SITES}
    band, arfcn, nr_bandwidth = carrier
    rows = []
    for site in sites:
        region = 'South' if site['place'] in demo.SOUTH else 'North'
        common = {'Network': network, 'Host Network': network, 'Vendor': site['vendor'], 'Site_ID': site['site_id'],
                  'Latitude': site['latitude'], 'Longitude': site['longitude'], 'Region': region, 'City': site['place'],
                  'Site Type': 'Macro', 'Height': 25 + site['enodeb'] % 15}
        for cell in site['cells']:
            # The sites that fail many tests have a cell locked and another disabled, as the snapshot shows them.
            admin = 'LOCKED' if site['enodeb'] in bad and cell['sector'] == 2 else 'UNLOCKED'
            oper = 'DISABLED' if site['enodeb'] in bad and cell['sector'] == 3 else 'ENABLED'
            rows.append({**common, 'Technology': 'LTE', 'Cell_name': f"{site['site_id']}L{cell['sector']}",
                         'eNodeB ID': site['enodeb'], 'Cell ID': cell['sector'], 'ECI': cell['eci'],
                         'Band': LTE_BANDS.get(cell['earfcn'], 'B3'), 'EARFCN': cell['earfcn'], 'PCI': cell['pci'],
                         'Bandwidth': cell['bandwidth'], 'Azimuth': cell['azimuth'], 'Horizontal Beamwidth': 65,
                         'Mech. Tilt': 2, 'Elec.Tilt': 4, 'Evenflow Status': 'In Service',
                         'administrativeState': admin, 'operationalState': oper,
                         'TXRXMODE': '4T4R' if cell['bandwidth'] >= 15 else '2T2R'})
            if site['nr']:
                rows.append({**common, 'Technology': 'NR', 'Cell_name': f"{site['site_id']}N{cell['sector']}",
                             'gNodeB ID': site['enodeb'], 'Cell ID': cell['sector'] + 10, 'Band': band, 'EARFCN': arfcn,
                             'PCI': (cell['pci'] + 7) % 1008, 'Bandwidth': nr_bandwidth, 'Azimuth': cell['azimuth'],
                             'Horizontal Beamwidth': 65, 'Evenflow Status': 'In Service', 'administrativeState': 'UNLOCKED',
                             'operationalState': 'ENABLED', 'TXRXMODE': '32T32R'})
    # A few sites planned on each network, not on air yet.
    for site in sites[::40]:
        rows.append({'Network': network, 'Host Network': network, 'Vendor': site['vendor'], 'Site_ID': f"{site['site_id']}P",
                     'Latitude': site['latitude'] + .006, 'Longitude': site['longitude'] - .008, 'City': site['place'],
                     'Region': 'South' if site['place'] in demo.SOUTH else 'North', 'Technology': 'LTE',
                     'Cell_name': f"{site['site_id']}PL1", 'eNodeB ID': site['enodeb'] + 9000, 'Cell ID': 1,
                     'Band': 'B3', 'EARFCN': 1300, 'Bandwidth': 20, 'Azimuth': 0, 'Evenflow Status': 'Planned'})
    return pd.DataFrame(rows)


def seed(core, root: Path) -> None:
    from src.modules.core.repository import local_now_iso
    from src.modules.network.network_inventory import ensure_inventory_cells
    from src.modules.network.serving_cells import save_serving_networks
    from src.modules.network_insights.network_insights import save_spectrum_holdings

    repository = core.repository
    sources = root / 'sources'
    sources.mkdir(parents=True, exist_ok=True)
    by_network: dict[str, list[dict]] = {}
    for site in demo.demo_sites():
        by_network.setdefault(site['network'], []).append(site)
    for position, (network, sites) in enumerate(sorted(by_network.items())):
        rows = _rows(network, sites, NR_CARRIERS[position % len(NR_CARRIERS)])
        name = f"{SNAPSHOT_DATE.replace('-', '')[2:]}_{network.replace(' ', '_')}_Cell_Configuration.csv"
        path = sources / name
        rows.to_csv(path, index=False)
        dataset_id, _created = repository.add_dataset(name, str(path), demo.DEMO_USERNAME)
        repository.replace_dataset_rows(dataset_id, rows)
        repository.update_dataset_profile(dataset_id, status='ready', progress=100, dataset_kind='network_inventory',
                                          dataset_operator=network, snapshot_date=SNAPSHOT_DATE, row_count=len(rows),
                                          column_count=len(rows.columns), processed_at=local_now_iso())
    ensure_inventory_cells(repository)
    save_serving_networks(repository, {'rows': [{'operator': operator, 'networks': [network]}
                                                for operator, network in demo.NETWORKS.items()]})
    save_spectrum_holdings(repository, [{'operator': operator, 'band': band, 'bandwidth_mhz': mhz}
                                        for operator, holdings in SPECTRUM.items() for band, mhz in holdings])
