# Performance Dashboards acceptance checklist

Keep each independent request here when extending the module. Check the last requested behaviour against the affected view, API and export before releasing. Record external dependencies separately.

| Area | Acceptance check |
| --- | --- |
| Navigation | Eight named views with descriptions and progress during loading. Previous results disappear. Data Sources loads independently and uses cached selections. |
| Filters | Shared campaign order, final and weekly stages, relative presets and separate NR modes. Open on latest and restore applied filters on reload. Advanced comparison contains the extra filters. Disable operator breakdown by operator. |
| Shortcuts | HTTP, HTTPS, UDP, Ping, Video Streaming, Browsing and Interactivity, followed by Main Cities. Each shortcut has an icon. Check cascading Test and Test type lists when changing shortcuts. City alone sets the Main Cities indicator and the shortcut preserves both geography levels. Highlight applied selections. City also supports workspace Main Cities independently. |
| Core | PCG, AMF/MME and SMF in functional order. Require TMA for core charts. Inspect same-operator gateway peers, geographic distribution, carrier counts, signal and handover subsets. |
| Charts | Each distribution has one owner. Check mapped colours, campaign widths, automatic tail trimming, hover, five percentiles, grouped scatter scales, expansion and SVG. |
| Evidence | Check operator and valid counts, KPI catalogue, differences and sample warnings. Inspect contributing tests and CSV, Explorer headers, radio seconds and core events. |
| PowerPoint | Check selected, multiple and all seven chart views against the preview, slide images and missing-chart manifest. Keep one reusable quarterly Design and transient exports. Verify quarterly recurrence across December. Generate the Main Cities bundle with the three HTTP tests and check the NSA, SA and comparison pages in one report, editable repetitions and imported legacy profiles. |

The regression cases live in tests/e2e_analysis, tests/reporting/test_reporting_jobs.py, tests/core/test_starter_content.py and tests/ppt_designer. The [reference index](e2e-reference.csv) maps the 120 QBM2 and 152 QBM3 slide positions by heading to candidate sections of the reusable template. Section numbers precede city expansion. The index records structural coverage only. Review editorial slides, benchmark exclusions and source values separately. Charts stored as images cannot establish numeric parity from the headings.

[ETNA and TWAMP input definitions](e2e-inputs.md) remain subject to provider agreement. Check sample identifiers, units and probe windows with the provider before accepting those results.
