/* One filter DOM and one definition are shared between the page and the overlay. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const config = JSON.parse($('ds-config').textContent);
  const mainCities = [...new Set((Array.isArray(config.main_cities) ? config.main_cities : [])
    .map(value => String(value).trim()).filter(Boolean))];
  // City offers Main Cities first: saved as such, it is the Main Cities of the workspace whenever the Design is used.
  const MAIN_CITIES = '@main-cities';
  const mainCitiesOption = (selected) => {
    const entry = document.createElement('option'); entry.value = MAIN_CITIES; entry.textContent = 'Main Cities';
    entry.selected = selected; entry.dataset.standaloneChoice = 'true'; entry.dataset.optionClass = 'campaign-preset';
    return entry;
  };
  // A Main Cities choice stands alone: checking it clears the cities, checking a city clears it.
  const exclusiveMainCities = (chosen, current) => {
    const token = chosen.includes(MAIN_CITIES), cities = chosen.filter(value => value !== MAIN_CITIES);
    return token && !current.includes(MAIN_CITIES) ? [MAIN_CITIES] : token && cities.length ? cities : chosen;
  };
  const eventTimeFilteringDisabled = Boolean(config.ignore_event_time_filtering);
  const eventTimeFilteringDisabledReason = 'Date filters are disabled because Ignore event time filtering is enabled in Config.';
  const filterAliases = config.filter_aliases || {};
  let openingTimes = null;
  let designs = {}, activeId = '', definition = null, savedDefinition = '', appliedFilterState = '', appliedSelectionState = '', appliedDesignDefinition = null, applyingDesignDefinition = null, prepared = null, slideIndex = 0;
  let designFiltersOpen = false;
  // The ids of the Designs in the order of the library its editors dragged them to (the others follow by NR Mode and
  // name), kept apart from their definitions.
  let designOrder = [];
  let sequence = 0, cacheLookupSequence = 0, timer, controller, preparing = null, preparingFilterState = '', preparationProgressTimer = 0, dirty = false, filterActionBusy = false, preparationRunning = false, dataToken = '', dataEndpoint = '';
  let presentationTimer = 0;
  const presentation = {active: false, running: false, delay: 5000, transitionDuration: 1, effect: 'flip', showComments: true};
  let presentationCommentsWasOpen = false;
  const randomPresentationEffects = ['fade', 'slide', 'slide-left', 'zoom', 'rise', 'blur', 'rotate', 'flip', 'bounce', 'wipe', 'mosaic', 'curtain', 'blinds'];
  let lastRandomPresentationEffect = '';
  let facetOptions = {}, availableFields = [], facetFields = config.filter_fields || [], facetsLoading = false, facetsRefreshTimer = 0;
  let liveSelection = null, liveSelectionPending = '', liveSelectionRequest = 0, liveSelectionTimer = 0, liveSelectionController = null;
  const facetOptionRequests = new Map();
  let facetOptionRequestSequence = 0;
  const completedFieldJobs = new Set();
  const chartPayloads = new Map();
  const renderedChartPayloads = new Map();
  const preparedPayloads = new Map();
  const designStatuses = new Map();
  // Do not let status polling replace an active explicitly requested
  // preparation with the previously-ready persisted Design.
  const designPreparationTokens = new Map();
  let designStatusRefreshing = false;
  let expandedChartRequest = 0;
  let slidePreloadRequest = 0, expandedChartPreloadRequest = 0, backgroundChartPreloadRequest = 0;
  let backgroundPreparationToken = '';
  let dateBounds = null, templateEditorSaved = false, templateEditorPreloadTimer = 0, designPptColumnFilters = null;
  let designPptJobs = [], designPptCharts = [], designPptChartsJobId = '', designPptChartsRequest = 0;
  let pptDesignViewer = null;
  let designPptJobsLoaded = false, designPptJobsRefreshing = false;
  const authenticatedSession = document.body.dataset.authenticatedSession || 'anonymous';
  const openStorageKey = `drivetest-analyzer:ppt-designer:${config.workspace}:open:${authenticatedSession}`;
  const filtersOpenStorageKey = `drivetest-analyzer:ppt-designer:${config.workspace}:filters-open:${authenticatedSession}`;
  const libraryStorageKey = `drivetest-analyzer:ppt-designer:${config.workspace}:library`;
  const libraryOrderStorageKey = `drivetest-analyzer:ppt-designer:${config.workspace}:library-order`;
  const scrollStorageKey = `drivetest-analyzer:ppt-designer:${config.workspace}:scroll`;
  const preparedStorageKey = `drivetest-analyzer:ppt-designer:${config.workspace}:prepared`;
  const universeStorageKey = `drivetest-analyzer:ppt-designer:${config.workspace}:universes`;
  const presentationEffectStorageKey = 'drivetest-analyzer:ppt-designer:presentation-effect';
  try {
    const storedPresentationEffect = localStorage.getItem(presentationEffectStorageKey);
    const effectSelect = $('ds-presentation-effect');
    if (storedPresentationEffect && [...effectSelect.options].some(option => option.value === storedPresentationEffect)) effectSelect.value = storedPresentationEffect;
  } catch (_) { /* Local storage is optional. */ }
  const navigationEntry = performance.getEntriesByType?.('navigation')?.[0];
  // A reload, or the module opened again from the bar at the bottom of a phone (base.html), returns to where it was left.
  const restorePageState = navigationEntry?.type === 'reload' || window.pageReopened === true;
  const designId = () => {
    if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
    const bytes = new Uint8Array(16);
    if (globalThis.crypto?.getRandomValues) globalThis.crypto.getRandomValues(bytes);
    else for (let index = 0; index < bytes.length; index += 1) bytes[index] = Math.floor(Math.random() * 256);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = [...bytes].map(value => value.toString(16).padStart(2, '0')).join('');
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  };
  const rememberOpen = id => { try { if (id) sessionStorage.setItem(openStorageKey, id); else sessionStorage.removeItem(openStorageKey); } catch (_) { /* Storage is optional. */ } };
  const rememberFiltersOpen = isOpen => { try { sessionStorage.setItem(filtersOpenStorageKey, isOpen ? 'open' : 'closed'); } catch (_) { /* Storage is optional. */ } };
  const rememberLibrary = () => { try { sessionStorage.setItem(libraryStorageKey, JSON.stringify(designs)); sessionStorage.setItem(libraryOrderStorageKey, JSON.stringify(designOrder)); } catch (_) { /* Storage is optional. */ } };
  // The Designs of the library as listed: their place in it is taken apart from their definitions.
  // Who last changed each Design and when: kept apart from its definition, whose fingerprint tells if it has unsaved changes.
  const designUpdates = new Map();
  const noteDesignUpdate = (id, source) => { if (source?.updated_by) designUpdates.set(id, {by: source.updated_by, at: source.updated_at || ''}); };
  const loadDesigns = loaded => {
    designOrder = Object.entries(loaded).filter(([, item]) => Number.isInteger(item?.position))
      .sort(([, left], [, right]) => left.position - right.position).map(([id]) => id);
    for (const [id, item] of Object.entries(loaded)) {
      if (!item || typeof item !== 'object') continue;
      noteDesignUpdate(id, item);
      delete item.position; delete item.updated_by; delete item.updated_at;
    }
    designs = loaded;
  };
  const rememberScroll = () => { try { sessionStorage.setItem(scrollStorageKey, String(window.scrollY)); } catch (_) { /* Storage is optional. */ } };
  const restoreScroll = () => {
    try {
      const top = Number(sessionStorage.getItem(scrollStorageKey));
      // A section chosen in a menu (#section-…) opens the page there instead.
      if (!Number.isFinite(top) || top <= 0 || window.location.hash) return;
      let attempts = 0;
      const restore = () => {
        window.scrollTo({top, left: 0, behavior: 'auto'});
        const maximumTop = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
        if (attempts++ >= 24 || (maximumTop >= top && Math.abs(window.scrollY - top) < 2)) return;
        window.setTimeout(() => requestAnimationFrame(restore), 50);
      };
      requestAnimationFrame(() => requestAnimationFrame(restore));
    } catch (_) { /* Storage is optional. */ }
  };
  const resetScroll = () => {
    try { sessionStorage.removeItem(scrollStorageKey); } catch (_) { /* Storage is optional. */ }
    window.scrollTo({top: 0, left: 0, behavior: 'auto'});
  };
  if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
  if (!restorePageState) resetScroll();
  window.addEventListener('pagehide', rememberScroll);
  window.addEventListener('beforeunload', rememberScroll);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') rememberScroll(); });
  // Names are unique in the workspace, whatever the NR Mode each Design reads.
  const nextName = value => { let name = value, number = 2; while (Object.values(designs).some(item => item.name.toLowerCase() === name.toLowerCase())) name = `${value.slice(0, 108)} (${number++})`; return name; };
  const focusReturn = new Map();
  const status = message => { $('ds-status').textContent = message; };
  const backgroundWorkspaceName = () => document.querySelector('[data-header-active-workspace-name]')?.textContent?.trim() || 'Active workspace';
  const emitPreparationStatus = (statusValue, detail = '', token = backgroundPreparationToken, progress = null) => {
    if (!token || token !== backgroundPreparationToken) return;
    const rendering = detail.includes('Rendering PPT charts') || detail.includes('render PPT charts');
    const queued = String(statusValue || '').toLowerCase() === 'queued';
    window.dispatchEvent(new CustomEvent('drivetest-analyzer:background-task', {detail: {
      id: token, workspace_id: config.workspace, workspace_name: backgroundWorkspaceName(), is_active: true,
      design_name: definition?.name || 'Design',
      label: queued
        ? (rendering ? 'Waiting to render PPT Charts' : 'Waiting to prepare PPT dataset')
        : (rendering ? 'Rendering PPT Charts' : 'Preparing PPT dataset'),
      detail, progress, status: statusValue,
      stop_task_id: `design-prepare:${token}`,
      stop_url: `/api/background-tasks/${encodeURIComponent(config.workspace)}/stop`,
    }}));
    window.dispatchEvent(new Event('drivetest-analyzer:refresh-background-tasks'));
  };
  const dismissPreparationStatus = () => {
    if (!backgroundPreparationToken) return;
    clearTimeout(preparationProgressTimer); preparationProgressTimer = 0;
    emitPreparationStatus('complete');
    backgroundPreparationToken = '';
  };
  const node = (tag, text, className) => { const el = document.createElement(tag); if (text !== undefined) el.textContent = text; if (className) el.className = className; return el; };
  const zoomResetIcon = () => {
    const namespace = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(namespace, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true'); svg.setAttribute('focusable', 'false');
    const circle = document.createElementNS(namespace, 'circle'); circle.setAttribute('cx', '10'); circle.setAttribute('cy', '10'); circle.setAttribute('r', '8');
    const handle = document.createElementNS(namespace, 'path'); handle.setAttribute('d', 'm16 16 6 6');
    const label = document.createElementNS(namespace, 'text'); label.setAttribute('x', '10'); label.setAttribute('y', '10.5'); label.setAttribute('text-anchor', 'middle'); label.setAttribute('dominant-baseline', 'middle'); label.setAttribute('font-family', 'Arial, sans-serif'); label.setAttribute('font-size', '8'); label.setAttribute('font-weight', '700'); label.textContent = '1:1';
    svg.append(circle, handle, label); return svg;
  };
  const option = (value, label) => { const el = node('option', label); el.value = value; return el; };
  const identity = value => String(value).toLocaleLowerCase().replace(/[^a-z0-9]/g, '');
  // A Design only uses CDRs of its own NR Mode (NSA or SA).
  // The NR Mode of the CDRs a Design reads (Designs of before named it technology): any template serves both.
  // NSA+SA (NSA & SA) reads the CDRs of both NR Modes, each row keeping the NR Mode of its CDR.
  const NSA_AND_SA = 'NSA+SA';
  const normalizeDesignNrMode = value => {
    const text = String(value || 'NSA').toUpperCase().replace(/\s+/g, '');
    return ['NSA+SA', 'NSA&SA', 'NSAVSSA', 'BOTH'].includes(text) ? NSA_AND_SA : text === 'SA' ? 'SA' : 'NSA';
  };
  const designNrMode = value => normalizeDesignNrMode(value?.nr_mode || value?.technology || value?.template_technology);
  const nrModeLabel = mode => (mode === NSA_AND_SA ? 'NSA & SA' : mode);
  const nrModeClass = mode => (mode === NSA_AND_SA ? 'nsa-sa' : String(mode).toLowerCase());
  const DESIGN_NR_MODES = ['NSA', 'SA', NSA_AND_SA];
  // With NSA & SA, the campaigns of the SA CDRs: the Campaign filter chooses the NSA ones.
  const SA_CAMPAIGN_FIELD = 'SA Campaign';
  const templateRows = () => Array.isArray(config.templates) ? config.templates : [];
  // Who changes a PPT Design or a PPT Template, as the server says for each one: the user who created it and super-admins,
  // admins too when a user-editor created it. (A Design just saved by the user is theirs to change.)
  const designChangeable = id => !id || designs[id]?.can_change !== false;
  const templateChangeable = name => templateRows().find(row => row.name === name)?.can_change !== false;
  const LOCKED_DESIGN_TITLE = 'You cannot change the slides of this Design or of its template';
  // The Campaign filter chooses the CDRs of a Design (see cdr_auto_selection): Latest campaign and Latest 2
  // campaigns follow the newest campaigns of its NR Mode. A new Design compares its newest two campaigns, or
  // shows the newest one in Multivendor Operator_Vendor, as its newest CDRs did.
  const LATEST_CAMPAIGN = '@latest-campaign', PREVIOUS_CAMPAIGN = '@previous-campaign', LATEST_TWO_CAMPAIGNS = '@latest-2-campaigns', ALL_CAMPAIGNS = '@all-campaigns';
  // Previous campaign is the one before the newest; All available campaigns takes every campaign of the NR Mode each
  // time, also those that arrive later.
  const campaignPresetLabels = {[LATEST_CAMPAIGN]: 'Latest campaign', [LATEST_TWO_CAMPAIGNS]: 'Latest 2 campaigns',
    '@latest-3-campaigns': 'Latest 3 campaigns', '@latest-4-campaigns': 'Latest 4 campaigns',
    [PREVIOUS_CAMPAIGN]: 'Previous campaign', [ALL_CAMPAIGNS]: 'All available campaigns'};
  const isCampaignPreset = value => Object.prototype.hasOwnProperty.call(campaignPresetLabels, String(value));
  const isCampaignField = field => identity(field) === identity('Campaign');
  const defaultCampaignFilter = (scope = 'single', vendorComparison = 'operator_vendor') => [
    scope === 'multivendor' && vendorComparison === 'operator_vendor' ? LATEST_CAMPAIGN : LATEST_TWO_CAMPAIGNS,
  ];
  const campaignFilterKey = filters => Object.keys(filters || {}).find(isCampaignField);
  const campaignFilterValues = value => {
    const key = campaignFilterKey(value?.filters);
    return key ? (value.filters[key] || []).map(String) : null;
  };
  // Changing the Scope or the vendor comparison updates a Campaign that still is the default of the former one.
  const followDefaultCampaign = (previousScope, previousComparison) => {
    const current = campaignFilterValues(definition);
    const previousDefault = defaultCampaignFilter(previousScope, previousComparison);
    if (current && current.length === 1 && current[0] === previousDefault[0]) {
      definition.filters[campaignFilterKey(definition.filters)] = defaultCampaignFilter(definition.scope, definition.vendor_comparison);
    }
  };
  const campaignDisplay = value => campaignPresetLabels[value] || globalThis.campaignLabel?.(value) || value;
  // The Campaign filters of the open Design when its NR Mode changes (as the server does for the Designs list):
  // the campaigns of an NR Mode it keeps reading stay (with NSA & SA, Campaign chooses the NSA CDRs and SA Campaign the
  // SA ones), the others take the newest campaigns of the new NR Mode.
  const followNrModeCampaigns = (previous, next) => {
    const key = campaignFilterKey(definition.filters);
    const current = key ? (definition.filters[key] || []).map(String) : [];
    if (key) delete definition.filters[key];
    const byMode = {
      NSA: ['NSA', NSA_AND_SA].includes(previous) ? current : [],
      SA: previous === NSA_AND_SA ? ((definition.sa_campaigns || []).length ? definition.sa_campaigns : current) : previous === 'SA' ? current : [],
    };
    const fallback = defaultCampaignFilter(definition.scope, definition.vendor_comparison);
    definition.filters.Campaign = (next === NSA_AND_SA ? byMode.NSA : byMode[next]).length ? (next === NSA_AND_SA ? byMode.NSA : byMode[next]) : fallback;
    definition.sa_campaigns = next === NSA_AND_SA ? (byMode.SA.length ? [...byMode.SA] : fallback) : [];
  };
  const multivendorAvailable = Boolean(config.multivendor_available);
  const syncMultivendorAvailability = () => {
    for (const id of ['ds-scope', 'ds-ppt-dataset-scope', 'ds-viewer-scope']) {
      const control = $(id);
      const choice = control?.querySelector('option[value="multivendor"]');
      if (choice) choice.disabled = !multivendorAvailable;
    }
  };
  syncMultivendorAvailability();
  const canonicalDesignDefinition = value => {
    const definitionValue = structuredClone(value || {});
    definitionValue.vendor_comparison ||= 'operator_vendor';
    definitionValue.auto_cdrs = true;
    // The CDRs follow the NR Mode and Campaign: they are never part of what is saved or applied.
    definitionValue.datasets = {};
    for (const kind of ['data', 'voice', 'speech']) definitionValue.datasets[kind] ||= [];
    definitionValue.filters ||= {};
    // Vendor, Vendor V3 and the former Vendor_Only select the vendor alone;
    // Operator_Vendor and OP_Vendor select the operator-specific vendor.
    const vendorField = field => (['vendor', 'vendoronly', 'vendorv3'].includes(identity(field)) ? 'Vendor'
      : ['operatorvendor', 'opvendor'].includes(identity(field)) ? 'Operator_Vendor' : field);
    for (const field of Object.keys(definitionValue.filters)) {
      const target = vendorField(field);
      if (target === field) continue;
      const values = definitionValue.filters[field];
      delete definitionValue.filters[field];
      definitionValue.filters[target] = [...new Set((values || []).map(value => (target === 'Vendor' ? window.normalizeVendorFilterValue?.(value) ?? value : value)))];
    }
    definitionValue.custom_fields ||= [];
    definitionValue.custom_fields = [...new Set(definitionValue.custom_fields.map(vendorField))];
    definitionValue.hidden_filters ||= [];
    definitionValue.hidden_filters = definitionValue.hidden_filters.map(vendorField);
    definitionValue.slide_comments ||= {};
    definitionValue.slide_comment_meta ||= {};
    // The Campaign filter of the SA CDRs belongs to NSA & SA only.
    definitionValue.sa_campaigns = designNrMode(definitionValue) === NSA_AND_SA ? (definitionValue.sa_campaigns || []).map(String) : [];
    if (!definitionValue.date_from) definitionValue.date_from = 'Oldest';
    if (!definitionValue.date_to) definitionValue.date_to = 'Newest';
    return definitionValue;
  };
  const savedRuntimeDesignDefinition = value => {
    const canonical = canonicalDesignDefinition(value);
    canonical.scope ||= 'single';
    return canonical;
  };
  const runtimeDesignDefinition = value => savedRuntimeDesignDefinition(value);
  const rememberUniverse = () => {};
  const persistedDesignDefinition = value => canonicalDesignDefinition(value);
  const canonicalize = value => {
    if (Array.isArray(value)) return value.map(canonicalize);
    if (!value || typeof value !== 'object') return value;
    return Object.fromEntries(Object.keys(value).sort().map(key => [key, canonicalize(value[key])]));
  };
  const canonicalSetValues = values => [...new Set(values || [])].sort((left, right) => {
    const leftKey = JSON.stringify(left), rightKey = JSON.stringify(right);
    return leftKey < rightKey ? -1 : leftKey > rightKey ? 1 : 0;
  });
  const canonicalSelectionDefinition = value => {
    const selection = canonicalDesignDefinition(value);
    selection.datasets = Object.fromEntries(Object.entries(selection.datasets).map(([kind, ids]) => [kind, canonicalSetValues(ids)]));
    selection.filters = Object.fromEntries(Object.entries(selection.filters).map(([field, values]) => [field, canonicalSetValues(values)]));
    selection.custom_fields = canonicalSetValues(selection.custom_fields);
    selection.hidden_filters = canonicalSetValues(selection.hidden_filters);
    if (dateBounds) {
      if (selection.date_from !== 'Oldest' && (selection.date_from < dateBounds.min || selection.date_from > dateBounds.max)) selection.date_from = dateBounds.min;
      if (selection.date_to !== 'Newest' && (selection.date_to < dateBounds.min || selection.date_to > dateBounds.max)) selection.date_to = dateBounds.max;
    }
    return selection;
  };
  const definitionFingerprint = value => JSON.stringify(canonicalize(persistedDesignDefinition(value)));
  const preparedStateFingerprint = value => {
    const preparedDefinition = canonicalSelectionDefinition(value);
    delete preparedDefinition.name;
    delete preparedDefinition.slide_comments;
    delete preparedDefinition.slide_comment_meta;
    return JSON.stringify(canonicalize(preparedDefinition));
  };
  const hasUnsavedDesignChanges = (ignoredFields = []) => {
    if (!definition) return false;
    const current = canonicalDesignDefinition(definition);
    let saved;
    try { saved = canonicalDesignDefinition(JSON.parse(savedDefinition || '{}')); }
    catch (_) { return true; }
    for (const field of ignoredFields) current[field] = saved[field];
    return definitionFingerprint(current) !== definitionFingerprint(saved);
  };
  const savedDesignDefinition = () => {
    try { return canonicalDesignDefinition(JSON.parse(savedDefinition || '{}')); }
    catch (_error) { return {}; }
  };
  const sameFilterValues = (left, right) => JSON.stringify([...(left || [])].sort()) === JSON.stringify([...(right || [])].sort());
  // The filters being applied (their preparation is running, such as after Save Filters) count as applied: they are
  // neither flagged nor asked about while the Design is prepared. A failed preparation leaves them unapplied again.
  const appliedDefinition = () => applyingDesignDefinition || appliedDesignDefinition || savedDesignDefinition();
  const filterControlState = (current, applied, saved, equal = sameFilterValues) => {
    if (!equal(current, applied)) return 'unapplied';
    return equal(applied, saved) ? '' : 'applied-unsaved';
  };
  const filterState = field => filterControlState(definition?.filters?.[field], appliedDefinition().filters?.[field], savedDesignDefinition().filters?.[field]);
  const scopeState = () => filterControlState(
    definition?.scope || 'single', appliedDefinition().scope || 'single', savedDesignDefinition().scope || 'single',
    (left, right) => left === right,
  );
  const dateState = key => filterControlState(
    definition?.[key], appliedDefinition()[key], savedDesignDefinition()[key], (left, right) => left === right,
  );
  const updateFilterControlState = (element, state, date = false) => {
    element.classList.toggle(date ? 'ds-date-picker-unsaved' : 'ds-filter-unsaved', state === 'unapplied');
    element.classList.toggle(date ? 'ds-date-picker-applied-unsaved' : 'ds-filter-applied-unsaved', state === 'applied-unsaved');
  };
  const filterStateFingerprint = value => {
    const selection = canonicalSelectionDefinition(value);
    return JSON.stringify(canonicalize({
      filters: selection.filters, sa_campaigns: selection.sa_campaigns, custom_fields: selection.custom_fields, hidden_filters: selection.hidden_filters,
      scope: selection.scope || 'single', vendor_comparison: selection.vendor_comparison || 'operator_vendor',
      date_from: selection.date_from || 'Oldest', date_to: selection.date_to || 'Newest',
      // The values of the template parameters are saved and applied as the filters.
      parameter_values: selection.parameter_values || {},
    }));
  };
  const preparationStateFingerprint = value => {
    const selection = canonicalSelectionDefinition(value);
    return JSON.stringify(canonicalize({
      datasets: selection.datasets, scope: selection.scope || 'single', filters: selection.filters, sa_campaigns: selection.sa_campaigns,
      custom_fields: selection.custom_fields, hidden_filters: selection.hidden_filters,
      date_from: selection.date_from || 'Oldest', date_to: selection.date_to || 'Newest',
      parameter_values: selection.parameter_values || {},
    }));
  };
  const selectionStateFingerprint = value => {
    const selection = canonicalSelectionDefinition(value);
    return JSON.stringify(canonicalize({
      datasets: selection.datasets, filters: selection.filters, sa_campaigns: selection.sa_campaigns, custom_fields: selection.custom_fields,
      hidden_filters: selection.hidden_filters, date_from: selection.date_from || 'Oldest', date_to: selection.date_to || 'Newest',
    }));
  };
  // A Design the user cannot change keeps the filters it has: theirs are applied, never offered to be saved.
  const hasUnsavedFilterChanges = () => Boolean(definition) && designChangeable(activeId)
    && filterStateFingerprint(definition) !== filterStateFingerprint(savedDesignDefinition());
  const hasUnappliedFilterChanges = () => Boolean(definition)
    && filterStateFingerprint(definition) !== filterStateFingerprint(appliedDefinition());
  // The Scope and dates belong to the filters: there is no separate Dataset Universe any longer.
  const hasUnsavedUniverseChanges = () => false;
  const hasUnappliedUniverseChanges = () => false;
  const hasAppliedUnsavedFilterChanges = () => Boolean(
    prepared?.token && appliedDesignDefinition
    && filterStateFingerprint(appliedDesignDefinition) !== filterStateFingerprint(savedDesignDefinition())
  );
  const designNeedsRefresh = () => Boolean(
    definition && prepared && preparationStateFingerprint(definition) !== appliedFilterState,
  );
  const universeNeedsRefresh = () => false;
  const syncPreparationRefresh = () => {
    const refresh = $('ds-preparing-refresh');
    const ready = $('ds-preparing').dataset.state === 'ready';
    const stale = universeNeedsRefresh() && ready;
    refresh.hidden = !ready || !designNeedsRefresh();
    refresh.disabled = !designNeedsRefresh() || !ready || Boolean(preparing);
    $('ds-preparing-ready').hidden = stale;
    $('ds-preparing-out-of-sync').hidden = !stale;
  };
  const updateFilterActionState = () => {
    syncViewerScope();
    $('ds-save').disabled = !hasUnsavedFilterChanges() || filterActionBusy;
    $('ds-save').title = designChangeable(activeId) ? 'Save and apply the current PPT filters' : designs[activeId]?.change_refusal || '';
    $('ds-apply-filters').disabled = !hasUnappliedFilterChanges() || filterActionBusy;
    syncPreparationRefresh();
  };
  // The browser keeps a few connections to the server: what opens a Design takes the next free one, the states the page
  // polls on its own the last.
  const requestPriority = path => /^\/(prefetched\/|prepared\/|prepare\?|preparation-progress\/)/.test(path) ? 'high'
    : /^\/(statuses|ppt-jobs|comment-engines)(\?|$)/.test(path) ? 'low' : 'auto';
  const api = async (path = '', method = 'GET', body, signal) => {
    const request = () => fetch(`/api/ppt-designer${path}`, {method, signal, cache: 'no-store', priority: requestPriority(path), headers: {'Content-Type': 'application/json'}, ...(body ? {body: JSON.stringify(body)} : {})});
    let response = await request();
    // Some reverse proxies can return a transient, non-JSON 501 while the
    // preparation worker route is being refreshed. A single retry is safe:
    // a 501 response means the POST was rejected before Design processing.
    if (method === 'POST' && path.startsWith('/prepare?') && response.status === 501 && !signal?.aborted) {
      await new Promise(resolve => window.setTimeout(resolve, 250));
      response = await request();
    }
    // Read-only requests are retried after transient gateway errors, which a
    // busy server behind a reverse proxy can return while it catches up.
    const readOnly = method === 'GET' || path.startsWith('/statuses');
    for (let attempt = 1; readOnly && [502, 503, 504].includes(response.status) && attempt <= 2 && !signal?.aborted; attempt += 1) {
      await new Promise(resolve => window.setTimeout(resolve, 750 * attempt));
      response = await request();
    }
    const contentType = String(response.headers.get('content-type') || '').toLocaleLowerCase();
    const payload = contentType.includes('application/json') ? await response.json() : null;
    if (!response.ok) {
      if (!payload && (response.redirected || response.url.includes('/login'))) {
        throw new Error('Your session has expired. Please sign in again.');
      }
      if (!payload) {
        const error = new Error([502, 503, 504].includes(response.status)
          ? `The server did not answer in time (${response.status}). It may be busy with background work; please try again in a moment.`
          : `The PPT API returned an unexpected ${response.status} response. Please reload the page and try again.`);
        error.status = response.status;
        throw error;
      }
      const error = new Error(typeof payload.detail === 'string' ? payload.detail : JSON.stringify(payload.detail));
      error.status = response.status;
      throw error;
    }
    if (!payload) throw new Error('The PPT API returned HTML instead of JSON. Please reload the page and try again.');
    return payload;
  };
  const safe = fn => async (...args) => { try { await fn(...args); } catch (error) { if (error.name !== 'AbortError') { status(error.message); if (window.showInfoDialog) window.showInfoDialog(error.message, {title:'PPT Designer',tone:'error'}); } } };
  const bind = (id, fn) => $(id).addEventListener('click', safe(fn));
  // Pre-caching never blocks an export: the export job pre-caches the chosen
  // universe itself. Only a Design without usable CDRs cannot be exported.
  const designCanExport = id => Boolean(id && !['data-needed', 'error'].includes(designStatuses.get(id)?.state));
  const setActiveDesignHeading = name => {
    const heading = $('ds-active-design-heading');
    heading.replaceChildren(document.createTextNode(name ? 'PPT Filters: ' : 'PPT Filters'));
    if (name) heading.append(node('span', name.toUpperCase(), 'ds-active-design-name'));
  };
  const syncDesignPptActions = () => {
    document.querySelectorAll('[data-design-ppt-id]').forEach(button => {
      button.disabled = !designCanExport(button.dataset.designPptId);
    });
    // Status polling runs every two seconds.  Keep immutable PPT snapshots
    // read-only during those refreshes instead of letting the normal ready
    // Design synchronization re-enable generation controls.
    if (pptDesignViewer) {
      $('ds-generate-ppt').disabled = true;
      $('ds-viewer-export-ppt').disabled = true;
      return;
    }
    const activePptReady = designCanExport(activeId) && !designPreparationTokens.has(activeId) && Boolean(prepared?.slides?.length);
    $('ds-generate-ppt').disabled = !activePptReady;
    $('ds-viewer-export-ppt').disabled = !activePptReady;
  };
  const syncDesignViewActions = () => {
    document.querySelectorAll('[data-design-view-id]').forEach(button => {
      button.disabled = false;
    });
  };
  const setViewEnabled = enabled => { $('ds-view').disabled = !definition; syncDesignViewActions(); syncDesignPptActions(); };
  const updateUnsavedFiltersBadge = () => {
    $('ds-unapplied-filters-badge').hidden = !hasUnappliedFilterChanges();
    $('ds-unsaved-filters-badge').hidden = !hasUnsavedFilterChanges();
  };
  const updateDirtyState = () => { dirty = hasUnsavedDesignChanges(); updateFilterActionState(); updateUnsavedFiltersBadge(); return dirty; };
  // (Demo Mode asks to save them before signing the user out.)
  window.registerUnsavedChanges?.('ppt-designer-design', () => (definition && hasUnsavedDesignChanges() ? `PPT Design “${definition.name || 'Design'}”` : null));
  const updateSavedDefinition = updates => {
    try {
      savedDefinition = definitionFingerprint({...JSON.parse(savedDefinition || '{}'), ...updates});
    } catch (_) {
      savedDefinition = definitionFingerprint(definition);
    }
    updateDirtyState();
  };
  const setPreparationState = (state, phase = 'data') => {
    const notice = $('ds-preparing'), viewerNotice = $('ds-viewer-preparing');
    notice.hidden = state === 'hidden';
    viewerNotice.hidden = state !== 'preparing' || $('ds-viewer').hidden;
    notice.dataset.state = state;
    if (state !== 'ready') { $('ds-preparing-rows').hidden = true; $('ds-preparing-rows').textContent = ''; }
    const ready = state === 'ready';
    const refresh = $('ds-preparing-refresh');
    refresh.hidden = !ready || !designNeedsRefresh();
    syncPreparationRefresh();
    if (state === 'hidden') return;
    const floatingFilters = $('ds-filter-panel').parentElement?.id === 'ds-filter-float';
    $('ds-preparing-title').textContent = ready ? 'PPT dataset is ready' : phase === 'rendering' ? 'Rendering PPT Charts' : 'Preparing PPT dataset';
    $('ds-preparing-detail').textContent = floatingFilters
      ? (ready
        ? 'Dataset and filters are ready. The PPT dataset is ready to use.'
        : phase === 'rendering' ? 'Charts are rendering with the current PPT scope.' : 'Dataset and filters are still loading. The Design will update when preparation is complete.')
      : (ready
        ? "Datasets and filters are ready. You can now open the design using 'View PPT' button below."
        : phase === 'rendering' ? 'Charts are rendering with the current PPT scope. View PPT will become available when rendering is complete.' : 'Dataset and filters are still loading. View Design will become available when preparation is complete.');
  };
  const setPreparationProgress = (progress, detail = 'Preparing…') => {
    const numeric = Number(progress);
    const known = progress !== null && progress !== undefined && progress !== '' && Number.isFinite(numeric);
    const percent = known ? Math.max(0, Math.min(100, Math.round(numeric))) : 0;
    for (const [rootId, barId, labelId] of [
      ['ds-preparing-progress', 'ds-preparing-progress-bar', 'ds-preparing-progress-label'],
      ['ds-viewer-preparing-progress', 'ds-viewer-preparing-progress-bar', 'ds-viewer-preparing-progress-label'],
    ]) {
      const root = $(rootId), bar = $(barId), label = $(labelId);
      root.classList.toggle('is-indeterminate', !known);
      if (known) {
        root.setAttribute('aria-valuemin', '0'); root.setAttribute('aria-valuemax', '100'); root.setAttribute('aria-valuenow', String(percent));
        bar.style.width = `${percent}%`;
      } else {
        root.removeAttribute('aria-valuenow'); bar.style.width = '';
      }
      label.textContent = known ? `${detail} · ${percent}%` : detail;
    }
    $('ds-preparing-detail').textContent = detail;
    $('ds-viewer-preparing-detail').textContent = detail;
  };
  const awaitBackgroundPreparation = async (preparationId, signal) => {
    let missingSince = 0;
    const started = performance.now();
    for (;;) {
      if (signal?.aborted) throw new DOMException('The PPT preparation was superseded.', 'AbortError');
      let progress = null;
      try {
        progress = await api(`/preparation-progress/${encodeURIComponent(preparationId)}`, 'GET', undefined, signal);
        missingSince = 0;
      } catch (error) {
        if (error.name === 'AbortError') throw error;
        // A task can briefly be unregistered between its worker finishing and
        // its result being recorded. Give up only if it stays unknown for 20 s.
        if (error.status === 404 && (missingSince ||= performance.now()) && performance.now() - missingSince > 20000) {
          throw new Error('PPT preparation is no longer active. Please try again.');
        }
      }
      if (progress?.status === 'completed' && progress.token) {
        return api(`/prepared/${encodeURIComponent(progress.token)}`, 'GET', undefined, signal);
      }
      if (progress?.status === 'failed') {
        const error = new Error(progress.detail || 'PPT preparation failed.');
        error.status = progress.code;
        throw error;
      }
      // Most preparations take a second or two: asked often at first, a finished one shows at once.
      const waited = performance.now() - started;
      await new Promise(resolve => window.setTimeout(resolve, waited < 2000 ? 120 : waited < 6000 ? 250 : 500));
    }
  };
  const monitorPreparationProgress = token => {
    clearTimeout(preparationProgressTimer);
    setPreparationProgress(null, 'Waiting for the server to register the PPT preparation task');
    emitPreparationStatus('queued', 'Waiting for the server to register the PPT preparation task', token);
    const refresh = async () => {
      if (!token || token !== backgroundPreparationToken) return;
      try {
        const payload = await api(`/preparation-progress/${encodeURIComponent(token)}`);
        if (token === backgroundPreparationToken) {
          const queued = payload.status === 'queued';
          setPreparationProgress(queued ? null : payload.progress, payload.detail);
          emitPreparationStatus(payload.status || 'processing', payload.detail, token, queued ? null : payload.progress);
        }
      } catch (_) {
        // The task may not yet be registered or may have just completed.
      } finally {
        if (token === backgroundPreparationToken) preparationProgressTimer = setTimeout(refresh, 400);
      }
    };
    void refresh();
  };
  function overlay(id, show) {
    const el = $(id);
    if (show) { focusReturn.set(id, document.activeElement); el.hidden = false; el.querySelector('[role=dialog]').focus(); }
    else { el.hidden = true; focusReturn.get(id)?.focus(); }
    if (id === 'ds-viewer') $('ds-viewer-preparing').hidden = !show || $('ds-preparing').dataset.state !== 'preparing';
    if (id === 'ds-viewer' && show) scheduleTemplateEditorPreload();
    document.body.style.overflow = [...document.querySelectorAll('.ds-overlay')].some(el => !el.hidden) ? 'hidden' : '';
  }
  const restoreAppliedFilterSelection = () => {
    const applied = canonicalDesignDefinition(appliedDefinition());
    definition.filters = structuredClone(applied.filters);
    definition.custom_fields = structuredClone(applied.custom_fields);
    definition.hidden_filters = structuredClone(applied.hidden_filters);
    sources();
    facets();
    updateDirtyState();
  };
  const resolveUnappliedFilterChanges = async () => {
    if (!hasUnappliedFilterChanges()) return 'unchanged';
    const choice = await window.showConfirmDialog(
      'This Design has filter changes that have not been applied. Apply, save or discard them before continuing?',
      {
        title: 'Unapplied PPT filters',
        confirmLabel: 'Apply Filters and Continue',
        secondaryLabel: 'Discard and Continue',
        tertiaryLabel: designChangeable(activeId) ? 'Save and Continue' : undefined,
        cancelLabel: 'Cancel',
        wideActions: true,
      },
    );
    if (!choice) return null;
    if (!$('ds-filter-overlay').hidden) await closeFilters();
    if (choice === 'confirm') {
      await prepare();
      return 'applied';
    }
    if (choice === 'tertiary') {
      if (hasUnsavedFilterChanges()) await save();
      else await prepare();
      return 'saved';
    }
    restoreAppliedFilterSelection();
    status('Discarded unapplied filter changes.');
    return 'discarded';
  };
  const openActiveDesignViewer = async () => {
    if (pptDesignViewer) {
      prepared = null;
      chartPayloads.clear(); renderedChartPayloads.clear();
    }
    pptDesignViewer = null;
    syncPptDesignViewerControls();
    const filterDecision = await resolveUnappliedFilterChanges();
    if (!filterDecision) return;
    if (!$('ds-filter-overlay').hidden) await closeFilters();
    const needsPreparation = !prepared || preparationStateFingerprint(definition) !== appliedFilterState;
    if (needsPreparation) {
      resetViewerForDesign();
      const needsDataPreparation = selectionStateFingerprint(definition) !== appliedSelectionState;
      setPreparationState('preparing', needsDataPreparation ? 'data' : 'rendering');
    }
    overlay('ds-viewer', true);
    if (needsPreparation) await prepare();
    if (prepared?.slides.length) renderSlide();
  };
  const withPptSelection = (design, selectionField, values) => {
    design.filters ||= {};
    for (const filterField of Object.keys(design.filters)) {
      if (identity(filterField) === identity(selectionField)) delete design.filters[filterField];
    }
    if (values.length) design.filters[selectionField] = values;
    return design;
  };
  const pptDialogStorageKey = designId => `drivetest-analyzer:ppt-designer:${config.workspace}:ppt-dialog:${config.username || authenticatedSession}:${designId}`;
  // The PPT export dialog scrolls its body, which would clip an opened
  // selector menu. The menu is fixed right below its field instead, so it can
  // overflow the panel and the dialog without anything scrolling.
  const pptDialogBody = document.querySelector('#ds-ppt-dataset-overlay .ds-ppt-universe-body');
  const placePptDialogMenu = menu => {
    for (const property of ['position', 'left', 'right', 'top', 'bottom', 'width', 'max-height', 'z-index']) menu.style.removeProperty(property);
    const shell = menu.closest('.multiselect-shell');
    if (menu.hidden || !shell) return;
    const shellBounds = shell.getBoundingClientRect();
    const gap = 7;
    // A transformed or filtered ancestor becomes the fixed containing block;
    // use its origin instead of assuming the viewport. The menu's own opening
    // animation must not be measured, so the origin comes from the ancestor.
    let origin = {left: 0, top: 0};
    for (let ancestor = menu.parentElement; ancestor && ancestor !== document.documentElement; ancestor = ancestor.parentElement) {
      const style = getComputedStyle(ancestor);
      if (style.transform !== 'none' || style.filter !== 'none' || (style.backdropFilter && style.backdropFilter !== 'none')
        || /paint|layout|strict|content/.test(style.contain) || /transform|filter/.test(style.willChange)) {
        const bounds = ancestor.getBoundingClientRect();
        origin = {left: bounds.left + ancestor.clientLeft, top: bounds.top + ancestor.clientTop};
        break;
      }
    }
    menu.style.position = 'fixed';
    menu.style.right = 'auto'; menu.style.bottom = 'auto';
    menu.style.width = `${shellBounds.width}px`;
    menu.style.maxHeight = `${Math.max(140, Math.min(320, window.innerHeight - shellBounds.bottom - gap - 8))}px`;
    menu.style.zIndex = '60';
    menu.style.left = `${shellBounds.left - origin.left}px`;
    menu.style.top = `${shellBounds.bottom + gap - origin.top}px`;
  };
  const placeOpenPptDialogMenus = () => pptDialogBody?.querySelectorAll('.multiselect-menu:not([hidden])').forEach(placePptDialogMenu);
  if (pptDialogBody) {
    new MutationObserver(records => records.forEach(record => {
      if (!(record.target instanceof HTMLElement) || !record.target.matches('.multiselect-menu')) return;
      placePptDialogMenu(record.target);
      // Focusing the menu's search field can scroll the body right after it
      // opens; place it again once that settles.
      requestAnimationFrame(() => placePptDialogMenu(record.target));
    })).observe(pptDialogBody, {attributes: true, attributeFilter: ['hidden'], subtree: true});
    pptDialogBody.addEventListener('scroll', placeOpenPptDialogMenus, {passive: true});
    window.addEventListener('resize', placeOpenPptDialogMenus);
  }
  const chooseDesignPptUniverse = (design, designId) => new Promise(resolve => {
    let remembered = null;
    try { remembered = JSON.parse(localStorage.getItem(pptDialogStorageKey(designId)) || 'null'); }
    catch (_) { /* Local storage is optional. */ }
    // The heading starts with the Design's NR Mode and name.
    const headingNrMode = designNrMode(design);
    $('ds-ppt-dataset-nr-mode').textContent = nrModeLabel(headingNrMode);
    $('ds-ppt-dataset-nr-mode').className = `ds-ppt-eyebrow-part ds-ppt-eyebrow-nr-mode-${nrModeClass(headingNrMode)}`;
    $('ds-ppt-dataset-design').textContent = String(design?.name || '');
    const scopeControl = $('ds-ppt-dataset-scope');
    syncMultivendorAvailability();
    scopeControl.value = remembered?.scope === 'multivendor' && !$('ds-ppt-dataset-scope').querySelector('option[value="multivendor"]').disabled ? 'multivendor' : 'single';
    const vendorComparison = $('ds-ppt-vendor-comparison');
    vendorComparison.value = remembered?.vendor_comparison || 'vendor_only';
    const confirm = $('ds-ppt-dataset-confirm');
    // The Campaign chooses the CDRs of the export: the Design's own Campaign unless changed here (null: every campaign).
    const campaignControl = $('ds-ppt-dataset-campaign');
    const campaignCopy = $('ds-ppt-campaign-copy');
    const cdrsNote = $('ds-ppt-cdrs');
    const operatorSection = $('ds-ppt-operator-section');
    const operatorControl = $('ds-ppt-dataset-operator');
    const operatorCopy = $('ds-ppt-operator-copy');
    const vendorSection = $('ds-ppt-vendor-section');
    const vendorControl = $('ds-ppt-dataset-vendor');
    vendorControl.dataset.multiselectVendorOnly = 'true';
    const vendorCopy = $('ds-ppt-vendor-copy');
    const regionSection = $('ds-ppt-region-section');
    const regionControl = $('ds-ppt-dataset-region');
    const regionCopy = $('ds-ppt-region-copy');
    const citySection = $('ds-ppt-city-section');
    const cityControl = $('ds-ppt-dataset-city');
    const cityCopy = $('ds-ppt-city-copy');
    const dateFrom = $('ds-ppt-date-from'), dateTo = $('ds-ppt-date-to');
    const automaticFrom = $('ds-ppt-date-from-auto'), automaticTo = $('ds-ppt-date-to-auto');
    const dateStatus = $('ds-ppt-date-status');
    const savedDateFrom = String(remembered?.date_from || design?.date_from || 'Oldest');
    const savedDateTo = String(remembered?.date_to || design?.date_to || 'Newest');
    automaticFrom.checked = savedDateFrom === 'Oldest'; automaticTo.checked = savedDateTo === 'Newest';
    dateFrom.value = /^\d{4}-\d{2}-\d{2}$/.test(savedDateFrom) ? savedDateFrom : '';
    dateTo.value = /^\d{4}-\d{2}-\d{2}$/.test(savedDateTo) ? savedDateTo : '';
    let geographyLoading = false;
    let geographyRequest = 0;
    // The campaigns and the CDRs they choose come at once (from the CDR Filter Facets), before the other values.
    let exportCdrsRequest = 0;
    let renderedCampaigns = '';
    campaignControl.disabled = true;
    campaignControl.replaceChildren(option('', 'Loading campaigns…'));
    campaignControl.dispatchEvent(new Event('multiselect:options-updated'));
    cdrsNote.replaceChildren();
    const selectedOperators = () => [...selectionState.operators.values];
    const selectedVendors = () => [...selectionState.vendors.values];
    const selectedRegions = () => [...selectionState.regions.values];
    const selectedCities = () => [...selectionState.cities.values];
    const selectionControls = {
      operators: operatorControl, vendors: vendorControl, regions: regionControl, cities: cityControl,
    };
    // PPT Filters start from the values saved in the Design; a field
    // it does not filter starts with every value of the selected CDRs.
    const selectionFields = {operators: 'Operator', vendors: 'Vendor', regions: 'Region', cities: 'City'};
    // Save Universe and Save Filters update this saved definition.
    let savedDesign = design;
    const savedDesignSelection = field => {
      const filters = savedDesign?.filters || {};
      const key = Object.keys(filters).find(item => identity(item) === identity(field));
      return key && Array.isArray(filters[key]) ? filters[key].map(String).filter(Boolean) : null;
    };
    const selectionState = Object.fromEntries(Object.keys(selectionControls).map(key => {
      const saved = savedDesignSelection(selectionFields[key]);
      return [key, saved?.length ? {values: saved, all: false} : {values: [], all: true}];
    }));
    let campaignSelection = Array.isArray(remembered?.campaigns) ? remembered.campaigns.map(String)
      : remembered && remembered.campaigns === null ? null : savedDesignSelection('Campaign');
    // "Show All Filters" adds the Design's other main filters and its
    // Additional Filters, each starting from its saved Design values.
    const dialogPanel = $('ds-ppt-dataset-overlay').querySelector('[role=dialog]');
    const showAllButton = $('ds-ppt-show-all-filters');
    const extraMainHost = $('ds-ppt-extra-main-filters');
    const additionalGroup = $('ds-ppt-additional-group');
    const additionalHost = $('ds-ppt-additional-filters');
    const mainFieldIds = new Set([...Object.values(selectionFields), 'Campaign'].map(identity));
    const hiddenFieldIds = new Set((design?.hidden_filters || []).map(identity));
    const additionalFields = [...new Set((design?.custom_fields || []).map(String))];
    const additionalFieldIds = new Set(additionalFields.map(identity));
    const extraMainFields = [...(config.filter_fields || facetFields).filter(field => !hiddenFieldIds.has(identity(field))), ...Object.keys(design?.filters || {})]
      .filter((field, index, all) => !mainFieldIds.has(identity(field)) && !additionalFieldIds.has(identity(field))
        && all.findIndex(item => identity(item) === identity(field)) === index);
    const extraFilterLabel = (field, custom) => custom ? field : field === 'technology_primary' ? 'Technology' : field.replaceAll('_', ' ').replace(/\b\w/g, letter => letter.toUpperCase());
    const extraFilters = new Map();
    let showAllFilters = false;
    let extraFiltersRequest = 0;
    extraMainHost.replaceChildren(); additionalHost.replaceChildren();
    extraMainHost.hidden = true; additionalGroup.hidden = true;
    dialogPanel.classList.remove('ds-ppt-all-filters');
    showAllButton.textContent = 'Show All Filters';
    showAllButton.setAttribute('aria-expanded', 'false');
    showAllButton.disabled = !extraMainFields.length && !additionalFields.length;
    showAllButton.title = showAllButton.disabled ? 'This Design has no other filters.' : 'Show every PPT filter, including Additional Filters';
    const buildExtraFilters = () => {
      if (extraFilters.size) return;
      for (const [fields, host, custom] of [[extraMainFields, extraMainHost, false], [additionalFields, additionalHost, true]]) {
        for (const field of fields) {
          const label = extraFilterLabel(field, custom);
          const section = node('section', undefined, 'ds-ppt-universe-section ds-ppt-extra-filter');
          const control = document.createElement('select');
          control.multiple = true; control.size = 1; control.disabled = true;
          control.setAttribute('aria-label', `PowerPoint ${label} filter`);
          control.dataset.filterFieldName = field;
          control.append(extraPlaceholder('Loading available values…'));
          section.append(node('h3', label), control);
          host.append(section);
          control.onchange = () => updateSaveState();
          extraFilters.set(field, {control, loaded: false, saved: savedDesignSelection(field)});
        }
      }
      if (!additionalFields.length) additionalHost.append(node('p', 'No additional filters have been added.', 'form-note'));
      globalThis.setupCustomMultiSelects?.();
    };
    // A marked placeholder makes the selector read "Loading available values…"
    // instead of "None Selected" while its values load.
    const extraPlaceholder = text => { const entry = option('', text); entry.selected = true; return entry; };
    const loadExtraFilterOptions = async () => {
      const request = ++extraFiltersRequest;
      const previousSelections = new Map([...extraFilters].map(([field, state]) => [field, state.loaded ? {
        values: [...state.control.selectedOptions].map(item => item.value),
        all: [...state.control.options].every(item => item.selected),
      } : null]));
      for (const state of extraFilters.values()) {
        state.loaded = false;
        state.control.disabled = true;
        state.control.replaceChildren(extraPlaceholder('Loading available values…'));
        state.control.dispatchEvent(new Event('multiselect:options-updated'));
      }
      updateSaveState();
      // One request returns every field, from the CDR profiles when possible.
      let options = {};
      try {
        options = (await api('/filter-options/batch', 'POST', {definition: exportUniverse(), fields: [...extraFilters.keys()]})).options || {};
      } catch (_error) { options = {}; }
      if (request !== extraFiltersRequest) return;
      for (const [field, state] of extraFilters) {
        const values = (options[field] || []).map(String);
        const previous = previousSelections.get(field);
        const wanted = previous ? (previous.all ? values : previous.values) : state.saved;
        const kept = wanted?.length ? values.filter(value => wanted.includes(value)) : [];
        const selected = new Set(kept.length ? kept : values);
        state.control.replaceChildren(...values.map(value => {
          const entry = option(value, value || '(Empty)'); entry.selected = selected.has(value); return entry;
        }));
        if (!values.length) state.control.append(extraPlaceholder('No matching values'));
        state.control.disabled = !values.length;
        state.loaded = values.length > 0;
        state.control.dispatchEvent(new Event('multiselect:options-updated'));
      }
      updateSaveState();
    };
    const extraFilterSelections = () => Object.fromEntries([...extraFilters].filter(([, state]) => state.loaded).map(([field, state]) => {
      const available = [...state.control.options].filter(item => item.value !== '' || item.textContent === '(Empty)');
      const values = available.filter(item => item.selected).map(item => item.value);
      // Every value selected keeps the Design's open selection.
      return [field, values.length === available.length ? [] : values];
    }));
    // Save Filters is enabled only when the dialog differs from what the Design has saved.
    const saveFiltersButton = $('ds-ppt-save-filters');
    let savingDesignPart = false;
    const sameValues = (left, right) => left.length === right.length && left.every(value => right.includes(value));
    const dialogUniverse = () => ({
      scope: scopeControl.value, vendor_comparison: vendorComparison.value,
      date_from: automaticFrom.checked ? 'Oldest' : dateFrom.value,
      date_to: automaticTo.checked ? 'Newest' : dateTo.value,
    });
    const universeChanged = () => {
      const current = dialogUniverse();
      const saved = savedDesign || {};
      const savedCampaigns = savedDesignSelection('Campaign');
      // The vendor comparison only counts in Multivendor Comparison.
      return (current.scope === 'multivendor' && current.vendor_comparison !== (saved.vendor_comparison || 'operator_vendor'))
        || current.scope !== (saved.scope === 'multivendor' ? 'multivendor' : 'single')
        || current.date_from !== String(saved.date_from || 'Oldest') || current.date_to !== String(saved.date_to || 'Newest')
        || (campaignSelection === null) !== (savedCampaigns === null)
        || (campaignSelection !== null && !sameValues(campaignSelection, savedCampaigns || []));
    };
    // A field reads as changed when its selection differs from the saved one,
    // comparing only values the selected CDRs contain; every value selected
    // equals an open (unfiltered) selection.
    const changedFilterFields = () => {
      const changes = {};
      const compare = (field, control, currentAll, currentValues) => {
        const available = [...control.options].filter(item => !control.disabled && (item.value !== '' || item.textContent === '(Empty)')).map(item => item.value);
        if (!available.length) return;
        const saved = savedDesignSelection(field);
        const savedPresent = saved?.length ? saved.filter(value => available.includes(value)) : [];
        const savedAll = !savedPresent.length || savedPresent.length === available.length;
        const changed = currentAll ? !savedAll : savedAll || !sameValues(savedPresent, currentValues);
        if (changed) changes[field] = currentAll ? [] : currentValues;
      };
      for (const [key, field] of Object.entries(selectionFields)) compare(field, selectionControls[key], selectionState[key].all, selectionState[key].values);
      for (const [field, state] of extraFilters) {
        if (!state.loaded) continue;
        const values = [...state.control.selectedOptions].map(item => item.value);
        const available = [...state.control.options].filter(item => item.value !== '' || item.textContent === '(Empty)');
        compare(field, state.control, values.length === available.length, values);
      }
      return changes;
    };
    const updateSaveState = () => {
      const busy = savingDesignPart || geographyLoading;
      // Saved in the Design: only for who changes it.
      const locked = !designChangeable(designId);
      saveFiltersButton.disabled = busy || locked || (!universeChanged() && !Object.keys(changedFilterFields()).length);
      saveFiltersButton.title = locked ? designs[designId]?.change_refusal || '' : 'Save the selected Scope, dates and filters in the Design';
    };
    const saveDesignPart = async part => {
      savingDesignPart = true; updateSaveState();
      try {
        const item = structuredClone(designs[designId] || savedDesign);
        const savedComparison = item.vendor_comparison || 'operator_vendor';
        Object.assign(item, dialogUniverse());
        if (item.scope !== 'multivendor') item.vendor_comparison = savedComparison;
        item.filters ||= {};
        for (const [field, values] of Object.entries(changedFilterFields())) {
          for (const key of Object.keys(item.filters)) if (identity(key) === identity(field)) delete item.filters[key];
          if (values.length) item.filters[field] = values;
        }
        for (const key of Object.keys(item.filters)) if (isCampaignField(key)) delete item.filters[key];
        if (campaignSelection !== null) item.filters.Campaign = campaignSelection;
        const result = await api(`/${encodeURIComponent(designId)}`, 'PUT', item);
        designs[designId] = structuredClone(result.definition);
        noteDesignUpdate(designId, result);
        savedDesign = designs[designId];
        if (designId === activeId && definition) {
          definition = copyDefinitionFields(definition, canonicalDesignDefinition(result.definition), filterDefinitionFields);
          savedDefinition = definitionFingerprint(result.definition);
          updateDirtyState(); sources(); facets();
        }
        library();
        status(`Saved the Scope, dates and filters of “${result.definition.name}”.`);
      } catch (error) {
        window.showInfoDialog?.(error.message, {title: 'PPT Designer', tone: 'error'});
      } finally {
        savingDesignPart = false; updateSaveState();
      }
    };
    saveFiltersButton.onclick = () => { void saveDesignPart(); };
    showAllButton.onclick = () => {
      showAllFilters = !showAllFilters;
      dialogPanel.classList.toggle('ds-ppt-all-filters', showAllFilters);
      extraMainHost.hidden = !showAllFilters; additionalGroup.hidden = !showAllFilters;
      showAllButton.textContent = showAllFilters ? 'Show Main Filters' : 'Show All Filters';
      showAllButton.setAttribute('aria-expanded', String(showAllFilters));
      if (showAllFilters && !extraFilters.size) { buildExtraFilters(); void loadExtraFilterOptions(); }
    };
    const rememberDialog = () => {
      const choice = {
        scope: scopeControl.value, vendor_comparison: vendorComparison.value, campaigns: campaignSelection,
        date_from: automaticFrom.checked ? 'Oldest' : dateFrom.value,
        date_to: automaticTo.checked ? 'Newest' : dateTo.value,
      };
      for (const [key, state] of Object.entries(selectionState)) {
        choice[key] = state.values;
        choice[`${key}_all`] = state.all;
      }
      try { localStorage.setItem(pptDialogStorageKey(designId), JSON.stringify(choice)); }
      catch (_) { /* Local storage is optional. */ }
    };
    const rememberSelection = key => {
      const control = selectionControls[key];
      const available = [...control.options].filter(item => !item.disabled && item.value && item.value !== MAIN_CITIES && !globalThis.valuePatterns?.isPattern(item.value));
      const values = [...control.selectedOptions].map(item => item.value).filter(Boolean);
      const patterns = values.filter(value => globalThis.valuePatterns?.isPattern(value));
      selectionState[key] = values.includes(MAIN_CITIES) ? {values: [MAIN_CITIES], all: false}
        : {values, all: !patterns.length && available.length === values.length};
      rememberDialog();
      updateConfirmState();
    };
    const exportUniverse = () => ({
      ...structuredClone(design), scope: scopeControl.value, vendor_comparison: vendorComparison.value,
      date_from: automaticFrom.checked ? 'Oldest' : dateFrom.value,
      date_to: automaticTo.checked ? 'Newest' : dateTo.value,
      // The values offered are those of the CDRs of the chosen campaigns, whatever the saved Design filters.
      filters: campaignSelection === null ? {} : {Campaign: campaignSelection},
    });
    const updateConfirmState = () => {
      let dateError = '';
      if (!automaticFrom.checked && !dateFrom.value) dateError = 'Choose a start date or use the oldest available date.';
      else if (!automaticTo.checked && !dateTo.value) dateError = 'Choose an end date or use the newest available date.';
      else if (!automaticFrom.checked && !automaticTo.checked && dateFrom.value > dateTo.value) dateError = 'Date from must not be later than Date to.';
      dateStatus.textContent = dateError;
      const noCampaign = Array.isArray(campaignSelection) && !campaignSelection.length;
      confirm.disabled = Boolean(dateError) || geographyLoading || noCampaign;
      // Say why the action is waiting instead of looking unresponsive.
      confirm.textContent = geographyLoading ? 'Loading values…' : 'Generate PPT';
      confirm.title = geographyLoading
        ? 'Loading the Campaigns, Operators, Vendors, Regions and Cities of the CDRs…'
        : noCampaign ? 'Choose at least one campaign.' : dateError;
      confirm.classList.toggle('is-busy', geographyLoading);
      updateSaveState();
    };
    const refreshExportCdrs = async () => {
      const request = ++exportCdrsRequest;
      globalThis.renderAutoCdrList?.(cdrsNote, null, {loading: true});
      try {
        const result = await api('/auto-cdrs', 'POST', exportUniverse());
        if (request !== exportCdrsRequest) return;
        const campaigns = (result.options?.Campaign || []).map(String).filter(Boolean);
        const signature = JSON.stringify(campaigns);
        if (signature !== renderedCampaigns || campaignControl.disabled) { renderedCampaigns = signature; renderCampaigns(campaigns); }
        globalThis.renderAutoCdrList?.(cdrsNote, result.cdrs || {});
      } catch (error) {
        if (request === exportCdrsRequest) { cdrsNote.replaceChildren(node('p', error.message, 'form-note')); }
      }
    };
    const refreshGeography = async () => {
      void refreshExportCdrs();
      const request = ++geographyRequest;
      geographyLoading = true;
      for (const {section, control, copy, label} of [
        {section: operatorSection, control: operatorControl, copy: operatorCopy, label: 'Operators'},
        {section: vendorSection, control: vendorControl, copy: vendorCopy, label: 'Vendors'},
        {section: regionSection, control: regionControl, copy: regionCopy, label: 'Regions'},
        {section: citySection, control: cityControl, copy: cityCopy, label: 'Cities'},
      ]) {
        section.hidden = false;
        copy.textContent = `Loading available ${label.toLocaleLowerCase()}…`;
        control.disabled = true;
        control.replaceChildren(option('', 'Loading available values…'));
        control.dispatchEvent(new Event('multiselect:options-updated'));
      }
      updateConfirmState();
      try {
        const geography = await api('/geography-options', 'POST', exportUniverse());
        if (request !== geographyRequest) return;
        for (const [field, key, rawValues] of [
          ['Operator', 'operators', geography.operators || []],
          ['Vendor', 'vendors', geography.vendors || []],
          ['Region', 'regions', geography.regions || []], ['City', 'cities', geography.cities || []],
        ]) {
          const values = rawValues.map(String).map(value => value.trim()).filter(Boolean);
          const isOperator = field === 'Operator';
          const isVendor = field === 'Vendor';
          const isRegion = field === 'Region';
          const section = isOperator ? operatorSection : isVendor ? vendorSection : isRegion ? regionSection : citySection;
          const control = isOperator ? operatorControl : isVendor ? vendorControl : isRegion ? regionControl : cityControl;
          const copy = isOperator ? operatorCopy : isVendor ? vendorCopy : isRegion ? regionCopy : cityCopy;
          const previous = selectionState[key];
          if (values.length <= 1) {
            const label = field;
            section.hidden = false;
            control.disabled = true;
            control.replaceChildren();
            if (values.length === 1) {
              const onlyValue = option(values[0], values[0]); onlyValue.selected = true; control.append(onlyValue);
              copy.textContent = `This workspace has only one available ${label}; it cannot be filtered.`;
            } else {
              control.append(option('', `No ${label.toLocaleLowerCase()} values are available.`));
              copy.textContent = `This workspace has no available ${label.toLocaleLowerCase()} values to filter.`;
            }
            control.dispatchEvent(new Event('multiselect:options-updated'));
            selectionState[key] = {values, all: true};
            continue;
          }
          // Cities offers Main Cities first: exported as such, it is the Main Cities of the workspace.
          const mainCitiesChosen = field === 'City' && previous.values.includes(MAIN_CITIES);
          // The Operator patterns chosen (VF*) stay, first: they take every value they match (see value_patterns.py).
          const patterns = field === 'Operator' ? previous.values.filter(value => globalThis.valuePatterns?.isPattern(value)) : [];
          const retained = values.filter(value => previous.values.includes(value));
          const selected = new Set(mainCitiesChosen ? [] : previous.all || (!retained.length && !patterns.length) ? values : retained);
          control.disabled = false;
          control.replaceChildren();
          control.append(...patterns.map(value => {
            const entry = option(value, value); entry.selected = true;
            Object.assign(entry.dataset, {tag: globalThis.valuePatterns.tag(value), tagClass: 'user-choice-tag-pattern'});
            return entry;
          }));
          const withMainCities = field === 'City' && (mainCities.length > 0 || mainCitiesChosen);
          if (withMainCities) control.append(mainCitiesOption(mainCitiesChosen));
          control.append(...values.map((value, index) => {
            const entry = option(value, value); entry.selected = selected.has(value);
            if (withMainCities && index === 0) entry.dataset.dividerBefore = 'true';
            return entry;
          }));
          control.dispatchEvent(new Event('multiselect:options-updated'));
          selectionState[key] = mainCitiesChosen ? {values: [MAIN_CITIES], all: false}
            : {values: [...patterns, ...selected], all: !patterns.length && selected.size === values.length};
          copy.textContent = `Select one or more ${field === 'Operator' ? 'Operators' : field === 'Vendor' ? 'Vendors' : field === 'Region' ? 'Regions' : 'Cities'} to include in this PowerPoint export.`;
        }
        rememberDialog();
        if (extraFilters.size) void loadExtraFilterOptions();
      } catch (error) {
        if (request !== geographyRequest) return;
        operatorSection.hidden = true;
        vendorSection.hidden = true;
        regionSection.hidden = true;
        citySection.hidden = true;
        dateStatus.textContent = error.message;
      } finally {
        if (request === geographyRequest) { geographyLoading = false; updateConfirmState(); }
      }
    };
    const syncDateControls = () => {
      dateFrom.disabled = automaticFrom.checked; dateTo.disabled = automaticTo.checked;
      dateFrom.max = automaticTo.checked ? '' : dateTo.value;
      dateTo.min = automaticFrom.checked ? '' : dateFrom.value;
      updateConfirmState();
      void refreshGeography();
    };
    const renderCampaigns = campaigns => {
      const values = [...campaigns].sort((left, right) => (globalThis.campaignCompare?.(left, right) ?? left.localeCompare(right)));
      const chosen = new Set(campaignSelection || []);
      campaignControl.replaceChildren(
        ...Object.keys(campaignPresetLabels).map(value => {
          const entry = option(value, campaignPresetLabels[value]); entry.selected = chosen.has(value);
          entry.dataset.campaignPreset = 'true'; entry.dataset.optionClass = 'ds-campaign-preset';
          return entry;
        }),
        ...values.map((value, index) => {
          const entry = option(value, campaignDisplay(value));
          entry.selected = campaignSelection === null || chosen.has(value);
          if (index === 0) entry.dataset.dividerBefore = 'true';
          return entry;
        }),
      );
      campaignControl.disabled = false;
      campaignControl.dataset.multiselectDynamicAll = 'true';
      campaignCopy.textContent = designNrMode(design) === NSA_AND_SA
        ? 'The NSA and SA CDRs of the chosen campaigns are used: Latest campaign, Latest 2, 3 and 4 campaigns and Previous campaign follow the newest ones of each NR Mode (Flex campaigns only when checked).'
        : `The CDRs of ${designNrMode(design)} of the chosen campaigns are used: Latest campaign, Latest 2, 3 and 4 campaigns and Previous campaign follow the newest ones (Flex campaigns only when checked).`;
      campaignControl.dispatchEvent(new Event('multiselect:options-updated'));
    };
    campaignControl.onchange = () => {
      const chosen = [...campaignControl.selectedOptions].map(item => item.value).filter(Boolean);
      const presets = chosen.filter(isCampaignPreset), campaigns = chosen.filter(value => !isCampaignPreset(value));
      const previous = campaignSelection || [];
      const addedPreset = presets.find(value => !previous.includes(value));
      const explicit = [...campaignControl.options].filter(item => item.value && !isCampaignPreset(item.value));
      if (campaignControl.dataset.multiselectDynamicAllSelected === 'true') {
        delete campaignControl.dataset.multiselectDynamicAllSelected;
        campaignSelection = null;
      } else if (addedPreset) campaignSelection = [addedPreset];
      else if (campaigns.length && campaigns.length === explicit.length) campaignSelection = null;
      else campaignSelection = campaigns.length ? campaigns : presets;
      // The open menu shows the choice at once: a Latest choice stands alone.
      const shown = new Set(campaignSelection === null ? explicit.map(item => item.value) : campaignSelection);
      if ([...campaignControl.options].some(item => item.selected !== shown.has(item.value))) {
        for (const item of campaignControl.options) item.selected = shown.has(item.value);
        campaignControl.dispatchEvent(new Event('multiselect:options-updated'));
      }
      rememberDialog(); updateConfirmState(); void refreshGeography();
    };
    const renderChoices = () => {
      const scope = scopeControl.value;
      $('ds-ppt-vendor-comparison-section').hidden = scope !== 'multivendor';
      updateConfirmState();
    };
    let finished = false;
    const finish = value => {
      if (finished) return;
      finished = true; overlay('ds-ppt-dataset-overlay', false); resolve(value);
    };
    $('ds-ppt-dataset-cancel').onclick = () => finish(null);
    scopeControl.onchange = () => { renderChoices(); rememberDialog(); void refreshGeography(); };
    vendorComparison.onchange = () => { renderChoices(); rememberDialog(); void refreshGeography(); };
    operatorControl.onchange = () => rememberSelection('operators');
    vendorControl.onchange = () => rememberSelection('vendors');
    regionControl.onchange = () => rememberSelection('regions');
    cityControl.onchange = () => {
      const chosen = exclusiveMainCities([...cityControl.selectedOptions].map(item => item.value).filter(Boolean), selectionState.cities.values);
      if ([...cityControl.options].some(item => item.selected !== chosen.includes(item.value))) {
        for (const item of cityControl.options) item.selected = chosen.includes(item.value);
        cityControl.dispatchEvent(new Event('multiselect:options-updated'));
      }
      rememberSelection('cities');
    };
    automaticFrom.onchange = () => { syncDateControls(); rememberDialog(); };
    automaticTo.onchange = () => { syncDateControls(); rememberDialog(); };
    dateFrom.oninput = () => { syncDateControls(); rememberDialog(); };
    dateTo.oninput = () => { syncDateControls(); rememberDialog(); };
    // The writer of the auto comments, offered when Super Admin enabled more than one: the one the viewer generates
    // comments with, and a change here is the viewer's choice too.
    const autoCommentsControl = $('ds-ppt-auto-comments'), writerControl = $('ds-ppt-comment-writer');
    writerControl.replaceChildren(...commentEngines.engines.map(engine => { const option = node('option', engine.label); option.value = engine.id; return option; }));
    writerControl.value = selectedCommentEngine;
    const syncAutoCommentsWriter = () => { $('ds-ppt-comment-writer-section').hidden = commentEngines.engines.length < 2 || autoCommentsControl.value === 'off'; };
    autoCommentsControl.value = lastAutoComments;
    autoCommentsControl.onchange = syncAutoCommentsWriter;
    writerControl.onchange = () => { selectedCommentEngine = writerControl.value; syncCommentWriters(); };
    syncAutoCommentsWriter();
    confirm.onclick = () => { for (const key of Object.keys(selectionControls)) rememberSelection(key); finish({
      scope: scopeControl.value, vendor_comparison: vendorComparison.value, auto_comments: autoCommentsControl.value,
      auto_comments_engine: commentEngine(),
      campaigns: campaignSelection,
      date_from: automaticFrom.checked ? 'Oldest' : dateFrom.value,
      date_to: automaticTo.checked ? 'Newest' : dateTo.value,
      operators: selectedOperators(),
      vendors: selectedVendors(),
      regions: selectedRegions(),
      cities: selectedCities(),
      extra_filters: extraFilterSelections(),
    }); };
    renderChoices();
    syncDateControls();
    $('ds-ppt-dataset-overlay').querySelector('[role=dialog]').onkeydown = event => { if (event.key === 'Escape') finish(null); };
    overlay('ds-ppt-dataset-overlay', true);
  });
  // The Auto comments of the last PPT generated in this page, offered again by the next one.
  let lastAutoComments = 'off';
  async function queueDesignPptExport(id, item, {chooseScope = false} = {}) {
    let exportDefinition = item;
    let autoComments = lastAutoComments;
    let autoCommentsEngine = commentEngine();
    let preparationToken = null;
    let filterDecision = 'unchanged';
    let selectedOperators = [];
    let selectedVendors = [];
    let selectedRegions = [];
    let selectedCities = [];
    if (chooseScope) {
      const universeChoice = await chooseDesignPptUniverse(item, id);
      if (!universeChoice) return;
      exportDefinition = JSON.parse(JSON.stringify(item));
      exportDefinition.scope = universeChoice.scope;
      exportDefinition.vendor_comparison = universeChoice.vendor_comparison;
      autoComments = universeChoice.auto_comments || 'off';
      autoCommentsEngine = universeChoice.auto_comments_engine || '';
      // The queued server worker chooses the CDRs of these campaigns; never make the library button wait for
      // a cache lookup or every chart model before the job exists.
      delete exportDefinition.datasets;
      withPptSelection(exportDefinition, 'Campaign', universeChoice.campaigns || []);
      exportDefinition.date_from = universeChoice.date_from;
      exportDefinition.date_to = universeChoice.date_to;
      selectedOperators = universeChoice.operators;
      selectedVendors = universeChoice.vendors;
      selectedRegions = universeChoice.regions;
      selectedCities = universeChoice.cities;
      withPptSelection(exportDefinition, 'Operator', selectedOperators);
      withPptSelection(exportDefinition, 'Vendor', selectedVendors);
      withPptSelection(exportDefinition, 'Region', selectedRegions);
      withPptSelection(exportDefinition, 'City', selectedCities);
      for (const [field, values] of Object.entries(universeChoice.extra_filters || {})) withPptSelection(exportDefinition, field, values);
    } else {
      filterDecision = id === activeId ? await resolveUnappliedFilterChanges() : 'unchanged';
      if (!filterDecision) return;
      if (id === activeId && prepared?.token) {
        const exportAppliedDefinition = appliedDesignDefinition || definition;
        if (filterDecision !== 'unchanged') {
          exportDefinition = JSON.parse(JSON.stringify(exportAppliedDefinition));
          preparationToken = prepared.token;
        } else if (hasAppliedUnsavedFilterChanges()) {
          const choice = await window.showConfirmDialog(
            'This Design has applied filters that have not been saved. Which filters should the PowerPoint use?',
            {
              title: 'Choose PowerPoint filters',
              confirmLabel: 'Use Current Filters',
              secondaryLabel: 'Use Saved Filters',
              cancelLabel: 'Cancel',
              wideActions: true,
            },
          );
          if (choice === 'confirm') {
            exportDefinition = JSON.parse(JSON.stringify(exportAppliedDefinition));
            preparationToken = prepared.token;
          } else if (choice === 'secondary') exportDefinition = savedDesignDefinition();
          else return;
        } else {
          exportDefinition = JSON.parse(JSON.stringify(exportAppliedDefinition));
          preparationToken = prepared.token;
        }
      }
    }
    if (!chooseScope && filterDecision === 'unchanged' && !hasAppliedUnsavedFilterChanges()) {
      // The auto comments are written by the writer chosen in the menu of the comment tools of the viewer.
      const writer = commentEngine() ? ` (writer: ${(commentEngines.engines.find(engine => engine.id === autoCommentsEngine) || {}).label || 'Rules'})` : '';
      const decision = await window.showConfirmDialog(
        `Generate a PowerPoint presentation for “${exportDefinition.name}”?`,
        {title: 'Generate PPT', confirmLabel: 'Generate PPT', optionLabel: `Auto comments: write generated comments on the slides without comments${writer}`,
          optionChecked: autoComments !== 'off'},
      );
      if (!decision?.accepted) return;
      autoComments = decision.optionChecked ? (autoComments === 'off' ? 'empty' : autoComments) : 'off';
    }
    if (!chooseScope && exportDefinition.scope === 'multivendor') {
      const choice = await window.showConfirmDialog(
        'Keep operators separate within each vendor (Operator_Vendor), or pool all selected operators by Vendor?',
        {title: 'Choose vendor comparison', confirmLabel: 'Vendor (All Operators Combined)', secondaryLabel: 'Operator_Vendor', cancelLabel: 'Cancel', wideActions: true},
      );
      if (choice !== 'confirm' && choice !== 'secondary') return;
      exportDefinition = structuredClone(exportDefinition);
      exportDefinition.vendor_comparison = choice === 'secondary' ? 'operator_vendor' : 'vendor_only';
      preparationToken = null;
    }
    // Queuing validates the universe and resolves the cover labels on the
    // server, which can take a few seconds on a busy server: show it.
    lastAutoComments = autoComments;
    let queued = null;
    window.showLoadingOverlay?.('Queuing PPT', `Preparing the PowerPoint export for “${exportDefinition.name}”…`);
    try {
      queued = await api(`/${encodeURIComponent(id)}/export-ppt`, 'POST', {
        definition: exportDefinition,
        preparation_token: preparationToken,
        // Legend entries hidden in the viewer are exported hidden as well.
        legend_visibility: legendVisibilityPayload(id),
        auto_comments: autoComments,
        auto_comments_engine: autoComments === 'off' ? '' : autoCommentsEngine,
        ...(chooseScope ? {
          selected_operators: selectedOperators,
          selected_vendors: selectedVendors,
          selected_regions: selectedRegions,
          selected_cities: selectedCities,
        } : {}),
      });
    } finally {
      window.hideLoadingOverlay?.();
    }
    status(`PPT export queued for “${exportDefinition.name}”.`);
    if (queued?.job_id) openPptProgress(queued.job_id, exportDefinition.name);
    await refreshDesignPptJobs({force: true});
    window.dispatchEvent(new Event('drivetest-analyzer:refresh-background-tasks'));
  }
  // The progress panel of the PPT just queued: it follows the job in the PPT Jobs list, downloads the PPT when the
  // job is ready while the panel is open (with a button to download it again), cancels the job, or closes and leaves
  // the job running in the background.
  const pptProgress = {jobId: '', designName: '', timer: 0, downloaded: false, job: null, cancelling: false, openedAt: 0};
  const PPT_PROGRESS_STAGES = [[96, 'Writing the PowerPoint'], [90, 'Rendering the charts'], [24, 'Building the chart models'], [12, 'Preparing the data'], [1, 'Reading the campaigns'], [0, 'Waiting in the queue']];
  const pptProgressOpen = () => !$('ds-ppt-progress-overlay').hidden;
  const formatPptDuration = seconds => seconds < 60 ? `${seconds < 10 ? seconds.toFixed(1) : Math.round(seconds)}s` : `${Math.floor(seconds / 60)}m ${Math.round(seconds % 60)}s`;
  const downloadPptJob = (job, automatic) => {
    if (!job?.download_url) return;
    const link = document.createElement('a');
    link.href = job.download_url; link.download = ''; link.hidden = true;
    document.body.append(link); link.click(); link.remove();
    status(`${automatic ? 'Downloading' : 'Downloading again'} the PowerPoint of PPT Job ${job.id}.`);
  };
  const renderPptProgress = job => {
    const panel = $('ds-ppt-progress-overlay').querySelector('[role=dialog]');
    const state = String(job?.status || 'queued').toLowerCase();
    const progress = Math.max(0, Math.min(100, Number(job?.progress) || 0));
    const running = state === 'queued' || state === 'processing';
    panel.dataset.state = state;
    $('ds-ppt-progress-job').textContent = ` · Job ${pptProgress.jobId}`;
    $('ds-ppt-progress-design').textContent = job?.design_name || pptProgress.designName;
    $('ds-ppt-progress-title').textContent = {ready: 'PPT ready', failed: 'PPT failed', stopped: 'PPT cancelled'}[state] || 'Generating PPT';
    $('ds-ppt-progress-bar').value = progress;
    $('ds-ppt-progress-percent').textContent = `${progress}%`;
    $('ds-ppt-progress-status').textContent = state;
    $('ds-ppt-progress-charts').textContent = job?.charts ? String(job.charts) : '-';
    $('ds-ppt-progress-slides').textContent = job?.slides ? String(job.slides) : '-';
    const duration = Number(job?.duration_seconds);
    // While the job runs, the time since it was queued; once it ends, the time the job took.
    $('ds-ppt-progress-time').textContent = running ? formatPptDuration((performance.now() - pptProgress.openedAt) / 1000)
      : Number.isFinite(duration) && job?.duration_seconds !== null ? formatPptDuration(duration) : '-';
    $('ds-ppt-progress-stage').textContent = state === 'ready' ? 'The PowerPoint is ready.'
      : state === 'failed' ? `The export failed: ${job?.error || 'unknown error'}`
        : state === 'stopped' ? 'The export was cancelled.'
          : state === 'queued' ? 'Waiting in the queue' : (PPT_PROGRESS_STAGES.find(([from]) => progress >= from) || [0, 'Generating'])[1];
    $('ds-ppt-progress-message').textContent = running
      ? 'Closing this panel does not stop the export: it keeps running in the background and stays in the PPT Jobs table and Background Tasks.'
      : state === 'ready' ? (pptProgress.downloaded ? 'The PowerPoint was downloaded. It also stays in the PPT Jobs table.' : 'The PowerPoint stays in the PPT Jobs table.')
        : 'The job stays in the PPT Jobs table, where it can be launched again.';
    $('ds-ppt-progress-cancel').hidden = !running;
    $('ds-ppt-progress-cancel').disabled = pptProgress.cancelling;
    $('ds-ppt-progress-download').hidden = !(state === 'ready' && job?.download_url);
    $('ds-ppt-progress-download').textContent = pptProgress.downloaded ? 'Download Again' : 'Download PPT';
    $('ds-ppt-progress-close').textContent = running ? 'Run in Background' : 'Close';
    $('ds-ppt-progress-close-x').setAttribute('aria-label', running ? 'Close and keep the PPT generating in the background' : 'Close');
  };
  const updatePptProgress = jobs => {
    if (!pptProgress.jobId || !pptProgressOpen()) return;
    const job = jobs.find(item => String(item.id) === pptProgress.jobId);
    if (!job) return;
    pptProgress.job = job;
    const state = String(job.status || '').toLowerCase();
    if (state === 'ready' && job.download_url && !pptProgress.downloaded) {
      // The PPT is downloaded once, when it is ready while the panel is still open.
      pptProgress.downloaded = true;
      downloadPptJob(job, true);
    }
    renderPptProgress(job);
    if (SETTLED_JOB_STATES.has(state)) { window.clearInterval(pptProgress.timer); pptProgress.timer = 0; }
  };
  function openPptProgress(jobId, designName) {
    window.clearInterval(pptProgress.timer);
    Object.assign(pptProgress, {jobId: String(jobId), designName: String(designName || ''), downloaded: false, job: null, cancelling: false, openedAt: performance.now()});
    renderPptProgress({id: jobId, status: 'queued', progress: 0});
    overlay('ds-ppt-progress-overlay', true);
    // The panel reads its job every 1.5 seconds while it is open (the page reads the jobs every 2 seconds anyway).
    pptProgress.timer = window.setInterval(() => { if (!document.hidden) void refreshDesignPptJobs(); }, 1500);
  }
  const closePptProgress = () => {
    if (!pptProgressOpen()) return;
    window.clearInterval(pptProgress.timer); pptProgress.timer = 0;
    const job = pptProgress.job;
    if (job && !SETTLED_JOB_STATES.has(String(job.status || '').toLowerCase())) status(`PPT Job ${pptProgress.jobId} keeps running in the background.`);
    overlay('ds-ppt-progress-overlay', false);
  };
  bind('ds-ppt-progress-close', closePptProgress);
  bind('ds-ppt-progress-close-x', closePptProgress);
  bind('ds-ppt-progress-download', () => downloadPptJob(pptProgress.job, false));
  bind('ds-ppt-progress-cancel', async () => {
    if (!pptProgress.jobId || pptProgress.cancelling) return;
    pptProgress.cancelling = true; $('ds-ppt-progress-cancel').disabled = true;
    try {
      await api(`/ppt-jobs/${pptProgress.jobId}/stop`, 'POST');
      status(`PPT Job ${pptProgress.jobId} was cancelled.`);
    } catch (error) {
      // A job that has just finished can no longer be stopped: the panel shows its final state.
      status(error.message || String(error));
    } finally {
      pptProgress.cancelling = false;
      await refreshDesignPptJobs({force: true});
      window.dispatchEvent(new Event('drivetest-analyzer:refresh-background-tasks'));
    }
  });
  $('ds-ppt-progress-overlay').querySelector('[role=dialog]').addEventListener('keydown', event => { if (event.key === 'Escape') { event.stopPropagation(); closePptProgress(); } });
  const updateDesignTemplate = async (id, item, nrMode, templateName) => {
    const selectedTemplate = templateName === BLANK_TEMPLATE && item.template === BLANK_TEMPLATE
      ? {name: BLANK_TEMPLATE} : templateRows().find(row => row.name === templateName);
    if (!selectedTemplate || (designNrMode(item) === nrMode && item.template === selectedTemplate.name)) {
      library();
      return;
    }
    if (id === activeId && !await confirmDiscard(['template', 'nr_mode'])) {
      library();
      return;
    }
    const accepted = await window.showConfirmDialog(
      `Changing the NR Mode or Template for “${item.name}” will invalidate every report and chart created inside this Design. Its Scope, dates and filters are kept (a new NR Mode uses its newest campaigns).${item.own_slides && selectedTemplate.name !== item.template ? ' Its own slides are replaced by those of the template.' : ''} Continue?`,
      {title: 'Update PPT definition?', confirmLabel: 'Update Design', cancelLabel: 'Cancel', tone: 'warning'},
    );
    if (!accepted) {
      library();
      return;
    }
    status(`Updating NR Mode and Template for “${item.name}”…`);
    const result = await api(`/${encodeURIComponent(id)}/template`, 'PATCH', {
      nr_mode: nrMode,
      template: selectedTemplate.name,
    });
    designs[id] = structuredClone(result.definition);
    noteDesignUpdate(id, result);
    designStatuses.delete(id);
    if (id === activeId) await openDesign(id, {showFilters: designFiltersOpen});
    else library();
    status(`Updated NR Mode and Template for “${item.name}”. Its Scope, dates and filters were kept.`);
    void refreshDesignStatuses();
  };
  // "Design Datasets & Filters" is a sub-panel of PPT Designs: it is
  // shown in a table row directly below the Design whose filters are open,
  // and parked (hidden) whenever no Design has its filters open. Compact
  // screens show it in the same floating dialog used by the Design viewer.
  const compactLibraryFiltersQuery = window.matchMedia('(max-width:640px), (orientation:landscape) and (max-height:600px)');
  let libraryFloatingFilters = false;
  const syncCompactLibraryFilters = () => {
    if (!compactLibraryFiltersQuery.matches || !activeId || !designFiltersOpen) return;
    if (!$('ds-filter-overlay').hidden || !$('ds-viewer').hidden) return;
    openFloatingFilters({fromLibrary: true});
  };
  const parkFilterPanel = () => { $('ds-filter-parking').append($('ds-filter-home')); };
  // Phones: each Design is a card, as the reports of Reporting are: its name (which opens it) and state, its NR Mode and
  // PPT Template, who changed it and when, View PPT and Generate PPT, and the rest in its menu (⋯): Edit Design, Edit
  // details (its name, NR Mode and PPT Template), Duplicate, Export and Delete. The buttons and controls are those its row
  // of the table makes, so they do the same and stay up to date the same way.
  function designCard({id, item, locked, update, nameEditor, technologySelect, templateSelect, statusBadge, actions, openViewer}) {
    const card = node('li', undefined, 'ds-design-card');
    card.dataset.designId = id;
    if (id === activeId) card.classList.add('is-active');
    const head = node('div', undefined, 'ds-design-card-head');
    const name = node('button', item.name, 'ds-design-card-name');
    name.type = 'button';
    name.title = `View PPT: ${item.name}`;
    name.onclick = safe(() => openViewer());
    head.append(name, statusBadge);
    const mode = designNrMode(item);
    const labels = node('div', undefined, 'ds-design-card-labels');
    labels.append(
      node('span', mode === NSA_AND_SA ? 'NSA & SA' : mode, `ds-design-card-mode is-${mode === NSA_AND_SA ? 'both' : String(mode).toLowerCase()}`),
      node('span', item.template || '—', 'ds-design-card-template'),
    );
    const changes = [update?.at ? `Updated ${update.at}${update.by ? ` by ${window.personName(update.by)}` : ''}` : '', item.created_by ? `Created by ${window.personName(item.created_by)}` : ''];
    const meta = node('p', changes.filter(Boolean).join(' · ') || '—', 'ds-design-card-meta');
    const details = node('div', undefined, 'ds-design-card-details');
    details.hidden = true;
    const field = (label, control) => { const host = node('label', label); host.append(control); return host; };
    details.append(field('PPT Name', nameEditor), field('NR Mode', technologySelect), field('PPT Template', templateSelect));
    const buttons = node('div', undefined, 'ds-design-card-actions');
    const take = (selector, className, label) => {
      const button = actions.querySelector(selector);
      if (!button) return null;
      button.className = className;
      button.textContent = label;
      return button;
    };
    const view = take('.ds-design-view', 'ds-design-card-primary', 'View PPT');
    const ppt = take('.ds-design-ppt', 'ds-design-card-secondary', 'Generate PPT');
    buttons.append(...[view, ppt].filter(Boolean));
    const more = node('details', undefined, 'ds-design-card-more');
    const summary = node('summary', '⋯');
    summary.title = 'More actions';
    summary.setAttribute('aria-label', `More actions for ${item.name}`);
    const menu = node('div', undefined, 'ds-design-card-menu');
    const edit = take('.ds-design-edit', 'ds-design-card-menu-item', 'Edit Design');
    let editDetails = null;
    if (config.can_manage && !locked) {
      editDetails = node('button', 'Edit details', 'ds-design-card-menu-item');
      editDetails.type = 'button';
      editDetails.onclick = () => { details.hidden = !details.hidden; editDetails.textContent = details.hidden ? 'Edit details' : 'Hide details'; };
    }
    const duplicate = take('.ds-design-duplicate', 'ds-design-card-menu-item', 'Duplicate');
    const exported = take('.ds-design-export', 'ds-design-card-menu-item', 'Export Design');
    const remove = take('.danger-button', 'ds-design-card-menu-item is-danger', 'Delete');
    menu.append(...[edit, editDetails, duplicate, exported, remove].filter(Boolean));
    menu.addEventListener('click', event => { if (event.target.closest('button')) more.open = false; });
    more.append(summary, menu);
    if (menu.children.length) buttons.append(more);
    card.append(head, labels, meta, details, buttons);
    return card;
  }
  // (The menu of a card closes when the screen is touched elsewhere.)
  document.addEventListener('pointerdown', event => {
    document.querySelectorAll('.ds-design-card-more[open]').forEach(more => { if (!more.contains(event.target)) more.open = false; });
  });
  const designCardsQuery = window.matchMedia('(max-width: 640px)');
  designCardsQuery.addEventListener?.('change', () => library());
  function library() {
    rememberLibrary();
    parkFilterPanel();
    $('ds-create').disabled = !$('ds-new-template').options.length;
    // A PPT Template open as a Design (PPT Templates → Edit) is never listed.
    const listed = Object.entries(designs).filter(([, item]) => !item.template_preview);
    $('ds-count').textContent = `Total Designs: ${listed.length}`;
    const body = $('ds-designs-body'); body.replaceChildren();
    // Phones: the Designs as cards (designCard), larger screens: the table.
    const asCards = window.matchMedia('(max-width: 640px)').matches;
    const cardList = $('ds-design-cards');
    cardList.replaceChildren();
    cardList.hidden = !asCards;
    body.closest('.ds-designs-table-wrap').classList.toggle('is-shown-as-cards', asCards);
    // In the order its editors dragged them to; the others after them by NR Mode (NSA before SA), then Design name,
    // with the same rule as the Report Templates table: an NSA/SA marker in the name is ignored and names compare
    // case-insensitively by character code.
    const sortName = value => {
      const text = String(value || '').trim();
      return (text.replace(/^\s*n?sa\s*[-–—:]\s*|\s*[-–—:]?\s*\(?\bn?sa\)?\s*$/i, '').trim() || text).toLowerCase();
    };
    const compareText = (left, right) => (left < right ? -1 : left > right ? 1 : 0);
    const place = id => { const index = designOrder.indexOf(id); return index < 0 ? Infinity : index; };
    const rows = listed.sort(([leftId, left], [rightId, right]) => (
      (place(leftId) - place(rightId))
      || compareText(designNrMode(left), designNrMode(right))
      || compareText(sortName(left.name), sortName(right.name))
      || compareText(String(left.name).toLowerCase(), String(right.name).toLowerCase())
    ));
    if (!rows.length) {
      const row = node('tr'), cell = node('td', 'No Designs have been created yet.', 'form-note'); cell.colSpan = 8; row.append(cell); body.append(row);
      if (asCards) cardList.append(node('li', 'No Designs have been created yet.', 'form-note'));
      return;
    }
    for (const [id, item] of rows) {
      const row = node('tr'); if (id === activeId) row.classList.add('ds-design-active');
      row.dataset.designId = id;
      const nameCell = node('td'); nameCell.dataset.label = 'PPT Name';
      // Editors order the library by the tab on the left of each name (dragged, or the up and down arrow keys).
      if (config.can_manage) {
        const handle = node('button', '⠿', 'ds-design-drag-handle'); handle.type = 'button';
        handle.title = 'Drag to order the PPT Designs (or press the up and down arrow keys)';
        handle.setAttribute('aria-label', `Move Design ${item.name}`);
        nameCell.classList.add('ds-design-name-cell'); nameCell.append(handle);
      }
      const nameEditor = node('div', undefined, 'ds-design-name-editor');
      const nameInput = document.createElement('input'); nameInput.type = 'text'; nameInput.value = item.name; nameInput.title = item.name; nameInput.maxLength = 120; nameInput.setAttribute('aria-label', `PPT name: ${item.name}`);
      const nameSave = node('button', '✓', 'ds-design-name-save'); nameSave.type = 'button'; nameSave.title = 'Save PPT name'; nameSave.setAttribute('aria-label', 'Save PPT name'); nameSave.hidden = true;
      const updateNameSave = () => { nameSave.hidden = nameInput.value.trim() === item.name; };
      nameInput.addEventListener('input', updateNameSave);
      nameInput.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); nameSave.click(); } });
      nameSave.onclick = safe(async () => {
        const name = nameInput.value.trim();
        if (!name || name === item.name) { nameInput.value = item.name; updateNameSave(); return; }
        const result = await api(`/${id}/name`, 'PATCH', {name});
        designs[id].name = result.name;
        noteDesignUpdate(id, result);
        if (id === activeId && definition) {
          definition.name = result.name; $('ds-name').value = result.name;
          setActiveDesignHeading(result.name);
          updateSavedDefinition({name: result.name});
          if (!$('ds-viewer').hidden) renderSlide();
        }
        library(); status(`Renamed Design to “${result.name}”.`);
      });
      nameEditor.append(nameInput, nameSave); nameCell.append(nameEditor);
      // Its name, NR Mode and template change only for who changes the Design (its creator and super-admins; admins too
      // when a user-editor created it).
      const locked = item.can_change === false;
      if (locked) { nameInput.disabled = true; nameInput.title = item.change_refusal || item.name; }
      // The NR Mode of the CDRs the Design reads; its template serves any NR Mode.
      const technologyCell = node('td'); technologyCell.dataset.label = 'NR Mode';
      const technologySelect = document.createElement('select'); technologySelect.className = 'ds-design-definition-select ds-design-nr-mode-select';
      technologySelect.setAttribute('aria-label', `NR Mode for ${item.name}`);
      for (const mode of DESIGN_NR_MODES) technologySelect.append(option(mode, nrModeLabel(mode)));
      technologySelect.value = designNrMode(item);
      const templateCell = node('td'); templateCell.dataset.label = 'PPT Template';
      const templateSelect = document.createElement('select'); templateSelect.className = 'ds-design-definition-select ds-design-template-select';
      templateSelect.setAttribute('aria-label', `Template for ${item.name}`);
      const choices = templateRows();
      const blankDesign = item.template === BLANK_TEMPLATE;
      templateSelect.replaceChildren(...(blankDesign ? [option(BLANK_TEMPLATE, BLANK_TEMPLATE)] : []), ...choices.map(row => option(row.name, row.name)));
      templateSelect.value = blankDesign ? BLANK_TEMPLATE : (choices.find(row => row.name === item.template) || choices[0])?.name || '';
      templateSelect.disabled = !choices.length || locked;
      technologySelect.disabled = locked;
      if (locked) technologySelect.title = templateSelect.title = item.change_refusal || '';
      technologySelect.addEventListener('change', () => {
        void safe(() => updateDesignTemplate(id, item, technologySelect.value, templateSelect.value || item.template))();
      });
      templateSelect.addEventListener('change', () => {
        void safe(() => updateDesignTemplate(id, item, technologySelect.value, templateSelect.value))();
      });
      technologyCell.append(technologySelect); templateCell.append(templateSelect);
      row.append(nameCell, technologyCell, templateCell);
      // Who created the Design, who last changed it and when.
      const authorCell = (label, name) => {
        const cell = node('td', window.personName(name) || '—', 'ds-design-author'); cell.dataset.label = label;
        return cell;
      };
      const update = designUpdates.get(id);
      const updatedCell = node('td', update?.at || '—', 'ds-design-updated'); updatedCell.dataset.label = 'Last Updated';
      row.append(authorCell('Created by', item.created_by), authorCell('Last Updated by', update?.by), updatedCell);
      const statusCell = node('td'); statusCell.dataset.label = 'Status';
      const designStatus = designStatuses.get(id) || {state: 'checking', label: 'Checking Cache'};
      const statusBadge = node('span', designStatus.label, `ds-design-status ds-design-status-${designStatus.state}`);
      statusBadge.dataset.designStatusId = id;
      statusBadge.title = designStatus.detail || designStatus.label;
      statusCell.append(statusBadge); row.append(statusCell);
      const actions = node('div', undefined, 'ds-library-actions');
      const action = (label, glyph, handler, tone = '') => {
        const button = node('button', glyph, `icon-action ds-library-action ${tone}`); button.type = 'button'; button.title = label; button.setAttribute('aria-label', label); button.onclick = safe(handler); actions.append(button); return button;
      };
      const primaryActionLabel = (button, firstLine, secondLine) => {
        const label = node('span', undefined, 'ds-library-action-label');
        label.append(node('span', firstLine), node('span', secondLine)); button.replaceChildren(label);
      };
      // View PPT opens the viewer of the Design; Edit Design opens it in the Designer once the Design is prepared.
      const openViewer = async ({edit = false} = {}) => {
        const editing = () => { if (edit) document.dispatchEvent(new CustomEvent('ds:edit-design', {detail: {id}})); };
        if (id !== activeId) {
          if (!await confirmDiscard()) return;
          editing();
          const loading = openDesign(id, {showFilters: false});
          overlay('ds-viewer', true);
          await loading;
        } else {
          designFiltersOpen = false;
          rememberFiltersOpen(false);
          $('ds-filter-panel').hidden = true;
          document.dispatchEvent(new CustomEvent('page-panel-navigation:update'));
          library();
          await openActiveDesignViewer();
          editing();
        }
      };
      const view = action('View PPT', 'View PPT', () => openViewer(), 'ds-design-view');
      view.classList.remove('icon-action');
      primaryActionLabel(view, 'View', 'PPT');
      view.dataset.designViewId = id;
      view.disabled = false;
      if (config.can_manage) {
        const edit = action('Edit Design', '', () => openViewer({edit: true}), 'ds-design-edit');
        edit.title = 'Edit Design: open it in the Designer, to edit its slides and charts';
        // The Designer changes the slides of the Design or of its template: nothing to open when the user changes neither.
        if (locked && (item.own_slides || !templateChangeable(item.template))) { edit.disabled = true; edit.title = LOCKED_DESIGN_TITLE; }
      }
      const ppt = action('Generate PPT', '', () => queueDesignPptExport(id, item, {chooseScope: true}), 'ds-design-ppt');
      ppt.dataset.designPptId = id;
      // Same rule as the periodic status sync: pre-caching never blocks exports.
      ppt.disabled = !designCanExport(id);
      // user-viewer generates PPTs and explores filters but cannot change stored Designs.
      if (config.can_manage) action('Duplicate Design', '⧉', async () => { if (await confirmDiscard()) await duplicateDesign(id); }, 'ds-design-duplicate');
      action('Export Design', '', () => exportDesign(id, item), 'ds-design-export');
      if (config.can_manage) {
        const remove = action('Delete Design', '×', async () => { await deleteDesign(id); }, 'danger-button');
        // Only who changes it deletes it.
        if (locked) {
          remove.disabled = true;
          remove.title = item.change_refusal || '';
        }
      }
      const cell = node('td'); cell.dataset.label = 'Actions'; cell.append(actions); row.append(cell);
      if (asCards) cardList.append(designCard({id, item, locked, update, nameEditor, technologySelect, templateSelect, statusBadge, actions, openViewer}));
      else body.append(row);
    }
    if (config.can_manage) window.bindRowOrdering?.(body, {
      key: 'designId', handle: '.ds-design-drag-handle', title: 'Design Order Not Saved',
      save: async ids => { designOrder = (await api('/order', 'POST', {ids})).order; rememberLibrary(); },
    });
    syncCompactLibraryFilters();
  }
  const renderDesignStatuses = () => {
    document.querySelectorAll('[data-design-status-id]').forEach(badge => {
      const value = designStatuses.get(badge.dataset.designStatusId) || {state: 'checking', label: 'Checking Cache'};
      badge.className = `ds-design-status ds-design-status-${value.state}`;
      badge.textContent = value.label;
      badge.title = value.detail || value.label;
    });
    syncDesignViewActions();
    syncDesignPptActions();
  };
  const jobAction = (label, className, handler, glyph = '') => {
    const button = node('button', glyph, className); button.type = 'button';
    button.title = label; button.setAttribute('aria-label', label); button.onclick = safe(handler); return button;
  };
  const closeDesignPptFilters = () => {
    $('ds-ppt-filter-dialog-content').replaceChildren();
    overlay('ds-ppt-filter-overlay', false);
  };
  const showDesignPptFilters = (designName, content) => {
    $('ds-ppt-filter-dialog-title').textContent = `Filters: ${designName}`;
    $('ds-ppt-filter-dialog-content').replaceChildren(content.cloneNode(true));
    overlay('ds-ppt-filter-overlay', true);
  };
  const hideDesignPptFilterTooltip = () => { $('ds-ppt-filter-tooltip').hidden = true; };
  const showDesignPptFilterTooltip = (trigger, content) => {
    const tooltip = $('ds-ppt-filter-tooltip');
    tooltip.replaceChildren(content.cloneNode(true));
    tooltip.hidden = false;
    requestAnimationFrame(() => {
      const triggerBounds = trigger.getBoundingClientRect();
      const tooltipBounds = tooltip.getBoundingClientRect();
      const margin = 12;
      const below = triggerBounds.bottom + 8;
      const top = below + tooltipBounds.height <= window.innerHeight - margin
        ? below : Math.max(margin, triggerBounds.top - tooltipBounds.height - 8);
      tooltip.style.left = `${Math.max(margin, Math.min(triggerBounds.left, window.innerWidth - tooltipBounds.width - margin))}px`;
      tooltip.style.top = `${top}px`;
    });
  };
  bind('ds-ppt-filter-dialog-close', closeDesignPptFilters);
  const designPptFilterContent = job => {
    const content = node('div', undefined, 'ds-ppt-job-filter-content');
    const filterGroups = new Map();
    const otherFilters = [];
    const filterLines = Array.isArray(job?.filters) ? job.filters : [];
    filterLines.forEach((line) => {
      const value = String(line || '').trim();
      const match = /^(?:CDR\s+)?(Data|Voice|Speech)\s*:\s*(.*)$/i.exec(value);
      if (!match) { if (value) otherFilters.push(value); return; }
      const kind = `${match[1][0].toUpperCase()}${match[1].slice(1).toLowerCase()}`;
      const names = match[2].split(/\s*,\s*/).map(name => name.trim()).filter(Boolean);
      filterGroups.set(kind, [...(filterGroups.get(kind) || []), ...names]);
    });
    for (const kind of ['Data', 'Voice', 'Speech']) {
      const names = filterGroups.get(kind);
      if (!names?.length) continue;
      const group = node('span', undefined, 'ds-ppt-job-filter-group');
      group.append(node('strong', `${kind}:`, 'ds-ppt-job-filter-kind'));
      names.forEach(name => group.append(node('span', name, 'ds-ppt-job-filter-value')));
      content.append(group);
    }
    otherFilters.forEach((line) => {
      const detail = node('span', undefined, 'ds-ppt-job-filter-detail');
      const separator = line.indexOf(':');
      if (separator > 0) {
        detail.append(node('strong', line.slice(0, separator + 1), 'ds-ppt-job-filter-kind'), document.createTextNode(line.slice(separator + 1)));
      } else detail.textContent = line;
      content.append(detail);
    });
    if (!content.childElementCount) content.textContent = 'No filters applied';
    return content;
  };
  const showDesignPptJobFilterTooltip = (trigger, job) => showDesignPptFilterTooltip(trigger, designPptFilterContent(job));
  const showDesignPptJobFilters = job => {
    hideDesignPptFilterTooltip();
    showDesignPptFilters(String(job?.design_name || 'Design'), designPptFilterContent(job));
  };
  const setDesignPptChartBadges = job => {
    for (const [id, value] of [
      ['ds-ppt-charts-design', job?.design_name],
      ['ds-ppt-charts-date', job?.date ? String(job.date).replace('\n', ' · ') : ''],
      ['ds-ppt-charts-scope', job?.scope],
    ]) {
      const badge = $(id);
      badge.textContent = value || '';
      badge.hidden = !value;
    }
    const filtersBadge = $('ds-ppt-charts-filters');
    filtersBadge.hidden = !job;
    const viewDesign = $('ds-ppt-charts-view-design');
    viewDesign.hidden = !job?.charts_api_url;
    viewDesign.dataset.jobId = job?.id || '';
    filtersBadge.dataset.jobId = job?.id || '';
    filtersBadge.setAttribute('aria-label', job ? `View filters used for ${job.design_name}` : 'View filters');
  };
  const selectedDesignPptChartJob = () => designPptJobs.find(job => String(job.id) === $('ds-ppt-charts-filters').dataset.jobId);
  // View as Design opens the Design of the job shown in the Charts Panel.
  $('ds-ppt-charts-view-design').addEventListener('click', safe(() => {
    const job = designPptJobs.find(item => String(item.id) === $('ds-ppt-charts-view-design').dataset.jobId);
    if (job) return openDesignPptViewer(job);
  }));
  $('ds-ppt-charts-filters').addEventListener('pointerenter', () => {
    const job = selectedDesignPptChartJob();
    if (job) showDesignPptJobFilterTooltip($('ds-ppt-charts-filters'), job);
  });
  $('ds-ppt-charts-filters').addEventListener('pointerleave', hideDesignPptFilterTooltip);
  $('ds-ppt-charts-filters').addEventListener('focus', () => {
    const job = selectedDesignPptChartJob();
    if (job) showDesignPptJobFilterTooltip($('ds-ppt-charts-filters'), job);
  });
  $('ds-ppt-charts-filters').addEventListener('blur', hideDesignPptFilterTooltip);
  $('ds-ppt-charts-filters').addEventListener('click', event => {
    event.preventDefault();
    event.stopPropagation();
    const job = selectedDesignPptChartJob();
    if (job) showDesignPptJobFilters(job);
  });
  const showDesignPptChart = async index => {
    if (!designPptCharts.length) return;
    const chartIndex = Math.max(0, Math.min(Number(index) || 0, designPptCharts.length - 1));
    const chart = designPptCharts[chartIndex];
    if (!chart.payload_url) throw new Error('This earlier PPT Job does not contain an interactive Canvas model. Relaunch it to add interactive chart previews.');
    const response = await fetch(chart.payload_url, {cache: 'no-store', credentials: 'same-origin'});
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || 'Unable to load the PPT chart model.');
    await openExpandedChart(chart, payload, 'ppt');
  };
  const renderDesignPptCharts = (payload, job) => {
    $('ds-ppt-charts-panel').hidden = false;
    designPptCharts = Array.isArray(payload.charts) ? payload.charts : [];
    designPptChartsJobId = String(job?.id || '');
    $('ds-ppt-charts-count').textContent = `${designPptCharts.length} chart${designPptCharts.length === 1 ? '' : 's'}`;
    $('ds-ppt-charts-empty').hidden = designPptCharts.length > 0;
    $('ds-ppt-charts-copy').textContent = designPptCharts.length
      ? `Cached charts generated for Design "${job.design_name}". Click any chart to enlarge it.`
      : 'This PowerPoint job does not contain any PPT charts.';
    setDesignPptChartBadges(job);
    const thumbnailJobId = designPptChartsJobId;
    const cachedImage = chart => {
      const image = node('img');
      image.src = chart.image_url;
      image.alt = chart.title || 'PPT chart';
      image.loading = 'lazy';
      return image;
    };
    const cards = designPptCharts.map((chart, index) => {
      const card = node('article', undefined, 'report-chart-card');
      card.tabIndex = 0;
      const head = node('div', undefined, 'report-chart-card-head');
      const heading = node('div');
      heading.append(node('h3', chart.title || 'PPT chart'));
      heading.append(node('p', [chart.slide ? `Slide ${chart.slide}` : '', chart.source || '', chart.chart_type || ''].filter(Boolean).join(' · ')));
      head.append(heading);
      const preview = node('div', undefined, 'ds-ppt-chart-thumbnail');
      if (chart.payload_url && globalThis.renderCanvasChart) {
        const canvas = node('canvas');
        canvas.setAttribute('role', 'img');
        canvas.setAttribute('aria-label', chart.title || 'PPT chart');
        preview.append(canvas);
        // Each chart is read and drawn once it comes near the screen (the panel is at the end of the page and a PPT has
        // many charts): opening the page reads none of them.
        whenNearScreen(preview, () => fetch(chart.payload_url, {cache: 'no-store', credentials: 'same-origin'})
          .then(async response => {
            const model = await response.json();
            if (!response.ok) throw new Error(model.detail || 'Unable to load chart model.');
            if (designPptChartsJobId !== thumbnailJobId || !canvas.isConnected) return;
            globalThis.renderCanvasChart(canvas, model);
          })
          .catch(() => {
            if (designPptChartsJobId === thumbnailJobId && preview.isConnected) preview.replaceChildren(cachedImage(chart));
          }));
      } else preview.append(cachedImage(chart));
      card.append(head, preview);
      card.addEventListener('click', safe(() => showDesignPptChart(index)));
      card.addEventListener('keydown', safe(async event => {
        if (!['Enter', ' '].includes(event.key)) return;
        event.preventDefault();
        await showDesignPptChart(index);
      }));
      return card;
    });
    $('ds-ppt-charts-body').replaceChildren(...cards);
  };
  // Runs draw() once the element comes near the screen (at once without IntersectionObserver).
  const whenNearScreen = (element, draw) => {
    if (!('IntersectionObserver' in window)) { draw(); return; }
    const observer = new IntersectionObserver(entries => {
      if (!entries.some(entry => entry.isIntersecting)) return;
      observer.disconnect();
      draw();
    }, {rootMargin: '600px 0px'});
    observer.observe(element);
  };
  const loadDesignPptCharts = async (jobId, scrollIntoView = false) => {
    const job = designPptJobs.find(item => String(item.id) === String(jobId));
    if (!job?.charts_api_url) return;
    $('ds-ppt-charts-panel').hidden = false;
    const request = ++designPptChartsRequest;
    designPptChartsJobId = String(job.id);
    $('ds-ppt-chart-job').value = String(job.id);
    $('ds-ppt-jobs-body').querySelectorAll('tr[data-job-id]').forEach(row => row.classList.toggle('is-selected', row.dataset.jobId === String(job.id)));
    renderDesignPptJobPickerLabel($('ds-ppt-chart-job-picker-label'), job);
    $('ds-ppt-charts-copy').textContent = `Loading cached charts for Design "${job.design_name}"…`;
    $('ds-ppt-charts-empty').hidden = true;
    try {
      const payload = await api(`/ppt-jobs/${job.id}/charts.json`);
      if (request !== designPptChartsRequest) return;
      renderDesignPptCharts(payload, job);
      if (scrollIntoView) {
        const panel = document.querySelector('.ds-ppt-charts-panel');
        panel.open = true;
        panel.scrollIntoView({behavior: 'smooth', block: 'start'});
      }
    } catch (error) {
      if (request !== designPptChartsRequest) return;
      designPptCharts = [];
      designPptChartsJobId = '';
      $('ds-ppt-charts-body').replaceChildren();
      $('ds-ppt-charts-count').textContent = '0 charts';
      $('ds-ppt-charts-empty').hidden = false;
      $('ds-ppt-charts-copy').textContent = error instanceof Error ? error.message : 'PPT charts could not be loaded.';
    }
  };
  const viewerDefinition = () => pptDesignViewer?.definition || definition;
  const syncPptDesignViewerControls = () => {
    const snapshot = Boolean(pptDesignViewer);
    // The comments are saved in the Design, and Edit PPT Template changes its template: only for who changes them.
    const locked = !designChangeable(activeId), reason = designs[activeId]?.change_refusal || '';
    const templateLocked = Boolean(definition?.template) && !templateChangeable(definition.template);
    for (const id of ['ds-floating-filters', 'ds-viewer-refresh', 'ds-viewer-export-ppt']) {
      const control = $(id);
      if (control) control.disabled = snapshot;
    }
    if ($('ds-edit')) {
      $('ds-edit').disabled = snapshot || templateLocked;
      $('ds-edit').title = templateLocked ? templateRows().find(row => row.name === definition.template)?.change_refusal || '' : 'Edit PPT Template';
    }
    $('ds-comment-input').disabled = snapshot || locked;
    $('ds-comment-input').title = locked ? reason : '';
    $('ds-comment-add').disabled = snapshot || locked;
    $('ds-comment-generate').disabled = snapshot || locked;
    $('ds-comment-generate-all').disabled = snapshot || locked;
    for (const control of ['ds-comment-menu-toggle', 'ds-comment-kiro-brief']) $(control).disabled = snapshot;
    $('ds-comment-kiro-import').disabled = snapshot || locked;
    const tools = document.querySelector('.ds-comment-tools');
    if (tools) tools.title = locked ? reason : '';
    if (snapshot) closeCommentMenu();
  };
  async function openDesignPptViewer(job) {
    const payload = await api(`/ppt-jobs/${job.id}/charts.json`);
    if (!payload.viewer_available || !Array.isArray(payload.slides) || !payload.definition) {
      throw new Error('This PowerPoint job does not contain the saved PPT viewer snapshot. Relaunch it to create one.');
    }
    pptDesignViewer = {
      job, definition: canonicalDesignDefinition(payload.definition), cover: payload.cover || null,
    };
    designPptCharts = Array.isArray(payload.charts) ? payload.charts : [];
    designPptChartsJobId = String(job.id);
    chartPayloads.clear(); renderedChartPayloads.clear();
    prepared = {token: `ppt-job-${job.id}`, slides: payload.slides};
    slideIndex = 0;
    stopPresentation();
    syncPptDesignViewerControls();
    overlay('ds-viewer', true);
    renderSlide();
  }
  const designPptChartFilterControls = [...document.querySelectorAll('[data-design-ppt-chart-filter]')];
  const designPptChartFilterState = {nr_mode: '', design: '', template: '', scope: '', region: '', city: ''};
  const normalizeDesignPptChartFilter = value => String(value || '').trim().toLocaleLowerCase();
  const designPptChartMetadata = job => ({
    nr_mode: normalizeDesignPptChartFilter(job.nr_mode),
    design: normalizeDesignPptChartFilter(job.design_name),
    template: normalizeDesignPptChartFilter(job.template),
    scope: normalizeDesignPptChartFilter(job.scope),
    region: normalizeDesignPptChartFilter(job.cover?.regions),
    city: normalizeDesignPptChartFilter(job.cover?.cities),
  });
  const matchesDesignPptChartFilters = (job, ignoredField = '') => Object.entries(designPptChartFilterState)
    .every(([field, selected]) => !selected || field === ignoredField || designPptChartMetadata(job)[field] === selected);
  const refreshDesignPptChartFilterChoices = jobs => {
    const labelFor = (field, job) => ({
      nr_mode: String(job.nr_mode || '').toUpperCase(), design: job.design_name,
      template: job.template, scope: job.scope, region: job.cover?.regions, city: job.cover?.cities,
    }[field] || '');
    for (const [field, selected] of Object.entries(designPptChartFilterState)) {
      if (!selected) continue;
      const stillAvailable = jobs.some(job => designPptChartMetadata(job)[field] === selected);
      if (!stillAvailable) designPptChartFilterState[field] = '';
    }
    for (const control of designPptChartFilterControls) {
      const field = control.dataset.designPptChartFilter;
      const values = new Map();
      const matchingJobs = jobs.filter(job => matchesDesignPptChartFilters(job, field));
      matchingJobs.forEach(job => {
        const value = designPptChartMetadata(job)[field];
        if (value && !values.has(value)) values.set(value, labelFor(field, job));
      });
      const selected = designPptChartFilterState[field];
      if (selected && !values.has(selected)) {
        const previousLabel = [...control.options].find(item => item.value === selected)?.textContent || selected;
        values.set(selected, previousLabel);
      }
      control.replaceChildren(option('', 'All'), ...[...values.entries()]
        .sort((left, right) => left[1].localeCompare(right[1]))
        .map(([value, label]) => option(value, label)));
      control.value = designPptChartFilterState[field];
    }
  };
  const designPptJobTimestampLabel = job => String(job?.date || '').replace('\n', ' · ');
  const designPptJobLabelParts = job => [
    ['timestamp', designPptJobTimestampLabel(job)],
    ['nr-mode', String(job.nr_mode || '').toUpperCase()],
    ['design', job.design_name],
    ['scope', job.scope],
    ['region', job.cover?.regions],
    ['city', job.cover?.cities],
  ].filter(([, label]) => label);
  const renderDesignPptJobPickerLabel = (container, job, emptyLabel = 'No generated PPTs') => {
    container.replaceChildren();
    if (!job) { container.textContent = emptyLabel; return; }
    designPptJobLabelParts(job).forEach(([name, label], index) => {
      if (index) container.append(node('span', '•', 'ds-ppt-chart-job-separator'));
      const item = node(name === 'design' ? 'strong' : 'span', label, `ds-ppt-chart-job-${name}`);
      if (name === 'region' || name === 'city') item.title = label;
      container.append(item);
    });
  };
  const rebuildDesignPptJobPicker = (available, emptyLabel) => {
    const selected = available.find(job => String(job.id) === $('ds-ppt-chart-job').value);
    renderDesignPptJobPickerLabel($('ds-ppt-chart-job-picker-label'), selected, emptyLabel);
    $('ds-ppt-chart-job-picker-options').replaceChildren(...available.map(job => {
      const choice = node('button', undefined, 'chart-set-picker-option ds-ppt-chart-job-option');
      choice.type = 'button';
      choice.dataset.designPptJobId = String(job.id);
      choice.setAttribute('role', 'option');
      choice.setAttribute('aria-selected', String(job === selected));
      renderDesignPptJobPickerLabel(choice, job);
      return choice;
    }));
  };
  const syncDesignPptChartJobs = (jobs, preferredJobId = '') => {
    designPptJobs = jobs;
    const select = $('ds-ppt-chart-job');
    const previous = String(preferredJobId || select.value);
    const generated = jobs.filter(job => job.charts_api_url).sort((left, right) =>
      String(right.timestamp || '').localeCompare(String(left.timestamp || '')) || Number(right.id) - Number(left.id));
    refreshDesignPptChartFilterChoices(generated);
    const available = generated.filter(matchesDesignPptChartFilters);
    select.replaceChildren(...(available.length
      ? available.map(job => option(String(job.id), designPptJobLabelParts(job).map(([, label]) => label).join(' • ')))
      : [option('', generated.length ? 'No matching PPTs' : 'No generated PPTs')]));
    select.disabled = available.length === 0;
    select.value = available.some(job => String(job.id) === previous) ? previous : String(available[0]?.id || '');
    const emptyLabel = generated.length ? 'No matching PPTs' : 'No generated PPTs';
    rebuildDesignPptJobPicker(available, emptyLabel);
    if (!available.length) {
      ++designPptChartsRequest;
      designPptCharts = [];
      designPptChartsJobId = '';
      $('ds-ppt-charts-body').replaceChildren();
      $('ds-ppt-charts-count').textContent = '0 charts';
      $('ds-ppt-charts-empty').hidden = false;
      $('ds-ppt-charts-copy').textContent = 'Select a completed PPT Designer job to inspect its cached charts. Click any chart to enlarge it.';
      setDesignPptChartBadges(null);
      $('ds-ppt-charts-panel').hidden = true;
      return;
    }
    if (designPptChartsJobId !== select.value) void loadDesignPptCharts(select.value);
  };
  $('ds-ppt-chart-job').addEventListener('change', safe(event => {
    rebuildDesignPptJobPicker(
      designPptJobs.filter(job => job.charts_api_url && matchesDesignPptChartFilters(job)),
      'No matching PPTs',
    );
    return loadDesignPptCharts(event.target.value);
  }));
  $('ds-ppt-chart-job-picker-options').addEventListener('click', event => {
    const choice = event.target.closest('[data-design-ppt-job-id]');
    if (!choice) return;
    $('ds-ppt-chart-job').value = choice.dataset.designPptJobId || '';
    $('ds-ppt-chart-job-picker').open = false;
    $('ds-ppt-chart-job').dispatchEvent(new Event('change'));
  });
  document.addEventListener('pointerdown', event => {
    if ($('ds-ppt-chart-job-picker').open && !$('ds-ppt-chart-job-picker').contains(event.target)) $('ds-ppt-chart-job-picker').open = false;
  });
  designPptChartFilterControls.forEach(control => control.addEventListener('change', () => {
    designPptChartFilterState[control.dataset.designPptChartFilter] = normalizeDesignPptChartFilter(control.value);
    syncDesignPptChartJobs(designPptJobs);
  }));
  const renderDesignPptJobs = (jobs, preferredJobId = '') => {
    const body = $('ds-ppt-jobs-body'); body.replaceChildren();
    $('ds-ppt-jobs-count').textContent = `Total Jobs: ${jobs.length}`;
    $('ds-ppt-jobs-empty').hidden = jobs.length > 0;
    for (const job of jobs) {
      const row = node('tr');
      // Selecting a job in the table shows its charts in the Charts Panel below.
      if (job.charts_api_url) {
        row.classList.add('ds-ppt-job-selectable');
        row.dataset.jobId = String(job.id);
        row.classList.toggle('is-selected', String(job.id) === designPptChartsJobId);
        row.addEventListener('click', event => {
          if (event.target.closest('button, a, input, select, label, .ds-ppt-job-filters')) return;
          body.querySelectorAll('tr.is-selected').forEach(item => item.classList.remove('is-selected'));
          row.classList.add('is-selected');
          void loadDesignPptCharts(job.id);
        });
      }
      for (const value of [job.id, window.personName(job.generated_by), job.date]) row.append(node('td', String(value)));
      // NR Mode uses the same colour code as the Datasets and Designs selectors.
      const nrMode = String(job.nr_mode || job.technology || job.type || '-');
      const nrModeCell = node('td');
      if (['nsa', 'sa', 'nsa+sa'].includes(nrMode.toLowerCase())) {
        const mode = normalizeDesignNrMode(nrMode);
        nrModeCell.append(node('span', nrModeLabel(mode), `ds-nr-mode-badge ds-nr-mode-badge-${nrModeClass(mode)}`));
      }
      else nrModeCell.textContent = nrMode;
      row.append(nrModeCell);
      for (const value of [job.design_name, job.scope]) row.append(node('td', String(value)));
      const filterLines = Array.isArray(job.filters) ? job.filters : [];
      const filterTooltip = filterLines.length ? filterLines.join('\n') : 'No filters applied';
      const filtersCell = node('td');
      const filtersIcon = node('button', '', 'ds-ppt-job-filters');
      filtersIcon.type = 'button';
      filtersIcon.setAttribute('aria-label', `View filters used for ${job.design_name}`);
      filtersIcon.setAttribute('aria-describedby', 'ds-ppt-filter-tooltip');
      filtersIcon.setAttribute('aria-haspopup', 'dialog');
      filtersIcon.addEventListener('pointerenter', () => showDesignPptJobFilterTooltip(filtersIcon, job));
      filtersIcon.addEventListener('pointerleave', hideDesignPptFilterTooltip);
      filtersIcon.addEventListener('focus', () => showDesignPptJobFilterTooltip(filtersIcon, job));
      filtersIcon.addEventListener('blur', hideDesignPptFilterTooltip);
      filtersIcon.addEventListener('click', () => showDesignPptJobFilters(job));
      filtersCell.dataset.filterValue = filterTooltip; filtersCell.append(filtersIcon); row.append(filtersCell);
      for (const value of [job.slides || '-', job.charts || '-']) row.append(node('td', String(value)));
      const statusCell = node('td');
      const badge = node('span', String(job.status || '').replaceAll('_', ' '), `queue-status-pill queue-status-${String(job.status || '').replaceAll('_', '-')}`);
      if (job.error) badge.title = job.error;
      statusCell.append(badge); row.append(statusCell);
      const progressCell = node('td');
      const progress = document.createElement('progress'); progress.max = 100; progress.value = Number(job.progress) || 0;
      const duration = Number(job.duration_seconds);
      const durationLabel = Number.isFinite(duration) ? ` · ${duration < 60 ? `${duration < 10 ? duration.toFixed(1) : Math.round(duration)}s` : `${Math.floor(duration / 60)}m ${Math.round(duration % 60)}s`}` : '';
      progressCell.append(progress, node('span', ` ${Number(job.progress) || 0}%${durationLabel}`)); row.append(progressCell);
      const actionsCell = node('td'); const actions = node('div', undefined, 'report-job-actions');
      if (job.download_url) { const link = node('a', undefined, 'report-job-download-button report-job-report-download-button report-job-download-labeled'); link.append(node('span', 'Download PPT', 'report-job-download-label')); link.href = job.download_url; link.download = ''; link.title = link.ariaLabel = 'Download PPT'; actions.append(link); }
      if (job.charts_api_url) actions.append(jobAction('View PPT snapshot', 'report-job-design-button', () => openDesignPptViewer(job), ''));
      if (job.charts_download_url) { const link = node('a', '', 'report-job-download-button report-job-charts-download-button'); link.href = job.charts_download_url; link.download = ''; link.title = link.ariaLabel = 'Download PPT charts as ZIP'; actions.append(link); }
      if (job.charts_api_url) actions.append(jobAction('Open PPT charts', 'report-job-charts-button', () => loadDesignPptCharts(job.id, true), '📈'));
      if (job.retry_url) {
        const retry = jobAction(job.status === 'ready' ? 'Relaunch Job' : 'Retry export', 'report-job-retry-button', async () => {
          // Relaunching can take a few seconds on a busy server: give
          // immediate feedback and ignore repeated clicks until it answers.
          if (designPptRetrying.has(String(job.id))) return;
          designPptRetrying.add(String(job.id));
          retry.disabled = true; retry.classList.add('is-busy'); retry.title = 'Relaunching…';
          status(`Relaunching PowerPoint Job ${job.id}…`);
          try {
            await api(`/ppt-jobs/${job.id}/retry`, 'POST');
            status(`PowerPoint Job ${job.id} was queued again.`);
          } finally {
            designPptRetrying.delete(String(job.id));
            retry.disabled = false; retry.classList.remove('is-busy'); retry.title = job.status === 'ready' ? 'Relaunch Job' : 'Retry export';
            await refreshDesignPptJobs({force: true});
          }
        }, '↻');
        retry.disabled = designPptRetrying.has(String(job.id));
        actions.append(retry);
      }
      if (job.stop_url) actions.append(jobAction('Stop export', 'report-job-stop-button', async () => { await api(`/ppt-jobs/${job.id}/stop`, 'POST'); await refreshDesignPptJobs(); }, '■'));
      if (config.can_manage) actions.append(jobAction('Delete export', 'danger-button', async () => {
        if (!await window.showConfirmDialog(`Delete PPT Designer job ${job.id} and all its files?`, {title: 'Delete PPT', confirmLabel: 'Delete'})) return;
        await api(`/ppt-jobs/${job.id}/delete`, 'POST'); await refreshDesignPptJobs();
      }, '×'));
      actionsCell.append(actions); row.append(actionsCell); body.append(row);
    }
    syncDesignPptChartJobs(jobs, preferredJobId);
    designPptColumnFilters?.apply();
    if (!designPptColumnFilters) syncDesignPptJobsHeight();
  };
  function syncDesignPptJobsHeight() {
    const body = $('ds-ppt-jobs-body');
    const wrapper = body.closest('.ds-ppt-jobs-table-wrap');
    if (!wrapper) return;
    const rows = Array.from(body.rows);
    rows.forEach((row) => { row.hidden = !(designPptColumnFilters?.matches(row) ?? true); });
    const visibleRows = rows.filter(row => !row.hidden);
    requestAnimationFrame(() => {
      if (window.matchMedia('(max-width: 760px)').matches || visibleRows.length <= 5) {
        wrapper.style.maxHeight = '';
        return;
      }
      const table = wrapper.querySelector('.ds-ppt-jobs-table');
      const headerHeight = table?.tHead?.getBoundingClientRect().height || 0;
      const rowsHeight = visibleRows.slice(0, 5).reduce(
        (height, row) => height + row.getBoundingClientRect().height, 0,
      );
      wrapper.style.maxHeight = `${Math.ceil(headerHeight + rowsHeight + 2)}px`;
    });
  }
  // The jobs table is rebuilt from each poll. Rebuilding it while a mouse
  // button is held over it swaps the pressed button for a new element, so the
  // browser never fires the click. Unchanged polls are skipped, and renders
  // wait until the pointer is released.
  const designPptRetrying = new Set();
  let designPptJobsSignature = '', designPptJobsPointerDown = false, designPptJobsPendingRender = null;
  const designPptJobsTable = $('ds-ppt-jobs-body').closest('table');
  designPptJobsTable.addEventListener('pointerdown', () => { designPptJobsPointerDown = true; });
  const releaseDesignPptJobsPointer = () => {
    if (!designPptJobsPointerDown) return;
    designPptJobsPointerDown = false;
    // Let the click of the released button run before any deferred render.
    window.setTimeout(() => {
      const pending = designPptJobsPendingRender;
      designPptJobsPendingRender = null;
      if (pending && !designPptJobsPointerDown) pending();
    }, 0);
  };
  document.addEventListener('pointerup', releaseDesignPptJobsPointer, true);
  document.addEventListener('pointercancel', releaseDesignPptJobsPointer, true);
  const refreshDesignPptJobs = async ({force = false} = {}) => {
    if (designPptJobsRefreshing) return;
    designPptJobsRefreshing = true;
    try {
      const previousJobs = new Map(designPptJobs.map(job => [String(job.id), job]));
      const payload = await api('/ppt-jobs');
      const jobs = Array.isArray(payload.jobs) ? payload.jobs : [];
      const signature = JSON.stringify(jobs);
      updatePptProgress(jobs);
      if (!force && designPptJobsLoaded && signature === designPptJobsSignature) return;
      designPptJobsSignature = signature;
      const newlyReady = designPptJobsLoaded ? jobs.filter(job => {
        const previous = previousJobs.get(String(job.id));
        return job.status === 'ready' && job.charts_api_url && (!previous || previous.status !== 'ready');
      }).sort((left, right) =>
        String(right.timestamp || '').localeCompare(String(left.timestamp || '')) || Number(right.id) - Number(left.id)) : [];
      const render = () => renderDesignPptJobs(jobs, newlyReady[0]?.id || '');
      if (designPptJobsPointerDown) designPptJobsPendingRender = render;
      else render();
      designPptJobsLoaded = true;
    } finally {
      designPptJobsRefreshing = false;
    }
  };
  designPptColumnFilters = window.enableExcelColumnFilters?.(
    $('ds-ppt-jobs-body').closest('table'), {onChange: syncDesignPptJobsHeight},
  ) || null;
  // Which generated PPTs the workspace keeps, and what Keep Only The Latest would free now.
  const megabytes = (bytes) => {
    const value = Number(bytes) || 0;
    return value >= 1024 ** 3 ? `${(value / 1024 ** 3).toFixed(1)} GB` : `${Math.max(0, Math.round(value / 1024 ** 2))} MB`;
  };
  const showDesignPptRetention = (data) => {
    const box = $('ds-ppt-retention');
    const select = $('ds-ppt-retention-mode');
    if (!box || !select || !data) return;
    select.replaceChildren(...(data.modes || []).map((item) => {
      const option = document.createElement('option');
      option.value = item.value;
      option.textContent = item.label;
      option.selected = item.value === data.mode;
      return option;
    }));
    select.disabled = !data.can_change;
    select.title = data.can_change ? '' : 'Admins and super-admins choose which PPTs the workspace keeps';
    const removable = Number(data.removable || 0) + Number(data.folders_without_job || 0);
    $('ds-ppt-retention-note').textContent = removable
      ? `${data.removable} older PPT${data.removable === 1 ? '' : 's'}${data.folders_without_job ? ` and ${data.folders_without_job} folder${data.folders_without_job === 1 ? '' : 's'} without a job` : ''} to remove · ${megabytes(data.bytes)}`
      : 'Nothing older to remove';
    const keep = $('ds-ppt-jobs-keep-latest');
    if (keep) keep.disabled = !removable;
    box.hidden = false;
  };
  const refreshDesignPptRetention = async () => {
    try {
      showDesignPptRetention(await api('/ppt-retention'));
    } catch (_error) {
      // Shown again at the next refresh.
    }
  };
  if ($('ds-ppt-retention-mode')) $('ds-ppt-retention-mode').addEventListener('change', async (event) => {
    try {
      showDesignPptRetention(await api('/ppt-retention', 'PUT', {mode: event.target.value}));
      status('Saved: the workspace keeps ' + event.target.selectedOptions[0].textContent.toLowerCase() + '.');
    } catch (error) {
      status(error.message || 'Could not save which PPTs the workspace keeps.', true);
      refreshDesignPptRetention();
    }
  });
  if ($('ds-ppt-jobs-keep-latest')) bind('ds-ppt-jobs-keep-latest', async () => {
    const data = await api('/ppt-retention');
    const accepted = await window.showConfirmDialog(
      `Remove ${data.removable} older PPT${data.removable === 1 ? '' : 's'}${data.folders_without_job ? ` and ${data.folders_without_job} folder${data.folders_without_job === 1 ? '' : 's'} no job names` : ''} (${megabytes(data.bytes)})? ${data.mode === 'latest_per_selection' ? 'The latest PPT of each Design and selection stays' : 'The latest PPT of each Design stays'}, with those being generated. This cannot be undone.`,
      {title: 'Keep Only The Latest', confirmLabel: 'Remove older PPTs', tone: 'danger'},
    );
    if (!accepted) return;
    const removed = await api('/ppt-jobs/keep-latest', 'POST');
    await refreshDesignPptJobs();
    await refreshDesignPptRetention();
    status(`${removed.ppts_removed} older PPTs removed (${removed.megabytes_freed} MB freed).`);
  });
  refreshDesignPptRetention();
  if ($('ds-ppt-jobs-delete-all')) bind('ds-ppt-jobs-delete-all', async () => {
    const accepted = await window.showConfirmDialog(
      'Delete all PPT Designer jobs and every generated PPT and chart folder?',
      {title: 'Delete All PPTs', confirmLabel: 'Delete all', tone: 'danger'},
    );
    if (!accepted) return;
    await api('/ppt-jobs/delete-all', 'POST');
    await refreshDesignPptJobs();
    await refreshDesignPptRetention();
    status('All PPT Designer jobs and files were deleted.');
  });
  const setDesignStatus = (id, state, label) => {
    if (!id) return;
    designStatuses.set(id, {state, label});
    renderDesignStatuses();
  };
  const refreshDesignStatuses = async () => {
    // Not while a Design is being opened or prepared: the states wait, the opening goes first.
    if (designStatusRefreshing || preparing || (openingTimes?.prepared === undefined && performance.now() - (openingTimes?.started ?? -Infinity) < 30000)) return;
    designStatusRefreshing = true;
    try {
      // The open Design is reported so its universes are pre-cached first. (The server reads the Designs it keeps: they
      // are not sent, which every few seconds took it longer than the states themselves.)
      const statusPath = activeId ? `/statuses?active_design_id=${encodeURIComponent(activeId)}` : '/statuses';
      const payload = await api(statusPath);
      for (const [id, value] of Object.entries(payload || {})) {
        const activePrepared = id === activeId && Boolean(prepared?.slides?.length) && !designNeedsRefresh();
        // The open Design's data is prepared; its charts may still be pending.
        if (activePrepared) designStatuses.set(id, ['ready', 'rendering', 'charts-queued'].includes(value?.state) ? value : {state: 'charts-queued', label: 'Data Cached'});
        else if (!designPreparationTokens.has(id)) designStatuses.set(id, value);
      }
      for (const id of [...designStatuses.keys()]) if (!designs[id]) designStatuses.delete(id);
      renderDesignStatuses();
    } catch (_error) { /* A status refresh must not interrupt Design work. */ }
    finally { designStatusRefreshing = false; }
  };
  // A PPT Design created blank (None — blank PPT) has slides of its own from the start: it follows no template.
  const BLANK_TEMPLATE = config.blank_template || 'None — blank PPT';
  function templateOptions(selectedName = '') {
    const select = $('ds-template'), rows = templateRows();
    select.replaceChildren(option(BLANK_TEMPLATE, BLANK_TEMPLATE), ...rows.map(row => option(row.identifier, row.name)));
    if (selectedName === BLANK_TEMPLATE) { select.value = BLANK_TEMPLATE; return {name: BLANK_TEMPLATE}; }
    const selected = rows.find(row => row.name === selectedName) || rows.find(row => row.active) || rows[0];
    select.value = selected?.identifier || '';
    return selected;
  }
  // The name a new PPT Design is offered (the field names the open Design otherwise): one no Design has yet.
  const NEW_DESIGN_NAME = 'My New PPT Design';
  function syncNewDesignNameFromTemplate() {
    if (definition && !designs[activeId]?.template_preview) return;
    $('ds-name').value = nextName(NEW_DESIGN_NAME);
  }
  templateOptions();
  syncNewDesignNameFromTemplate();
  function setTemplate(value) {
    const selected = templateRows().find(row => row.identifier === value);
    if (!selected || !definition) return;
    definition.template = selected.name;
  }
  function setNrMode(nrMode, selectedName = '') {
    $('ds-nr-mode').value = normalizeDesignNrMode(nrMode);
    return templateOptions(selectedName);
  }
  function selectControl(label, values, selected, change, multiple = false, isUnsaved = () => false) {
    const host = node('label', label, 'ds-source-filter'), select = document.createElement('select');
    const updateUnsavedState = () => updateFilterControlState(host, isUnsaved());
    select.multiple = multiple; if (multiple) { select.size = Math.max(2, Math.min(4, values.length)); select.dataset.multiselectAutoClose = '1000'; }
    if (!values.length) { select.disabled = true; select.multiple = false; select.size = 1; select.append(option('', 'No datasets available')); }
    for (const [value, text] of values) { const opt = option(value, text); opt.selected = multiple ? selected.map(String).includes(String(value)) : value === selected; select.append(opt); }
    updateUnsavedState();
    select.addEventListener('change', () => { change(multiple ? [...select.selectedOptions].map(opt => opt.value) : select.value); updateUnsavedState(); filterChanged(); });
    host.append(select); return host;
  }
  function applyDateBounds(bounds) {
    const minimum = /^\d{4}-\d{2}-\d{2}$/.test(String(bounds?.min || '')) ? bounds.min : '';
    const maximum = /^\d{4}-\d{2}-\d{2}$/.test(String(bounds?.max || '')) ? bounds.max : '';
    const previous = dateBounds;
    dateBounds = minimum && maximum && minimum <= maximum ? {min: minimum, max: maximum} : null;
    if (!dateBounds || !definition) return previous !== dateBounds;
    const from = definition.date_from;
    const to = definition.date_to;
    definition.date_from = from === 'Oldest' ? 'Oldest' : !from || from < dateBounds.min || from > dateBounds.max ? dateBounds.min : from;
    definition.date_to = to === 'Newest' ? 'Newest' : !to || to < dateBounds.min || to > dateBounds.max ? dateBounds.max : to;
    return previous?.min !== dateBounds.min || previous?.max !== dateBounds.max || from !== definition.date_from || to !== definition.date_to;
  }
  const parseCalendarDate = value => /^\d{4}-\d{2}-\d{2}$/.test(String(value || '')) ? new Date(`${value}T00:00:00`) : null;
  const calendarDateValue = value => [value.getFullYear(), String(value.getMonth() + 1).padStart(2, '0'), String(value.getDate()).padStart(2, '0')].join('-');
  const calendarMonthValue = value => value.getFullYear() * 12 + value.getMonth();
  const dateInputDisplayValue = (key, value) => {
    if (value === 'Oldest') return dateBounds?.min ? `Oldest (${dateBounds.min})` : 'Oldest';
    if (value === 'Newest') return dateBounds?.max ? `Newest (${dateBounds.max})` : 'Newest';
    return value || '';
  };
  function datePicker(key, label) {
    const wrapper = node('div', undefined, 'ds-date-picker');
    updateFilterControlState(wrapper, dateState(key), true);
    const captionLabel = node('span', label, 'ds-date-picker-label');
    const input = document.createElement('input');
    input.type = 'text'; input.readOnly = true; input.value = dateInputDisplayValue(key, definition[key]); input.placeholder = 'Select date'; input.setAttribute('aria-label', label);
    const automaticLabel = key === 'date_from' ? 'Use oldest' : 'Use newest';
    const automaticValue = key === 'date_from' ? 'Oldest' : 'Newest';
    const automatic = node('button', automaticLabel, 'ds-date-auto-action'); automatic.type = 'button';
    automatic.setAttribute('aria-pressed', String(definition[key] === automaticValue));
    automatic.title = `${automaticLabel} date from the selected datasets`;
    if (eventTimeFilteringDisabled) {
      wrapper.classList.add('is-event-time-filtering-disabled');
      wrapper.title = eventTimeFilteringDisabledReason;
      wrapper.setAttribute('aria-label', `${label}. ${eventTimeFilteringDisabledReason}`);
      input.disabled = true;
      input.setAttribute('aria-disabled', 'true');
      automatic.disabled = true;
      automatic.setAttribute('aria-disabled', 'true');
      automatic.title = eventTimeFilteringDisabledReason;
    }
    const menu = node('div', undefined, 'ds-date-picker-menu'); menu.hidden = true; menu.setAttribute('role', 'dialog'); menu.setAttribute('aria-label', `${label} calendar`);
    const header = node('div', undefined, 'ds-date-picker-header');
    const previous = node('button', '‹', 'ds-date-picker-nav'); previous.type = 'button'; previous.setAttribute('aria-label', 'Previous month');
    const caption = node('strong');
    const next = node('button', '›', 'ds-date-picker-nav'); next.type = 'button'; next.setAttribute('aria-label', 'Next month');
    header.append(previous, caption, next);
    const weekdays = node('div', undefined, 'ds-date-picker-weekdays'); ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'].forEach(day => weekdays.append(node('span', day)));
    const days = node('div', undefined, 'ds-date-picker-days'); menu.append(header, weekdays, days);
    const minimum = parseCalendarDate(dateBounds?.min);
    const maximum = parseCalendarDate(dateBounds?.max);
    let month = parseCalendarDate(definition[key]) || minimum || new Date(); month.setDate(1);
    const render = () => {
      caption.textContent = month.toLocaleDateString(undefined, {month: 'long', year: 'numeric'});
      previous.disabled = Boolean(minimum && calendarMonthValue(month) <= calendarMonthValue(minimum));
      next.disabled = Boolean(maximum && calendarMonthValue(month) >= calendarMonthValue(maximum));
      days.replaceChildren();
      const offset = (month.getDay() + 6) % 7;
      for (let index = 0; index < offset; index += 1) days.append(node('span', '', 'ds-date-picker-blank'));
      const count = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate();
      for (let day = 1; day <= count; day += 1) {
        const value = new Date(month.getFullYear(), month.getMonth(), day);
        const iso = calendarDateValue(value);
        const button = node('button', String(day), 'ds-date-picker-day'); button.type = 'button'; button.disabled = Boolean((minimum && value < minimum) || (maximum && value > maximum));
        button.classList.toggle('is-selected', input.value === iso);
        button.addEventListener('click', () => { input.value = iso; definition[key] = iso; automatic.setAttribute('aria-pressed', 'false'); updateFilterControlState(wrapper, dateState(key), true); menu.hidden = true; filterChanged(); });
        days.append(button);
      }
    };
    previous.addEventListener('click', () => { month.setMonth(month.getMonth() - 1); render(); });
    next.addEventListener('click', () => { month.setMonth(month.getMonth() + 1); render(); });
    input.addEventListener('click', () => { menu.hidden = !menu.hidden; if (!menu.hidden) render(); });
    input.addEventListener('keydown', event => { if (event.key === 'Escape') menu.hidden = true; else if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); menu.hidden = !menu.hidden; if (!menu.hidden) render(); } });
    document.addEventListener('pointerdown', event => { if (!wrapper.contains(event.target)) menu.hidden = true; });
    automatic.addEventListener('click', () => {
      definition[key] = automaticValue;
      input.value = dateInputDisplayValue(key, automaticValue);
      automatic.setAttribute('aria-pressed', 'true');
      updateFilterControlState(wrapper, dateState(key), true);
      filterChanged();
    });
    const control = node('div', undefined, 'ds-date-picker-control'); control.append(input, automatic);
    wrapper.append(captionLabel, control, menu); return wrapper;
  }
  // The CDRs of the current selection and the Campaign, Operator, Vendor, Region, Cluster and City lists, asked to the
  // server at every change of the NR Mode or filters (from the CDR Filter Facets, without preparing the Design),
  // so they follow the selection before it is applied.
  const liveSelectionKey = value => (value ? JSON.stringify(canonicalize({id: activeId, nr: designNrMode(value), filters: value.filters || {}, sa_campaigns: value.sa_campaigns || []})) : '');
  const currentLiveSelection = () => (liveSelection && definition && liveSelection.key === liveSelectionKey(definition) ? liveSelection : null);
  // The live list of a filter (Vendor V3 and Vendor_Only are the Vendor list), or null.
  const liveOptionsFor = field => {
    const options = currentLiveSelection()?.options;
    if (!options) return null;
    const wanted = ({vendoronly: 'vendor', vendorv3: 'vendor', opvendor: 'operatorvendor'})[identity(field)] || identity(field);
    const key = Object.keys(options).find(name => identity(name) === wanted);
    return key ? options[key] : null;
  };
  async function refreshLiveSelection() {
    clearTimeout(liveSelectionTimer);
    if (!definition) return;
    const key = liveSelectionKey(definition);
    if (liveSelection?.key === key || liveSelectionPending === key) return;
    const request = ++liveSelectionRequest;
    liveSelectionController?.abort();
    const requestController = liveSelectionController = new AbortController();
    liveSelectionPending = key;
    renderAutoCdrs({loading: true});
    try {
      const payload = await api('/auto-cdrs', 'POST', canonicalDesignDefinition(definition), requestController.signal);
      if (request !== liveSelectionRequest) return;
      liveSelection = {key, options: payload.options || {}, cdrs: payload.cdrs || {}};
      renderAutoCdrs();
      refreshFacetsAfterMenusClose();
    } catch (error) {
      if (request === liveSelectionRequest && error.name !== 'AbortError') renderAutoCdrs();
    } finally {
      if (request === liveSelectionRequest) liveSelectionPending = '';
    }
  }
  const scheduleLiveSelection = (delay = 150) => {
    clearTimeout(liveSelectionTimer);
    if (definition && liveSelectionKey(definition) !== liveSelection?.key) liveSelectionTimer = setTimeout(() => { void refreshLiveSelection(); }, delay);
  };
  // The CDRs the current selection uses, chosen by the server from its NR Mode and Campaign.
  function renderAutoCdrs({loading = false} = {}) {
    const host = $('ds-auto-cdrs');
    if (!host) return;
    if (!definition) { host.replaceChildren(); return; }
    const cdrs = currentLiveSelection()?.cdrs || (hasUnappliedFilterChanges() ? null : prepared?.cdrs) || null;
    globalThis.renderAutoCdrList?.(host, cdrs, {loading: loading || !cdrs});
    let note = host.querySelector(':scope > .ds-auto-cdrs-pending');
    if (!note) { note = node('p', 'Apply the filters to use these CDRs.', 'form-note ds-auto-cdrs-pending'); host.append(note); }
    note.hidden = !hasUnappliedFilterChanges();
    // The operators out of scope in the NR Mode of the Design (the NR Modes of the Operator Maps), left out of it.
    host.querySelector(':scope > .ds-out-of-scope')?.remove();
    const outOfScope = globalThis.outOfScopePill?.(designNrMode(definition), 'ds-out-of-scope');
    if (outOfScope) host.prepend(outOfScope);
  }
  // The Scope controls and the Date from / Date to filters; the CDRs used below the Scope.
  function sources() {
    const host = $('ds-sources'); host.replaceChildren();
    if (!definition) { renderAutoCdrs(); return; }
    const scopeControl = $('ds-scope');
    scopeControl.value = definition.scope || 'single';
    updateFilterControlState(scopeControl.closest('.ds-scope-control'), scopeState());
    const vendorControl = $('ds-universe-vendor-comparison');
    $('ds-universe-vendor-control').hidden = definition.scope !== 'multivendor';
    vendorControl.value = definition.vendor_comparison || 'operator_vendor';
    updateFilterControlState($('ds-universe-vendor-control'), filterControlState(
      definition.vendor_comparison || 'operator_vendor',
      appliedDefinition().vendor_comparison || 'operator_vendor',
      savedDesignDefinition().vendor_comparison || 'operator_vendor',
      (left, right) => left === right,
    ));
    for (const [key, label] of [['date_from', 'Date from'], ['date_to', 'Date to']]) host.append(datePicker(key, label));
    renderAutoCdrs();
    scheduleLiveSelection(0);
    globalThis.setupCustomMultiSelects?.();
  }
  function facets() {
    const defaultHost = $('ds-default-facets'), additionalHost = $('ds-additional-facets'); defaultHost.replaceChildren(); additionalHost.replaceChildren();
    // No Design is open (it was closed while a request was answered): there are no filters to draw.
    if (!definition) return;
    definition.hidden_filters ||= [];
    const hidden = new Set(definition.hidden_filters.map(identity));
    const fields = new Set([...facetFields.filter(field => !hidden.has(identity(field))), ...Object.keys(definition.filters), ...definition.custom_fields]);
    // The Campaign chooses the CDRs: it comes first.
    for (const field of [...fields].sort((left, right) => Number(isCampaignField(right)) - Number(isCampaignField(left)))) {
      const facet = node('div', undefined, 'ds-facet');
      updateFilterControlState(facet, filterState(field));
      const hasStoredSelection = Object.prototype.hasOwnProperty.call(definition.filters, field);
      // Preserve saved values in the native select while the asynchronous
      // preparation request is still obtaining its facet catalogue.  Besides
      // making the stored Design state visible immediately, this prevents
      // the custom multiselect from presenting a misleading "None Selected".
      const selected = Array.isArray(definition.filters[field])
        ? definition.filters[field].map(value => String(value)) : [];
      const custom = definition.custom_fields.includes(field);
      const bothNrModes = !custom && isCampaignField(field) && designNrMode(definition) === NSA_AND_SA;
      if (bothNrModes) facet.dataset.campaignFacet = 'true';
      const label = bothNrModes ? 'Campaign (NSA)' : ['vendor', 'vendoronly'].includes(identity(field)) ? 'Vendor' : identity(field) === 'operatorvendor' ? 'Operator_Vendor' : identity(field) === 'vendoroperator' ? 'Vendor_Operator' : custom ? field : field === 'technology_primary' ? 'Technology' : field.replaceAll('_',' ').replace(/\b\w/g, letter => letter.toUpperCase());
      const aliases = Object.entries(filterAliases).find(([name]) => identity(name) === identity(field))?.[1] || [];
      if (aliases.length > 1) {
        const aliasTooltip = `Supported columns by priority:\n${aliases.map((alias, index) => `${index + 1}. ${alias}`).join('\n')}`;
        facet.dataset.aliasTooltip = aliasTooltip;
        facet.tabIndex = 0;
        facet.setAttribute('aria-label', `${label} filter. ${aliasTooltip.replaceAll('\n', ' ')}`);
      }
      const head = node('div', undefined, 'ds-facet-head'); head.append(node('span', label));
      const remove = node('button', '×', 'ds-facet-remove'); remove.type = 'button'; remove.title = `Remove ${label} filter`; remove.setAttribute('aria-label', `Remove ${label} filter`);
      remove.onclick = safe(async () => {
        const confirmed = await window.showConfirmDialog(`Remove the ${label} filter?`, {title: 'Remove filter', confirmLabel: 'Remove', tone: 'danger'});
        if (!confirmed) return;
        if (custom) definition.custom_fields = definition.custom_fields.filter(item => item !== field);
        else if (!definition.hidden_filters.some(item => identity(item) === identity(field))) definition.hidden_filters.push(field);
        delete definition.filters[field]; facets(); filterChanged();
      });
      head.append(remove); facet.append(head);
      const values = document.createElement('select'); values.multiple = true; values.size = 1; values.dataset.multiselectAutoClose = '1000'; values.setAttribute('aria-label', `${label} filter`);
      values.dataset.multiselectDynamicAll = 'true';
      // Operator_Vendor and Vendor_Operator hold the same values the other way round: they stay in sync.
      if (identity(field) === 'operatorvendor') values.dataset.operatorVendorPair = 'operator_vendor';
      if (identity(field) === 'vendoroperator') values.dataset.operatorVendorPair = 'vendor_operator';
      if (['vendor', 'vendoronly'].includes(identity(field))) {
        values.dataset.multiselectVendorOnly = 'true';
        values.dataset.multiselectOperatorValues = JSON.stringify(
          Object.entries(facetOptions).filter(([name]) => identity(name) === identity('Operator')).flatMap(([, items]) => items),
        );
      }
      const city = !custom && identity(field) === identity('City');
      const campaign = !custom && isCampaignField(field);
      const available = [...new Set([...(liveOptionsFor(field) || facetOptions[field] || []), ...selected].map(value => String(value)))]
        .filter(value => !(campaign && isCampaignPreset(value)) && !(city && value === MAIN_CITIES));
      const cityChoice = city && (mainCities.length > 0 || selected.includes(MAIN_CITIES));
      if (cityChoice) {
        const entry = mainCitiesOption(hasStoredSelection && selected.includes(MAIN_CITIES));
        entry.title = mainCities.join(', ');
        values.append(entry);
      }
      if (campaign) {
        // Latest campaign, Latest 2, 3 and 4 campaigns, Previous campaign and All available campaigns follow the newest
        // campaigns of the NR Mode; then every campaign.
        available.sort((left, right) => (globalThis.campaignCompare?.(left, right) ?? left.localeCompare(right)));
        const presets = Object.keys(campaignPresetLabels).map(value => {
          const item = option(value, campaignPresetLabels[value]); item.selected = hasStoredSelection && selected.includes(value);
          item.dataset.optionClass = 'ds-campaign-preset';
          item.dataset.campaignPreset = 'true';
          return item;
        });
        values.append(...presets);
        values.dataset.campaignPresets = 'true';
      }
      for (const [index, value] of available.entries()) {
        const item = option(value, campaign ? campaignDisplay(value) : (value || '(Empty)'));
        item.selected = !hasStoredSelection || selected.includes(value);
        if ((campaign || cityChoice) && index === 0) item.dataset.dividerBefore = 'true';
        values.append(item);
      }
      if (!available.length && !campaign) { values.disabled = true; values.append(option('', facetsLoading || facetOptionRequests.has(field) ? 'Loading values…' : 'No matching values')); }
      values.onchange = () => {
        if (campaign) {
          // The current choice (the list may have changed since it was drawn, with its menu still open).
          const stored = Object.prototype.hasOwnProperty.call(definition.filters, field);
          const current = stored && Array.isArray(definition.filters[field]) ? definition.filters[field].map(String) : [];
          if (values.dataset.multiselectDynamicAllSelected === 'true') {
            // Select All: every campaign, without restriction.
            delete values.dataset.multiselectDynamicAllSelected;
            if (stored) { delete definition.filters[field]; updateFilterControlState(facet, filterState(field)); filterChanged(); }
            refreshFacetsAfterMenusClose();
            return;
          }
          // An automatic choice stands alone: choosing one clears the other one and the campaigns, choosing a
          // campaign clears it.
          const chosen = [...values.selectedOptions].map(item => item.value).filter(Boolean);
          const presets = chosen.filter(isCampaignPreset), campaigns = chosen.filter(value => !isCampaignPreset(value));
          const addedPreset = presets.find(value => !current.includes(value));
          let next = addedPreset ? [addedPreset] : campaigns.length && presets.length ? campaigns : chosen;
          if (!addedPreset && campaigns.length && campaigns.length === available.length) next = null;
          // The open menu shows the choice at once.
          const shown = new Set(next === null ? available : next);
          if ([...values.options].some(item => item.selected !== shown.has(item.value))) {
            for (const item of values.options) item.selected = shown.has(item.value);
            values.dispatchEvent(new Event('multiselect:options-updated'));
          }
          if (next === null) { if (!stored) return; delete definition.filters[field]; }
          else definition.filters[field] = next;
          updateFilterControlState(facet, filterState(field));
          filterChanged();
          refreshFacetsAfterMenusClose();
          return;
        }
        if (cityChoice && values.dataset.multiselectDynamicAllSelected !== 'true') {
          // Main Cities stands alone; saved as such it follows the Main Cities of the workspace.
          const stored = Object.prototype.hasOwnProperty.call(definition.filters, field) ? definition.filters[field].map(String) : [];
          const chosen = exclusiveMainCities([...values.selectedOptions].map(item => item.value).filter(Boolean), stored);
          if ([...values.options].some(item => item.selected !== chosen.includes(item.value))) {
            for (const item of values.options) item.selected = chosen.includes(item.value);
            values.dispatchEvent(new Event('multiselect:options-updated'));
          }
          if (chosen.includes(MAIN_CITIES) || stored.includes(MAIN_CITIES)) {
            // Main Cities, or the cities checked instead of it (none: every city).
            const cities = chosen.filter(value => value !== MAIN_CITIES);
            if (chosen.includes(MAIN_CITIES)) definition.filters[field] = [MAIN_CITIES];
            else if (cities.length) definition.filters[field] = cities;
            else delete definition.filters[field];
            updateFilterControlState(facet, filterState(field));
            filterChanged();
            refreshFacetsAfterMenusClose();
            return;
          }
        }
        const next = [...values.selectedOptions].map(item => item.value).filter(value => value && value !== MAIN_CITIES);
        const current = (hasStoredSelection ? selected : available).filter(value => value && value !== MAIN_CITIES);
        // A pattern (VF*, -Three) is not a value: with one chosen the filter is never every value.
        const isPattern = value => Boolean(globalThis.valuePatterns?.isPattern(value));
        const selectable = [...values.options].filter(item => !item.disabled && item.value && item.value !== MAIN_CITIES && !isPattern(item.value));
        if (values.dataset.multiselectDynamicAllSelected === 'true' || (selectable.length > 0 && !next.some(isPattern) && next.length === selectable.length)) {
          delete values.dataset.multiselectDynamicAllSelected;
          if (!hasStoredSelection) return;
          delete definition.filters[field];
          updateFilterControlState(facet, filterState(field));
          filterChanged();
          return;
        }
        if (next.length === current.length && next.every(value => current.includes(value))) return;
        definition.filters[field] = next;
        updateFilterControlState(facet, filterState(field));
        filterChanged();
      };
      facet.append(values);
      (custom ? additionalHost : defaultHost).append(facet);
    }
    if (designNrMode(definition) === NSA_AND_SA) {
      const saFacet = saCampaignFacet(), campaignFacet = defaultHost.querySelector('[data-campaign-facet]');
      if (campaignFacet) campaignFacet.after(saFacet); else defaultHost.prepend(saFacet);
    }
    if (!additionalHost.childElementCount) additionalHost.append(node('p', 'No additional filters have been added.', 'form-note ds-no-additional-filters'));
    const visible = [...fields].map(field => identity(field));
    const restorable = facetFields.filter(field => hidden.has(identity(field)));
    const choices = [...restorable, ...availableFields].filter((field, index, all) => (
      !visible.includes(identity(field))
      && all.findIndex(item => identity(item) === identity(field)) === index
    ));
    const fieldPicker = $('ds-custom-field');
    const previous = fieldPicker.value;
    fieldPicker.replaceChildren(...choices.map(field => option(field, field)));
    fieldPicker.disabled = choices.length === 0;
    $('ds-add-filter').disabled = choices.length === 0;
    if ([...fieldPicker.options].some(item => item.value === previous)) fieldPicker.value = previous;
    fieldPicker.dispatchEvent(new Event('multiselect:options-updated'));
    globalThis.setupCustomMultiSelects?.();
  }
  // With NSA & SA, the Campaign filter of the SA CDRs (sa_campaigns), with its own Latest choices resolved among the
  // SA campaigns; Select All takes every SA campaign.
  function saCampaignFacet() {
    const facet = node('div', undefined, 'ds-facet ds-sa-campaign-facet');
    const saved = savedDesignDefinition().sa_campaigns || [], applied = appliedDefinition().sa_campaigns || [];
    updateFilterControlState(facet, filterControlState(definition.sa_campaigns || [], applied, saved));
    const head = node('div', undefined, 'ds-facet-head'); head.append(node('span', 'Campaign (SA)')); facet.append(head);
    const values = document.createElement('select'); values.multiple = true; values.size = 1; values.dataset.multiselectAutoClose = '1000';
    values.setAttribute('aria-label', 'Campaign (SA) filter');
    values.dataset.multiselectDynamicAll = 'true'; values.dataset.campaignPresets = 'true';
    const selected = (definition.sa_campaigns || []).map(String);
    const available = [...new Set([...(liveOptionsFor(SA_CAMPAIGN_FIELD) || facetOptions[SA_CAMPAIGN_FIELD] || []), ...selected]
      .map(String).filter(value => !isCampaignPreset(value)))]
      .sort((left, right) => (globalThis.campaignCompare?.(left, right) ?? left.localeCompare(right)));
    values.append(...Object.keys(campaignPresetLabels).map(value => {
      const item = option(value, campaignPresetLabels[value]); item.selected = selected.includes(value);
      item.dataset.optionClass = 'ds-campaign-preset'; item.dataset.campaignPreset = 'true';
      return item;
    }));
    for (const [index, value] of available.entries()) {
      const item = option(value, campaignDisplay(value)); item.selected = selected.includes(value);
      if (index === 0) item.dataset.dividerBefore = 'true';
      values.append(item);
    }
    values.onchange = () => {
      const current = (definition.sa_campaigns || []).map(String);
      const chosen = [...values.selectedOptions].map(item => item.value).filter(Boolean);
      const presets = chosen.filter(isCampaignPreset), campaigns = chosen.filter(value => !isCampaignPreset(value));
      const addedPreset = presets.find(value => !current.includes(value));
      let next = addedPreset ? [addedPreset] : campaigns.length ? campaigns : presets;
      if (values.dataset.multiselectDynamicAllSelected === 'true') { delete values.dataset.multiselectDynamicAllSelected; next = [ALL_CAMPAIGNS]; }
      const shown = new Set(next);
      if ([...values.options].some(item => item.selected !== shown.has(item.value))) {
        for (const item of values.options) item.selected = shown.has(item.value);
        values.dispatchEvent(new Event('multiselect:options-updated'));
      }
      if (next.length === current.length && next.every(value => current.includes(value))) return;
      definition.sa_campaigns = next;
      updateFilterControlState(facet, filterControlState(next, applied, saved));
      filterChanged();
      refreshFacetsAfterMenusClose();
    };
    facet.append(values);
    return facet;
  }
  const hasOpenFacetMenu = () => Boolean($('ds-filter-panel').querySelector('.multiselect-menu:not([hidden])'));
  function refreshFacetsAfterMenusClose() {
    clearTimeout(facetsRefreshTimer);
    if (!hasOpenFacetMenu()) { facets(); return; }
    facetsRefreshTimer = setTimeout(refreshFacetsAfterMenusClose, 100);
  }
  const preparedPayloadKey = (id, fingerprint) => `${id}:${fingerprint}`;
  const rememberPrepared = payload => {
    const fingerprint = preparedStateFingerprint(definition), entry = {payload, fingerprint};
    preparedPayloads.set(preparedPayloadKey(activeId, fingerprint), entry);
    try {
      const stored = JSON.parse(sessionStorage.getItem(preparedStorageKey) || 'null');
      const entries = Array.isArray(stored?.entries) ? stored.entries.filter(item => item?.fingerprint !== fingerprint) : [];
      entries.push({fingerprint, token: payload.token});
      sessionStorage.setItem(preparedStorageKey, JSON.stringify({designId: activeId, entries: entries.slice(-8)}));
    } catch (_) { /* Session storage is optional. */ }
  };
  const forgetPreparedToken = token => {
    if (!token) return;
    for (const [key, entry] of preparedPayloads.entries()) {
      if (entry?.payload?.token === token) preparedPayloads.delete(key);
    }
    try {
      const stored = JSON.parse(sessionStorage.getItem(preparedStorageKey) || 'null');
      if (!stored) return;
      const entries = (stored.entries || []).filter(item => item?.token !== token);
      if (stored.token === token) delete stored.token;
      sessionStorage.setItem(preparedStorageKey, JSON.stringify({...stored, entries}));
    } catch (_) { /* Session storage is optional. */ }
  };
  const restoreRememberedPrepared = async id => {
    const fingerprint = preparedStateFingerprint(definition);
    const inMemory = preparedPayloads.get(preparedPayloadKey(id, fingerprint));
    if (inMemory?.fingerprint === fingerprint && inMemory.payload?.token) {
      try {
        const payload = await api(`/prepared/${encodeURIComponent(inMemory.payload.token)}`);
        if (activeId !== id || preparedStateFingerprint(definition) !== fingerprint) return false;
        applyPreparedPayload(payload);
        return true;
      } catch (error) {
        if (error.status !== 410 && !error.message.includes('expired')) return false;
        forgetPreparedToken(inMemory.payload.token);
      }
    }
    let stored;
    try { stored = JSON.parse(sessionStorage.getItem(preparedStorageKey) || 'null'); }
    catch (_) { return false; }
    const cachedEntry = stored?.designId === id
      ? (stored.entries || []).find(item => item?.fingerprint === fingerprint) || (stored.fingerprint === fingerprint ? stored : null)
      : null;
    if (!cachedEntry?.token) return false;
    try {
      const payload = await api(`/prepared/${encodeURIComponent(cachedEntry.token)}`);
      if (activeId !== id || preparedStateFingerprint(definition) !== fingerprint) return false;
      applyPreparedPayload(payload);
      return true;
    } catch (error) {
      if (error.status !== 410 && !error.message.includes('expired')) return false;
      forgetPreparedToken(cachedEntry.token);
      return false;
    }
  };
  const forgetPrepared = () => {
    for (const key of preparedPayloads.keys()) if (key.startsWith(`${activeId}:`)) preparedPayloads.delete(key);
    try { sessionStorage.removeItem(preparedStorageKey); } catch (_) { /* Session storage is optional. */ }
  };
  const setPreparationRows = payload => {
    const rows = $('ds-preparing-rows');
    const formatCounts = counts => Object.entries(counts || {}).map(([kind, count]) => `${kind.toUpperCase()}: ${Number(count).toLocaleString()} rows`).join(' · ');
    const universe = formatCounts(payload?.universe_rows);
    const filtered = formatCounts(payload?.rows);
    rows.replaceChildren();
    for (const [label, counts, className] of [
      ['CDRs used', universe, 'ds-preparing-universe-label'],
      ['Filtered rows', filtered, 'ds-preparing-filtered-label'],
    ]) {
      if (!counts) continue;
      const line = node('span', undefined, 'ds-preparing-row');
      line.append(node('span', `${label}: `, `ds-preparing-row-label ${className}`), document.createTextNode(counts));
      rows.append(line);
    }
    rows.hidden = !rows.textContent;
  };
  const applyPreparedPayload = payload => {
    if (openingTimes?.id === activeId && openingTimes.prepared === undefined) openingTimes.prepared = performance.now() - openingTimes.started;
    prepared = payload; facetOptions = payload.options; facetFields = config.filter_fields || payload.filter_fields || facetFields; availableFields = payload.available_fields || payload.custom_fields || []; applyDateBounds(payload.date_bounds); facetsLoading = false; facetOptionRequests.clear(); setPreparationProgress(100, 'PPT dataset is ready');
    appliedFilterState = preparationStateFingerprint(definition);
    appliedSelectionState = selectionStateFingerprint(definition);
    appliedDesignDefinition = JSON.parse(JSON.stringify(definition));
    updateDirtyState();
    sources();
    if (hasOpenFacetMenu()) refreshFacetsAfterMenusClose(); else facets();
    setDesignStatus(activeId, 'charts-queued', 'Data Cached');
    syncViewerScope();
    setViewEnabled(Boolean(payload.slides?.length));
    setPreparationRows(payload);
    setPreparationState('ready');
    syncPreparationRefresh();
    chartPayloads.clear(); renderedChartPayloads.clear(); rememberPrepared(payload);
    scheduleBackgroundChartPreload(payload.token);
    if (!$('ds-viewer').hidden) renderSlide();
    document.dispatchEvent(new CustomEvent('ds:prepared', {detail: {token: payload.token}}));
  };
  async function restorePrepared(id) {
    if (await restoreRememberedPrepared(id)) return true;
    const fingerprint = preparedStateFingerprint(definition);
    try {
      // Send the active universe as well as the filters because both form
      // part of the shared persistent preview-cache identity.
      const payload = await api(`/prefetched/${encodeURIComponent(id)}`, 'POST', definition);
      if (activeId !== id || preparedStateFingerprint(definition) !== fingerprint) return false;
      // (Recorded before the payload is shown, which records the opening.)
      if (openingTimes?.id === id && openingTimes.lookupStarted !== undefined && openingTimes.lookup === undefined) {
        Object.assign(openingTimes, {lookup: performance.now() - openingTimes.lookupStarted, restored: true});
      }
      applyPreparedPayload(payload);
      return true;
    } catch (error) {
      // A queued warm-up must never delay opening the visible Design.
      // Returning immediately lets its foreground preparation take priority.
      if (error.status === 409) return false;
      return false;
    }
  }
  function filterChanged() {
    updateDirtyState();
    renderAutoCdrs();
    scheduleLiveSelection();
    status(hasUnappliedFilterChanges()
      ? 'Scope, date and filter changes are ready to apply.'
      : 'The PPT Scope, dates and filters are applied.');
  }
  function changed() {
    dismissPreparationStatus(); forgetPrepared();
    updateDirtyState(); prepared = null; appliedFilterState = ''; ++sequence; ++backgroundChartPreloadRequest; controller?.abort(); preparing = null;
    setViewEnabled(false);
    setPreparationState('preparing');
    $('ds-rows').textContent = '';
    if (!$('ds-viewer').hidden) $('ds-charts').replaceChildren(node('div','Updating designs…','ds-empty'));
    const delay = $('ds-filter-overlay').hidden ? 350 : 120;
    clearTimeout(timer); timer = setTimeout(safe(prepare), delay);
  }
  async function prepare() {
    if (!definition) return null;
    const refreshFilterControls = () => { sources(); if (hasOpenFacetMenu()) refreshFacetsAfterMenusClose(); else facets(); };
    const applying = applyingDesignDefinition = structuredClone(definition);
    updateDirtyState(); refreshFilterControls();
    try { return await prepareDefinition(); }
    finally {
      if (applyingDesignDefinition === applying) {
        applyingDesignDefinition = null;
        updateDirtyState();
        if (hasUnappliedFilterChanges()) refreshFilterControls();
      }
    }
  }
  async function prepareDefinition() {
    const requestedFilterState = preparationStateFingerprint(definition);
    // Universe changes need fresh filtered rows; Scope also changes how the
    // resulting charts group those rows by Operator or Vendor.
    const needsDataPreparation = selectionStateFingerprint(definition) !== appliedSelectionState;
    if (preparing) {
      if (preparingFilterState === requestedFilterState) return preparing;
      clearTimeout(timer); ++sequence; controller?.abort();
      try { await preparing; } catch (error) { if (error.name !== 'AbortError') throw error; }
      return prepare();
    }
    // Start the visible state before checking the shared cache.  Persistent
    // cache validation can take noticeable time after a server restart, and
    // the user must see that the Design is working during that lookup.
    setViewEnabled(false);
    setPreparationState('preparing', needsDataPreparation ? 'data' : 'rendering');
    // This also checks the workspace-shared persistent manifest, so a user
    // selecting a universe already prepared by somebody else does not launch
    // a duplicate data-preparation request. The lookup itself can read a
    // manifest and validate its CDR revisions, so expose it immediately in
    // the global task card instead of leaving only the yellow viewer notice.
    const cacheLookupToken = backgroundPreparationToken = `cache-lookup-${++cacheLookupSequence}`;
    setPreparationProgress(null, 'Checking persistent PPT cache');
    emitPreparationStatus('processing', 'Checking persistent PPT cache', cacheLookupToken);
    const lookupDesignId = activeId;
    const lookupStarted = performance.now();
    if (openingTimes?.id === lookupDesignId && openingTimes.lookupStarted === undefined) openingTimes.lookupStarted = lookupStarted;
    const restoredNow = await restorePrepared(activeId);
    if (openingTimes?.id === lookupDesignId && openingTimes.lookup === undefined) {
      Object.assign(openingTimes, {lookup: performance.now() - lookupStarted, restored: restoredNow});
    }
    if (restoredNow) {
      if (backgroundPreparationToken === cacheLookupToken) dismissPreparationStatus();
      status('Restored the previously prepared filters.');
      return prepared;
    }
    // The Design was closed, or another one opened, during the cache lookup: it is not prepared.
    if (!definition || activeId !== lookupDesignId) {
      if (backgroundPreparationToken === cacheLookupToken) dismissPreparationStatus();
      throw new DOMException('The Design is no longer open.', 'AbortError');
    }
    if (backgroundPreparationToken === cacheLookupToken) dismissPreparationStatus();
    let preparationToken = '';
    let requestSequence = 0;
    const designIdAtStart = activeId;
    const pending = (async () => {
    clearTimeout(timer); const current = requestSequence = ++sequence; controller?.abort(); controller = new AbortController();
    dismissPreparationStatus(); preparationToken = backgroundPreparationToken = `prepare-${current}`; preparingFilterState = preparationStateFingerprint(definition);
    designPreparationTokens.set(designIdAtStart, current);
    emitPreparationStatus(
      'queued',
      needsDataPreparation
        ? 'Submitting the PPT dataset preparation request'
        : 'Submitting the request to render PPT charts for the current scope',
      preparationToken,
    );
    setDesignStatus(designIdAtStart, needsDataPreparation ? 'loading-data' : 'rendering', needsDataPreparation ? 'Loading data' : 'Rendering');
    // Apply and Save stay available while the Design is prepared: a new preparation replaces this one.
    preparationRunning = true; updateFilterActionState();
    facetsLoading = true;
    if (!hasOpenFacetMenu()) facets();
    setViewEnabled(false);
    setPreparationState('preparing', needsDataPreparation ? 'data' : 'rendering');
    $('ds-rows').textContent = '';
    try {
      const params = new URLSearchParams();
      if (activeId) params.set('design_id', activeId);
      if (!needsDataPreparation) params.set('rendering_only', '1');
      params.set('preparation_id', preparationToken);
      // The server prepares in the background and answers immediately, so a
      // long preparation never outlives a reverse-proxy response timeout.
      params.set('background', '1');
      await api(`/prepare?${params}`, 'POST', definition, controller.signal);
      monitorPreparationProgress(preparationToken);
      const payload = await awaitBackgroundPreparation(preparationToken, controller.signal);
      if (current !== sequence) return;
      applyPreparedPayload(payload);
      window.dispatchEvent(new Event('drivetest-analyzer:refresh-background-tasks'));
    } catch (error) {
      if (current === sequence && error.name !== 'AbortError' && error.message.includes('interrupted')) {
        setDesignStatus(designIdAtStart, 'data-needed', 'Data needed'); facetsLoading = false; facets();
        setViewEnabled(false); setPreparationState('hidden'); status('PPT preparation was interrupted.'); return;
      }
      if (current === sequence && error.name !== 'AbortError') { setDesignStatus(designIdAtStart, 'error', 'Error'); facetsLoading = false; facets(); setViewEnabled(false); setPreparationState('hidden'); $('ds-rows').textContent = error.message; if (!$('ds-viewer').hidden) $('ds-charts').replaceChildren(node('div',error.message,'ds-empty')); } throw error;
    }
    })();
    preparing = pending;
    try { return await pending; }
    finally {
      if (backgroundPreparationToken === preparationToken) dismissPreparationStatus();
      if (preparing === pending) { preparing = null; preparingFilterState = ''; }
      if (designPreparationTokens.get(designIdAtStart) === requestSequence) designPreparationTokens.delete(designIdAtStart);
      preparationRunning = false; updateFilterActionState();
      syncDesignPptActions();
      void refreshDesignStatuses();
    }
  }
  // The filters of a Design open in its viewer (PPT Filters), never in the table of the Designs.
  async function openDesign(id, {showFilters = false} = {}) {
    clearTimeout(facetsRefreshTimer);
    dismissPreparationStatus();
    clearTimeout(timer); ++sequence; ++backgroundChartPreloadRequest; controller?.abort(); preparing = null;
    stopPresentation();
    // (The timings of the requests sent before are dropped, so the polling never fills the browser's buffer of them.)
    performance.clearResourceTimings?.();
    openingTimes = {id, started: performance.now()};
    $('ds-viewer').classList.toggle('ds-template-preview', Boolean(designs[id]?.template_preview));
    activeId = id; designFiltersOpen = showFilters; rememberFiltersOpen(showFilters); $('ds-viewer-export-ppt').dataset.designPptId = id; definition = runtimeDesignDefinition(designs[id], id); savedDefinition = definitionFingerprint(savedRuntimeDesignDefinition(designs[id])); dirty = false; prepared = null; appliedFilterState = ''; appliedSelectionState = ''; appliedDesignDefinition = null; applyingDesignDefinition = null; facetOptions = {}; availableFields = []; facetOptionRequests.clear(); slideIndex = 0; setViewEnabled(false); rememberOpen(id);
    document.dispatchEvent(new CustomEvent('ds:design-opened', {detail: {id}}));
    resetViewerForDesign();
    syncPptDesignViewerControls();
    // A PPT Template open as a Design leaves the name of a new PPT Design in the field.
    if (designs[id]?.template_preview) syncNewDesignNameFromTemplate(); else $('ds-name').value = definition.name;
    setNrMode(designNrMode(definition), definition.template);
    $('ds-filter-panel').hidden = !designFiltersOpen; document.dispatchEvent(new CustomEvent('page-panel-navigation:update')); setActiveDesignHeading(definition.name); sources(); facets(); library(); status(''); await prepare();
    updateDirtyState();
    // Date defaults may be derived while the prepared payload is restored. Rebuild
    // the controls so their state agrees with the Apply and Save buttons.
    sources(); facets();
  }
  // Scope, vendor comparison, dates and filters are applied and saved together; the CDRs follow the NR Mode and Campaign.
  const filterDefinitionFields = ['filters', 'custom_fields', 'hidden_filters', 'scope', 'vendor_comparison', 'date_from', 'date_to'];
  const copyDefinitionFields = (target, source, fields) => {
    for (const field of fields) target[field] = structuredClone(source[field]);
    return target;
  };
  const discardPart = () => {
    if (!definition) return;
    copyDefinitionFields(definition, savedDesignDefinition(), filterDefinitionFields);
    updateDirtyState(); sources(); facets();
  };
  async function preparePart() {
    try { return await prepare(); }
    finally {
      updateDirtyState();
      sources(); facets();
    }
  }
  // Save Filters saves the Scope, dates and filters and applies them: afterwards nothing is left unsaved or unapplied.
  async function savePart() {
    if (!activeId || !definition || !hasUnsavedFilterChanges()) return;
    if (!$('ds-filter-overlay').hidden) await closeFilters();
    filterActionBusy = true; updateFilterActionState();
    const designId = activeId;
    try {
      const draft = definition;
      const item = copyDefinitionFields(canonicalDesignDefinition(savedDesignDefinition()), draft, filterDefinitionFields);
      item.name = $('ds-name').value.trim(); const result = await api(`/${designId}`,'PUT',item);
      designs[designId] = structuredClone(result.definition);
      noteDesignUpdate(designId, result);
      library();
      if (designId !== activeId) return;
      savedDefinition = definitionFingerprint(result.definition);
      // The saved values, as the server normalised them, unless they were changed again while saving.
      if (filterStateFingerprint(definition) === filterStateFingerprint(item)) {
        copyDefinitionFields(definition, canonicalDesignDefinition(result.definition), filterDefinitionFields);
      }
      updateDirtyState(); sources(); facets();
    } finally {
      // Only the save itself holds the buttons: filters changed while the saved ones are applied can be saved at once.
      filterActionBusy = false; updateFilterActionState();
    }
    if (designId !== activeId) return;
    if (hasUnappliedFilterChanges()) await preparePart();
    if (definition && designId === activeId) status(`Saved and applied the filters of “${definition.name}”.`);
  }
  const save = () => savePart('filters');
  const confirmDiscard = async (ignoredFields = []) => !hasUnsavedDesignChanges(ignoredFields) || await window.showConfirmDialog('Discard unsaved Design changes?', {title:'Unsaved changes',confirmLabel:'Discard'});
  // The gallery of PPT Templates (the button beside PPT Template): each template with its first slides in small, as it lays
  // them out (the picture of each chart type in its place), and None — blank PPT for a new PPT Design; choosing one chooses
  // it in PPT Template.
  const GALLERY_STRUCTURAL = {title: 'Title Slide', transition: 'Transition Slide', end: 'End Slide'};
  function gallerySlide(slide) {
    const frame = node('span', undefined, `ds-template-gallery-slide is-${slide.kind}`);
    if (slide.kind !== 'content') {
      frame.append(node('span', slide.title || GALLERY_STRUCTURAL[slide.kind] || 'Slide', 'ds-template-gallery-structural'));
      return frame;
    }
    frame.append(node('span', slide.title, 'ds-template-gallery-title'));
    slide.elements.forEach((element, index) => {
      const place = slide.places[Number.isInteger(element.place) ? element.place : index];
      if (!place) return;
      const [left, top, width, height] = place;
      const box = node('span', undefined, `ds-template-gallery-box is-${element.kind}`);
      Object.assign(box.style, {left: `${left}%`, top: `${top}%`, width: `${width}%`, height: `${height}%`});
      box.title = element.title || element.chart_type || element.kind;
      const picture = ['chart', 'kpi'].includes(element.kind) ? window.ChartShelves?.picture(element.kind === 'kpi' ? 'KPI Card' : element.chart_type) : null;
      box.append(picture || node('span', element.kind === 'image' ? 'Image' : 'Text', 'ds-template-gallery-kind'));
      frame.append(box);
    });
    return frame;
  }
  function galleryCard({value, name, detail, active, chosen, slides, more}) {
    const card = node('button', undefined, `ds-template-gallery-card${chosen ? ' is-chosen' : ''}`);
    card.type = 'button';
    card.setAttribute('role', 'option');
    card.setAttribute('aria-selected', String(chosen));
    card.dataset.value = value;
    const head = node('span', undefined, 'ds-template-gallery-card-head');
    head.append(node('strong', name), active ? node('span', 'Default', 'ds-template-gallery-badge') : '', chosen ? node('span', 'Chosen', 'ds-template-gallery-badge is-chosen') : '');
    const strip = node('span', undefined, 'ds-template-gallery-slides');
    strip.append(...slides);
    card.append(head, node('span', detail, 'ds-template-gallery-detail'), strip);
    if (more) card.append(node('span', `+${more} more slide${more === 1 ? '' : 's'}`, 'ds-template-gallery-more'));
    card.addEventListener('click', () => chooseFromGallery(value));
    return card;
  }
  // The gallery chooses the PPT Template of the open Design or, from Create PPT Design, that of the new one.
  let galleryTarget = 'ds-template';
  function chooseFromGallery(value) {
    overlay('ds-template-gallery-overlay', false);
    const select = $(galleryTarget);
    if (select.value === value) return;
    select.value = value;
    select.dispatchEvent(new Event('change', {bubbles: true}));
  }
  async function openTemplateGallery(target = 'ds-template') {
    galleryTarget = typeof target === 'string' ? target : 'ds-template';
    const list = $('ds-template-gallery-list');
    list.replaceChildren(node('p', 'Loading the PPT Templates…', 'form-note'));
    overlay('ds-template-gallery-overlay', true);
    let templates = [];
    try { templates = (await api('/templates-gallery')).templates || []; }
    catch (error) { list.replaceChildren(node('p', error.message, 'form-note')); return; }
    const current = $(galleryTarget).value;
    const cards = templates.map(template => galleryCard({
      value: template.identifier, name: template.name, active: template.active, chosen: current === template.identifier,
      detail: `${template.slides} slide${template.slides === 1 ? '' : 's'} · ${template.charts} chart${template.charts === 1 ? '' : 's'}`,
      slides: template.preview.map(gallerySlide), more: Math.max(0, template.slides - template.preview.length),
    }));
    // A new PPT Design can also start blank, with its cover only.
    if (!definition || galleryTarget === 'ds-new-template') {
      cards.unshift(galleryCard({value: BLANK_TEMPLATE, name: BLANK_TEMPLATE, chosen: current === BLANK_TEMPLATE,
        detail: 'Its cover only: its slides are its own and it follows no template',
        slides: [gallerySlide({kind: 'title', title: 'Cover'}), node('span', '+', 'ds-template-gallery-slide is-new')]}));
    }
    list.replaceChildren(...(cards.length ? cards : [node('p', 'This workspace has no PPT Templates yet.', 'form-note')]));
    (list.querySelector('[aria-selected="true"]') || list.querySelector('button'))?.focus();
  }
  bind('ds-template-gallery', openTemplateGallery);
  bind('ds-template-gallery-close', () => overlay('ds-template-gallery-overlay', false));
  $('ds-template-gallery-overlay').addEventListener('click', event => { if (event.target === event.currentTarget) overlay('ds-template-gallery-overlay', false); });
  $('ds-template-gallery-overlay').addEventListener('keydown', event => {
    if (event.key === 'Escape') { event.stopPropagation(); overlay('ds-template-gallery-overlay', false); }
  });
  // Create PPT Design asks in its own dialog for the name, NR Mode and PPT Template of the new Design (the active PPT
  // Template of the workspace at first, or blank); the fields of the open Design are left as they are.
  const newDesignTemplateOptions = () => {
    const select = $('ds-new-template'), rows = templateRows(), current = select.value;
    select.replaceChildren(option(BLANK_TEMPLATE, BLANK_TEMPLATE), ...rows.map(row => option(row.identifier, row.name)));
    select.value = current && [...select.options].some(item => item.value === current)
      ? current : (rows.find(row => row.active) || rows[0])?.identifier || BLANK_TEMPLATE;
  };
  const closeCreateDesign = () => { if (!$('ds-create-overlay').hidden) overlay('ds-create-overlay', false); };
  bind('ds-create-open', () => {
    newDesignTemplateOptions();
    $('ds-new-name').value = nextName(NEW_DESIGN_NAME);
    $('ds-create').disabled = !$('ds-new-template').options.length;
    overlay('ds-create-overlay', true);
    $('ds-new-name').focus();
    $('ds-new-name').select();
  });
  bind('ds-create-cancel', closeCreateDesign);
  bind('ds-create-close', closeCreateDesign);
  bind('ds-new-template-gallery', () => openTemplateGallery('ds-new-template'));
  $('ds-create-overlay').addEventListener('click', event => { if (event.target === event.currentTarget) closeCreateDesign(); });
  $('ds-create-overlay').addEventListener('keydown', event => {
    if (event.key === 'Escape') { event.stopPropagation(); closeCreateDesign(); }
  });
  $('ds-new-name').addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); $('ds-create').click(); } });
  bind('ds-create', async () => {
    if (!await confirmDiscard(['name', 'template', 'nr_mode'])) return;
    const nrMode = $('ds-new-nr-mode').value;
    const blank = $('ds-new-template').value === BLANK_TEMPLATE;
    const selected = blank ? {name: BLANK_TEMPLATE} : templateRows().find(row => row.identifier === $('ds-new-template').value);
    if (!selected) throw new Error('Choose a template.');
    const name = $('ds-new-name').value.trim() || nextName(NEW_DESIGN_NAME);
    $('ds-new-name').value = name;
    const item = {name,template:selected.name,nr_mode:nrMode,scope:'single',auto_cdrs:true,filters:{Campaign: defaultCampaignFilter('single')},sa_campaigns:normalizeDesignNrMode(nrMode) === NSA_AND_SA ? defaultCampaignFilter('single') : [],custom_fields:[],date_from:'Oldest',date_to:'Newest'};
    status(`Creating “${item.name}”…`); $('ds-create').disabled = true;
    try {
      const id = designId(), result = await api(`/${id}`,'PUT',item); designs[id] = result.definition; noteDesignUpdate(id, result);
      closeCreateDesign();
      if (!blank) { await openDesignFilters(id); return; }
      // Blank, it opens in its Designer, where its slides are added.
      library();
      document.dispatchEvent(new CustomEvent('ds:edit-design', {detail: {id}}));
      const loading = openDesign(id, {showFilters: false});
      overlay('ds-viewer', true);
      await loading;
    }
    finally { $('ds-create').disabled = !$('ds-new-template').options.length; }
  });
  bind('ds-save', save);
  // PPT Templates (the button of the library): the templates of the workspace in a dialog. Edit opens one in the viewer
  // and its Designer as a Design of the user kept apart from the Designs (never listed), whose changes go to the
  // template; it reads the CDRs of the NR Mode and Campaign it was last opened with (NSA and Latest 2 campaigns first).
  async function openTemplateDesign(templateName) {
    if (!templateName || !await confirmDiscard()) return;
    const previous = Object.values(designs).find(item => item.template_preview) || {};
    const campaignKey = campaignFilterKey(previous.filters);
    const item = {
      name: templateName, template: templateName, nr_mode: previous.nr_mode || 'NSA', scope: 'single', auto_cdrs: true,
      filters: {Campaign: campaignKey ? previous.filters[campaignKey] : defaultCampaignFilter('single')},
      sa_campaigns: previous.sa_campaigns || [], custom_fields: [], hidden_filters: [], date_from: 'Oldest', date_to: 'Newest',
    };
    const result = await api('/template-preview', 'PUT', item);
    designs[result.id] = result.definition;
    if ($('ds-templates-overlay') && !$('ds-templates-overlay').hidden) overlay('ds-templates-overlay', false);
    document.dispatchEvent(new CustomEvent('ds:edit-design', {detail: {id: result.id}}));
    const loading = openDesign(result.id, {showFilters: false});
    overlay('ds-viewer', true);
    await loading;
  }
  // The templates as they are now (one saved from the Designer meanwhile included): the list of PPT Templates and the
  // PPT Template a new PPT Design chooses.
  function setTemplates(templates) {
    const chosen = $('ds-template').value === BLANK_TEMPLATE ? BLANK_TEMPLATE
      : templateRows().find(row => row.identifier === $('ds-template').value)?.name || '';
    config.templates = templates;
    templateOptions(definition ? (designs[activeId]?.template || chosen) : chosen);
  }
  async function refreshTemplatesLibrary({redraw = true} = {}) {
    if (!$('ds-templates-body')) return;
    const result = await api('/templates-library');
    setTemplates(result.templates);
    library();
    if (!redraw) return;
    const body = $('ds-templates-body');
    body.innerHTML = result.html;
    window.bindCatalogueTemplateControls?.(body);
  }
  // The actions of PPT Templates (set default, duplicate, delete, new template, import) are sent in place: the dialog
  // stays open and draws itself again, without reloading the page, and a new template opens in its Designer. The PPT
  // Designs are read again too, as those of a deleted template keep its slides as their own.
  let templateActionRunning = false;
  async function submitTemplateForm(form) {
    if (templateActionRunning) { window.hideLoadingOverlay?.(); return; }
    templateActionRunning = true;
    const body = $('ds-templates-body');
    body.setAttribute('aria-busy', 'true');
    let payload;
    try {
      const response = await fetch(form.action, {method: 'POST', body: new FormData(form), credentials: 'same-origin', headers: {Accept: 'application/json'}});
      const json = String(response.headers.get('content-type') || '').includes('application/json');
      payload = json ? await response.json() : {error: response.url.includes('/login') ? 'Your session has expired. Please sign in again.'
        : `The PPT Templates could not be updated (${response.status}). Please reload the page and try again.`};
      if (!response.ok && !payload.error) payload.error = typeof payload.detail === 'string' ? payload.detail : 'The PPT Templates could not be updated.';
      await Promise.all([refreshTemplatesLibrary(), api().then(loaded => { loadDesigns(loaded); library(); })]);
    } finally {
      window.hideLoadingOverlay?.();
      body.removeAttribute('aria-busy');
      templateActionRunning = false;
    }
    if (!$('ds-templates-overlay').hidden && !$('ds-templates-overlay').contains(document.activeElement)) {
      $('ds-templates-overlay').querySelector('[role=dialog]').focus({preventScroll: true});
    }
    if (payload.error) window.showInfoDialog?.(payload.error, {title: 'PPT Templates', tone: 'error'});
    else if (payload.notice) window.showInfoDialog?.(payload.notice, {title: 'PPT Templates Imported'});
    if (payload.edit_template) await openTemplateDesign(payload.edit_template);
  }
  if ($('ds-templates-overlay')) {
    bind('ds-templates-open', async () => { overlay('ds-templates-overlay', true); await refreshTemplatesLibrary(); });
    bind('ds-templates-close', () => overlay('ds-templates-overlay', false));
    $('ds-templates-overlay').addEventListener('click', event => {
      if (event.target === event.currentTarget) { overlay('ds-templates-overlay', false); return; }
      const edit = event.target.closest('[data-edit-template]');
      if (edit) safe(() => openTemplateDesign(edit.dataset.editTemplate))();
    });
    // Forms the page sends after a confirmation (delete, import) come through submitInPlace; the others, here.
    $('ds-templates-body').submitInPlace = form => safe(() => submitTemplateForm(form))();
    $('ds-templates-body').addEventListener('submit', event => {
      if (event.defaultPrevented || !(event.target instanceof HTMLFormElement)) return;
      event.preventDefault();
      void $('ds-templates-body').submitInPlace(event.target);
    });
    // A template renamed in the dialog (saved in place): the Template of a new PPT Design and the PPT Designs that
    // follow it take its new name.
    document.addEventListener('catalogue:template-renamed', () => safe(async () => {
      await Promise.all([refreshTemplatesLibrary({redraw: false}), api().then(loaded => { loadDesigns(loaded); library(); })]);
    })());
    // Templates dragged to another place: the Template of a new PPT Design lists them in that order.
    document.addEventListener('catalogue:templates-ordered', event => {
      const order = event.detail?.order || [];
      const place = row => { const index = order.indexOf(row.name); return index < 0 ? order.length : index; };
      setTemplates([...templateRows()].sort((left, right) => place(left) - place(right)));
    });
  }
  bind('ds-apply-filters', async () => {
    if (!hasUnappliedFilterChanges()) return;
    if (!$('ds-filter-overlay').hidden) await closeFilters();
    await preparePart();
  });
  // The viewer's Scope selector applies a new comparison immediately, after
  // warning that every chart is rendered again.
  function syncViewerScope() {
    const control = $('ds-viewer-scope');
    if (!control) return;
    const viewer = appliedDesignDefinition || definition;
    control.value = viewer?.scope || 'single';
    control.disabled = !definition || Boolean(pptDesignViewer) || filterActionBusy || preparationRunning;
    const vendorControl = $('ds-viewer-vendor-comparison');
    $('ds-viewer-vendor-control').hidden = control.value !== 'multivendor';
    vendorControl.value = viewer?.vendor_comparison || 'vendor_only';
    vendorControl.disabled = control.disabled;
  }
  $('ds-viewer-scope').onchange = safe(async () => {
    const control = $('ds-viewer-scope');
    const next = control.value;
    const current = (appliedDesignDefinition || definition)?.scope || 'single';
    if (!definition || next === current) return;
    const label = next === 'multivendor' ? 'Multivendor Comparison' : 'Operator Comparison';
    const accepted = await window.showConfirmDialog(
      `Change the Scope to ${label}? Every PPT chart will be rendered again with the PPT filters.`,
      {title: 'Change PPT Scope', confirmLabel: 'Change Scope', tone: 'warning'},
    );
    if (!accepted) { control.value = current; return; }
    $('ds-scope').value = next;
    await $('ds-scope').onchange();
    await preparePart();
    syncViewerScope();
  });
  $('ds-viewer-vendor-comparison').onchange = safe(async () => {
    const control = $('ds-viewer-vendor-comparison');
    const current = appliedDesignDefinition || definition;
    if (!definition || current?.scope !== 'multivendor' || control.value === current.vendor_comparison) return;
    const previousComparison = definition.vendor_comparison;
    definition.vendor_comparison = control.value;
    followDefaultCampaign(definition.scope, previousComparison);
    control.disabled = true;
    try { await preparePart(); }
    finally { syncViewerScope(); }
  });
  async function duplicateDesign(sourceId) {
    const id = designId(), item = runtimeDesignDefinition(designs[sourceId]); item.name = nextName(`${item.name.slice(0,110)} (copy)`);
    status(`Duplicating “${designs[sourceId].name}”…`);
    const result = await api(`/${id}`,'PUT',item); designs[id] = result.definition; noteDesignUpdate(id, result); await openDesignFilters(id);
  }
  // A Design just created, duplicated or imported opens in its viewer with its PPT Filters, to choose its CDRs and filters.
  async function openDesignFilters(id) {
    await openDesign(id);
    await openActiveDesignViewer();
    if (!$('ds-viewer').hidden) openFloatingFilters();
  }
  async function exportDesign(id, item) {
    const response = await fetch(`/api/ppt-designer/${encodeURIComponent(id)}/export`, {credentials: 'same-origin'});
    if (!response.ok) throw new Error(await response.text() || 'Unable to export the Design.');
    const blob = await response.blob(), url = URL.createObjectURL(blob), link = node('a');
    link.href = url; link.download = `${item.name.replace(/[^a-z0-9_-]/gi, '_')}_design.zip`; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    status(`Exported “${item.name}”.`);
  }
  async function deleteDesign(id) {
    const item = designs[id]; if (!item || !await window.showConfirmDialog(`Delete “${item.name}”?`,{title:'Delete Design',confirmLabel:'Delete',tone:'danger'})) return;
    if (id === activeId && !await confirmDiscard()) return;
    status(`Deleting “${item.name}”…`);
    await api(`/${id}`,'DELETE'); delete designs[id]; designStatuses.delete(id); if (id === activeId) closeDesign(); else { library(); status(`Deleted “${item.name}”.`); }
  }
  bind('ds-import',() => $('ds-import-file').click());
  $('ds-import-file').onchange = safe(async () => { const file = $('ds-import-file').files[0]; if (!file) return;
    // (Export Design writes a ZIP, which Admin imports: this button takes the JSON of a PPT Design.)
    const head = new Uint8Array(await file.slice(0, 2).arrayBuffer());
    if (head[0] === 0x50 && head[1] === 0x4B) throw new Error('This file is a ZIP package, such as the one Export Design downloads: import it in Admin → Import / Export / Transfer. Import PPT Design takes the JSON of a PPT Design.');
    let payload; try { payload = JSON.parse(await file.text()); } catch (_error) { throw new Error('Unsupported Design file: it is not a JSON document.'); }
    const format = String(payload.format || '').replace(/^dashboard-analytic-/, 'drivetest-analyzer-').replace(/^drivetest-analyzer-dashboard/, 'drivetest-analyzer-design') /* a file of PPT Dashboards */; const legacy = format === 'drivetest-analyzer-design-set' && payload.version === 1; if (!legacy && (format !== 'drivetest-analyzer-design' || payload.version !== 2)) throw new Error('Unsupported Design file.'); if (!await confirmDiscard()) return; payload.definition.name = nextName(payload.definition.name); if (!payload.definition.auto_cdrs) delete payload.definition.datasets; /* CDRs of another workspace: its newest campaigns are used. */ const id = designId(), result = await api(`/${id}`,'PUT',payload.definition); noteDesignUpdate(id, result); designs[id] = result.definition; await openDesignFilters(id); $('ds-import-file').value = ''; });
  function closeDesign() { delete $('ds-viewer-export-ppt').dataset.designPptId; $('ds-viewer-export-ppt').disabled = true; clearTimeout(facetsRefreshTimer); dismissPreparationStatus(); stopPresentation(); rememberOpen(''); rememberFiltersOpen(false); ++sequence; clearTimeout(timer); controller?.abort(); preparing = null; activeId = ''; designFiltersOpen = false; definition = null; savedDefinition = ''; appliedFilterState = ''; appliedSelectionState = ''; appliedDesignDefinition = null; applyingDesignDefinition = null; prepared = null; dirty = false; updateUnsavedFiltersBadge(); setViewEnabled(false); setPreparationState('hidden'); $('ds-filter-panel').hidden = true; document.dispatchEvent(new CustomEvent('page-panel-navigation:update')); setActiveDesignHeading(''); $('ds-name').value = ''; setNrMode('nsa'); syncNewDesignNameFromTemplate(); library(); status('Design closed.'); document.dispatchEvent(new CustomEvent('ds:design-closed')); }
  $('ds-name').oninput = () => { if (definition) { definition.name = $('ds-name').value; updateDirtyState(); } };
  // The NR Mode chooses the CDRs the open Design reads; its template stays (it serves any NR Mode).
  $('ds-nr-mode').onchange = () => {
    if (definition) {
      const previousNrMode = designNrMode(definition);
      definition.nr_mode = $('ds-nr-mode').value;
      // The campaigns of an NR Mode it no longer reads do not apply: the newest ones of the new NR Mode do.
      if (designNrMode(definition) !== previousNrMode) {
        followNrModeCampaigns(previousNrMode, designNrMode(definition));
        sources(); facets();
      }
      changed();
    }
    else syncNewDesignNameFromTemplate();
  };
  $('ds-template').onchange = () => {
    if (definition) { setTemplate($('ds-template').value); changed(); }
    else syncNewDesignNameFromTemplate();
  };
  $('ds-universe-vendor-comparison').onchange = () => {
    if (!definition || definition.scope !== 'multivendor') return;
    const comparison = $('ds-universe-vendor-comparison').value;
    if (comparison === definition.vendor_comparison) return;
    const previousComparison = definition.vendor_comparison;
    definition.vendor_comparison = comparison;
    followDefaultCampaign(definition.scope, previousComparison);
    sources(); facets();
    filterChanged();
  };
  $('ds-scope').onchange = safe(async () => {
    if (!definition) return;
    const selectedScope = $('ds-scope').value;
    if (selectedScope !== definition.scope) {
      const previousScope = definition.scope, previousComparison = definition.vendor_comparison;
      if (selectedScope === 'multivendor') definition.vendor_comparison = 'vendor_only';
      definition.scope = selectedScope;
      followDefaultCampaign(previousScope, previousComparison);
    }
    definition.scope = selectedScope;
    sources(); facets();
    updateFilterControlState($('ds-scope').closest('.ds-scope-control'), scopeState());
    filterChanged();
  });
  bind('ds-add-filter', async () => {
    const field = $('ds-custom-field').value;
    if (!field) return;
    const defaultField = facetFields.find(item => identity(item) === identity(field));
    if (defaultField) definition.hidden_filters = definition.hidden_filters.filter(item => identity(item) !== identity(defaultField));
    else definition.custom_fields.push(field);
    const designIdAtStart = activeId;
    const requestedState = selectionStateFingerprint(definition);
    const requestId = ++facetOptionRequestSequence;
    facetOptionRequests.set(field, requestId);
    facets(); filterChanged();
    try {
      const payload = await api('/filter-options', 'POST', {definition, field});
      if (activeId !== designIdAtStart || selectionStateFingerprint(definition) !== requestedState || facetOptionRequests.get(field) !== requestId) return;
      facetOptions[field] = Array.isArray(payload.values) ? payload.values : [];
    } finally {
      if (facetOptionRequests.get(field) === requestId) {
        facetOptionRequests.delete(field);
        if (activeId === designIdAtStart) facets();
      }
    }
  });
  // Clearing keeps the newest campaigns (the Campaign chooses the CDRs) and removes every other restriction.
  bind('ds-clear-filters', () => { definition.filters = {Campaign: defaultCampaignFilter(definition.scope, definition.vendor_comparison)}; facets(); filterChanged(); });
  // Reload Saved Filters restores the saved Scope, dates and filters.
  bind('ds-last-saved-filters', () => {
    const current = filterStateFingerprint(definition);
    copyDefinitionFields(definition, savedDesignDefinition(), filterDefinitionFields);
    const restored = filterStateFingerprint(definition);
    if (restored === current) return;
    sources(); facets(); filterChanged();
  });
  bind('ds-viewer-refresh', async () => {
    if (!prepared?.token) return;
    const accepted = await window.showConfirmDialog(
      'Reload the current Report Template, rebuild its slides and render every chart in this Design again?',
      {title: 'Refresh Design?', confirmLabel: 'Refresh Design', tone: 'warning'},
    );
    if (!accepted) return;
    let token = prepared.token;
    const refreshButton = $('ds-viewer-refresh');
    refreshButton.disabled = true;
    setViewEnabled(false);
    setPreparationState('preparing', 'rendering');
    status('Rendering every PPT chart again…');
    try {
      forgetPrepared();
      prepared = null;
      appliedFilterState = '';
      ++backgroundChartPreloadRequest;
      chartPayloads.clear();
      renderedChartPayloads.clear();
      await prepare();
      token = prepared?.token || '';
      if (!token) throw new Error('The PPT preview could not be rebuilt. Reopen the Design and try again.');
      await api(`/charts/${encodeURIComponent(token)}/refresh`, 'POST');
      if (prepared?.token !== token) return;
      chartPayloads.clear();
      renderedChartPayloads.clear();
      setPreparationProgress(100, 'PPT charts are ready');
      // While designing, the Designer lays the slides being edited out again on them.
      if ($('ds-viewer').classList.contains('ds-designing')) document.dispatchEvent(new CustomEvent('ds:design-refreshed'));
      else renderSlide();
      status('Every PPT chart was rendered again.');
      void refreshDesignStatuses();
    } finally {
      if (prepared?.token === token) {
        refreshButton.disabled = false;
        setViewEnabled(Boolean(prepared.slides?.length));
        setPreparationState('ready');
      }
    }
  });
  bind('ds-preparing-refresh', async () => {
    if (designNeedsRefresh()) await prepare();
  });
  bind('ds-viewer-export-ppt', async () => {
    const item = designs[activeId];
    if (item) await queueDesignPptExport(activeId, item);
  });
  bind('ds-generate-ppt', async () => {
    const item = designs[activeId];
    if (item) await queueDesignPptExport(activeId, item);
  });
  bind('ds-view', openActiveDesignViewer);
  const chartPayloadUrl = chart => chart.payload_url || `/api/ppt-designer/chart/${prepared.token}/${chart.index}`;
  // Legend entries hidden in the viewer, per Design: a Design-wide state
  // and per-chart states keyed by slide, chart title and occurrence (the keys
  // the PPT export uses too). They last for the browser session.
  const legendVisibilityStates = new Map();
  const legendCharts = new Map();
  const legendVisibilityStorageKey = id => `drivetest-analyzer:ppt-designer:${config.workspace}:legend:${authenticatedSession}:${id}`;
  const legendVisibility = (id = activeId) => {
    if (!legendVisibilityStates.has(id)) {
      let stored = {};
      try { stored = JSON.parse(sessionStorage.getItem(legendVisibilityStorageKey(id)) || '{}') || {}; } catch (_error) { stored = {}; }
      legendVisibilityStates.set(id, {
        design: new Map(Object.entries(stored.design || {})),
        charts: new Map(Object.entries(stored.charts || {}).map(([key, states]) => [key, new Map(Object.entries(states || {}))])),
      });
    }
    return legendVisibilityStates.get(id);
  };
  const legendVisibilityPayload = (id = activeId) => {
    const state = legendVisibility(id);
    return {
      design: Object.fromEntries(state.design),
      charts: Object.fromEntries([...state.charts].filter(([, states]) => states.size).map(([key, states]) => [key, Object.fromEntries(states)])),
    };
  };
  const saveLegendVisibility = (id = activeId) => {
    try { sessionStorage.setItem(legendVisibilityStorageKey(id), JSON.stringify(legendVisibilityPayload(id))); } catch (_error) { /* Session storage is optional. */ }
  };
  const chartLegendKey = chart => {
    for (const slide of prepared?.slides || []) {
      const charts = slide.charts || [];
      const position = charts.findIndex(item => item.index === chart?.index);
      if (position < 0) continue;
      const occurrence = charts.slice(0, position).filter(item => String(item.title || '') === String(chart.title || '')).length;
      return `${slide.number}|${chart.title || ''}|${occurrence}`;
    }
    return '';
  };
  // Hidden and explicitly shown labels of one chart: its own choices first,
  // then the Design-wide ones. The renderer hides every series, row or
  // column with a hidden value at any aggregation level.
  const chartLegendLists = chart => {
    const state = legendVisibility(), states = state.charts.get(chartLegendKey(chart)) || new Map();
    const hidden = [], shown = [];
    states.forEach((value, label) => (value ? hidden : shown).push(label));
    state.design.forEach((value, label) => { if (!states.has(label)) (value ? hidden : shown).push(label); });
    return {hidden, shown};
  };
  // The live viewer applies the session's legend state; PPT models carry theirs.
  const withLegendState = (chart, payload) => {
    if (pptDesignViewer || !payload) return payload;
    const {hidden, shown} = chartLegendLists(chart);
    return {...payload, hidden_legend_items: hidden, shown_legend_items: shown};
  };
  const applyChartLegendLists = (canvas, chart) => {
    const {hidden, shown} = chartLegendLists(chart);
    globalThis.setCanvasChartHiddenLegendItems?.(canvas, hidden, shown);
  };
  const refreshLegendCanvases = () => {
    legendCharts.forEach((chart, canvas) => {
      if (!canvas.isConnected) { legendCharts.delete(canvas); return; }
      applyChartLegendLists(canvas, chart);
    });
  };
  // Hidden labels that remove a dynamic grid card (Operator, Vendor, ... per
  // card) from its slide; empty when the card stays. Mirrors the renderer: a
  // value is hidden by itself or by any of its " · " levels.
  const dynamicCardHiddenBy = chart => {
    if (pptDesignViewer || !Array.isArray(chart?.dynamic_values) || !chart.dynamic_values.length) return [];
    const {hidden, shown} = chartLegendLists(chart);
    const hiddenLabels = new Set(hidden), shownLabels = new Set(shown);
    return [...new Set(chart.dynamic_values.flat().map(String).filter(value => !shownLabels.has(value))
      .flatMap(value => [value, ...value.split(' · ')].filter(part => hiddenLabels.has(part) && !shownLabels.has(part))))];
  };
  const gridLayoutPattern = /^Title \+ (\d+) rows \+ (\d+) columns(?: \+ comments (down|right))?$/i;
  // Cards of a slide and their positions: hidden dynamic cards leave the slide
  // and the others fill the smaller grid that the PPT export uses.
  function slideCards(slide) {
    const result = {cards: slide.charts.map(chart => ({chart, position: chart.position})), layout: slide.layout || '', hiddenBy: []};
    const hiddenBy = slide.charts.map(dynamicCardHiddenBy);
    const grid = gridLayoutPattern.exec(result.layout);
    if (!grid || !hiddenBy.some(labels => labels.length)) return result;
    const rows = Number(grid[1]), columns = Number(grid[2]), comments = grid[3] || '';
    if (rows * columns !== slide.charts.length) return result;
    const hiddenCard = card => hiddenBy[card].length > 0;
    const visibleRows = [...Array(rows).keys()].filter(row => [...Array(columns).keys()].some(column => !hiddenCard(row * columns + column)));
    const visibleColumns = [...Array(columns).keys()].filter(column => [...Array(rows).keys()].some(row => !hiddenCard(row * columns + column)));
    result.layout = visibleRows.length ? `Title + ${visibleRows.length} rows + ${visibleColumns.length} columns${comments ? ` + comments ${comments}` : ''}` : '';
    const positions = prepared?.grid_layouts?.[result.layout];
    result.cards = slide.charts.flatMap((chart, card) => {
      if (hiddenCard(card)) return [];
      const cell = visibleRows.indexOf(Math.floor(card / columns)) * visibleColumns.length + visibleColumns.indexOf(card % columns);
      return [{chart, position: positions?.[cell] || chart.position}];
    });
    result.hiddenBy = [...new Set(hiddenBy.flat())];
    return result;
  }
  let renderedSlideCards = '';
  const slideCardsSignature = slide => {
    const {cards, layout} = slideCards(slide);
    return `${slide.number}|${layout}|${cards.map(card => card.chart.index).join(',')}`;
  };
  // Hiding or showing a legend entry or an axis value applies to the whole
  // Design (every slide, the expanded viewer and its PPT export).
  // Every value hidden in the Design, listed by the Hidden button and the right-click menus: a value hidden everywhere may
  // be drawn nowhere to right-click it.
  const hiddenDesignValues = () => {
    const state = legendVisibility();
    return [...new Set([state.design, ...state.charts.values()].flatMap(labels => [...labels].filter(([, hidden]) => hidden).map(([label]) => label)))];
  };
  // The states before each hide or show of the open Design, for Undo. Fresh while no change of the Designer came after it.
  const legendUndoStacks = new Map();
  let legendUndoFresh = false;
  const legendUndoStack = () => { if (!legendUndoStacks.has(activeId)) legendUndoStacks.set(activeId, []); return legendUndoStacks.get(activeId); };
  const syncHiddenValuesButton = () => {
    const holder = $('ds-hidden-values'); if (!holder) return;
    const count = !pptDesignViewer && activeId ? hiddenDesignValues().length : 0;
    holder.hidden = Boolean(pptDesignViewer) || !activeId || (!count && !legendUndoStack().length);
    $('ds-hidden-values-toggle').textContent = `Hidden (${count})`;
  };
  const legendStatesChanged = () => {
    saveLegendVisibility();
    refreshLegendCanvases();
    syncHiddenValuesButton();
    const slide = prepared?.slides?.[slideIndex];
    if (slide && !$('ds-viewer').hidden && slideCardsSignature(slide) !== renderedSlideCards) renderSlide();
    document.dispatchEvent(new CustomEvent('ds:legend-changed'));
  };
  const undoLegendChange = () => {
    const previous = legendUndoStack().pop();
    if (previous === undefined) return false;
    const stored = JSON.parse(previous);
    legendVisibilityStates.set(activeId, {
      design: new Map(Object.entries(stored.design)),
      charts: new Map(Object.entries(stored.charts).map(([key, states]) => [key, new Map(Object.entries(states))])),
    });
    legendUndoFresh = legendUndoStack().length > 0;
    legendStatesChanged();
    return true;
  };
  const setDesignLegendStates = states => {
    const undo = legendUndoStack();
    undo.push(JSON.stringify(legendVisibilityPayload()));
    if (undo.length > 80) undo.shift();
    legendUndoFresh = true;
    const state = legendVisibility();
    // Hiding or showing a value also drops the explicit states of the labels
    // that contain it at some level ("O2 · 2026-Q1" for O2), which would
    // otherwise keep those series or columns as they were.
    const containsLevel = (candidate, label) => candidate !== label && candidate.split(' · ').includes(label);
    states.forEach((hidden, label) => {
      [state.design, ...state.charts.values()].forEach(labels => {
        [...labels.keys()].filter(candidate => containsLevel(candidate, label)).forEach(candidate => labels.delete(candidate));
      });
      state.design.set(label, hidden);
      state.charts.forEach(chartStates => chartStates.delete(label));
    });
    legendStatesChanged();
  };
  let legendMenu = null;
  const closeLegendMenu = () => { legendMenu?.remove(); legendMenu = null; };
  function openLegendMenu(canvas, chart, detail) {
    closeLegendMenu();
    const labels = detail.labels || [], target = String(detail.label), hiddenLabels = new Set(detail.hiddenLabels || []);
    const axis = detail.axis && detail.axis !== 'legend';
    const menu = node('div', undefined, 'ds-legend-menu');
    menu.setAttribute('role', 'menu');
    menu.setAttribute('aria-label', `${axis ? 'Axis' : 'Legend'} actions for ${target}`);
    const action = (container, label, title, handler) => {
      const button = node('button', label, 'ds-legend-menu-item');
      button.type = 'button'; button.title = title; button.setAttribute('role', 'menuitem');
      button.onclick = event => { event.stopPropagation(); closeLegendMenu(); handler(); };
      container.append(button);
      return button;
    };
    const scope = axis ? 'value of this axis level' : 'legend entry';
    action(menu, 'Keep only', `Show only ${target} in every slide of the Design`, () => setDesignLegendStates(new Map(labels.map(label => [label, label !== target]))));
    if (detail.labelHidden) action(menu, 'Show', `Show ${target} in every slide of the Design`, () => setDesignLegendStates(new Map([[target, false]])));
    else action(menu, 'Hide', `Hide ${target} in every slide of the Design`, () => setDesignLegendStates(new Map([[target, true]])));
    action(menu, 'Hide All', `Hide every ${scope} in every slide of the Design`, () => setDesignLegendStates(new Map(labels.map(label => [label, true]))));
    action(menu, 'Show All', `Show every ${scope} in every slide of the Design`, () => setDesignLegendStates(new Map(labels.map(label => [label, false]))));
    // Hidden values no longer appear on the axis: list them with a Show
    // submenu that only opens while the pointer moves over the value (or
    // with ArrowRight, Enter or a click from the keyboard or touch).
    // The values hidden in the rest of the Design follow them, as they may be drawn nowhere else.
    const hiddenValues = [...new Set([...(axis ? labels.filter(label => label !== target && hiddenLabels.has(label)) : []),
      ...hiddenDesignValues().filter(value => value !== target && !labels.includes(value))])];
    if (hiddenValues.length) {
      menu.append(node('div', 'Hidden values', 'ds-legend-menu-heading'));
      hiddenValues.forEach(value => {
        const entry = node('div', undefined, 'ds-legend-menu-entry');
        const parent = node('button', value, 'ds-legend-menu-item ds-legend-menu-parent');
        parent.type = 'button'; parent.setAttribute('role', 'menuitem'); parent.setAttribute('aria-haspopup', 'menu'); parent.setAttribute('aria-expanded', 'false');
        const submenu = node('div', undefined, 'ds-legend-menu ds-legend-submenu');
        submenu.setAttribute('role', 'menu');
        action(submenu, 'Show', `Show ${value} in every slide of the Design`, () => setDesignLegendStates(new Map([[value, false]])));
        const close = () => { entry.classList.remove('ds-legend-menu-open'); parent.setAttribute('aria-expanded', 'false'); };
        const open = () => {
          if (entry.classList.contains('ds-legend-menu-open')) return;
          menu.querySelectorAll('.ds-legend-menu-open').forEach(other => { other.classList.remove('ds-legend-menu-open'); other.firstElementChild?.setAttribute('aria-expanded', 'false'); });
          entry.classList.add('ds-legend-menu-open'); parent.setAttribute('aria-expanded', 'true');
          submenu.classList.remove('ds-legend-submenu-left');
          if (submenu.getBoundingClientRect().right > window.innerWidth - 8) submenu.classList.add('ds-legend-submenu-left');
        };
        // pointermove needs a real movement: a menu that appears under a
        // still pointer never opens a submenu on its own.
        entry.addEventListener('pointermove', event => { if (event.pointerType !== 'touch') open(); });
        entry.addEventListener('pointerleave', close);
        parent.onclick = event => { event.stopPropagation(); if (entry.classList.contains('ds-legend-menu-open')) close(); else open(); };
        parent.addEventListener('keydown', event => { if (event.key === 'ArrowRight') { open(); submenu.querySelector('button')?.focus(); event.preventDefault(); } });
        submenu.addEventListener('keydown', event => { if (event.key === 'ArrowLeft') { close(); parent.focus(); event.preventDefault(); } });
        entry.append(parent, submenu);
        menu.append(entry);
      });
    }
    document.body.append(menu);
    // Like native context menus, open towards the free side of the pointer
    // instead of sliding the menu underneath it.
    const {width, height} = menu.getBoundingClientRect();
    const left = detail.clientX + width > window.innerWidth - 8 ? detail.clientX - width : detail.clientX;
    const top = detail.clientY + height > window.innerHeight - 8 ? detail.clientY - height : detail.clientY;
    menu.style.left = `${Math.max(8, Math.min(left, window.innerWidth - width - 8))}px`;
    menu.style.top = `${Math.max(8, Math.min(top, window.innerHeight - height - 8))}px`;
    legendMenu = menu;
    menu.querySelector('button')?.focus();
  }
  // The Hidden button: every value hidden in the Design with its way back, whatever is left on the charts.
  $('ds-hidden-values-toggle')?.addEventListener('click', event => {
    closeLegendMenu();
    const menu = node('div', undefined, 'ds-legend-menu ds-hidden-values-menu');
    menu.setAttribute('role', 'menu'); menu.setAttribute('aria-label', 'Hidden values of the Design');
    const action = (label, title, handler) => {
      const button = node('button', label, 'ds-legend-menu-item');
      button.type = 'button'; button.title = title; button.setAttribute('role', 'menuitem');
      button.onclick = clicked => { clicked.stopPropagation(); closeLegendMenu(); handler(); };
      menu.append(button);
    };
    const values = hiddenDesignValues();
    values.forEach(value => action(`Show ${value}`, `Show ${value} in every slide of the Design`, () => setDesignLegendStates(new Map([[value, false]]))));
    if (values.length > 1) action('Show all', 'Show every hidden value in every slide of the Design', () => setDesignLegendStates(new Map(values.map(value => [value, false]))));
    if (legendUndoStack().length) action('Undo', 'Undo the last hide or show', undoLegendChange);
    document.body.append(menu);
    const bounds = event.currentTarget.getBoundingClientRect(), {width} = menu.getBoundingClientRect();
    menu.style.left = `${Math.max(8, Math.min(bounds.left, window.innerWidth - width - 8))}px`;
    menu.style.top = `${bounds.bottom + 6}px`;
    legendMenu = menu;
    menu.querySelector('button')?.focus();
  });
  // Ctrl/Cmd+Z in the viewer; while designing, the Undo of the Designer takes it (undoLegendChangeFirst).
  document.addEventListener('keydown', event => {
    if (!(event.metaKey || event.ctrlKey) || event.shiftKey || event.key.toLowerCase() !== 'z') return;
    if ($('ds-viewer').hidden || pptDesignViewer || $('ds-design-bar')?.hidden === false) return;
    if (event.target.closest?.('input, textarea, select, [contenteditable="true"]')) return;
    if (undoLegendChange()) event.preventDefault();
  });
  document.addEventListener('pointerdown', event => { if (legendMenu && !legendMenu.contains(event.target)) closeLegendMenu(); }, true);
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && legendMenu) { event.stopPropagation(); closeLegendMenu(); } }, true);
  window.addEventListener('resize', closeLegendMenu);
  function enableLegendActions(canvas, chart) {
    if (pptDesignViewer) { legendCharts.delete(canvas); canvas.dataset.legendMenu = 'false'; return; }
    legendCharts.set(canvas, chart);
    canvas.dataset.legendMenu = 'true';
    if (canvas.dataset.legendStateReady) return;
    canvas.dataset.legendStateReady = 'true';
    canvas.addEventListener('designchartlegend', event => {
      if (!legendCharts.has(canvas)) return;
      setDesignLegendStates(new Map([[event.detail.label, Boolean(event.detail.labelHidden)]]));
    });
    canvas.addEventListener('designchartlegendmenu', event => {
      const target = legendCharts.get(canvas); if (target) openLegendMenu(canvas, target, event.detail);
    });
  }
  // The charts loaded ahead (thumbnails, nearby slides, the whole Design) go one at a time and wait while the charts in
  // sight load, so the charts of the slide shown never share the server with them.
  let visibleChartLoads = 0;
  let lowChartQueue = Promise.resolve();
  const visibleChartsLoaded = () => new Promise(resolve => {
    const check = () => (visibleChartLoads ? window.setTimeout(check, 100) : resolve());
    check();
  });
  function loadChartPayload(chart, priority = 'high') {
    const url = chartPayloadUrl(chart);
    const rendered = renderedChartPayloads.get(url);
    if (rendered) return Promise.resolve(rendered);
    let request = chartPayloads.get(url);
    // A visible chart never waits behind its own background preload: the
    // server defers preloads while visible charts are being calculated.
    if (!request || (priority === 'high' && request.chartPriority === 'low')) {
      const requestUrl = priority === 'low' ? `${url}${url.includes('?') ? '&' : '?'}priority=low` : url;
      const fetchPayload = () => fetch(requestUrl, {cache: 'no-store', credentials: 'same-origin', priority});
      let own = null;
      // In the queue, a visible load of the same chart started meanwhile is used instead of loading it again.
      const started = priority === 'low'
        ? lowChartQueue.then(visibleChartsLoaded).then(() => {
          const replaced = chartPayloads.get(url);
          return replaced && replaced !== own ? {replaced} : fetchPayload();
        })
        : fetchPayload();
      if (priority !== 'low') visibleChartLoads += 1;
      request = own = started.then(async response => {
        if (response?.replaced) return response.replaced;
        const contentType = response.headers.get('content-type') || '';
        if (!contentType.includes('application/json')) {
          if (response.redirected || response.url.includes('/login')) throw new Error('Your session has expired. Please sign in again.');
          throw new Error('The chart service returned an invalid response.');
        }
        const payload = await response.json();
        if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : 'Unable to prepare chart data.');
        renderedChartPayloads.set(url, payload);
        while (renderedChartPayloads.size > 160) renderedChartPayloads.delete(renderedChartPayloads.keys().next().value);
        return payload;
      });
      const settled = request.then(() => undefined, () => undefined);
      if (priority === 'low') lowChartQueue = settled;
      else void settled.then(() => { visibleChartLoads -= 1; });
      request.chartPriority = priority;
      chartPayloads.set(url, request);
      while (chartPayloads.size > 160) chartPayloads.delete(chartPayloads.keys().next().value);
      request.catch(() => { if (chartPayloads.get(url) === request) chartPayloads.delete(url); });
    }
    return request;
  }
  const proximityIndexes = (length, origin) => {
    const indexes = [];
    for (let distance = 1; distance < length; distance += 1) {
      if (origin + distance < length) indexes.push(origin + distance);
      if (origin - distance >= 0) indexes.push(origin - distance);
    }
    return indexes;
  };
  const yieldForSilentPreload = () => new Promise(resolve => {
    if ('requestIdleCallback' in window) window.requestIdleCallback(() => resolve(), {timeout: 200});
    else window.setTimeout(resolve, 0);
  });
  function scheduleBackgroundChartPreload(token) {
    const request = ++backgroundChartPreloadRequest;
    void (async () => {
      // Chart models are calculated by the chart endpoint and persisted by the
      // server.  Warm each available model only after the Design dataset is
      // ready, one at a time during browser idle time, so opening the viewer
      // later can reuse both the server model and this in-memory payload.
      await yieldForSilentPreload();
      const charts = (prepared?.slides || []).flatMap(slide => slide.charts || []).filter(chart => chart.available);
      for (const chart of charts) {
        if (
          request !== backgroundChartPreloadRequest
          || prepared?.token !== token
          || activeId === ''
          || !$('ds-viewer').hidden
        ) return;
        await loadChartPayload(chart, 'low').catch(() => null);
        await yieldForSilentPreload();
      }
    })();
  }
  function scheduleNearbySlidePreload(token, origin, visibleLoads = []) {
    const request = ++slidePreloadRequest;
    void Promise.allSettled(visibleLoads).then(async () => {
      await yieldForSilentPreload();
      const slides = prepared?.slides || [];
      for (const target of proximityIndexes(slides.length, origin)) {
        if (
          request !== slidePreloadRequest
          || prepared?.token !== token
          || $('ds-viewer').hidden
          || !$('ds-chart-expanded-overlay').hidden
        ) return;
        // One chart at a time, so preloads never occupy the browser's
        // connections that the charts of a newly opened slide need.
        for (const chart of (slides[target]?.charts || []).filter(item => item.available)) {
          if (request !== slidePreloadRequest || prepared?.token !== token || $('ds-viewer').hidden) return;
          await loadChartPayload(chart, 'low').catch(() => undefined);
        }
        await yieldForSilentPreload();
      }
    });
  }
  function scheduleNearbyExpandedChartPreload(contextKey, chart) {
    const request = ++expandedChartPreloadRequest;
    if (expandedChartMode !== 'design') return;
    const charts = expandedCharts();
    const origin = charts.findIndex(candidate => candidate.index === chart?.index);
    if (origin < 0) return;
    void (async () => {
      await yieldForSilentPreload();
      for (const target of proximityIndexes(charts.length, origin)) {
        if (
          request !== expandedChartPreloadRequest
          || expandedChartMode !== 'design'
          || prepared?.token !== contextKey
          || expandedChart?.index !== chart.index
          || $('ds-chart-expanded-overlay').hidden
        ) return;
        await loadChartPayload(charts[target], 'low').catch(() => undefined);
        await yieldForSilentPreload();
      }
    })();
  }
  function designViewerBrand(className = 'ds-structural-brand') {
    const brand = node('div', undefined, className);
    const mark = document.createElement('img'); mark.src = config.brand_mark; mark.alt = `${config.app_name || 'DriveTest Analyzer'} logo`; mark.width = 72; mark.height = 72;
    brand.append(node('strong', config.app_name || 'DriveTest Analyzer'), mark);
    return brand;
  }
  // Regions and Cities come from the same per-CDR catalogue as the PPT cover.
  let coverGeography = {key: '', campaigns: [], regions: [], cities: [], loading: false};
  let coverCampaignsRetryTimer = 0;
  const coverGeographyKey = () => {
    const current = appliedDesignDefinition || definition || {};
    const filters = current.filters || {};
    const campaignKey = Object.keys(filters).find(item => identity(item) === identity('Campaign'));
    return JSON.stringify([current.datasets || {}, campaignKey ? filters[campaignKey] : null]);
  };
  const ensureCoverGeography = () => {
    const key = coverGeographyKey();
    if (coverGeography.key === key || (coverGeography.loading && coverGeography.pending === key)) return;
    coverGeography = {...coverGeography, loading: true, pending: key};
    api('/geography-options', 'POST', canonicalDesignDefinition(appliedDesignDefinition || definition))
      .then(payload => {
        if (coverGeographyKey() !== key) return;
        coverGeography = {key, campaigns: payload.campaigns || [], regions: payload.regions || [], cities: payload.cities || [], loading: false};
        // Refresh the visible geography after its catalogue arrives.
        if (!$('ds-viewer').hidden) {
          if (document.querySelector('.ds-structural-slide.ds-structural-title')) renderSlide();
          else renderViewerContext();
        }
        // CDRs catalogued before Campaigns were cached are read once on the
        // server; ask again until their Campaigns are stored.
        clearTimeout(coverCampaignsRetryTimer);
        if (payload.campaigns_pending) {
          coverCampaignsRetryTimer = setTimeout(() => {
            if (coverGeography.key !== key || coverGeographyKey() !== key) return;
            coverGeography = {...coverGeography, key: ''};
            ensureCoverGeography();
          }, 3000);
        }
      })
      // Without the catalogue the cover falls back to the Design's filter values.
      .catch(() => { coverGeography = {key, campaigns: [], regions: [], cities: [], loading: false}; });
  };
  // Matches the PPT cover: "All Regions", "Region: A" or "Regions: A, B".
  const coverGeographyLabel = (field, singular, plural, allLabel) => {
    const filters = (appliedDesignDefinition || definition || {}).filters || {};
    const key = Object.keys(filters).find(item => identity(item) === identity(field));
    const loaded = coverGeography.key === coverGeographyKey() ? coverGeography[field === 'Region' ? 'regions' : 'cities'] : [];
    const facetValues = (facetOptions?.[field] || []).map(String).filter(Boolean);
    const available = (loaded.length ? loaded : facetValues).map(String).filter(Boolean);
    const configured = key ? (filters[key] || []).map(String).filter(Boolean) : available;
    // Like the PPT, saved values that the selected CDRs do not contain are ignored.
    const present = new Set(available.map(value => value.trim().toLocaleLowerCase()));
    const inCdrs = configured.filter(value => present.has(value.trim().toLocaleLowerCase()));
    const selected = present.size && inCdrs.length ? inCdrs : configured;
    if (!selected.length) return '';
    // "All" when the selection covers the catalogue or the filter's own
    // options, ignoring case and surrounding spaces (as on the PPT cover).
    const normalized = new Set(selected.map(value => value.trim().toLocaleLowerCase()));
    const covers = values => values.length > 0 && values.every(value => normalized.has(String(value).trim().toLocaleLowerCase()));
    if (!key || covers(loaded.map(String).filter(Boolean)) || covers(facetValues)) return allLabel;
    return `${selected.length === 1 ? singular : plural}: ${selected.join(', ')}`;
  };
  // Same wording as the PPT cover: "Campaign: 2026-Q2" or "Campaigns: 2026-Q1, 2026-Q2".
  const coverCampaignsLabel = () => {
    const campaigns = coverGeography.key === coverGeographyKey() ? coverGeography.campaigns || [] : [];
    return campaigns.length ? `${campaigns.length === 1 ? 'Campaign' : 'Campaigns'}: ${campaigns.join(', ')}` : '';
  };
  const viewerGeographyLabels = () => {
    const snapshotCover = pptDesignViewer?.cover;
    if (!pptDesignViewer) ensureCoverGeography();
    const scope = snapshotCover?.scope
      || ((pptDesignViewer?.definition || appliedDesignDefinition || definition || {}).scope === 'multivendor'
        ? 'Multivendor Comparison' : 'Operator Comparison');
    return [
      ['campaigns', snapshotCover ? snapshotCover.campaigns || '' : coverCampaignsLabel()],
      ['scope', scope],
      ['region', snapshotCover ? snapshotCover.regions : coverGeographyLabel('Region', 'Region', 'Regions', 'All Regions')],
      ['city', snapshotCover ? snapshotCover.cities : coverGeographyLabel('City', 'City', 'Cities', 'All Cities')],
    ];
  };
  function renderViewerContext() {
    const context = $('ds-viewer-context');
    context.replaceChildren(...viewerGeographyLabels()
      .filter(([, label]) => label)
      .map(([name, label]) => {
        const item = node('span', name === 'scope' ? `Scope: ${label}` : label, `ds-viewer-context-${name}`);
        item.title = item.textContent;
        return item;
      }));
    // The operators out of scope in the NR Mode of the Design (the NR Modes of the Operator Maps), left out of it.
    const outOfScope = definition ? globalThis.outOfScopePill?.(designNrMode(definition), 'ds-viewer-out-of-scope') : null;
    if (outOfScope) context.append(outOfScope);
    context.hidden = !context.childElementCount;
  }
  // The covers and transitions of a Design, as in its PPT: the Vodafone-Three red with the Ericsson mark, the logos
  // at the top right, the title (two lines of room) and its subtitle; each transition after the cover with its counter
  // (01, 02…). A Title Slide that opens the Design shows its Campaigns, Scope, Regions and Cities in white.
  const svgNamespace = 'http://www.w3.org/2000/svg';
  function structuralWatermark() {
    const svg = document.createElementNS(svgNamespace, 'svg');
    svg.setAttribute('class', 'ds-structural-watermark'); svg.setAttribute('viewBox', '0 0 403 536'); svg.setAttribute('aria-hidden', 'true');
    // The three bars of the official mark: 18.4°, 3.91 times as long as thick, 1.586 thicknesses apart.
    for (const centre of [109.2, 267.8, 426.4]) {
      const bar = document.createElementNS(svgNamespace, 'rect');
      Object.entries({x: 5.8, y: centre - 50, width: 391, height: 100, rx: 50, transform: `rotate(-18.4 201.3 ${centre})`})
        .forEach(([name, value]) => bar.setAttribute(name, String(value)));
      svg.append(bar);
    }
    return svg;
  }
  function structuralBrand() {
    const brand = node('div', undefined, 'ds-structural-logos');
    for (const [source, label, className] of [[config.operators_logo, 'Vodafone Three', 'ds-structural-operators'], [config.ericsson_logo, 'Ericsson', 'ds-structural-ericsson']]) {
      if (!source) continue;
      const image = document.createElement('img'); image.src = source; image.alt = `${label} logo`; image.className = className;
      brand.append(image);
    }
    return brand;
  }
  const labelledLine = (text, className) => {
    // White on the red of the cover: the label bold, its values regular.
    const line = node('p', undefined, className);
    const [label, ...rest] = String(text).split(': ');
    if (rest.length) line.append(node('b', `${label}: `), document.createTextNode(rest.join(': ')));
    else line.textContent = text;
    return line;
  };
  const isEndSlide = slide => String(slide?.structural_type || '').toLowerCase() === 'end slide';
  // The name of a slide in the viewer: an End Slide needs no title.
  const slideName = (slide, fallback = 'Design') => slide.title || (isEndSlide(slide) ? 'End Slide' : fallback);
  // The End Slide, as the closing slide of the PPT (Black logo end slide): the Ericsson mark and name centred on white.
  function endDesign(stage, slide) {
    const end = node('section', undefined, 'ds-structural-slide ds-structural-end');
    end.setAttribute('aria-label', `End design: ${slideName(slide)}`);
    const mark = structuralWatermark();
    mark.setAttribute('class', 'ds-structural-end-mark');
    end.append(mark, node('p', 'ERICSSON', 'ds-structural-end-name'));
    stage.append(end);
  }
  function structuralDesign(stage, slide) {
    if (isEndSlide(slide)) { endDesign(stage, slide); return; }
    const kind = String(slide.structural_type || '').toLowerCase().includes('transition') ? 'transition' : 'title';
    const slides = prepared?.slides || [slide];
    const firstSlideNumber = Math.min(...slides.map(item => Number(item.number)));
    const isCover = kind === 'title' && Number(slide.number) === firstSlideNumber;
    const cover = node('section', undefined, `ds-structural-slide ds-structural-${kind} ${isCover ? 'ds-structural-cover' : 'ds-structural-numbered'}`);
    cover.setAttribute('aria-label', `${kind === 'transition' ? 'Transition' : 'Title'} design: ${slide.title || 'Untitled'}`);
    const content = node('div', undefined, 'ds-structural-content');
    if (!isCover) {
      // The counter of the transition: its place among the title and transition slides after the cover.
      const transitions = slides.filter(item => item.structural_type && !isEndSlide(item) && !(Number(item.number) === firstSlideNumber
        && !String(item.structural_type).toLowerCase().includes('transition')));
      const index = transitions.findIndex(item => Number(item.number) === Number(slide.number));
      content.append(node('p', String(Math.max(1, index + 1)).padStart(2, '0'), 'ds-structural-number'));
    }
    content.append(node('h3', slide.title || 'Design', 'ds-structural-title'));
    if (slide.subtitle) content.append(node('p', slide.subtitle, 'ds-structural-subtitle'));
    // Like the exported PPT, the cover shows the Campaigns right above the decorative line, then the Scope and the
    // selected Regions and Cities below it.
    const coverLabels = isCover ? viewerGeographyLabels() : [];
    const details = node('div', undefined, 'ds-structural-details');
    const campaigns = coverLabels.find(([name]) => name === 'campaigns')?.[1];
    if (campaigns) details.append(labelledLine(campaigns, 'ds-structural-campaigns'));
    if (isCover) details.append(node('span', undefined, 'ds-structural-rule'));
    const geography = node('div', undefined, 'ds-structural-geography');
    // A PPT job snapshot shows exactly the cover lines of its exported PPT.
    for (const [name, label] of coverLabels)
      if (label && name !== 'campaigns') geography.append(labelledLine(label, `ds-structural-geography-${name}`));
    if (geography.childElementCount) details.append(geography);
    // The title block and, at the bottom, the details flow inside the slide, whose size the text follows.
    const flow = node('div', undefined, 'ds-structural-flow');
    flow.append(content);
    if (details.childElementCount) flow.append(details);
    cover.append(structuralWatermark(), flow, structuralBrand());
    stage.append(cover);
  }
  function chartZoomControls(canvas) {
    const controls = node('div', undefined, 'ds-chart-zoom'); controls.hidden = true; controls.setAttribute('role', 'group'); controls.setAttribute('aria-label', 'Chart zoom');
    const zoomOut = node('button', '−', 'ds-chart-zoom-button'); zoomOut.type = 'button'; zoomOut.title = 'Zoom out'; zoomOut.setAttribute('aria-label', 'Zoom out');
    const level = node('output', '100%', 'ds-chart-zoom-level'); level.setAttribute('aria-label', 'Current zoom');
    const zoomIn = node('button', '+', 'ds-chart-zoom-button'); zoomIn.type = 'button'; zoomIn.title = 'Zoom in'; zoomIn.setAttribute('aria-label', 'Zoom in');
    const reset = node('button', undefined, 'ds-chart-zoom-button ds-chart-zoom-reset'); reset.type = 'button'; reset.title = 'Reset zoom'; reset.setAttribute('aria-label', 'Reset zoom'); reset.append(zoomResetIcon());
    const sync = zoom => {
      const value = Math.max(1, Math.min(4, Number(zoom) || 1));
      level.value = `${Math.round(value * 100)}%`; level.textContent = level.value;
      zoomOut.disabled = value <= 1; reset.disabled = value <= 1; zoomIn.disabled = value >= 4;
    };
    const apply = zoom => { if (globalThis.setCanvasChartZoom) sync(globalThis.setCanvasChartZoom(canvas, zoom)); };
    zoomOut.onclick = event => { event.stopPropagation(); apply((globalThis.getCanvasChartZoom?.(canvas) || 1) - .25); };
    zoomIn.onclick = event => { event.stopPropagation(); apply((globalThis.getCanvasChartZoom?.(canvas) || 1) + .25); };
    reset.onclick = event => { event.stopPropagation(); apply(1); };
    canvas.addEventListener('designchartzoom', event => sync(event.detail?.zoom));
    controls.reset = () => apply(1);
    sync(1); controls.append(zoomOut, level, zoomIn, reset); return controls;
  }
  const chartPanDirections = ['left', 'right', 'up', 'down'];
  const chartPanPaths = {
    left: 'M15 5 8 12l7 7', right: 'm9 5 7 7-7 7',
    up: 'M5 15 12 8l7 7', down: 'm5 9 7 7 7-7',
  };
  const createChartPanButton = (direction, className) => {
    const button = node('button', undefined, className);
    button.type = 'button';
    button.title = `Move view ${direction}`;
    button.setAttribute('aria-label', `Move view ${direction}`);
    button.hidden = true;
    button.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${chartPanPaths[direction]}"/></svg>`;
    return button;
  };
  const bindChartPanControls = (canvas, buttons) => {
    const sync = () => {
      const state = globalThis.getCanvasChartPanState?.(canvas) || {zoom: 1};
      const zoomed = Number(state.zoom) > 1;
      chartPanDirections.forEach(direction => {
        const button = buttons[direction];
        button.hidden = !zoomed;
        button.disabled = !zoomed || !state[`canPan${direction[0].toUpperCase()}${direction.slice(1)}`];
      });
    };
    chartPanDirections.forEach(direction => {
      buttons[direction].onclick = event => {
        event.stopPropagation();
        globalThis.panCanvasChart?.(canvas, direction);
        sync();
      };
    });
    canvas.addEventListener('designchartzoom', sync);
    canvas.addEventListener('designchartpan', sync);
    sync();
    return sync;
  };
  const expandedOverlayHost = $('ds-chart-expanded-overlay');
  expandedOverlayHost.classList.add('ds-overlay', 'ppt-designer');
  document.body.append(expandedOverlayHost);
  document.body.append($('ds-editor-overlay'));
  document.body.append($('ds-data-overlay'));
  const expandedZoom = chartZoomControls($('ds-chart-expanded-canvas'));
  $('ds-chart-expanded-zoom').append(expandedZoom);
  const expandedCanvasShell = $('ds-chart-expanded-canvas-shell');
  const expandedCanvas = $('ds-chart-expanded-canvas');
  const expandedPanUp = createChartPanButton('up', 'ds-chart-expanded-pan ds-chart-expanded-pan-up');
  expandedPanUp.id = 'ds-chart-expanded-pan-up';
  const expandedPanDown = createChartPanButton('down', 'ds-chart-expanded-pan ds-chart-expanded-pan-down');
  expandedPanDown.id = 'ds-chart-expanded-pan-down';
  expandedCanvas.after(expandedPanUp, expandedPanDown);
  bindChartPanControls(expandedCanvas, {
    left: $('ds-chart-expanded-pan-left'), right: $('ds-chart-expanded-pan-right'),
    up: expandedPanUp, down: expandedPanDown,
  });
  let expandedControlsTimer;
  let expandedTouchControlsTimer;
  const showExpandedCanvasControls = () => {
    clearTimeout(expandedControlsTimer);
    expandedControlsTimer = null;
    expandedCanvasShell.classList.add('ds-hover');
  };
  const hideExpandedCanvasControls = () => {
    if (expandedControlsTimer) return;
    expandedControlsTimer = setTimeout(() => {
      expandedCanvasShell.classList.remove('ds-hover');
      expandedControlsTimer = null;
    }, 500);
  };
  expandedCanvasShell.onpointerenter = showExpandedCanvasControls;
  expandedCanvasShell.onpointerleave = hideExpandedCanvasControls;
  expandedCanvasShell.onfocusin = showExpandedCanvasControls;
  expandedCanvasShell.onfocusout = () => { if (!expandedCanvasShell.contains(document.activeElement)) hideExpandedCanvasControls(); };
  expandedCanvasShell.addEventListener('pointerdown', event => {
    if (event.pointerType !== 'touch') return;
    clearTimeout(expandedTouchControlsTimer);
    expandedCanvasShell.classList.add('ds-touch-controls-visible');
    expandedTouchControlsTimer = setTimeout(() => {
      expandedCanvasShell.classList.remove('ds-touch-controls-visible');
      expandedTouchControlsTimer = null;
    }, 3000);
  });
  let expandedChart = null;
  let expandedChartMode = 'design';
  async function openChartDataset(chart) {
    const pptSnapshotChart = Boolean(pptDesignViewer && chart.data_url);
    dataToken = (expandedChartMode === 'ppt' || pptSnapshotChart) ? `ppt:${designPptChartsJobId}` : prepared.token;
    dataEndpoint = (expandedChartMode === 'ppt' || pptSnapshotChart)
      ? String(chart.data_url || '') : `/data/${prepared.token}/${chart.index}`;
    if (!dataEndpoint) return;
    window.showLoadingOverlay('Loading Filtered Dataset', 'Please wait while the filtered dataset is prepared.');
    try {
      await renderData();
      overlay('ds-data-overlay', true);
    } catch (error) {
      overlay('ds-data-overlay', false);
      throw error;
    } finally {
      window.hideLoadingOverlay();
    }
  }
  $('ds-chart-expanded-data').onclick = safe(async () => { if (expandedChart) await openChartDataset(expandedChart); });
  const expandedCharts = () => expandedChartMode === 'ppt'
    ? designPptCharts
    : prepared?.slides.flatMap(slide => slide.charts)
      .filter(chart => chart.available && (chart.index === expandedChart?.index || !dynamicCardHiddenBy(chart).length)) || [];
  const expandedChartSlide = chart => expandedChartMode === 'ppt'
    ? {number: chart?.slide}
    : prepared?.slides.find(slide => slide.charts.some(item => item.index === chart?.index));
  const expandedChartSourceLabel = chart => {
    const source = String(chart?.cdr_source || chart?.source || '').trim();
    if (!source) return '';
    if (/^cdr-/i.test(source)) return `CDR-${source.slice(4)}`;
    return `CDR-${source.charAt(0).toUpperCase()}${source.slice(1)}`;
  };
  const setExpandedChartHeader = (chart, title = '') => {
    const slide = expandedChartSlide(chart);
    const chartTitle = String(title || chart?.title || 'Expanded chart');
    $('ds-chart-expanded-title').textContent = slide?.number ? `Slide ${slide.number} · ${chartTitle}` : chartTitle;
    $('ds-chart-expanded-meta').textContent = [expandedChartSourceLabel(chart), chart?.chart_type]
      .filter(Boolean).join(' · ');
  };
  const syncExpandedChartNavigation = () => {
    const charts = expandedCharts();
    const index = charts.findIndex(chart => chart.index === expandedChart?.index);
    $('ds-chart-expanded-position').textContent = index < 0 ? 'Chart —' : `Chart ${index + 1} / ${charts.length}`;
    $('ds-chart-expanded-first').disabled = $('ds-chart-expanded-prev').disabled = index <= 0;
    $('ds-chart-expanded-next').disabled = $('ds-chart-expanded-last').disabled = index < 0 || index >= charts.length - 1;
  };
  const navigateExpandedChart = async target => {
    const mode = expandedChartMode;
    const charts = expandedCharts();
    const current = charts.findIndex(chart => chart.index === expandedChart?.index);
    if (current < 0 || target < 0 || target >= charts.length || target === current) return;
    if (mode === 'ppt') await showDesignPptChart(target);
    else await openExpandedChart(charts[target]);
  };
  $('ds-chart-expanded-first').onclick = safe(async () => navigateExpandedChart(0));
  $('ds-chart-expanded-prev').onclick = safe(async () => navigateExpandedChart(expandedCharts().findIndex(chart => chart.index === expandedChart?.index) - 1));
  $('ds-chart-expanded-next').onclick = safe(async () => navigateExpandedChart(expandedCharts().findIndex(chart => chart.index === expandedChart?.index) + 1));
  $('ds-chart-expanded-last').onclick = safe(async () => navigateExpandedChart(expandedCharts().length - 1));
  // Opened from the Designs table, the dialog keeps the table actions
  // (Generate PPT, View PPT) and closing it closes the Design filters.
  const openFloatingFilters = ({fromLibrary = false} = {}) => { libraryFloatingFilters = fromLibrary; const panel = $('ds-filter-panel'); panel.hidden = false; panel.open = true; panel.querySelector('summary').tabIndex = -1; $('ds-filter-float').append(panel); setPreparationState($('ds-preparing').dataset.state || 'hidden'); $('ds-generate-ppt').hidden = !fromLibrary; $('ds-view').hidden = !fromLibrary; $('ds-filter-close-action').hidden = fromLibrary; overlay('ds-filter-overlay', true); };
  const closeFilters = async () => {
    const closedFromLibrary = libraryFloatingFilters;
    libraryFloatingFilters = false;
    if (closedFromLibrary) { designFiltersOpen = false; rememberFiltersOpen(false); }
    const panel = $('ds-filter-panel'); panel.querySelector('summary').removeAttribute('tabindex'); $('ds-filter-home').append(panel); panel.hidden = !designFiltersOpen; setPreparationState($('ds-preparing').dataset.state || 'hidden'); $('ds-generate-ppt').hidden = false; $('ds-view').hidden = false; $('ds-filter-close-action').hidden = true; overlay('ds-filter-overlay', false);
    if (closedFromLibrary) { document.dispatchEvent(new CustomEvent('page-panel-navigation:update')); library(); }
    return true;
  };
  compactLibraryFiltersQuery.addEventListener('change', () => {
    // Leaving the compact layout returns open table filters to their row.
    if (!compactLibraryFiltersQuery.matches && libraryFloatingFilters && !$('ds-filter-overlay').hidden) {
      libraryFloatingFilters = false;
      void closeFilters();
    }
    library();
  });
  const templateEditorHasUnsavedChanges = () => {
    try {
      return Boolean($('ds-editor-frame').contentDocument?.querySelector('[data-catalogue-editor]')?.hasUnsavedCatalogueChanges?.());
    } catch (_error) {
      return false;
    }
  };
  const templateEditorBaseUrl = (sourceDefinition = definition) => sourceDefinition
    ? `/ppt-designer/templates/${encodeURIComponent(sourceDefinition.template)}/editor`
    : '';
  const focusTemplateEditorRow = row => {
    const frame = $('ds-editor-frame');
    frame.dataset.editorFocusRow = String(row);
    if (frame.contentDocument?.readyState === 'complete') {
      frame.contentWindow?.postMessage({type: 'drivetest-analyzer:focus-template-row', row}, window.location.origin);
    }
  };
  function scheduleTemplateEditorPreload() {
    clearTimeout(templateEditorPreloadTimer);
    templateEditorPreloadTimer = window.setTimeout(() => {
      if ($('ds-viewer').hidden || !definition) return;
      const frame = $('ds-editor-frame');
      const url = templateEditorBaseUrl();
      if (url && frame.dataset.editorUrl !== url) {
        frame.dataset.editorUrl = url;
        frame.removeAttribute('data-editor-focus-row');
        frame.src = url;
      }
    }, 250);
  }
  $('ds-editor-frame').addEventListener('load', () => {
    const row = Number($('ds-editor-frame').dataset.editorFocusRow);
    if (Number.isInteger(row) && row >= 0) focusTemplateEditorRow(row);
  });
  const rebuildDesignAfterTemplateSave = async () => {
    if (expandedChartMode === 'ppt') return;
    const expandedChartIndex = !$('ds-chart-expanded-overlay').hidden && expandedChartMode === 'design'
      ? expandedChart?.index
      : null;
    forgetPrepared();
    prepared = null;
    appliedFilterState = '';
    ++backgroundChartPreloadRequest;
    chartPayloads.clear();
    renderedChartPayloads.clear();
    await prepare();
    if (Number.isInteger(expandedChartIndex) && !$('ds-chart-expanded-overlay').hidden) {
      const refreshedChart = expandedCharts().find(chart => chart.index === expandedChartIndex);
      if (refreshedChart) await openExpandedChart(refreshedChart, null, 'design', {preserveFocus: true});
    }
  };
  const closeTemplateEditor = async () => {
    const hasUnsavedChanges = templateEditorHasUnsavedChanges();
    if (hasUnsavedChanges && !await window.showConfirmDialog(
      'This Report Template has unsaved changes. Close the editor without saving them?',
      {title: 'Unsaved Report Template changes', confirmLabel: 'Close editor', cancelLabel: 'Keep editing', tone: 'warning'},
    )) return false;
    const templateChanged = templateEditorSaved;
    // Keep the already initialized editor alive. Recreating its iframe makes
    // every reopening parse the template and rebuild the complete table.
    overlay('ds-editor-overlay', false); templateEditorSaved = false;
    if (templateChanged && expandedChartMode !== 'ppt') {
      await rebuildDesignAfterTemplateSave();
    }
    return true;
  };
  const openTemplateEditor = (focusRow, sourceDefinition = definition) => {
    if (!sourceDefinition || !Number.isInteger(focusRow)) return;
    templateEditorSaved = false;
    const frame = $('ds-editor-frame');
    const url = templateEditorBaseUrl(sourceDefinition);
    if (frame.dataset.editorUrl === url) {
      focusTemplateEditorRow(focusRow);
    } else {
      frame.dataset.editorUrl = url;
      frame.dataset.editorFocusRow = String(focusRow);
      frame.src = `${url}?focus_row=${focusRow}`;
    }
    overlay('ds-editor-overlay', true);
  };
  // Like Relaunch, Refresh spins and stays disabled until the chart is rendered.
  const setExpandedRefreshBusy = busy => {
    const refreshButton = $('ds-chart-expanded-refresh');
    refreshButton.disabled = busy;
    refreshButton.classList.toggle('is-busy', busy);
    refreshButton.title = busy ? 'Refreshing chart…' : 'Refresh chart';
    refreshButton.setAttribute('aria-busy', String(busy));
  };
  $('ds-chart-expanded-refresh').onclick = safe(async () => {
    if (expandedChartMode === 'ppt') {
      const index = designPptCharts.findIndex(chart => chart.index === expandedChart?.index);
      if (index < 0) return;
      setExpandedRefreshBusy(true);
      try { await showDesignPptChart(index); } finally { setExpandedRefreshBusy(false); }
      return;
    }
    if (!expandedChart || !prepared?.token) return;
    const chart = expandedChart;
    const token = prepared.token;
    const request = expandedChartRequest;
    const url = `/api/ppt-designer/chart/${token}/${chart.index}`;
    setExpandedRefreshBusy(true);
    status(`Rendering ${chart.title || 'chart'} again…`);
    try {
      const payload = await api(`/chart/${encodeURIComponent(token)}/${chart.index}/refresh`, 'POST');
      if (prepared?.token !== token || expandedChartRequest !== request || $('ds-chart-expanded-overlay').hidden) return;
      chartPayloads.delete(url);
      renderedChartPayloads.set(url, payload);
      renderSlide();
      await openExpandedChart(chart, payload);
      status(`${chart.title || 'Chart'} was rendered again.`);
    } finally {
      setExpandedRefreshBusy(false);
    }
  });
  $('ds-chart-expanded-filters').onclick = openFloatingFilters;
  $('ds-chart-expanded-auto-fields')?.addEventListener('click', () => document.querySelector('.ds-viewer-panel [data-workspace-manage-calculated-dimensions]')?.click());
  $('ds-chart-expanded-edit')?.addEventListener('click', () => {
    const job = expandedChartMode === 'ppt' ? selectedDesignPptChartJob() : null;
    const sourceDefinition = job ? {template: job.template} : definition;
    openTemplateEditor(expandedChart?.focus_row, sourceDefinition);
  });
  function expandedChartOverlay(show, {preserveFocus = false} = {}) {
    const overlay = $('ds-chart-expanded-overlay');
    if (show) {
      slidePreloadRequest += 1;
      if (!preserveFocus) focusReturn.set('ds-chart-expanded-overlay', document.activeElement);
      overlay.hidden = false;
      if (!preserveFocus) overlay.querySelector('[role=dialog]').focus();
    } else {
      expandedChartRequest += 1;
      expandedChartPreloadRequest += 1;
      expandedChart = null;
      expandedChartMode = 'design';
      overlay.hidden = true;
      $('ds-chart-expanded-canvas').hidden = true;
      focusReturn.get('ds-chart-expanded-overlay')?.focus();
      if (!$('ds-viewer').hidden && prepared?.token) {
        scheduleNearbySlidePreload(prepared.token, slideIndex);
      }
    }
    document.body.style.overflow = [...document.querySelectorAll('.ds-overlay')].some(item => !item.hidden) ? 'hidden' : '';
  }
  $('ds-chart-expanded-overlay').addEventListener('click', event => {
    if (event.target === event.currentTarget) expandedChartOverlay(false);
  });
  async function openExpandedChart(chart, renderedPayload = null, mode = 'design', {preserveFocus = false} = {}) {
    stopPresentation();
    const request = ++expandedChartRequest;
    const contextKey = mode === 'ppt' ? designPptChartsJobId : prepared?.token;
    const canvas = $('ds-chart-expanded-canvas');
    const message = $('ds-chart-expanded-message');
    expandedChart = chart;
    expandedChartMode = mode;
    syncExpandedChartNavigation();
    const historical = mode === 'ppt';
    $('ds-chart-expanded-data').disabled = historical ? !chart.data_url : false;
    $('ds-chart-expanded-filters').hidden = historical;
    $('ds-chart-expanded-filters').disabled = false;
    $('ds-chart-expanded-auto-fields') && ($('ds-chart-expanded-auto-fields').disabled = false);
    if ($('ds-chart-expanded-edit')) {
      // Edit PPT Template changes the template: only for who changes it.
      const templateLocked = Boolean(definition?.template) && !templateChangeable(definition.template);
      $('ds-chart-expanded-edit').disabled = !Number.isInteger(chart.focus_row) || templateLocked;
      $('ds-chart-expanded-edit').title = templateLocked ? templateRows().find(row => row.name === definition.template)?.change_refusal || '' : 'Edit PPT Template';
    }
    $('ds-chart-expanded-data').title = historical && !chart.data_url ? 'Filtered dataset is unavailable for this earlier PowerPoint Job' : 'View dataset';
    $('ds-chart-expanded-filters').title = 'PPT Filters';
    expandedZoom.reset(); expandedZoom.hidden = true;
    const initialTitle = renderedPayload?.title || chart.title || 'Expanded chart';
    setExpandedChartHeader(chart, initialTitle);
    canvas.setAttribute('aria-label', initialTitle);
    canvas.hidden = true;
    message.hidden = false;
    message.textContent = `Loading ${chart.title || 'chart'}…`;
    expandedChartOverlay(true, {preserveFocus});
    let payload;
    try {
      payload = renderedPayload || await loadChartPayload(chart);
    } catch (error) {
      if (request === expandedChartRequest && !$('ds-chart-expanded-overlay').hidden) message.textContent = error.message || `Unable to load ${chart.title || 'chart'}.`;
      throw error;
    }
    const currentContextKey = () => expandedChartMode === 'ppt' ? designPptChartsJobId : prepared?.token;
    if (request !== expandedChartRequest || contextKey !== currentContextKey() || $('ds-chart-expanded-overlay').hidden) return;
    const title = payload?.title || chart.title || 'Expanded chart';
    setExpandedChartHeader(chart, title);
    canvas.setAttribute('aria-label', title);
    canvas.hidden = false;
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    if (request !== expandedChartRequest || contextKey !== currentContextKey() || $('ds-chart-expanded-overlay').hidden) return;
    try {
      if (mode === 'ppt') {
        legendCharts.delete(canvas); canvas.dataset.legendMenu = 'false';
        // The canvas is reused: never carry another chart's hidden entries.
        globalThis.renderCanvasChart(canvas, {...payload, hidden_legend_items: payload?.hidden_legend_items || []});
      } else {
        enableLegendActions(canvas, chart);
        globalThis.renderCanvasChart(canvas, withLegendState(chart, payload));
      }
      expandedZoom.hidden = false;
      message.hidden = true;
      scheduleNearbyExpandedChartPreload(contextKey, chart);
    } catch (error) {
      canvas.hidden = true;
      message.hidden = false;
      message.textContent = error.message || `Unable to render ${chart.title || 'chart'}.`;
      throw error;
    }
  }
  const currentSlideCommentKey = () => String(prepared?.slides[slideIndex]?.comment_key || prepared?.slides[slideIndex]?.number || slideIndex + 1);
  const currentSlideLegacyCommentKey = () => String(prepared?.slides[slideIndex]?.number || slideIndex + 1);
  const currentSlideComments = viewer => {
    viewer.slide_comments ||= {};
    const key = currentSlideCommentKey();
    const legacyKey = currentSlideLegacyCommentKey();
    if (!pptDesignViewer && !viewer.slide_comments[key] && key !== legacyKey && viewer.slide_comments[legacyKey]) {
      viewer.slide_comments[key] = viewer.slide_comments[legacyKey];
      delete viewer.slide_comments[legacyKey];
    }
    return viewer.slide_comments[key] || [];
  };
  // Comments suggested from the charts of one slide, waiting to be reviewed and added.
  let commentSuggestions = null;
  function renderCommentSuggestions() {
    const box = $('ds-comment-suggestions'), list = $('ds-comments-list');
    if (!box || !list) return;
    const active = Boolean(commentSuggestions && !pptDesignViewer && commentSuggestions.key === currentSlideCommentKey());
    box.hidden = !active;
    list.hidden = active;
    box.replaceChildren();
    if (!active) return;
    const {items, skipped, engine, warning} = commentSuggestions;
    const writer = (commentEngines.engines.find(item => item.id === engine) || {}).label || 'Rules';
    const notes = [items.length
      ? `Written by ${writer} from the figures of the charts of this slide. Untick or edit them, then add them.`
      : 'No comments could be written from the charts of this slide.'];
    if (warning) notes.push(warning);
    if (skipped.length) notes.push(`Charts not read yet: ${skipped.join(', ')}.`);
    const suggestionList = node('ul', undefined, 'ds-comment-suggestion-list');
    items.forEach((item, index) => {
      const row = node('li', undefined, 'ds-comment-suggestion');
      const choose = document.createElement('input'); choose.type = 'checkbox'; choose.checked = true; choose.setAttribute('aria-label', `Add suggested comment ${index + 1}`);
      // A wrapping editor shows the whole sentence, also on phones; a comment stays one line.
      const editor = document.createElement('textarea'); editor.rows = 1; editor.value = item.text; editor.maxLength = 500; editor.setAttribute('aria-label', `Suggested comment ${index + 1}`);
      if (item.chart_title) editor.title = `From ${item.chart_title}`;
      editor.addEventListener('input', () => fitSuggestion(editor));
      editor.addEventListener('keydown', event => { if (event.key === 'Enter') event.preventDefault(); });
      row.append(choose, editor); suggestionList.append(row);
    });
    box.append(suggestionList);
    const actions = node('div', undefined, 'ds-comment-suggestion-actions');
    const add = node('button', 'Add selected comments', 'ds-comment-suggestions-add'); add.type = 'button'; add.disabled = !items.length;
    add.onclick = addSuggestedComments;
    const discard = node('button', 'Discard', 'ds-comment-suggestions-discard'); discard.type = 'button';
    discard.onclick = () => { commentSuggestions = null; renderComments(); };
    actions.append(node('p', notes.join(' '), 'ds-comment-suggestions-note'), add, discard); box.append(actions);
    box.querySelectorAll('textarea').forEach(fitSuggestion);
  }
  const fitSuggestion = editor => { editor.style.height = 'auto'; editor.style.height = `${editor.scrollHeight}px`; };
  const addSuggestedComments = safe(async () => {
    if (!commentSuggestions || !definition || pptDesignViewer) return;
    const chosen = [...$('ds-comment-suggestions').querySelectorAll('.ds-comment-suggestion')]
      .filter(row => row.querySelector('input[type="checkbox"]').checked)
      .map(row => row.querySelector('textarea').value.replace(/\s+/g, ' ').trim()).filter(Boolean);
    if (!chosen.length) throw new Error('Select at least one suggested comment to add.');
    const key = commentSuggestions.key;
    definition.slide_comments ||= {};
    const comments = definition.slide_comments[key] ||= [];
    if (comments.length + chosen.length > 50) throw new Error('A slide can have at most 50 comments.');
    comments.push(...chosen);
    const {engine, model} = commentSuggestions;
    commentSuggestions = null;
    await persistComments({
      generated_slide: key, generated_added: chosen.length, generated_texts: chosen,
      generated_engine: engine || 'rules', generated_model: model || '', token: prepared?.token || '',
    });
    renderComments();
  });
  // A slide has comments only when its layout has them (+ comments down or + comments right), as in the PPT.
  const layoutHasComments = slide => /\bcomments\b/i.test(slide?.layout || '');
  function renderComments() {
    const list = $('ds-comments-list');
    const viewer = viewerDefinition();
    if (!list || !viewer) return;
    renderCommentSuggestions();
    const panel = list.closest('.ds-slide-comments');
    const withArea = layoutHasComments(prepared?.slides?.[slideIndex]);
    if (panel) panel.hidden = !withArea;
    const comments = withArea ? currentSlideComments(viewer) : [];
    panel?.classList.toggle('ds-has-comments', comments.length > 0);
    if (panel && presentation.active) panel.open = presentation.showComments && comments.length > 0;
    list.replaceChildren();
    if (!comments.length) { list.append(node('li', 'No comments for this slide.', 'ds-comments-empty')); return; }
    // Generated comments keep a tag, and say when they were written for another selection (campaigns, filters or CDRs),
    // named alike on every deployment with the same CDRs.
    const meta = (viewer.slide_comment_meta || {})[currentSlideCommentKey()] || {};
    const generated = new Set(meta.generated || []);
    if (generated.size && meta.selection_signature && prepared?.selection_signature && meta.selection_signature !== prepared.selection_signature && !pptDesignViewer) {
      list.append(node('li', 'The generated comments of this slide were written for another selection (campaigns, filters or CDRs): generate them again to bring them up to date.', 'ds-comments-stale'));
    }
    comments.forEach((comment, index) => {
      const item = node('li', undefined, `ds-comment${generated.has(comment) ? ' is-generated' : ''}`);
      if (generated.has(comment)) item.title = `Generated${meta.generated_at ? ` on ${String(meta.generated_at).slice(0, 10)}` : ''}${meta.engine && meta.engine !== 'rules' ? ` with ${meta.engine}` : ''}`;
      const editor = document.createElement('input'); editor.type = 'text'; editor.value = comment; editor.maxLength = 500; editor.setAttribute('aria-label', `Comment ${index + 1}`);
      // The comments are saved in the Design: only who changes it edits them.
      editor.disabled = Boolean(pptDesignViewer) || !designChangeable(activeId);
      let savedComment = comment;
      const saveEdit = safe(async () => {
        const value = editor.value.trim();
        if (value === savedComment || !definition) return;
        const slideComments = viewer.slide_comments[currentSlideCommentKey()];
        if (!slideComments) return;
        slideComments[index] = value;
        await persistComments(); savedComment = value; renderComments();
      });
      editor.addEventListener('change', saveEdit);
      editor.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); editor.blur(); } });
      const remove = node('button', '×', 'ds-comment-remove'); remove.type = 'button'; remove.title = 'Remove comment'; remove.setAttribute('aria-label', 'Remove comment');
      remove.disabled = Boolean(pptDesignViewer) || !designChangeable(activeId);
      remove.onclick = safe(async () => { viewer.slide_comments[currentSlideCommentKey()].splice(index, 1); await persistComments(); renderComments(); });
      item.append(editor, remove); list.append(item);
    });
  }
  async function persistComments(generated = {}) {
    if (pptDesignViewer || !activeId || !definition) return;
    const id = activeId;
    $('ds-comments-status').textContent = 'Saving…';
    const payload = await api(`/${id}/comments`, 'PATCH', {slide_comments: definition.slide_comments || {}, ...generated});
    if (!definition || activeId !== id) return;
    definition.slide_comments = payload.slide_comments;
    definition.slide_comment_meta = payload.slide_comment_meta || {};
    updateSavedDefinition({slide_comments: payload.slide_comments, slide_comment_meta: definition.slide_comment_meta});
    designs[id] = {...designs[id], slide_comments: structuredClone(payload.slide_comments), slide_comment_meta: structuredClone(definition.slide_comment_meta)};
    $('ds-comments-status').textContent = 'Saved';
  }
  function syncPresentationControls() {
    const buttons = [$('ds-presentation'), $('ds-presentation-toggle-viewer')];
    $('ds-viewer').classList.toggle('ds-presentation-active', presentation.active);
    $('ds-viewer').classList.toggle('ds-presentation-comments-enabled', presentation.active && presentation.showComments);
    const action = presentation.active ? (presentation.running ? 'Pause presentation' : 'Resume presentation') : 'Presentation';
    buttons.forEach((button) => {
      button.classList.toggle('is-running', presentation.running);
      button.title = presentation.active ? `${action} (F8) · F7/F9 previous/next slide · Esc stops it` : 'Presentation (F8)';
      button.setAttribute('aria-label', action);
    });
    $('ds-presentation-start').disabled = presentation.active;
    $('ds-presentation-stop').disabled = !presentation.active;
    $('ds-presentation-toggle-viewer').hidden = !presentation.active;
    $('ds-presentation-stop-viewer').hidden = !presentation.active;
  }
  function stopPresentation() {
    clearTimeout(presentationTimer); presentationTimer = 0;
    if (!presentation.active) return;
    presentation.active = false; presentation.running = false; syncPresentationControls();
    const commentsPanel = $('ds-comments-list')?.closest('.ds-slide-comments');
    if (commentsPanel) commentsPanel.open = presentationCommentsWasOpen;
    status('Presentation stopped.');
  }
  function pausePresentation() {
    if (!presentation.active || !presentation.running) return;
    clearTimeout(presentationTimer); presentationTimer = 0;
    presentation.running = false; syncPresentationControls(); status('Presentation paused.');
  }
  function resumePresentation() {
    if (!presentation.active || presentation.running) return;
    presentation.running = true; syncPresentationControls(); schedulePresentationAdvance(); status('Presentation resumed.');
  }
  function schedulePresentationAdvance() {
    clearTimeout(presentationTimer);
    presentationTimer = setTimeout(() => {
      if (!presentation.running || !prepared) return;
      if (slideIndex >= prepared.slides.length - 1) { stopPresentation(); return; }
      slideIndex += 1; renderSlide(); schedulePresentationAdvance();
    }, presentation.delay);
  }
  function startPresentation() {
    if (!prepared?.slides.length) return;
    const requestedDelay = Number($('ds-presentation-delay').value);
    const delaySeconds = Math.max(1, Math.min(300, Number.isFinite(requestedDelay) ? requestedDelay : 5));
    $('ds-presentation-delay').value = String(delaySeconds);
    presentation.delay = delaySeconds * 1000;
    const requestedTransitionDuration = Number($('ds-presentation-transition-duration').value);
    presentation.transitionDuration = Math.max(0.1, Math.min(10, Number.isFinite(requestedTransitionDuration) ? requestedTransitionDuration : 1));
    $('ds-presentation-transition-duration').value = String(presentation.transitionDuration);
    $('ds-viewer').style.setProperty('--ds-presentation-transition-duration', `${presentation.transitionDuration}s`);
    presentation.effect = $('ds-presentation-effect').value;
    presentation.showComments = $('ds-presentation-comments').value === 'yes';
    presentationCommentsWasOpen = Boolean($('ds-comments-list')?.closest('.ds-slide-comments')?.open);
    lastRandomPresentationEffect = '';
    slideIndex = 0;
    presentation.active = true; presentation.running = true; syncPresentationControls(); overlay('ds-presentation-overlay', false); renderSlide();
    $('ds-viewer').querySelector('.ds-viewer-panel')?.focus({preventScroll:true});
    schedulePresentationAdvance(); status(`Presentation started: ${presentation.delay / 1000} seconds per slide, ${presentation.transitionDuration} second transition.`);
  }
  function navigatePresentationSlide(offset) {
    const nextIndex = Math.max(0, Math.min(slideIndex + offset, (prepared?.slides.length || 1) - 1));
    if (nextIndex === slideIndex) return;
    slideIndex = nextIndex; renderSlide();
    if (presentation.running) schedulePresentationAdvance();
  }
  function presentationTransitionEffect() {
    if (presentation.effect !== 'random') return presentation.effect;
    const choices = randomPresentationEffects.filter(effect => effect !== lastRandomPresentationEffect);
    lastRandomPresentationEffect = choices[Math.floor(Math.random() * choices.length)] || 'fade';
    return lastRandomPresentationEffect;
  }
  function resetViewerForDesign() {
    // A new Design can be opened while its server snapshot is still being
    // restored. Never leave the previous Design's title, slide or comments
    // visible during that short wait.
    const viewer = viewerDefinition();
    $('ds-position').textContent = viewer ? `${nrModeLabel(designNrMode(viewer))} · ${viewer.name} · Loading slides` : '';
    $('ds-title').textContent = 'Loading Design…';
    $('ds-subtitle').textContent = '';
    $('ds-viewer-context').replaceChildren();
    $('ds-viewer-context').hidden = true;
    $('ds-slide').replaceChildren(option('', 'Loading slides…'));
    $('ds-slide').disabled = true;
    $('ds-slide').dispatchEvent(new Event('searchable-select:options-updated'));
    $('ds-first').disabled = $('ds-prev').disabled = $('ds-next').disabled = $('ds-last').disabled = true;
    const stage = $('ds-charts');
    stage.classList.remove('ds-positioned', 'ds-structural-stage', 'ds-slide-transition');
    stage.replaceChildren(node('div', 'Loading available PPT charts…', 'ds-empty'));
    $('ds-comments-list').replaceChildren();
    commentSuggestions = null;
    renderCommentSuggestions();
    $('ds-comments-status').textContent = '';
    $('ds-slide-thumbnails').replaceChildren();
    thumbnailsToken = null;
  }
  // The title of the slide in the viewer as on the content slides of the Design PPTs (theme_titles.split_focus): what
  // follows the first " — ", " · " or ": " (or the start of " per ") tells it apart from the next ones and takes the
  // focus style of the colour theme (design_viewer_tokens); the page of the title stays with it.
  function setSlideTitle(text) {
    const value = String(text || '');
    const page = value.match(/(\s*·\s*\d+\s*\/\s*\d+|\s*\(\d+ of \d+\))+\s*$/);
    const body = page ? value.slice(0, page.index) : value;
    const found = [' — ', ' · ', ': '].map((separator) => [body.indexOf(separator), separator]).filter(([position]) => position >= 0)
      .sort((left, right) => left[0] - right[0])[0];
    let heading = value, focus = '';
    if (found) {
      heading = body.slice(0, found[0] + found[1].length);
      focus = body.slice(found[0] + found[1].length) + (page ? page[0] : '');
    } else if (body.includes(' per ')) {
      heading = `${body.slice(0, body.indexOf(' per '))} `;
      focus = body.slice(body.indexOf(' per ') + 1) + (page ? page[0] : '');
    }
    const headingPart = document.createElement('span');
    headingPart.className = 'ds-title-heading';
    headingPart.textContent = heading;
    $('ds-title').replaceChildren(headingPart);
    if (focus) {
      const focusPart = document.createElement('span');
      focusPart.className = 'ds-title-focus';
      focusPart.textContent = focus;
      $('ds-title').append(focusPart);
    }
  }
  // The slides of the Design at the left of the viewer, as in the presentations of the Help: each slide in small, its
  // charts drawn once calculated and only when in sight (the covers and transitions as in the viewer), with its number and
  // title; the slide shown is marked and choosing one shows it.
  let thumbnailsToken = null;
  const thumbnailObserver = 'IntersectionObserver' in window ? new IntersectionObserver(entries => entries.forEach(entry => {
    if (!entry.isIntersecting) return;
    thumbnailObserver.unobserve(entry.target);
    drawSlideThumbnail(entry.target);
  }), {root: $('ds-slide-thumbnails'), rootMargin: '240px 0px'}) : null;
  function drawSlideThumbnail(item) {
    const slide = prepared?.slides[Number(item.dataset.slideIndex)];
    if (slide) drawThumbnailFrame(item.querySelector('.ds-slide-thumbnail-frame'), slide);
  }
  // A slide in small inside its frame: its charts once calculated, its text boxes and pictures, or its cover.
  function drawThumbnailFrame(frame, slide) {
    const token = prepared.token;
    frame.replaceChildren();
    if (!slide.charts.length) { structuralDesign(frame, slide); return; }
    const {cards, layout} = slideCards(slide);
    const gridSize = /^Title \+ (\d+) rows \+ (\d+) columns/i.exec(layout);
    const compactTitles = Boolean(gridSize && (Number(gridSize[1]) >= 3 || Number(gridSize[2]) >= 4));
    const columns = Math.max(1, Math.ceil(Math.sqrt(cards.length))), rows = Math.max(1, Math.ceil(cards.length / columns));
    cards.forEach(({chart, position}, index) => {
      // Cards without a place in the template share the slide in a grid.
      const [left, top, width, height] = position || [(index % columns) * 100 / columns + 1, Math.floor(index / columns) * 100 / rows + 1, 100 / columns - 2, 100 / rows - 2];
      const box = node('span', undefined, 'ds-slide-thumbnail-chart');
      Object.assign(box.style, {left: `${left}%`, top: `${top}%`, width: `${width}%`, height: `${height}%`});
      frame.append(box);
      if (['text', 'image', 'draft'].includes(chart.kind)) { box.classList.add('is-element'); box.append(slideElementContent(chart)); return; }
      if (!chart.available) return;
      loadChartPayload(chart, 'low').then(payload => {
        if (!box.isConnected || prepared?.token !== token) return;
        const canvas = document.createElement('canvas');
        canvas.setAttribute('aria-hidden', 'true');
        box.append(canvas);
        requestAnimationFrame(() => {
          try { globalThis.renderCanvasChart(canvas, {...withLegendState(chart, payload), ...(compactTitles ? {hide_title: true} : {})}); }
          catch (_error) { canvas.remove(); }
        });
      }).catch(() => undefined);
    });
  }
  function renderSlideThumbnails() {
    const nav = $('ds-slide-thumbnails');
    if (!nav) return;
    // While designing, the Designer lists the slides being edited itself (designer.js).
    if ($('ds-viewer').classList.contains('ds-designing')) { thumbnailsToken = null; return; }
    if (!prepared?.slides.length) { nav.replaceChildren(); thumbnailsToken = null; return; }
    if (thumbnailsToken !== prepared.token || nav.childElementCount !== prepared.slides.length) {
      thumbnailsToken = prepared.token;
      nav.replaceChildren(...prepared.slides.map((slide, index) => {
        const item = node('button', undefined, 'ds-slide-thumbnail');
        item.type = 'button';
        item.dataset.slideIndex = String(index);
        item.title = `Slide ${slide.number}: ${slideName(slide)}`;
        const caption = node('span', undefined, 'ds-slide-thumbnail-caption');
        caption.append(node('b', String(slide.number)), document.createTextNode(slideName(slide)));
        item.append(node('span', undefined, 'ds-slide-thumbnail-frame'), caption);
        item.onclick = () => { stopPresentation(); slideIndex = index; renderSlide(); };
        if (thumbnailObserver) thumbnailObserver.observe(item); else drawSlideThumbnail(item);
        return item;
      }));
    }
    nav.querySelectorAll('.ds-slide-thumbnail').forEach(item => {
      const current = Number(item.dataset.slideIndex) === slideIndex;
      item.classList.toggle('is-current', current);
      if (current) item.setAttribute('aria-current', 'true'); else item.removeAttribute('aria-current');
    });
    // The focus of the keyboard follows the slide shown, so no other slide of the list looks chosen.
    if (nav.contains(document.activeElement) && !document.activeElement.classList.contains('is-current')) nav.querySelector('.is-current')?.focus({preventScroll: true});
    // The slide shown stays in sight in the list, which scrolls by itself only.
    const current = nav.querySelector('.is-current');
    if (current && nav.clientHeight) {
      const box = current.getBoundingClientRect(), view = nav.getBoundingClientRect();
      if (box.top < view.top) nav.scrollTop -= view.top - box.top;
      else if (box.bottom > view.bottom) nav.scrollTop += box.bottom - view.bottom;
    }
  }
  // The content of a text box (Markdown, as the tickets and NQ write it: rich_text.js) or of a picture of a slide set.
  function slideElementContent(chart) {
    const content = chart.content || {};
    // A chart still being built (a new chart): its empty place, until its shelves can draw it.
    if (chart.kind === 'draft') {
      const frame = node('div', undefined, 'ds-element-draft');
      frame.append(node('strong', chart.title || 'New chart'), node('span', 'Drop fields on its shelves, or choose its Chart Type.', 'ds-element-empty'));
      return frame;
    }
    if (chart.kind === 'image') {
      const frame = node('div', undefined, 'ds-element-image');
      if (content.url) {
        const image = document.createElement('img');
        image.src = content.url; image.alt = chart.title || 'Picture';
        image.style.objectFit = content.fit === 'cover' ? 'cover' : 'contain';
        frame.append(image);
      } else frame.append(node('span', 'Choose its picture in the panel of the Designer.', 'ds-element-empty ds-element-empty-picture'));
      return frame;
    }
    const text = node('div', undefined, 'ds-element-text');
    text.dataset.size = String(content.size || 'medium').toLowerCase();
    text.style.textAlign = ['left', 'center', 'right'].includes(content.align) ? content.align : 'left';
    if (content.colour) text.style.color = content.colour;
    if (window.RichText && content.text) window.RichText.renderInto(text, String(content.text));
    else text.textContent = content.text || '';
    if (!content.text) text.append(node('span', 'Empty text box.', 'ds-element-empty'));
    return text;
  }
  // How long opening a Design took, recorded once in App Events (design_opened): the cache lookup, until it was
  // prepared, and until the charts of the slide it opened on were drawn, from the moment it was opened (openingTimes).
  // The lookup request also tells how long it waited in the browser for a free connection, and then for the server.
  function recordOpening(visibleLoads) {
    const times = openingTimes;
    if (!times || times.id !== activeId || times.prepared === undefined || times.sent) return;
    times.sent = true;
    const slide = slideIndex + 1;
    void Promise.allSettled(visibleLoads).then(() => {
      const seconds = value => Number.isFinite(value) ? value / 1000 : null;
      const lookup = times.lookupStarted === undefined ? undefined : performance.getEntriesByType('resource').findLast(entry =>
        entry.name.includes(`/api/ppt-designer/prefetched/${encodeURIComponent(times.id)}`) && entry.startTime >= times.lookupStarted - 1);
      return api(`/opened/${encodeURIComponent(times.id)}`, 'POST', {
        before_lookup_seconds: seconds(times.lookupStarted === undefined ? undefined : times.lookupStarted - times.started),
        lookup_seconds: seconds(times.lookup), prepared_seconds: seconds(times.prepared),
        lookup_browser_wait_seconds: seconds(lookup?.requestStart ? lookup.requestStart - lookup.startTime : undefined),
        lookup_server_seconds: seconds(lookup?.requestStart ? lookup.responseStart - lookup.requestStart : undefined),
        slide_seconds: seconds(performance.now() - times.started), restored: Boolean(times.restored), slide, charts: visibleLoads.length,
      });
    }).catch(() => undefined);
  }
  function renderSlide() {
    if (!prepared) return; slideIndex = Math.max(0,Math.min(slideIndex,prepared.slides.length-1));
    closeLegendMenu();
    const slide = prepared.slides[slideIndex]; if (!slide) return;
    const preloadToken = prepared.token;
    const preloadOrigin = slideIndex;
    const visibleLoads = [];
    setSlideTitle(slideName(slide, `Design ${slide.number}`)); $('ds-subtitle').textContent = slide.subtitle;
    renderViewerContext();
    const viewer = viewerDefinition();
    $('ds-position').textContent = `${nrModeLabel(designNrMode(viewer))} · ${viewer?.name || 'Design'} · Slide ${slideIndex+1} / ${prepared.slides.length}`;
    $('ds-slide').replaceChildren(...prepared.slides.map((item, index) => {
      const title = slideName(item);
      const subtitle = String(item.subtitle || '').trim();
      const choice = option(String(index), `${item.number} · ${title}${subtitle ? ` ● ${subtitle}` : ''}`);
      choice.dataset.slideNumber = String(item.number);
      choice.dataset.slideTitle = title;
      choice.dataset.slideSubtitle = subtitle;
      return choice;
    }));
    $('ds-slide').disabled = false;
    $('ds-slide').value = String(slideIndex);
    $('ds-slide').dispatchEvent(new Event('searchable-select:options-updated'));
    $('ds-first').disabled = $('ds-prev').disabled = slideIndex === 0;
    $('ds-next').disabled = $('ds-last').disabled = slideIndex === prepared.slides.length - 1;
    $('ds-slide-content').classList.toggle('ds-comments-right', /\bcomments\s+right\b/i.test(slide.layout || ''));
    const {cards, layout: cardLayout, hiddenBy} = slideCards(slide);
    renderedSlideCards = slideCardsSignature(slide);
    syncHiddenValuesButton();
    const stage = $('ds-charts'); stage.classList.remove('ds-slide-transition'); stage.replaceChildren(); stage.classList.toggle('ds-positioned',cards.length > 0 && cards.every(card=>card.position)); stage.classList.toggle('ds-structural-stage', !slide.charts.length);
    if (!slide.charts.length) structuralDesign(stage, slide);
    else if (!cards.length) {
      // Every dynamic card is hidden: the PPT export leaves this slide out.
      const notice = node('div', undefined, 'ds-hidden-slide-notice');
      notice.append(node('p', `Every chart on this slide is hidden (${hiddenBy.join(', ')}). The PPT export leaves this slide out.`));
      const show = node('button', 'Show hidden values', 'btn ds-hidden-slide-show'); show.type = 'button';
      show.onclick = () => setDesignLegendStates(new Map(hiddenBy.map(label => [label, false])));
      notice.append(show); stage.append(notice);
    }
    // Grids with 3+ rows or 4+ columns (manifests prepared earlier carry only the layout name).
    const gridSize = /^Title \+ (\d+) rows \+ (\d+) columns/i.exec(cardLayout);
    const compactTitles = (cardLayout === (slide.layout || '') ? slide.compact_titles : undefined) ?? Boolean(gridSize && (Number(gridSize[1]) >= 3 || Number(gridSize[2]) >= 4));
    for (const {chart, position} of cards) {
      const card = node('article',undefined,'ds-chart'); card.setAttribute('aria-label',chart.title); card.tabIndex = 0;
      card.dataset.chartIndex = String(chart.index); card.dataset.elementId = chart.element || '';
      const brand = designViewerBrand('ds-chart-brand'); card.append(brand);
      if (compactTitles) {
        // Small grid cells: a readable title above a title-less chart.
        card.classList.add('ds-chart-compact');
        const heading = node('div', undefined, 'ds-chart-cell-title');
        heading.title = chart.title || '';
        if (chart.title_label) heading.append(node('strong', chart.title_label), document.createTextNode(' · '));
        heading.append(document.createTextNode(chart.title_base || chart.title || ''));
        card.append(heading);
      }
      let renderedPayload = null;
      if (position) {
        const [left,top,width,height] = position;
        Object.assign(card.style,{left:`${left}%`,top:`${top}%`,width:`${width}%`,height:`${height}%`});
        card.style.setProperty('--ds-chart-left', `${left}%`);
        card.style.setProperty('--ds-chart-top', `${top}%`);
        card.style.setProperty('--ds-chart-width', `${width}%`);
        card.style.setProperty('--ds-chart-height', `${height}%`);
      }
      // A text box, a picture or a chart still being built of a Design slide set: its content, no chart.
      if (['text', 'image', 'draft'].includes(chart.kind)) {
        card.classList.add('ds-element-card', `ds-element-${chart.kind}`);
        card.replaceChildren(slideElementContent(chart));
        stage.append(card);
        continue;
      }
      const message = node('div',`Rendering ${chart.title || 'chart'}…`,'ds-chart-message'); card.append(message);
      // NSA & SA: a field only the CDRs of one NR Mode have leaves the chart without samples of the other one.
      if (chart.nr_mode_note) { const note = node('div', chart.nr_mode_note, 'ds-chart-nr-mode-note'); note.title = chart.nr_mode_note; card.append(note); }
      const canvas = document.createElement('canvas'); canvas.setAttribute('role', 'img'); canvas.setAttribute('aria-label', chart.title); canvas.hidden = true; card.append(canvas);
      canvas.addEventListener('designchartlayout', event => {
        const top = Number(event.detail?.titleTop);
        const height = Number(event.detail?.titleHeight);
        if (Number.isFinite(top) && Number.isFinite(height)) brand.style.top = `${top + height / 2}px`;
      });
      const zoom = chartZoomControls(canvas); card.append(zoom);
      const panButtons = Object.fromEntries(chartPanDirections.map(direction => [
        direction, createChartPanButton(direction, `ds-chart-pan-button ds-chart-pan-${direction}`),
      ]));
      Object.values(panButtons).forEach(button => card.append(button));
      bindChartPanControls(canvas, panButtons);
      const paint = payload => {
        renderedPayload = payload;
        canvas.hidden = false;
        requestAnimationFrame(() => {
          enableLegendActions(canvas, chart);
          const legendPayload = withLegendState(chart, payload);
          try { globalThis.renderCanvasChart(canvas, compactTitles ? {...legendPayload, hide_title: true} : legendPayload); zoom.hidden = false; message.remove(); }
          catch (error) { canvas.hidden = true; message.textContent = error.message || `Unable to render ${chart.title || 'chart'}.`; }
        });
      };
      if (chart.available) {
        const token = prepared.token;
        const chartLoad = loadChartPayload(chart);
        visibleLoads.push(chartLoad);
        chartLoad.then(payload => {
          if (!card.isConnected || prepared?.token !== token) return;
          paint(payload);
        }).catch(error => {
          if (prepared?.token === token) message.textContent = error.message || `Unable to render ${chart.title || 'chart'}.`;
        });
      } else message.textContent = chart.unavailable || (chart.source
        ? `No CDR ${chart.source[0].toUpperCase()}${chart.source.slice(1)} dataset has been selected for this chart.`
        : 'No compatible CDR dataset has been selected for this chart.');
      // While designing, Refresh chart works the model of this chart out again from its CDRs and draws it again, without
      // refreshing the whole Design.
      const refresh = node('button', '', 'ds-chart-refresh'); refresh.type = 'button'; refresh.title = 'Refresh chart'; refresh.setAttribute('aria-label', 'Refresh chart');
      refresh.disabled = !chart.available || Boolean(pptDesignViewer);
      refresh.onclick = safe(async event => {
        event.stopPropagation();
        const token = prepared.token, url = chartPayloadUrl(chart);
        refresh.disabled = true; card.classList.add('is-refreshing'); refresh.setAttribute('aria-busy', 'true');
        status(`Rendering ${chart.title || 'chart'} again…`);
        try {
          const payload = await api(`/chart/${encodeURIComponent(token)}/${chart.index}/refresh`, 'POST');
          if (!card.isConnected || prepared?.token !== token) return;
          chartPayloads.delete(url); renderedChartPayloads.set(url, payload);
          paint(payload);
          status(`${chart.title || 'Chart'} was rendered again.`);
        } finally { refresh.disabled = false; card.classList.remove('is-refreshing'); refresh.setAttribute('aria-busy', 'false'); }
      });
      const data = node('button','', 'ds-chart-data'); data.type = 'button'; data.title = 'View dataset'; data.setAttribute('aria-label', 'View dataset'); data.disabled = !chart.available || (Boolean(pptDesignViewer) && !chart.data_url); data.onclick = safe(async () => { await openChartDataset(chart); });
      const expand = node('button', '', 'ds-chart-expand'); expand.type = 'button'; expand.title = 'Expand chart'; expand.setAttribute('aria-label', 'Expand chart'); expand.disabled = !chart.available; expand.onclick = safe(async event => { event.stopPropagation(); await openExpandedChart(chart, renderedPayload, pptDesignViewer ? 'ppt' : 'design'); });
      if (chart.available) card.title = 'Double-click to enlarge · Ctrl/Cmd + wheel to zoom · drag a rectangle to zoom into it';
      card.ondblclick = safe(async event => {
        if (!chart.available || event.target.closest('button, a, input, select, label')) return;
        await openExpandedChart(chart, renderedPayload, pptDesignViewer ? 'ppt' : 'design');
      });
      const controls = node('div', undefined, 'ds-chart-controls'); controls.append(refresh, data, expand, zoom); card.append(controls);
      let hideTimer;
      let touchControlsTimer;
      const showControls = () => { clearTimeout(hideTimer); hideTimer = null; card.classList.add('ds-hover'); };
      const hideControls = () => { if (!hideTimer) hideTimer = setTimeout(() => { card.classList.remove('ds-hover'); hideTimer = null; }, 500); };
      card.onpointerenter = showControls;
      card.onpointerleave = hideControls;
      card.onfocusin = showControls;
      card.onfocusout = () => { if (!card.contains(document.activeElement)) hideControls(); };
      card.addEventListener('pointerdown', event => {
        if (event.pointerType !== 'touch') return;
        clearTimeout(touchControlsTimer);
        card.classList.add('ds-touch-controls-visible');
        touchControlsTimer = setTimeout(() => {
          card.classList.remove('ds-touch-controls-visible');
          touchControlsTimer = null;
        }, 3000);
      });
      stage.append(card);
    }
    if (presentation.active) { stage.dataset.presentationEffect = presentationTransitionEffect(); void stage.offsetWidth; stage.classList.add('ds-slide-transition'); }
    renderComments();
    renderSlideThumbnails();
    scheduleNearbySlidePreload(preloadToken, preloadOrigin, visibleLoads);
    recordOpening(visibleLoads);
    document.dispatchEvent(new CustomEvent('ds:slide-rendered', {detail: {slideIndex, slide, stage}}));
  }
  // As in the presentations of the Help, the wheel over the slide goes through the slides, one per turn of the wheel or
  // swipe of the touchpad; with Ctrl or Cmd (or a pinch of the touchpad, which comes with Ctrl) it zooms the chart under
  // the pointer, at the pointer.
  let wheelTravel = 0;
  let wheelTurnedAt = 0;
  $('ds-charts').addEventListener('wheel', event => {
    // Over Chart Type, open on the slide, the wheel scrolls its chart types.
    if (event.target.closest?.('.ds-design-types')) { if (event.ctrlKey || event.metaKey) event.preventDefault(); return; }
    if (!prepared?.slides.length) return;
    event.preventDefault();
    if (event.ctrlKey || event.metaKey) {
      const canvas = event.target.closest?.('.ds-chart')?.querySelector('canvas:not([hidden])');
      if (canvas && globalThis.zoomCanvasChartAt) {
        globalThis.zoomCanvasChartAt(canvas, (globalThis.getCanvasChartZoom?.(canvas) || 1) * Math.exp(-event.deltaY * 0.0015), event.clientX, event.clientY);
      }
      return;
    }
    const now = Date.now();
    if (now - wheelTurnedAt < 350) return;
    wheelTravel = Math.sign(wheelTravel) === Math.sign(event.deltaY) ? wheelTravel + event.deltaY : event.deltaY;
    if (Math.abs(wheelTravel) < 40) return;
    const step = Math.sign(wheelTravel);
    wheelTravel = 0;
    wheelTurnedAt = now;
    if (step < 0 ? slideIndex <= 0 : slideIndex >= prepared.slides.length - 1) return;
    if (presentation.active) navigatePresentationSlide(step);
    else { slideIndex += step; renderSlide(); }
  }, {passive: false});
  bind('ds-first',()=>{ stopPresentation(); slideIndex = 0; renderSlide(); });
  bind('ds-prev',()=>{ stopPresentation(); slideIndex--; renderSlide(); });
  bind('ds-next',()=>{ stopPresentation(); slideIndex++; renderSlide(); });
  bind('ds-last',()=>{ stopPresentation(); slideIndex = Math.max(0, (prepared?.slides.length || 1) - 1); renderSlide(); });
  const bindHorizontalSwipe = (host, {previous, next, blocked = () => false}) => {
    let gesture = null;
    const reset = () => { gesture = null; };
    host.addEventListener('pointerdown', event => {
      if (event.pointerType !== 'touch' || !event.isPrimary || blocked()) return;
      if (event.target.closest('button,a,input,select,textarea,summary,[contenteditable="true"],.multiselect-menu')) return;
      const canvas = event.target.closest('canvas');
      if (canvas && Number(globalThis.getCanvasChartZoom?.(canvas) || 1) > 1) return;
      gesture = {pointerId: event.pointerId, x: event.clientX, y: event.clientY, time: performance.now()};
    });
    host.addEventListener('pointerup', event => {
      if (!gesture || event.pointerId !== gesture.pointerId) return;
      const current = gesture;
      reset();
      const horizontal = event.clientX - current.x;
      const vertical = event.clientY - current.y;
      if (performance.now() - current.time > 900 || Math.abs(horizontal) < 56 || Math.abs(horizontal) < Math.abs(vertical) * 1.35) return;
      event.preventDefault();
      if (horizontal < 0) next();
      else previous();
    });
    host.addEventListener('pointercancel', reset);
  };
  bindHorizontalSwipe($('ds-viewer'), {
    blocked: () => $('ds-viewer').hidden || !prepared?.slides?.length,
    previous: () => {
      if (slideIndex <= 0) return;
      if (presentation.active) navigatePresentationSlide(-1);
      else { slideIndex -= 1; renderSlide(); }
    },
    next: () => {
      if (slideIndex >= (prepared?.slides.length || 1) - 1) return;
      if (presentation.active) navigatePresentationSlide(1);
      else { slideIndex += 1; renderSlide(); }
    },
  });
  bindHorizontalSwipe($('ds-chart-expanded-overlay'), {
    blocked: () => $('ds-chart-expanded-overlay').hidden || !expandedChart,
    previous: () => void safe(() => navigateExpandedChart(expandedCharts().findIndex(chart => chart.index === expandedChart?.index) - 1))(),
    next: () => void safe(() => navigateExpandedChart(expandedCharts().findIndex(chart => chart.index === expandedChart?.index) + 1))(),
  });
  $('ds-slide').onchange = () => { stopPresentation(); slideIndex = Number($('ds-slide').value); renderSlide(); };
  bind('ds-comment-add', async () => { const input = $('ds-comment-input'), comment = input.value.trim(); if (!comment || !definition || pptDesignViewer) return; const key = currentSlideCommentKey(); definition.slide_comments ||= {}; const comments = definition.slide_comments[key] ||= []; if (comments.length >= 50) throw new Error('A slide can have at most 50 comments.'); comments.push(comment); input.value = ''; await persistComments(); renderComments(); });
  $('ds-comment-input').addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); $('ds-comment-add').click(); } });
  // The writers Super Admin enabled (Rules and Kiro CLI or Claude): the menu of the comment tools offers the choice only
  // when there is one to make, and the tooltips of the generate buttons name the writer.
  let commentEngines = {engines: [{id: 'rules', label: 'Rules'}], default: 'rules', kiro_brief: false};
  let selectedCommentEngine = 'rules';
  const commentEngine = () => (commentEngines.engines.length < 2 ? '' : selectedCommentEngine);
  const syncCommentWriters = () => {
    const writer = (commentEngines.engines.find(item => item.id === selectedCommentEngine) || {}).label || 'Rules';
    const suffix = commentEngines.engines.length < 2 ? '' : ` (writer: ${writer})`;
    for (const [id, text] of [['ds-comment-generate', 'Generate comments for this slide'], ['ds-comment-generate-all', 'Generate comments for all slides']]) {
      $(id).title = text + suffix;
      $(id).setAttribute('aria-label', text + suffix);
    }
    $('ds-comment-writers').querySelectorAll('[role=menuitemradio]').forEach(item => item.setAttribute('aria-checked', String(item.dataset.engine === selectedCommentEngine)));
  };
  const loadCommentEngines = async () => {
    try { commentEngines = await api('/comment-engines'); } catch (_error) { return; }
    selectedCommentEngine = commentEngines.default;
    const writers = $('ds-comment-writers');
    writers.replaceChildren(node('span', 'Comment writer', 'ds-comment-menu-label'), ...commentEngines.engines.map(item => {
      const option = node('button', item.label);
      Object.assign(option, {type: 'button'});
      option.setAttribute('role', 'menuitemradio');
      option.dataset.engine = item.id;
      option.addEventListener('click', () => { selectedCommentEngine = item.id; syncCommentWriters(); closeCommentMenu(); });
      return option;
    }));
    writers.hidden = commentEngines.engines.length < 2;
    syncCommentWriters();
    syncKiroBriefControls();
  };
  void loadCommentEngines();
  // The menu of the comment tools (writer and Kiro brief) opens above its button and closes on a choice, Escape or a
  // click outside it.
  function closeCommentMenu() {
    $('ds-comment-menu').hidden = true;
    $('ds-comment-menu-toggle').setAttribute('aria-expanded', 'false');
  }
  bind('ds-comment-menu-toggle', () => {
    const menu = $('ds-comment-menu'), open = menu.hidden;
    menu.hidden = !open;
    $('ds-comment-menu-toggle').setAttribute('aria-expanded', String(open));
    if (open) menu.querySelector('button:not([hidden])')?.focus();
  });
  document.addEventListener('pointerdown', event => { if (!$('ds-comment-menu').hidden && !event.target.closest('.ds-comment-menu-wrap')) closeCommentMenu(); });
  $('ds-comment-menu').addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    event.stopPropagation();
    closeCommentMenu();
    $('ds-comment-menu-toggle').focus();
  });
  // The charts a slide shows (a dynamic grid can hide cards), each with the legend items hidden and shown on it.
  const commentCharts = slide => (slide.charts || []).filter(chart => chart.available && !dynamicCardHiddenBy(chart).length)
    .map(chart => ({index: chart.index, ...chartLegendLists(chart)}));
  // Comments written on several slides (Generate all slides, Import Kiro comments): the Design takes them and the
  // user reads what was written.
  const applyWrittenComments = (id, result, total, title) => {
    if (activeId === id && definition) {
      definition.slide_comments = result.slide_comments || {};
      definition.slide_comment_meta = result.slide_comment_meta || {};
      updateSavedDefinition({slide_comments: definition.slide_comments, slide_comment_meta: definition.slide_comment_meta});
      designs[id] = {...designs[id], slide_comments: structuredClone(definition.slide_comments), slide_comment_meta: structuredClone(definition.slide_comment_meta)};
      commentSuggestions = null;
      renderComments();
    }
    const parts = [`Comments written on ${result.written || 0} of ${result.slides || total} slides.`];
    if (result.kept) parts.push(`${result.kept} kept the comments they had.`);
    if (result.empty) parts.push(`${result.empty} had nothing to comment on.`);
    if (result.left_out) parts.push(`${result.left_out} comment(s) left out: their figures are not in the charts.`);
    (result.warnings || []).forEach(warning => parts.push(warning));
    window.showInfoDialog?.(parts.join(' '), {title});
  };
  const askCommentMode = async (title, message) => ({confirm: 'empty', secondary: 'generated', tertiary: 'all'}[await window.showConfirmDialog(message,
    {title, confirmLabel: 'Only Slides Without Comments', secondaryLabel: 'Replace Generated Comments', tertiaryLabel: 'Replace Every Comment', cancelLabel: 'Cancel', wideActions: true})]);
  const followCommentJob = async (job, label) => {
    const jobId = job.job_id, state = $('ds-comments-status');
    while (job.state === 'processing') {
      state.textContent = `${label}: slide ${job.done || 0} of ${job.total || 0}…`;
      await new Promise(resolve => window.setTimeout(resolve, 1200));
      job = await api(`/comment-jobs/${jobId}`);
    }
    state.textContent = '';
    return job;
  };
  // The Kiro Brief (when Super Admin enables it): the facts of every slide for Kiro IDE, and its comments imported back.
  function syncKiroBriefControls() {
    const enabled = Boolean(commentEngines.kiro_brief) && !pptDesignViewer;
    $('ds-comment-kiro-actions').hidden = !enabled;
    $('ds-comment-menu-toggle').hidden = !enabled && commentEngines.engines.length < 2;
  }
  bind('ds-comment-kiro-brief', async () => {
    if (!definition || pptDesignViewer || !activeId || !prepared?.token) return;
    const id = activeId, button = $('ds-comment-kiro-brief');
    closeCommentMenu();
    const slides = (prepared.slides || []).filter(slide => !slide.structural_type && layoutHasComments(slide)).map(slide => ({number: slide.number, charts: commentCharts(slide)}));
    if (!slides.length) throw new Error('No slide of this Design has a layout with comments.');
    button.disabled = true;
    try {
      const job = await followCommentJob(await api(`/${id}/comments/kiro-brief`, 'POST', {token: prepared.token, slides}), 'Preparing the Kiro brief');
      window.location.href = `/api/ppt-designer/comment-briefs/${job.result.brief_id}.zip`;
    } finally {
      button.disabled = Boolean(pptDesignViewer);
    }
  });
  bind('ds-comment-kiro-import', () => { closeCommentMenu(); $('ds-comment-kiro-files').click(); });
  $('ds-comment-kiro-files').addEventListener('change', safe(async event => {
    const input = event.target, files = [...input.files];
    input.value = '';
    if (!files.length || !definition || pptDesignViewer || !activeId) return;
    const mode = await askCommentMode('Import Kiro comments', 'Write the comments Kiro wrote from the Kiro brief (only those whose figures are in the charts). Which comments should they replace?');
    if (!mode) return;
    const id = activeId, body = new FormData();
    files.forEach(file => body.append('files', file));
    body.append('mode', mode);
    $('ds-comments-status').textContent = 'Importing Kiro comments…';
    try {
      const response = await fetch(`/api/ppt-designer/${encodeURIComponent(id)}/comments/kiro-import`, {method: 'POST', body, credentials: 'same-origin'});
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.detail || `Import failed (${response.status}).`);
      applyWrittenComments(id, result, result.slides || 0, 'Import Kiro comments');
    } finally {
      $('ds-comments-status').textContent = '';
    }
  }));
  // Writes the comments of every slide in a background job, on the slides without comments, in place of the generated
  // ones or in place of every comment, and follows its progress.
  bind('ds-comment-generate-all', async () => {
    if (!definition || pptDesignViewer || !activeId || !prepared?.token) return;
    const mode = await askCommentMode('Generate comments for all slides',
      'Write the comments of every slide of this Design from the figures of its charts. Which comments should they replace?');
    if (!mode) return;
    const slides = (prepared.slides || []).filter(slide => !slide.structural_type && layoutHasComments(slide)).map(slide => ({number: slide.number, charts: commentCharts(slide)}));
    if (!slides.length) throw new Error('No slide of this Design has a layout with comments.');
    const id = activeId, button = $('ds-comment-generate-all');
    button.disabled = true;
    try {
      const job = await followCommentJob(await api(`/${id}/comments/generate-all`, 'POST', {token: prepared.token, mode, slides, engine: commentEngine()}),
        'Generating comments');
      applyWrittenComments(id, job.result || {}, slides.length, 'Generate comments for all slides');
    } finally {
      button.disabled = Boolean(pptDesignViewer);
      $('ds-comments-status').textContent = '';
    }
  });
  // Suggests the comments of the open slide from the charts it shows (with their hidden legend items); nothing is saved
  // until the suggestions are added.
  bind('ds-comment-generate', async () => {
    const slide = prepared?.slides?.[slideIndex];
    if (!definition || pptDesignViewer || !activeId || !prepared?.token || !slide) return;
    if (!layoutHasComments(slide)) throw new Error('The layout of this slide has no comments: choose a layout with comments to write them.');
    const charts = commentCharts(slide);
    if (!charts.length) throw new Error('This slide has no charts to write comments from.');
    const key = currentSlideCommentKey(), id = activeId, button = $('ds-comment-generate'), state = $('ds-comments-status');
    button.disabled = true;
    state.textContent = 'Generating comments…';
    try {
      const payload = await api(`/${id}/comments/generate`, 'POST', {token: prepared.token, slide: slide.number, charts, engine: commentEngine()});
      if (activeId !== id || currentSlideCommentKey() !== key) return;
      commentSuggestions = {key, items: payload.suggestions || [], skipped: payload.skipped || [], engine: payload.engine, model: payload.model || '', warning: payload.warning || ''};
      const panel = $('ds-comments-list').closest('.ds-slide-comments');
      if (panel) panel.open = true;
      renderComments();
    } finally {
      button.disabled = Boolean(pptDesignViewer);
      if (state.textContent === 'Generating comments…') state.textContent = '';
    }
  });
  const togglePresentation = () => {
    if (!presentation.active) overlay('ds-presentation-overlay', true);
    else if (presentation.running) pausePresentation();
    else resumePresentation();
  };
  bind('ds-presentation', togglePresentation);
  bind('ds-presentation-toggle-viewer', togglePresentation);
  bind('ds-presentation-close', () => overlay('ds-presentation-overlay', false));
  $('ds-presentation-effect').addEventListener('change', event => {
    try { localStorage.setItem(presentationEffectStorageKey, event.target.value); } catch (_) { /* Local storage is optional. */ }
  });
  bind('ds-presentation-start', startPresentation);
  bind('ds-presentation-stop', stopPresentation);
  bind('ds-presentation-stop-viewer', stopPresentation);
  bind('ds-floating-filters', () => openFloatingFilters());
  bind('ds-filter-close', closeFilters);
  bind('ds-filter-close-action', closeFilters);
  const closeOnOutsidePointer = (id, close) => {
    const host = $(id);
    host.addEventListener('pointerdown', event => {
      const dialog = host.querySelector('[role=dialog]');
      if (dialog?.contains(event.target)) return;
      event.preventDefault();
      void close();
    });
  };
  closeOnOutsidePointer('ds-filter-overlay', closeFilters);
  closeOnOutsidePointer('ds-ppt-filter-overlay', closeDesignPptFilters);
  closeOnOutsidePointer('ds-editor-overlay', closeTemplateEditor);
  closeOnOutsidePointer('ds-data-overlay', () => overlay('ds-data-overlay', false));
  closeOnOutsidePointer('ds-presentation-overlay', () => overlay('ds-presentation-overlay', false));
  bind('ds-viewer-close', async () => {
    stopPresentation();
    slidePreloadRequest += 1;
    expandedChartPreloadRequest += 1;
    if (!$('ds-chart-expanded-overlay').hidden) expandedChartOverlay(false);
    if (!$('ds-filter-overlay').hidden && !await closeFilters()) return;
    const closingPptSnapshot = Boolean(pptDesignViewer);
    overlay('ds-viewer', false);
    pptDesignViewer = null;
    if (closingPptSnapshot) { prepared = null; chartPayloads.clear(); renderedChartPayloads.clear(); }
    syncPptDesignViewerControls();
    // What changed in the viewer (the Designer, the comments) shows in the table it goes back to.
    if (!closingPptSnapshot) void api().then(loaded => { for (const [id, item] of Object.entries(loaded)) noteDesignUpdate(id, item); library(); }).catch(() => {});
  });
  const designDataRequest = async (request) => {
    const parameters = new URLSearchParams({page: String(request.page || 0)});
    const encodedFilters = JSON.stringify(request.column_filters || {});
    if (encodedFilters !== '{}') parameters.set('column_filters', encodedFilters);
    if (request.filter_column) parameters.set('filter_column', request.filter_column);
    const downloadParameters = new URLSearchParams({download: 'true'});
    if (encodedFilters !== '{}') downloadParameters.set('column_filters', encodedFilters);
    $('ds-data-download').href = `/api/ppt-designer${dataEndpoint}?${downloadParameters}`;
    return api(`${dataEndpoint}?${parameters}`);
  };
  async function renderData() {
    const token = dataToken;
    const endpoint = dataEndpoint;
    const payload = await designDataRequest({page: 0, column_filters: {}});
    if (token !== dataToken || endpoint !== dataEndpoint) return;
    window.createUnifiedDatasetViewer({
      host: $('ds-data-table'),
      payload,
      requestPage: designDataRequest,
      exportControl: $('ds-data-download'),
    });
  }
  bind('ds-data-close', () => overlay('ds-data-overlay', false));
  bind('ds-chart-expanded-close',()=>expandedChartOverlay(false));
  if ($('ds-edit')) bind('ds-edit',()=>{ const slide = prepared?.slides[slideIndex]; if (slide) openTemplateEditor(slide.focus_row); });
  bind('ds-editor-close', closeTemplateEditor);
  document.addEventListener('keydown',event=>{
    const visible = ['ds-ppt-filter-overlay','ds-chart-expanded-overlay','ds-editor-overlay','ds-data-overlay','ds-filter-overlay','ds-presentation-overlay','ds-viewer'].find(id=>!$(id).hidden && $(id).contains(document.activeElement)); if (!visible) return;
    const editing = event.target.closest?.('input,textarea,select,[contenteditable="true"]');
    if (visible === 'ds-chart-expanded-overlay' && !editing && event.key === 'ArrowLeft') {
      event.preventDefault();
      void safe(() => navigateExpandedChart(expandedCharts().findIndex(chart => chart.index === expandedChart?.index) - 1))();
      return;
    }
    if (visible === 'ds-chart-expanded-overlay' && !editing && event.key === 'ArrowRight') {
      event.preventDefault();
      void safe(() => navigateExpandedChart(expandedCharts().findIndex(chart => chart.index === expandedChart?.index) + 1))();
      return;
    }
    if (visible === 'ds-viewer' && !editing && event.key === 'F8') {
      event.preventDefault();
      if (!presentation.active) startPresentation();
      else if (presentation.running) pausePresentation();
      else resumePresentation();
      return;
    }
    if (visible === 'ds-viewer' && !editing && presentation.active && event.key === 'F7') {
      event.preventDefault();
      navigatePresentationSlide(-1);
      return;
    }
    if (visible === 'ds-viewer' && !editing && presentation.active && event.key === 'F9') {
      event.preventDefault();
      navigatePresentationSlide(1);
      return;
    }
    // As in the presentations of the Help: ← ↑ Page Up go back, → ↓ Page Down (and Space, out of the presentation mode) go
    // forward, Home and End go to the first and last slide.
    const backKey = ['ArrowLeft', 'ArrowUp', 'PageUp'].includes(event.key);
    const forwardKey = ['ArrowRight', 'ArrowDown', 'PageDown'].includes(event.key)
      || (event.key === ' ' && !presentation.active && !event.target.closest?.('button,summary,a'));
    if (visible === 'ds-viewer' && !editing && backKey && slideIndex > 0) { event.preventDefault(); if (presentation.active) navigatePresentationSlide(-1); else { slideIndex -= 1; renderSlide(); } return; }
    if (visible === 'ds-viewer' && !editing && forwardKey && slideIndex < (prepared?.slides.length || 1) - 1) { event.preventDefault(); if (presentation.active) navigatePresentationSlide(1); else { slideIndex += 1; renderSlide(); } return; }
    if (visible === 'ds-viewer' && !editing && !presentation.active && prepared?.slides.length && (event.key === 'Home' || event.key === 'End')) {
      event.preventDefault();
      slideIndex = event.key === 'Home' ? 0 : prepared.slides.length - 1;
      renderSlide();
      return;
    }
    if (visible === 'ds-viewer' && !editing && presentation.active && (event.code === 'Space' || event.key === ' ')) {
      event.preventDefault();
      if (presentation.running) pausePresentation(); else resumePresentation();
      return;
    }
    if (event.key === 'Escape') {
      event.preventDefault();
      if (visible === 'ds-viewer' && presentation.active) { stopPresentation(); return; }
      $({'ds-chart-expanded-overlay':'ds-chart-expanded-close','ds-editor-overlay':'ds-editor-close','ds-data-overlay':'ds-data-close','ds-filter-overlay':'ds-filter-close','ds-ppt-filter-overlay':'ds-ppt-filter-dialog-close','ds-presentation-overlay':'ds-presentation-close','ds-viewer':'ds-viewer-close'}[visible]).click();
    }
    if (event.key === 'Tab') { const controls = [...$(visible).querySelectorAll('button:not(:disabled),a[href],input,select,summary,[tabindex="0"]')].filter(el=>el.getClientRects().length); if (!controls.length) return; const first = controls[0], last = controls.at(-1); if (event.shiftKey && (document.activeElement === first || !controls.includes(document.activeElement))) { event.preventDefault(); last.focus(); } else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); } }
  });
  window.addEventListener('message', event => {
    if (event.origin !== window.location.origin || event.source !== $('ds-editor-frame').contentWindow) return;
    if (event.data?.type === 'drivetest-analyzer:template-saved') {
      templateEditorSaved = true;
    }
    if (event.data?.type === 'drivetest-analyzer:close-template-editor') void closeTemplateEditor();
  });
  let navigationPromptOpen = false;
  document.addEventListener('click', event => {
    const link = event.target.closest?.('a.module-tab, a.topnav-link-logout');
    if (!link || !dirty || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const target = new URL(link.href, window.location.href);
    if (target.href === window.location.href || target.origin !== window.location.origin || navigationPromptOpen) return;
    event.preventDefault();
    navigationPromptOpen = true;
    void (async () => {
      try {
        let resolvedDesignChanges = false;
        if (hasUnsavedFilterChanges()) {
          const choice = await window.showConfirmDialog(
            'This Design has Scope, date or filter changes that have not been saved. Save them before leaving?',
            {
              title: 'Unsaved PPT filters',
              confirmLabel: 'Save Filters',
              secondaryLabel: 'Discard',
              cancelLabel: 'Cancel',
            },
          );
          if (choice === 'confirm') await save();
          else if (choice === 'secondary') discardPart('filters');
          else return;
          resolvedDesignChanges = true;
        }
        if (!resolvedDesignChanges && !await window.showConfirmDialog(
          'This Design has unsaved changes. Discard them before leaving?',
          {title: 'Unsaved Design changes', confirmLabel: 'Discard', cancelLabel: 'Cancel'},
        )) return;
        dirty = false;
        if (link.classList.contains('topnav-link-logout')) {
          for (const key of [openStorageKey, filtersOpenStorageKey, scrollStorageKey, preparedStorageKey, universeStorageKey]) {
            sessionStorage.removeItem(key);
          }
        }
        window.location.assign(target.href);
      } catch (error) {
        window.showInfoDialog(error instanceof Error ? error.message : 'Design changes could not be saved.', {
          title: 'Save PPT filters failed', tone: 'error',
        });
      } finally {
        navigationPromptOpen = false;
      }
    })();
  }, true);
  window.addEventListener('beforeunload',event=>{ if (dirty) { event.preventDefault(); event.returnValue = ''; } });
  window.addEventListener('auto-calculated-field-job-status',event=>{ const job = event.detail; if (definition && job?.id && ['ready','completed'].includes(job.status) && !completedFieldJobs.has(job.id)) { completedFieldJobs.add(job.id); changed(); } });
  // Floating buttons over the slide of the Design viewer and over each of its charts, over the Charts Panel and each of
  // its thumbnails, and over the larger view of a chart (on touch screens, a tap shows them) download it as a PNG image,
  // as it is shown, or copy it to the clipboard as a screenshot (image_buttons.js); App Events records each one.
  const imageText = id => window.imageHeadingText?.($(id)) || '';
  const imageButtons = window.attachImageButtons?.({
    // (The larger view of a chart opens at the end of the page, outside its main part.)
    root: document.body, module: 'ppt-designer', fallbackName: 'Design',
    targets: '#ds-charts, #ds-charts > .ds-chart, #ds-ppt-charts-panel, #ds-ppt-charts-body > .report-chart-card, .ds-chart-expanded-canvas',
    charts: '#ds-charts > .ds-chart, #ds-ppt-charts-body > .report-chart-card, .ds-chart-expanded-canvas',
    exclude: '.ds-chart-controls, .ds-chart-pan-button, .ds-chart-expanded-pan, '
      + '.ds-capturing-slide :is(#ds-viewer-preparing, .ds-viewer-navigation-footer, .ds-comment-entry, .ds-comment-suggestions, .ds-comments-list, #ds-comments-status, .ds-slide-comments button)',
    obstacles: '.ds-chart-controls, .ds-chart-brand, summary .summary-inline-actions',
    // Every chart of a slide, also the only one, has its buttons on the row of its own (View dataset, Expand, Zoom); those
    // of the whole slide stand beside the slide chooser, above it (never over one of its charts).
    singleParts: '#ds-charts > .ds-chart', partRow: '.ds-chart-controls', hiddenCards: '#ds-charts, .ds-chart-expanded-canvas',
    // The slide, then its chart; the Charts Panel of its Design, then a thumbnail; the chart of the larger view.
    title: target => {
      if (target.matches('.ds-chart-expanded-canvas')) return imageText('ds-chart-expanded-title');
      if (target.matches('#ds-ppt-charts-panel')) return ['Charts Panel', imageText('ds-ppt-charts-design')].filter(Boolean).join(' — ');
      if (target.matches('.report-chart-card')) return window.imageHeadingText(target.querySelector('h3'));
      return [...new Set([imageText('ds-title'), target.matches('.ds-chart') ? target.getAttribute('aria-label') : ''].filter(Boolean))].join(' — ');
    },
    details: target => {
      const theme = $('ds-viewer')?.dataset.dsTheme || '';
      if (target.closest('.ds-chart-expanded-overlay')) {
        return {section: 'Larger view', context: {chart: imageText('ds-chart-expanded-position'), meta: imageText('ds-chart-expanded-meta'), theme}};
      }
      return target.closest('#ds-viewer')
        ? {section: 'PPT viewer', context: {slide: imageText('ds-position'), theme}}
        : {section: 'Charts Panel', context: {design: imageText('ds-ppt-charts-design'), date: imageText('ds-ppt-charts-date')}};
    },
  });
  // The image of the slide: the slide and, when it has comments, its comments below it (open for the image, as plain text,
  // without the field to add one nor the navigation under the slide), then everything as it was.
  async function exportSlideImage(button, copy) {
    if (!imageButtons) return;
    const comments = document.querySelector('#ds-slide-content .ds-slide-comments');
    const withComments = Boolean(comments?.classList.contains('ds-has-comments')) && !comments.hidden;
    if (!withComments) { await imageButtons.exportImage($('ds-charts'), button, copy); return; }
    const wasOpen = comments.open;
    const plain = node('ol', undefined, 'ds-capture-comments');
    plain.append(...currentSlideComments(viewerDefinition()).map(text => node('li', text)));
    $('ds-comments-list').after(plain);
    // The slide keeps its size: the comments go below it, not in its place.
    const main = document.querySelector('#ds-slide-content .ds-slide-main');
    const mainStyle = main?.getAttribute('style');
    if (main) Object.assign(main.style, {height: `${main.getBoundingClientRect().height}px`, flex: '0 0 auto'});
    comments.open = true;
    $('ds-viewer').classList.add('ds-capturing-slide');
    try { await imageButtons.exportImage($('ds-slide-content'), button, copy); }
    finally {
      $('ds-viewer').classList.remove('ds-capturing-slide');
      comments.open = wasOpen;
      plain.remove();
      if (main) { if (mainStyle === null) main.removeAttribute('style'); else main.setAttribute('style', mainStyle); }
    }
  }
  for (const [id, copy] of [['ds-slide-copy', true], ['ds-slide-download', false]]) {
    $(id).addEventListener('click', event => { void exportSlideImage(event.currentTarget, copy); });
  }
  // The image of the chart of the larger view, from the buttons above it.
  for (const [id, copy] of [['ds-chart-expanded-copy', true], ['ds-chart-expanded-download', false]]) {
    $(id).addEventListener('click', event => {
      if (imageButtons) void imageButtons.exportImage(document.querySelector('.ds-chart-expanded-canvas'), event.currentTarget, copy);
    });
  }
  // The Designer (designer.js) works on the open Design through these.
  window.designViewer = {
    api, safe, status, refreshTemplatesLibrary,
    state: () => ({activeId, definition, prepared, slideIndex, design: designs[activeId] || null, config}),
    // A slide set laid out by the Designer (POST /slides/preview): its slides and token replace those shown.
    showSlides(payload, {sourceSlide = ''} = {}) {
      if (!prepared) return;
      prepared = {...prepared, token: payload.token, slides: payload.slides, grid_layouts: payload.grid_layouts || prepared.grid_layouts};
      chartPayloads.clear(); renderedChartPayloads.clear(); thumbnailsToken = null;
      if (sourceSlide) {
        const index = prepared.slides.findIndex(slide => slide.source_slide === sourceSlide);
        if (index >= 0) slideIndex = index;
      }
      renderSlide();
    },
    goToSlide(index) { if (!prepared) return; stopPresentation(); slideIndex = index; renderSlide(); },
    // The first slide laid out from a slide of the slide set, drawn in small inside frame (false when none is laid out).
    drawThumbnail(frame, sourceSlide) {
      const slide = prepared?.slides.find(item => item.source_slide === sourceSlide);
      if (!slide) return false;
      drawThumbnailFrame(frame, slide);
      return true;
    },
    renderSlide() { if (prepared) renderSlide(); },
    // A hide or show done after the last change of the Designer goes first in its Undo.
    legendUndoReady: () => legendUndoFresh,
    undoLegendChangeFirst: () => legendUndoFresh && undoLegendChange(),
    designerChanged() { legendUndoFresh = false; },
    // The slide set saved: the Design keeps it, so its filters saved later do not count it as a change.
    storeSlides(id, fields) {
      if (!designs[id]) return;
      designs[id] = {...designs[id], ...structuredClone(fields)};
      if (id !== activeId || !definition) return;
      Object.assign(definition, structuredClone(fields));
      savedDefinition = definitionFingerprint(savedRuntimeDesignDefinition(designs[id]));
      updateDirtyState();
    },
    // The values of the template parameters, chosen in PPT Scope & Filters: applied and saved as the filters.
    setParameterValues(values) { if (!definition) return; definition.parameter_values = structuredClone(values); filterChanged(); },
    async reloadLibrary() { loadDesigns(await api()); library(); },
    openDesign: id => openDesign(id),
  };
  safe(async ()=>{
    let last = '';
    try {
      // Keep the last Design open for the lifetime of this signed-in tab.
      // Explicit Close and logout still clear this key; fresh module entries
      // and reloads both restore the same saved Design.
      last = sessionStorage.getItem(openStorageKey) || '';
      const cached = JSON.parse(sessionStorage.getItem(libraryStorageKey) || '{}');
      designs = cached && typeof cached === 'object' && !Array.isArray(cached)
        && Object.values(cached).every(item => item && typeof item === 'object' && typeof item.name === 'string') ? cached : {};
      const cachedOrder = JSON.parse(sessionStorage.getItem(libraryOrderStorageKey) || '[]');
      designOrder = Array.isArray(cachedOrder) ? cachedOrder.map(String) : [];
      if (Object.keys(designs).length) library();
    } catch (_) { designs = {}; }
    loadDesigns(await api()); library();
    if (restorePageState) restoreScroll(); else resetScroll();
    void refreshDesignStatuses();
    void refreshDesignPptJobs();
    // Back from an action of PPT Templates: its dialog open again, or the template just created open in its Designer.
    const pageParams = new URLSearchParams(window.location.search);
    if (pageParams.has('e2e_quarterly')) {
      const match = Object.keys(designs).find(id => designs[id].name === 'E2E - NetCheck BMP Report')
        || Object.keys(designs).find(id => ['E2E - NetCheck BMP Report', 'NetCheck E2E BMP Report', 'NetCheck E2E Quarterly'].includes(designs[id].template));
      if (match) { await openDesign(match, {showFilters:true}); return; }
      window.alert('E2E - NetCheck BMP Report was not found in this workspace.');
      return;
    }
    if (pageParams.has('ppt_templates') || pageParams.has('edit_template')) {
      const editTemplate = pageParams.get('edit_template');
      for (const key of ['ppt_templates', 'edit_template']) pageParams.delete(key);
      window.history.replaceState(window.history.state, '', `${window.location.pathname}${pageParams.size ? `?${pageParams}` : ''}${window.location.hash}`);
      if (editTemplate) { await openTemplateDesign(editTemplate); return; }
      if ($('ds-templates-overlay')) overlay('ds-templates-overlay', true);
    }
    if (designs[last]) await openDesign(last);
    if (restorePageState) restoreScroll(); else resetScroll();
  })();
  // The states of the Designs and the PPT jobs are read every 2 seconds while a Design is prepared or a PPT generated,
  // otherwise every 15 seconds (what is done in the page reads them at once), and not while the page is hidden.
  const SETTLED_DESIGN_STATES = new Set(['ready', 'data-needed', 'failed']);
  const SETTLED_JOB_STATES = new Set(['ready', 'completed', 'failed', 'cancelled', 'canceled', 'error', 'stopped']);
  const designWorkRunning = () => Boolean(preparing) || designPreparationTokens.size > 0
    || [...designStatuses.values()].some(value => value?.state && !SETTLED_DESIGN_STATES.has(value.state))
    || designPptJobs.some(job => !SETTLED_JOB_STATES.has(String(job.status || '').toLowerCase()));
  let designStatesReadAt = performance.now();
  window.setInterval(() => {
    if (document.hidden || (!designWorkRunning() && performance.now() - designStatesReadAt < 15000)) return;
    designStatesReadAt = performance.now();
    void refreshDesignStatuses();
    void refreshDesignPptJobs();
  }, 2000);
  window.addEventListener('drivetest-analyzer:refresh-background-tasks', () => { void refreshDesignStatuses(); void refreshDesignPptJobs(); });
  window.addEventListener('focus', () => { void refreshDesignStatuses(); void refreshDesignPptJobs(); });
})();

// Phones: the comment tools (generate comments, the comment writer) fold into one button at the left of the slide
// navigation and open above it, one under the other, instead of taking a row of their own (ppt_designer.css).
document.addEventListener('click', event => {
  const toggle = event.target instanceof Element ? event.target.closest('.ds-comment-tools-toggle') : null;
  const tools = document.querySelector('.ds-comment-tools');
  if (!tools) return;
  if (toggle) {
    const open = !tools.classList.contains('is-open');
    tools.classList.toggle('is-open', open);
    toggle.setAttribute('aria-expanded', String(open));
  } else if (tools.classList.contains('is-open') && !(event.target instanceof Element && event.target.closest('.ds-comment-tools, .ds-comment-menu'))) {
    tools.classList.remove('is-open');
    tools.querySelector('.ds-comment-tools-toggle')?.setAttribute('aria-expanded', 'false');
  }
});
