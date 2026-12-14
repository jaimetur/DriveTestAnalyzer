# ETNA and TWAMP delivery proposal

This is a proposed exchange contract for provider review. No ingestion endpoint is active. Request one anonymised delivery per source with a data dictionary, source totals, units, clock accuracy and expected matches. Include missing, duplicate and unmatched examples. Use a stable opaque test reference instead of subscriber identifiers. Keep packet payloads and credentials out of the delivery.

## Envelope and reconciliation

Use UTF-8 JSON with a schema version, source, workspace reference, producer version, delivery ID, generation time in UTC, revision, record counts by type and records. Split large deliveries into numbered parts with part count and checksums. Scope credentials to a workspace and source, require TLS, validate before publishing, and return accepted, duplicate, rejected, ambiguous and unmatched counts with row references and reasons. Replaying a delivery ID and identical content must have no effect. Reject changed content under that ID. A higher revision explicitly supersedes the earlier records and invalidates dependent reports. Agree retention, authentication and payload limits with each provider.

Use RFC 3339 UTC timestamps with subsecond precision, half-open windows and numeric values. Provide clock offsets and uncertainty. Use null and a reason for missing, unsupported or unreliable values. Zero is a measurement. Validate nonnegative durations, ordered timestamps, percentage ranges 0–100, consistent counts and unique keys. Preserve raw names, methodology version, capture point and quality flags. Keep the original CDR. Enrichment must never multiply its rows.

## ETNA

Request the following three record types for FDFS HTTP DL ST, FDTT HTTP DL MT and FDFS HTTP UL ST, including SA and NSA, multiple cities and operators, interrupted and successful transfers.

1. One test record per stable CDR reference and JOIN_ID. Include campaign, operator, NR mode, exact test name, direction, protocol, start and end, capture point (UE or core), observed thread count, server TCP timestamp support, sample counts, observed or estimated status per metric and aggregation method. If JOIN_ID is unavailable, supply a shared pseudonymous device key, time, flow endpoints and ports, protocol and direction with the corresponding CDR crosswalk. Agree clock tolerance before matching. Never select an arbitrary nearest match.
2. One connection record per test and thread ID with flow ID, endpoints, ports, start and end, payload bytes, retransmitted bytes, packet counts, timestamp availability and per-thread KPIs. State which thread or reduction represents a single-thread measure in a multi-thread test. Do not average percentiles or sum concurrent thread rates to estimate combined throughput.
3. For individual traces provide ordered samples keyed by test, thread and sequence with offset in microseconds, direction, interval length, payload and retransmitted bytes, sequence and ACK offsets, receive window, bytes in flight, RTT, one-way delay and gap. Include TCP timestamp echo and clock scale if recalculation is needed. Supply combined time bins for multi-thread throughput.

The following normalized suffixes use the ETNA_ prefix. Confirm definitions against the QBM3 methodology slide 151 and provide both the original and normalized units.

| Suffix | Required meaning |
|---|---|
| Throughput_Mbps, Peak_Throughput_Mbps | Payload rate and maximum window rate in decimal Mbps. Specify window alignment and step. DL uses 100 ms and UL 200 ms. Supply combined rates for MT. |
| Transfer_Duration_s, Time_To_First_MB_s | Elapsed transfer and time to first MB across applicable threads. Specify byte threshold and boundaries. |
| Flight_Size_P50_KB, Flight_Size_P95_KB | Outstanding unacknowledged data. Confirm KB conversion, weighting and combined MT sampling. |
| Max_RX_Window_KB | Maximum advertised receive window after scaling per thread. |
| RTT_Latency_ms, One_Way_Latency_ms | Baseline P1 over the first 300 valid samples. Report count, estimation method and handling of short flows. |
| RTT_P50_ms, RTT_P90_ms, One_Way_Delay_P50_ms, One_Way_Delay_P90_ms | Whole-flow percentiles including queueing. Identify the measured endpoints. |
| Retransmitted_Bytes_Ratio | Percentage of retransmitted bytes. Supply numerator and denominator with retransmission counting rules. |
| Max_Gap_Time_ms | Maximum interval between consecutive received packets of the thread. Specify excluded packets and idle periods. |

For UE-based estimated DL values, flag absent server TCP timestamps and leave dependent estimates null. Request a reference core capture summary for validation. TMA initial RTT, segment ratios and radio retransmissions remain separate.

## TWAMP

Request a probe inventory, versioned routing crosswalk and measurement windows. One window is identified by probe pair, session ID, direction, traffic class and start/end. Include sender, reflector, route ID, site, region, VRF, DSCP, IP version, packet size, send interval, timeout, planned maintenance and clock sync status. The crosswalk needs validity times, operator, node or site and route evidence. A city alone is insufficient.

| Record | Values |
|---|---|
| Window | Sent, received uniquely, lost, late, duplicate and reordered counts, expected and valid seconds, RTT min/mean/P50/P90/P95/P99/max in ms, packet delay variation in ms with method, loss percentage and availability percentage with SLA definition |
| Optional packet | Sequence, send, reflect receive, reflect send and final receive times, timeout, direction, timestamp errors and sync status |
| Optional directional delay | Forward and reverse delay in ms only with qualified synchronized clocks |

Use TWAMP_RTT_P50_ms, TWAMP_Loss_pct, TWAMP_Jitter_ms and TWAMP_Availability_pct for explicitly matched test context. Require route evidence and time overlap after clock correction. Store the window identity, overlap and match quality. Keep ambiguous matches separate. Count each window once in transport summaries. Aggregate loss by lost / sent and availability by available / eligible seconds, excluding maintenance as agreed. Zero denominators give null. Recompute percentiles from samples or mergeable histograms. Do not average window percentiles.

## Example records for discussion

```json
{"schema_version":"0.1","source":"ETNA","workspace":"example","producer_version":"1","delivery_id":"batch-1","revision":1,"generated_at":"2026-10-01T11:00:00Z","counts":{"test":1},"records":[{"type":"test","cdr_ref":"uk-sa-3","JOIN_ID":"T1","campaign":"Q3","operator":"A","nr_mode":"SA","test_name":"FDFS HTTP DL ST","direction":"DL","protocol":"TCP","start":"2026-10-01T10:00:00Z","end":"2026-10-01T10:00:02Z","capture":"UE","threads":1,"server_ts":true,"aggregation":"single","ETNA_Max_Gap_Time_ms":48,"samples":320,"quality":"observed"}]}
```

```json
{"schema_version":"0.1","source":"TWAMP","workspace":"example","producer_version":"1","delivery_id":"batch-2","revision":1,"generated_at":"2026-10-01T11:00:00Z","counts":{"window":1},"records":[{"type":"window","sender":"A","reflector":"B","route_id":"R1","session_id":"S1","direction":"round-trip","dscp":0,"start":"2026-10-01T10:00:00Z","end":"2026-10-01T10:01:00Z","sent":60,"received_unique":59,"lost":1,"rtt_p50_ms":14.2,"loss_pct":1.666667,"sync":"qualified"}]}
```

Before enabling ingestion, reconcile source totals, matches and exclusions for London across SA and NSA, reproduce reference percentiles and an individual trace, verify replay and correction, then check export, transfer and restore with the provider.
