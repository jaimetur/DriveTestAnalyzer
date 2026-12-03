"""The seven read-only queries of the radio logs of Smart Orchestrator (one per source, plus the sessions).

They are those of the manual process (SQL Server Management Studio exports LTE_DL, LTE_UL, LTE_Radio, NR_DL, NR_UL,
NR_Radio and sessions.csv), kept in the code: nothing is uploaded or typed by users. Each one reads the capacity tests
(``Service LIKE 'Capacity%'``) of the log files given (the files of the CDRs being enriched), so a campaign database is
never read whole.
"""
from __future__ import annotations

from dataclasses import dataclass

# The columns every radio source has: its time and what identifies its test, car and carrier.
IDENTITY_COLUMNS = ('Time', 'Date', 'Device_Name', 'Service', 'Carrier_Index_Id', 'File_Name', 'Latitude', 'Longitude',
                    'Operator', 'Raw_Session_Id', 'Raw_Test_Id')


@dataclass(frozen=True)
class Source:
    name: str
    fact: str
    bridge: str
    # (expression, alias) of the columns after the identity ones.
    columns: tuple[tuple[str, str], ...]
    carrier: str  # the expression of the carrier index
    extra_joins: tuple[str, ...] = ()
    radio_technology: bool = False

    def sql(self, file_count: int) -> str:
        fact = self.fact
        selected = [
            f'{fact}.FullDate AS [Time]', 'DmnDateTime.[Date] AS [Date]', 'DmnDevice.Location AS [Device_Name]',
            'DmnTest.Service AS [Service]', f'{self.carrier} AS [Carrier_Index_Id]', 'DmnFile.FileName AS [File_Name]',
            'DmnPosition.Latitude AS [Latitude]', 'DmnPosition.Longitude AS [Longitude]',
            'DmnOperator.Provider AS [Operator]', 'DmnSession.SessionId AS [Raw_Session_Id]',
            'DmnTest.TestId AS [Raw_Test_Id]',
        ] + [f'{expression} AS [{alias}]' for expression, alias in self.columns]
        joins = [
            f'JOIN DmnFile ON {fact}.DmnIdFile = DmnFile.DmnId',
            f'JOIN DmnOperator ON {fact}.DmnIdHomeOperator = DmnOperator.DmnId',
            f'JOIN DmnDevice ON {fact}.DmnIdDevice = DmnDevice.DmnId',
            f'JOIN DmnSession ON {fact}.DmnIdSession = DmnSession.DmnId',
            f'JOIN {self.bridge} ON {fact}.FactId = {self.bridge}.FactId',
            f'JOIN DmnTest ON {self.bridge}.DmnIdTest = DmnTest.DmnId',
            f'JOIN DmnPosition ON {fact}.DmnIdPosition = DmnPosition.DmnId',
            f'JOIN DmnCellInformation ON {fact}.DmnIdCellInformation = DmnCellInformation.DmnId',
            f'JOIN DmnDateTime ON {fact}.DmnIdDateTime = DmnDateTime.DmnId',
            *self.extra_joins,
        ]
        if self.radio_technology:
            joins.append(f'JOIN DmnRadioTechnology ON {fact}.DmnIdRadioTechnology = DmnRadioTechnology.DmnId')
        return (f'SELECT {", ".join(selected)} FROM {fact} {" ".join(joins)} '
                f"WHERE DmnTest.Service LIKE 'Capacity%%' AND DmnFile.FileName IN ({files_placeholders(file_count)})")


# (The driver takes the parameters in the pyformat style: a literal % of the SQL is written %%.)
def files_placeholders(count: int) -> str:
    return ', '.join('%s' for _ in range(count))


_LTE_CARRIER = ('JOIN DmnLTECarrierInfo ON {fact}.DmnIdLTECarrierInfo = DmnLTECarrierInfo.DmnId',)
_NR_CARRIER = ('JOIN DmnNR5GCarrierInfo ON {fact}.DmnIdNR5GCarrierInfo = DmnNR5GCarrierInfo.DmnId',)


def _joins(template: tuple[str, ...], fact: str) -> tuple[str, ...]:
    return tuple(join.format(fact=fact) for join in template)


def _fields(fact: str, *names: str) -> tuple[tuple[str, str], ...]:
    """Columns of the fact table kept under their own name, or ``name=alias``."""
    fields = []
    for name in names:
        column, _, alias = name.partition('=')
        fields.append((column if '.' in column else f'{fact}.{column}', alias or column.split('.')[-1]))
    return tuple(fields)


_LTE_DL = 'FactLTEPDSCHStatisticsCarrier'
_LTE_UL = 'FactLTEPUSCHStatisticsCarrier'
_LTE_RADIO = 'FactLTERadio'
_NR_DL = 'FactNR5GPDSCHStatisticsCarrier'
_NR_UL = 'FactNR5GPUSCHStatisticsCarrier'
_NR_RADIO = 'FactNR5GRadio'

SOURCES: dict[str, Source] = {
    'LTE_DL': Source('LTE_DL', _LTE_DL, f'Bridge{_LTE_DL}DmnTest', _fields(
        _LTE_DL, 'DmnCellInformation.CGI', 'DmnCellInformation.CGI_new', 'DmnCellInformation.PCI_LTE',
        'DmnCellInformation.DL_EARFCN', 'NetPDSCHThroughput', 'ScheduledPDSCHThroughput', 'BLER', 'AvgMCS',
        'AvgNumLayer', 'DLBandWidth', 'QPSKRate', 'QAM16Rate', 'QAM64Rate', 'QAM256Rate', 'AvgRBsFrame', 'NumRBs',
        'NumRecords', 'TBRate', 'AvgTBSize', 'NumTBs'), 'DmnLTECarrierInfo.CarrierIndex', _joins(_LTE_CARRIER, _LTE_DL)),
    'LTE_UL': Source('LTE_UL', _LTE_UL, f'Bridge{_LTE_UL}DmnTest', _fields(
        _LTE_UL, 'DmnCellInformation.CGI', 'DmnCellInformation.CGI_new', 'ULCellBandWidth', 'GrantedPUSCHThroughputKbps',
        'ScheduledPUSCHThroughputKbps', 'NetPUSCHThroughputKbps', 'RetransmissionRate', 'AvgNumLayer=AveragePUSCHLayers',
        'PuschTxPower', 'AvgMCS', 'NumULGrant', 'Pathloss', 'QPSKRate', 'QAM16Rate', 'QAM64Rate', 'QAM256Rate', 'TBRate',
        'NumRBs'), 'DmnLTECarrierInfo.CarrierIndex', _joins(_LTE_CARRIER, _LTE_UL)),
    'LTE_Radio': Source('LTE_Radio', _LTE_RADIO, f'Bridge{_LTE_RADIO}DmnTest', _fields(
        _LTE_RADIO, 'DmnCellInformation.CGI', 'DmnCellInformation.CGI_new', 'DmnCellInformation.DL_EARFCN', 'RSRP', 'SINR',
        'RSRQ', 'RSSI=RSSI_LTE'), 'DmnLTECarrierInfo.CarrierIndex', _joins(_LTE_CARRIER, _LTE_RADIO)),
    'NR_DL': Source('NR_DL', _NR_DL, f'Bridge{_NR_DL}DmnTest', _fields(
        _NR_DL, 'DmnRadioTechnology.BandNumber', 'DmnCellInformation.CGI', 'DmnCellInformation.CGI_new',
        'NetPDSCHThroughputKbps', 'ScheduledPDSCHThroughputKbps', 'BLERDecimal=PDSCH_BLER',
        'ResidualBLERDecimal=Residual_PDSCH_BLER', 'TBRate=NR_TB_Rate', 'AvgTBSize=NR_TB_Size', 'NumTBs',
        'AvgRBsTB=Avg_Num PDSCH RBs per Slot', 'NumRBs', 'AvgREsTB=AVG_Num PDSCH REs per TB', 'NumREs', 'AvgMCSIndex',
        'AvgCodeRate', 'NumNewData', 'NumSlots', 'NumCRCPass', 'NumPassOnFirstAttempt', 'NumDiscardedRetransmissions',
        'NumNotTransmittedTBs', 'NumAckAsNack', 'NumNackAsAck', 'NumRetrans1', 'NumRetrans2', 'NumRetrans3orMore',
        'AvgNumLayer', 'NumQPSK', 'QPSKRate', 'Num16QAM', 'QAM16Rate', 'Num64QAM', 'QAM64Rate', 'Num256QAM', 'QAM256Rate',
        'DLCellBandWidth'), f'{_NR_DL}.CarrierIndex', _joins(_NR_CARRIER, _NR_DL), radio_technology=True),
    'NR_UL': Source('NR_UL', _NR_UL, f'Bridge{_NR_UL}DmnTest', _fields(
        _NR_UL, 'DmnRadioTechnology.BandNumber', 'DmnCellInformation.CGI', 'DmnCellInformation.CGI_new',
        'DmnCellInformationAdditional.ULBandwidth', 'NetPUSCHThroughputKbps', 'ScheduledPUSCHThroughputKbps', 'Pathloss',
        'PUSCHTxPower', 'AvgMCSIndex', 'RetransmissionrateDecimal', 'TBRate', 'AvgTBSize', 'NumSlots', 'NumTBs', 'NumRBs',
        'AvgRBs', 'AvgNumLayer', 'NumQPSK', 'Num16QAM', 'Num64QAM', 'Num256QAM', 'QPSKRate', 'QAM16Rate', 'QAM64Rate',
        'QAM256Rate'), 'DmnNR5GCarrierInfo.CarrierIndex',
        _joins(_NR_CARRIER, _NR_UL) + (f'JOIN DmnCellInformationAdditional ON {_NR_UL}.DmnIdCellInformationAdditional = '
                                        'DmnCellInformationAdditional.DmnId',), radio_technology=True),
    'NR_Radio': Source('NR_Radio', _NR_RADIO, f'Bridge{_NR_RADIO}DmnTest', _fields(
        _NR_RADIO, 'DmnRadioTechnology.BandNumber', 'DmnCellInformation.CGI', 'DmnCellInformation.CGI_new', 'NRARFCN',
        'PCI=PCI_NR', 'RSRP', 'RSRQ', 'SINR', 'TimingAdvance'), 'DmnNR5GCarrierInfo.CarrierIndex',
        _joins(_NR_CARRIER, _NR_RADIO), radio_technology=True),
}


def sessions_sql(file_count: int) -> str:
    """The tests of the log files given: their ids in Smart Orchestrator, car, model, and start and end times."""
    return ('SELECT FactTest.FullDate AS [Time], DmnDateTime.[Date] AS [Date], DmnDevice.Location AS [Device_Name], '
            'DmnTest.Service AS [Service], DmnFile.FileName AS [File_Name], DmnDevice.Model AS [Model], '
            'DmnOperator.Provider AS [Operator], DmnSession.SessionId AS [Raw_Session_Id], '
            'FactTest.TestId AS [Raw_Test_Id], FactTest.StartTime AS [Start_Time], FactTest.EndTime AS [End_Time] '
            'FROM FactTest '
            'JOIN DmnFile ON FactTest.DmnIdFile = DmnFile.DmnId '
            'JOIN DmnOperator ON FactTest.DmnIdHomeOperator = DmnOperator.DmnId '
            'JOIN DmnDevice ON FactTest.DmnIdDevice = DmnDevice.DmnId '
            'JOIN DmnSession ON FactTest.DmnIdSession = DmnSession.DmnId '
            'JOIN DmnTest ON FactTest.DmnIdTest = DmnTest.DmnId '
            'JOIN DmnDateTime ON FactTest.DmnIdDateTime = DmnDateTime.DmnId '
            f"WHERE DmnTest.Service LIKE 'Capacity%%' AND DmnFile.FileName IN ({files_placeholders(file_count)})")
