# Root Cause Analysis

Every Non-Qualified call, test and Speech sample of [Non-Qualified Calls](non-qualified-calls.md) gets its root cause from several **RCA sources**, compared side by side and translated onto one catalog of root causes, from which the analysts choose the **Selected** Root Category, Root Cause and Root Technology of the call. This chapter describes what is common to every source; each RCA of the tool has a chapter of its own:

- [DT Analyzer RCA](dt-analyzer-rca.md): the root cause of every call from the data of its CDR, the network around it and its logs, by rules each workspace can change.
- [RadioLogs RCA](radiologs-rca.md): the root cause of each failed call found in its radio logs, by the pipeline of each workspace and the versions of its RCA logic.

## Main topics in this guide

| Task or topic | Go to |
| --- | --- |
| Know the RCA sources of a call | [The RCA sources](#the-rca-sources) |
| See every source of a call and decide its root cause | [The RCA of a call](#the-rca-of-a-call) |
| Compare the sources over many calls | [Root Cause Sources](#root-cause-sources) |
| See where the calls fail by root cause | [Root Cause Analysis panel](#root-cause-analysis-panel) |
| Set up the domains, categories and causes | [Root Cause Catalog](#root-cause-catalog) |
| <span class="guide-sub">↳ Translate the NetCheck RCA onto the catalog</span> | <span class="guide-sub">↳ [Suggestion rule](#suggestion-rule)</span> |
| Know how the recommended root cause is chosen | [Root cause recommendation](#root-cause-recommendation) |

## The RCA sources

| Source | What it gives | Where it is described |
| --- | --- | --- |
| **DT Analyzer RCA** | A Root Domain, Root Category and Root Cause for every call, the rule that decided, its confidence and evidence. Always listed first. | [DT Analyzer RCA](dt-analyzer-rca.md) |
| **NetCheck RCA** | The RCA of the CDR (Failure Classification, Category and Subcategory), named after the provider (**Umlaut RCA** in an Umlaut workspace), translated onto the catalog by the [suggestion rule](#suggestion-rule). | [NetCheck RCA](#netcheck-rca) |
| **RadioLogs RCA** | The category and cause of each side of a call found in its radio logs, with the radio before the failure as its evidence. | [RadioLogs RCA](radiologs-rca.md) |
| **Analysts Classification** | The Selected Root Category, Root Cause and Root Technology, chosen in the RCA tab of the call. | [The RCA of a call](#the-rca-of-a-call) |

Besides, the [recommendation](#root-cause-recommendation) also reads the previous decisions of the analysts and the comments of the call.

### NetCheck RCA

The NetCheck RCA values (Failure Classification, Category and Subcategory) are written differently from one campaign to another. Values with the same letters and digits, also with a word in singular or plural, are one value in the filters, the table, the panels and the exports, written with spaces for underscores and the words and capitals most of their calls use (RF_Problems, RF Problems and RF problems are RF Problems; E2E traces required is E2E Trace Required). The CDRs keep them as written, and a filter saved with another spelling still selects the value.

## The RCA of a call

The **RCA** tab of a call (see [Tabs of the call](non-qualified-calls.md#tabs-of-the-call)) puts every source side by side:

- **Analysts Classification** subpanel:
  - **Initial Classification:** fields such as Initial Root Category and Initial Root Cause, saved with **Save RCA**.
  - **Final Root Cause Decision:** the selected Root Category and Root Cause, and the [recommendation](#root-cause-recommendation) with its confidence and sources (**Accept** sets it). In a call of a hotspot, cluster or time window, the **Copy to group** icon sets both in the [calls of the group you choose](non-qualified-calls.md#tabs-of-the-call).
  - **A card per source** (the DT Analyzer RCA rule first, then NetCheck category → subcategory, RadioLogs RCA category → cause) with the catalog values it maps to and **Use as Final Decision** (green, at its foot). **See the evidence ↓**, just above the footer divider (aligned across the cards), scrolls to its evidence in the subpanel of the source and highlights it.
- **Values of the RCA sources:** a subpanel per source (**DT Analyzer RCA**, **NetCheck RCA**, **RadioLogs RCA**, in the order of Fields & Sections), four read-only values per row (each RadioLogs RCA pair on one row), last the other columns of the RadioLogs RCA file of the call, named in its colour.

## Root Cause Sources

The **Root Cause Sources** panel compares the root cause sources of the filtered calls: the **DT Analyzer RCA** first (as everywhere), then the RCA of the CDR (the **NetCheck RCA**, or the RCA named after the provider, such as the Umlaut RCA), the **RadioLogs RCA** and the **Analysts Classification** (the Root Category or Cause the analysts chose).

- **Indicators**, in three lines:
  - how many calls have a **DT Analyzer RCA** root cause, a **NetCheck RCA** classification and **RadioLogs RCA** results;
  - how many have an **Analysts Classification** (a root category or cause the analysts chose) and how often each RCA agrees with it (**Analysts Classification ↔ DT Analyzer RCA**, **↔ NetCheck RCA**, **↔ RadioLogs RCA**: the category, or the cause when the source maps to no category, proposed by the source on the catalog by its keywords);
  - how often each pair agrees (**DT Analyzer RCA ↔ NetCheck RCA**, **DT Analyzer RCA ↔ RadioLogs RCA**, **NetCheck RCA ↔ RadioLogs RCA**: the category, or with the DT Analyzer RCA the cause when one gives no category).
- **The sources side by side**, a column each: **DT Analyzer RCA**, **NetCheck RCA**, **RadioLogs RCA** and **Analysts Classification**, with a button each below the indicators:
  - **On wide screens** all show when the page opens; a button hides its source or shows it again, and the columns left widen. One at least stays.
  - **On phones** and other narrow screens one shows at a time, the DT Analyzer RCA first; a button changes it.
- **→ Root Domain** of each source: the calls it covers in each domain, in its colour (**Not classified**: NetCheck or Ericsson values that map onto no domain).
- **→ Root Category** of each source: the categories on the [Root Cause Catalog](#root-cause-catalog), each with its domain in a tag (**No catalog category**: values with only a domain or nothing).
- **→ Root Cause** of each source, a hierarchy: **DT Analyzer RCA** and **Analysts Classification** (Root Category → Root Cause), **NetCheck RCA** (Failure Category → Subcategory) and **RadioLogs RCA** (Suggested Category → Cause). A category or cause filters by the source's own values (**Category · Cause** in the filters); the tag of a category, in the colour of its domain (the main one and how many more, all on hover), filters the calls of that domain for the source.
- **→ Analysts Classification:** a tab per RCA shown, relating the categories the source maps to with those the analysts chose; the columns repeat the rows in their order (also those nobody chose) before the other categories of the analysts, so the agreeing cells, outlined, run along the diagonal. On phones the whole table fits the screen, with the names of its columns upright. **Click a count** to show only the calls of that cell (in every panel and the Calls table): the cell turns solid, a banner above the table names it with **Clear filter**, and the filter shows among the active filters; click the cell again to remove it.
- A click filters by the domain, category or cause of that source; again to remove it.
- **RadioLogs RCA:** the panel shows how many results are imported and how many match calls (import them from [RadioLogs RCA results](radiologs-rca.md#import-results-by-hand)).

**In PowerPoint and Word**, two slides: the root domains and catalog categories of each source in two cards (the first categories that fit) under the calls each source covers; then its hierarchy (the first rows that fit) under the agreement indicators.

## Root Cause Analysis panel

The **Root Cause Analysis** panel shows where the filtered calls fail, by the root causes of one source chosen in its tabs:

| Tab | Root causes |
| --- | --- |
| **DT Analyzer RCA** (when the page opens) | The Root Category, Root Cause and domain the [DT Analyzer RCA](dt-analyzer-rca.md) finds from the CDR. |
| **NetCheck RCA** | What the NetCheck RCA (Failure Classification, Category, Subcategory) gives each call on the [Root Cause Catalog](#root-cause-catalog), by names, keywords and the [suggestion rule](#suggestion-rule) (never the comments). |
| **RadioLogs RCA** | What the [RadioLogs RCA results](radiologs-rca.md#import-results-by-hand) give on the catalog: its subcategory, else its category, as the cause by name or keywords, with the category of that cause and the technology it names (*Poor Coverage LTE* → Coverage · DL coverage, *Mobility Issue NR · Missing or Late Handover NR* → Mobility · Missing or late handover; *Other LTE* matches no cause). |
| **Analysts Classification** | The Root Category and Root Cause the analysts chose, with their domain. |

Each tab shows:

- **Indicators:** the calls, those with a root cause from the source (**Labelled** for the analysts, **With a Root Cause** for the others) and those **Not classified**.
- **By Root Domain**, **By Root Category** (the technology of the categories tells LTE, NR and 2G/3G apart) and **By Root Cause** bars, in the colour of each domain.
- **Root Domains by Call Type** (always **Voice**: Voice and Speech calls whose test name does not contain WhatsApp, formerly Classic; **WhatsApp**; **Data**) and **NSA vs SA**, each in a card under the legend they share: a donut per group with its calls in the centre, split by root domain, slices long enough showing their calls (calls and share on hover). On a narrow screen the donuts of a card stay on one row, smaller.
- **Root Domains by Technology:** a bar per technology split by root domain, with its total.
- **eNB / gNB with most calls:** the node of the last cell of each call's `Cell_ID` chain (where it ended): identities above 28 bits are NR cells (gNB = NCI / 16384, 22-bit gNodeB IDs), LTE cells give their eNB (ECI / 256), smaller ones are 2G/3G. The site ID, host network and vendor are those most of its calls have in the Network Inventories and cell mappings, found as the [place of a call](non-qualified-calls.md#repeated-issues); otherwise the vendor is the call's.
- **Drill down:** a click on a bar, the domain tag of a category bar, a group name, a donut slice, a domain of a technology bar or an eNB/gNB row filters the calls of the chosen source (the NSA calls of RF, the calls the RadioLogs RCA puts in Coverage); again to remove it.

> [!TIP]
> **Show Not classified**, below the indicators, is unchecked by default: the charts count only the calls the source gives a root cause (shares and totals of those). Check it to add the Not classified calls. **Export PPT** and **Export Word** follow it, and the reports of [Reporting](reporting.md) have an option of their own, unchecked by default.

**In PowerPoint and Word** (and the Non-Qualified Calls section of [Reporting](reporting.md)), every source, the source in bold in the title (*Root Cause Analysis · **NetCheck RCA***) and what each slide shows in its subtitle: the tables, the donuts by call type and NSA vs SA under one legend, the bars by technology (every technology, thinner when many) and the eNB / gNB with Most Non-Qualified Calls that fit. The reports also choose whether the analysts count the calls without a root cause with their suggested one.

## Root Cause Catalog

**Root Cause Catalog** configures the catalog the Root Category and Root Cause of each call are chosen from, in four tabs with a filter:

| Tab | Content |
| --- | --- |
| **Domains** (shown first) | Each with its colour: the technical ones (RF, RAN, CORE, E2E, Protocol, Device, Operational) and those of the calls without a network root cause: **Indeterminate** (cause not known yet) and **Invalid** (not a failure). |
| **Root Categories** | 18 by default, which group the technologies and directions: Coverage, Interference and Radio Link Quality (RF); Mobility, Radio Signalling, Capacity, Configuration & Planning (RAN); Registration & Authentication, Session & Mobility Management and Voice Core (IMS) (CORE); Fallback & Legacy and End-to-End (E2E); Server & Protocol, Data Transport (Protocol); Device & Test Setup (Device); Network Operations (Operational); Indeterminate (Indeterminate: Unclear, Further investigation required) and Invalid (Invalid: Invalid, Normal release). |
| **Root Causes** | 81 by default, each mapped to its category: why coverage was poor (NLOS due to clutter or terrain profile, LOS but weak signal, Large distance to the nearest site, Coverage hole (no service), Weak signal with low SINR, UL coverage (UE at maximum power), Tunnel Issue for the coverage gap inside a tunnel…), the source of the interference (Lack of dominant cell, Overshooting or excessive cell overlap, PCI collision, External or Internal UL interference…), handover, signalling, core, IMS and protocol causes (Missing or late handover, No answer to RRC connection request, TAU reject, No QCI1 established, DNS…). When a source only says which link suffered: **DL coverage**, **DL interference**, **UL interference**. |
| **Mapping** | Every root cause with its category and domain, and every category with its domain, to map the whole catalog at once (the tab counts the causes mapped). **Apply to Calls** saves the catalog and, after confirming how many, gives the calls with a root cause and no root category the category of their cause (in their history). |

- **Root Technology** (5G - NR, 4G - LTE, 3G - UMTS or 2G - GSM) is chosen beside the Root Category and Root Cause (**Selected Root Technology** in fields, exports and filters), so categories and causes are the same for every technology. The sources propose it: the RadioLogs RCA by its category (*Poor Coverage LTE*); the DT Analyzer RCA by its rule, else by the technology of the radio measured at the failure (the RSRP its rules read, from the Layer3 Log, the RadioLogs RCA or the CDR), else the most recent technology the call failed in; NetCheck by the Failure Technology, the most recent when several (*5G/4G* and *EN-DC* → 5G - NR, *2G/4G* → 4G - LTE). **Use as Final Decision** and **Accept** set it with the category and cause.
- **Category follows cause:** choosing a cause gives the call its category (also over another category: a call never has a category and a cause of another one), and choosing another category clears a cause that is not one of its causes.
- **Order of the lists of a call:** first what its sources propose, then (for causes) the causes of its category, then every domain in catalog order, the causes of each domain under each of its categories (*RF · Coverage*, *RF · Interference*…).
- **Domain:** chosen by hand or **Auto**: a cause without one takes that of its category, otherwise the first domain whose keywords appear in its name or keywords (*Auto · RAN*); a domain chosen by hand ignores the keywords. It gives the colour, groups the lists and gives the call its **Root Domain** (that of its category, else of its cause); a change of the catalog changes the Root Domain of its calls.

> [!TIP]
> Each value has **keywords**, separated by commas, that map the NetCheck and RadioLogs RCA values and the comments onto the catalog; `a+b` needs both words. A value that names a root cause takes the category of that cause (*DL interference problems* → Interference · DL interference; *DNS* → Server & Protocol · DNS); the keywords of the categories only count when no cause matches (*RRC layer* alone → Radio Signalling).

- **Order** (↑ ↓): values are tried from top to bottom, so it sets the priority when several match.
- **Add missing defaults** adds the default domains, categories and causes missing, keeping the existing ones with their keywords. **Default Catalog** leaves only the defaults, with their keywords and colours, and clears **Require a root category to close a call**; **Save** applies it (a value with the same name keeps its calls).
- **Renaming** a value updates every call that uses it; a value used by a call cannot be removed.
- **DT:** a value a [DT Analyzer RCA rule](dt-analyzer-rca.md#dt-analyzer-rca-rules) gives, enabled or not, shows **DT** in place of its remove button (hover it for the rules): it cannot be removed, nor a root category or cause renamed, until no rule gives it; such a domain can still be renamed.

> [!WARNING]
> **Require a root category to close a call** refuses closing a call without a root category, whether its status is chosen by hand or a change of its fields makes the rules close it.

### Suggestion rule

The suggestion rule translates the **NetCheck RCA** of the CDR onto the catalog, and only it: the DT Analyzer RCA follows its own rules, the RadioLogs RCA is matched by name and keywords, and the decisions of the analysts never change. **NetCheck RCA Suggestion Rule** (named after the RCA of the provider), at the top of the catalog and in the Root Cause Analysis panel (while its source is NetCheck RCA), shows it to every user; admins and super-admins change:

- the call fields that choose the domain, and those that choose the category and cause (Failure Classification, Category, Subcategory, Comment, Phase and Technology, Result, Test Name, Technology and Direction);
- whether the category and cause are looked for only in the domain found (a cause the domain lacks is then looked for in the whole catalog: *RAN Problems · BLER Problems* → Radio Link Quality · High UL BLER);
- whether the comments are read when the CDR leaves them unresolved, and whether they can choose the domain;
- whether keywords match whole words or any part of the text (the RadioLogs RCA follows this choice too).

**Default Rule**: a domain keyword in the Failure Classification chooses the domain (*RF Problems* → RF); category keywords in those fields, the Failure Category, Subcategory and Comment and the technology of the call choose the category; cause keywords in the Failure Category, Subcategory and Comment the cause (*DL interference problems* of an NR call → Interference · DL interference, 5G - NR); then the comments. The Failure Comment counts only when the Category and Subcategory give no category or cause, so its free text (a PCI or an RSRP it quotes) never outweighs them. *E2E Trace Required* is not a domain: its category (Packet Loss, Low Throughput, Coverage…) chooses the cause.

The rule applies at once to the suggestions, the Root Cause Analysis and the recommendations, and never changes the root causes already set.

## Root cause recommendation

Every call gets a recommended Root Category, Root Cause and Root Technology, merged from its sources:

| Source | Weight | What it reads |
| --- | --- | --- |
| **NetCheck RCA** | 3 | The Failure Classification, Category and Subcategory of the CDR, by the suggestion rule. |
| **Previous decisions** | 3 | The Root Category and Cause the analysts chose for at least two other calls with the same NetCheck, RadioLogs RCA or DT Analyzer RCA values. |
| **RadioLogs RCA** | 2 | The Suggested Category and Cause of its [RadioLogs RCA results](radiologs-rca.md#import-results-by-hand) (else Category A and Subcategory A), by name or keywords. |
| **DT Analyzer RCA** | 2 | The Root Category and Cause the [DT Analyzer RCA](dt-analyzer-rca.md) finds; its card shows the rule and evidence. A call only **Not identified** explains gets no proposal from it. |
| **Comments** | 1 | The comments of the call, when the CDR leaves the root cause unresolved. |

The category with most weight wins (NetCheck first when it ties with the previous decisions), then the best cause and technology among the sources that agree on it. The confidence is **high** when two or more sources agree; when the DT Analyzer RCA alone proposes it, its own [confidence](dt-analyzer-rca.md#confidence-and-shared-failures); **medium** when only NetCheck or the previous decisions propose it; **low** otherwise.

> [!NOTE]
> The recommendation shows in the table, the RCA tab and the Excel export. **Accept** (one call) or **Accept recommendations** (selected calls) sets it; the analysts can also use one source or any other value, and their choices teach the next recommendations.


## CORE and E2E decisions

Use **CORE** for a fault localized to a core function or node. Use **E2E** for cross-domain interactions, fallback, legacy services and end-to-end issues. A SIP response or a missing bearer alone does not locate the fault.

**Pending E2E Review** also appears on incomplete E2E decisions. It marks **Potential E2E Issue** and **E2E trace required**. Filter by these causes to follow up. The E2E team replaces the provisional choice with its final finding. When the investigation is complete and the cause remains unknown, choose **End-to-End → Unclear**. This uses the distinct value `E2E Unclear` in configuration and data exchanges. **Indeterminate → Unclear** retains its original value. These provisional choices and the E2E closure are excluded from learning.
