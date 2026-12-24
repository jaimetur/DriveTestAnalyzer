// Who deletes what the users of a workspace share (PPT Designer and Templates, Scoring Saved Scorings, Methodologies and
// report configurations, Reporting Jobs and Bundle Report Template favourites): admins and super-admins everything, the
// other roles only what they created. The pages lock Delete for the others; the server refuses it too.
window.canDeleteShared = (createdBy) => {
  const role = document.body?.dataset.authenticatedRole || '';
  if (role === 'admin' || role === 'super-admin') return true;
  const creator = String(createdBy || '').trim().toLowerCase();
  return Boolean(creator) && creator === String(document.body?.dataset.authenticatedUser || '').toLowerCase();
};
// Who created, changed, uploaded or generated something is written by the first and last name of the account (its
// username when it has none or it no longer exists); the names come with every page of a signed-in user.
window.personName = (() => {
  let names = null;
  return (username) => {
    const text = String(username ?? '');
    if (!text) return text;
    if (!names) {
      try {
        const raw = JSON.parse(document.getElementById('person-names')?.textContent || '{}');
        names = new Map(Object.entries(raw).map(([key, name]) => [key.toLowerCase(), name]));
      } catch { names = new Map(); }
    }
    return names.get(text.toLowerCase()) || text;
  };
})();
window.sharedDeleteRefusal = (label) => `Only admins and super-admins, or the user who created it, can delete this ${label}`;

// Errors answered by a proxy in front of the server, or by a server failure, are
// not JSON. They are given a JSON detail naming the cause, so every page that shows
// the detail of a failed request explains it instead of a generic message.
(() => {
  const nativeFetch = window.fetch?.bind(window);
  if (!nativeFetch) return;
  const describe = (status) => {
    if (status === 502 || status === 503) return `The server did not answer (HTTP ${status}). It may be restarting or busy, for example materializing Auto-calculated Fields; try again in a few minutes.`;
    if (status === 504) return 'The server did not answer in time (HTTP 504). It may be busy, for example materializing Auto-calculated Fields; try again in a few minutes.';
    if (status === 413) return 'The request is too large for the server (HTTP 413).';
    if (status >= 500) return `The server failed while processing the request (HTTP ${status}). App Logs shows the error.`;
    return '';
  };
  // What a page asks by itself says so (X-Background-Refresh), so that the server tells it from what its user asks for: the
  // response times and the alarms count only the latter, and a page left open does not hold back the work of an idle server.
  // It is automatic while nobody has used the page for UNATTENDED_MS, from startAutomaticRefresh() (a page that reads itself
  // again) until the user clicks or types, and what automaticRequests(callback) asks at once (a check repeated while waiting).
  const UNATTENDED_MS = 120000;
  let lastUse = Date.now(), refreshing = false, repeating = false;
  for (const kind of ['pointermove', 'wheel', 'scroll']) window.addEventListener(kind, () => { lastUse = Date.now(); }, {capture: true, passive: true});
  for (const kind of ['pointerdown', 'keydown']) window.addEventListener(kind, () => { lastUse = Date.now(); refreshing = false; }, {capture: true, passive: true});
  window.startAutomaticRefresh = () => { refreshing = true; };
  window.automaticRequests = (callback) => {
    repeating = true;
    try { return callback(); } finally { repeating = false; }
  };
  // What the user does is counted by action, not by request (Last 24 Hours): each request says of which one it is, so that a
  // click counts once with everything it asks for (X-User-Action: its id and the seconds since it began; 'open' before
  // anything is clicked, the page itself). The first request after a click or a key begins one, unless those of the action
  // before are still on their way and the click was a while ago: they go on with it.
  // (Only what the user does: some pages fire a change of their own fields.)
  const CLICK_MS = 1000;
  let action = '', actionAt = 0, clickedAt = 0, running = 0;
  for (const kind of ['pointerdown', 'keydown', 'change', 'drop']) window.addEventListener(kind, (event) => { if (event.isTrusted) clickedAt = Date.now(); }, {capture: true, passive: true});
  const userAction = () => {
    const now = Date.now();
    if (clickedAt && (!running || now - clickedAt < CLICK_MS)) {
      action = Array.from(crypto.getRandomValues(new Uint8Array(8)), (byte) => byte.toString(16).padStart(2, '0')).join('');
      actionAt = now;
      clickedAt = 0;
    }
    return action ? `${action}.${Math.max(0, Math.round((now - actionAt) / 1000))}` : 'open';
  };
  const marked = (args) => {
    const automatic = repeating || refreshing || Date.now() - lastUse >= UNATTENDED_MS;
    const [resource, init] = args;
    const request = resource instanceof Request ? resource : null;
    // (Never to another server: a header of our own would make the browser ask it for permission first.)
    const url = new URL(request ? request.url : String(resource), window.location.href);
    if (url.origin !== window.location.origin || !url.protocol.startsWith('http')) return args;
    const headers = new Headers(init?.headers || request?.headers);
    if (automatic) headers.set('X-Background-Refresh', '1');
    else headers.set('X-User-Action', userAction());
    return [resource, {...init, headers}];
  };
  window.fetch = async (...args) => {
    const request = marked(args);
    running += 1;
    let response;
    try { response = await nativeFetch(...request); } finally { running -= 1; }
    if (response.ok || (response.status < 500 && response.status !== 413)) return response;
    if ((response.headers.get('content-type') || '').includes('application/json')) return response;
    const detail = describe(response.status);
    return detail ? new Response(JSON.stringify({detail}), {
      status: response.status, statusText: response.statusText, headers: {'Content-Type': 'application/json'},
    }) : response;
  };
})();
// Browser state saved before the rename to DriveTest Analyzer used the "dashboard-analytic:" prefix, and that of PPT
// Designer the prefixes of PPT Dashboards. Move it once to the current prefixes so remembered filters, panels and drafts
// survive the update.
(() => {
  const prefixes = [
    ['dashboard-analytic:', 'drivetest-analyzer:'],
    ['drivetest-analyzer:ppt-dashboards:', 'drivetest-analyzer:ppt-designer:'],
    ['drivetest-analyzer:panel:ppt-dashboards:', 'drivetest-analyzer:panel:ppt-designer:'],
  ];
  for (const storageName of ['localStorage', 'sessionStorage']) {
    try {
      const storage = window[storageName];
      for (const [legacyPrefix, currentPrefix] of prefixes) {
        const legacyKeys = Array.from({length: storage.length}, (_value, index) => storage.key(index)).filter(key => key?.startsWith(legacyPrefix));
        for (const key of legacyKeys) {
          const currentKey = `${currentPrefix}${key.slice(legacyPrefix.length)}`;
          if (storage.getItem(currentKey) === null) storage.setItem(currentKey, storage.getItem(key));
          storage.removeItem(key);
        }
      }
    } catch (_error) { /* Ignore storage failures. */ }
  }
})();
// Tables marked data-phone-cards show each row as a card on phones (see app.css): every cell is labelled
// with the name of its column, again whenever the rows of the table change.
(() => {
  const label = (table) => {
    // (A header with a column filter is named by its caption, without the arrow of the filter.)
    const names = [...(table.tHead?.rows[0]?.cells || [])].map((cell) => (cell.querySelector('.excel-column-filter-caption') || cell).textContent.trim());
    [...table.tBodies].forEach((body) => [...body.rows].forEach((row) => {
      if (row.cells.length !== names.length) return;
      [...row.cells].forEach((cell, index) => { if (names[index]) cell.dataset.label = names[index]; });
    }));
  };
  document.querySelectorAll('table[data-phone-cards]').forEach((table) => {
    label(table);
    new MutationObserver(() => label(table)).observe(table, {childList: true, subtree: true});
  });
})();

function normalizeVendorFilterValue(value) {
  let configured = {};
  try { configured = JSON.parse(document.getElementById('vendor-filter-operators')?.textContent || '{}'); } catch {}
  const text = String(value ?? '').replace(/\s+- All(?: Vendors)?$/i, ' - All').trim();
  const operators = [...new Set([...Object.keys(configured.operators || {}), ...Object.values(configured.operators || {}), ...(configured.observed_operators || [])])].sort((a, b) => b.length - a.length);
  const bare = text.replace(/\s+- All$/i, '');
  if (operators.some(operator => String(operator).toLocaleLowerCase() === bare.toLocaleLowerCase())) return text;
  const prefix = operators.find(operator => text.toLocaleLowerCase().startsWith(String(operator).toLocaleLowerCase() + '_'));
  return prefix ? text.slice(prefix.length + 1) : text;
}
window.normalizeVendorFilterValue = normalizeVendorFilterValue;
// The search box of a list is never a sign-in field: without these hints Safari (and password managers) offer the saved
// passwords of the server in it, covering the values of the list.
window.markSearchNotCredential = (input) => {
  markNotCredential(input);
  input.spellcheck = false;
  input.setAttribute('autocorrect', 'off');
  input.setAttribute('autocapitalize', 'off');
  return input;
};

// No text field of the tool is a sign-in field, except those that say what they hold (autocomplete="username",
// "current-password", "email"…, as the sign-in page, access requests and Change password do) and those of the sign-in
// page: Safari and the password managers would otherwise offer the saved passwords of the server in the filters,
// searches and names of every module. Every such field, also those added later, is marked as not a credential.
const NOT_CREDENTIAL_TYPES = new Set(['', 'text', 'search', 'email', 'url', 'tel']);
let notCredentialFields = 0;
function markNotCredential(input) {
  input.autocomplete = 'off';
  input.setAttribute('data-1p-ignore', '');
  input.setAttribute('data-lpignore', 'true');
  input.setAttribute('data-bwignore', 'true');
  input.setAttribute('data-protonpass-ignore', 'true');
  input.setAttribute('data-form-type', 'other');
  // Safari leaves out the fields whose id says they search; the search boxes of the lists have no name nor id.
  if (input.type === 'search' && !input.id && !input.name) input.id = `dta-search-field-${++notCredentialFields}`;
  return input;
}
function guardAgainstCredentials(root) {
  const fields = root instanceof HTMLInputElement ? [root] : root.querySelectorAll?.('input') || [];
  for (const input of fields) {
    if (input.dataset.notCredential || !NOT_CREDENTIAL_TYPES.has((input.getAttribute('type') || '').toLowerCase())) continue;
    input.dataset.notCredential = '';
    const purpose = (input.getAttribute('autocomplete') || '').trim().toLowerCase();
    if (purpose && purpose !== 'off') continue;
    if (input.closest('.login-shell')) continue;
    markNotCredential(input);
  }
}
const startCredentialGuard = () => {
  guardAgainstCredentials(document);
  new MutationObserver((changes) => {
    for (const change of changes) for (const node of change.addedNodes) if (node.nodeType === 1) guardAgainstCredentials(node);
  }).observe(document.documentElement, {childList: true, subtree: true});
};
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', startCredentialGuard, {once: true});
else startCredentialGuard();

function vendorOnlyFilterChoices(field, values, additionalOperators = []) {
  const identity = value => String(value ?? '').toLocaleLowerCase().replace(/[^a-z0-9]/g, '');
  let configured = {};
  try { configured = JSON.parse(document.getElementById('vendor-filter-operators')?.textContent || '{}'); } catch {}
  const operatorAliases = new Map(Object.entries(configured.operators || {}).map(([alias, canonical]) => [identity(alias), identity(canonical)]));
  const vendorAliases = new Set(Object.keys(configured.vendors || {}).map(identity));
  const operators = new Set([...(configured.observed_operators || []), ...additionalOperators]
    .map(value => operatorAliases.get(identity(value)) || identity(value)));
  for (const canonical of operatorAliases.values()) operators.add(canonical);
  const entries = values.map(value => ({value, label: String(value ?? ''), operator: false}));
  if (!['vendor', 'vendoronly', 'vendorv3', 'operatorvendor', 'opvendor', 'vendoroperator'].includes(identity(field))) return entries;
  for (const entry of entries) {
    entry.label = entry.label.replace(/\s+- All(?: Vendors)?$/i, '');
    const key = identity(entry.label);
    const operatorKey = operatorAliases.get(key) || key;
    entry.operator = Boolean(entry.label) && !vendorAliases.has(key) && operators.has(operatorKey);
    if (entry.operator) entry.label += ' - All';
  }
  // Everywhere: vendors, then mixed, other and all-vendor groups, then operators without a vendor, each alphabetically.
  const rank = entry => {
    if (entry.operator || /\s-\sAll(?: Vendors)?$/i.test(String(entry.value ?? ''))) return 2;
    const key = identity(entry.value);
    const canonical = Object.entries(configured.vendors || {}).find(([alias]) => identity(alias) === key)?.[1];
    const vendorKey = identity(canonical || entry.value);
    return ['mixed', 'othervendor', 'allvendor'].some(part => vendorKey.includes(part)) ? 1 : 0;
  };
  // Then the order of the Operator and Vendor Maps (as mapping_order.py): Operator_Vendor by its Operator and,
  // within one Operator, by its Vendor; Operators without a Vendor after every Operator with Vendors.
  const operatorOrder = (configured.operator_order || []).map(identity);
  const vendorOrder = (configured.vendor_order || []).map(identity);
  const position = (order, aliases, value) => {
    const key = identity(value);
    const canonical = aliases.get(key) || key;
    const index = order.indexOf(canonical);
    return index < 0 ? order.length : index;
  };
  const vendorCanonical = new Map(Object.entries(configured.vendors || {}).map(([alias, canonical]) => [identity(alias), identity(canonical)]));
  const operatorLabels = Object.keys(configured.operators || {}).sort((left, right) => right.length - left.length);
  const isOperatorVendor = ['operatorvendor', 'opvendor'].includes(identity(field));
  const isVendorOperator = identity(field) === 'vendoroperator';
  // The mixed groups of no Vendor (Mixed (non-Ericsson)) come last: after the Operators without a Vendor,
  // and last within each Operator in Operator_Vendor (as mapping_order.py).
  const otherMixed = (vendor) => /^Mixed\s*\(/i.test(String(vendor).trim());
  const mapKey = (entry) => {
    const label = String(entry.label ?? '').replace(/\s+- All(?: Vendors)?$/i, '');
    const entryRank = rank(entry);
    if (entryRank === 2) return [isOperatorVendor || isVendorOperator ? 1 : 2, position(operatorOrder, operatorAliases, label), 0, 0];
    if (isVendorOperator) {
      const operator = operatorLabels.find((name) => label.toLocaleLowerCase().endsWith(`_${name.toLocaleLowerCase()}`));
      const vendor = operator ? label.slice(0, label.length - operator.length - 1) : label;
      // The mixed group of a Vendor follows that Vendor of each Operator (Ericsson_3, Ericsson (Mixed)_3, Ericsson_VF);
      // the other mixed groups (Mixed (non-Ericsson)) come last of all, after the Operators without a Vendor.
      const base = (vendor.match(/^(.+?)\s*\(\s*Mixed\s*\)$/i) || [])[1] || '';
      const family = base && !/mixed|othervendor|allvendor/.test(identity(base)) ? base : '';
      const operatorPosition = operator ? position(operatorOrder, operatorAliases, operator) : operatorOrder.length;
      return [otherMixed(vendor) ? 2 : 0, family ? 0 : entryRank, position(vendorOrder, vendorCanonical, family || vendor), operatorPosition * 2 + (family ? 1 : 0)];
    }
    if (isOperatorVendor) {
      const operator = operatorLabels.find((name) => label.toLocaleLowerCase().startsWith(`${name.toLocaleLowerCase()}_`));
      const vendor = operator ? label.slice(operator.length + 1) : label;
      return [0, operator ? position(operatorOrder, operatorAliases, operator) : operatorOrder.length,
        otherMixed(vendor) ? 3 : entryRank, position(vendorOrder, vendorCanonical, vendor)];
    }
    return [otherMixed(label) ? 3 : entryRank, position(vendorOrder, vendorCanonical, label), 0, 0];
  };
  return entries.sort((left, right) => {
    const [a, b] = [mapKey(left), mapKey(right)];
    return a[0] - b[0] || a[1] - b[1] || a[2] - b[2] || a[3] - b[3]
      || String(left.label ?? '').localeCompare(String(right.label ?? ''), undefined, {sensitivity: 'base'});
  });
}
window.vendorOnlyFilterChoices = vendorOnlyFilterChoices;

function formatAxisValue(value) {
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return String(value);
  if (Math.abs(numeric) >= 100) return numeric.toFixed(0);
  if (Math.abs(numeric) >= 10) return numeric.toFixed(1).replace(/\.0$/, '');
  return numeric.toFixed(2).replace(/\.00$/, '').replace(/(\.\d)0$/, '$1');
}

const autoCalculatedFieldJobStorageKey = 'drivetest-analyzer:auto-calculated-field-jobs';
const storedAutoCalculatedFieldJobs = () => {
  try {
    const value = JSON.parse(window.localStorage.getItem(autoCalculatedFieldJobStorageKey) || '[]');
    return Array.isArray(value) ? value : [];
  } catch (_error) {
    return [];
  }
};

const materializationJobProgressPercent = (job) => {
  const status = String(job?.status || '').toLowerCase();
  if (['queued', 'pending'].includes(status)) return 0;
  const total = Math.max(Number(job?.total) || 0, 0);
  const completed = Math.max(Number(job?.completed) || 0, 0);
  // Only running, failed or stopped work reports partial progress. Completed
  // jobs and the idle "up to date" state are always fully materialized.
  if (!['processing', 'failed', 'stopped'].includes(status)) return 100;
  if (!total) return 0;
  const maximum = status === 'processing' ? 99 : 100;
  return Math.min(maximum, Math.max(0, Math.round(completed * 100 / total)));
};

function syncCombinedDatasetStopButton(row, recreation = {}) {
  if (!(row instanceof HTMLElement)) return;
  const actions = row.querySelector('.queue-actions');
  const recreateButton = row.querySelector('[data-combined-dataset-recreate]');
  if (!(actions instanceof HTMLElement)) return;
  let stopButton = actions.querySelector('[data-combined-dataset-stop]');
  const active = Boolean(recreation.active && recreation.stopUrl && recreation.stopTaskId);
  if (!active) {
    stopButton?.remove();
    return;
  }
  if (!(stopButton instanceof HTMLButtonElement)) {
    stopButton = document.createElement('button');
    stopButton.type = 'button';
    stopButton.className = 'combined-dataset-stop-button';
    stopButton.setAttribute('data-combined-dataset-stop', '');
    stopButton.textContent = 'Stop';
    stopButton.title = 'Stop combined table recreation';
    stopButton.setAttribute('aria-label', stopButton.title);
    actions.insertBefore(stopButton, recreateButton || null);
  }
  stopButton.dataset.stopUrl = String(recreation.stopUrl);
  stopButton.dataset.stopTaskId = String(recreation.stopTaskId);
  stopButton.dataset.combinedName = String(recreation.combinedName || 'the combined CDR table');
}

function updateCombinedDatasetRecreationRow(job) {
  if (job.operation !== 'combined_recreation' || !job.combined_kind) return;
  const row = document.querySelector(`[data-combined-dataset-row][data-dataset-kind="${job.combined_kind}"]`);
  if (!(row instanceof HTMLElement)) return;
  const processing = ['queued', 'processing'].includes(job.status);
  const failed = ['failed', 'stopped'].includes(job.status);
  const percent = materializationJobProgressPercent(job);
  const status = row.querySelector('[data-combined-dataset-status]');
  const bar = row.querySelector('[data-combined-dataset-progress-bar]');
  const label = row.querySelector('[data-combined-dataset-progress-percent]');
  syncCombinedDatasetStopButton(row, {
    active: processing,
    stopUrl: job.workspace_id ? `/api/background-tasks/${job.workspace_id}/stop` : '',
    stopTaskId: job.id ? `auto-fields:${job.id}` : '',
    combinedName: `CDR-${String(job.combined_kind).replace(/^./, (value) => value.toUpperCase())} (combined)`,
  });
  row.classList.toggle('combined-dataset-ready', !processing && !failed);
  row.classList.toggle('combined-dataset-warning', processing || failed);
  if (status instanceof HTMLElement) {
    status.className = `queue-status-pill queue-status-${failed ? 'failed' : processing ? 'processing' : 'ready'}`;
    status.textContent = job.status === 'stopped' ? 'Stopped' : failed ? 'Failed' : processing ? (job.status === 'queued' ? 'Queued' : 'Recreating') : 'Ready';
  }
  if (bar instanceof HTMLElement) {
    bar.className = `progress-bar status-${failed ? 'failed' : processing ? 'processing' : 'ready'}`;
    bar.style.width = `${percent}%`;
  }
  if (label instanceof HTMLElement) label.textContent = `${percent}%`;
}

function monitorAutoCalculatedFieldJob(statusUrl, notice = '') {
  if (!statusUrl) return;
  const saved = new Set(storedAutoCalculatedFieldJobs());
  saved.add(statusUrl);
  window.localStorage.setItem(autoCalculatedFieldJobStorageKey, JSON.stringify([...saved]));
  if (notice) showInfoDialog(notice, {title: 'Auto-calculated Fields'});
  const poll = async () => {
    try {
      const response = await fetch(statusUrl, {credentials: 'same-origin'});
      const job = await response.json().catch(() => ({}));
      if (response.status === 404) {
        const current = new Set(storedAutoCalculatedFieldJobs());
        current.delete(statusUrl);
        window.localStorage.setItem(autoCalculatedFieldJobStorageKey, JSON.stringify([...current]));
        showInfoDialog('The background job is no longer available. Reopen the workspace to retry any interrupted materialization.', {title: 'Materialization status unavailable', tone: 'error'});
        return;
      }
      if (!response.ok) throw new Error(job.detail || 'Unable to read materialization progress.');
      updateCombinedDatasetRecreationRow(job);
      window.dispatchEvent(new CustomEvent('auto-calculated-field-job-status', {detail: job}));
      if (job.status === 'ready' || job.status === 'failed' || job.status === 'stopped') {
        const current = new Set(storedAutoCalculatedFieldJobs());
        current.delete(statusUrl);
        window.localStorage.setItem(autoCalculatedFieldJobStorageKey, JSON.stringify([...current]));
        document.querySelectorAll('[data-combined-dataset-recreate]').forEach((button) => { button.disabled = false; });
        if (job.status === 'ready') {
          window.dispatchEvent(new CustomEvent('workspace-dataset-table-refresh-requested'));
          showInfoDialog(job.message || 'Auto-calculated fields are ready.', {
            title: 'Materialization complete',
          });
        } else {
          if (job.status === 'stopped') {
            window.dispatchEvent(new CustomEvent('workspace-dataset-table-refresh-requested'));
          }
          showInfoDialog(job.error || job.message || 'The CDR tables could not be updated.', {title: job.status === 'stopped' ? 'Materialization stopped' : 'Materialization failed', tone: 'error'});
        }
        return;
      }
      window.setTimeout(poll, 1200);
    } catch (_error) {
      window.setTimeout(poll, 2500);
    }
  };
  window.setTimeout(poll, 500);
}

window.addEventListener('load', () => {
  const params = new URLSearchParams(window.location.search);
  const redirectedJob = params.get('auto_fields_job_id');
  const pending = new Set(storedAutoCalculatedFieldJobs());
  if (redirectedJob) pending.add(`/api/workspace/auto-calculated-fields/materialization/${redirectedJob}`);
  pending.forEach((statusUrl) => monitorAutoCalculatedFieldJob(statusUrl));
});

document.querySelectorAll('[data-combined-dataset-recreate]').forEach((button) => {
  button.addEventListener('click', async () => {
    const accepted = await showConfirmDialog(
      `Check and migrate every individual CDR table of this type, then recreate ${button.dataset.combinedName || 'the combined CDR table'}? This runs in the background and can take several minutes. If a recreation of the same CDR type is already running, it will be stopped and restarted.`,
      {title: 'Recreate combined table', confirmLabel: 'Recreate table', tone: 'warning'},
    );
    if (!accepted) return;
    button.disabled = true;
    try {
      const response = await fetch(button.dataset.recreateUrl || '', {
        method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'},
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || 'Unable to recreate the combined CDR table.');
      monitorAutoCalculatedFieldJob(payload.materialization_status_url);
      // A confirmed second click intentionally restarts the same CDR type.
      button.disabled = false;
    } catch (error) {
      button.disabled = false;
      showInfoDialog(error instanceof Error ? error.message : 'Unable to recreate the combined CDR table.', {
        title: 'Combined CDR recreation failed', tone: 'error',
      });
    }
  });
});

document.addEventListener('click', async (event) => {
  const button = event.target instanceof Element ? event.target.closest('[data-combined-dataset-stop]') : null;
  if (!(button instanceof HTMLButtonElement)) return;
  const accepted = await showConfirmDialog(
    `Stop recreating ${button.dataset.combinedName || 'the combined CDR table'}?`,
    {title: 'Stop combined table recreation', confirmLabel: 'Stop recreation', tone: 'warning'},
  );
  if (!accepted) return;
  button.disabled = true;
  try {
    const body = new URLSearchParams({task_id: String(button.dataset.stopTaskId || '')});
    const response = await fetch(String(button.dataset.stopUrl || ''), {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json'}, body,
    });
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(payload.detail || 'The combined table recreation could not be stopped.');
    }
    const status = button.closest('[data-combined-dataset-row]')?.querySelector('[data-combined-dataset-status]');
    if (status instanceof HTMLElement) status.textContent = 'Stopping';
    window.dispatchEvent(new CustomEvent('workspace-dataset-table-refresh-requested'));
  } catch (error) {
    button.disabled = false;
    showInfoDialog(error instanceof Error ? error.message : 'The combined table recreation could not be stopped.', {
      title: 'Stop recreation failed', tone: 'error',
    });
  }
});

// What the background tasks of the active workspace whose id starts with one of the prefixes are and how far they got,
// from the tasks the server sends to every page (ticket #244): it changes when one starts, moves on or ends.
function activeWorkspaceTaskSignature(groups, prefixes) {
  const active = (Array.isArray(groups) ? groups : []).find((group) => group && group.is_active);
  return (active && Array.isArray(active.tasks) ? active.tasks : [])
    .filter((task) => prefixes.some((prefix) => String(task?.id || '').startsWith(prefix)))
    .map((task) => [task.id, task.status, task.progress ?? '', task.detail ?? '', task.cancel_requested ? 1 : 0].join(':'))
    .join('|');
}

// CDR Tables Updates in Workspace: each update of the CDR tables with its own progress bar while it runs.
(() => {
  const progressPanel = document.querySelector('[data-auto-calculated-field-progress]');
  if (!(progressPanel instanceof HTMLElement)) return;
  const progressStatus = document.querySelector('[data-auto-calculated-field-progress-status]');
  const progressQueuedStatus = document.querySelector('[data-auto-calculated-field-queued-status]');
  const progressJobList = document.querySelector('[data-auto-calculated-field-job-list]');
  let progressTimer = null;
  let activeJobsSignature = null;
  // Each job of the CDR Tables Updates card is named by what it does.
  const materializationJobLabel = (job) => {
    if (job.operation === 'combined_recreation' && job.combined_kind) {
      return `Combined CDR-${String(job.combined_kind).toUpperCase()}`;
    }
    if (job.operation === 'combined_inclusion') return 'Combined CDR tables';
    if (job.operation === 'automatic_materialization') return 'CDR tables reconciliation';
    if (job.operation === 'auto_calculated_fields' || job.status === 'pending') return 'Auto-calculated Fields';
    return 'CDR tables';
  };
  const renderMaterializationJobs = (jobs) => {
    if (!(progressJobList instanceof HTMLElement)) return;
    progressJobList.querySelectorAll('.auto-calculated-field-job:not([data-materialization-job-key])')
      .forEach((placeholder) => placeholder.remove());
    const retainedKeys = new Set();
    let insertionPoint = progressJobList.firstElementChild;
    jobs.forEach((job, jobIndex) => {
      const jobKey = String(job.id || `${job.operation || 'materialization'}:${job.combined_kind || job.workspace_id || jobIndex}`);
      retainedKeys.add(jobKey);
      const processing = ['queued', 'processing'].includes(job.status);
      const failed = ['failed', 'stopped'].includes(job.status);
      let article = Array.from(progressJobList.querySelectorAll('[data-materialization-job-key]'))
        .find((item) => item.dataset.materializationJobKey === jobKey);
      if (!(article instanceof HTMLElement)) {
        article = document.createElement('article');
        article.dataset.materializationJobKey = jobKey;
        article.innerHTML = `
          <div class="auto-calculated-field-job-heading">
            <strong data-materialization-job-label></strong>
            <span data-materialization-job-state></span>
          </div>
          <div class="auto-calculated-field-progress-row">
            <div class="auto-calculated-field-progress-track" role="progressbar" aria-valuemin="0" aria-valuemax="100">
              <span class="auto-calculated-field-progress-bar"></span>
              <span class="auto-calculated-field-progress-percent"></span>
            </div>
          </div>
          <p class="form-note auto-calculated-field-job-message" data-materialization-job-message></p>
        `;
      }
      if (article !== insertionPoint) progressJobList.insertBefore(article, insertionPoint);
      insertionPoint = article.nextElementSibling;
      article.className = `auto-calculated-field-job${processing ? ' is-processing' : ''}${failed ? ' is-failed' : ''}`;
      const computedPercent = materializationJobProgressPercent(job);
      const previousPercent = Number(article.dataset.progressPercent || 0);
      const percent = job.status === 'processing' && article.dataset.progressStatus === 'processing'
        ? Math.max(previousPercent, computedPercent)
        : computedPercent;
      article.dataset.progressPercent = String(percent);
      article.dataset.progressStatus = String(job.status || '');
      const label = article.querySelector('[data-materialization-job-label]');
      const state = article.querySelector('[data-materialization-job-state]');
      const progressRow = article.querySelector('.auto-calculated-field-progress-row');
      const track = article.querySelector('.auto-calculated-field-progress-track');
      const bar = article.querySelector('.auto-calculated-field-progress-bar');
      const percentLabel = article.querySelector('.auto-calculated-field-progress-percent');
      const copy = article.querySelector('[data-materialization-job-message]');
      if (label instanceof HTMLElement) label.textContent = materializationJobLabel(job);
      const stateLabel = job.cancel_requested ? 'Stopping' : job.status === 'queued' ? 'Queued' : job.status === 'pending' ? 'Pending' : job.status === 'processing' ? 'In progress' : job.status === 'stopped' ? 'Stopped' : job.status === 'failed' ? 'Failed' : 'Up to date';
      if (state instanceof HTMLElement) state.textContent = `${stateLabel} · ${percent}%`;
      if (track instanceof HTMLElement) {
        track.setAttribute('aria-label', `${materializationJobLabel(job)} update`);
        track.setAttribute('aria-valuenow', String(percent));
      }
      if (bar instanceof HTMLElement && bar.style.width !== `${percent}%`) bar.style.width = `${percent}%`;
      if (percentLabel instanceof HTMLElement) percentLabel.textContent = `${percent}%`;
      if (copy instanceof HTMLElement) copy.textContent = job.error || job.message || 'All CDR tables are up to date.';
      const existingStop = progressRow?.querySelector('.auto-calculated-field-stop-button');
      if (processing && job.workspace_id) {
        const stop = existingStop instanceof HTMLButtonElement ? existingStop : document.createElement('button');
        if (!(existingStop instanceof HTMLButtonElement)) {
          stop.type = 'button';
          stop.className = 'auto-calculated-field-stop-button combined-dataset-stop-button';
          stop.textContent = 'Stop';
          stop.title = 'Stop materialization';
          stop.setAttribute('aria-label', stop.title);
          stop.addEventListener('click', async () => {
            const accepted = await showConfirmDialog(
              `Stop “${stop.dataset.jobLabel || 'Auto-calculated Fields'}”?`,
              {title: 'Stop materialization', confirmLabel: 'Stop materialization', tone: 'warning'},
            );
            if (!accepted) return;
            stop.disabled = true;
            try {
              const body = new URLSearchParams({task_id: stop.dataset.taskId || ''});
              const response = await fetch(stop.dataset.stopUrl || '', {
                method: 'POST', credentials: 'same-origin',
                headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json'}, body,
              });
              if (!response.ok) {
                const payload = await response.json().catch(() => ({}));
                throw new Error(payload.detail || 'The materialization task could not be stopped.');
              }
              if (state instanceof HTMLElement) state.textContent = `Stopping · ${article.dataset.progressPercent || 0}%`;
              window.setTimeout(refreshMaterializationProgress, 250);
            } catch (error) {
              stop.disabled = false;
              showInfoDialog(error instanceof Error ? error.message : 'The materialization task could not be stopped.', {
                title: 'Stop materialization failed', tone: 'error',
              });
            }
          });
          progressRow?.append(stop);
        }
        stop.dataset.jobLabel = materializationJobLabel(job);
        stop.dataset.taskId = job.id ? `auto-fields:${job.id}` : `auto-fields-state:${job.workspace_id}`;
        stop.dataset.stopUrl = `/api/background-tasks/${job.workspace_id}/stop`;
        stop.disabled = Boolean(job.cancel_requested);
      } else {
        existingStop?.remove();
      }
    });
    progressJobList.querySelectorAll('[data-materialization-job-key]').forEach((article) => {
      if (!retainedKeys.has(article.dataset.materializationJobKey || '')) article.remove();
    });
  };
  const refreshMaterializationProgress = async () => {
    if (!(progressPanel instanceof HTMLElement) || !progressPanel.dataset.statusUrl) return;
    try {
      const response = await fetch(progressPanel.dataset.statusUrl, {credentials: 'same-origin', cache: 'no-store'});
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || 'Unable to read materialization progress.');
      const listedJobs = Array.isArray(payload.jobs) ? payload.jobs : [];
      const activeJobs = listedJobs.length
        ? listedJobs
        : ['queued', 'processing'].includes(payload.status) ? [payload] : [];
      const jobs = activeJobs.length ? activeJobs : [payload];
      const processingJobs = activeJobs.filter((job) => job.status === 'processing');
      const queuedJobs = activeJobs.filter((job) => job.status === 'queued');
      const hasActiveJobs = processingJobs.length > 0 || queuedJobs.length > 0;
      const failed = !hasActiveJobs && jobs.some((job) => ['failed', 'stopped'].includes(job.status));
      const stopped = failed && jobs.some((job) => job.status === 'stopped');
      const pending = !hasActiveJobs && jobs.some((job) => job.status === 'pending');
      progressPanel.classList.toggle('is-processing', hasActiveJobs);
      progressPanel.classList.toggle('is-failed', failed);
      progressPanel.classList.toggle('is-stopped', stopped);
      if (progressStatus instanceof HTMLElement) {
        progressStatus.className = `status-pill status-${failed ? 'failed' : hasActiveJobs || pending ? 'processing' : 'ready'}`;
        progressStatus.textContent = stopped ? 'Stopped' : failed ? 'Failed' : hasActiveJobs
          ? `${processingJobs.length} in progress` : pending ? 'Pending' : 'Up to date';
      }
      if (progressQueuedStatus instanceof HTMLElement) {
        progressQueuedStatus.hidden = queuedJobs.length === 0;
        progressQueuedStatus.className = 'status-pill status-processing';
        progressQueuedStatus.textContent = `${queuedJobs.length} queued`;
      }
      renderMaterializationJobs(jobs);
      // When a job starts, changes state or ends, the Datasets tables (and the combined tables) refresh in place.
      const signature = activeJobs.map((job) => `${job.id}:${job.status}`).join('|');
      if (activeJobsSignature !== null && signature !== activeJobsSignature) {
        window.dispatchEvent(new CustomEvent('workspace-dataset-table-refresh-requested'));
      }
      activeJobsSignature = signature;
      if (progressTimer) window.clearTimeout(progressTimer);
      progressTimer = null;
    } catch (error) {
      renderMaterializationJobs([{
        status: 'failed', error: error.message || 'Materialization status is temporarily unavailable.',
      }]);
      if (progressTimer) window.clearTimeout(progressTimer);
      progressTimer = window.setTimeout(refreshMaterializationProgress, 5000);
    }
  };
  window.addEventListener('auto-calculated-field-job-status', refreshMaterializationProgress);
  // The card asks for its state when the tasks of the Auto-calculated Fields change, as the server sends them to every
  // page, instead of every 0.9 s while they ran and every 5 s while nothing ran (ticket #244).
  let tasksSignature = null;
  window.addEventListener('drivetest-analyzer:background-tasks', (event) => {
    const signature = activeWorkspaceTaskSignature(event.detail?.groups, ['auto-fields']);
    if (tasksSignature !== null && signature !== tasksSignature) void refreshMaterializationProgress();
    tasksSignature = signature;
  });
  refreshMaterializationProgress();
})();

// The Auto-calculated Fields button of PPT Designer opens the editor of the fields of the workspace.
document.querySelectorAll('[data-workspace-calculated-dimensions-panel]').forEach((host) => {
  host.querySelector('[data-workspace-manage-calculated-dimensions]')?.addEventListener('click', () => window.AutoCalculatedFields?.open({
    onChange: (fields) => { host.dataset.calculatedDimensions = JSON.stringify(fields); },
  }));
});

function limitSeriesCollectionByX(seriesCollection, xMaxOverride) {
  if (!Number.isFinite(Number(xMaxOverride))) return seriesCollection;
  return seriesCollection
    .map((item) => {
      const filteredLabels = [];
      const filteredSeries = [];
      (item.labels || []).forEach((label, index) => {
        if (Number(label) <= Number(xMaxOverride)) {
          filteredLabels.push(label);
          filteredSeries.push((item.series || [])[index]);
        }
      });
      return {...item, labels: filteredLabels, series: filteredSeries};
    })
    .filter((item) => item.labels.length > 0 && item.series.length > 0);
}

// Card-shaped tables are much easier to scan on a compact phone when their
// rows are bounded. The pager is deliberately client-side: each source table
// keeps its existing server/API pagination and this only controls the mobile
// card presentation of the rows already available to the page.
(() => {
  const selector = [
    'table.catalogue-workspace-table',
    'table.report-jobs-table', 'table.workspace-library-table', 'table.recovered-transfer-table',
    'table.operator-mappings-table',
    '.report-charts-grid',
  ].join(', ');
  const compactViewport = window.matchMedia('(max-width: 640px)');
  // Several cards on each page: five rows of a table, four charts.
  const pageSizeOf = (collection) => (collection.matches('.report-charts-grid') ? 4 : 5);
  const states = new WeakMap();
  let scheduled = false;
  // Each row is a compact card as those of Reporting (app.css): its name in bold on top with its state beside it, its
  // NR Mode, scope, slides, charts and filters as small chips, who made it and when in one small line, the other values
  // two per row under the names of their columns, the progress only while it is not done, and its actions at the
  // bottom. The roles go by the names of the columns; a cell without the name of its column takes it from the header
  // of the table (without the arrow of its column filter).
  const TITLE_COLUMNS = ['Workspace', 'Template name', 'PPT Design', 'Content', 'Name in the CDRs', 'Label', 'Operator', 'Field', 'Name'];
  const CARD_ROLES = {
    Actions: 'actions', Action: 'actions', Status: 'status', Progress: 'progress',
    'NR Mode': 'chip', Scope: 'chip', Slides: 'chip', Charts: 'chip', Filters: 'chip',
    ID: 'meta', 'Generated by': 'meta', Date: 'meta', 'Created at': 'meta',
  };
  const DONE_STATES = /^(ready|completed|done|finished)$/i;
  const columnName = (cell) => (cell.querySelector('.excel-column-filter-caption') || cell).textContent.replace(/[▾▼▴▲]/g, '').trim();
  const markCards = (table, rows) => {
    table.classList.add('is-phone-card-list');
    const headers = [...(table.tHead?.rows[0]?.cells || [])].map(columnName);
    rows.forEach((row) => {
      const cells = [...row.cells];
      cells.forEach((cell, index) => {
        if ((!cell.hasAttribute('data-label') || /[▾▼]/.test(cell.dataset.label)) && headers[index] && cell.colSpan === 1) cell.dataset.label = headers[index];
      });
      const title = TITLE_COLUMNS.map((label) => cells.find((cell) => cell.dataset.label === label)).find(Boolean);
      const status = cells.find((cell) => cell.dataset.label === 'Status');
      const done = DONE_STATES.test(status?.textContent.trim() || '');
      cells.forEach((cell) => {
        const role = cell === title ? 'title' : CARD_ROLES[cell.dataset.label] || '';
        if (role) cell.dataset.cardRole = role; else delete cell.dataset.cardRole;
        cell.toggleAttribute('data-card-hidden', role === 'progress' && done);
      });
    });
  };
  const cardRows = (collection) => {
    if (collection.matches('.report-charts-grid')) {
      return Array.from(collection.querySelectorAll(':scope > .report-chart-card'))
        .filter((card) => !card.hidden && !card.hasAttribute('data-mobile-card-pagination-ignore'));
    }
    return Array.from(collection.tBodies)
      .flatMap((body) => Array.from(body.rows))
      .filter((row) => !row.hidden
        && !row.classList.contains('database-empty-row')
        && !row.hasAttribute('data-app-log-no-results')
        && !row.hasAttribute('data-mobile-card-pagination-ignore')
        && !row.hasAttribute('data-mobile-card-section-header'));
  };

  // Section header rows are not cards of their own: they are shown only on
  // the pages that display one of the cards they introduce.
  const sectionHeaderRows = (collection) => Array.from(collection.querySelectorAll(':scope > tbody > tr[data-mobile-card-section-header]'));

  const refreshTable = (table) => {
    let state = states.get(table);
    if (!state) {
      const pager = document.createElement('nav');
      pager.className = 'mobile-card-pagination app-pager';
      pager.hidden = true;
      pager.setAttribute('aria-label', table.matches('.report-charts-grid') ? 'Chart pages' : 'Card pages');
      pager.innerHTML = '<button type="button" data-mobile-card-first aria-label="First page" title="First page"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 5v14M18 6l-6 6 6 6M12 6l-6 6 6 6"/></svg></button><button type="button" data-mobile-card-previous aria-label="Previous page" title="Previous page"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg></button><span data-mobile-card-page-label>Page 1 of 1</span><button type="button" data-mobile-card-next aria-label="Next page" title="Next page"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg></button><button type="button" data-mobile-card-last aria-label="Last page" title="Last page"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19 5v14M6 6l6 6-6 6M12 6l6 6-6 6"/></svg></button>';
      const placeAfter = table.closest('.table-wrap, .data-table-wrap, .queue-table-wrap, .database-editor-wrap, .catalogue-workspace-table-wrap') || table;
      placeAfter.insertAdjacentElement('afterend', pager);
      state = {page: 0, pager};
      states.set(table, state);
      pager.addEventListener('click', (event) => {
        const button = event.target.closest('button');
        if (!button) return;
        const rows = cardRows(table);
        const pageCount = Math.max(1, Math.ceil(rows.length / pageSizeOf(table)));
        const before = state.page;
        if (button.hasAttribute('data-mobile-card-first')) state.page = 0;
        if (button.hasAttribute('data-mobile-card-previous')) state.page = Math.max(0, state.page - 1);
        if (button.hasAttribute('data-mobile-card-next')) state.page = Math.min(pageCount - 1, state.page + 1);
        if (button.hasAttribute('data-mobile-card-last')) state.page = pageCount - 1;
        refreshTable(table);
        // Another page starts at its first card.
        if (state.page !== before) (table.closest('.table-wrap, .data-table-wrap, .queue-table-wrap, .catalogue-workspace-table-wrap') || table).scrollIntoView({block: 'start', behavior: 'smooth'});
      });
    }
    const rows = cardRows(table);
    const sectionHeaders = sectionHeaderRows(table);
    if (!compactViewport.matches) {
      [...rows, ...sectionHeaders].forEach((row) => row.classList.remove('mobile-card-page-hidden'));
      state.pager.hidden = true;
      return;
    }
    const pageSize = pageSizeOf(table);
    if (table.matches('table')) markCards(table, rows);
    const pageCount = Math.max(1, Math.ceil(rows.length / pageSize));
    state.page = Math.min(state.page, pageCount - 1);
    rows.forEach((row, index) => row.classList.toggle('mobile-card-page-hidden', Math.floor(index / pageSize) !== state.page));
    sectionHeaders.forEach((header) => {
      let onPage = false;
      for (let sibling = header.nextElementSibling; sibling && !sibling.hasAttribute('data-mobile-card-section-header'); sibling = sibling.nextElementSibling) {
        const index = rows.indexOf(sibling);
        if (index >= 0 && Math.floor(index / pageSize) === state.page) { onPage = true; break; }
      }
      header.classList.toggle('mobile-card-page-hidden', !onPage);
    });
    state.pager.hidden = rows.length <= pageSize;
    state.pager.querySelector('[data-mobile-card-page-label]').textContent = `Page ${state.page + 1} of ${pageCount}`;
    state.pager.querySelector('[data-mobile-card-first]').disabled = state.page === 0;
    state.pager.querySelector('[data-mobile-card-previous]').disabled = state.page === 0;
    state.pager.querySelector('[data-mobile-card-next]').disabled = state.page >= pageCount - 1;
    state.pager.querySelector('[data-mobile-card-last]').disabled = state.page >= pageCount - 1;
  };

  const refreshAll = () => document.querySelectorAll(selector).forEach(refreshTable);
  document.addEventListener('mobile-card-pagination:refresh', (event) => {
    const source = event.target;
    if (!(source instanceof Element)) return;
    const collection = source.closest(selector);
    if (!collection) return;
    const state = states.get(collection);
    if (event.detail?.reset && state) state.page = 0;
    refreshTable(collection);
  });
  const scheduleRefresh = () => {
    if (scheduled) return;
    scheduled = true;
    window.requestAnimationFrame(() => { scheduled = false; refreshAll(); });
  };
  compactViewport.addEventListener('change', scheduleRefresh);
  new MutationObserver((mutations) => {
    if (mutations.some((mutation) => mutation.type === 'childList' || mutation.attributeName === 'hidden')) scheduleRefresh();
  }).observe(document.body, {childList: true, subtree: true, attributes: true, attributeFilter: ['hidden']});
  refreshAll();
})();

// The colours of the CDR Analysis charts: those of the colour theme the user chose (CSS variables set on the page
// from the theme), else the historical defaults.
function cdrChartColours(svg) {
  const style = svg && window.getComputedStyle ? window.getComputedStyle(svg) : null;
  const read = (name, fallback) => (style ? style.getPropertyValue(name).trim() : '') || fallback;
  const series = read('--cdr-chart-series', '').split(',').map((value) => value.trim()).filter(Boolean);
  return {
    text: read('--cdr-chart-muted', '#526371'), axis: read('--cdr-chart-axis', '#9ab0bc'), ink: read('--cdr-chart-ink', '#334550'),
    bar: read('--cdr-chart-bar', '#dd653e'),
    palette: series.length ? series : ['#0b7a75', '#dd653e', '#245a96', '#b84d3a', '#6d46a8', '#228a5d', '#c78b1d', '#4d6a88'],
  };
}

function drawLineChart(svg, labels, series, width, height, padding, axisLabels = {}, xMaxOverride = null, xMinOverride = null, yRange = null) {
  const colours = cdrChartColours(svg);
  const palette = colours.palette;
  const rawSeriesCollection = Array.isArray(series) && series.length > 0 && typeof series[0] === 'object' && Array.isArray(series[0].series)
    ? series
    : [{name: 'CDF', labels, series}];
  const seriesCollection = limitSeriesCollectionByX(rawSeriesCollection, xMaxOverride);
  if (seriesCollection.length === 0) {
    svg.innerHTML = `<text x="50%" y="50%" text-anchor="middle" fill="${colours.text}">No chart data available</text>`;
    return;
  }
  const flatLabels = seriesCollection.flatMap((item) => item.labels || []);
  const flatSeries = seriesCollection.flatMap((item) => item.series || []);
  const dataMinX = Math.min(...flatLabels);
  const dataMaxX = Math.max(...flatLabels);
  const minX = Number.isFinite(Number(xMinOverride)) ? Number(xMinOverride) : dataMinX;
  const maxX = Number.isFinite(Number(xMaxOverride)) ? Number(xMaxOverride) : dataMaxX;
  const maxY = Math.max(...flatSeries, 1);
  // The legend leaves the top-right corner to the floating zoom controls and grows by rows.
  const legendColumns = Math.max(1, Math.floor((width - padding - 170) / 150));
  const legendRows = Math.ceil(seriesCollection.length / legendColumns);
  const legendHeight = seriesCollection.length > 1 ? legendRows * 18 + 12 : 0;
  const xAxisLabel = String(axisLabels.x || 'Metric value');
  const yAxisLabel = String(axisLabels.y || 'Cumulative probability');
  const leftPadding = padding + 26;
  const rightPadding = padding;
  const bottomPadding = padding + 30;
  const innerTop = padding + legendHeight;
  const innerWidth = width - leftPadding - rightPadding;
  const innerHeight = height - bottomPadding - innerTop;
  const domainMinX = Math.min(minX, maxX);
  const domainMaxX = Math.max(minX, maxX);
  const scaleX = (value) => leftPadding + ((value - domainMinX) / ((domainMaxX - domainMinX) || 1)) * innerWidth;
  // A box zoom narrows the probability range too; curves are clipped to the plot area.
  const minY = Number.isFinite(Number(yRange?.min)) ? Number(yRange.min) : 0;
  const topY = Number.isFinite(Number(yRange?.max)) ? Number(yRange.max) : maxY;
  const scaleY = (value) => height - bottomPadding - ((value - minY) / ((topY - minY) || 1)) * innerHeight;
  const xTicks = [domainMinX, (domainMinX + domainMaxX) / 2, domainMaxX];
  const yTicks = yRange ? [minY, (minY + topY) / 2, topY] : [0, 0.5, 1.0];
  const clipId = `cdf-clip-${Math.random().toString(36).slice(2, 9)}`;
  const xTickLabels = xTicks.map((value) => `
    <line x1="${scaleX(value)}" y1="${height - bottomPadding}" x2="${scaleX(value)}" y2="${height - bottomPadding + 6}" stroke="${colours.axis}" />
    <text x="${scaleX(value)}" y="${height - bottomPadding + 18}" text-anchor="middle" fill="${colours.text}" font-size="11">${formatAxisValue(value)}</text>
  `).join('');
  const yTickLabels = yTicks.map((value) => `
    <line x1="${leftPadding - 6}" y1="${scaleY(value)}" x2="${leftPadding}" y2="${scaleY(value)}" stroke="${colours.axis}" />
    <text x="${leftPadding - 10}" y="${scaleY(value) + 4}" text-anchor="end" fill="${colours.text}" font-size="11">${formatAxisValue(value)}</text>
  `).join('');
  const lines = seriesCollection.map((item, index) => {
    const color = item.color || palette[index % palette.length];
    const points = (item.labels || []).map((label, pointIndex) => `${scaleX(label)},${scaleY((item.series || [])[pointIndex])}`).join(' ');
    return `<polyline fill="none" stroke="${color}" stroke-width="3" points="${points}" />`;
  }).join('');
  const legend = seriesCollection.length > 1
    ? seriesCollection.map((item, index) => {
        const color = item.color || palette[index % palette.length];
        const x = padding + (index % legendColumns) * 150;
        const y = 18 + Math.floor(index / legendColumns) * 18;
        return `
          <circle cx="${x}" cy="${y}" r="5" fill="${color}"></circle>
          <text x="${x + 10}" y="${y + 4}" fill="${colours.text}" font-size="11">${String(item.name).slice(0, 20)}</text>
        `;
      }).join('')
    : `<text x="${padding}" y="18" fill="${colours.text}">CDF</text>`;
  // Geometry for the hover tooltip: the x value under the pointer and each curve's probability there.
  svg.chartGeometry = {
    kind: 'line', left: leftPadding, top: innerTop, width: innerWidth, height: innerHeight, minX: domainMinX, maxX: domainMaxX, minY, maxY: topY,
    series: seriesCollection.map((item, index) => ({name: item.name, color: item.color || palette[index % palette.length], labels: item.labels || [], series: item.series || []})),
  };
  svg.innerHTML = `
    <line x1="${leftPadding}" y1="${height - bottomPadding}" x2="${width - rightPadding}" y2="${height - bottomPadding}" stroke="${colours.axis}" />
    <line x1="${leftPadding}" y1="${innerTop}" x2="${leftPadding}" y2="${height - bottomPadding}" stroke="${colours.axis}" />
    <line class="chart-hover-guide" x1="0" y1="${innerTop}" x2="0" y2="${height - bottomPadding}" stroke="${colours.text}" stroke-dasharray="4 4" visibility="hidden" />
    ${xTickLabels}
    ${yTickLabels}
    ${legend}
    <clipPath id="${clipId}"><rect x="${leftPadding}" y="${innerTop}" width="${innerWidth}" height="${innerHeight}"></rect></clipPath>
    <g clip-path="url(#${clipId})">${lines}</g>
    <text x="${leftPadding + innerWidth / 2}" y="${height - 4}" text-anchor="middle" fill="${colours.text}" font-size="12" font-weight="600">${xAxisLabel}</text>
    <text x="16" y="${innerTop + innerHeight / 2}" text-anchor="middle" fill="${colours.text}" font-size="12" font-weight="600" transform="rotate(-90 16 ${innerTop + innerHeight / 2})">${yAxisLabel}</text>
  `;
}

function drawBarChart(svg, labels, series, width, height, padding, axisLabels = {}, colors = []) {
  const colours = cdrChartColours(svg);
  const numericSeries = series.map((value) => Number(value)).filter((value) => Number.isFinite(value));
  const maxValue = numericSeries.length > 0 ? Math.max(...numericSeries) : 1;
  const yAxisLabel = String(axisLabels.y || 'Mean metric');
  const leftPadding = padding + 26;
  const topPadding = padding;
  const innerWidth = width - leftPadding - padding;
  const barWidth = innerWidth / labels.length;
  // Labels that do not fit under their bar are rotated, and shortened only when even that is not enough.
  const longestLabel = Math.max(...labels.map((label) => String(label).length), 1);
  const rotateLabels = longestLabel * 6.4 > barWidth - 4;
  const labelChars = rotateLabels ? 22 : Math.max(4, Math.floor((barWidth - 4) / 6.4));
  const shortLabel = (label) => (String(label).length > labelChars ? `${String(label).slice(0, labelChars - 1)}…` : String(label));
  const bottomPadding = padding + 18 + (rotateLabels ? Math.min(longestLabel, labelChars) * 4.2 : 0);
  const innerHeight = height - topPadding - bottomPadding;
  const bars = labels.map((label, index) => {
    const value = series[index];
    const scaledHeight = ((Number(value) || 0) / (maxValue || 1)) * innerHeight;
    const x = leftPadding + index * barWidth + 8;
    const y = height - bottomPadding - scaledHeight;
    const textX = x + Math.max(barWidth - 16, 24) / 2;
    const valueLabel = Number.isFinite(Number(value)) ? Number(value).toFixed(Math.abs(Number(value)) >= 100 ? 0 : 2).replace(/\.00$/, '') : String(value);
    const valueY = scaledHeight > 28 ? y + 18 : Math.max(y - 8, topPadding + 12);
    const valueFill = scaledHeight > 28 ? 'rgba(255,255,255,0.96)' : colours.ink;
    const labelY = height - bottomPadding + 16;
    const tip = escapeChartText(`${label}: ${Number.isFinite(Number(value)) ? Number(value).toFixed(2) : value}`);
    return `
      <rect x="${x}" y="${y}" width="${Math.max(barWidth - 16, 24)}" height="${scaledHeight}" rx="10" fill="${colors[index] || colours.bar}" data-chart-tip="${tip}"></rect>
      <text x="${textX}" y="${valueY}" text-anchor="middle" fill="${valueFill}" font-size="11" font-weight="700" pointer-events="none">${valueLabel}</text>
      ${rotateLabels
        ? `<text x="${textX}" y="${labelY}" text-anchor="end" fill="${colours.text}" font-size="11" transform="rotate(-35 ${textX} ${labelY})" data-chart-tip="${tip}">${escapeChartText(shortLabel(label))}</text>`
        : `<text x="${textX}" y="${labelY}" text-anchor="middle" fill="${colours.text}" font-size="11" data-chart-tip="${tip}">${escapeChartText(shortLabel(label))}</text>`}
    `;
  }).join('');
  svg.chartGeometry = {kind: 'bar', left: leftPadding, top: topPadding, width: innerWidth, height: innerHeight};
  svg.innerHTML = `
    <line x1="${leftPadding}" y1="${height - bottomPadding}" x2="${width - padding}" y2="${height - bottomPadding}" stroke="${colours.axis}" />
    <line x1="${leftPadding}" y1="${topPadding}" x2="${leftPadding}" y2="${height - bottomPadding}" stroke="${colours.axis}" />
    ${bars}
    <text x="16" y="${topPadding + innerHeight / 2}" text-anchor="middle" fill="${colours.text}" font-size="12" font-weight="600" transform="rotate(-90 16 ${topPadding + innerHeight / 2})">${yAxisLabel}</text>
  `;
}

function escapeChartText(value) {
  return String(value ?? '').replace(/[&<>"']/g, (character) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[character]));
}

// One tooltip for every CDR Analysis chart: bar values, and the CDF probability of each curve at the pointer.
const chartTooltip = (() => {
  let node = null;
  let owner = null;
  let watchdog = 0;
  const element = () => {
    if (!node) { node = document.createElement('div'); node.className = 'chart-tooltip'; node.hidden = true; document.body.append(node); }
    return node;
  };
  const hide = () => {
    if (node) node.hidden = true;
    owner?.querySelector('.chart-hover-guide')?.setAttribute('visibility', 'hidden');
    owner = null;
    window.clearInterval(watchdog); watchdog = 0;
  };
  return {
    show(event, html) {
      const tip = element();
      tip.innerHTML = html; tip.hidden = false;
      const x = Math.min(event.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
      const y = Math.max(8, event.clientY - tip.offsetHeight - 12);
      tip.style.left = `${x}px`; tip.style.top = `${y}px`;
      // A fast exit can skip the leave events: while visible, check that the last pointer position is still on the chart.
      owner = event.currentTarget instanceof Element ? event.currentTarget : event.target.closest?.('.chart-svg');
      if (!watchdog) {
        watchdog = window.setInterval(() => {
          const box = owner?.getBoundingClientRect();
          const inside = box && pointer.x >= box.left && pointer.x <= box.right && pointer.y >= box.top && pointer.y <= box.bottom;
          // Either signal is enough: browsers keep one of them up to date when the pointer leaves fast.
          if (!owner || !owner.isConnected || !pointer.inWindow || !inside || !owner.matches(':hover')) hide();
        }, 120);
      }
    },
    hide,
  };
})();
// Where the pointer is anywhere in the page, and whether it is still in the window.
const pointer = {x: -1, y: -1, inWindow: true};
const trackPointer = (event) => { pointer.x = event.clientX; pointer.y = event.clientY; pointer.inWindow = true; };
document.addEventListener('pointermove', trackPointer, {passive: true, capture: true});
document.addEventListener('mousemove', trackPointer, {passive: true, capture: true});
document.addEventListener('mouseout', (event) => {
  if (!event.relatedTarget) { pointer.inWindow = false; chartTooltip.hide(); }
}, {passive: true});
document.documentElement.addEventListener('mouseleave', () => { pointer.inWindow = false; chartTooltip.hide(); });
document.addEventListener('visibilitychange', () => chartTooltip.hide());
document.addEventListener('pointerup', (event) => { if (!event.target.closest?.('.chart-svg')) chartTooltip.hide(); }, {passive: true});
// The tooltip never outlives the pointer over its chart: leaving the chart, scrolling or switching window hides it.
document.addEventListener('pointermove', (event) => { if (!event.target.closest?.('.chart-svg')) chartTooltip.hide(); }, {passive: true});
window.addEventListener('scroll', () => chartTooltip.hide(), {passive: true, capture: true});
window.addEventListener('wheel', () => chartTooltip.hide(), {passive: true, capture: true});
window.addEventListener('touchmove', () => chartTooltip.hide(), {passive: true, capture: true});
window.addEventListener('blur', () => chartTooltip.hide());

function cdfProbabilityAt(labels, series, x) {
  let low = 0; let high = labels.length - 1; let found = -1;
  while (low <= high) {
    const middle = (low + high) >> 1;
    if (Number(labels[middle]) <= x) { found = middle; low = middle + 1; } else { high = middle - 1; }
  }
  return found < 0 ? 0 : Number(series[found]);
}

function setupChartInteractions(container) {
  const svg = container.querySelector('.chart-svg');
  if (!svg || svg.dataset.chartInteractive === '1') return;
  svg.dataset.chartInteractive = '1';
  let dragging = false;
  svg.addEventListener('mousemove', (event) => {
    const target = event.target.closest?.('[data-chart-tip]');
    if (target) { chartTooltip.show(event, target.dataset.chartTip); return; }
    const geometry = svg.chartGeometry;
    const guide = svg.querySelector('.chart-hover-guide');
    if (!geometry || geometry.kind !== 'line' || dragging) { chartTooltip.hide(); return; }
    const box = svg.getBoundingClientRect();
    const viewBoxWidth = svg.viewBox.baseVal.width || box.width;
    const viewBoxHeight = svg.viewBox.baseVal.height || box.height;
    const px = (event.clientX - box.left) * (viewBoxWidth / box.width);
    const py = (event.clientY - box.top) * (viewBoxHeight / box.height);
    if (px < geometry.left || px > geometry.left + geometry.width || py < geometry.top || py > geometry.top + geometry.height) {
      chartTooltip.hide(); guide?.setAttribute('visibility', 'hidden'); return;
    }
    const x = geometry.minX + ((px - geometry.left) / (geometry.width || 1)) * (geometry.maxX - geometry.minX);
    guide?.setAttribute('x1', px); guide?.setAttribute('x2', px); guide?.setAttribute('visibility', 'visible');
    const rows = geometry.series.map((item) => `<span><i style="background:${item.color}"></i>${escapeChartText(item.name)}: <strong>${(cdfProbabilityAt(item.labels, item.series, x) * 100).toFixed(1)}%</strong></span>`);
    chartTooltip.show(event, `<strong>${escapeChartText(formatAxisValue(x))}</strong>${rows.join('')}`);
  });
  const hideHover = () => { chartTooltip.hide(); svg.querySelector('.chart-hover-guide')?.setAttribute('visibility', 'hidden'); };
  svg.addEventListener('mouseleave', hideHover);
  svg.addEventListener('pointerleave', hideHover);
  container.addEventListener('pointerleave', hideHover);
  // Zoom controls as in PPT Designer: −, level, + and reset; the chart scrolls horizontally when zoomed.
  const viewport = document.createElement('div');
  viewport.className = 'chart-zoom-viewport';
  svg.before(viewport); viewport.append(svg);
  const controls = document.createElement('div');
  controls.className = 'chart-zoom'; controls.setAttribute('role', 'group'); controls.setAttribute('aria-label', 'Chart zoom');
  const button = (text, title) => { const item = document.createElement('button'); item.type = 'button'; item.textContent = text; item.title = title; item.setAttribute('aria-label', title); return item; };
  const zoomOut = button('−', 'Zoom out'); const zoomIn = button('+', 'Zoom in'); const reset = button('↺', 'Reset zoom');
  const level = document.createElement('output'); level.className = 'chart-zoom-level';
  const apply = (value) => {
    const zoom = Math.max(1, Math.min(4, value));
    container.dataset.chartZoom = String(zoom);
    level.textContent = `${Math.round(zoom * 100)}%`;
    zoomOut.disabled = zoom <= 1; reset.disabled = zoom <= 1 && !container.dataset.cdfYMax; zoomIn.disabled = zoom >= 4;
    drawChart(container);
  };
  zoomOut.addEventListener('click', () => apply((Number(container.dataset.chartZoom) || 1) - 0.5));
  zoomIn.addEventListener('click', () => apply((Number(container.dataset.chartZoom) || 1) + 0.5));
  reset.addEventListener('click', () => {
    // Back to the whole chart: no box zoom and the X range of the slider.
    ['cdfXMin', 'cdfXMax', 'cdfYMin', 'cdfYMax'].forEach((key) => { delete container.dataset[key]; });
    if (container.syncCdfRange) {
      const payload = JSON.parse(container.dataset.chart || '{}');
      container.syncCdfRange(Number(payload.x_view_min_default ?? payload.x_min), Number(payload.x_view_max_default ?? payload.x_max));
    }
    apply(1);
  });
  // Box zoom as in PPT Designer: drag a rectangle over the chart to zoom into it.
  const toViewBox = (event) => {
    const box = svg.getBoundingClientRect();
    return {
      x: (event.clientX - box.left) * ((svg.viewBox.baseVal.width || box.width) / box.width),
      y: (event.clientY - box.top) * ((svg.viewBox.baseVal.height || box.height) / box.height),
    };
  };
  svg.addEventListener('pointerdown', (event) => {
    const geometry = svg.chartGeometry;
    if (event.button !== 0 || !geometry) return;
    const start = toViewBox(event);
    if (start.x < geometry.left || start.x > geometry.left + geometry.width || start.y < geometry.top || start.y > geometry.top + geometry.height) return;
    event.preventDefault();
    dragging = true; chartTooltip.hide();
    const rect = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
    rect.setAttribute('class', 'chart-zoom-box');
    svg.append(rect);
    const clamp = (point) => ({
      x: Math.max(geometry.left, Math.min(geometry.left + geometry.width, point.x)),
      y: Math.max(geometry.top, Math.min(geometry.top + geometry.height, point.y)),
    });
    let end = start;
    const move = (moveEvent) => {
      end = clamp(toViewBox(moveEvent));
      const top = geometry.kind === 'bar' ? geometry.top : Math.min(start.y, end.y);
      const bottom = geometry.kind === 'bar' ? geometry.top + geometry.height : Math.max(start.y, end.y);
      rect.setAttribute('x', Math.min(start.x, end.x)); rect.setAttribute('width', Math.abs(end.x - start.x));
      rect.setAttribute('y', top); rect.setAttribute('height', bottom - top);
    };
    const up = () => {
      window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); window.removeEventListener('pointercancel', up);
      rect.remove(); dragging = false;
      const x0 = Math.min(start.x, end.x); const x1 = Math.max(start.x, end.x);
      if (x1 - x0 < 6) return;
      if (geometry.kind === 'line') {
        const valueAt = (x) => geometry.minX + ((x - geometry.left) / (geometry.width || 1)) * (geometry.maxX - geometry.minX);
        const probabilityAt = (y) => geometry.minY + ((geometry.top + geometry.height - y) / (geometry.height || 1)) * (geometry.maxY - geometry.minY);
        const y0 = Math.min(start.y, end.y); const y1 = Math.max(start.y, end.y);
        if (y1 - y0 >= 6) { container.dataset.cdfYMin = String(probabilityAt(y1)); container.dataset.cdfYMax = String(probabilityAt(y0)); }
        else { container.dataset.cdfYMin = String(geometry.minY); container.dataset.cdfYMax = String(geometry.maxY); }
        // The X range also moves the two handles of the visible range.
        if (container.syncCdfRange) container.syncCdfRange(valueAt(x0), valueAt(x1));
        else { container.dataset.cdfXMin = String(valueAt(x0)); container.dataset.cdfXMax = String(valueAt(x1)); }
        apply(Number(container.dataset.chartZoom) || 1);
        return;
      }
      // Bars: widen the chart so the selected bars fill the view, then scroll to them.
      const startFraction = x0 / (svg.viewBox.baseVal.width || 1);
      const span = (x1 - x0) / (svg.viewBox.baseVal.width || 1);
      const current = Number(container.dataset.chartZoom) || 1;
      apply(Math.min(current / Math.max(span, 0.0625), 4));
      requestAnimationFrame(() => { viewport.scrollLeft = startFraction * viewport.scrollWidth; });
    };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up); window.addEventListener('pointercancel', up);
  });
  controls.append(zoomOut, level, zoomIn, reset);
  container.append(controls);
  apply(Number(container.dataset.chartZoom) || 1);
}

function drawChart(container) {
  const payload = JSON.parse(container.dataset.chart || '{"labels":[],"series":[],"type":"line"}');
  const svg = container.querySelector('.chart-svg');
  const labels = payload.labels || [];
  const series = payload.series || [];
  const seriesCollection = payload.series_collection || [];
  const hasLineData = (labels.length > 0 && series.length > 0) || seriesCollection.length > 0;
  if (!svg || (payload.type === 'line' ? !hasLineData : (labels.length === 0 || series.length === 0))) {
    if (svg) {
      svg.innerHTML = '<text x="50%" y="50%" text-anchor="middle" fill="#526371">No chart data available</text>';
    }
    return;
  }
  // Zoom widens the drawing inside a scrollable viewport, keeping text at its size.
  const zoom = Math.max(1, Number(container.dataset.chartZoom) || 1);
  const width = 600 * zoom;
  svg.style.width = zoom > 1 ? `${zoom * 100}%` : '';
  const isCdfChart = container.dataset.chartKind === 'cdf';
  const height = isCdfChart ? 280 : Math.max(Math.round(svg.getBoundingClientRect().height || 280), 280);
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  const padding = 34;
  if (payload.type === 'bar') {
    drawBarChart(svg, labels, series, width, height, padding, {y: payload.y_axis_label}, payload.colors || []);
    return;
  }
  const activeXMax = Number(container.dataset.cdfXMax || payload.x_view_max_default || payload.x_max);
  drawLineChart(
    svg,
    labels,
    seriesCollection.length > 0 ? seriesCollection : series,
    width,
    height,
    padding,
    {x: payload.x_axis_label, y: payload.y_axis_label},
    activeXMax,
    Number.isFinite(Number(container.dataset.cdfXMin)) && container.dataset.cdfXMin !== '' ? Number(container.dataset.cdfXMin) : 0,
    container.dataset.cdfYMax ? {min: Number(container.dataset.cdfYMin), max: Number(container.dataset.cdfYMax)} : null,
  );
}

function setupCdfRangeControls(root = document) {
  // Visible X range with two handles: the start and the end of the CDF axis.
  root.querySelectorAll('.chart-card[data-chart-kind="cdf"]').forEach((container) => {
    if (container.dataset.cdfRangeReady) return;
    container.dataset.cdfRangeReady = '1';
    const payload = JSON.parse(container.dataset.chart || '{"labels":[],"series":[],"type":"line"}');
    const control = container.querySelector('[data-cdf-range-control]');
    const slider = container.querySelector('[data-cdf-range-slider]');
    const minSlider = container.querySelector('[data-cdf-range-min-slider]');
    const dual = container.querySelector('[data-cdf-range-dual]');
    const valueNode = container.querySelector('[data-cdf-range-value]');
    const xMin = Number(payload.x_min);
    const xMax = Number(payload.x_max);
    const defaultXMax = Number(payload.x_view_max_default);

    if (!control || !slider || !Number.isFinite(xMin) || !Number.isFinite(xMax) || xMax <= xMin) {
      if (control) control.hidden = true;
      return;
    }
    const step = Math.max((xMax - xMin) / 400, 0.0001);
    [minSlider, slider].forEach((input) => {
      if (!input) return;
      input.min = String(xMin); input.max = String(xMax); input.step = String(step);
    });
    slider.value = String(Number.isFinite(defaultXMax) ? defaultXMax : xMax);
    const defaultXMin = Number(payload.x_view_min_default);
    if (minSlider) minSlider.value = String(Number.isFinite(defaultXMin) ? defaultXMin : xMin);

    const updateRangeUi = (event) => {
      let low = minSlider ? Number(minSlider.value) : xMin;
      let high = Number(slider.value);
      // The handles never cross: the one being moved stops next to the other.
      if (high - low < step) {
        if (event?.target === minSlider) { low = high - step; minSlider.value = String(low); }
        else { high = low + step; slider.value = String(high); }
      }
      container.dataset.cdfXMin = String(low);
      container.dataset.cdfXMax = String(high);
      if (dual) {
        dual.style.setProperty('--from', `${((low - xMin) / (xMax - xMin)) * 100}%`);
        dual.style.setProperty('--to', `${((high - xMin) / (xMax - xMin)) * 100}%`);
      }
      if (valueNode) valueNode.textContent = `${formatAxisValue(low)} -> ${formatAxisValue(high)}`;
      drawChart(container);
    };
    container.syncCdfRange = (low, high) => {
      if (minSlider) minSlider.value = String(low);
      slider.value = String(high);
      updateRangeUi();
    };

    control.hidden = false;
    [minSlider, slider].forEach((input) => {
      input?.addEventListener('input', updateRangeUi);
      input?.addEventListener('change', updateRangeUi);
    });
    updateRangeUi();
  });
}

document.querySelectorAll('[data-chart]').forEach((container) => { drawChart(container); setupChartInteractions(container); });

// The colour theme of CDR Analysis: another one recolours the charts at once and is kept for the next visit and the
// PowerPoint and Word exports.
(() => {
  const select = document.querySelector('[data-cdr-theme-select]');
  const stack = document.querySelector('.datasets-analysis-stack');
  const tokensNode = document.getElementById('cdr-chart-tokens');
  if (!select || !stack || !tokensNode) return;
  const tokens = JSON.parse(tokensNode.textContent || '{}');
  select.addEventListener('change', () => {
    const theme = select.value;
    if (!tokens[theme] || theme === stack.dataset.cdrTheme) return;
    Object.entries(tokens[theme]).forEach(([name, value]) => stack.style.setProperty(name, value));
    stack.dataset.cdrTheme = theme;
    stack.querySelectorAll('[data-chart]').forEach((container) => drawChart(container));
    fetch('/api/cdr-analysis/theme', {
      method: 'PUT', credentials: 'same-origin', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({theme}),
    }).catch(() => {});
  });
})();
setupCdfRangeControls();

document.querySelectorAll('[data-horizontal-wheel-scroll]').forEach((container) => {
  container.addEventListener('wheel', (event) => {
    if (!event.shiftKey || container.scrollWidth <= container.clientWidth) return;
    event.preventDefault();
    container.scrollLeft += event.deltaY || event.deltaX;
  }, {passive: false});
});

const initializeServerDatasetPreview = (toolbar) => {
  const panel = toolbar.closest('.dataset-preview-panel');
  const table = panel?.querySelector('[data-server-preview-table]');
  const tbody = table?.querySelector('tbody');
  const headers = Array.from(table?.querySelectorAll('thead th') || []);
  const clearFilters = panel?.querySelector('[data-preview-clear-filters]');
  const clearFiltersLabel = clearFilters?.querySelector('[data-preview-clear-label]');
  const filterStatus = panel?.querySelector('[data-preview-filter-status]');
  const filteringStatus = document.querySelector('[data-preview-filtering-status]');
  const filteringStatusText = filteringStatus?.querySelector('[data-preview-filtering-text]');
  const columnSearch = toolbar.querySelector('[data-server-preview-column-search]');
  const exportButton = toolbar.querySelector('[data-server-preview-export]');
  const tagFilter = toolbar.querySelector('[data-preview-tag-filter]');
  const tagFilterToggle = tagFilter?.querySelector('[data-preview-tag-filter-toggle]');
  const tagFilterLabel = tagFilterToggle?.querySelector('[data-preview-tag-filter-label]');
  const tagFilterMenu = tagFilter?.querySelector('[data-preview-tag-filter-menu]');
  const tagFilterAll = tagFilterMenu?.querySelector('[data-preview-tag-filter-all]');
  const tagItems = Array.from(panel?.querySelectorAll('[data-preview-column-tag-item]') || []);
  const tagStrip = panel?.querySelector('[data-preview-column-tag-strip]');
  const tableWrap = panel?.querySelector('.dataset-preview-table-wrap');
  const rowPill = panel?.querySelector('[data-preview-row-pill]');
  const pageStatus = panel?.querySelector('[data-preview-page-status]');
  const firstPage = panel?.querySelector('[data-preview-first-page]');
  const previousPage = panel?.querySelector('[data-preview-previous-page]');
  const nextPage = panel?.querySelector('[data-preview-next-page]');
  const lastPage = panel?.querySelector('[data-preview-last-page]');
  if (!table || !tbody || !headers.length || !clearFilters) return;

  const endpoint = toolbar.dataset.endpoint;
  const pageSize = Number(toolbar.dataset.pageSize || 100);
  const columnFilters = new Map();
  toolbar.previewColumnFilters = () => Object.fromEntries(
    Array.from(columnFilters, ([column, values]) => [column, Array.from(values)]),
  );
  const selectedTags = new Set();
  let currentPage = 0;
  let filteredTotal = Number(toolbar.dataset.totalRows || 0);
  let unfilteredTotal = filteredTotal;
  let openColumnMenu = null;
  let requestSequence = 0;
  const formatRowCount = value => new Intl.NumberFormat('en-US').format(Number(value) || 0);
  const termsFor = (value) => String(value || '').split(',').map((term) => term.trim().toLocaleLowerCase()).filter(Boolean);

  const applyColumnSearch = () => {
    const terms = termsFor(columnSearch?.value);
    headers.forEach((header, index) => {
      const label = (header.dataset.columnLabel || header.dataset.columnName || '').toLocaleLowerCase();
      const matchesName = !terms.length || terms.some((term) => label.includes(term));
      const matchesTag = !selectedTags.size || Array.from(selectedTags).some((tag) => (
        tag === (header.dataset.columnKind || '')
        || (tag === 'PINNED' && header.dataset.columnPinned === 'true')
        || (tag === 'UN_PINNED' && header.dataset.columnPinned !== 'true')
      ));
      const visible = matchesName && matchesTag;
      header.hidden = !visible;
      if (tagItems[index]) tagItems[index].hidden = !visible;
      Array.from(tbody.rows).forEach((row) => {
        if (row.cells[index]) row.cells[index].hidden = !visible;
      });
    });
    updateControls(tbody.rows.length);
    requestAnimationFrame(() => requestAnimationFrame(syncTagStrip));
  };

  const syncTagStrip = () => {
    if (!tagStrip || !tableWrap) return;
    tagItems.forEach((item) => { item.style.width = ''; });
    tagStrip.style.width = `${table.scrollWidth}px`;
    headers.forEach((header, index) => {
      if (tagItems[index]) tagItems[index].style.width = `${header.getBoundingClientRect().width}px`;
    });
    tagStrip.style.transform = `translateX(${-tableWrap.scrollLeft}px)`;
  };

  const closeColumnMenu = () => {
    if (!openColumnMenu) return;
    openColumnMenu.trigger.setAttribute('aria-expanded', 'false');
    openColumnMenu.menu.remove();
    openColumnMenu = null;
  };

  const updateControls = (rowCount) => {
    const activeFilters = columnFilters.size;
    if (clearFiltersLabel) clearFiltersLabel.textContent = `Clear ${activeFilters} Filter${activeFilters === 1 ? '' : 's'}`;
    clearFilters.disabled = activeFilters === 0;
    const totalPages = Math.max(1, Math.ceil(filteredTotal / pageSize));
    const start = filteredTotal ? currentPage * pageSize + 1 : 0;
    const end = filteredTotal ? start + rowCount - 1 : 0;
    if (filterStatus) {
      const rowSummary = activeFilters
        ? `Showing ${formatRowCount(start)}-${formatRowCount(end)} of ${formatRowCount(filteredTotal)} matching rows (${formatRowCount(unfilteredTotal)} total)`
        : `Showing ${formatRowCount(start)}-${formatRowCount(end)} of ${formatRowCount(unfilteredTotal)} rows`;
      const visibleColumns = headers.filter((header) => !header.hidden).length;
      filterStatus.textContent = `${rowSummary} · ${formatRowCount(visibleColumns)} of ${formatRowCount(headers.length)} columns`;
    }
    if (rowPill) rowPill.textContent = `${formatRowCount(rowCount)} rows shown`;
    if (pageStatus) pageStatus.textContent = `Page ${currentPage + 1} of ${totalPages}`;
    if (firstPage) firstPage.disabled = currentPage === 0;
    if (previousPage) previousPage.disabled = currentPage === 0;
    if (nextPage) nextPage.disabled = currentPage >= totalPages - 1;
    if (lastPage) lastPage.disabled = currentPage >= totalPages - 1;
    headers.forEach((header) => header.classList.toggle('has-value-filter', columnFilters.has(header.dataset.columnName)));
  };

  const setLoading = (loading, message = 'Loading dataset…') => {
    toolbar.setAttribute('aria-busy', String(loading));
    if (filteringStatusText) filteringStatusText.textContent = message;
    if (filteringStatus) filteringStatus.hidden = !loading;
    [firstPage, previousPage, nextPage, lastPage].forEach((button) => {
      if (button && loading) button.disabled = true;
    });
  };

  const requestPreview = async (page, filterColumn = null) => {
    if (typeof toolbar.previewRequest === 'function') {
      return toolbar.previewRequest({
        page,
        column_filters: Object.fromEntries(Array.from(columnFilters, ([column, values]) => [column, Array.from(values)])),
        filter_column: filterColumn,
      });
    }
    const response = await fetch(endpoint, {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest'},
      body: JSON.stringify({
        page,
        column_filters: Object.fromEntries(Array.from(columnFilters, ([column, values]) => [column, Array.from(values)])),
        filter_column: filterColumn,
      }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || 'Unable to load the dataset preview.');
    return payload;
  };

  const exportPreview = async () => {
    if (!exportButton || !endpoint || exportButton.disabled) return;
    exportButton.disabled = true;
    showLoadingOverlay('Exporting Dataset', 'Please wait while the filtered rows are written to CSV.');
    try {
      const response = await fetch(endpoint, {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest'},
        body: JSON.stringify({
          column_filters: Object.fromEntries(Array.from(columnFilters, ([column, values]) => [column, Array.from(values)])),
          download: true,
        }),
      });
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new Error(payload.detail || 'Unable to export the dataset preview.');
      }
      const disposition = response.headers.get('content-disposition') || '';
      const filename = disposition.match(/filename="?([^";]+)"?/i)?.[1] || 'dataset-preview.csv';
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url; link.download = filename;
      document.body.append(link); link.click(); link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      showInfoDialog(error.message || 'Unable to export the dataset preview.', {title: 'Export CSV', tone: 'error'});
    } finally {
      hideLoadingOverlay();
      exportButton.disabled = false;
    }
  };

  const renderRows = (rows) => {
    tbody.replaceChildren();
    rows.forEach((row) => {
      const tr = document.createElement('tr');
      headers.forEach((header) => {
        const td = document.createElement('td');
        td.textContent = row[header.dataset.columnName] ?? '';
        ['gcid-column', 'vendor-column', 'derived-cdr-column', 'analysis-derived-cdr-column', 'main-cdr-column', 'auto-calculated-preview-column'].forEach((className) => {
          if (header.classList.contains(className)) td.classList.add(className);
        });
        tr.append(td);
      });
      tbody.append(tr);
    });
    applyColumnSearch();
  };

  const loadPage = async (page, message = 'Loading dataset…') => {
    const sequence = ++requestSequence;
    const horizontalPosition = (() => {
      if (!tableWrap) return {scrollLeft: 0, columnName: '', inset: 0};
      const viewportLeft = tableWrap.getBoundingClientRect().left;
      const anchor = headers.find((header) => !header.hidden && header.getBoundingClientRect().right > viewportLeft);
      return {
        scrollLeft: tableWrap.scrollLeft,
        columnName: anchor?.dataset.columnName || '',
        inset: anchor ? Math.max(0, viewportLeft - anchor.getBoundingClientRect().left) : 0,
      };
    })();
    setLoading(true, message);
    closeColumnMenu();
    try {
      const payload = await requestPreview(page);
      if (sequence !== requestSequence) return;
      currentPage = Number(payload.page || 0);
      filteredTotal = Number(payload.total || 0);
      unfilteredTotal = Number(payload.unfiltered_total || 0);
      const rows = Array.isArray(payload.rows) ? payload.rows : [];
      renderRows(rows);
      updateControls(rows.length);
      const restoreHorizontalOffset = () => {
        if (sequence !== requestSequence || !tableWrap) return;
        const anchor = horizontalPosition.columnName
          ? headers.find((header) => header.dataset.columnName === horizontalPosition.columnName)
          : null;
        if (anchor && !anchor.hidden) {
          const viewportLeft = tableWrap.getBoundingClientRect().left;
          const anchorContentLeft = anchor.getBoundingClientRect().left - viewportLeft + tableWrap.scrollLeft;
          tableWrap.scrollLeft = anchorContentLeft + horizontalPosition.inset;
        } else {
          tableWrap.scrollLeft = horizontalPosition.scrollLeft;
        }
        syncTagStrip();
      };
      restoreHorizontalOffset();
      requestAnimationFrame(() => requestAnimationFrame(restoreHorizontalOffset));
    } catch (error) {
      showInfoDialog(error.message || 'Unable to load the dataset preview.', {title: 'Dataset preview', tone: 'error'});
      updateControls(tbody.rows.length);
    } finally {
      if (sequence === requestSequence) setLoading(false);
    }
  };

  const positionMenu = (menu, trigger) => {
    const bounds = trigger.getBoundingClientRect();
    const width = Math.min(320, window.innerWidth - 20);
    menu.style.width = `${width}px`;
    menu.style.left = `${Math.max(10, Math.min(bounds.left, window.innerWidth - width - 10))}px`;
    const preferredTop = bounds.bottom + 5;
    const menuHeight = menu.offsetHeight;
    menu.style.top = `${preferredTop + menuHeight <= window.innerHeight - 10 ? preferredTop : Math.max(10, bounds.top - menuHeight - 5)}px`;
  };

  const openValueMenu = async (header, trigger) => {
    if (openColumnMenu?.trigger === trigger) {
      closeColumnMenu();
      return;
    }
    closeColumnMenu();
    const column = header.dataset.columnName;
    const menu = document.createElement('section');
    menu.className = 'preview-column-filter-menu';
    menu.setAttribute('role', 'dialog');
    menu.setAttribute('aria-label', `Filter ${column}`);
    menu.textContent = 'Loading values...';
    document.body.append(menu);
    trigger.setAttribute('aria-expanded', 'true');
    openColumnMenu = {menu, trigger};
    positionMenu(menu, trigger);
    try {
      const payload = await requestPreview(currentPage, column);
      if (openColumnMenu?.menu !== menu) return;
      const values = Array.isArray(payload.filter_values) ? payload.filter_values.map(String) : [];
      const activeValues = columnFilters.get(column);
      const selectedValues = new Set(activeValues ? Array.from(activeValues) : values);
      const search = document.createElement('input');
      search.type = 'search';
      search.className = 'preview-column-filter-search';
      search.placeholder = 'Search values';
      search.autocomplete = 'off';
      search.setAttribute('aria-label', `Search ${column} values`);
      const toolbarNode = document.createElement('div');
      toolbarNode.className = 'preview-column-filter-toolbar';
      const selectAllNone = document.createElement('button');
      selectAllNone.type = 'button';
      selectAllNone.textContent = 'Select All/None';
      toolbarNode.append(selectAllNone);
      const options = document.createElement('div');
      options.className = 'preview-column-filter-options';
      vendorOnlyFilterChoices(column, values).forEach(({value, label: displayLabel}) => {
        const option = document.createElement('label');
        option.className = 'preview-column-filter-option';
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.value = value;
        checkbox.checked = selectedValues.has(value);
        checkbox.setAttribute('data-preview-value-option', '');
        const caption = document.createElement('span');
        caption.textContent = displayLabel || '(Blank)';
        option.append(checkbox, caption);
        options.append(option);
      });
      const footer = document.createElement('div');
      footer.className = 'preview-column-filter-footer';
      const cancel = document.createElement('button');
      cancel.type = 'button';
      cancel.className = 'preview-column-filter-cancel';
      cancel.textContent = 'Cancel';
      const apply = document.createElement('button');
      apply.type = 'button';
      apply.className = 'preview-column-filter-apply';
      apply.textContent = 'Apply';
      footer.append(cancel, apply);
      menu.replaceChildren(search, toolbarNode, options, footer);
      positionMenu(menu, trigger);
      search.addEventListener('input', () => {
        const term = search.value.trim().toLocaleLowerCase();
        options.querySelectorAll('.preview-column-filter-option').forEach((option) => {
          option.hidden = Boolean(term) && !option.textContent.toLocaleLowerCase().includes(term);
        });
      });
      selectAllNone.addEventListener('click', () => {
        const visible = Array.from(options.querySelectorAll('.preview-column-filter-option:not([hidden]) input'));
        const shouldSelect = visible.some((checkbox) => !checkbox.checked);
        visible.forEach((checkbox) => { checkbox.checked = shouldSelect; });
      });
      cancel.addEventListener('click', closeColumnMenu);
      apply.addEventListener('click', () => {
        const accepted = new Set(Array.from(options.querySelectorAll('[data-preview-value-option]:checked')).map((checkbox) => checkbox.value));
        if (accepted.size === values.length) columnFilters.delete(column);
        else columnFilters.set(column, accepted);
        closeColumnMenu();
        loadPage(0, 'Filtering dataset…');
      });
      menu.addEventListener('click', (event) => event.stopPropagation());
      requestAnimationFrame(() => search.focus());
    } catch (error) {
      closeColumnMenu();
      showInfoDialog(error.message || 'Unable to load column values.', {title: 'Dataset preview', tone: 'error'});
    }
  };

  headers.forEach((header) => {
    const columnLabel = header.dataset.columnLabel || header.dataset.columnName || header.textContent.trim();
    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'preview-column-filter-trigger';
    trigger.dataset.columnLabel = columnLabel;
    trigger.setAttribute('aria-label', `Filter ${columnLabel}`);
    trigger.setAttribute('aria-haspopup', 'dialog');
    trigger.setAttribute('aria-expanded', 'false');
    const caption = document.createElement('span');
    caption.textContent = columnLabel;
    const icon = document.createElement('span');
    icon.className = 'preview-column-filter-icon';
    icon.textContent = '▾';
    icon.setAttribute('aria-hidden', 'true');
    trigger.append(caption, icon);
    header.replaceChildren(trigger);
    trigger.addEventListener('click', (event) => {
      event.stopPropagation();
      openValueMenu(header, trigger);
    });
  });

  clearFilters.addEventListener('click', () => {
    columnFilters.clear();
    loadPage(0, 'Clearing dataset filters…');
  });
  exportButton?.addEventListener('click', exportPreview);
  columnSearch?.addEventListener('input', applyColumnSearch);
  tagFilterToggle?.addEventListener('click', (event) => {
    event.stopPropagation();
    const opening = tagFilterMenu?.hidden ?? true;
    if (tagFilterMenu) tagFilterMenu.hidden = !opening;
    tagFilterToggle.setAttribute('aria-expanded', String(opening));
  });
  tagFilterMenu?.addEventListener('click', (event) => event.stopPropagation());
  tagFilterAll?.addEventListener('click', () => {
    selectedTags.clear();
    tagFilterMenu?.querySelectorAll('input').forEach((checkbox) => { checkbox.checked = false; });
    if (tagFilterLabel) tagFilterLabel.textContent = 'All Labels';
    applyColumnSearch();
    if (tagFilterMenu) tagFilterMenu.hidden = true;
    tagFilterToggle?.setAttribute('aria-expanded', 'false');
  });
  tagFilterMenu?.querySelectorAll('input').forEach((checkbox) => checkbox.addEventListener('change', () => {
    if (checkbox.checked) selectedTags.add(checkbox.value); else selectedTags.delete(checkbox.value);
    if (tagFilterLabel) tagFilterLabel.textContent = selectedTags.size ? `${selectedTags.size} Label${selectedTags.size === 1 ? '' : 's'}` : 'All Labels';
    applyColumnSearch();
    requestAnimationFrame(syncTagStrip);
  }));
  firstPage?.addEventListener('click', () => loadPage(0));
  previousPage?.addEventListener('click', () => loadPage(Math.max(0, currentPage - 1)));
  nextPage?.addEventListener('click', () => loadPage(currentPage + 1));
  lastPage?.addEventListener('click', () => loadPage(Math.max(0, Math.ceil(filteredTotal / pageSize) - 1)));
  const closePreviewMenus = () => {
    closeColumnMenu();
    if (tagFilterMenu) tagFilterMenu.hidden = true;
    tagFilterToggle?.setAttribute('aria-expanded', 'false');
  };
  const closePreviewMenuOnEscape = (event) => { if (event.key === 'Escape') closeColumnMenu(); };
  const syncTagsAfterScroll = () => { closeColumnMenu(); syncTagStrip(); };
  document.addEventListener('click', closePreviewMenus);
  document.addEventListener('keydown', closePreviewMenuOnEscape);
  window.addEventListener('resize', closeColumnMenu);
  tableWrap?.addEventListener('scroll', syncTagsAfterScroll, {passive: true});
  window.addEventListener('resize', syncTagStrip);
  updateControls(tbody.rows.length);
  applyColumnSearch();
  requestAnimationFrame(syncTagStrip);
  return () => {
    requestSequence += 1;
    closeColumnMenu();
    document.removeEventListener('click', closePreviewMenus);
    document.removeEventListener('keydown', closePreviewMenuOnEscape);
    exportButton?.removeEventListener('click', exportPreview);
    window.removeEventListener('resize', closeColumnMenu);
    tableWrap?.removeEventListener('scroll', syncTagsAfterScroll);
    window.removeEventListener('resize', syncTagStrip);
  };
};

document.querySelectorAll('[data-server-dataset-preview]').forEach(initializeServerDatasetPreview);

window.createUnifiedDatasetViewer = ({host, payload, requestPage, exportControl = null, exportRequest = null}) => {
  if (!(host instanceof HTMLElement) || !payload || typeof requestPage !== 'function') return null;
  if (typeof host.unifiedDatasetViewerDestroy === 'function') host.unifiedDatasetViewerDestroy();
  const columns = Array.isArray(payload.columns) ? payload.columns.map(String) : [];
  const metadata = payload.column_metadata && typeof payload.column_metadata === 'object'
    ? payload.column_metadata : {};
  const element = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const viewer = element('section', 'dataset-preview-panel unified-dataset-viewer');
  const toolbar = element('div', 'preview-server-toolbar');
  toolbar.setAttribute('data-server-dataset-preview', '');
  toolbar.dataset.pageSize = String(payload.page_size || 100);
  toolbar.dataset.totalRows = String(payload.unfiltered_total ?? payload.chart_total ?? payload.total ?? 0);
  const searchLabel = element('label', 'preview-server-column-search', 'Search columns');
  const search = element('input');
  search.type = 'search'; search.placeholder = 'Column names, separated by commas'; search.autocomplete = 'off';
  search.setAttribute('data-server-preview-column-search', ''); searchLabel.append(search);
  const tagFilter = element('div', 'preview-tag-filter'); tagFilter.setAttribute('data-preview-tag-filter', '');
  tagFilter.append(element('span', '', 'Filter labels'));
  const tagToggle = element('button'); tagToggle.type = 'button'; tagToggle.setAttribute('data-preview-tag-filter-toggle', ''); tagToggle.setAttribute('aria-expanded', 'false');
  const tagLabel = element('span', '', 'All Labels'); tagLabel.setAttribute('data-preview-tag-filter-label', '');
  tagToggle.append(tagLabel);
  const arrow = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); arrow.setAttribute('viewBox', '0 0 20 20'); arrow.setAttribute('aria-hidden', 'true');
  const arrowPath = document.createElementNS('http://www.w3.org/2000/svg', 'path'); arrowPath.setAttribute('d', 'm5 7 5 6 5-6'); arrow.append(arrowPath); tagToggle.append(arrow);
  const tagMenu = element('div', 'preview-tag-filter-menu'); tagMenu.setAttribute('data-preview-tag-filter-menu', ''); tagMenu.hidden = true;
  const allTags = element('button', 'preview-tag-filter-all', 'All Labels'); allTags.type = 'button'; allTags.setAttribute('data-preview-tag-filter-all', ''); tagMenu.append(allTags);
  const tags = [...new Set(columns.flatMap(column => {
    const item = metadata[column] || {};
    return [item.kind, item.pinned ? 'PINNED' : 'UN_PINNED'].filter(Boolean);
  }))];
  tags.forEach(tag => { const label = element('label'); const input = element('input'); input.type = 'checkbox'; input.value = tag; label.append(input, element('span', '', tag)); tagMenu.append(label); });
  tagFilter.append(tagToggle, tagMenu); toolbar.append(searchLabel, tagFilter);
  let exportHandler = null;
  if (exportControl instanceof HTMLElement) {
    toolbar.append(exportControl);
    if (typeof exportRequest === 'function') {
      exportHandler = async (event) => {
        event.preventDefault();
        if (exportControl.disabled) return;
        exportControl.disabled = true;
        try {
          await exportRequest({
            column_filters: toolbar.previewColumnFilters?.() || {},
          });
        } catch (error) {
          showInfoDialog(error.message || 'Unable to export the filtered dataset.', {title: 'Export CSV', tone: 'error'});
        } finally {
          exportControl.disabled = false;
        }
      };
      exportControl.addEventListener('click', exportHandler);
    }
  }
  viewer.append(toolbar);

  const tagViewport = element('div', 'preview-column-tag-viewport'); tagViewport.setAttribute('data-preview-column-tag-viewport', '');
  const tagStrip = element('div', 'preview-column-tag-strip'); tagStrip.setAttribute('data-preview-column-tag-strip', '');
  const classForKind = item => item.class_name || '';
  columns.forEach(column => {
    const item = metadata[column] || {};
    const label = item.label || column;
    const holder = element('div', 'preview-column-tag-item'); holder.setAttribute('data-preview-column-tag-item', '');
    holder.dataset.columnName = column; holder.dataset.columnLabel = label; holder.dataset.columnKind = item.kind || 'Source';
    const pin = element('button', `preview-pinned-badge${item.pinned ? '' : ' is-unpinned'}`, item.pinned ? 'PINNED' : 'UN_PINNED');
    const kindClass = item.class_name === 'gcid-column' ? ' is-metadata' : item.kind === 'Auto-calculated' ? ' is-auto' : item.kind === 'Analysis-derived' ? ' is-analysis' : item.kind === 'CDR-Main' ? ' is-main' : String(item.kind || '').startsWith('CDR-') ? ' is-cdr' : '';
    const kind = element('button', `preview-column-kind-badge${kindClass}`, item.kind || 'Source');
    [pin, kind].forEach((badge, index) => {
      badge.type = 'button'; badge.setAttribute('data-preview-rule-badge', ''); badge.dataset.columnName = column;
      badge.dataset.columnLabel = label; badge.dataset.columnKind = index ? (item.kind || 'Source') : (item.pinned ? 'PINNED' : 'UN_PINNED');
      badge.dataset.columnRule = index ? (item.rule || '') : (item.pinned ? 'This field is pinned and remains available in every Dataset Preview.' : 'This source-only field is available when it exists in the selected dataset.');
    });
    holder.append(pin, kind); tagStrip.append(holder);
  });
  tagViewport.append(tagStrip); viewer.append(tagViewport);

  const wrap = element('div', 'table-wrap data-table-wrap dataset-preview-table-wrap'); wrap.setAttribute('data-horizontal-wheel-scroll', ''); wrap.tabIndex = 0;
  const table = element('table', 'dataset-preview-table'); table.setAttribute('data-preview-filter-table', ''); table.setAttribute('data-server-preview-table', '');
  const thead = element('thead'), headerRow = element('tr');
  columns.forEach(column => { const item = metadata[column] || {}; const th = element('th', classForKind(item)); th.dataset.columnName = column; th.dataset.columnLabel = item.label || column; th.dataset.columnKind = item.kind || 'Source'; th.dataset.columnPinned = item.pinned ? 'true' : 'false'; th.dataset.columnRule = item.rule || ''; th.append(element('span', '', item.label || column)); headerRow.append(th); });
  thead.append(headerRow); table.append(thead, element('tbody')); wrap.append(table); viewer.append(wrap);

  const footer = element('div', 'preview-server-footer');
  const svgIcon = pathData => {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true');
    pathData.forEach(data => { const path = document.createElementNS('http://www.w3.org/2000/svg', 'path'); path.setAttribute('d', data); svg.append(path); });
    return svg;
  };
  const clear = element('button', 'preview-clear-filters'); clear.type = 'button'; clear.disabled = true; clear.setAttribute('data-preview-clear-filters', '');
  const clearLabel = element('span', '', 'Clear 0 Filters'); clearLabel.setAttribute('data-preview-clear-label', ''); clear.append(clearLabel);
  clear.prepend(svgIcon(['M4 5h16', 'M8 5V3h8v2m-9 3 .7 12h8.6L17 8', 'M10 11v6m4-6v6']));
  const pager = element('nav', 'preview-pagination app-pager'); pager.setAttribute('aria-label', 'Dataset preview pages');
  const pageButton = (attribute, label, paths) => { const button = element('button'); button.type = 'button'; button.disabled = true; button.setAttribute(attribute, ''); button.setAttribute('aria-label', label); button.title = label; button.append(svgIcon(paths)); return button; };
  const first = pageButton('data-preview-first-page', 'First page', ['M5 5v14', 'M18 6l-6 6 6 6', 'M12 6l-6 6 6 6']); const previous = pageButton('data-preview-previous-page', 'Previous page', ['M15 6l-6 6 6 6']);
  const pageStatus = element('span', '', 'Page 1 of 1'); pageStatus.setAttribute('data-preview-page-status', '');
  const next = pageButton('data-preview-next-page', 'Next page', ['M9 6l6 6-6 6']); const last = pageButton('data-preview-last-page', 'Last page', ['M19 5v14', 'M6 6l6 6-6 6', 'M12 6l6 6-6 6']);
  pager.append(first, previous, pageStatus, next, last);
  const status = element('p', 'preview-table-filter-status'); status.setAttribute('data-preview-filter-status', ''); status.setAttribute('aria-live', 'polite');
  footer.append(clear, pager, status); viewer.append(footer); host.replaceChildren(viewer);
  toolbar.previewRequest = async request => {
    const response = await requestPage(request);
    const responseRows = Array.isArray(response.rows) ? response.rows : [];
    return {
      ...response,
      page: Number(response.page ?? request.page ?? 0),
      total: Number(response.total ?? response.summary?.visible_rows ?? responseRows.length),
      unfiltered_total: Number(response.unfiltered_total ?? response.chart_total ?? response.summary?.matched_rows ?? payload.chart_total ?? payload.total ?? responseRows.length),
      rows: responseRows.map(row => Array.isArray(row) ? Object.fromEntries(columns.map((column, index) => [column, row[index] ?? ''])) : row),
    };
  };
  const initialRows = Array.isArray(payload.rows) ? payload.rows : [];
  table.tBodies[0].replaceChildren(...initialRows.map(row => {
    const record = Array.isArray(row) ? Object.fromEntries(columns.map((column, index) => [column, row[index] ?? ''])) : row;
    const tr = element('tr'); columns.forEach(column => { const td = element('td', classForKind(metadata[column] || {}), record[column] ?? ''); tr.append(td); }); return tr;
  }));
  const destroyPreview = initializeServerDatasetPreview(toolbar);
  host.unifiedDatasetViewerDestroy = () => {
    destroyPreview?.();
    if (exportHandler) exportControl.removeEventListener('click', exportHandler);
  };
  return {viewer, reload: () => toolbar.previewRequest({page: 0, column_filters: {}, filter_column: null})};
};

// Dataset preview of a Regions, Clusters or Vendors dataset: its polygons on a map, over the outline of
// their countries. The wheel zooms, dragging pans and a double click shows every polygon again.
document.querySelectorAll('[data-polygon-map]').forEach((panel) => {
  const canvas = panel.querySelector('[data-polygon-map-canvas]');
  const legend = panel.querySelector('[data-polygon-map-legend]');
  let data = {};
  try { data = JSON.parse(panel.querySelector('[data-polygon-map-data]')?.textContent || '{}'); } catch { data = {}; }
  const boundaries = data.boundaries || {};
  const names = Object.keys(boundaries).sort((a, b) => a.localeCompare(b, undefined, {numeric: true}));
  const rings = names.flatMap((name) => boundaries[name].map((ring) => [name, ring]));
  if (!canvas || !rings.length) return;
  const svgNs = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(svgNs, 'svg');
  svg.classList.add('polygon-map-svg');
  const points = rings.flatMap(([, ring]) => ring);
  const xs = points.map((point) => point[0]);
  const ys = points.map((point) => point[1]);
  const [minX, maxX, minY, maxY] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const scaleX = Math.cos((minY + maxY) / 2 * Math.PI / 180);
  const height = 640;
  const unit = (maxY - minY) / (height - 40) || 1e-6;
  const width = Math.max(320, (maxX - minX) * scaleX / unit + 40);
  const project = (x, y) => [20 + (x - minX) * scaleX / unit, height - 20 - (y - minY) / unit];
  const pathData = (ring) => `M${ring.map(([x, y]) => project(x, y).map((value) => value.toFixed(1)).join(',')).join('L')}Z`;
  const full = [0, 0, width, height];
  let view = [...full];
  const applyView = () => svg.setAttribute('viewBox', view.map((value) => value.toFixed(1)).join(' '));
  applyView();
  svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
  for (const ring of data.background || []) {
    const outline = document.createElementNS(svgNs, 'path');
    outline.setAttribute('d', pathData(ring));
    outline.setAttribute('class', 'polygon-map-outline');
    svg.append(outline);
  }
  const color = (index) => `hsl(${(index * 137.508) % 360} 62% 58%)`;
  const shapes = new Map(names.map((name) => [name, []]));
  for (const [name, ring] of rings) {
    const shape = document.createElementNS(svgNs, 'path');
    shape.setAttribute('d', pathData(ring));
    shape.setAttribute('class', 'polygon-map-shape');
    shape.setAttribute('fill', color(names.indexOf(name)));
    shape.dataset.polygonName = name;
    const title = document.createElementNS(svgNs, 'title');
    title.textContent = name;
    shape.append(title);
    shapes.get(name).push(shape);
    svg.append(shape);
  }
  if (names.length <= 40) {
    // The name of each polygon at the centre of its largest ring.
    for (const name of names) {
      const largest = boundaries[name].reduce((best, ring) => (ring.length > best.length ? ring : best), []);
      const projected = largest.map(([x, y]) => project(x, y));
      const label = document.createElementNS(svgNs, 'text');
      label.setAttribute('x', (projected.reduce((sum, [x]) => sum + x, 0) / projected.length).toFixed(1));
      label.setAttribute('y', (projected.reduce((sum, [, y]) => sum + y, 0) / projected.length).toFixed(1));
      label.setAttribute('class', 'polygon-map-label');
      label.textContent = name;
      svg.append(label);
    }
  }
  const highlight = (name, on) => shapes.get(name)?.forEach((shape) => shape.classList.toggle('is-highlighted', on));
  names.forEach((name, index) => {
    const item = document.createElement('li');
    const swatch = document.createElement('span');
    swatch.className = 'polygon-map-swatch';
    swatch.style.background = color(index);
    item.append(swatch, document.createTextNode(name));
    item.addEventListener('mouseenter', () => highlight(name, true));
    item.addEventListener('mouseleave', () => highlight(name, false));
    legend?.append(item);
  });
  const svgPoint = (event) => {
    const box = svg.getBoundingClientRect();
    const scale = Math.max(view[2] / box.width, view[3] / box.height);
    const offsetX = (box.width * scale - view[2]) / 2;
    const offsetY = (box.height * scale - view[3]) / 2;
    return [view[0] + (event.clientX - box.left) * scale - offsetX, view[1] + (event.clientY - box.top) * scale - offsetY, scale];
  };
  svg.addEventListener('wheel', (event) => {
    event.preventDefault();
    const [x, y] = svgPoint(event);
    const factor = event.deltaY < 0 ? 0.8 : 1.25;
    const nextWidth = Math.min(full[2] * 4, Math.max(full[2] / 200, view[2] * factor));
    const ratio = nextWidth / view[2];
    view = [x - (x - view[0]) * ratio, y - (y - view[1]) * ratio, view[2] * ratio, view[3] * ratio];
    applyView();
  }, {passive: false});
  let drag = null;
  svg.addEventListener('pointerdown', (event) => {
    drag = {x: event.clientX, y: event.clientY, view: [...view], scale: svgPoint(event)[2]};
    svg.setPointerCapture(event.pointerId);
    svg.classList.add('is-dragging');
  });
  svg.addEventListener('pointermove', (event) => {
    if (!drag) return;
    view = [drag.view[0] - (event.clientX - drag.x) * drag.scale, drag.view[1] - (event.clientY - drag.y) * drag.scale, view[2], view[3]];
    applyView();
  });
  const endDrag = () => { drag = null; svg.classList.remove('is-dragging'); };
  svg.addEventListener('pointerup', endDrag);
  svg.addEventListener('pointercancel', endDrag);
  svg.addEventListener('dblclick', () => { view = [...full]; applyView(); });
  canvas.append(svg);
});

document.querySelectorAll('[data-preview-dataset-switch]').forEach((input) => {
  const switcher = input.closest('.preview-dataset-switcher');
  const menu = switcher?.querySelector('[data-preview-dataset-switch-menu]');
  const toggle = switcher?.querySelector('[data-preview-dataset-switch-toggle]');
  const options = Array.from(menu?.querySelectorAll('[data-url]') || []);
  const updateOptions = () => {
    const term = input.value.trim().toLocaleLowerCase();
    options.forEach((option) => { option.hidden = Boolean(term) && !option.dataset.datasetLabel.toLocaleLowerCase().includes(term); });
    if (menu) menu.hidden = false;
    input.setAttribute('aria-expanded', 'true');
  };
  input.addEventListener('focus', () => {
    input.select();
    options.forEach((option) => { option.hidden = false; });
    if (menu) menu.hidden = false;
    input.setAttribute('aria-expanded', 'true');
  });
  input.addEventListener('input', updateOptions);
  toggle?.addEventListener('click', () => {
    const opening = menu?.hidden ?? true;
    options.forEach((option) => { option.hidden = false; });
    if (menu) menu.hidden = !opening;
    input.setAttribute('aria-expanded', String(opening));
    if (opening) { input.focus(); input.select(); }
  });
  options.forEach((option) => option.addEventListener('mousedown', (event) => {
    event.preventDefault();
    showLoadingOverlay(
      'Loading Workspace Dataset',
      `Please wait while ${option.dataset.datasetLabel || 'the selected dataset'} is loaded.`,
    );
    window.requestAnimationFrame(() => window.location.assign(option.dataset.url));
  }));
  document.addEventListener('click', (event) => {
    if (switcher?.contains(event.target)) return;
    if (menu) menu.hidden = true;
    input.setAttribute('aria-expanded', 'false');
  });
});

const previewRuleOverlay = document.querySelector('[data-preview-rule-overlay]');
const previewBadgeTooltip = document.querySelector('[data-preview-badge-tooltip]');
let previewRuleTrigger = null;
const closePreviewRule = (restoreFocus = false) => {
  if (!previewRuleOverlay || previewRuleOverlay.hidden) return;
  previewRuleOverlay.hidden = true;
  if (restoreFocus) previewRuleTrigger?.focus();
  previewRuleTrigger = null;
};
document.addEventListener('click', (event) => {
  const badge = event.target.closest?.('[data-preview-rule-badge]');
  if (!badge || !previewRuleOverlay) return;
  previewRuleTrigger = badge;
  if (previewBadgeTooltip) previewBadgeTooltip.hidden = true;
  previewRuleOverlay.querySelector('[data-preview-rule-title]').textContent = badge.dataset.columnLabel || 'Field';
  previewRuleOverlay.querySelector('[data-preview-rule-kind]').textContent = badge.dataset.columnKind || 'Field rule';
  previewRuleOverlay.querySelector('[data-preview-rule-text]').textContent = badge.dataset.columnRule || '';
  previewRuleOverlay.hidden = false;
  previewRuleOverlay.querySelector('[data-preview-rule-close]')?.focus();
});
previewRuleOverlay?.querySelector('[data-preview-rule-close]')?.addEventListener('click', () => closePreviewRule(true));
previewRuleOverlay?.addEventListener('click', (event) => { if (event.target === previewRuleOverlay) closePreviewRule(true); });
window.addEventListener('keydown', (event) => {
  if (event.key !== 'Escape' || !previewRuleOverlay || previewRuleOverlay.hidden) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  closePreviewRule(true);
}, true);
const hidePreviewBadgeTooltip = () => { if (previewBadgeTooltip) previewBadgeTooltip.hidden = true; };
const showPreviewBadgeTooltip = (badge) => {
  if (!previewBadgeTooltip) return;
  previewBadgeTooltip.querySelector('[data-preview-badge-tooltip-kind]').textContent = badge.dataset.columnKind || 'Field rule';
  previewBadgeTooltip.querySelector('[data-preview-badge-tooltip-title]').textContent = badge.dataset.columnLabel || 'Field';
  previewBadgeTooltip.querySelector('[data-preview-badge-tooltip-rule]').textContent = badge.dataset.columnRule || '';
  previewBadgeTooltip.hidden = false;
  const bounds = badge.getBoundingClientRect();
  const tooltipBounds = previewBadgeTooltip.getBoundingClientRect();
  const left = Math.max(12, Math.min(bounds.left + bounds.width / 2 - tooltipBounds.width / 2, window.innerWidth - tooltipBounds.width - 12));
  const below = bounds.bottom + 8;
  const top = below + tooltipBounds.height < window.innerHeight - 12 ? below : Math.max(12, bounds.top - tooltipBounds.height - 8);
  previewBadgeTooltip.style.left = `${left}px`;
  previewBadgeTooltip.style.top = `${top}px`;
};
document.addEventListener('pointerover', (event) => { const badge = event.target.closest?.('[data-preview-rule-badge]'); if (badge) showPreviewBadgeTooltip(badge); });
document.addEventListener('pointerout', (event) => { if (event.target.closest?.('[data-preview-rule-badge]')) hidePreviewBadgeTooltip(); });
document.addEventListener('focusin', (event) => { const badge = event.target.closest?.('[data-preview-rule-badge]'); if (badge) showPreviewBadgeTooltip(badge); });
document.addEventListener('focusout', (event) => { if (event.target.closest?.('[data-preview-rule-badge]')) hidePreviewBadgeTooltip(); });

document.querySelectorAll('[data-preview-table-filters]').forEach((filters) => {
  const panel = filters.closest('.dataset-preview-panel');
  const table = panel?.querySelector('[data-preview-filter-table]');
  const columnInput = filters.querySelector('[data-preview-column-filter]');
  const rowInput = filters.querySelector('[data-preview-row-filter]');
  const status = filters.querySelector('[data-preview-filter-status]');
  const tagFilter = filters.querySelector('[data-preview-tag-filter]');
  const tagFilterToggle = tagFilter?.querySelector('[data-preview-tag-filter-toggle]');
  const tagFilterLabel = tagFilterToggle?.querySelector('[data-preview-tag-filter-label]');
  const tagFilterMenu = tagFilter?.querySelector('[data-preview-tag-filter-menu]');
  const tagFilterAll = tagFilterMenu?.querySelector('[data-preview-tag-filter-all]');
  if (!table || !columnInput || !rowInput) return;

  const headers = Array.from(table.querySelectorAll('thead th'));
  const rows = Array.from(table.querySelectorAll('tbody tr'));
  const tagItems = Array.from(panel?.querySelectorAll('[data-preview-column-tag-item]') || []);
  const tagStrip = panel?.querySelector('[data-preview-column-tag-strip]');
  const tableWrap = panel?.querySelector('.dataset-preview-table-wrap');
  const valueFilters = new Map();
  const selectedTags = new Set();
  let openColumnMenu = null;
  const termsFor = (input) => String(input.value || '')
    .split(',')
    .map((term) => term.trim().toLocaleLowerCase())
    .filter(Boolean);
  const matchesAny = (value, terms) => !terms.length || terms.some((term) => value.includes(term));

  const applyPreviewFilters = () => {
    const columnTerms = termsFor(columnInput);
    const rowTerms = termsFor(rowInput);
    const visibleColumns = headers.map((header, index) => {
      const visible = matchesAny((header.dataset.columnLabel || header.textContent).toLocaleLowerCase(), columnTerms)
        && (!selectedTags.size || Array.from(selectedTags).some((tag) => (
          tag === (header.dataset.columnKind || '')
          || (tag === 'PINNED' && header.dataset.columnPinned === 'true')
          || (tag === 'UN_PINNED' && header.dataset.columnPinned !== 'true')
        )));
      header.hidden = !visible;
      if (tagItems[index]) tagItems[index].hidden = !visible;
      rows.forEach((row) => {
        const cell = row.cells[index];
        if (cell) cell.hidden = !visible;
      });
      return visible;
    });
    let visibleRowCount = 0;
    rows.forEach((row) => {
      // Row filtering searches every original cell. It remains predictable even
      // when a separate column-name filter temporarily hides matching cells.
      const rowText = Array.from(row.cells).map((cell) => cell.textContent.toLocaleLowerCase()).join(' ');
      const matchesColumnValues = Array.from(valueFilters.entries()).every(([columnIndex, accepted]) => {
        const cellValue = String(row.cells[columnIndex]?.textContent || '').trim();
        return accepted.has(cellValue);
      });
      const visible = matchesAny(rowText, rowTerms) && matchesColumnValues;
      row.hidden = !visible;
      if (visible) visibleRowCount += 1;
    });
    if (status) {
      const visibleColumnCount = visibleColumns.filter(Boolean).length;
      const activeValueFilters = valueFilters.size ? ` · ${valueFilters.size} column filter${valueFilters.size === 1 ? '' : 's'} active` : '';
      status.textContent = `Showing ${visibleRowCount} of ${rows.length} rows · ${visibleColumnCount} of ${headers.length} columns${activeValueFilters}`;
    }
    requestAnimationFrame(() => requestAnimationFrame(syncTagStrip));
  };

  const syncTagStrip = () => {
    if (!tagStrip || !tableWrap) return;
    tagItems.forEach((item) => { item.style.width = ''; });
    tagStrip.style.width = `${table.scrollWidth}px`;
    headers.forEach((header, index) => {
      if (tagItems[index]) tagItems[index].style.width = `${header.getBoundingClientRect().width}px`;
    });
    tagStrip.style.transform = `translateX(${-tableWrap.scrollLeft}px)`;
  };

  const closeColumnMenu = () => {
    if (!openColumnMenu) return;
    openColumnMenu.trigger.setAttribute('aria-expanded', 'false');
    openColumnMenu.menu.remove();
    openColumnMenu = null;
  };

  const openValueMenu = (header, trigger, columnIndex) => {
    if (openColumnMenu?.trigger === trigger) {
      closeColumnMenu();
      return;
    }
    closeColumnMenu();
    const rowTerms = termsFor(rowInput);
    const availableRows = rows.filter((row) => {
      const rowText = Array.from(row.cells).map((cell) => cell.textContent.toLocaleLowerCase()).join(' ');
      const matchesOtherFilters = Array.from(valueFilters.entries()).every(([otherIndex, accepted]) => (
        otherIndex === columnIndex || accepted.has(String(row.cells[otherIndex]?.textContent || '').trim())
      ));
      return matchesAny(rowText, rowTerms) && matchesOtherFilters;
    });
    const values = Array.from(new Set(availableRows.map((row) => String(row.cells[columnIndex]?.textContent || '').trim())))
      .sort((left, right) => left.localeCompare(right, undefined, {numeric: true, sensitivity: 'base'}));
    const activeValues = valueFilters.get(columnIndex);
    const selectedValues = new Set(activeValues ? Array.from(activeValues) : values);
    const menu = document.createElement('section');
    menu.className = 'preview-column-filter-menu';
    menu.setAttribute('role', 'dialog');
    menu.setAttribute('aria-label', `Filter ${trigger.dataset.columnLabel}`);

    const search = document.createElement('input');
    search.type = 'search';
    search.className = 'preview-column-filter-search';
    search.placeholder = 'Search values';
    search.autocomplete = 'off';
    search.setAttribute('aria-label', `Search ${trigger.dataset.columnLabel} values`);

    const toolbar = document.createElement('div');
    toolbar.className = 'preview-column-filter-toolbar';
    const selectAllNone = document.createElement('button');
    selectAllNone.type = 'button';
    selectAllNone.textContent = 'Select All/None';
    toolbar.append(selectAllNone);

    const options = document.createElement('div');
    options.className = 'preview-column-filter-options';
    values.forEach((value) => {
      const option = document.createElement('label');
      option.className = 'preview-column-filter-option';
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.value = value;
      checkbox.checked = selectedValues.has(value);
      checkbox.setAttribute('data-preview-value-option', '');
      const caption = document.createElement('span');
      caption.textContent = displayLabel || '(Blank)';
      option.append(checkbox, caption);
      options.append(option);
    });

    const footer = document.createElement('div');
    footer.className = 'preview-column-filter-footer';
    const cancel = document.createElement('button');
    cancel.type = 'button';
    cancel.className = 'preview-column-filter-cancel';
    cancel.textContent = 'Cancel';
    const apply = document.createElement('button');
    apply.type = 'button';
    apply.className = 'preview-column-filter-apply';
    apply.textContent = 'Apply';
    footer.append(cancel, apply);
    menu.append(search, toolbar, options, footer);
    document.body.append(menu);

    const positionMenu = () => {
      const bounds = trigger.getBoundingClientRect();
      const width = Math.min(300, window.innerWidth - 20);
      menu.style.width = `${width}px`;
      menu.style.left = `${Math.max(10, Math.min(bounds.left, window.innerWidth - width - 10))}px`;
      const preferredTop = bounds.bottom + 5;
      const menuHeight = menu.offsetHeight;
      menu.style.top = `${preferredTop + menuHeight <= window.innerHeight - 10 ? preferredTop : Math.max(10, bounds.top - menuHeight - 5)}px`;
    };
    positionMenu();
    trigger.setAttribute('aria-expanded', 'true');
    openColumnMenu = {menu, trigger};

    search.addEventListener('input', () => {
      const term = search.value.trim().toLocaleLowerCase();
      options.querySelectorAll('.preview-column-filter-option').forEach((option) => {
        option.hidden = Boolean(term) && !option.textContent.toLocaleLowerCase().includes(term);
      });
    });
    selectAllNone.addEventListener('click', () => {
      const visible = Array.from(options.querySelectorAll('.preview-column-filter-option:not([hidden]) input'));
      const shouldSelect = visible.some((checkbox) => !checkbox.checked);
      visible.forEach((checkbox) => { checkbox.checked = shouldSelect; });
    });
    cancel.addEventListener('click', closeColumnMenu);
    apply.addEventListener('click', () => {
      const accepted = new Set(Array.from(options.querySelectorAll('[data-preview-value-option]:checked')).map((checkbox) => checkbox.value));
      if (accepted.size === values.length) valueFilters.delete(columnIndex);
      else valueFilters.set(columnIndex, accepted);
      header.classList.toggle('has-value-filter', valueFilters.has(columnIndex));
      applyPreviewFilters();
      closeColumnMenu();
    });
    menu.addEventListener('click', (event) => event.stopPropagation());
    requestAnimationFrame(() => search.focus());
  };

  headers.forEach((header, columnIndex) => {
    const columnLabel = header.textContent.trim();
    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'preview-column-filter-trigger';
    trigger.dataset.columnLabel = columnLabel;
    trigger.setAttribute('aria-label', `Filter ${columnLabel}`);
    trigger.setAttribute('aria-haspopup', 'dialog');
    trigger.setAttribute('aria-expanded', 'false');
    const caption = document.createElement('span');
    caption.textContent = columnLabel;
    const icon = document.createElement('span');
    icon.className = 'preview-column-filter-icon';
    icon.textContent = '▾';
    icon.setAttribute('aria-hidden', 'true');
    trigger.append(caption, icon);
    header.replaceChildren(trigger);
    trigger.addEventListener('click', (event) => {
      event.stopPropagation();
      openValueMenu(header, trigger, columnIndex);
    });
  });

  columnInput.addEventListener('input', applyPreviewFilters);
  rowInput.addEventListener('input', applyPreviewFilters);
  tagFilterToggle?.addEventListener('click', (event) => {
    event.stopPropagation();
    const opening = tagFilterMenu?.hidden ?? true;
    if (tagFilterMenu) tagFilterMenu.hidden = !opening;
    tagFilterToggle.setAttribute('aria-expanded', String(opening));
  });
  tagFilterMenu?.addEventListener('click', (event) => event.stopPropagation());
  tagFilterAll?.addEventListener('click', () => {
    selectedTags.clear();
    tagFilterMenu?.querySelectorAll('input').forEach((checkbox) => { checkbox.checked = false; });
    if (tagFilterLabel) tagFilterLabel.textContent = 'All Labels';
    applyPreviewFilters();
    requestAnimationFrame(() => requestAnimationFrame(syncTagStrip));
    if (tagFilterMenu) tagFilterMenu.hidden = true;
    tagFilterToggle?.setAttribute('aria-expanded', 'false');
  });
  tagFilterMenu?.querySelectorAll('input').forEach((checkbox) => checkbox.addEventListener('change', () => {
    if (checkbox.checked) selectedTags.add(checkbox.value); else selectedTags.delete(checkbox.value);
    if (tagFilterLabel) tagFilterLabel.textContent = selectedTags.size ? `${selectedTags.size} Label${selectedTags.size === 1 ? '' : 's'}` : 'All Labels';
    applyPreviewFilters();
    requestAnimationFrame(() => requestAnimationFrame(syncTagStrip));
  }));
  document.addEventListener('click', () => {
    closeColumnMenu();
    if (tagFilterMenu) tagFilterMenu.hidden = true;
    tagFilterToggle?.setAttribute('aria-expanded', 'false');
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') closeColumnMenu();
  });
  window.addEventListener('resize', closeColumnMenu);
  tableWrap?.addEventListener('scroll', () => { closeColumnMenu(); syncTagStrip(); }, {passive: true});
  window.addEventListener('resize', syncTagStrip);
  applyPreviewFilters();
  requestAnimationFrame(syncTagStrip);
});

document.querySelectorAll('[data-catalogue-editor]').forEach((editor) => {
  const table = editor.querySelector('[data-catalogue-editor-table]');
  const requestedRowValue = new URLSearchParams(window.location.search).get('focus_row');
  const requestedRowIndex = requestedRowValue === null ? Number.NaN : Number(requestedRowValue);
  const saveForm = editor.querySelector('[data-catalogue-editor-save]');
  const reenumerate = editor.querySelector('[data-catalogue-reenumerate]');
  const closeDialog = editor.querySelector('[data-catalogue-editor-close-dialog]');
  const contentField = editor.querySelector('[data-catalogue-editor-content]');
  const heading = editor.querySelector('[data-catalogue-editor-heading]');
  const copy = editor.querySelector('[data-catalogue-editor-copy]');
  const optionsLabel = editor.querySelector('[data-catalogue-editor-options-label]');
  const options = editor.querySelector('[data-catalogue-editor-options]');
  const labelFormatControl = editor.querySelector('[data-catalogue-editor-label-format]');
  const labelFormatTitle = editor.querySelector('[data-catalogue-editor-format-title]');
  const labelFormatColor = editor.querySelector('[data-catalogue-editor-label-format-color]');
  const labelFormatColorValue = editor.querySelector('[data-catalogue-editor-label-format-colour-value]');
  const labelFormatFont = editor.querySelector('[data-catalogue-editor-label-format-font]');
  const labelFormatSize = editor.querySelector('[data-catalogue-editor-label-format-size]');
  const labelFormatBold = editor.querySelector('[data-catalogue-editor-label-format-bold]');
  const labelFormatItalic = editor.querySelector('[data-catalogue-editor-label-format-italic]');
  const labelFormatUnderline = editor.querySelector('[data-catalogue-editor-label-format-underline]');
  const labelFormatAutomatic = editor.querySelector('[data-catalogue-editor-label-format-automatic]');
  const kpiAggregationLabel = editor.querySelector('[data-catalogue-editor-kpi-aggregation-label]');
  const kpiAggregation = editor.querySelector('[data-catalogue-editor-kpi-aggregation]');
  const apply = editor.querySelector('[data-catalogue-editor-apply]');
  const helper = editor.querySelector('.catalogue-editor-helper');
  const helperClose = editor.querySelector('[data-catalogue-editor-helper-close]');
  const helperDone = editor.querySelector('[data-catalogue-editor-helper-done]');
  const filterBuilder = editor.querySelector('[data-catalogue-filter-builder]');
  const filterConditions = editor.querySelector('[data-catalogue-filter-conditions]');
  const addFilter = editor.querySelector('[data-catalogue-filter-add]');
  const chartPreview = editor.querySelector('[data-catalogue-chart-preview]');
  const chartPreviewDialog = chartPreview?.querySelector('.catalogue-chart-preview-dialog');
  const chartPreviewTitle = editor.querySelector('[data-catalogue-chart-preview-title]');
  const chartPreviewSummary = editor.querySelector('[data-catalogue-chart-preview-summary]');
  const chartPreviewTable = editor.querySelector('[data-catalogue-chart-preview-table]');
  const chartPreviewClose = editor.querySelector('[data-catalogue-chart-preview-close]');
  const chartPreviewTableWrap = chartPreviewTable?.closest('.table-wrap');
  const chartPreviewImage = editor.querySelector('[data-catalogue-chart-preview-image]');
  const chartPreviewImageContent = editor.querySelector('[data-catalogue-chart-preview-image-content]');
  const chartPreviewSandbox = editor.querySelector('[data-catalogue-chart-preview-sandbox]');
  const chartPreviewFields = editor.querySelector('[data-catalogue-chart-preview-fields]');
  const chartPreviewData = editor.querySelector('[data-catalogue-chart-preview-data]');
  const chartPreviewDataOverlay = editor.querySelector('[data-catalogue-chart-preview-data-overlay]');
  const chartPreviewDataPanel = editor.querySelector('[data-catalogue-chart-preview-data-panel]');
  const chartPreviewDataExport = editor.querySelector('[data-catalogue-chart-preview-data-export]');
  const chartPreviewUpdate = editor.querySelector('[data-catalogue-chart-preview-update]');
  const chartPreviewActionClose = editor.querySelector('[data-catalogue-chart-preview-action-close]');
  let chartPreviewImageUrl = '';
  let chartPreviewRow = null;
  let chartPreviewTimer = null;
  let chartPreviewController = null;
  let chartPreviewRequest = 0;
  const chartPreviewDatasetPageSize = 100;
  if (!table || !saveForm || !contentField || !heading || !copy || !optionsLabel || !options || !apply || !helper) return;

  // The editor panel uses backdrop effects, which establish a containing block
  // for fixed descendants. Move the floating helper to the document root so
  // its viewport coordinates line up exactly with the active table cell.
  document.body.append(helper);

  let suggestions = {};
  try { suggestions = JSON.parse(editor.dataset.editorSuggestions || '{}'); } catch (_error) { suggestions = {}; }
  let calculatedDimensions = [];
  try { calculatedDimensions = JSON.parse(editor.dataset.calculatedDimensions || '[]'); } catch (_error) { calculatedDimensions = []; }
  const initialCalculatedDimensionNames = new Set(calculatedDimensions.map((item) => String(item.name || '').toLocaleLowerCase()));
  const baseSuggestionColumns = Object.fromEntries(Object.entries(suggestions.columns || {}).map(([source, values]) => [
    source, values.filter((value) => !initialCalculatedDimensionNames.has(String(value).toLocaleLowerCase())),
  ]));
  const refreshCalculatedDimensionSuggestions = () => {
    suggestions.columns = Object.fromEntries(Object.entries(baseSuggestionColumns).map(([source, values]) => [
      source,
      [...new Set([
        ...values,
        ...calculatedDimensions.filter((item) => (item.sources || []).includes(source)).map((item) => item.name),
      ])].sort((left, right) => left.localeCompare(right)),
    ]));
    editor.dataset.editorSuggestions = JSON.stringify(suggestions);
    editor.dataset.calculatedDimensions = JSON.stringify(calculatedDimensions);
  };
  refreshCalculatedDimensionSuggestions();

  // The editor opens in the page holding this one when it is embedded (PPT Designer), above both.
  const openCalculatedDimensionsManager = () => {
    let manager = window.AutoCalculatedFields;
    try {
      if (window.top !== window && window.top.location.origin === window.location.origin && window.top.AutoCalculatedFields) manager = window.top.AutoCalculatedFields;
    } catch (_error) { manager = window.AutoCalculatedFields; }
    manager?.open({onChange: (fields) => { calculatedDimensions = fields; refreshCalculatedDimensionSuggestions(); }});
  };
  editor.querySelector('[data-manage-calculated-dimensions]')?.addEventListener('click', () => { void openCalculatedDimensionsManager(); });
  editor.querySelector('[data-catalogue-chart-preview-manage-dimensions]')?.addEventListener('click', () => { void openCalculatedDimensionsManager(); });
  let activeCell = null;
  const catalogueHeaders = Array.from(table.querySelectorAll('thead th[data-catalogue-field]'))
    .map((cell) => cell.dataset.catalogueField);
  const fieldColumns = new Set(['Filters', 'Rows Split', 'Columns Split', 'Legend']);
  const assistedFields = new Set(['Dynamic Rows Field', 'Dynamic Columns Field', 'Layout', 'Source Dataset', 'KPI', 'Chart type', 'Filters', 'Rows Split', 'Columns Split', 'Legend', 'Legend Position', 'Legend Format', 'Label Position', 'Label Format', 'Axis X Range', 'Axis Y Range', 'Exclude Null/Empty', 'Exclude Zero']);
  const splitColumns = new Set(['Rows Split', 'Columns Split']);
  const validationAlert = document.querySelector('[data-catalogue-validation-alert]');
  const validationMessage = validationAlert?.querySelector('[data-catalogue-validation-message]');
  const showCatalogueValidation = (message) => {
    if (validationMessage) validationMessage.textContent = message || '';
    if (validationAlert) validationAlert.hidden = !message;
  };
  // The charts that use a field only the CDRs of one NR Mode have (they show no samples of the other one).
  const nrModeWarning = document.querySelector('[data-catalogue-nr-mode-warning]');
  const showNrModeWarnings = (warnings = []) => {
    if (!nrModeWarning) return;
    nrModeWarning.querySelector('[data-catalogue-nr-mode-warning-message]').textContent = warnings.join(' ');
    nrModeWarning.hidden = !warnings.length;
  };
  const canonicalFilterValue = (value) => String(value || '')
    .replace(/\u00a0/g, ' ')
    .split(/\s*;\s*|\s*[\r\n]+\s*/)
    .map((clause) => clause.trim())
    .filter(Boolean)
    .join('; ');
  const displayedFilterValue = (value) => canonicalFilterValue(value).replace(/; /g, ';\n');
  const renderAddedText = (container, value, original = null) => {
    const current = String(value || '');
    if (original === null || current === String(original || '') || current.length <= String(original || '').length) {
      container.append(document.createTextNode(current));
      return;
    }
    const baseline = String(original || '');
    let prefix = 0;
    while (prefix < baseline.length && prefix < current.length && baseline[prefix] === current[prefix]) prefix += 1;
    let suffix = 0;
    while (suffix < baseline.length - prefix && baseline[baseline.length - 1 - suffix] === current[current.length - 1 - suffix]) suffix += 1;
    const addedEnd = current.length - suffix;
    container.append(document.createTextNode(current.slice(0, prefix)));
    const added = document.createElement('mark');
    added.className = 'catalogue-cell-added-text';
    added.textContent = current.slice(prefix, addedEnd);
    container.append(added, document.createTextNode(current.slice(addedEnd)));
  };
  const refreshCellEditedState = (cell) => {
    if (!cell) return;
    const current = cell.dataset.catalogueField === 'Filters' ? canonicalFilterValue(cell.textContent) : cell.textContent.trim();
    cell.classList.toggle('is-edited', current !== (cell.dataset.originalValue || ''));
  };
  const renderFilterCell = (cell, value, original = null) => {
    const clauses = canonicalFilterValue(value).split('; ').filter(Boolean);
    const originalClauses = original === null ? [] : canonicalFilterValue(original).split('; ').filter(Boolean);
    cell.replaceChildren(...clauses.map((clause, index) => {
      const line = document.createElement('div');
      line.className = 'catalogue-filter-cell-line';
      // Inserting a condition shifts every following line. Match an unchanged
      // clause by content before falling back to its former position so moved
      // conditions are not incorrectly painted as newly added text.
      const originalClause = originalClauses.includes(clause) ? clause : (originalClauses[index] || '');
      renderAddedText(line, clause, original === null ? null : originalClause);
      if (index < clauses.length - 1) line.append(document.createTextNode(';'));
      return line;
    }));
  };
  const filterValidationError = (value) => {
    const clauses = canonicalFilterValue(value).split('; ').filter(Boolean);
    for (const clause of clauses) {
    const match = clause.match(/^(.+?)\s+(NOT\s+CONTAINS|NOT\s+IN|CONTAINS|IN|>=|<=|!=|=|>|<)\s+(.+)$/i);
      if (!match) return `Invalid filter '${clause}': expected 'Column OP value' and a semicolon between conditions.`;
    const operator = match[2].replace(/\s+/g, ' ').toUpperCase();
      if (['IN', 'NOT IN'].includes(operator) && !/^\([^()]+\)$/.test(match[3].trim())) {
        const detail = /\)\s*\S/.test(match[3])
          ? 'a semicolon is required after the closing parenthesis'
          : 'IN values must use parentheses';
        return `Invalid filter '${clause}': ${detail}.`;
      }
    }
    return '';
  };
  const refreshFilterValidationAlert = () => {
    if (!validationAlert) return '';
    const rows = Array.from(table.querySelectorAll('tbody tr'));
    let invalid = null;
    for (const row of rows) {
      const value = rowValue(row, 'Filters');
      const error = value ? filterValidationError(value) : '';
      if (!error) continue;
      const slide = rowValue(row, 'Slide') || '?';
      // As the server names it: the place of the row among the rows of its slide.
      const chart = rows.filter((candidate) => (
        rowValue(candidate, 'Slide') === slide && rows.indexOf(candidate) <= rows.indexOf(row)
      )).length || 1;
      invalid = `Slide: ${slide} - Chart: ${chart} -> ${error}`;
      break;
    }
    showCatalogueValidation(invalid);
    return invalid || '';
  };
  const optionList = (field, cell) => {
    if (field === 'Layout') return suggestions.layouts || [];
    if (field === 'Chart type') return suggestions.chart_types || [];
    if (field === 'Legend Position') return suggestions.legend_positions || [];
    if (field === 'Label Position') return suggestions.label_positions || [];
    if (field === 'Exclude Null/Empty' || field === 'Exclude Zero') return suggestions.boolean_values || ['', 'Yes'];
    if (field === 'Source Dataset') return Object.keys(suggestions.columns || {}).map((source) => source.replace(/^cdr-/, 'CDR-').replace(/(^|-)\w/g, (letter) => letter.toUpperCase()));
    if (fieldColumns.has(field) || field === 'KPI' || field === 'Dynamic Rows Field' || field === 'Dynamic Columns Field') {
      const row = cell.closest('tr');
      const source = row?.querySelector('[data-catalogue-field="Source Dataset"]')?.textContent.trim().toLocaleLowerCase();
      const fields = suggestions.columns?.[source] || [];
      return field.startsWith('Dynamic ') ? ['', ...fields] : fields;
    }
    return [];
  };
  const helperCopy = (field) => {
    if (field === 'Layout') return 'Choose one of the layouts defined by the selected PowerPoint template. It replaces the current value.';
    if (field === 'Chart type') return 'Choose one supported chart type. It replaces the current value.';
    if (field === 'Source Dataset') return 'Choose the Source Dataset used to create this chart. It replaces the current value.';
    if (field === 'Dynamic Rows Field') return 'Choose the source field whose distinct values create grid rows. Leave empty when rows are fixed.';
    if (field === 'Dynamic Columns Field') return 'Choose the source field whose distinct values create grid columns. Leave empty when columns are fixed.';
    if (field === 'KPI') return 'Choose a processed field and, optionally, an explicit aggregation. COUNT counts non-empty rows; COUNTD counts distinct values.';
    if (field === 'Legend') return 'Select one or more CDR fields to use as the displayed legend labels. Values are stored as a comma-separated list.';
    if (field === 'Legend Position') return 'Leave this empty when the chart has no legend, or choose where the legend is drawn.';
    if (field === 'Label Position') return 'Override value-label placement for any chart: None hides labels; Top, Up, Middle and Down select their chart-aware position. Leave empty to retain automatic placement.';
    if (field === 'Label Format') return 'Choose a color, font and styles. They are stored as a JSON list; leave the cell empty to retain automatic formatting. Tiny labels beside stacked segments retain their segment colour.';
    if (field === 'Legend Format') return 'Choose a color, font and styles for legend captions and aggregation titles. They are stored as a JSON list; leave the cell empty to retain the standard chart format.';
    if (field === 'Axis X Range') return 'Optional horizontal-axis range in chart units: [min,max], [min,] or [,max]. Leave empty to keep automatic limits.';
    if (field === 'Axis Y Range') return 'Optional vertical-axis range in chart units: [min,max], [min,] or [,max]. Percentage charts use values from 0 to 100.';
    if (field === 'Exclude Null/Empty') return 'Choose Yes to exclude rows whose plotted value is null or empty. Leave empty to keep them.';
    if (field === 'Exclude Zero') return 'Choose Yes to exclude rows whose plotted numeric value is exactly zero. Leave empty to keep them.';
    if (field === 'Filters') return 'Build complete conditions from a processed CDR field, operator and real observed value. Conditions are joined with semicolons (AND), and the cell remains manually editable.';
    if (field === 'Rows Split') return 'Select one or more dimensions for the chart category axis or table rows. They are appended with ×.';
    if (field === 'Columns Split') return 'Select one or more dimensions for comparison series or table columns. They are appended with ×.';
    return 'This value can be edited directly. Select Layout, Chart type, Filters or Grouping for contextual suggestions.';
  };
  const selectedSource = (cell) => cell?.closest('tr')?.querySelector('[data-catalogue-field="Source Dataset"]')?.textContent.trim().toLocaleLowerCase() || '';
  const filterOperators = [
    ['=', 'Equals (=)'], ['!=', 'Not equal (!=)'], ['CONTAINS', 'Contains'], ['NOT CONTAINS', 'Not contains'],
    ['IN', 'In list (IN)'], ['NOT IN', 'Not in list (NOT IN)'], ['<', 'Less than (<)'], ['<=', 'Less than or equal (≤)'],
    ['>', 'Greater than (>)'], ['>=', 'Greater than or equal (≥)'],
  ];
  const parseFilterConditions = (raw) => String(raw || '').replace(/\u00a0/g, ' ').split(';').map((clause) => {
    const match = clause.trim().match(/^(.+?)\s+(NOT\s+CONTAINS|NOT\s+IN|CONTAINS|IN|>=|<=|!=|=|>|<)\s+(.+)$/i);
    if (!match) return null;
    const [, field, operator, value] = match;
    return { field: field.trim(), operator: operator.replace(/\s+/g, ' ').toUpperCase(), value: value.trim().replace(/^\((.*)\)$/, '$1') };
  }).filter(Boolean);
  const syncFilterCell = () => {
    if (!activeCell || activeCell.dataset.catalogueField !== 'Filters' || !filterConditions) return;
    const clauses = Array.from(filterConditions.querySelectorAll('[data-filter-condition]')).map((row) => {
      const field = row.querySelector('[data-filter-field]')?.value.trim();
      const operator = row.querySelector('[data-filter-operator]')?.value.trim();
      const rawValue = row.querySelector('[data-filter-value]')?.value.trim();
      if (!field || !operator || !rawValue) return '';
      const listOperator = ['IN', 'NOT IN', 'CONTAINS', 'NOT CONTAINS'].includes(operator);
      const value = listOperator && rawValue.includes(',') && !/^\(.+\)$/.test(rawValue) ? `(${rawValue})` : rawValue;
      return `${field} ${operator} ${value}`;
    }).filter(Boolean);
    renderFilterCell(activeCell, clauses.join('; '));
    refreshCellEditedState(activeCell);
    if (activeCell.classList.contains('is-edited')) {
      renderFilterCell(activeCell, clauses.join('; '), activeCell.dataset.originalValue || '');
    }
    refreshFilterValidationAlert();
    scheduleCatalogueValidation();
  };
  const addFilterCondition = (condition = {}) => {
    if (!filterConditions || !activeCell) return;
    const source = selectedSource(activeCell);
    const fields = suggestions.columns?.[source] || [];
    const row = document.createElement('div');
    row.className = 'catalogue-filter-condition';
    row.dataset.filterCondition = '';
    const field = document.createElement('select');
    field.dataset.filterField = '';
    field.dataset.searchableSelect = '';
    field.setAttribute('aria-label', 'Filter field');
    field.append(new Option('Choose field', ''));
    const vendorIdentity = value => String(value).toLowerCase().replace(/[^a-z0-9]/g, '');
    const vendorField = value => (['vendor', 'vendorv3', 'vendoronly'].includes(vendorIdentity(value)) ? 'Vendor'
      : ['operatorvendor', 'opvendor'].includes(vendorIdentity(value)) ? 'Operator_Vendor' : value);
    [...new Set(fields.map(vendorField))].forEach(value => field.add(new Option(value, value)));
    const normalizedOption = (select, requested) => {
      const normalize = (value) => String(value || '').toLocaleLowerCase().replace(/[^a-z0-9]+/g, '');
      return Array.from(select.options).find((option) => normalize(option.value) === normalize(requested))?.value || requested || '';
    };
    field.value = normalizedOption(field, vendorField(condition.field));
    const operator = document.createElement('select');
    operator.dataset.filterOperator = '';
    operator.dataset.searchableSelect = '';
    operator.setAttribute('aria-label', 'Filter operator');
    filterOperators.forEach(([value, label]) => operator.add(new Option(label, value)));
    operator.value = normalizedOption(operator, condition.operator || '=');
    const value = document.createElement('input');
    const list = document.createElement('datalist');
    const listId = `catalogue-filter-values-${Date.now()}-${Math.random().toString(16).slice(2)}`;
    value.type = 'text'; value.dataset.filterValue = ''; value.placeholder = 'Choose or type a value'; value.setAttribute('list', listId);
    list.id = listId;
    let valueRequest = 0;
    const updateValues = async () => {
      const request = ++valueRequest;
      const selectedField = field.value;
      list.replaceChildren();
      if (!source || !selectedField) return;
      try {
        const query = new URLSearchParams({
          source, column: selectedField,
          catalogue_id: editor.dataset.templateIdentifier,
        });
        const response = await fetch(`/workspace-config/catalogue-filter-values?${query.toString()}`, { credentials: 'same-origin' });
        const payload = response.ok ? await response.json() : { values: [] };
        if (request !== valueRequest) return;
        const available = Array.isArray(payload.values) ? payload.values : [];
        list.replaceChildren(...vendorOnlyFilterChoices(selectedField, available).map(({value, label}) => new Option(label, value)));
      } catch (_error) {
        // A value may always be entered manually if contextual values are unavailable.
      }
    };
    value.value = condition.value || '';
    updateValues();
    const remove = document.createElement('button');
    remove.type = 'button'; remove.className = 'catalogue-filter-remove'; remove.textContent = '−'; remove.title = 'Remove condition'; remove.setAttribute('aria-label', 'Remove filter condition');
    // The conditions reach the cell with Apply filter, once the filter is complete.
    field.addEventListener('change', updateValues);
    remove.addEventListener('click', () => row.remove());
    row.append(field, operator, value, remove, list);
    filterConditions.append(row);
    setupSearchableSingleSelects();
    // The visual searchable controls are sibling shells. Hydrate them from
    // the native select after they have been mounted, so existing clauses are
    // visible immediately rather than showing their search placeholder.
    window.requestAnimationFrame(() => {
      [field, operator].forEach((select) => {
        const input = select.nextElementSibling?.querySelector('.searchable-select-input');
        if (input) input.value = select.selectedOptions[0]?.textContent?.trim() || '';
      });
      value.value = condition.value || '';
    });
  };
  const populateFilterBuilder = (cell) => {
    if (!filterBuilder || !filterConditions) return;
    filterConditions.replaceChildren();
    const conditions = parseFilterConditions(cell.textContent);
    (conditions.length ? conditions : [{}]).forEach(addFilterCondition);
    filterBuilder.hidden = false;
  };
  const hideCellAssistance = () => {
    helper.hidden = true;
    delete helper.dataset.catalogueAssistanceField;
    helper.classList.remove('catalogue-editor-menu-open');
    helper.querySelectorAll('.searchable-select-menu, .multiselect-menu').forEach((menu) => {
      menu.style.removeProperty('position');
      menu.style.removeProperty('left');
      menu.style.removeProperty('top');
      menu.style.removeProperty('bottom');
      menu.style.removeProperty('right');
      menu.style.removeProperty('width');
      menu.style.removeProperty('max-height');
    });
  };
  const placeAssistanceMenu = (target) => {
    const shell = target.closest?.('.searchable-select-shell, .multiselect-shell');
    const menu = shell?.querySelector('.searchable-select-menu:not([hidden]), .multiselect-menu:not([hidden])');
    const editorPanel = editor.closest('.slides-templates-editor-panel');
    if (!shell || !menu || !editorPanel) return;
    const panelBounds = editorPanel.getBoundingClientRect();
    const shellBounds = shell.getBoundingClientRect();
    const gap = 7;
    // The editor panel can be taller than the viewport.  Constrain the menu
    // to the visible part of both, otherwise a fixed menu can be placed below
    // the screen and look as though it refused to open.
    const visiblePanelTop = Math.max(8, panelBounds.top);
    const visiblePanelBottom = Math.min(window.innerHeight - 8, panelBounds.bottom);
    const below = Math.max(0, visiblePanelBottom - shellBounds.bottom - gap);
    const above = Math.max(0, shellBounds.top - visiblePanelTop - gap);
    const openBelow = below >= above;
    const availableHeight = openBelow ? below : above;
    // A compact, scrollable list remains usable even when there is little
    // room beside the Cell Assistance dialog.
    const maxHeight = Math.max(96, Math.min(360, availableHeight));
    const width = Math.max(180, Math.min(shellBounds.width, panelBounds.right - shellBounds.left));
    menu.style.position = 'fixed';
    menu.style.left = `${Math.max(panelBounds.left, Math.min(shellBounds.left, panelBounds.right - width))}px`;
    menu.style.right = 'auto';
    menu.style.width = `${width}px`;
    menu.style.maxHeight = `${maxHeight}px`;
    if (openBelow) {
      menu.style.top = `${shellBounds.bottom + gap}px`;
      menu.style.bottom = 'auto';
    } else {
      menu.style.bottom = `${Math.max(0, window.innerHeight - shellBounds.top + gap)}px`;
      menu.style.top = 'auto';
    }
    helper.classList.add('catalogue-editor-menu-open');
  };
  const positionCellAssistance = (cell) => {
    helper.hidden = false;
    window.requestAnimationFrame(() => {
      const cellBounds = cell.getBoundingClientRect();
      const gap = 6;
      const helperBounds = helper.getBoundingClientRect();
      const helperWidth = helperBounds.width;
      const helperHeight = helperBounds.height;
      const cellCenterX = cellBounds.left + (cellBounds.width / 2);
      const isLeftHalf = cellCenterX < window.innerWidth / 2;
      const isTopHalf = cellBounds.top + (cellBounds.height / 2) < window.innerHeight / 2;
      // Anchor diagonally from the active cell. This keeps the source visible
      // while making the assistance panel unambiguously belong to that cell.
      let left = isLeftHalf ? cellBounds.right + gap : cellBounds.left - helperWidth - gap;
      let top = isTopHalf ? cellBounds.bottom + gap : cellBounds.top - helperHeight - gap;

      // Preserve the diagonal anchor whenever possible; only constrain it at
      // a viewport edge so the panel never becomes inaccessible.
      left = Math.min(Math.max(gap, left), window.innerWidth - helperWidth - gap);
      top = Math.min(Math.max(gap, top), window.innerHeight - helperHeight - gap);
      helper.style.left = `${left}px`;
      helper.style.top = `${top}px`;
    });
  };
  const selectCell = (cell) => {
    if (cell.getAttribute('aria-disabled') === 'true') {
      if (activeCell) activeCell.classList.remove('is-selected');
      activeCell = null;
      hideCellAssistance();
      return;
    }
    if (activeCell) activeCell.classList.remove('is-selected');
    activeCell = cell;
    activeCell.classList.add('is-selected');
    const field = cell.dataset.catalogueField || '';
    if (!assistedFields.has(field)) {
      hideCellAssistance();
      return;
    }
    helper.dataset.catalogueAssistanceField = field;
    heading.textContent = field || 'Selected cell';
    copy.textContent = helperCopy(field);
    if (labelFormatControl) labelFormatControl.hidden = !['Label Format', 'Legend Format'].includes(field);
    if (labelFormatTitle) labelFormatTitle.textContent = field === 'Legend Format' ? 'Legend format' : 'Label format';
    if (['Label Format', 'Legend Format'].includes(field)) {
      let tokens = [];
      try { tokens = JSON.parse(cell.textContent.trim() || '[]'); } catch (_error) { tokens = []; }
      if (labelFormatColor) labelFormatColor.value = tokens.find((token) => /^#[0-9a-f]{6}$/i.test(token)) || '#FFFFFF';
      if (labelFormatColorValue) labelFormatColorValue.textContent = labelFormatColor?.value.toUpperCase() || '#FFFFFF';
      if (labelFormatFont) labelFormatFont.value = tokens.find((token) => labelFormatFont.querySelector(`option[value="${CSS.escape(token)}"]`)) || 'Arial';
      if (labelFormatSize) labelFormatSize.value = tokens.find((token) => ['Small', 'Medium', 'Large'].includes(token)) || 'Medium';
      if (labelFormatBold) labelFormatBold.checked = tokens.includes('Bold');
      if (labelFormatItalic) labelFormatItalic.checked = tokens.includes('Italic');
      if (labelFormatUnderline) labelFormatUnderline.checked = tokens.includes('Underline');
    }
    const kpiExpression = cell.textContent.trim().match(/^\s*(SUM|COUNTD|COUNT|AVERAGE|AVG|MEAN|MAX|MIN|MEDIAN)\s*\(\s*(.+?)\s*\)\s*$/i);
    if (kpiAggregationLabel) kpiAggregationLabel.hidden = field !== 'KPI';
    if (kpiAggregation) kpiAggregation.value = field === 'KPI' && kpiExpression
      ? ({AVG: 'AVERAGE', MEAN: 'AVERAGE'}[kpiExpression[1].toUpperCase()] || kpiExpression[1].toUpperCase())
      : '';
    const values = optionList(field, cell);
    const allowsMultiple = fieldColumns.has(field);
    options.multiple = allowsMultiple;
    options.size = allowsMultiple ? 11 : 1;
    options.replaceChildren();
    const existingValues = new Set(
      (allowsMultiple
        ? cell.textContent.split(splitColumns.has(field) ? /(?:\s*×\s*|\s+[xX]\s+)/ : /\s*,\s*/)
        : [field === 'KPI' && kpiExpression ? kpiExpression[2] : cell.textContent])
        .map((value) => value.trim())
        .filter(Boolean),
    );
    const normaliseOptionValue = (value) => String(value || '')
      .trim().toLocaleLowerCase().replace(/[\s_-]+/g, ' ');
    const hasExistingValue = (value) => Array.from(existingValues).some(
      (existing) => normaliseOptionValue(existing) === normaliseOptionValue(value),
    );
    if (values.length || existingValues.size) {
      const orderedValues = field === 'Layout' ? [
        ...new Set(values),
        ...Array.from(existingValues).filter((value) => !values.some((candidate) => normaliseOptionValue(candidate) === normaliseOptionValue(value))),
      ] : [
        ...existingValues,
        ...values.filter((value) => !hasExistingValue(value)),
      ];
      orderedValues.forEach((value) => options.add(new Option(
        field === 'Legend Position' && !value ? 'No legend position' : (field === 'Label Position' && !value ? 'Automatic' : value),
        value, false, hasExistingValue(value),
      )));
      // Explicitly assign the matching value as well as marking its option.
      // This keeps the searchable single-select hydrated after it is rebuilt.
      if (!allowsMultiple) {
        const selected = Array.from(options.options).find((option) => hasExistingValue(option.value));
        options.value = selected?.value || '';
      }
    } else {
      options.add(new Option('No contextual values are defined for this field. Edit it manually.', '', true, false));
      options.options[0].disabled = true;
    }
    optionsLabel.hidden = ['Label Format', 'Legend Format'].includes(field);
    if (field === 'Filters') {
      optionsLabel.hidden = true;
      populateFilterBuilder(cell);
    } else if (filterBuilder) {
      filterBuilder.hidden = true;
    }
    options.dispatchEvent(new Event('searchable-select:options-updated'));
    options.dispatchEvent(new Event('multiselect:options-updated'));
    // A preceding single-value field removes the custom control; recreate it
    // whenever this cell switches Available values back to multi-select.
    setupCustomMultiSelects();
    setupSearchableSingleSelects();
    if (!allowsMultiple) {
      window.requestAnimationFrame(() => {
        const input = options.nextElementSibling?.querySelector('.searchable-select-input');
        if (input) input.value = options.selectedOptions[0]?.textContent?.trim() || '';
      });
    }
    positionCellAssistance(cell);
  };
  const applyLabelFormat = () => {
    if (!activeCell || !['Label Format', 'Legend Format'].includes(activeCell.dataset.catalogueField)) return;
    if (labelFormatColorValue) labelFormatColorValue.textContent = labelFormatColor?.value.toUpperCase() || '#FFFFFF';
    const tokens = [labelFormatColor?.value.toUpperCase(), labelFormatFont?.value, labelFormatSize?.value, labelFormatBold?.checked && 'Bold', labelFormatItalic?.checked && 'Italic', labelFormatUnderline?.checked && 'Underline'].filter(Boolean);
    activeCell.textContent = JSON.stringify(tokens);
    refreshCellEditedState(activeCell);
  };
  [labelFormatColor, labelFormatFont, labelFormatSize, labelFormatBold, labelFormatItalic, labelFormatUnderline].forEach((control) => control?.addEventListener('input', applyLabelFormat));
  labelFormatAutomatic?.addEventListener('click', () => {
    if (!activeCell || !['Label Format', 'Legend Format'].includes(activeCell.dataset.catalogueField)) return;
    activeCell.textContent = '';
    refreshCellEditedState(activeCell);
  });
  const selectedCellFromEvent = (event) => {
    const cell = event.target.closest?.('[data-catalogue-field]');
    if (!cell) return null;
    const viewport = table.closest('.table-wrap');
    if (!viewport) return cell;
    const viewportBounds = viewport.getBoundingClientRect();
    const cellBounds = cell.getBoundingClientRect();
    const cellIsVisible = (
      cellBounds.right > viewportBounds.left
      && cellBounds.left < viewportBounds.right
      && cellBounds.bottom > viewportBounds.top
      && cellBounds.top < viewportBounds.bottom
    );
    const clickIsVisible = (
      typeof event.clientX !== 'number'
      || (
        event.clientX >= viewportBounds.left
        && event.clientX <= viewportBounds.right
        && event.clientY >= viewportBounds.top
        && event.clientY <= viewportBounds.bottom
      )
    );
    return cellIsVisible && clickIsVisible ? cell : null;
  };

  const updateRowActionStates = () => {
    const rows = Array.from(table.querySelectorAll('tbody tr'));
    const blocks = [];
    rows.forEach((row) => {
      const slide = rowValue(row, 'Slide');
      if (!blocks.length || blocks.at(-1).slide !== slide) blocks.push({slide, rows: []});
      blocks.at(-1).rows.push(row);
    });
    rows.forEach((row) => {
      const block = blocks.find((item) => item.rows.includes(row));
      const rowIndex = block.rows.indexOf(row);
      const chartAction = (name) => row.querySelector(`[data-catalogue-chart-action="${name}"]`);
      if (chartAction('up')) chartAction('up').disabled = rowIndex === 0;
      if (chartAction('down')) chartAction('down').disabled = rowIndex === block.rows.length - 1;
      if (chartAction('delete')) chartAction('delete').disabled = rows.length <= 1;
    });
    blocks.forEach((block, index) => {
      const action = (name) => block.rows[0].querySelector(`[data-catalogue-slide-action="${name}"]`);
      if (action('up')) action('up').disabled = index === 0;
      if (action('down')) action('down').disabled = index === blocks.length - 1;
      if (action('delete')) action('delete').disabled = blocks.length <= 1;
    });
  };
  const sharedSlideFields = ['Slide', 'Slide Tittle', 'Slide Subtittle', 'Layout'];
  const sharedValueKey = (field) => `catalogueShared${field.replace(/[^a-z0-9]+/gi, '')}`;
  const rowValue = (row, field) => {
    const value = row.querySelector(`[data-catalogue-field="${field}"]`)?.textContent.trim()
      ?? row.dataset[sharedValueKey(field)]
      ?? '';
    return field === 'Filters' ? canonicalFilterValue(value) : value;
  };
  const syncConditionalVisualCells = (row, {clear = true} = {}) => {
    if (!row) return;
    const applicability = {
      'Axis X Range': true,
      'Axis Y Range': true,
      'Label Position': true,
      'Label Format': true,
      'Legend Format': true,
    };
    Object.entries(applicability).forEach(([field, enabled]) => {
      const cell = row.querySelector(`[data-catalogue-field="${field}"]`);
      if (!cell) return;
      if (!enabled && clear && cell.textContent.trim()) cell.textContent = '';
      cell.contentEditable = enabled ? 'true' : 'false';
      cell.setAttribute('aria-disabled', String(!enabled));
      cell.classList.toggle('is-inapplicable', !enabled);
      cell.title = enabled ? '' : `${field} is not available for this chart type.`;
      refreshCellEditedState(cell);
    });
  };
  const rowValues = (row) => {
    const values = Object.fromEntries(catalogueHeaders.map((header) => [header, rowValue(row, header)]));
    values.__editedFields = Array.from(row.querySelectorAll('[data-catalogue-field].is-edited'))
      .map((cell) => cell.dataset.catalogueField);
    values.__originalValues = Object.fromEntries(catalogueHeaders.map((header) => {
      const cell = row.querySelector(`[data-catalogue-field="${header}"]`);
      return [header, cell?.dataset.originalValue ?? rowValue(row, header)];
    }));
    return values;
  };
  const createActionButton = (label, action, title, kind, className = '') => {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.dataset[kind === 'slide' ? 'catalogueSlideAction' : 'catalogueChartAction'] = action;
    button.title = title;
    button.setAttribute('aria-label', title);
    if (className) button.className = className;
    return button;
  };
  const actionButtons = (kind, hasSource = false) => {
    const subject = kind === 'slide' ? 'slide' : 'chart';
    return [
      createActionButton('↑', 'up', `Move ${subject} up`, kind),
      createActionButton('↓', 'down', `Move ${subject} down`, kind),
      createActionButton('+', 'insert', `Insert ${subject} below`, kind),
      createActionButton('−', 'delete', `Delete ${subject}`, kind, 'catalogue-row-delete'),
      createActionButton('⧉', 'duplicate', `Duplicate ${subject}`, kind),
      createActionButton('⇥', 'export', `Copy ${subject} to a template`, kind),
      ...(kind === 'chart' && hasSource ? [
        createActionButton('▥', 'preview', 'Preview chart data', kind),
        createActionButton('👁', 'chart-preview', 'Preview generated chart', kind),
      ] : []),
    ];
  };
  const actionButtonRows = (kind, hasSource = false) => {
    const buttons = actionButtons(kind, hasSource);
    const primary = document.createElement('div');
    primary.className = 'catalogue-action-row catalogue-action-row-primary';
    primary.append(...buttons.slice(0, 4));
    const secondary = document.createElement('div');
    secondary.className = 'catalogue-action-row catalogue-action-row-secondary';
    secondary.append(...buttons.slice(4));
    return [primary, secondary];
  };
  const createCatalogueRow = (sourceRow, blankChartFields = false) => {
    const source = sourceRow instanceof HTMLTableRowElement ? rowValues(sourceRow) : (sourceRow || {});
    const retained = ['Slide', 'Slide Tittle', 'Slide Subtittle', 'Layout'];
    const row = document.createElement('tr');
    const slideActions = document.createElement('td');
    slideActions.className = 'catalogue-slide-actions';
    slideActions.dataset.catalogueSlideActions = '';
    row.append(slideActions);
    catalogueHeaders.forEach((header) => {
      if (header === 'Chart Tittle') {
        const chartActions = document.createElement('td');
        chartActions.className = 'catalogue-chart-actions';
        chartActions.dataset.catalogueChartActions = '';
        chartActions.append(...actionButtonRows('chart', Boolean(String(source['Source Dataset'] || '').trim())));
        row.append(chartActions);
      }
      const cell = document.createElement('td');
      cell.contentEditable = 'true';
      cell.spellcheck = false;
      cell.dataset.catalogueField = header;
      // Only a newly inserted sibling starts with blank chart fields. Rows
      // rebuilt for grouping, sorting or saving must retain every definition.
      const value = blankChartFields && !retained.includes(header) ? '' : (source[header] || '');
      const originalValue = source.__originalValues?.[header] ?? value;
      cell.dataset.originalValue = originalValue;
      if (header === 'Filters') renderFilterCell(cell, value, source.__editedFields?.includes(header) ? originalValue : null);
      else if (source.__editedFields?.includes(header)) renderAddedText(cell, value, originalValue);
      else cell.textContent = value;
      if (source.__editedFields?.includes(header)) cell.classList.add('is-edited');
      row.append(cell);
    });
    syncConditionalVisualCells(row);
    return row;
  };
  const sortCatalogueRows = (rows) => rows.map((row, position) => {
    const slide = Number(row.Slide);
    return {row, position, slide: Number.isInteger(slide) && slide > 0 ? slide : null};
  }).sort((left, right) => {
    if (left.slide === null && right.slide === null) return left.position - right.position;
    if (left.slide === null) return 1;
    if (right.slide === null) return -1;
    return left.slide - right.slide || left.position - right.position;
  }).map(({row}) => row);
  const mergeSlideMetadataCells = () => {
    const rows = Array.from(table.querySelectorAll('tbody tr'));
    let start = 0;
    let slideBlockIndex = 0;
    while (start < rows.length) {
      const slide = rowValue(rows[start], 'Slide');
      let end = start + 1;
      while (end < rows.length && rowValue(rows[end], 'Slide') === slide) end += 1;
      const block = rows.slice(start, end);
      const tone = slideBlockIndex % 2 === 0 ? 'catalogue-slide-tone-purple' : 'catalogue-slide-tone-pink';
      block.forEach((row) => row.classList.add(tone));
      const slideActions = block[0].querySelector('[data-catalogue-slide-actions]');
      if (slideActions) {
        slideActions.replaceChildren(...actionButtonRows('slide'));
        slideActions.rowSpan = block.length;
      }
      block.slice(1).forEach((row) => row.querySelector('[data-catalogue-slide-actions]')?.remove());
      if (slide && block.length > 1) {
        sharedSlideFields.forEach((field) => {
          const master = block[0].querySelector(`[data-catalogue-field="${field}"]`);
          if (!master) return;
          const value = master.textContent.trim();
          const key = sharedValueKey(field);
          block.forEach((row) => { row.dataset[key] = value; });
          master.rowSpan = block.length;
          master.classList.add('catalogue-shared-slide-cell');
          master.addEventListener('input', () => {
            block.forEach((row) => { row.dataset[key] = master.textContent.trim(); });
          });
          block.slice(1).forEach((row) => row.querySelector(`[data-catalogue-field="${field}"]`)?.remove());
        });
      }
      start = end;
      slideBlockIndex += 1;
    }
  };
  const renderCatalogueRows = (rows) => {
    const body = table.querySelector('tbody');
    if (!body) return;
    // Do not pass createCatalogueRow directly to map: map also supplies the
    // row index, which must never be interpreted as blankChartFields.
    const renderedRows = sortCatalogueRows(rows).map((row) => createCatalogueRow(row));
    renderedRows.forEach((row, index) => { row.dataset.catalogueRowIndex = String(index); });
    body.replaceChildren(...renderedRows);
    mergeSlideMetadataCells();
    updateRowActionStates();
  };
  const normaliseCatalogueRows = () => {
    const body = table.querySelector('tbody');
    if (!body) return;
    renderCatalogueRows(Array.from(body.querySelectorAll('tr')).map(rowValues));
  };
  const serialiseCatalogueContent = () => {
    const escapeCsv = (value, preserveLineBreaks = false) => {
      const text = preserveLineBreaks ? String(value || '') : String(value || '').replace(/\r?\n/g, '\\n');
      return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
    };
    // Reading the grid must not rebuild every cell. This is also used by the
    // unsaved-changes check when closing or switching templates.
    const rows = Array.from(table.querySelectorAll('tbody tr')).map((row) => (
      catalogueHeaders.map((header) => {
        const value = rowValue(row, header);
        return escapeCsv(header === 'Filters' ? displayedFilterValue(value) : value, header === 'Filters');
      }).join(',')
    ));
    return [catalogueHeaders.map(escapeCsv).join(','), ...rows].join('\n');
  };
  let validationTimer = null;
  let validationRevision = 0;
  const validateCatalogueContent = async (content, revision, showNetworkError = false) => {
    try {
      const response = await fetch('/api/ppt-designer/templates/validate', {
        method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({catalogue_content: content}),
      });
      const result = await response.json().catch(() => ({}));
      if (revision !== validationRevision) return false;
      const error = response.ok && result.valid ? '' : (result.detail || 'Unable to validate the Report Template.');
      showCatalogueValidation(error);
      showNrModeWarnings(error ? [] : result.warnings || []);
      return !error;
    } catch (error) {
      if (revision !== validationRevision) return false;
      if (showNetworkError) showCatalogueValidation('Unable to validate the Report Template. Please retry.');
      return false;
    }
  };
  const scheduleCatalogueValidation = (delay = 350) => {
    window.clearTimeout(validationTimer);
    const revision = ++validationRevision;
    validationTimer = window.setTimeout(() => {
      if (refreshFilterValidationAlert()) return;
      void validateCatalogueContent(serialiseCatalogueContent(), revision);
    }, delay);
  };
  let savedCatalogueContent = '';
  const hasUnsavedCatalogueChanges = () => serialiseCatalogueContent() !== savedCatalogueContent;
  const acceptCurrentCatalogueAsBaseline = () => {
    table.querySelectorAll('[data-catalogue-field]').forEach((cell) => {
      const field = cell.dataset.catalogueField || '';
      const current = rowValue(cell.closest('tr'), field);
      cell.dataset.originalValue = current;
      cell.classList.remove('is-edited');
      if (field === 'Filters') renderFilterCell(cell, current);
      else cell.textContent = current;
    });
  };
  const renderChartPreview = (payload) => {
    if (!chartPreview || !chartPreviewTable || !chartPreviewTitle || !chartPreviewSummary) return;
    const rows = Array.isArray(payload.rows) ? payload.rows : [];
    const columns = Array.isArray(payload.summary?.columns) ? payload.summary.columns : [];
    chartPreviewTitle.textContent = `${payload.chart_title || 'Selected chart'} · ${payload.source || ''}`;
    chartPreviewSummary.textContent = `${payload.summary?.matched_rows ?? 0} matching rows from ${payload.summary?.source_rows ?? 0}; showing ${payload.summary?.shown_rows ?? 0}. Filters: ${payload.filters || 'No filters'}.`;
    chartPreviewTableWrap?.removeAttribute('hidden');
    if (chartPreviewImageUrl) { URL.revokeObjectURL(chartPreviewImageUrl); chartPreviewImageUrl = ''; }
    if (chartPreviewImageContent) chartPreviewImageContent.removeAttribute('src');
    if (chartPreviewImage) chartPreviewImage.hidden = true;
    if (chartPreviewSandbox) chartPreviewSandbox.hidden = true;
    const escapeHtml = (value) => String(value ?? '').replace(/[&<>'"]/g, (character) => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[character]));
    chartPreviewTable.innerHTML = columns.length
      ? `<thead><tr>${columns.map((column) => `<th>${escapeHtml(column)}</th>`).join('')}</tr></thead><tbody>${rows.length ? rows.map((item) => `<tr>${columns.map((column) => `<td>${escapeHtml(item[column])}</td>`).join('')}</tr>`).join('') : `<tr><td colspan="${columns.length}">No rows match this chart definition.</td></tr>`}</tbody>`
      : '<tbody><tr><td>No chart fields are available to preview.</td></tr></tbody>';
    chartPreview.hidden = false;
  };
  const closeChartPreview = () => { if (chartPreview) chartPreview.hidden = true; };
  chartPreviewClose?.addEventListener('click', closeChartPreview);
  chartPreviewActionClose?.addEventListener('click', closeChartPreview);
  chartPreview?.addEventListener('click', (event) => { if (event.target === chartPreview) closeChartPreview(); });
  // The previews read the CDRs of the NR Mode chosen in the editor: a template serves any NR Mode.
  const previewNrMode = () => editor.querySelector('[data-catalogue-preview-nr-mode]')?.value || 'NSA';
  const previewChartData = async (row, definition = {}) => {
    const endpoint = editor.dataset.chartPreviewUrl;
    if (!endpoint) return;
    const rowIndex = Array.from(table.querySelectorAll('tbody tr')).indexOf(row);
    if (rowIndex < 0) return;
    const button = row.querySelector('[data-catalogue-chart-action="preview"]');
    if (button) button.disabled = true;
    showLoadingOverlay('Generating Chart Data Preview', 'Please wait while the Chart Data Preview is generated.');
    try {
      const response = await fetch(endpoint, {
        method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({catalogue_content: serialiseCatalogueContent(), row_index: rowIndex, definition, nr_mode: previewNrMode()}),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || 'Unable to preview chart data.');
      renderChartPreview(payload);
    } catch (error) {
      showInfoDialog(error instanceof Error ? error.message : 'Unable to preview chart data.', {title: 'Chart Data Preview', tone: 'error'});
    } finally {
      hideLoadingOverlay();
      if (button) button.disabled = false;
    }
  };
  const previewDefinition = () => Object.fromEntries(Array.from(chartPreviewFields?.querySelectorAll('[name]') || []).map((control) => {
    if (!control.multiple) {
      if (control.name === 'kpi') {
        const operation = chartPreviewFields?.querySelector('[data-preview-kpi-aggregation]')?.value || '';
        return [control.name, operation && control.value ? `${operation}(${control.value})` : control.value];
      }
      return [control.name, control.value];
    }
    const separator = control.name === 'legend' ? ', ' : ' × ';
    return [control.name, Array.from(control.selectedOptions).map((option) => option.value).filter(Boolean).join(separator)];
  }));
  const previewDefinitionFromRow = (row) => ({
    chart_type: rowValue(row, 'Chart type'), chart_title: rowValue(row, 'Chart Tittle'), cdr_source: rowValue(row, 'Source Dataset'),
    kpi: rowValue(row, 'KPI'), filters: rowValue(row, 'Filters'), rows_split: rowValue(row, 'Rows Split'),
    columns_split: rowValue(row, 'Columns Split'), legend: rowValue(row, 'Legend'), legend_position: rowValue(row, 'Legend Position'), legend_format: rowValue(row, 'Legend Format'),
    axis_x_range: rowValue(row, 'Axis X Range'), axis_y_range: rowValue(row, 'Axis Y Range'),
    label_position: rowValue(row, 'Label Position'),
    label_format: rowValue(row, 'Label Format'),
    exclude_null_empty: rowValue(row, 'Exclude Null/Empty'), exclude_zero: rowValue(row, 'Exclude Zero'),
    dynamic_rows_field: rowValue(row, 'Dynamic Rows Field'), dynamic_columns_field: rowValue(row, 'Dynamic Columns Field'),
  });
  const renderChartPreviewSandbox = (row, definition = null) => {
    if (!chartPreviewSandbox || !chartPreviewFields) return;
    const current = definition || previewDefinitionFromRow(row);
    const regenerate = () => {
      if (chartPreviewTimer) window.clearTimeout(chartPreviewTimer);
      chartPreviewController?.abort();
      chartPreviewTimer = window.setTimeout(() => previewGeneratedChart(row, previewDefinition(), false), 350);
    };
    createInteractiveChartPreviewControls(chartPreviewFields, current, {
      columnsBySource: suggestions.columns,
      fields: [
        // Keep this sequence aligned with the editable Report Template columns.
        ['chart_title', 'Chart Tittle'], ['cdr_source', 'Source Dataset'], ['kpi', 'KPI'], ['chart_type', 'Chart Type'],
        ['dynamic_rows_field', 'Dynamic Rows Field'], ['dynamic_columns_field', 'Dynamic Columns Field'], ['filters', 'Filters'], ['rows_split', 'Rows'], ['columns_split', 'Columns'], ['legend', 'Legend'], ['legend_position', 'Legend Position'],
        ['legend_format', 'Legend Format'], ['label_position', 'Label Position'], ['label_format', 'Label Format'],
        ['axis_x_range', 'Axis X Range'], ['axis_y_range', 'Axis Y Range'], ['exclude_null_empty', 'Exclude Null/Empty'], ['exclude_zero', 'Exclude Zero'],
      ],
      textFields: {chart_title: true},
      // Keep these option sets identical to the persisted Chart Viewer.
      chartTypes: ['100% Stacked Vertical Bars', 'Count Stacked Horizontal Bars', 'CDF Line', 'Histogram Line', 'Histogram Bars', 'Multi KPI CDF Lines', 'Scatter', 'Table', 'Dynamic Table', 'Distribution Stacked Vertical Bars', 'Threshold Stacked Vertical Bars', 'Average Vertical Bars', 'Median Vertical Bars', 'Map',
        'Horizontal Bars', 'Dot Plot', 'Bullet Graph', 'Highlight Table', 'Bar Table', 'Heat Map', 'Pie', 'Donut', 'Lines', 'Dual Lines', 'Areas', '100% Stacked Areas', 'Bars and Line', 'Box Plot', 'Symbol Map', 'Filled Map', 'Treemap', 'Packed Bubbles', 'Sankey', 'Gantt'],
      cdrSources: ['CDR-Data', 'CDR-Voice', 'CDR-Speech', 'CDR-All'],
      legendPositions: ['', 'Top', 'Bottom', 'Left', 'Right'],
      labelPositions: ['', 'None', 'Top', 'Up', 'Middle', 'Down'],
      onChange: regenerate,
      onSourceChange: (next) => {
        renderChartPreviewSandbox(row, next);
        regenerate();
      },
    });
    chartPreviewSandbox.hidden = false;
  };
  const previewGeneratedChart = async (row, definition = {}, showOverlay = true) => {
    const endpoint = editor.dataset.chartImagePreviewUrl;
    if (!endpoint) return;
    const rowIndex = Array.from(table.querySelectorAll('tbody tr')).indexOf(row);
    if (rowIndex < 0) return;
    const catalogueContent = serialiseCatalogueContent();
    const rowDefinition = {...previewDefinitionFromRow(row), ...definition};
    const button = row.querySelector('[data-catalogue-chart-action="chart-preview"]');
    if (button) button.disabled = true;
    const requestId = ++chartPreviewRequest;
    chartPreviewController?.abort();
    chartPreviewController = new AbortController();
    if (showOverlay) showLoadingOverlay('Generating Chart Preview', 'Please wait while the chart preview is generated.');
    try {
      const response = await fetch(endpoint, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'}, signal: chartPreviewController.signal, body: JSON.stringify({catalogue_content: catalogueContent, row_index: rowIndex, definition: rowDefinition, nr_mode: previewNrMode()})});
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new Error(payload.detail || 'Unable to preview the generated chart.');
      }
      const image = await response.blob();
      if (requestId !== chartPreviewRequest) return;
      if (chartPreviewImageUrl) URL.revokeObjectURL(chartPreviewImageUrl);
      chartPreviewImageUrl = URL.createObjectURL(image);
      if (chartPreviewImageContent) chartPreviewImageContent.src = chartPreviewImageUrl;
      if (chartPreviewImage) chartPreviewImage.hidden = false;
      if (chartPreviewTableWrap) chartPreviewTableWrap.hidden = true;
      if (chartPreviewTitle) chartPreviewTitle.textContent = `Generated chart preview · ${rowDefinition.chart_title || rowValue(row, 'Slide Tittle') || 'Selected chart'}`;
      if (chartPreviewSummary) chartPreviewSummary.textContent = 'This is the chart image produced by the current unsaved template definition.';
      if (showOverlay) {
        chartPreviewDialog?.classList.remove('is-dataset-only');
        chartPreviewRow = resolvedRow;
        renderChartPreviewSandbox(chartPreviewRow, rowDefinition);
      }
      if (chartPreview) chartPreview.hidden = false;
    } catch (error) {
      if (error.name !== 'AbortError') showInfoDialog(error instanceof Error ? error.message : 'Unable to preview the generated chart.', {title: 'Generated Chart Preview', tone: 'error'});
    } finally {
      if (showOverlay) hideLoadingOverlay();
      if (button) button.disabled = false;
    }
  };
  chartPreviewUpdate?.addEventListener('click', async () => {
    if (!chartPreviewRow) return;
    const chartName = rowValue(chartPreviewRow, 'Chart Tittle') || rowValue(chartPreviewRow, 'Slide Tittle') || 'the displayed chart';
    const accepted = await showConfirmDialog(
      `Warning: the template row for '${chartName}' will be updated with the values configured in the Interactive Preview panel. Continue?`,
      {title: 'Update Template?', confirmLabel: 'Update Template', tone: 'warning'},
    );
    if (!accepted) return;
    const mapping = {dynamic_rows_field: 'Dynamic Rows Field', dynamic_columns_field: 'Dynamic Columns Field', chart_title: 'Chart Tittle', chart_type: 'Chart type', cdr_source: 'Source Dataset', kpi: 'KPI', filters: 'Filters', rows_split: 'Rows Split', columns_split: 'Columns Split', legend: 'Legend', legend_position: 'Legend Position', legend_format: 'Legend Format', label_position: 'Label Position', label_format: 'Label Format', axis_x_range: 'Axis X Range', axis_y_range: 'Axis Y Range', exclude_null_empty: 'Exclude Null/Empty', exclude_zero: 'Exclude Zero'};
    Object.entries(previewDefinition()).forEach(([key, value]) => {
      const cell = Array.from(chartPreviewRow.querySelectorAll('[data-catalogue-field]')).find((item) => item.dataset.catalogueField === mapping[key]);
      if (!cell) return;
      if (mapping[key] === 'Filters') renderFilterCell(cell, value);
      else cell.textContent = value;
      refreshCellEditedState(cell);
      if (cell.classList.contains('is-edited')) {
        if (mapping[key] === 'Filters') renderFilterCell(cell, value, cell.dataset.originalValue || '');
        else { cell.replaceChildren(); renderAddedText(cell, value, cell.dataset.originalValue || ''); }
      }
    });
    syncConditionalVisualCells(chartPreviewRow);
    showInfoDialog('The current preview values have been applied to this template row. Save the template to persist them.', {title: 'Template updated'});
  });
  chartPreviewData?.addEventListener('click', async () => {
    if (!chartPreviewRow) return;
    const endpoint = editor.dataset.chartPreviewUrl;
    const rowIndex = Array.from(table.querySelectorAll('tbody tr')).indexOf(chartPreviewRow);
    if (!endpoint || rowIndex < 0 || !chartPreviewDataPanel) return;
    chartPreviewData.disabled = true;
    showLoadingOverlay('Loading Filtered Dataset', 'Please wait while the filtered dataset is prepared.');
    try {
      const activeDefinition = chartPreviewSandbox && !chartPreviewSandbox.hidden ? previewDefinition() : {};
      const requestPage = async ({page = 0, column_filters = {}, filter_column = null} = {}) => {
        const response = await fetch(endpoint, {
          method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            catalogue_content: serialiseCatalogueContent(), row_index: rowIndex,
            definition: activeDefinition, page, page_size: chartPreviewDatasetPageSize,
            column_filters, filter_column, nr_mode: previewNrMode(),
          }),
        });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(payload.detail || 'Unable to load filtered dataset.');
        return payload;
      };
      const payload = await requestPage();
      const exportRequest = async ({column_filters = {}} = {}) => {
        const response = await fetch(endpoint, {
          method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            catalogue_content: serialiseCatalogueContent(), row_index: rowIndex,
            definition: activeDefinition, column_filters, download: true, nr_mode: previewNrMode(),
          }),
        });
        if (!response.ok) {
          const errorPayload = await response.json().catch(() => ({}));
          throw new Error(errorPayload.detail || 'Unable to export the filtered dataset.');
        }
        const url = URL.createObjectURL(await response.blob());
        const link = document.createElement('a');
        link.href = url; link.download = 'filtered-chart-dataset.csv';
        document.body.append(link); link.click(); link.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      };
      window.createUnifiedDatasetViewer({
        host: chartPreviewDataPanel, payload, requestPage,
        exportControl: chartPreviewDataExport, exportRequest,
      });
      if (chartPreviewSandbox) chartPreviewSandbox.hidden = true;
      if (chartPreview) chartPreview.hidden = false;
      if (chartPreviewDataOverlay) chartPreviewDataOverlay.hidden = false;
    } catch (error) {
      showInfoDialog(error instanceof Error ? error.message : 'Unable to load filtered dataset.', {title: 'Filtered dataset', tone: 'error'});
    } finally {
      hideLoadingOverlay();
      chartPreviewData.disabled = false;
    }
  });
  const closeChartPreviewData = (restoreFocus = false) => {
    if (!chartPreviewDataOverlay) return;
    chartPreviewDataOverlay.hidden = true;
    if (chartPreviewDialog?.classList.contains('is-dataset-only')) {
      chartPreviewDialog.classList.remove('is-dataset-only');
      if (chartPreview) chartPreview.hidden = true;
    } else if (chartPreviewSandbox) chartPreviewSandbox.hidden = false;
    if (restoreFocus) chartPreviewData?.focus();
  };
  chartPreviewDataOverlay?.addEventListener('click', (event) => {
    if (event.target === chartPreviewDataOverlay || event.target.closest('[data-catalogue-chart-preview-data-close]')) closeChartPreviewData(true);
  });
  window.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || !chartPreviewDataOverlay || chartPreviewDataOverlay.hidden) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    closeChartPreviewData(true);
  }, true);
  const catalogueBlocks = () => {
    const blocks = [];
    Array.from(table.querySelectorAll('tbody tr')).map(rowValues).forEach((values) => {
      if (!blocks.length || blocks.at(-1).slide !== values.Slide) blocks.push({slide: values.Slide, rows: []});
      blocks.at(-1).rows.push(values);
    });
    return blocks;
  };
  const markCopiedRow = (values) => ({
    ...values,
    __editedFields: [...catalogueHeaders],
    __originalValues: Object.fromEntries(catalogueHeaders.map((header) => [header, ''])),
  });
  const renumberBlocks = (blocks) => blocks.flatMap((block, index) => block.rows.map((values) => {
    const slide = String(index + 1);
    const edited = new Set(values.__editedFields || []);
    if (String(values.Slide || '') !== slide) edited.add('Slide');
    return {...values, Slide: slide, __editedFields: [...edited]};
  }));
  const showCatalogueExportDialog = (kind, templates, sourceBlocks) => new Promise((resolve) => {
    const overlay = document.createElement('div');
    overlay.className = 'confirm-overlay catalogue-copy-overlay';
    const panel = document.createElement('section');
    panel.className = 'confirm-panel catalogue-copy-dialog';
    panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-modal', 'true');
    const eyebrow = document.createElement('p'); eyebrow.className = 'eyebrow'; eyebrow.textContent = 'Copy template content';
    const title = document.createElement('h3'); title.textContent = `Copy ${kind === 'slide' ? 'slide' : kind === 'chart' ? 'chart' : 'auto-calculated field'} to template`;
    const form = document.createElement('div'); form.className = 'catalogue-copy-fields';
    const createField = (labelText) => {
      const field = document.createElement('label'); field.textContent = labelText;
      const select = document.createElement('select'); field.append(select); form.append(field);
      return {field, select};
    };
    const destination = createField('Destination template');
    templates.forEach((item) => destination.select.add(new Option(item.name, item.identifier)));
    const slidePosition = createField('Slide position');
    const destinationSlide = createField('Destination slide');
    const chartPosition = createField('Chart position');
    slidePosition.field.hidden = kind !== 'slide';
    destinationSlide.field.hidden = kind !== 'chart';
    chartPosition.field.hidden = kind !== 'chart';
    const actions = document.createElement('div'); actions.className = 'confirm-actions';
    const cancel = document.createElement('button'); cancel.type = 'button'; cancel.className = 'secondary-button'; cancel.textContent = 'Cancel';
    const accept = document.createElement('button'); accept.type = 'button'; accept.textContent = 'Copy';
    actions.append(cancel, accept); panel.append(eyebrow, title, form, actions); overlay.append(panel); document.body.append(overlay);
    const selectedTemplate = () => {
      const identifier = destination.select.value;
      return {identifier, sameTemplate: identifier === editor.dataset.templateIdentifier};
    };
    const selectedSlides = () => {
      const selected = selectedTemplate();
      if (selected.sameTemplate) return sourceBlocks.map((block, index) => ({title: block.rows[0]['Slide Tittle'] || `Slide ${index + 1}`, charts: block.rows.length}));
      return templates.find((item) => item.identifier === selected.identifier)?.slides || [];
    };
    const updateChartPositions = () => {
      const slides = selectedSlides();
      const selectedIndex = Number(destinationSlide.select.value || 0);
      const chartCount = Number(slides[selectedIndex]?.charts || 0);
      chartPosition.select.replaceChildren(...Array.from({length: chartCount + 1}, (_, index) => new Option(
        index < chartCount ? `Before chart ${index + 1}` : (chartCount ? `After chart ${chartCount}` : 'Chart 1'), String(index),
      )));
    };
    const updateDestinationFields = () => {
      const slides = selectedSlides();
      if (kind === 'dimension') {
        accept.disabled = false;
        return;
      }
      if (kind === 'slide') {
        slidePosition.select.replaceChildren(...Array.from({length: slides.length + 1}, (_, index) => new Option(
          index < slides.length ? `Before slide ${index + 1} · ${slides[index].title}` : (slides.length ? `After slide ${slides.length}` : 'Slide 1'), String(index),
        )));
        accept.disabled = false;
        return;
      }
      destinationSlide.select.replaceChildren(...slides.map((item, index) => new Option(`Slide ${index + 1} · ${item.title}`, String(index))));
      accept.disabled = slides.length === 0;
      updateChartPositions();
    };
    const finish = (value) => { overlay.remove(); resolve(value); };
    destination.select.addEventListener('change', updateDestinationFields);
    destinationSlide.select.addEventListener('change', updateChartPositions);
    cancel.addEventListener('click', () => finish(null));
    accept.addEventListener('click', () => {
      const selected = selectedTemplate();
      finish({
        targetIdentifier: selected.identifier,
        sameTemplate: selected.sameTemplate,
        slidePosition: Number(slidePosition.select.value || 0),
        targetSlideIndex: Number(destinationSlide.select.value || 0),
        chartPosition: Number(chartPosition.select.value || 0),
      });
    });
    overlay.addEventListener('click', (event) => { if (event.target === overlay) finish(null); });
    accept.disabled = templates.length === 0;
    if (templates.length) updateDestinationFields();
    destination.select.focus();
  });
  const exportCatalogueItem = async (kind, rowIndex) => {
    const sourceBlocks = catalogueBlocks();
    const sourceRow = Array.from(table.querySelectorAll('tbody tr'))[rowIndex];
    const sourceSlide = rowValue(sourceRow, 'Slide');
    const sourceBlockIndex = sourceBlocks.findIndex((block) => block.slide === sourceSlide);
    showLoadingOverlay('Loading PPT Templates', 'Please wait while the available destinations are loaded.');
    try {
      const response = await fetch(editor.dataset.templateOptionsUrl, {credentials: 'same-origin'});
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || 'Unable to load PPT Templates.');
      hideLoadingOverlay();
      const templates = Array.isArray(payload.templates) ? payload.templates : [];
      const selection = await showCatalogueExportDialog(kind, templates, sourceBlocks);
      if (!selection) return;
      if (kind === 'slide' && selection.sameTemplate) {
        const copied = {slide: '', rows: sourceBlocks[sourceBlockIndex].rows.map(markCopiedRow)};
        sourceBlocks.splice(selection.slidePosition, 0, copied);
        renderCatalogueRows(renumberBlocks(sourceBlocks));
        scheduleCatalogueValidation();
        return;
      }
      if (kind === 'chart' && selection.sameTemplate) {
        const flatRows = Array.from(table.querySelectorAll('tbody tr'));
        const copied = markCopiedRow(rowValues(flatRows[rowIndex]));
        const targetBlock = sourceBlocks[selection.targetSlideIndex];
        sharedSlideFields.forEach((field) => { copied[field] = targetBlock.rows[0][field]; });
        targetBlock.rows.splice(selection.chartPosition, 0, copied);
        renderCatalogueRows(renumberBlocks(sourceBlocks));
        scheduleCatalogueValidation();
        return;
      }
      showLoadingOverlay(`Copying ${kind}`, 'Please wait while the destination template is updated.');
      const requestPayload = {
        kind,
        catalogue_content: serialiseCatalogueContent(),
        source_row_index: rowIndex,
        target_identifier: selection.targetIdentifier,
        ...(kind === 'slide' ? {slide_position: selection.slidePosition} : {target_slide_index: selection.targetSlideIndex, chart_position: selection.chartPosition}),
      };
      const copyResponse = await fetch(editor.dataset.templateCopyUrl, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(requestPayload)});
      const result = await copyResponse.json().catch(() => ({}));
      if (!copyResponse.ok) throw new Error(result.detail || `Unable to copy the ${kind}.`);
      hideLoadingOverlay();
      showInfoDialog(`The ${kind} was copied to the selected Report Template.`, {title: 'Template content copied'});
    } catch (error) {
      hideLoadingOverlay();
      showInfoDialog(error instanceof Error ? error.message : 'Unable to copy template content.', {title: 'Copy template content', tone: 'error'});
    }
  };
  const clearActiveCellForRows = (rows) => {
    if (!activeCell || !rows.includes(activeCell.closest('tr'))) return;
    activeCell.classList.remove('is-selected'); activeCell = null;
    heading.textContent = 'Select a cell';
    copy.textContent = 'Select a table cell to see compatible layouts, chart types or processed CDR columns.';
    optionsLabel.hidden = true; apply.hidden = true;
    if (filterBuilder) filterBuilder.hidden = true;
  };
  table.addEventListener('click', async (event) => {
    const button = event.target.closest?.('[data-catalogue-chart-action], [data-catalogue-slide-action]');
    if (!button) return;
    event.preventDefault();
    const row = button.closest('tr');
    if (!row) return;
    const kind = button.dataset.catalogueSlideAction !== undefined ? 'slide' : 'chart';
    const action = kind === 'slide' ? button.dataset.catalogueSlideAction : button.dataset.catalogueChartAction;
    const flatRows = Array.from(table.querySelectorAll('tbody tr'));
    const rowIndex = flatRows.indexOf(row);
    if (action === 'preview') {
      chartPreviewRow = row;
      chartPreviewDialog?.classList.add('is-dataset-only');
      if (chartPreviewTitle) chartPreviewTitle.textContent = `Filtered dataset · ${rowValue(row, 'Chart Tittle') || rowValue(row, 'Slide Tittle') || 'Selected chart'}`;
      if (chartPreviewSummary) chartPreviewSummary.textContent = 'The complete chart-filtered dataset is available in paginated pages.';
      if (chartPreviewImage) chartPreviewImage.hidden = true;
      if (chartPreviewSandbox) chartPreviewSandbox.hidden = true;
      if (chartPreviewTableWrap) chartPreviewTableWrap.hidden = true;
      showLoadingOverlay('Loading Chart Data Preview', 'Please wait while the selected chart dataset is loaded.');
      chartPreviewData?.click(); return;
    }
    if (action === 'chart-preview') { await previewGeneratedChart(row); return; }
    if (action === 'export') { await exportCatalogueItem(kind, rowIndex); return; }
    const blocks = catalogueBlocks();
    const slide = rowValue(row, 'Slide');
    const blockIndex = blocks.findIndex((block) => block.slide === slide);
    const chartIndex = blocks[blockIndex].rows.findIndex((_item, index) => flatRows.filter((candidate) => rowValue(candidate, 'Slide') === slide)[index] === row);
    if (kind === 'chart') {
      const charts = blocks[blockIndex].rows;
      if (action === 'up' && chartIndex > 0) [charts[chartIndex - 1], charts[chartIndex]] = [charts[chartIndex], charts[chartIndex - 1]];
      else if (action === 'down' && chartIndex < charts.length - 1) [charts[chartIndex], charts[chartIndex + 1]] = [charts[chartIndex + 1], charts[chartIndex]];
      else if (action === 'insert') charts.splice(chartIndex + 1, 0, {...charts[chartIndex], ...Object.fromEntries(catalogueHeaders.filter((header) => !sharedSlideFields.includes(header)).map((header) => [header, ''])), __editedFields: [...catalogueHeaders.filter((header) => !sharedSlideFields.includes(header))]});
      else if (action === 'duplicate') charts.splice(chartIndex + 1, 0, markCopiedRow({...charts[chartIndex]}));
      else if (action === 'delete') { clearActiveCellForRows([row]); charts.splice(chartIndex, 1); if (!charts.length) blocks.splice(blockIndex, 1); }
    } else {
      if (action === 'up' && blockIndex > 0) [blocks[blockIndex - 1], blocks[blockIndex]] = [blocks[blockIndex], blocks[blockIndex - 1]];
      else if (action === 'down' && blockIndex < blocks.length - 1) [blocks[blockIndex], blocks[blockIndex + 1]] = [blocks[blockIndex + 1], blocks[blockIndex]];
      else if (action === 'insert') blocks.splice(blockIndex + 1, 0, {slide: '', rows: [markCopiedRow(Object.fromEntries(catalogueHeaders.map((header) => [header, ''])))]});
      else if (action === 'duplicate') blocks.splice(blockIndex + 1, 0, {slide: '', rows: blocks[blockIndex].rows.map((item) => markCopiedRow({...item}))});
      else if (action === 'delete') { clearActiveCellForRows(flatRows.filter((candidate) => rowValue(candidate, 'Slide') === slide)); blocks.splice(blockIndex, 1); }
    }
    if (!blocks.length) blocks.push({slide: '1', rows: [Object.fromEntries(catalogueHeaders.map((header) => [header, header === 'Slide' ? '1' : '']))]});
    renderCatalogueRows(renumberBlocks(blocks));
    scheduleCatalogueValidation();
  });
  normaliseCatalogueRows();
  const focusCatalogueRow = (rowIndex) => {
    if (!Number.isInteger(rowIndex) || rowIndex < 0) return;
    requestAnimationFrame(() => requestAnimationFrame(() => {
      const row = table.querySelector(`tbody tr[data-catalogue-row-index="${rowIndex}"]`);
      const viewport = table.closest('.table-wrap');
      if (!row || !viewport) return;
      row.classList.add('catalogue-editor-focus-row');
      viewport.scrollTop = Math.max(0, row.offsetTop - (viewport.clientHeight - row.offsetHeight) / 2);
      const chartTitle = row.querySelector('[data-catalogue-field="Chart Tittle"]');
      if (chartTitle) viewport.scrollLeft = Math.max(0, chartTitle.offsetLeft - viewport.clientWidth / 3);
      (chartTitle || row.querySelector('[data-catalogue-field="Slide Tittle"]'))?.focus({preventScroll: true});
    }));
  };
  focusCatalogueRow(requestedRowIndex);
  window.addEventListener('message', (event) => {
    if (event.origin !== window.location.origin || event.data?.type !== 'drivetest-analyzer:focus-template-row') return;
    focusCatalogueRow(Number(event.data.row));
  });
  reenumerate?.addEventListener('click', () => {
    const body = table.querySelector('tbody');
    if (!body) return;
    const rows = Array.from(body.querySelectorAll('tr')).map((row, position) => {
      const value = rowValue(row, 'Slide');
      const parsed = Number(value);
      return {
        row,
        position,
        slide: Number.isInteger(parsed) && parsed > 0 ? parsed : null,
      };
    });
    rows.sort((left, right) => {
      if (left.slide === null && right.slide === null) return left.position - right.position;
      if (left.slide === null) return 1;
      if (right.slide === null) return -1;
      return left.slide - right.slide || left.position - right.position;
    });
    const reenumeratedSlides = new Map();
    let nextSlide = 1;
    rows.forEach(({ row, slide }) => {
      body.append(row);
      if (slide === null) return;
      if (!reenumeratedSlides.has(slide)) {
        reenumeratedSlides.set(slide, nextSlide);
        nextSlide += 1;
      }
      const reenumerated = String(reenumeratedSlides.get(slide));
      row.dataset[sharedValueKey('Slide')] = reenumerated;
      const slideCell = row.querySelector('[data-catalogue-field="Slide"]');
      if (slideCell) { slideCell.textContent = reenumerated; refreshCellEditedState(slideCell); }
    });
    normaliseCatalogueRows();
    scheduleCatalogueValidation();
  });
  table.addEventListener('focusin', (event) => {
    const cell = selectedCellFromEvent(event);
    if (cell) selectCell(cell);
  });
  table.addEventListener('click', (event) => {
    const cell = selectedCellFromEvent(event);
    if (cell) selectCell(cell);
  });
  table.addEventListener('input', (event) => {
    const cell = event.target.closest?.('[data-catalogue-field]');
    refreshCellEditedState(cell);
    if (cell?.dataset.catalogueField === 'Chart type') syncConditionalVisualCells(cell.closest('tr'));
    if (cell?.dataset.catalogueField === 'Filters') refreshFilterValidationAlert();
    if (cell) scheduleCatalogueValidation();
  });
  // The list of a select of Cell Assistance (KPI operation) opens outside it, as the lists of every select do.
  const inAssistance = (node) => helper.contains(node)
    || Boolean(node?.closest?.('.native-select-menu') && helper.querySelector('select[aria-expanded="true"]'));
  document.addEventListener('pointerdown', (event) => {
    if (!selectedCellFromEvent(event) && !inAssistance(event.target)) hideCellAssistance();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || helper.hidden) return;
    event.preventDefault();
    hideCellAssistance();
    activeCell?.blur();
  });
  table.closest('.table-wrap')?.addEventListener('scroll', hideCellAssistance, {passive: true});
  helperClose?.addEventListener('click', hideCellAssistance);
  helperDone?.addEventListener('click', hideCellAssistance);
  helper.addEventListener('focusin', (event) => window.requestAnimationFrame(() => placeAssistanceMenu(event.target)));
  helper.addEventListener('click', (event) => window.requestAnimationFrame(() => placeAssistanceMenu(event.target)));
  table.addEventListener('focusout', (event) => {
    const editedCell = event.target.closest?.('[data-catalogue-field]');
    if (editedCell) {
      const value = rowValue(editedCell.closest('tr'), editedCell.dataset.catalogueField);
      if (editedCell.dataset.catalogueField === 'Filters') renderFilterCell(editedCell, value, editedCell.dataset.originalValue || '');
      else { editedCell.replaceChildren(); renderAddedText(editedCell, value, editedCell.dataset.originalValue || ''); }
      refreshCellEditedState(editedCell);
      scheduleCatalogueValidation(0);
    }
    window.requestAnimationFrame(() => {
      const focused = document.activeElement;
      const assistanceFocused = inAssistance(focused);
      if (editedCell?.dataset.catalogueField === 'Source Dataset' && !assistanceFocused) normaliseCatalogueRows();
      if (!focused?.closest?.('[data-catalogue-field]') && !assistanceFocused) hideCellAssistance();
    });
  });
  addFilter?.addEventListener('click', () => addFilterCondition());
  closeDialog?.addEventListener('click', () => window.parent.postMessage({type: 'drivetest-analyzer:close-template-editor'}, window.location.origin));
  document.addEventListener('keydown', (event) => {
    if (event.defaultPrevented || event.key !== 'Escape' || !helper.hidden) return;
    if (hasUnsavedCatalogueChanges()) { event.preventDefault(); return; }
    event.preventDefault();
    window.parent.postMessage({type: 'drivetest-analyzer:close-template-editor'}, window.location.origin);
  });
  const displayChartType = (value) => String(value || '').replace(/\b\w+/g, (word) => (
    word.toLocaleLowerCase() === 'cdf'
      ? 'CDF' : `${word.charAt(0).toLocaleUpperCase()}${word.slice(1).toLocaleLowerCase()}`
  ));
  // A value chosen in Cell Assistance (and the KPI operation) is written to the cell at once; the several values of
  // Rows Split, Columns Split and Legend follow what is ticked. Only Filters waits for Apply filter.
  const applyAssistanceValues = () => {
    if (!activeCell) return;
    const field = activeCell.dataset.catalogueField || '';
    if (field === 'Filters') return;
    const selected = Array.from(options.selectedOptions).map((option) => option.value);
    const multiple = fieldColumns.has(field);
    if (!multiple && (!selected.length || (!['Legend Position', 'Legend Format', 'Label Position', 'Label Format', 'Exclude Null/Empty', 'Exclude Zero', 'Dynamic Rows Field', 'Dynamic Columns Field'].includes(field) && !selected.some(Boolean)))) return;
    const current = activeCell.textContent.trim();
    if (field === 'KPI') {
      const operation = kpiAggregation?.value || '';
      activeCell.textContent = operation ? `${operation}(${selected[0]})` : selected[0];
    } else if (field === 'Dynamic Rows Field' || field === 'Dynamic Columns Field' || field === 'Layout' || field === 'Source Dataset' || field === 'Legend Position' || field === 'Legend Format' || field === 'Label Position' || field === 'Label Format' || field === 'Exclude Null/Empty' || field === 'Exclude Zero') {
      activeCell.textContent = selected[0];
    } else if (field === 'Chart type') {
      activeCell.textContent = displayChartType(selected[0]);
    } else if (field === 'Legend') {
      activeCell.textContent = selected.filter(Boolean).join(', ');
    } else {
      const currentOrder = current.split(/(?:\s*×\s*|\s+[xX]\s+)/).map((value) => value.trim()).filter(Boolean);
      const retained = currentOrder.filter((value) => selected.includes(value));
      const additions = selected.filter((value) => value && !currentOrder.includes(value));
      activeCell.textContent = [...retained, ...additions].join(' × ');
    }
    refreshCellEditedState(activeCell);
    if (field === 'Chart type') syncConditionalVisualCells(activeCell.closest('tr'));
    if (activeCell.classList.contains('is-edited')) {
      const value = rowValue(activeCell.closest('tr'), field);
      activeCell.replaceChildren(); renderAddedText(activeCell, value, activeCell.dataset.originalValue || '');
    }
    scheduleCatalogueValidation();
  };
  options.addEventListener('change', applyAssistanceValues);
  kpiAggregation?.addEventListener('change', applyAssistanceValues);
  apply.addEventListener('click', syncFilterCell);
  // Find & Replace searches every editable template cell. Replacements are
  // ordinary unsaved edits: they are highlighted and saved with the template.
  const findBar = editor.querySelector('[data-catalogue-find-bar]');
  const findToggle = editor.querySelector('[data-catalogue-find-toggle]');
  const findInput = editor.querySelector('[data-catalogue-find-input]');
  const replaceInput = editor.querySelector('[data-catalogue-replace-input]');
  const findCase = editor.querySelector('[data-catalogue-find-case]');
  const findCount = editor.querySelector('[data-catalogue-find-count]');
  let findMatches = [];
  let findIndex = -1;
  const findPattern = () => {
    const text = findInput?.value || '';
    if (!text) return null;
    return new RegExp(text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), findCase?.checked ? 'g' : 'gi');
  };
  const searchableCells = () => Array.from(table.querySelectorAll('td[data-catalogue-field]'))
    .filter((cell) => cell.isContentEditable && cell.getAttribute('aria-disabled') !== 'true');
  const cellText = (cell) => rowValue(cell.closest('tr'), cell.dataset.catalogueField || '');
  const paintFindMatches = () => {
    table.querySelectorAll('.is-find-match, .is-find-current').forEach((cell) => cell.classList.remove('is-find-match', 'is-find-current'));
    findMatches.forEach((cell, index) => cell.classList.add(index === findIndex ? 'is-find-current' : 'is-find-match'));
    if (findCount) {
      findCount.textContent = !findInput?.value ? 'Type text to find'
        : findMatches.length ? `${findIndex + 1} of ${findMatches.length} cells` : 'No matches';
    }
  };
  const refreshFindMatches = ({keepCell = null} = {}) => {
    const pattern = findPattern();
    findMatches = pattern ? searchableCells().filter((cell) => { pattern.lastIndex = 0; return pattern.test(cellText(cell)); }) : [];
    const kept = keepCell ? findMatches.indexOf(keepCell) : -1;
    findIndex = findMatches.length ? (kept >= 0 ? kept : Math.min(Math.max(findIndex, 0), findMatches.length - 1)) : -1;
    paintFindMatches();
  };
  const revealFindMatch = () => {
    const cell = findMatches[findIndex];
    if (!cell) return;
    cell.scrollIntoView({block: 'center', inline: 'center'});
    paintFindMatches();
  };
  const moveFindMatch = (step) => {
    if (!findMatches.length) refreshFindMatches();
    if (!findMatches.length) return;
    findIndex = (findIndex + step + findMatches.length) % findMatches.length;
    revealFindMatch();
  };
  const setEditorCellValue = (cell, value) => {
    const field = cell.dataset.catalogueField || '';
    const original = cell.dataset.originalValue || '';
    if (field === 'Filters') renderFilterCell(cell, value, original);
    else { cell.replaceChildren(); renderAddedText(cell, value, original); }
    refreshCellEditedState(cell);
    if (field === 'Chart type') syncConditionalVisualCells(cell.closest('tr'));
  };
  const replaceInCell = (cell) => {
    const pattern = findPattern();
    if (!pattern || !cell) return false;
    const current = cellText(cell);
    const replacement = replaceInput?.value || '';
    const next = current.replace(pattern, () => replacement);
    if (next === current) return false;
    setEditorCellValue(cell, next);
    return true;
  };
  const finishReplacement = (changed) => {
    if (!changed) return;
    refreshFilterValidationAlert();
    scheduleCatalogueValidation();
  };
  const openFindBar = () => {
    if (!findBar) return;
    findBar.hidden = false;
    findToggle?.setAttribute('aria-expanded', 'true');
    const selection = window.getSelection()?.toString().trim();
    if (selection && !selection.includes('\n') && findInput) findInput.value = selection;
    findInput?.focus();
    findInput?.select();
    refreshFindMatches();
    revealFindMatch();
  };
  const closeFindBar = () => {
    if (!findBar) return;
    findBar.hidden = true;
    findToggle?.setAttribute('aria-expanded', 'false');
    findMatches = [];
    findIndex = -1;
    paintFindMatches();
  };
  findToggle?.addEventListener('click', () => (findBar?.hidden ? openFindBar() : closeFindBar()));
  editor.querySelector('[data-catalogue-find-close]')?.addEventListener('click', closeFindBar);
  editor.querySelector('[data-catalogue-find-next]')?.addEventListener('click', () => moveFindMatch(1));
  editor.querySelector('[data-catalogue-find-previous]')?.addEventListener('click', () => moveFindMatch(-1));
  [findInput, findCase].forEach((control) => control?.addEventListener('input', () => {
    findIndex = 0;
    refreshFindMatches();
    revealFindMatch();
  }));
  findInput?.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') { event.preventDefault(); moveFindMatch(event.shiftKey ? -1 : 1); }
    if (event.key === 'Escape') { event.preventDefault(); closeFindBar(); }
  });
  replaceInput?.addEventListener('keydown', (event) => {
    // The bar lives inside the save form; Enter replaces instead of saving.
    if (event.key === 'Enter') { event.preventDefault(); editor.querySelector('[data-catalogue-replace]')?.click(); }
    if (event.key === 'Escape') { event.preventDefault(); closeFindBar(); }
  });
  editor.querySelector('[data-catalogue-replace]')?.addEventListener('click', () => {
    if (!findMatches.length) refreshFindMatches();
    const cell = findMatches[findIndex];
    const changed = replaceInCell(cell);
    finishReplacement(changed);
    refreshFindMatches();
    revealFindMatch();
  });
  editor.querySelector('[data-catalogue-replace-all]')?.addEventListener('click', async () => {
    refreshFindMatches();
    if (!findMatches.length) return;
    const cells = [...findMatches];
    const accepted = await showConfirmDialog(
      `Replace “${findInput.value}” with “${replaceInput?.value || ''}” in ${cells.length} cell${cells.length === 1 ? '' : 's'} of this template?`,
      {title: 'Replace All', confirmLabel: 'Replace All', tone: 'warning'},
    );
    if (!accepted) return;
    const changed = cells.map((cell) => replaceInCell(cell)).filter(Boolean).length;
    finishReplacement(changed > 0);
    refreshFindMatches();
    if (findCount) findCount.textContent = `Replaced in ${changed} cell${changed === 1 ? '' : 's'}`;
  });
  table.addEventListener('input', () => { if (findBar && !findBar.hidden) refreshFindMatches({keepCell: findMatches[findIndex]}); });
  editor.addEventListener('keydown', (event) => {
    if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'f') {
      event.preventDefault();
      openFindBar();
    }
  });

  const saveCatalogueTemplate = async () => {
    contentField.value = serialiseCatalogueContent();
    const saveButton = saveForm.querySelector('button[type="submit"]');
    hideCellAssistance();
    if (saveButton) saveButton.disabled = true;
    try {
      window.clearTimeout(validationTimer);
      const revision = ++validationRevision;
      if (refreshFilterValidationAlert() || !await validateCatalogueContent(contentField.value, revision, true)) return false;
      showLoadingOverlay('Saving Report Template', 'Please wait while the Report Template is being saved.');
      const response = await fetch(saveForm.action, {
        method: 'POST',
        body: new FormData(saveForm),
        credentials: 'same-origin',
        headers: {Accept: 'application/json'},
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || 'Unable to save the Report Template.');
      savedCatalogueContent = contentField.value;
      // The persisted CSV is now the comparison baseline. Remove both the
      // edited-cell tint and any inline added-text marks; subsequent edits are
      // compared with these newly saved values.
      acceptCurrentCatalogueAsBaseline();
      if (window.parent !== window) window.parent.postMessage({type: 'drivetest-analyzer:template-saved'}, window.location.origin);
      hideLoadingOverlay();
      showInfoDialog(`Report Template '${payload.template || 'selected template'}' has been saved.`, {
        title: 'Report Template saved',
      });
      return true;
    } catch (error) {
      hideLoadingOverlay();
      showInfoDialog(error instanceof Error ? error.message : 'Unable to save the Report Template.', {
        title: 'Report Template save failed',
        tone: 'error',
      });
      return false;
    } finally {
      hideLoadingOverlay();
      if (saveButton) saveButton.disabled = false;
    }
  };
  // Expose the editor's current state to the template picker without storing
  // unsaved table data in the browser. The CSV rendered by the server remains
  // the single source of truth after a selection change.
  editor.hasUnsavedCatalogueChanges = hasUnsavedCatalogueChanges;
  // (Demo Mode asks to save them before signing the user out.)
  window.registerUnsavedChanges?.('chart-template', () => (hasUnsavedCatalogueChanges() ? 'Chart template' : null));
  editor.saveCatalogueTemplate = saveCatalogueTemplate;
  saveForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    await saveCatalogueTemplate();
  });
  savedCatalogueContent = serialiseCatalogueContent();
});

function bindCatalogueAutoRename(input) {
  let savedValue = input.value.trim();
  let pendingRename = null;
  const updateCatalogueIdentifier = (previousIdentifier, identifier) => {
    if (!previousIdentifier || !identifier || previousIdentifier === identifier) return;
    const row = input.closest('tr');
    if (!row) return;
    if (row.dataset.templateName !== undefined) row.dataset.templateName = identifier;
    const previousName = decodeURIComponent(previousIdentifier);
    const oldSegment = `/ppt-designer/templates/${encodeURIComponent(previousName)}/`;
    const newSegment = `/ppt-designer/templates/${encodeURIComponent(identifier)}/`;
    const rawOldSegment = `/ppt-designer/templates/${previousName}/`;
    row.querySelectorAll('form[action], a[href]').forEach((element) => {
      const attribute = element.tagName === 'A' ? 'href' : 'action';
      const value = element.getAttribute(attribute);
      if (value?.includes(rawOldSegment)) element.setAttribute(attribute, value.replace(rawOldSegment, newSegment));
      else if (value?.includes(oldSegment)) element.setAttribute(attribute, value.replace(oldSegment, newSegment));
    });
    row.querySelectorAll('[data-edit-template]').forEach((element) => element.setAttribute('data-edit-template', identifier));
    document.querySelectorAll('select[name="catalogue_selection"] option').forEach((option) => {
      if (option.value !== previousName) return;
      option.value = identifier;
      option.textContent = option.textContent.replace(previousName, identifier);
    });
    const parameters = new URLSearchParams(window.location.search);
    if (parameters.get('catalogue_id') === previousName) {
      parameters.set('catalogue_id', identifier);
      const query = parameters.toString();
      window.history.replaceState(null, '', `${window.location.pathname}${query ? `?${query}` : ''}${window.location.hash}`);
    }
  };
  const saveCatalogueName = async () => {
    if (pendingRename) return pendingRename;
    const name = input.value.trim();
    if (!name) {
      input.value = savedValue;
      showInfoDialog('Enter a template name.', {title: 'Template Rename Failed', tone: 'error'});
      return;
    }
    if (name === savedValue || !input.form) return;
    const formData = new FormData(input.form);
    input.disabled = true;
    pendingRename = (async () => {
      try {
        const response = await fetch(input.form.action, {
          method: 'POST',
          body: formData,
          credentials: 'same-origin',
          keepalive: true,
          headers: {Accept: 'application/json'},
        });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(payload.error || 'The template name could not be saved.');
        savedValue = String(payload.name || name).trim();
        input.value = savedValue;
        input.setAttribute('aria-label', `Name for ${savedValue}`);
        const previousIdentifier = input.form.action.match(/\/(?:ppt-designer\/templates|workspace-config\/report-templates)\/([^/]+)\/rename$/)?.[1];
        updateCatalogueIdentifier(previousIdentifier, payload.identifier);
        document.dispatchEvent(new CustomEvent('catalogue:template-renamed', {detail: {name: savedValue}}));
      } catch (error) {
        input.value = savedValue;
        showInfoDialog(error instanceof Error ? error.message : 'The template name could not be saved.', {
          title: 'Template Rename Failed', tone: 'error',
        });
      } finally {
        input.disabled = false;
        pendingRename = null;
      }
    })();
    return pendingRename;
  };
  input.addEventListener('change', () => { void saveCatalogueName(); });
  input.form?.addEventListener('submit', (event) => {
    event.preventDefault();
    void saveCatalogueName();
  });
}
document.querySelectorAll('[data-catalogue-auto-rename]').forEach(bindCatalogueAutoRename);

// Rows ordered by the tab on the left of their names (PPT Templates, PPT Designs), as the Reporting Jobs: dragged (mouse,
// pen or touch) or moved with the up and down arrow keys. ``key`` is the data attribute naming each row, ``handle``
// selects its tab and ``save`` receives the names of the rows in their new order after each move; when it fails, the
// rows go back where they were.
window.bindRowOrdering = (body, {key, handle: handleSelector, save, title = 'Order Not Saved'}) => {
  if (body.dataset.rowOrderingBound) return;
  body.dataset.rowOrderingBound = '1';
  const ordered = () => Array.from(body.rows).filter((row) => row.dataset[key] !== undefined);
  const keys = () => ordered().map((row) => row.dataset[key]);
  // Only the rows shown (a phone shows one card a page).
  const shownRows = () => ordered().filter((row) => row.getClientRects().length);
  const commit = async (before) => {
    if (JSON.stringify(keys()) === JSON.stringify(before)) return;
    try {
      await save(keys());
    } catch (error) {
      before.forEach((value) => {
        const row = ordered().find((element) => element.dataset[key] === value);
        if (row) body.append(row);
      });
      showInfoDialog(error instanceof Error ? error.message : 'The new order could not be saved.', {title, tone: 'error'});
    }
  };
  // The dialog or the page scrolls while the pointer is near its top or bottom.
  const scrollerOf = (element) => {
    for (let parent = element.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
      const overflow = getComputedStyle(parent).overflowY;
      if ((overflow === 'auto' || overflow === 'scroll') && parent.scrollHeight > parent.clientHeight) return parent;
    }
    return document.scrollingElement;
  };
  body.addEventListener('pointerdown', (event) => {
    const handle = event.target.closest(handleSelector);
    const row = handle?.closest('tr');
    if (!row || row.dataset[key] === undefined || event.button !== 0) return;
    event.preventDefault();
    try { handle.setPointerCapture?.(event.pointerId); } catch {}
    handle.focus({preventScroll: true});
    const before = keys();
    row.classList.add('is-dragging');
    const scroller = scrollerOf(row);
    const move = (moveEvent) => {
      if (!row.isConnected) return;
      const frame = scroller === document.scrollingElement ? {top: 0, bottom: window.innerHeight} : scroller.getBoundingClientRect();
      if (moveEvent.clientY < frame.top + 50) scroller.scrollTop -= 14;
      else if (moveEvent.clientY > frame.bottom - 50) scroller.scrollTop += 14;
      const others = shownRows().filter((element) => element !== row);
      const next = others.find((element) => {
        const box = element.getBoundingClientRect();
        return moveEvent.clientY < box.top + box.height / 2;
      });
      if (next) {
        if (row.nextElementSibling !== next) next.before(row);
      } else if (others.length && others[others.length - 1].nextElementSibling !== row) others[others.length - 1].after(row);
    };
    const stop = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', stop);
      window.removeEventListener('pointercancel', stop);
      row.classList.remove('is-dragging');
      if (row.isConnected) void commit(before);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', stop);
    window.addEventListener('pointercancel', stop);
  });
  body.addEventListener('keydown', (event) => {
    const handle = event.target.closest(handleSelector);
    const row = handle?.closest('tr');
    if (!row || row.dataset[key] === undefined || !['ArrowUp', 'ArrowDown'].includes(event.key)) return;
    event.preventDefault();
    const shown = shownRows();
    const target = shown[shown.indexOf(row) + (event.key === 'ArrowUp' ? -1 : 1)];
    if (!target) return;
    const before = keys();
    if (event.key === 'ArrowUp') target.before(row); else target.after(row);
    row.scrollIntoView({block: 'nearest'});
    handle.focus();
    void commit(before);
  });
};

// PPT Templates ordered by the tab on the left of their names: each move saves the order of the workspace at once.
function bindCatalogueTemplateOrder(body) {
  window.bindRowOrdering(body, {
    key: 'templateName', handle: '[data-catalogue-drag-handle]', title: 'Template Order Not Saved',
    save: async (names) => {
      const response = await fetch(body.dataset.catalogueOrderUrl, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {'Content-Type': 'application/json', Accept: 'application/json'},
        body: JSON.stringify({names}),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : 'The order of the PPT Templates could not be saved.');
      document.dispatchEvent(new CustomEvent('catalogue:templates-ordered', {detail: {order: Array.isArray(payload.order) ? payload.order : names}}));
    },
  });
}
document.querySelectorAll('tbody[data-catalogue-order-url]').forEach(bindCatalogueTemplateOrder);

document.querySelectorAll('.catalogue-editor-picker-form').forEach((form) => {
  // The server-selected template is authoritative. Browsers can restore a
  // stale select value after navigation, making the picker claim that a
  // different template is open from the one rendered in the editor table.
  form.querySelectorAll('select[data-no-persist]').forEach((select) => {
    Array.from(select.options).forEach((option) => { option.selected = option.defaultSelected; });
  });
  const picker = form.querySelector('select[name="catalogue_selection"]');
  let selectedTemplate = picker?.value || '';
  picker?.addEventListener('change', async () => {
    const nextTemplate = picker.value;
    if (!nextTemplate || nextTemplate === selectedTemplate) return;
    const editor = document.querySelector('[data-catalogue-editor]');
    if (editor?.hasUnsavedCatalogueChanges?.()) {
      const saveChanges = await showConfirmDialog(
        'This template has unsaved changes. Save them before opening the selected template?',
        {title: 'Unsaved Report Template changes', confirmLabel: 'Save changes', cancelLabel: 'Discard changes'},
      );
      if (saveChanges) {
        const saved = await editor.saveCatalogueTemplate?.();
        if (!saved) {
          picker.value = selectedTemplate;
          return;
        }
      }
    }
    selectedTemplate = nextTemplate;
    preserveAdminScrollPosition();
    form.submit();
  });
  form.addEventListener('submit', () => preserveAdminScrollPosition());
});

document.querySelectorAll('form[action*="/ppt-designer/templates/"]').forEach((form) => {
  if (form.classList.contains('catalogue-rename-form')) return;
  form.addEventListener('submit', () => preserveAdminScrollPosition());
});

// A form of a list that draws itself again (PPT Templates of PPT Designer, marked data-submit-in-place) is sent by that
// list without leaving the page: true then, and the caller does not submit it.
function submitFormInPlace(form) {
  const host = form.closest('[data-submit-in-place]');
  if (typeof host?.submitInPlace !== 'function') return false;
  void host.submitInPlace(form);
  return true;
}

function bindCatalogueImportForm(form) {
  const name = form.querySelector('[data-catalogue-import-name]');
  const file = form.querySelector('[data-catalogue-import-file]');
  const convert = form.querySelector('[data-catalogue-convert]');
  const overwrite = form.querySelector('[data-catalogue-overwrite]');
  let templateLibrary = [];
  try { templateLibrary = JSON.parse(form.dataset.catalogueTemplateLibrary || '[]'); } catch (_error) { templateLibrary = []; }
  const currentHeaders = [
    'Slide', 'Slide Tittle', 'Slide Subtittle', 'Layout', 'Dynamic Rows Field', 'Dynamic Columns Field', 'Chart Tittle', 'Source Dataset',
    'KPI', 'Chart type', 'Filters', 'Rows Split', 'Columns Split', 'Legend', 'Legend Position', 'Legend Format', 'Label Position', 'Label Format', 'Axis X Range', 'Axis Y Range', 'Exclude Null/Empty', 'Exclude Zero',
  ];
  const normalizedHeader = (value) => String(value || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
  const hasCurrentSchema = async (selected) => {
    const headerLine = (await selected.slice(0, 65536).text())
      .replace(/^\uFEFF/, '')
      .split(/\r?\n/)
      .find((line) => line.trim());
    if (!headerLine) return false;
    const headers = headerLine.split(',').map((header) => normalizedHeader(header.replace(/^"|"$/g, '')));
    return headers.length === currentHeaders.length
      && new Set(headers).size === headers.length
      && currentHeaders.every((header) => headers.includes(normalizedHeader(header)));
  };
  file?.addEventListener('change', () => {
    const selected = file.files?.[0];
    if (!selected || !name || name.value.trim()) return;
    name.value = selected.name.replace(/\.csv$/i, '').replace(/_+/g, ' ').trim();
  });
  form.addEventListener('submit', async (event) => {
    if (form.dataset.catalogueSubmitting === '1') return;
    event.preventDefault();
    const selected = file?.files?.[0];
    if (!selected) {
      if (submitFormInPlace(form)) return;
      preserveAdminScrollPosition();
      form.dataset.catalogueSubmitting = '1';
      HTMLFormElement.prototype.submit.call(form);
      return;
    }
    let shouldConvert = false;
    try {
      shouldConvert = !(await hasCurrentSchema(selected));
    } catch (_) {
      // Let the server provide the detailed error if this file cannot be read.
    }
    if (shouldConvert) {
      const accepted = await showConfirmDialog(
        'This CSV uses an older or different column layout. Compatible fields will be migrated to the current PPT Templates format; new presentation fields will be left blank where they do not exist.',
        {title: 'Convert PPT Templates?', confirmLabel: 'Convert and Import'},
      );
      if (!accepted) return;
    }
    const requestedName = (name?.value?.trim() || selected.name.replace(/\.csv$/i, '').replace(/_+/g, ' ').trim());
    const existing = (Array.isArray(templateLibrary) ? templateLibrary : []).find((templateName) => (
      String(templateName || '').trim().toLocaleLowerCase() === requestedName.toLocaleLowerCase()
    ));
    if (existing) {
      const accepted = await showConfirmDialog(
        `A template named '${existing}' already exists. Do you want to overwrite it?`,
        {title: 'Overwrite Report Template?', confirmLabel: 'Overwrite template'},
      );
      if (!accepted) return;
    }
    if (convert) convert.value = shouldConvert ? '1' : '0';
    if (overwrite) overwrite.value = existing ? '1' : '0';
    showLoadingOverlay('Importing PPT Templates', 'Validating and storing the selected template in the workspace.');
    if (submitFormInPlace(form)) return;
    form.dataset.catalogueSubmitting = '1';
    preserveAdminScrollPosition();
    HTMLFormElement.prototype.submit.call(form);
  });
}
document.querySelectorAll('[data-catalogue-import-form]').forEach(bindCatalogueImportForm);
// The controls of a list of templates drawn again (PPT Templates of PPT Designer): order, rename, import and confirmed
// deletes.
window.bindCatalogueTemplateControls = (root) => {
  root.querySelectorAll('tbody[data-catalogue-order-url]').forEach(bindCatalogueTemplateOrder);
  root.querySelectorAll('[data-catalogue-auto-rename]').forEach(bindCatalogueAutoRename);
  root.querySelectorAll('[data-catalogue-import-form]').forEach(bindCatalogueImportForm);
  root.querySelectorAll('form[data-confirm]').forEach(bindConfirmForm);
};

function datasetPreviewUrl(url, embedded = false) {
  const target = new URL(url, window.location.origin);
  if (embedded) target.searchParams.set('embedded', '1');
  else target.searchParams.delete('embedded');
  return target.toString();
}

function datasetPreviewLoadingDetails(trigger) {
  if (!trigger?.matches?.('[data-combined-dataset-preview]')) {
    return {title: 'Loading Dataset', copy: 'Please wait while the Dataset preview is loaded.'};
  }
  const labels = {data: 'Data', voice: 'Voice', speech: 'Speech'};
  const kind = labels[String(trigger.dataset.datasetKind || '').toLowerCase()] || 'selected';
  return {
    title: 'Loading Dataset',
    copy: `Checking and, when required, migrating all individual CDR-${kind} tables before loading their combined preview. This can take several minutes.`,
  };
}

function openDatasetPreviewInNewTab(url, trigger) {
  const previewWindow = window.open('', '_blank');
  if (!previewWindow) {
    showInfoDialog('The browser blocked the new Dataset preview tab. Allow pop-ups for this site and try again.', {
      title: 'Unable to open Dataset preview', tone: 'error',
    });
    return;
  }
  const loading = datasetPreviewLoadingDetails(trigger);
  previewWindow.opener = null;
  previewWindow.document.write(`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Loading Dataset</title><style>html,body{height:100%;margin:0}body{display:grid;place-items:center;background:#eef4f6;color:#17384b;font-family:Segoe UI,sans-serif}.panel{width:min(84vw,460px);box-sizing:border-box;padding:28px;border-radius:24px;background:#fff;box-shadow:0 30px 70px rgba(15,40,55,.22)}.spinner{width:42px;height:42px;border:4px solid rgba(11,122,117,.18);border-top-color:#0b7a75;border-radius:50%;animation:spin .95s linear infinite}h1{margin:16px 0 8px;font-size:24px}p{margin:0;color:#607681}.bar{height:10px;margin-top:18px;overflow:hidden;border-radius:999px;background:#e5edf0}.bar:after{content:"";display:block;width:45%;height:100%;border-radius:inherit;background:linear-gradient(90deg,#0b7a75,#53d7c8);animation:slide 1.4s ease-in-out infinite}@keyframes spin{to{transform:rotate(360deg)}}@keyframes slide{0%{transform:translateX(-120%)}50%{transform:translateX(125%)}100%{transform:translateX(250%)}}</style></head><body><main class="panel" role="status" aria-live="assertive"><div class="spinner" aria-hidden="true"></div><h1>${loading.title}</h1><p>${loading.copy}</p><div class="bar" aria-hidden="true"></div></main></body></html>`);
  previewWindow.document.close();
  previewWindow.location.replace(datasetPreviewUrl(url));
}

function openDatasetPreviewInDialog(url, trigger) {
  if (!datasetPreviewOverlay || !datasetPreviewFrame || !datasetPreviewLoading) return;
  const loading = datasetPreviewLoadingDetails(trigger);
  const title = document.getElementById('dataset-preview-loading-title');
  const copy = document.getElementById('dataset-preview-loading-copy');
  if (title instanceof HTMLElement) title.textContent = loading.title;
  if (copy instanceof HTMLElement) copy.textContent = loading.copy;
  datasetPreviewReturnFocus = trigger || document.activeElement;
  datasetPreviewLoading.hidden = false;
  datasetPreviewOverlay.hidden = false;
  document.body.classList.add('loading-active');
  datasetPreviewFrame.src = datasetPreviewUrl(url, true);
  datasetPreviewDialog?.focus();
}

async function chooseDatasetPreviewDestination(url, trigger) {
  const destination = await showConfirmDialog(
    'Choose where you want to open this Dataset preview.',
    {
      title: 'Open Dataset Preview', confirmLabel: 'New tab',
      secondaryLabel: 'Current tab', cancelLabel: 'Cancel', wideActions: true,
    },
  );
  if (destination === 'confirm') openDatasetPreviewInNewTab(url, trigger);
  if (destination === 'secondary') openDatasetPreviewInDialog(url, trigger);
}

document.addEventListener('click', (event) => {
  const previewLink = event.target.closest('[data-preview-open-link]');
  if (previewLink) {
    event.preventDefault();
    if (previewLink.matches('[data-combined-dataset-preview]')) {
      const openPreview = async () => {
        try {
          const response = await fetch(previewLink.dataset.integrityUrl || '', {credentials: 'same-origin', cache: 'no-store'});
          const integrity = await response.json().catch(() => ({}));
          if (!response.ok) throw new Error(integrity.detail || 'Unable to verify the combined dataset.');
          let url = previewLink.href;
          if (integrity.has_missing_rows) {
            const accepted = await showConfirmDialog(
              `This combined dataset contains ${integrity.row_count} of ${integrity.expected_row_count} rows from its individual CDR datasets. You can recreate it from Workspace > Datasets. Do you want to continue with the incomplete dataset?`,
              {title: 'Combined dataset has missing rows', confirmLabel: 'Open anyway', tone: 'warning'},
            );
            if (!accepted) return;
            const target = new URL(url, window.location.origin);
            target.searchParams.set('allow_incomplete', '1');
            url = target.toString();
          }
          await chooseDatasetPreviewDestination(url, previewLink);
        } catch (error) {
          showInfoDialog(error instanceof Error ? error.message : 'Unable to verify the combined dataset.', {
            title: 'Combined dataset unavailable', tone: 'error',
          });
        }
      };
      void openPreview();
      return;
    }
    void chooseDatasetPreviewDestination(previewLink.href, previewLink);
    return;
  }
  const openLink = event.target.closest('[data-datasets-analysis-open-link]');
  if (!openLink) return;
  if (openLink.target === '_blank') return;
  const datasetId = openLink.dataset.datasetId;
  if (!datasetId) return;
  event.preventDefault();
  navigateToPersistedDatasetAnalysis(
    datasetId,
    openLink.dataset.inputKind,
    openLink.dataset.loadingLabel || 'Opening CDR analysis',
  );
});

document.querySelectorAll('.collapsible-panel').forEach((panel) => {
  const chip = panel.querySelector('.collapse-chip');
  const updateChip = () => {
    if (!chip) return;
    chip.textContent = panel.open ? 'Collapse' : 'Expand';
  };
  updateChip();
  panel.addEventListener('toggle', updateChip);
});

// The i beside the title of a panel unfolds (or folds) what the panel does, without folding the panel; a folded panel opens.
document.querySelectorAll('[data-panel-info]').forEach((button) => {
  button.addEventListener('click', (event) => {
    event.preventDefault();
    event.stopPropagation();
    const about = document.getElementById(button.dataset.panelInfo);
    if (!about) return;
    const panel = button.closest('details');
    const wasFolded = Boolean(panel && !panel.open);
    if (wasFolded) panel.open = true;
    about.hidden = !wasFolded && !about.hidden;
    button.setAttribute('aria-expanded', String(!about.hidden));
  });
});

(() => {
  const workspaceSwitchers = document.querySelectorAll('.topnav-workspace-switcher');
  if (!workspaceSwitchers.length) return;
  document.addEventListener('click', (event) => {
    workspaceSwitchers.forEach((switcher) => {
      if (switcher.open && !switcher.contains(event.target)) switcher.open = false;
    });
  });
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    workspaceSwitchers.forEach((switcher) => { switcher.open = false; });
  });
})();

(() => {
  if (!document.body.dataset.authenticatedUser) return;
  const activeSize = document.querySelector('[data-header-active-workspace-size]');
  const headerOptions = Array.from(document.querySelectorAll('[data-header-workspace-option]'));
  const workspaceSelectOptions = Array.from(document.querySelectorAll('[data-workspace-select] option[data-workspace-name]'));
  const workspaceTableSizes = Array.from(document.querySelectorAll('[data-workspace-size][data-workspace-id]'));
  if (!activeSize && !headerOptions.length && !workspaceTableSizes.length) return;
  let pollingStopped = false;
  let pollingInterval = null;
  const stopExpiredSessionPolling = () => {
    if (pollingStopped) return;
    pollingStopped = true;
    if (pollingInterval !== null) window.clearInterval(pollingInterval);
  };
  const refreshWorkspaceSizes = async () => {
    if (pollingStopped || document.hidden) return;
    try {
      const response = await fetch('/api/workspaces/sizes', {credentials: 'same-origin', cache: 'no-store', priority: 'low'});
      if (response.status === 401) {
        stopExpiredSessionPolling();
        return;
      }
      if (!response.ok) return;
      const payload = await response.json();
      if (payload.authenticated === false) {
        stopExpiredSessionPolling();
        return;
      }
      const sizes = payload.sizes || {};
      if (activeSize) {
        const size = payload.active_workspace_id ? sizes[payload.active_workspace_id] : '';
        activeSize.textContent = size ? ` (${size})` : '';
      }
      headerOptions.forEach((option) => {
        const size = sizes[option.value];
        const target = option.querySelector('[data-header-workspace-size]');
        if (target && size) target.textContent = size;
      });
      workspaceSelectOptions.forEach((option) => {
        const size = sizes[option.value];
        if (size) option.textContent = `${option.dataset.workspaceName} (${size})`;
      });
      workspaceTableSizes.forEach((target) => {
        const size = sizes[target.dataset.workspaceId];
        if (size) target.textContent = size;
      });
    } catch (_error) {
      // The next lightweight refresh will retry without interrupting the page.
    }
  };
  refreshWorkspaceSizes();
  // (Every 30 s: sizes change seldom, and every open page of every user asked the server 12 times a minute.)
  pollingInterval = window.setInterval(refreshWorkspaceSizes, 30000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshWorkspaceSizes(); });
})();

const loadingOverlay = document.getElementById('loading-overlay');
const loadingTitle = document.getElementById('loading-title');
const loadingCopy = document.getElementById('loading-copy');
const loadingProgressBar = document.querySelector('.loading-progress-bar');
const loadingCancel = document.getElementById('loading-cancel');
const loadingHide = document.getElementById('loading-hide');
const datasetPreviewOverlay = document.getElementById('dataset-preview-overlay');
const datasetPreviewDialog = datasetPreviewOverlay?.querySelector('.dataset-preview-dialog');
const datasetPreviewFrame = document.getElementById('dataset-preview-dialog-frame');
const datasetPreviewLoading = document.getElementById('dataset-preview-dialog-loading');
const datasetPreviewClose = document.getElementById('dataset-preview-dialog-close');
let datasetPreviewReturnFocus = null;
let datasetPreviewFrameWindow = null;
const confirmOverlay = document.getElementById('confirm-overlay');
const confirmTitle = document.getElementById('confirm-title');
const confirmCopy = document.getElementById('confirm-copy');
const confirmOption = document.getElementById('confirm-option');
const confirmOptionInput = document.getElementById('confirm-option-input');
const confirmOptionLabel = document.getElementById('confirm-option-label');
const confirmAccept = document.getElementById('confirm-accept');
const confirmCancel = document.getElementById('confirm-cancel');
const confirmSecondary = document.getElementById('confirm-secondary');
const confirmTertiary = document.getElementById('confirm-tertiary');
const catalogueInsertOverlay = document.getElementById('catalogue-insert-overlay');
const catalogueInsertTitle = document.getElementById('catalogue-insert-title');
const catalogueInsertCopy = document.getElementById('catalogue-insert-copy');
const catalogueInsertChart = document.getElementById('catalogue-insert-chart');
const catalogueInsertSlide = document.getElementById('catalogue-insert-slide');
const catalogueInsertCancel = document.getElementById('catalogue-insert-cancel');
const infoOverlay = document.getElementById('info-overlay');
const infoTitle = document.getElementById('info-title');
const infoCopy = document.getElementById('info-copy');
const infoContent = document.getElementById('info-content');
const infoClose = document.getElementById('info-close');
const infoEyebrow = document.getElementById('info-eyebrow');
const infoIcon = document.getElementById('info-icon');
const inputKindSelect = document.querySelector('[data-input-kind-select]');
const datasetSelect = document.querySelector('[data-dataset-select]');

function closeDatasetPreviewDialog() {
  if (!datasetPreviewOverlay || datasetPreviewOverlay.hidden) return;
  datasetPreviewOverlay.hidden = true;
  document.body.classList.remove('loading-active');
  if (datasetPreviewFrame) datasetPreviewFrame.src = 'about:blank';
  datasetPreviewLoading && (datasetPreviewLoading.hidden = false);
  datasetPreviewReturnFocus?.focus?.();
  datasetPreviewReturnFocus = null;
}

function handleEmbeddedDatasetPreviewKeydown(event) {
  if (event.key !== 'Escape' || !datasetPreviewOverlay || datasetPreviewOverlay.hidden) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  closeDatasetPreviewDialog();
}

datasetPreviewFrame?.addEventListener('load', () => {
  if (datasetPreviewOverlay && !datasetPreviewOverlay.hidden && datasetPreviewLoading) {
    datasetPreviewLoading.hidden = true;
  }
  try {
    datasetPreviewFrameWindow?.removeEventListener('keydown', handleEmbeddedDatasetPreviewKeydown, true);
    datasetPreviewFrameWindow = datasetPreviewFrame.contentWindow;
    datasetPreviewFrameWindow?.addEventListener('keydown', handleEmbeddedDatasetPreviewKeydown, true);
  } catch (_error) {
    // The embedded preview is same-origin; ignore a transient inaccessible document during navigation.
  }
});
datasetPreviewClose?.addEventListener('click', closeDatasetPreviewDialog);
datasetPreviewOverlay?.addEventListener('click', (event) => {
  if (event.target === datasetPreviewOverlay) closeDatasetPreviewDialog();
});
window.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && datasetPreviewOverlay && !datasetPreviewOverlay.hidden) {
    event.preventDefault();
    closeDatasetPreviewDialog();
  }
});
const logTypeFilter = document.querySelector('[data-log-type-filter]');
const persistencePathnames = new Set(['/datasets-analysis', '/admin', '/super-admin']);
const activeDatasetStateKey = 'drivetest-analyzer:active-dataset';
// Admin and Super Admin come back to where they were scrolled after a form reloads them, each page apart.
const adminScrollPages = new Set(['/admin', '/super-admin']);
const adminScrollRestoreKey = () => `drivetest-analyzer:${window.location.pathname}:scroll-restore`;
let hasPendingLocationRestore = false;

function preserveAdminScrollPosition() {
  if (!adminScrollPages.has(window.location.pathname)) return;
  try {
    window.sessionStorage.setItem(adminScrollRestoreKey(), String(window.scrollY));
  } catch (_error) {
    // A blocked storage area only affects the convenience restoration.
  }
}

function restoreAdminScrollPosition() {
  if (!adminScrollPages.has(window.location.pathname)) return;
  try {
    const value = window.sessionStorage.getItem(adminScrollRestoreKey());
    if (value === null) return;
    window.sessionStorage.removeItem(adminScrollRestoreKey());
    const top = Number(value);
    // A section chosen in a menu (#section-…) opens the page there instead.
    if (Number.isFinite(top) && top > 0 && !window.location.hash) {
      requestAnimationFrame(() => window.scrollTo({top, behavior: 'auto'}));
    }
  } catch (_error) {
    // A blocked storage area only affects the convenience restoration.
  }
}

restoreAdminScrollPosition();

function persistActiveDatasetState(params) {
  const datasetId = String(params.get('dataset_id') || '').trim();
  if (!datasetId) return;
  const inputKind = String(params.get('input_kind') || '').trim();
  try {
    window.localStorage.setItem(activeDatasetStateKey, JSON.stringify({
      dataset_id: datasetId,
      input_kind: inputKind,
    }));
  } catch (_error) {
    // Ignore storage failures.
  }
}

// The Adaptive Filters of each dataset are saved on the server, shared by every user of the workspace:
// opening a dataset without a selection restores its own, never the copy kept by one browser.
function buildDatasetAnalysisUrl(params) {
  const query = params.toString();
  return query ? `/datasets-analysis?${query}` : '/datasets-analysis';
}

function navigateToPersistedDatasetAnalysis(datasetId, inputKind, loadingLabel = 'Opening CDR analysis') {
  const params = new URLSearchParams();
  const normalizedDatasetId = String(datasetId || '').trim();
  const normalizedInputKind = String(inputKind || '').trim();
  if (!normalizedDatasetId) return false;
  params.set('dataset_id', normalizedDatasetId);
  if (normalizedInputKind) {
    params.set('input_kind', normalizedInputKind);
  }
  showLoadingOverlay(loadingLabel);
  replaceLocation(buildDatasetAnalysisUrl(params));
  return true;
}

function restoreActiveDatasetState() {
  try {
    const rawValue = window.localStorage.getItem(activeDatasetStateKey);
    if (!rawValue) return null;
    const parsed = JSON.parse(rawValue);
    if (!parsed || !parsed.dataset_id) return null;
    return {
      dataset_id: String(parsed.dataset_id),
      input_kind: String(parsed.input_kind || ''),
    };
  } catch (_error) {
    return null;
  }
}

function replaceLocation(url) {
  hasPendingLocationRestore = true;
  // The page opened again with its saved selection keeps the section chosen in a menu (#section-…).
  const target = new URL(url, window.location.href);
  if (!target.hash && window.location.hash && target.pathname === window.location.pathname) target.hash = window.location.hash;
  // A module opened again from the bar at the bottom of a phone (base.html) still returns to where it was left.
  if (window.pageReopened === true && target.pathname === window.location.pathname && !target.hash) {
    try {
      window.sessionStorage.setItem('drivetest-analyzer:reopen', JSON.stringify({path: target.pathname, at: Date.now()}));
    } catch (_error) {
      // Optional: the module opens at its top.
    }
  }
  window.location.replace(target.href);
}

function buildDatasetsAnalysisParamsFromForm(form) {
  const params = new URLSearchParams();
  const formData = new FormData(form);
  for (const [key, value] of formData.entries()) {
    if (value == null) continue;
    const normalized = String(value);
    if (!normalized.trim()) continue;
    params.append(key, normalized);
  }
  form.querySelectorAll('select[multiple][name]').forEach((select) => {
    const enabledOptions = Array.from(select.options).filter((option) => !option.disabled);
    const selectedCount = enabledOptions.filter((option) => option.selected).length;
    if (enabledOptions.length > 0 && selectedCount === 0) {
      params.append('__empty_filter', select.name);
    } else if (enabledOptions.length > 0 && selectedCount === enabledOptions.length) {
      // "All values" is saved as such, not as today's values, so values that appear later are selected too.
      params.delete(select.name);
      params.append('__all_filter', select.name);
    }
  });
  document.querySelectorAll(`[form="${form.id}"][name]`).forEach((control) => {
    if (form.contains(control)) return;
    const tagName = String(control.tagName || '').toLowerCase();
    if (tagName !== 'select' && tagName !== 'input' && tagName !== 'textarea') return;
    if (control.disabled) return;
    if (tagName === 'select' && control.multiple) {
      params.delete(control.name);
      const enabledOptions = Array.from(control.options).filter((option) => !option.disabled);
      const selectedOptions = enabledOptions.filter((option) => option.selected);
      if (enabledOptions.length > 0 && selectedOptions.length === enabledOptions.length) {
        params.append('__all_filter', control.name);
        return;
      }
      selectedOptions.forEach((option) => params.append(control.name, String(option.value)));
      if (enabledOptions.length > 0 && selectedOptions.length === 0) {
        params.append('__empty_filter', control.name);
      }
      return;
    }
    if ((tagName === 'input') && String(control.type || '').toLowerCase() === 'checkbox') {
      params.delete(control.name);
      if (control.checked) params.append(control.name, String(control.value || 'on'));
      return;
    }
    params.delete(control.name);
    const value = String(control.value || '').trim();
    if (value) {
      params.append(control.name, value);
    }
  });
  return params;
}

function syncDatasetsAnalysisHiddenControl(name, value) {
  const form = document.getElementById('datasets-analysis-filters-form');
  if (!form) return;
  const control = form.querySelector(`input[type="hidden"][name="${name}"]`);
  if (control) {
    control.value = String(value || 'all').trim() || 'all';
  }
}

function parseAggregationOverrides(rawValue) {
  const overrides = new Map();
  String(rawValue || '')
    .split(';')
    .map((entry) => entry.trim())
    .filter(Boolean)
    .forEach((entry) => {
      const separator = entry.indexOf('=');
      if (separator <= 0) return;
      const metric = entry.slice(0, separator).trim();
      const aggregation = entry.slice(separator + 1).trim();
      if (metric && aggregation) {
        overrides.set(metric, aggregation);
      }
    });
  return overrides;
}

function formatAggregationOverrides(overrides) {
  return Array.from(overrides.entries())
    .filter(([metric, aggregation]) => metric && aggregation)
    .map(([metric, aggregation]) => `${metric}=${aggregation}`)
    .join(';');
}

// Panels that show saved settings or records (users, Modules Profiles, Workspace
// Groups) always show what the server saved: a value kept in the browser would
// hide it and be saved back over it.
// Controls whose values are saved elsewhere. The CDR Analysis filters are saved on the server for each
// dataset: restoring them by name would carry one dataset's values into another.
const SAVED_SETTINGS_SCOPES = '.users-table, .access-cards, .principal-picker, .principal-picker-menu, .user-workspaces-menu, .interface-settings-form, #datasets-analysis-filters-form';

function canPersistControl(control) {
  if (!control || !persistencePathnames.has(window.location.pathname)) return false;
  if (control.hasAttribute('data-no-persist')) return false;
  if (control.closest?.(SAVED_SETTINGS_SCOPES)) return false;
  if (!control.name || control.disabled) return false;
  const tagName = String(control.tagName || '').toLowerCase();
  const type = String(control.type || '').toLowerCase();
  if (tagName === 'input' && ['hidden', 'file', 'submit', 'button', 'image', 'reset'].includes(type)) return false;
  return ['input', 'select', 'textarea'].includes(tagName);
}

function buildPersistenceKey(control) {
  const explicitForm = control.getAttribute('form');
  const ownerForm = control.form;
  const formKey = explicitForm || ownerForm?.id || ownerForm?.getAttribute('action') || 'standalone';
  return `drivetest-analyzer:${window.location.pathname}:${formKey}:${control.name}`;
}

function serializeControlValue(control) {
  if (control.tagName === 'SELECT' && control.multiple) {
    return JSON.stringify(Array.from(control.selectedOptions).map((option) => option.value));
  }
  if (String(control.type || '').toLowerCase() === 'checkbox') {
    return JSON.stringify(Boolean(control.checked));
  }
  if (String(control.type || '').toLowerCase() === 'radio') {
    return JSON.stringify(control.checked ? control.value : null);
  }
  return JSON.stringify(control.value);
}

function restoreControlValue(control, rawValue) {
  let parsedValue;
  try {
    parsedValue = JSON.parse(rawValue);
  } catch (_error) {
    return;
  }

  if (control.tagName === 'SELECT' && control.multiple) {
    const selectedValues = new Set(Array.isArray(parsedValue) ? parsedValue.map(String) : []);
    Array.from(control.options).forEach((option) => {
      option.selected = selectedValues.has(String(option.value));
    });
    return;
  }
  if (String(control.type || '').toLowerCase() === 'checkbox') {
    control.checked = Boolean(parsedValue);
    return;
  }
  if (String(control.type || '').toLowerCase() === 'radio') {
    control.checked = parsedValue !== null && String(control.value) === String(parsedValue);
    return;
  }
  control.value = parsedValue == null ? '' : String(parsedValue);
}

function queryAlreadyControlsValue(control) {
  if (window.location.pathname !== '/datasets-analysis') return false;
  const params = new URLSearchParams(window.location.search);
  if (
    control &&
    (control.name === 'aggregation' || control.name === 'cdf_grouping') &&
    String(params.get(control.name) || '').trim().toLowerCase() === 'all'
  ) {
    return false;
  }
  return params.has(control.name);
}

function getPersistedControlValue(control) {
  if (!canPersistControl(control)) return null;
  const rawValue = window.localStorage.getItem(buildPersistenceKey(control));
  if (rawValue == null) return null;
  try {
    const parsed = JSON.parse(rawValue);
    return parsed == null ? null : String(parsed);
  } catch (_error) {
    return null;
  }
}

function setupPersistentControls() {
  document.querySelectorAll('input[name], select[name], textarea[name]').forEach((control) => {
    if (!canPersistControl(control)) return;
    const key = buildPersistenceKey(control);
    const storedValue = window.localStorage.getItem(key);
    if (storedValue !== null && !queryAlreadyControlsValue(control)) {
      restoreControlValue(control, storedValue);
    }

    const persist = () => {
      try {
        window.localStorage.setItem(key, serializeControlValue(control));
      } catch (_error) {
        // Ignore storage quota / privacy mode failures.
      }
    };

    control.addEventListener('change', persist);
    control.addEventListener('input', persist);
  });
}

function setupPersistentPanelState(root = document) {
  root.querySelectorAll('details[data-panel-state-key]').forEach((panel) => {
    // A panel refreshed in place (such as a map table after a save) is set up again, once.
    if (panel.dataset.panelStateReady === '1') return;
    panel.dataset.panelStateReady = '1';
    const sessionScoped = panel.dataset.panelStateStorage === 'session';
    const sessionMarker = document.body.dataset.authenticatedSession || 'anonymous';
    const stateKey = `drivetest-analyzer:panel:${panel.dataset.panelStateKey}${sessionScoped ? `:${sessionMarker}` : ''}`;
    const storage = sessionScoped ? window.sessionStorage : window.localStorage;
    const storedValue = storage.getItem(stateKey);
    if (storedValue !== null) {
      panel.open = storedValue === 'open';
    }

    panel.addEventListener('toggle', () => {
      try {
        storage.setItem(stateKey, panel.open ? 'open' : 'closed');
      } catch (_error) {
        // Ignore storage failures.
      }
    });
  });
}

// The wheel over the list of a dropdown scrolls only the list: at its top or bottom, or when it has nothing to scroll
// (no values), the page or the dialog behind it does not move.
function keepWheelInList(list) {
  list.addEventListener('wheel', (event) => {
    if (event.ctrlKey || !event.deltaY) return;
    // A part of the list that scrolls on its own (a long help text) scrolls first.
    for (let node = event.target; node && node !== list; node = node.parentElement) {
      if (node.scrollHeight > node.clientHeight + 1 && ['auto', 'scroll'].includes(getComputedStyle(node).overflowY)) {
        const up = event.deltaY < 0;
        if ((up && node.scrollTop > 0) || (!up && node.scrollTop + node.clientHeight < node.scrollHeight - 1)) return;
      }
    }
    const up = event.deltaY < 0;
    const room = up ? list.scrollTop : list.scrollHeight - list.clientHeight - list.scrollTop;
    if (room <= 1) event.preventDefault();
    else if (Math.abs(event.deltaY) > room) {
      // The last stretch of the list, not beyond it.
      event.preventDefault();
      list.scrollTop += up ? -room : room;
    }
  }, {passive: false});
}

function setupSearchableSingleSelects() {
  document.querySelectorAll('select[data-searchable-select]:not([multiple])').forEach((select) => {
    if (select.dataset.searchableReady === '1') return;
    select.dataset.searchableReady = '1';
    if (select.dataset.multiselectVendorOnly === 'true') {
      const current = select.value;
      const options = new Map([...select.options].map(option => [option.value, option]));
      select.replaceChildren(...vendorOnlyFilterChoices('Vendor', [...options.keys()]).map(({value, label}) => {
        const option = options.get(value); option.textContent = value ? label : 'All vendors'; return option;
      }));
      select.value = current;
    }
    select.classList.add('searchable-select-native');

    const shell = document.createElement('div');
    shell.className = 'searchable-select-shell';
    const richSlides = select.hasAttribute('data-slide-labels');
    const trigger = richSlides ? document.createElement('button') : null;
    const renderLabel = (target, option) => {
      target.replaceChildren();
      if (!richSlides || !option?.dataset.slideTitle) {
        target.textContent = option?.textContent || option?.value || '';
        return;
      }
      const span = (text, className) => {
        const element = document.createElement('span');
        element.className = className;
        element.textContent = text;
        return element;
      };
      target.append(span(`${option.dataset.slideNumber} · `, 'ds-slide-picker-number'),
        span(option.dataset.slideTitle, 'ds-slide-picker-title'));
      if (option.dataset.slideSubtitle) {
        const separator = document.createElement('strong');
        separator.className = 'ds-slide-picker-separator';
        separator.textContent = ' ● ';
        target.append(separator, span(option.dataset.slideSubtitle, 'ds-slide-picker-subtitle'));
      }
    };
    if (trigger) {
      shell.classList.add('ds-slide-picker');
      trigger.type = 'button';
      trigger.className = 'ds-slide-picker-trigger';
      trigger.disabled = select.disabled;
      trigger.setAttribute('aria-expanded', 'false');
      trigger.setAttribute('aria-label', select.getAttribute('aria-label') || 'Slide');
    }
    const input = document.createElement('input');
    input.type = 'search';
    input.className = 'searchable-select-input';
    input.placeholder = 'Search values…';
    input.setAttribute('aria-label', select.getAttribute('aria-label') || 'Search values');
    input.disabled = select.disabled;
    const menu = document.createElement('div');
    menu.className = 'searchable-select-menu';
    menu.hidden = true;
    keepWheelInList(menu);
    const optionsContainer = richSlides ? document.createElement('div') : menu;
    if (richSlides) {
      optionsContainer.className = 'ds-slide-picker-options';
      menu.append(input, optionsContainer);
    }

    const syncInput = () => {
      const current = Array.from(select.options).find((option) => option.selected);
      input.value = richSlides ? '' : current?.textContent?.trim() || '';
      if (trigger) renderLabel(trigger, current);
    };
    const renderOptions = (query = '') => {
      const normalized = query.trim().toLocaleLowerCase();
      optionsContainer.replaceChildren();
      const visibleOptions = Array.from(select.options).filter((option) => (
        !option.disabled && (!normalized || (option.textContent || '').toLocaleLowerCase().includes(normalized))
      ));
      if (select.closest('[data-catalogue-editor]') && select.closest('.catalogue-editor-helper')?.dataset.catalogueAssistanceField !== 'Layout') {
        visibleOptions.sort((left, right) => Number(right.selected) - Number(left.selected)
          || String(left.textContent || '').localeCompare(String(right.textContent || '')));
      }
      visibleOptions.forEach((option) => {
        const item = document.createElement('button');
        item.type = 'button';
        item.className = 'searchable-select-option';
        if (select.closest('.catalogue-editor-helper')?.dataset.catalogueAssistanceField === 'Layout') {
          if (['Title Page', 'Title Only', 'Transition', 'Black logo end slide'].includes(option.value)) {
            item.classList.add('catalogue-layout-structural');
          } else if (option.value.includes('dynamic rows') || option.value.includes('dynamic columns')) {
            item.classList.add('catalogue-layout-dynamic');
          }
        }
        renderLabel(item, option);
        item.setAttribute('aria-selected', String(option.selected));
        item.addEventListener('click', () => {
          select.value = option.value;
          select.dispatchEvent(new Event('change', { bubbles: true }));
          select.dispatchEvent(new Event('input', { bubbles: true }));
          syncInput();
          menu.hidden = true;
          trigger?.setAttribute('aria-expanded', 'false');
        });
        optionsContainer.appendChild(item);
      });
      if (!optionsContainer.childElementCount) {
        const empty = document.createElement('p');
        empty.className = 'searchable-select-empty';
        empty.textContent = 'No matching values';
        optionsContainer.appendChild(empty);
      }
    };
    const filterSingleSelect = () => {
      renderOptions(input.value);
      menu.hidden = false;
      trigger?.setAttribute('aria-expanded', 'true');
    };
    input.addEventListener('focus', () => {
      // Replace the current selection when the user starts typing a search.
      input.select();
      renderOptions('');
      menu.hidden = false;
      trigger?.setAttribute('aria-expanded', 'true');
    });
    input.addEventListener('input', filterSingleSelect);
    input.addEventListener('keyup', filterSingleSelect);
    input.addEventListener('search', filterSingleSelect);
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') { menu.hidden = true; input.blur(); }
    });
    const closeOutside = (event) => {
      if (!shell.contains(event.target)) {
        menu.hidden = true;
        trigger?.setAttribute('aria-expanded', 'false');
      }
    };
    document.addEventListener('click', closeOutside);
    if (trigger) {
      trigger.addEventListener('click', () => {
        const opening = menu.hidden;
        menu.hidden = !opening;
        trigger.setAttribute('aria-expanded', String(opening));
        if (opening) { renderOptions(''); input.focus(); }
      });
      shell.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') {
          menu.hidden = true;
          trigger.setAttribute('aria-expanded', 'false');
          trigger.focus();
        } else if (event.key === 'ArrowDown' && event.target === input) {
          event.preventDefault();
          menu.querySelector('button')?.focus();
        }
      });
    }
    select.addEventListener('change', syncInput);
    const rebuildOnOptionUpdate = () => {
      select.removeEventListener('searchable-select:options-updated', rebuildOnOptionUpdate);
      select.removeEventListener('change', syncInput);
      document.removeEventListener('click', closeOutside);
      shell.remove();
      select.classList.remove('searchable-select-native');
      delete select.dataset.searchableReady;
      if (richSlides) setupSearchableSingleSelects();
    };
    select.addEventListener('searchable-select:options-updated', rebuildOnOptionUpdate);
    select.after(shell);
    if (trigger) shell.append(trigger, menu);
    else shell.append(input, menu);
    syncInput();
  });
}

function setupWorkspaceUserPickers() {
  document.querySelectorAll('[data-workspace-user-picker]').forEach((picker) => {
    if (picker.dataset.workspaceUserPickerReady === '1') return;
    picker.dataset.workspaceUserPickerReady = '1';
    const search = picker.querySelector('.workspace-user-picker-search');
    const toggle = picker.querySelector('.workspace-user-picker-toggle');
    const menu = picker.querySelector('.workspace-user-picker-menu');
    const options = Array.from(picker.querySelectorAll('.workspace-user-picker-menu label'));
    const checkboxes = options.map((option) => option.querySelector('input[type="checkbox"]')).filter((checkbox) => checkbox && !checkbox.disabled);
    // (In a table, or in a creation dialog, the menu floats over the page so no scrolling box cuts it.)
    const portalize = Boolean(picker.closest('.table-wrap, .create-dialog-panel, [data-create-dialog]')) && Boolean(menu);
    const menuHome = menu?.parentNode;
    const menuNextSibling = menu?.nextSibling;

    const positionPortalMenu = () => {
      if (!portalize || !menu || !picker.open) return;
      const bounds = picker.getBoundingClientRect();
      // Below the picker, or above it when the window has more room there (a picker at the bottom of a dialog).
      const below = window.innerHeight - bounds.bottom - 16;
      const upward = below < 224 && bounds.top - 16 > below;
      const availableHeight = Math.max(8 * 16, upward ? bounds.top - 16 : below);
      menu.classList.toggle('is-upward', upward);
      // As wide as its longest entry (a user's name with its tag on one line) and at least as the picker, within the window.
      Object.assign(menu.style, {
        top: upward ? 'auto' : `${bounds.bottom - 1}px`,
        bottom: upward ? `${window.innerHeight - bounds.top - 1}px` : 'auto',
        width: 'max-content',
        minWidth: `${Math.min(Math.max(bounds.width, 184), window.innerWidth - 16)}px`,
        maxWidth: `${window.innerWidth - 16}px`,
        maxHeight: `${Math.min(224, availableHeight)}px`,
      });
      menu.style.left = `${Math.max(8, Math.min(bounds.left, window.innerWidth - menu.offsetWidth - 8))}px`;
    };
    const restorePortalMenu = () => {
      if (!portalize || !menu || !menuHome || !menu.classList.contains('workspace-user-picker-menu-portal')) return;
      menuHome.insertBefore(menu, menuNextSibling);
      menu.classList.remove('workspace-user-picker-menu-portal', 'is-upward', 'is-workspace');
      menu.removeAttribute('style');
    };

    const filter = () => {
      const query = (search?.value || '').trim().toLocaleLowerCase();
      options.forEach((option) => {
        option.hidden = Boolean(query) && !option.textContent.toLocaleLowerCase().includes(query);
      });
    };
    search?.addEventListener('input', filter);
    search?.addEventListener('keyup', filter);
    search?.addEventListener('search', filter);
    toggle?.addEventListener('click', () => {
      // Select All / None acts on the users; Workspace Groups are chosen one by one.
      const users = checkboxes.filter((checkbox) => checkbox.name === 'usernames');
      const shouldSelectAll = users.some((checkbox) => !checkbox.checked);
      users.forEach((checkbox) => { checkbox.checked = shouldSelectAll; });
      filter();
    });
    picker.addEventListener('toggle', () => {
      const parentPanel = picker.closest('.collapsible-panel');
      if (parentPanel) {
        parentPanel.classList.toggle(
          'workspace-user-picker-open',
          Boolean(parentPanel.querySelector('.workspace-user-picker[open]')),
        );
      }
      if (picker.open && search) {
        if (portalize && menu) {
          menu.classList.add('workspace-user-picker-menu-portal');
          // (Blue as its picker in Workspace; red, the default, in Admin and Super Admin.)
          menu.classList.toggle('is-workspace', Boolean(picker.closest('.create-dialog-from-workspace, .workspace-switcher-panel')));
          document.body.append(menu);
          positionPortalMenu();
        }
        search.value = '';
        filter();
        window.setTimeout(() => search.focus(), 0);
      } else {
        restorePortalMenu();
      }
    });
    document.addEventListener('click', (event) => {
      const clickInPortalMenu = Boolean(menu?.classList.contains('workspace-user-picker-menu-portal') && menu.contains(event.target));
      if (picker.open && !picker.contains(event.target) && !clickInPortalMenu) {
        picker.open = false;
      }
    });
    window.addEventListener('resize', positionPortalMenu);
    document.addEventListener('scroll', positionPortalMenu, true);
  });
}

// Workspace content exported from the active workspace; its Full Workspace package already contains all of it.
const workspaceElementExportTargets = new Set([
  'designs', 'ppt-templates', 'main-cities', 'mappings-reference-data', 'scoring-configuration',
  'auto-calculated-fields', 'query-builder-queries', 'reporting-jobs', 'nq-call-tracking', 'nq-calls-configuration', 'app-events',
  'network-insights-favourites', 'bundle-report-template-favourites', 'scoring-favourite-scorings', 'scoring-report-templates',
  'scoring-export-panels', 'scoring-excluded-calls', 'assistant-glossary',
]);

// The Input and Output folders of a backup only make sense with the workspace database they belong to.
const BACKUP_FOLDER_COMPONENTS = new Set(['input', 'output']);

function normalizeBackupComponentSelection(select) {
  const workspaceDatabase = Array.from(select.options).find((option) => option.value === 'workspace_database');
  const enabled = Boolean(workspaceDatabase?.selected);
  Array.from(select.options).forEach((option) => {
    if (!BACKUP_FOLDER_COMPONENTS.has(option.value)) return;
    option.disabled = !enabled;
    if (!enabled) option.selected = false;
    option.dataset.disabledReason = 'Select Workspace Database to include the Input and Output folders.';
  });
}

function normalizeExportTargetSelection(select) {
  if (select.matches('[data-backup-components]')) {
    normalizeBackupComponentSelection(select);
    return;
  }
  if (!select.matches('[data-export-target-select]')) return;
  const options = Array.from(select.options);
  options.forEach((option) => {
    if (option.dataset.exportOriginallyDisabled === undefined) {
      option.dataset.exportOriginallyDisabled = String(option.disabled);
    }
    option.disabled = option.dataset.exportOriginallyDisabled === 'true';
  });
  const selected = options.filter((option) => option.selected && !option.disabled);
  const fullEnvironment = selected.find((option) => option.value === 'full-environment');
  if (fullEnvironment) {
    options.forEach((option) => {
      if (option !== fullEnvironment) {
        option.selected = false;
        option.disabled = true;
      }
    });
    return;
  }
  // Only the Full Workspace of the active workspace contains the content listed "from active workspace".
  const activeWorkspaceId = select.dataset.activeWorkspaceId || '';
  const hasFullWorkspace = selected.some((option) => (activeWorkspaceId
    ? option.value === `workspace:${activeWorkspaceId}` : option.value.startsWith('workspace:')));
  options.forEach((option) => {
    if (hasFullWorkspace && workspaceElementExportTargets.has(option.value)) {
      option.selected = false;
      option.disabled = true;
    }
  });
}

// Campaign selectors show the labels and order of the workspace Campaign Maps
// (campaign_labels.js); option values keep the original campaigns.
function isCampaignSelect(select, field) {
  return [field, select.id, select.name].some((name) => /(^|[\s_-])campaigns?$/i.test(String(name || '').trim()));
}

function labelCampaignOptions(select) {
  if (typeof globalThis.campaignLabel !== 'function') return;
  // Choices such as Latest campaign (data-campaign-preset) keep their label and stay first.
  const options = Array.from(select.options).filter((option) => option.value && option.parentElement === select
    && option.dataset.campaignPreset !== 'true');
  options.forEach((option) => { option.textContent = globalThis.campaignLabel(option.value) || option.textContent; });
  if (typeof globalThis.campaignCompare !== 'function' || options.length < 2) return;
  const sorted = [...options].sort((left, right) => globalThis.campaignCompare(left.value, right.value));
  if (sorted.some((option, index) => option !== options[index])) sorted.forEach((option) => select.appendChild(option));
}

// The CDRs a module uses, by type (PPT Designer, Network Insights, Reporting): Data, Voice and Speech side by
// side when there is room (one under the other when narrow), each CDR with its stage and campaigns. `cdrs` maps
// each type to its CDRs ({id, name, stage, campaigns} or file names); `loading` keeps the CDRs shown, dimmed.
// ``leftOut``: the CDRs of the campaigns the combined tables leave out ({name, stage, reason}), listed below with their reason;
// a row's ``note`` (a Daily CDR read only after the Weekly CDR before it, ticket #213) shows beside its campaigns.
function renderAutoCdrList(host, cdrs, {loading = false, leftOut = []} = {}) {
  if (!host) return;
  host.classList.add('auto-cdrs');
  host.setAttribute('aria-busy', loading ? 'true' : 'false');
  if (loading && host.querySelector(':scope > .auto-cdr-grid')) {
    host.classList.add('is-updating');
    return;
  }
  host.classList.remove('is-updating');
  const labels = {data: 'Data', voice: 'Voice', speech: 'Speech'};
  const grid = document.createElement('div');
  grid.className = 'auto-cdr-grid';
  for (const [kind, label] of Object.entries(labels)) {
    const rows = (Array.isArray(cdrs?.[kind]) ? cdrs[kind] : []).map((row) => (typeof row === 'object' && row ? row : {name: String(row)}));
    const group = document.createElement('section');
    group.className = 'auto-cdr-group';
    group.dataset.kind = kind;
    const head = document.createElement('div');
    head.className = 'auto-cdr-group-head';
    const badge = document.createElement('span');
    badge.className = 'auto-cdr-kind';
    badge.dataset.kind = kind;
    badge.textContent = label;
    const count = document.createElement('span');
    count.className = 'auto-cdr-count';
    count.textContent = cdrs && !loading ? `${rows.length} CDR${rows.length === 1 ? '' : 's'}` : '';
    head.append(badge, count);
    const list = document.createElement('div');
    list.className = 'auto-cdr-list';
    if (!rows.length) {
      const empty = document.createElement('span');
      empty.className = 'auto-cdr-empty';
      empty.textContent = cdrs && !loading ? `No ${label} CDR` : 'Loading…';
      list.append(empty);
    }
    for (const row of rows) {
      const stage = String(row.stage || 'final').toLowerCase();
      const item = document.createElement('div');
      item.className = 'auto-cdr';
      item.dataset.sourceId = String(row.id || '');
      item.dataset.cdrStage = stage;
      const name = document.createElement('strong');
      name.className = 'auto-cdr-name';
      name.textContent = String(row.name || (row.id ? `CDR ${row.id}` : ''));
      name.title = name.textContent;
      const meta = document.createElement('span');
      meta.className = 'auto-cdr-meta';
      const stageBadge = document.createElement('span');
      stageBadge.className = 'auto-cdr-stage';
      stageBadge.textContent = `${stage.charAt(0).toUpperCase()}${stage.slice(1)}`;
      meta.append(stageBadge);
      const campaigns = [...new Set((Array.isArray(row.campaigns) ? row.campaigns : []).map(String).filter(Boolean))];
      if (campaigns.length) {
        const campaign = document.createElement('span');
        campaign.className = 'auto-cdr-campaign';
        campaign.textContent = campaigns.join(', ');
        meta.append(campaign);
      }
      if (row.note) {
        const note = document.createElement('span');
        note.className = 'auto-cdr-note';
        note.textContent = String(row.note);
        meta.append(note);
      }
      item.append(name, meta);
      list.append(item);
    }
    group.append(head, list);
    grid.append(group);
  }
  const previous = host.querySelector(':scope > .auto-cdr-grid');
  if (previous) previous.replaceWith(grid); else host.append(grid);
  if (!loading) globalThis.groupAutomaticCdrs?.(host);
  host.querySelector(':scope > .auto-cdr-left-out')?.remove();
  const excluded = (Array.isArray(leftOut) ? leftOut : []).filter((row) => row && typeof row === 'object');
  if (excluded.length && cdrs && !loading) {
    const box = document.createElement('details');
    box.className = 'auto-cdr-left-out';
    const summary = document.createElement('summary');
    summary.textContent = `Not used: ${excluded.length} CDR${excluded.length === 1 ? '' : 's'} of these campaigns`;
    const list = document.createElement('ul');
    for (const row of excluded) {
      const entry = document.createElement('li');
      entry.className = 'auto-cdr';
      entry.dataset.cdrStage = String(row.stage || 'final').toLowerCase();
      const name = document.createElement('strong');
      name.className = 'auto-cdr-name';
      name.textContent = String(row.name || `CDR ${row.id || ''}`);
      name.title = name.textContent;
      const stageBadge = document.createElement('span');
      stageBadge.className = 'auto-cdr-stage';
      stageBadge.textContent = String(row.stage_label || row.stage || 'Final');
      const reason = document.createElement('span');
      reason.className = 'auto-cdr-reason';
      reason.textContent = String(row.reason || '');
      const meta = document.createElement('span');
      meta.className = 'auto-cdr-meta';
      meta.append(stageBadge, reason);
      entry.append(name, meta);
      list.append(entry);
    }
    box.append(summary, list);
    host.append(box);
  }
}
globalThis.renderAutoCdrList = renderAutoCdrList;

// The NR Mode · operator pairs out of scope of the workspace (the NR Modes of the Operator Maps): every module names those
// of the NR Modes its selection reads (NSA, SA or NSA+SA) in a pill, as their tests are left out of it.
function outOfScopePairs(nrModes) {
  let pairs = [];
  try {
    pairs = JSON.parse(document.getElementById('operator-out-of-scope')?.textContent || '[]');
  } catch (_error) {
    pairs = [];
  }
  const modes = new Set((Array.isArray(nrModes) ? nrModes : [nrModes]).flatMap((value) => {
    const text = String(value || '').toUpperCase().replace(/\s+/g, '');
    return ['NSA+SA', 'NSAVSSA', 'BOTH'].includes(text) ? ['NSA', 'SA'] : [text];
  }));
  return (Array.isArray(pairs) ? pairs : []).filter((pair) => modes.has(pair.nr_mode)).map((pair) => `${pair.nr_mode} · ${pair.operator}`);
}

function outOfScopePill(nrModes, className = '') {
  const pairs = outOfScopePairs(nrModes);
  if (!pairs.length) return null;
  const pill = document.createElement('span');
  pill.className = `out-of-scope-pill${className ? ` ${className}` : ''}`;
  pill.textContent = `Out of scope: ${pairs.join(', ')}`;
  pill.title = 'Left out of every analysis: these operators have no network in this NR Mode (the NR Modes of their labels in Workspace Config → Operator Maps)';
  return pill;
}
globalThis.outOfScopePill = outOfScopePill;

// Patterns among the values of a filter (such as the Operator filters), as value_patterns.py resolves
// them: * stands for any characters (VF*), and a value that starts with - or NOT leaves out what it names (-Lebara,
// NOT Leb*), whatever the case. accepts(...names) tells whether a value known by those names is taken.
const VALUE_EXCLUSION = /^\s*(?:-|not\s+)(?=\S)/i;
const valuePatternRegExp = (value) => new RegExp(`^${String(value).trim().split('*')
  .map((part) => part.replace(/[.+?^${}()|[\]\\]/g, '\\$&')).join('.*')}$`, 'i');
globalThis.valuePatterns = {
  isExclusion: (value) => VALUE_EXCLUSION.test(String(value ?? '')),
  isPattern: (value) => String(value ?? '').includes('*') || VALUE_EXCLUSION.test(String(value ?? '')),
  // The tag of a pattern in the lists: what it does.
  tag: (value) => (VALUE_EXCLUSION.test(String(value ?? '')) ? 'except' : 'pattern'),
  set(values) {
    const texts = [...(values || [])].map((value) => String(value ?? '').trim()).filter(Boolean);
    const included = texts.filter((text) => !VALUE_EXCLUSION.test(text)).map(valuePatternRegExp);
    const leftOut = texts.filter((text) => VALUE_EXCLUSION.test(text)).map((text) => valuePatternRegExp(text.replace(VALUE_EXCLUSION, '')));
    return {
      size: texts.length,
      accepts: (...names) => {
        const known = names.filter((name) => name !== null && name !== undefined && String(name).trim()).map((name) => String(name).trim());
        if (known.some((name) => leftOut.some((pattern) => pattern.test(name)))) return false;
        return !included.length || known.some((name) => included.some((pattern) => pattern.test(name)));
      },
    };
  },
};

// How the patterns of a choice are typed, as its list tells it.
const PATTERN_HELP = 'Type a pattern and press Enter: * stands for any characters (VF* takes VF, VF SA, VF VoNR… and the variants '
  + 'that appear later), and - or NOT before a value leaves it out (-Lebara, NOT Leb*: every value but those); several '
  + 'exclusions leave out each one.';
globalThis.valuePatterns.help = PATTERN_HELP;

// A list with more values than this (the cells or the sites of thousands of calls) is a long list: its values are listed
// when it is opened, this many at a time (its filter looks among all of them, and Show All lists every one). A page with
// several of them held tens of thousands of elements nobody had asked to see, and every click paid for them.
const MULTISELECT_LONG_LIST = 300;
// Every dropdown list of the page, for the one click handler that closes the open ones. Each list used to have its own
// handler on the document, which every click of the page ran for every list, also for those already replaced.
const multiSelectLists = new Set();
// The lists whose button is checked against their selection once the browser is idle: a selection changed without a
// change event still reaches the button after the next click, without that click waiting for every list of the page.
const multiSelectsToRefresh = new Set();
let multiSelectRefreshScheduled = false;
const refreshMultiSelectsWhenIdle = () => {
  if (multiSelectRefreshScheduled || !multiSelectsToRefresh.size) return;
  multiSelectRefreshScheduled = true;
  const run = (deadline) => {
    multiSelectRefreshScheduled = false;
    const started = performance.now();
    for (const list of Array.from(multiSelectsToRefresh)) {
      multiSelectsToRefresh.delete(list);
      if (list.shell.isConnected !== false) list.refresh();
      const left = typeof deadline?.timeRemaining === 'function' && !deadline.didTimeout
        ? deadline.timeRemaining() : 8 - (performance.now() - started);
      if (left <= 1) break;
    }
    refreshMultiSelectsWhenIdle();
  };
  if (typeof window.requestIdleCallback === 'function') window.requestIdleCallback(run, {timeout: 800});
  else window.setTimeout(run, 60);
};
// Set the first time the lists of a page are prepared (see setupCustomMultiSelects).
let multiSelectClicksHandled = false;
const handleMultiSelectClicks = () => {
  if (multiSelectClicksHandled) return;
  multiSelectClicksHandled = true;
  // The values of a list are listed before anything else handles the click that opens it.
  document.addEventListener('click', (event) => {
    event.target?.closest?.('.multiselect-trigger')?.parentElement?.multiselectListValues?.();
  }, true);
  document.addEventListener('click', (event) => {
    multiSelectLists.forEach((list) => {
      // A click on a menu rebuilt while it was handled (its options changed) is not a click outside.
      if (list.shell.isConnected === false || list.shell.contains(event.target) || event.target?.isConnected === false) return;
      if (list.isOpen()) list.close();
      else multiSelectsToRefresh.add(list);
    });
    refreshMultiSelectsWhenIdle();
  });
};

function setupCustomMultiSelects() {
  handleMultiSelectClicks();
  document.querySelectorAll('select[multiple]:not([data-native-multiselect])').forEach((select) => {
    if (select.dataset.multiselectReady === '1') return;
    select.dataset.multiselectReady = '1';
    select.classList.add('multiselect-native');
    normalizeExportTargetSelection(select);
    const filterField = select.dataset.multiselectVendorOnly === 'true' ? 'Vendor'
      : select.dataset.filterFieldName || select.getAttribute('aria-label')?.replace(/ filter$/, '') || '';
    let operatorValues = [];
    try { operatorValues = JSON.parse(select.dataset.multiselectOperatorValues || '[]'); } catch {}
    const filterChoices = vendorOnlyFilterChoices(filterField, Array.from(select.options).map(option => option.value), operatorValues);
    if (select.dataset.multiselectVendorOnly === 'true') {
      const byValue = new Map(Array.from(select.options).map(option => [option.value, option]));
      select.append(...filterChoices.map(choice => {
        const option = byValue.get(choice.value);
        option.textContent = choice.label;
        return option;
      }));
    }
    if (!select.hasAttribute('data-mapped-labels') && isCampaignSelect(select, filterField)) labelCampaignOptions(select);

    const shell = document.createElement('div');
    shell.className = 'multiselect-shell';

    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'multiselect-trigger';
    trigger.setAttribute('aria-expanded', 'false');
    trigger.disabled = select.disabled;
    if (select.disabled) trigger.setAttribute('aria-disabled', 'true');

    const triggerLabel = document.createElement('span');
    triggerLabel.className = 'multiselect-trigger-label';

    const triggerChip = document.createElement('span');
    triggerChip.className = 'multiselect-trigger-chip';

    trigger.appendChild(triggerLabel);
    trigger.appendChild(triggerChip);

    const menu = document.createElement('div');
    menu.className = 'multiselect-menu';
    menu.hidden = true;
    keepWheelInList(menu);
    const singleChoice = select.dataset.multiselectSingle === 'true';
    const singleChoiceName = singleChoice ? `multiselect-single-${select.id || Math.random().toString(36).slice(2)}` : '';
    const autoCloseDelay = Number.parseInt(select.dataset.multiselectAutoClose || '', 10);
    let autoCloseTimer = null;
    const cancelAutoClose = () => {
      if (autoCloseTimer !== null) {
        window.clearTimeout(autoCloseTimer);
        autoCloseTimer = null;
      }
    };
    const scheduleAutoClose = () => {
      if (!Number.isFinite(autoCloseDelay) || autoCloseDelay <= 0 || menu.hidden) return;
      cancelAutoClose();
      autoCloseTimer = window.setTimeout(() => {
        menu.hidden = true;
        syncTrigger();
        autoCloseTimer = null;
      }, autoCloseDelay);
    };

    const search = document.createElement('input');
    search.type = 'search';
    search.className = 'multiselect-search';
    search.placeholder = 'Filter values…';
    search.setAttribute('aria-label', 'Filter available values');
    window.markSearchNotCredential(search);
    menu.appendChild(search);
    // The Operator filters (and the choices with data-multiselect-patterns) take patterns: a filter with * (such as VF*)
    // is added as a pattern of its own, where * stands for any characters, so it also takes the values that appear later.
    const fieldIdentity = String(filterField || '').replace(/[^a-z]/gi, '').toLowerCase();
    const takesPatterns = 'multiselectPatterns' in select.dataset || ['operator', 'operators', 'filterbyoperator'].includes(fieldIdentity);
    const patternButton = takesPatterns ? document.createElement('button') : null;
    if (patternButton) {
      // The patterns chosen stay when the options are given again (the lists that follow the other filters), until
      // they are unticked; a value with * always shows as a pattern.
      const listed = new Set(Array.from(select.options).map((option) => option.value.toLocaleLowerCase()));
      for (const value of select.multiselectPatterns || []) {
        if (!listed.has(value.toLocaleLowerCase())) select.add(new Option(value, value, true, true), select.options[0] || null);
      }
      Array.from(select.options).filter((option) => valuePatterns.isPattern(option.value) && !option.dataset.tag)
        .forEach((option) => Object.assign(option.dataset, {tag: valuePatterns.tag(option.value), tagClass: 'user-choice-tag-pattern'}));
      if (!select.dataset.multiselectPatternsTracked) {
        select.dataset.multiselectPatternsTracked = '1';
        const track = () => {
          select.multiselectPatterns = Array.from(select.selectedOptions).map((option) => option.value).filter(valuePatterns.isPattern);
        };
        select.addEventListener('change', track);
        track();
      }
      search.placeholder = 'Filter, or type a pattern such as VF* or -Lebara';
      if (select.title) trigger.title = select.title;
      menu.appendChild(Object.assign(document.createElement('p'), {
        className: 'multiselect-pattern-help',
        textContent: PATTERN_HELP,
      }));
      patternButton.type = 'button';
      patternButton.className = 'multiselect-pattern-add';
      patternButton.hidden = true;
      menu.appendChild(patternButton);
      const addPattern = () => {
        const value = search.value.trim();
        if (!valuePatterns.isPattern(value)) return;
        let option = Array.from(select.options).find((item) => item.value.toLocaleLowerCase() === value.toLocaleLowerCase());
        if (!option) {
          option = new Option(value, value);
          Object.assign(option.dataset, {tag: valuePatterns.tag(value), tagClass: 'user-choice-tag-pattern'});
          select.add(option, select.options[0] || null);
        }
        option.selected = true;
        // A pattern chooses on its own: every value ticked (All) gives way to it, so -Three is every value but Three.
        const valueOptions = Array.from(select.options).filter((item) => !item.disabled && !valuePatterns.isPattern(item.value)
          && item.dataset.campaignPreset !== 'true' && item.dataset.standaloneChoice !== 'true');
        if (valueOptions.length && valueOptions.every((item) => item.selected)) valueOptions.forEach((item) => { item.selected = false; });
        delete select.dataset.multiselectDynamicAllSelected;
        search.value = '';
        select.dispatchEvent(new Event('change', {bubbles: true}));
        select.dispatchEvent(new Event('multiselect:options-updated'));
      };
      patternButton.addEventListener('click', addPattern);
      search.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' && valuePatterns.isPattern(search.value.trim())) {
          event.preventDefault();
          addPattern();
        }
      });
    }

    // A list that can leave values out (data-multiselect-exclude) chooses what its ticked values do: Include keeps only
    // them, Exclude keeps every value but them (also the values that appear later). The mode stays on the select.
    const takesExclusion = !singleChoice && 'multiselectExclude' in select.dataset;
    const excluding = () => takesExclusion && select.dataset.multiselectExcluding === 'true';
    const modeSwitch = takesExclusion ? document.createElement('div') : null;
    if (modeSwitch) {
      modeSwitch.className = 'multiselect-mode';
      modeSwitch.setAttribute('role', 'group');
      modeSwitch.setAttribute('aria-label', 'What the ticked values do');
      [['include', 'Include', 'Keep only the ticked values'], ['exclude', 'Exclude', 'Keep every value except the ticked ones']]
        .forEach(([mode, label, title]) => {
          const button = Object.assign(document.createElement('button'), {type: 'button', textContent: label, title});
          button.dataset.multiselectMode = mode;
          button.addEventListener('click', () => {
            cancelAutoClose();
            if (excluding() === (mode === 'exclude')) return;
            if (mode === 'exclude') select.dataset.multiselectExcluding = 'true';
            else delete select.dataset.multiselectExcluding;
            dispatchNativeChange();
          });
          modeSwitch.appendChild(button);
        });
      menu.appendChild(modeSwitch);
    }

    const actionButton = document.createElement('button');
    actionButton.type = 'button';
    actionButton.className = 'multiselect-action';
    if (select.closest('.reporting-stack')) {
      // Reporting has its own button palette.  Mark this generated control so
      // it cannot inherit the strong primary-reporting button treatment.
      actionButton.classList.add('reporting-multiselect-action');
    }
    const dynamicAll = select.dataset.multiselectDynamicAll === 'true';
    actionButton.textContent = 'Select All / None';
    if (!singleChoice) menu.appendChild(actionButton);

    const campaignBrowser = select.dataset.scoringContextFilter === 'Campaign' || select.dataset.e2Campaign === 'true'
      ? globalThis.scoringCampaignBrowser?.(select,menu,search,actionButton,cancelAutoClose) : null;
    const groupedOptions = select.dataset.multiselectGroups === 'true';
    const optionGroup = (option) => (groupedOptions && option.parentElement instanceof HTMLOptGroupElement
      ? String(option.parentElement.label || '').trim() : '');
    const enabledGroupOptions = (group) => Array.from(select.options).filter((option) => !option.disabled && optionGroup(option) === group);
    // Each group with several options has its own Select All, which turns into Select None once all are selected.
    const syncGroupActions = () => {
      menu.querySelectorAll('.multiselect-group-action').forEach((button) => {
        const options = enabledGroupOptions(button.dataset.multiselectGroup || '');
        if (button.disabled !== !options.length) button.disabled = !options.length;
        const text = options.length && options.every((option) => option.selected) ? 'Select None' : 'Select All';
        if (button.textContent !== text) button.textContent = text;
      });
    };

    // The button is written only when it changes: this runs for every list of the page, and writing the same text or
    // attribute again made the browser lay the page out again.
    const showLabel = (text) => { if (triggerLabel.textContent !== text) triggerLabel.textContent = text; };
    const showExpanded = () => {
      const expanded = String(!menu.hidden);
      if (trigger.getAttribute('aria-expanded') !== expanded) trigger.setAttribute('aria-expanded', expanded);
    };
    const syncTrigger = () => {
      syncGroupActions();
      if (modeSwitch) {
        modeSwitch.querySelectorAll('[data-multiselect-mode]').forEach((button) => {
          button.setAttribute('aria-pressed', String((button.dataset.multiselectMode === 'exclude') === excluding()));
        });
        menu.classList.toggle('is-excluding', excluding());
        trigger.classList.toggle('is-excluding', excluding() && select.selectedOptions.length > 0);
      }
      // A choice that stands alone (Latest campaign, Main Cities) is shown by its name and is not counted among the values.
      const isStandalone = (option) => option.dataset.campaignPreset === 'true' || option.dataset.standaloneChoice === 'true';
      const standaloneChoice = Array.from(select.options).find((option) => isStandalone(option) && option.selected);
      if (standaloneChoice) {
        showLabel(standaloneChoice.textContent?.trim() || '');
        showExpanded();
        return;
      }
      const listedOptions = Array.from(select.options).filter((option) => !isStandalone(option)
        && (!option.disabled || (select.dataset.multiselectCountLocked === 'true' && option.selected)));
      // The patterns (VF*, -Three) are not values: they say what they take, and an exclusion alone is "All except".
      const isPatternOption = (option) => Boolean(patternButton) && valuePatterns.isPattern(option.value);
      const enabledOptions = listedOptions.filter((option) => !isPatternOption(option));
      const selectedOptions = enabledOptions.filter((option) => option.selected).map((option) => option.textContent?.trim()).filter(Boolean);
      const chosenPatterns = listedOptions.filter((option) => isPatternOption(option) && option.selected).map((option) => option.value.trim());
      if (chosenPatterns.length && !excluding()) {
        const leftOut = chosenPatterns.filter(valuePatterns.isExclusion);
        const shown = [...chosenPatterns, ...selectedOptions];
        showLabel(leftOut.length === shown.length
          ? `All except ${leftOut.map((value) => value.replace(VALUE_EXCLUSION, '').trim()).join(', ')}`
          : shown.length <= 3 ? shown.join(', ') : `${shown.slice(0, 2).join(', ')} +${shown.length - 2}`);
        showExpanded();
        return;
      }
      const totalEnabled = enabledOptions.length;
      if (totalEnabled === 0) {
        showLabel(select.dataset.multiselectNoValuesLabel || 'No values');
      } else if (selectedOptions.length === 0) {
        showLabel(select.dataset.multiselectEmptyLabel || 'None Selected');
      } else if (excluding()) {
        // The ticked values are left out.
        showLabel(selectedOptions.length === 1 ? `All except ${selectedOptions[0]}`
          : selectedOptions.length === totalEnabled ? 'All excluded' : `${selectedOptions.length}/${totalEnabled} excluded`);
      } else if (select.dataset.multiselectJoiner) {
        // A select that shows every value chosen, joined (VF & Three), by its short label when it has one (data-short-label),
        // with the full values on hover.
        const chosen = enabledOptions.filter((option) => option.selected);
        showLabel(chosen.map((option) => option.dataset.shortLabel || option.textContent.trim()).join(select.dataset.multiselectJoiner));
        const title = selectedOptions.join(select.dataset.multiselectJoiner);
        if (trigger.title !== title) trigger.title = title;
      } else if (dynamicAll && selectedOptions.length === totalEnabled) {
        showLabel('All values');
      } else if (selectedOptions.length === 1) {
        // A one-item Reporting source selector is already fully selected, but
        // its file name is more useful than the generic "All values" summary.
        showLabel(selectedOptions[0]);
      } else if (totalEnabled > 0 && selectedOptions.length === totalEnabled) {
        showLabel('All values');
      } else {
        showLabel(`${selectedOptions.length}/${totalEnabled} selected`);
      }
      showExpanded();
    };

    const dispatchNativeChange = () => {
      select.dispatchEvent(new Event('change', {bubbles: true}));
      select.dispatchEvent(new Event('input', {bubbles: true}));
      syncTrigger();
    };

    // The option of each value (the first one with it), found at once: looking every value up among all the options
    // took seconds in a list of thousands of values (the cells or the sites of the calls), on every change.
    const optionsByValue = () => {
      const found = new Map();
      Array.from(select.options).forEach((option) => { if (!found.has(option.value)) found.set(option.value, option); });
      return found;
    };

    const selectAllOrNone = () => {
      cancelAutoClose();
      // Choices that stand alone (Latest campaign, Latest 2 campaigns) are not values: Select All checks every
      // value and clears them, Select None clears everything.
      const standalone = (option) => option.dataset.campaignPreset === 'true' || option.dataset.standaloneChoice === 'true';
      const options = campaignBrowser ? campaignBrowser.sync() : Array.from(select.options).filter((option) => !option.disabled && !standalone(option));
      if (campaignBrowser && !options.length) return;
      // Toggle: select every value unless all are already selected, then none.
      const shouldSelectAll = options.some((option) => !option.selected)
        || Array.from(select.options).some((option) => standalone(option) && option.selected);
      Array.from(select.options).filter(standalone).forEach((option) => { option.selected = false; });
      options.forEach((option) => {
        option.selected = shouldSelectAll;
      });
      if (select.matches('[data-backup-components]')) {
        // Selecting the workspace database enables its Input and Output folders, which are selected as well.
        normalizeExportTargetSelection(select);
        Array.from(select.options).filter((option) => !option.disabled).forEach((option) => { option.selected = shouldSelectAll; });
      }
      // Selecting all in a dynamic list keeps an open selection that also
      // includes values that appear later; selecting none clears it.
      if (dynamicAll && shouldSelectAll) select.dataset.multiselectDynamicAllSelected = 'true';
      else delete select.dataset.multiselectDynamicAllSelected;
      normalizeExportTargetSelection(select);
      const optionOf = optionsByValue();
      Array.from(menu.querySelectorAll('input[type="checkbox"][data-option-value]')).forEach((checkbox) => {
        if (!checkbox.disabled) {
          const option = optionOf.get(checkbox.getAttribute('data-option-value'));
          checkbox.checked = Boolean(option?.selected);
        }
      });
      dispatchNativeChange();
    };

    if (!singleChoice) actionButton.addEventListener('click', selectAllOrNone);

    const presetValues = String(select.dataset.multiselectPresetValues || '')
      .split('|').map((value) => value.trim()).filter(Boolean);
    if (!singleChoice && presetValues.length) {
      const presetButton = document.createElement('button');
      presetButton.type = 'button';
      presetButton.className = 'multiselect-action';
      presetButton.textContent = select.dataset.multiselectPresetLabel || 'Apply preset';
      presetButton.addEventListener('click', () => {
        cancelAutoClose();
        const selectedValues = new Set(presetValues);
        Array.from(select.options).forEach((option) => {
          option.selected = !option.disabled && selectedValues.has(option.value);
        });
        Array.from(menu.querySelectorAll('input[type="checkbox"][data-option-value]')).forEach((checkbox) => {
          checkbox.checked = selectedValues.has(checkbox.getAttribute('data-option-value'));
        });
        dispatchNativeChange();
      });
      // Presets such as Main Cities are always the first option of their selector.
      menu.insertBefore(presetButton, actionButton);
    }

    let previousGroup = '';
    let previousSubgroup = '';
    const groupSizes = new Map();
    const listOption = (option) => {
      const group = optionGroup(option);
      if (group && group !== previousGroup) {
        const heading = document.createElement('div');
        heading.className = 'multiselect-group-label';
        heading.dataset.multiselectGroup = group;
        const headingText = document.createElement('span');
        headingText.textContent = group;
        const groupNote = option.parentElement instanceof HTMLOptGroupElement ? option.parentElement.dataset.groupNote || '' : '';
        if (groupNote) {
          const note = document.createElement('span');
          note.className = 'multiselect-group-note';
          note.textContent = groupNote;
          headingText.append(' ', note);
        }
        heading.appendChild(headingText);
        if (!singleChoice && (groupSizes.get(group) || 0) > 1) {
          const groupButton = document.createElement('button');
          groupButton.type = 'button';
          groupButton.className = 'multiselect-group-action';
          groupButton.dataset.multiselectGroup = group;
          groupButton.textContent = 'Select All';
          groupButton.addEventListener('click', (event) => {
            event.preventDefault();
            event.stopPropagation();
            cancelAutoClose();
            const shouldSelectAll = enabledGroupOptions(group).some((item) => !item.selected);
            // Twice, so options a selection enables (such as backup Input and Output) are selected too.
            for (let pass = 0; pass < 2; pass += 1) {
              enabledGroupOptions(group).forEach((item) => { item.selected = shouldSelectAll; });
              normalizeExportTargetSelection(select);
            }
            delete select.dataset.multiselectDynamicAllSelected;
            syncCheckboxes();
            dispatchNativeChange();
          });
          heading.appendChild(groupButton);
        }
        menu.appendChild(heading);
        previousGroup = group;
        previousSubgroup = '';
      }
      // Options of a group may be split in subgroups (data-subgroup), each under its own title.
      const subgroup = group ? String(option.dataset.subgroup || '').trim() : '';
      if (subgroup && subgroup !== previousSubgroup) {
        const subheading = document.createElement('div');
        subheading.className = 'multiselect-subgroup-label';
        subheading.dataset.multiselectGroup = group;
        subheading.dataset.multiselectSubgroup = subgroup;
        subheading.textContent = subgroup;
        menu.appendChild(subheading);
      }
      previousSubgroup = subgroup;
      // Options may ask for a line before them, a tag beside their name (data-name) and a class of their own.
      if (option.dataset.dividerBefore === 'true') {
        const divider = document.createElement('div');
        divider.className = 'multiselect-divider';
        divider.setAttribute('role', 'separator');
        menu.appendChild(divider);
      }
      const optionLabel = document.createElement('label');
      optionLabel.className = 'multiselect-option';
      if (option.dataset.optionClass) optionLabel.classList.add(...option.dataset.optionClass.split(/\s+/).filter(Boolean));
      if (group) optionLabel.dataset.multiselectGroup = group;
      if (subgroup) optionLabel.dataset.multiselectSubgroup = subgroup;

      const checkbox = document.createElement('input');
      checkbox.type = singleChoice ? 'radio' : 'checkbox';
      if (singleChoice) checkbox.name = singleChoiceName;
      checkbox.checked = option.selected;
      checkbox.setAttribute('data-option-value', option.value);
      checkbox.disabled = option.disabled;

      const text = document.createElement('span');
      text.textContent = option.dataset.tag ? (option.dataset.name || option.textContent || option.value) : (option.textContent || option.value);

      checkbox.addEventListener('change', () => {
        if (option.disabled) return;
        if (singleChoice) {
          Array.from(select.options).forEach((item) => { item.selected = false; });
          option.selected = true;
        } else {
          option.selected = checkbox.checked;
        }
        normalizeExportTargetSelection(select);
        dispatchNativeChange();
        if (singleChoice) menu.hidden = true;
      });

      if (option.disabled) {
        optionLabel.classList.add('is-disabled');
        optionLabel.title = option.dataset.disabledReason || 'This metric is not selectable because the dataset has no numeric values for it.';
      }

      optionLabel.appendChild(checkbox);
      optionLabel.appendChild(text);
      if (option.dataset.tag) {
        optionLabel.appendChild(Object.assign(document.createElement('span'), {
          className: `user-choice-tag ${option.dataset.tagClass || ''}`.trim(), textContent: option.dataset.tag,
        }));
      }
      menu.appendChild(optionLabel);
    };
    // The values are listed at once, or when the list is opened where they are many (a long list): then only the first
    // ones that its filter takes and the page offers (select.multiselectOffers), with those chosen, until Show All.
    const longList = !campaignBrowser && select.options.length > MULTISELECT_LONG_LIST;
    let valuesListed = false;
    let everyValueListed = false;
    let listedQuery = '';
    const optionText = (option) => (option.dataset.tag
      ? `${option.dataset.name || option.textContent || option.value}${option.dataset.tag}` : (option.textContent || option.value));
    const listValues = () => {
      menu.querySelectorAll('.multiselect-option, .multiselect-group-label, .multiselect-subgroup-label, .multiselect-divider, .multiselect-more')
        .forEach((element) => element.remove());
      valuesListed = true;
      previousGroup = '';
      previousSubgroup = '';
      groupSizes.clear();
      Array.from(select.options).forEach((option) => {
        const group = optionGroup(option);
        if (group) groupSizes.set(group, (groupSizes.get(group) || 0) + 1);
      });
      // The patterns (VF*) of a choice that takes them come first, below the filter.
      let listedOptions = Array.from(select.options);
      if (select.dataset.e2Facet) listedOptions = listedOptions.filter(option => !option.disabled);
      if (patternButton) listedOptions.sort((left, right) => Number(valuePatterns.isPattern(right.value)) - Number(valuePatterns.isPattern(left.value)));
      let found = listedOptions.length;
      if (longList) {
        const query = search.value.trim().toLocaleLowerCase();
        listedQuery = query;
        const offers = typeof select.multiselectOffers === 'function' ? select.multiselectOffers : null;
        const matching = listedOptions.filter((option) => (!query || optionText(option).toLocaleLowerCase().includes(query))
          && (!offers || option.selected || offers(option)));
        found = matching.length;
        listedOptions = everyValueListed ? matching : matching.filter((option, index) => index < MULTISELECT_LONG_LIST || option.selected);
      }
      listedOptions.forEach(listOption);
      if (found > listedOptions.length) {
        const more = document.createElement('div');
        more.className = 'multiselect-more';
        const text = document.createElement('span');
        text.textContent = `Showing ${listedOptions.length.toLocaleString('en-US')} of ${found.toLocaleString('en-US')} values. Type in the filter to find the others.`;
        const showAll = document.createElement('button');
        showAll.type = 'button';
        showAll.className = 'multiselect-more-action';
        showAll.textContent = 'Show All';
        showAll.addEventListener('click', (event) => {
          event.preventDefault();
          event.stopPropagation();
          cancelAutoClose();
          everyValueListed = true;
          shell.multiselectRelistValues();
        });
        more.append(text, showAll);
        menu.appendChild(more);
      }
    };
    if (!longList) listValues();

    const orderSelectedOptionsFirst = () => {
      if (!select.closest('[data-catalogue-editor]')) return;
      const optionLabels = Array.from(menu.querySelectorAll('.multiselect-option'));
      optionLabels.sort((left, right) => {
        const leftSelected = Boolean(left.querySelector('input[type="checkbox"]')?.checked);
        const rightSelected = Boolean(right.querySelector('input[type="checkbox"]')?.checked);
        return Number(rightSelected) - Number(leftSelected)
          || String(left.textContent || '').localeCompare(String(right.textContent || ''));
      });
      menu.append(...optionLabels);
      // What a long list says of the values it does not show stays below them.
      const more = menu.querySelector('.multiselect-more');
      if (more) menu.append(more);
    };

    const filterMultiSelect = () => {
      const query = search.value.trim().toLocaleLowerCase();
      if (patternButton) {
        // A filter with * (or that starts with - or NOT) offers to add it as a pattern, with the values it takes now.
        const typed = search.value.trim();
        const chosen = valuePatterns.set([typed]);
        const taken = Array.from(select.options).filter((option) => !valuePatterns.isPattern(option.value) && chosen.accepts(option.value)).length;
        patternButton.hidden = !valuePatterns.isPattern(typed);
        patternButton.textContent = `＋ Add pattern “${typed}” · takes ${taken} now`;
      }
      if (longList) {
        // A long list lists the values its filter takes among all of them, from the first one.
        if (query !== listedQuery) shell.multiselectRelistValues({fromTop: true});
        return;
      }
      const byValue = campaignBrowser ? optionsByValue() : null;
      campaignBrowser?.sync();
      Array.from(menu.querySelectorAll('.multiselect-option')).forEach((optionLabel) => {
        const text = optionLabel.textContent?.toLocaleLowerCase() || '';
        const option = byValue?.get(optionLabel.querySelector('[data-option-value]')?.dataset.optionValue);
        optionLabel.hidden = (Boolean(query) && !text.includes(query)) || Boolean(option && !campaignBrowser.accepts(option));
      });
      menu.querySelectorAll('.multiselect-divider').forEach((divider) => { divider.hidden = Boolean(query); });
      if (groupedOptions) {
        Array.from(menu.querySelectorAll('.multiselect-group-label')).forEach((heading) => {
          const group = heading.dataset.multiselectGroup;
          heading.hidden = Array.from(menu.querySelectorAll(`.multiselect-option[data-multiselect-group="${CSS.escape(group || '')}"]`))
            .every((optionLabel) => optionLabel.hidden);
        });
        menu.querySelectorAll('.multiselect-subgroup-label').forEach((heading) => {
          const options = `.multiselect-option[data-multiselect-group="${CSS.escape(heading.dataset.multiselectGroup || '')}"]`
            + `[data-multiselect-subgroup="${CSS.escape(heading.dataset.multiselectSubgroup || '')}"]`;
          heading.hidden = Array.from(menu.querySelectorAll(options)).every((optionLabel) => optionLabel.hidden);
        });
      }
    };
    search.addEventListener('input', filterMultiSelect);
    search.addEventListener('keyup', filterMultiSelect);
    search.addEventListener('search', filterMultiSelect);

    const syncCheckboxes = () => {
      const optionOf = optionsByValue();
      Array.from(menu.querySelectorAll('input[data-option-value]')).forEach((checkbox) => {
        const option = optionOf.get(checkbox.getAttribute('data-option-value'));
        if (option) {
          checkbox.checked = option.selected;
          checkbox.disabled = option.disabled;
          const optionLabel = checkbox.closest('.multiselect-option');
          optionLabel?.classList.toggle('is-disabled', option.disabled);
          if (optionLabel) optionLabel.title = option.disabled
            ? (option.dataset.disabledReason || 'This option is already included by the selected package.') : '';
        }
      });
      orderSelectedOptionsFirst();
      campaignBrowser?.sync();
      syncTrigger();
    };

    // Called before the list opens (see the click handler of every list) and by whoever needs its values listed.
    shell.multiselectListValues = () => {
      if (valuesListed) return;
      listValues();
      syncCheckboxes();
    };
    // A long list already listed is listed again: its filter changed, or what the page offers in it
    // (select.multiselectOffers); it stays where it was scrolled to, with the same value focused.
    shell.multiselectRelistValues = ({fromTop = false} = {}) => {
      if (!longList || !valuesListed) return;
      const scrollTop = menu.scrollTop;
      const focused = menu.contains(document.activeElement) ? document.activeElement.getAttribute?.('data-option-value') : null;
      listValues();
      syncCheckboxes();
      menu.scrollTop = fromTop ? 0 : scrollTop;
      if (focused !== null && focused !== undefined) {
        menu.querySelector(`input[data-option-value="${CSS.escape(focused)}"]`)?.focus({preventScroll: true});
      }
    };
    trigger.addEventListener('click', () => {
      cancelAutoClose();
      if (menu.hidden) shell.multiselectListValues();
      menu.hidden = !menu.hidden;
      syncTrigger();
      if (!menu.hidden) { campaignBrowser?.open(); search.focus(); }
    });

    if (Number.isFinite(autoCloseDelay) && autoCloseDelay > 0) {
      shell.addEventListener('pointerenter', cancelAutoClose);
      shell.addEventListener('pointerleave', scheduleAutoClose);
    }

    const listEntry = {
      shell, isOpen: () => !menu.hidden, refresh: () => syncTrigger(),
      close: () => { cancelAutoClose(); menu.hidden = true; syncTrigger(); },
    };
    multiSelectLists.add(listEntry);

    select.addEventListener('change', syncCheckboxes);
    const rebuildOnOptionUpdate = () => {
      // Dynamic option lists need a new checkbox menu to remain in sync. An open menu stays open, with its
      // search and scroll position, so the lists that follow each choice (cascading filters) do not close it.
      const reopen = !menu.hidden && shell.isConnected ? {
        query: search.value, scrollTop: menu.scrollTop,
        focused: document.activeElement === search ? 'search'
          : menu.contains(document.activeElement) ? document.activeElement.getAttribute?.('data-option-value') : null,
      } : null;
      select.removeEventListener('multiselect:options-updated', rebuildOnOptionUpdate);
      select.removeEventListener('change', syncCheckboxes);
      multiSelectLists.delete(listEntry);
      multiSelectsToRefresh.delete(listEntry);
      shell.remove();
      select.classList.remove('multiselect-native');
      delete select.dataset.multiselectReady;
      setupCustomMultiSelects();
      if (!reopen) return;
      const nextShell = select.nextElementSibling;
      const nextTrigger = nextShell?.classList.contains('multiselect-shell') ? nextShell.querySelector('.multiselect-trigger') : null;
      const nextMenu = nextShell?.querySelector('.multiselect-menu');
      if (!nextTrigger || !nextMenu || nextTrigger.disabled) return;
      nextTrigger.click();
      const nextSearch = nextMenu.querySelector('.multiselect-search');
      if (nextSearch && reopen.query) {
        nextSearch.value = reopen.query;
        nextSearch.dispatchEvent(new Event('input'));
      }
      nextMenu.scrollTop = reopen.scrollTop;
      if (nextMenu.scrollTop !== reopen.scrollTop && typeof ResizeObserver === 'function') {
        // A list the page fits once it is open (the lists of the Scoring dialogs get their height then) is still
        // taller than that here, so it cannot be scrolled as far yet: it goes back there once it has its height.
        const keepScroll = new ResizeObserver(() => {
          nextMenu.scrollTop = reopen.scrollTop;
          if (nextMenu.scrollTop === reopen.scrollTop) keepScroll.disconnect();
        });
        keepScroll.observe(nextMenu);
        window.setTimeout(() => keepScroll.disconnect(), 1000);
      }
      if (reopen.focused && reopen.focused !== 'search') {
        nextMenu.querySelector(`input[data-option-value="${CSS.escape(reopen.focused)}"]`)?.focus({preventScroll: true});
      }
    };
    select.addEventListener('multiselect:options-updated', rebuildOnOptionUpdate);
    select.after(shell);
    shell.appendChild(trigger);
    shell.appendChild(menu);
    syncCheckboxes();
  });
}

function setupMainCitiesTransfer() {
  const form = document.querySelector('[data-main-cities-form]');
  if (!form || form.dataset.ready === '1') return;
  const available = form.querySelector('#main-cities-available');
  const selected = form.querySelector('#main-cities-selected');
  const availableEmpty = form.querySelector('[data-main-cities-available-empty]');
  const status = form.querySelector('[data-main-cities-status]');
  if (!available || !selected) return;
  form.dataset.ready = '1';

  const actionButtons = Object.fromEntries(
    Array.from(form.querySelectorAll('[data-main-cities-action]'))
      .map((button) => [button.dataset.mainCitiesAction, button]),
  );
  const sortOptions = (list) => Array.from(list.options)
    .sort((left, right) => left.textContent.localeCompare(right.textContent, undefined, {sensitivity: 'base'}))
    .forEach((option) => list.append(option));
  const updateState = () => {
    if (availableEmpty) availableEmpty.hidden = available.options.length > 0;
    if (status) {
      const count = selected.options.length;
      status.textContent = `${count} Main ${count === 1 ? 'City' : 'Cities'} selected for this workspace.`;
    }
    if (actionButtons['add-selected']) actionButtons['add-selected'].disabled = available.selectedOptions.length === 0;
    if (actionButtons['add-all']) actionButtons['add-all'].disabled = available.options.length === 0;
    if (actionButtons['remove-selected']) actionButtons['remove-selected'].disabled = selected.selectedOptions.length === 0;
    if (actionButtons['remove-all']) actionButtons['remove-all'].disabled = selected.options.length === 0;
  };
  const move = (source, destination, moveAll) => {
    const choices = moveAll ? Array.from(source.options) : Array.from(source.selectedOptions);
    choices.forEach((option) => {
      option.selected = false;
      destination.append(option);
    });
    sortOptions(source);
    sortOptions(destination);
    updateState();
  };

  actionButtons['add-selected']?.addEventListener('click', () => move(available, selected, false));
  actionButtons['add-all']?.addEventListener('click', () => move(available, selected, true));
  actionButtons['remove-selected']?.addEventListener('click', () => move(selected, available, false));
  actionButtons['remove-all']?.addEventListener('click', () => move(selected, available, true));
  available.addEventListener('change', updateState);
  selected.addEventListener('change', updateState);
  form.addEventListener('submit', () => {
    // The right-hand list represents membership; selectedness is only used to choose rows to remove.
    Array.from(selected.options).forEach((option) => { option.selected = true; });
  });
  updateState();
}

// Modules & Sections, the drawer at the left edge: every module with its sections and their parts (rendered by the
// page), in the colour of the module of the page; choosing one closes it.
function setupPagePanelNavigator() {
  const navigator = document.querySelector('[data-page-panel-navigator]');
  if (!navigator || navigator.dataset.ready === '1') return;
  navigator.dataset.ready = '1';
  const toggle = navigator.querySelector('[data-page-panel-navigator-toggle]');
  const close = navigator.querySelector('[data-page-panel-navigator-close]');
  if (!(toggle instanceof HTMLButtonElement) || !(close instanceof HTMLButtonElement)) return;

  const activeTab = document.querySelector('.module-tab.active');
  const themeClasses = {
    'module-tab-workspace': 'workspace',
    'module-tab-datasets-analysis': 'datasets',
    'module-tab-ppt-designer': 'designs',
    'module-tab-chart-builder': 'builder',
    'module-tab-utility': 'utility',
    'module-tab-app-logs': 'logs',
    'module-tab-config': 'config',
    'module-tab-admin': 'admin',
    'module-tab-super-admin': 'admin',
  };
  navigator.dataset.theme = Object.entries(themeClasses).find(([className]) => activeTab?.classList.contains(className))?.[1]
    || (window.location.pathname.startsWith('/datasets/') ? 'datasets' : 'utility');

  const setOpen = (open) => {
    navigator.classList.toggle('is-open', open);
    toggle.setAttribute('aria-expanded', String(open));
  };
  // In a Help chapter, the chapter in the tree lists the headings of the document being read (once it is shown).
  const listHelpHeadings = () => {
    if (!window.location.pathname.startsWith('/documents/view/help') || navigator.dataset.helpHeadings === '1') return;
    const chapter = [...navigator.querySelectorAll('.module-tree-module .module-tree-sections a[href^="/documents/view/help"]')]
      .find((link) => new URL(link.href, window.location.href).pathname === window.location.pathname);
    const headings = [...document.querySelectorAll('#doc-content h2[id]')];
    if (!chapter || !headings.length) return;
    navigator.dataset.helpHeadings = '1';
    const list = document.createElement('ul');
    headings.forEach((heading) => {
      const item = document.createElement('li');
      const link = document.createElement('a');
      link.href = `#${heading.id}`;
      link.textContent = heading.textContent.trim();
      link.addEventListener('click', () => setOpen(false));
      item.append(link);
      list.append(item);
    });
    chapter.closest('li')?.append(list);
  };
  toggle.addEventListener('click', () => {
    listHelpHeadings();
    setOpen(!navigator.classList.contains('is-open'));
  });
  close.addEventListener('click', () => setOpen(false));
  navigator.querySelectorAll('a[href]').forEach((link) => link.addEventListener('click', () => setOpen(false)));
  document.addEventListener('pointerdown', (event) => {
    if (navigator.classList.contains('is-open') && !navigator.contains(event.target)) setOpen(false);
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && navigator.classList.contains('is-open')) {
      setOpen(false);
      toggle.focus();
    }
  });
}

function setupEdgeNavigatorReveal() {
  if (document.body.dataset.edgeNavigatorsReady === '1') return;
  const navigators = Array.from(document.querySelectorAll(
    '.page-panel-navigator, .help-navigator, .release-navigator',
  ));
  if (!navigators.length) return;
  document.body.dataset.edgeNavigatorsReady = '1';
  const autoHideDelay = 5000;
  const concealTimers = {left: 0, right: 0};
  const closeTimers = new WeakMap();
  let lastInteraction = 'mouse';

  // The edge of the window each drawer stands on, from where its styles place it.
  const sideOf = (navigator) => {
    const bounds = navigator.getBoundingClientRect();
    return bounds.left + bounds.width / 2 > window.innerWidth / 2 ? 'right' : 'left';
  };
  const collapsedOn = (side) => navigators.filter((navigator) => (
    sideOf(navigator) === side && !navigator.classList.contains('is-open')
  ));
  const cancelConceal = (side = '') => {
    const sides = side ? [side] : ['left', 'right'];
    sides.forEach((item) => {
      window.clearTimeout(concealTimers[item]);
      concealTimers[item] = 0;
    });
  };
  const conceal = (side = '') => {
    navigators.forEach((navigator) => {
      if ((!side || sideOf(navigator) === side) && !navigator.classList.contains('is-open')) {
        navigator.classList.remove('is-edge-revealed');
      }
    });
  };
  const scheduleConceal = (side, delay = autoHideDelay) => {
    cancelConceal(side);
    concealTimers[side] = window.setTimeout(() => conceal(side), delay);
  };
  const reveal = (side, autoHideDelay = 0) => {
    const collapsed = collapsedOn(side);
    if (!collapsed.length) return false;
    cancelConceal(side);
    collapsed.forEach((navigator) => navigator.classList.add('is-edge-revealed'));
    if (autoHideDelay) scheduleConceal(side, autoHideDelay);
    return true;
  };
  const cancelClose = (navigator) => {
    window.clearTimeout(closeTimers.get(navigator));
    closeTimers.delete(navigator);
  };
  const closeNavigator = (navigator, forceBlur = false) => {
    cancelClose(navigator);
    navigator.classList.remove('is-open', 'is-edge-revealed');
    navigator.querySelector('[aria-expanded="true"]')?.setAttribute('aria-expanded', 'false');
    if (navigator.contains(document.activeElement) && (forceBlur || lastInteraction !== 'keyboard')) {
      document.activeElement?.blur();
    }
  };
  const shouldRemainOpen = (navigator) => (
    (lastInteraction === 'mouse' && navigator.matches(':hover'))
    || (lastInteraction === 'keyboard' && navigator.matches(':focus-within'))
  );
  const scheduleClose = (navigator, delay = autoHideDelay) => {
    cancelClose(navigator);
    if (!navigator.classList.contains('is-open')) return;
    closeTimers.set(navigator, window.setTimeout(() => {
      if (shouldRemainOpen(navigator)) scheduleClose(navigator);
      else closeNavigator(navigator);
    }, delay));
  };
  const hideAll = () => {
    cancelConceal();
    navigators.forEach((navigator) => closeNavigator(navigator, true));
    conceal();
  };

  navigators.forEach((navigator) => {
    let wasOpen = navigator.classList.contains('is-open');
    navigator.addEventListener('pointerenter', (event) => {
      lastInteraction = event.pointerType || 'mouse';
      cancelConceal(sideOf(navigator));
      cancelClose(navigator);
    });
    navigator.addEventListener('pointerleave', (event) => {
      if (event.pointerType !== 'mouse') return;
      scheduleConceal(sideOf(navigator));
      scheduleClose(navigator);
    });
    navigator.addEventListener('pointerdown', (event) => {
      lastInteraction = event.pointerType || 'mouse';
      if (navigator.classList.contains('is-open')) scheduleClose(navigator);
    });
    navigator.addEventListener('focusin', () => {
      if (lastInteraction === 'keyboard') cancelClose(navigator);
    });
    navigator.addEventListener('focusout', () => {
      window.setTimeout(() => {
        if (!navigator.matches(':focus-within')) scheduleClose(navigator);
      });
    });
    new MutationObserver(() => {
      const open = navigator.classList.contains('is-open');
      if (open) {
        cancelConceal(sideOf(navigator));
        scheduleClose(navigator);
      }
      else if (wasOpen && navigator.classList.contains('is-edge-revealed')) {
        cancelClose(navigator);
        scheduleConceal(sideOf(navigator));
      }
      wasOpen = open;
    }).observe(navigator, {attributes: true, attributeFilter: ['class']});
  });

  const revealNearEdge = (event) => {
    if (event.pointerType && event.pointerType !== 'mouse') return;
    lastInteraction = 'mouse';
    const activationWidth = 44;
    if (event.clientX <= activationWidth) {
      reveal('left');
    } else if (event.clientX >= window.innerWidth - activationWidth) {
      reveal('right');
    } else if (!navigators.some((navigator) => navigator.matches(':hover'))) {
      scheduleConceal('left');
      scheduleConceal('right');
    }
  };
  window.addEventListener('pointermove', revealNearEdge, {capture: true, passive: true});
  window.addEventListener('pointerover', revealNearEdge, {capture: true, passive: true});

  document.addEventListener('pointerdown', (event) => {
    lastInteraction = event.pointerType || 'mouse';
    if (!['touch', 'pen'].includes(event.pointerType)) return;
    const activationWidth = 30;
    const side = event.clientX <= activationWidth
      ? 'left'
      : (event.clientX >= window.innerWidth - activationWidth ? 'right' : '');
    if (!side) return;
    const collapsed = collapsedOn(side);
    if (!collapsed.length || collapsed.some((navigator) => navigator.contains(event.target))) return;
    if (reveal(side, autoHideDelay)) event.preventDefault();
  }, {capture: true, passive: false});

  document.addEventListener('keydown', () => { lastInteraction = 'keyboard'; }, {passive: true});
  window.addEventListener('scroll', hideAll, {passive: true});
  window.addEventListener('blur', hideAll, {passive: true});
}

// The Chart Viewer and the Report Template editor deliberately share this
// control surface. Keeping the filter builder and the searchable popovers in
// one component prevents the two previews from drifting apart.
function createInteractiveChartPreviewControls(fieldsElement, definition, options = {}) {
  if (!fieldsElement) return {definition: () => ({})};
  const fields = options.fields || [
    ['cdr_source', 'Source Dataset'], ['kpi', 'KPI'], ['chart_type', 'Chart Type'], ['filters', 'Filters'],
    ['rows_split', 'Rows'], ['columns_split', 'Columns'], ['legend', 'Legend'], ['legend_position', 'Legend Position'], ['legend_format', 'Legend Format'],
    ['label_position', 'Label Position'], ['label_format', 'Label Format'], ['axis_x_range', 'Axis X Range'], ['axis_y_range', 'Axis Y Range'],
    ['exclude_null_empty', 'Exclude Null/Empty'], ['exclude_zero', 'Exclude Zero'],
  ];
  const multiFields = new Set(['dataset_ids', 'rows_split', 'columns_split', 'legend']);
  const parseKpiDefinition = (value) => {
    const text = String(value || '').trim();
    const match = text.match(/^\s*(SUM|COUNTD|COUNT|AVERAGE|AVG|MEAN|MAX|MIN|MEDIAN)\s*\(\s*(.+?)\s*\)\s*$/i);
    if (!match) return {field: text, operation: ''};
    const operation = match[1].toUpperCase();
    return {field: match[2].trim(), operation: ['AVG', 'MEAN'].includes(operation) ? 'AVERAGE' : operation};
  };
  const kpiDefinition = parseKpiDefinition(definition.kpi);
  const sourceKey = (source) => {
    const normalized = String(source || '').trim().toLowerCase();
    return ({data: 'cdr-data', voice: 'cdr-voice', speech: 'cdr-speech', all: 'cdr-all', so: 'cdr-so'})[normalized] || (normalized.startsWith('cdr-') ? normalized : `cdr-${normalized}`);
  };
  const columnsFor = (source) => Array.from(new Set((options.columnsBySource || {})[sourceKey(source)] || [])).sort((left, right) => left.localeCompare(right));
  const valuesFor = (value, key) => new Set(String(value || '').split(key === 'legend' ? ',' : /\s*×\s*|\s+\bx\b\s+/i).map((item) => item.trim()).filter(Boolean));
  const normalisePreviewValue = (value) => String(value || '').trim().toLocaleLowerCase().replace(/[^a-z0-9]+/g, '');
  const matchingPreviewValue = (requested, available) => (
    available.find((value) => normalisePreviewValue(value) === normalisePreviewValue(requested)) || requested
  );
  const orderedSelectedValues = (select) => {
    const selected = new Set(Array.from(select.selectedOptions).map((option) => option.value));
    let order = [];
    try { order = JSON.parse(select.dataset.previewSelectionOrder || '[]'); } catch (_error) { order = []; }
    order = order.filter((value) => selected.has(value));
    Array.from(selected).forEach((value) => { if (!order.includes(value)) order.push(value); });
    select.dataset.previewSelectionOrder = JSON.stringify(order);
    return order;
  };
  const currentDefinition = () => Object.fromEntries(Array.from(fieldsElement.querySelectorAll('[name]')).map((control) => {
    if (['label_format', 'legend_format'].includes(control.name) && fieldsElement.querySelector(`[data-preview-${control.name.replace('_', '-')}-automatic]`)?.checked) return [control.name, ''];
    if (options.editableSplitInputs && ['rows_split', 'columns_split'].includes(control.name)) {
      const editor = control.parentElement?.querySelector('[data-preview-grouping-text]');
      if (editor) return [control.name, editor.value.trim()];
    }
    if (!control.multiple) {
      const value = control.value || control.dataset.previewDisplay || '';
      if (control.name === 'kpi') {
        const operation = fieldsElement.querySelector('[data-preview-kpi-aggregation]')?.value || '';
        return [control.name, operation && value ? `${operation}(${value})` : value];
      }
      return [control.name, value];
    }
    return [control.name, orderedSelectedValues(control).join(control.name === 'legend' || control.name === 'dataset_ids' ? ', ' : ' × ')];
  }));
  let activeMenu = null;
  let activeMenuTrigger = null;
  let activeMenuHome = null;
  let activeMenuNextSibling = null;
  let closeTimer = null;
  const closeMenu = () => {
    if (closeTimer) window.clearTimeout(closeTimer);
    closeTimer = null;
    activeMenuTrigger?.setAttribute('aria-expanded', 'false');
    activeMenu?.setAttribute('hidden', '');
    if (activeMenu && activeMenuHome) activeMenuHome.insertBefore(activeMenu, activeMenuNextSibling);
    activeMenu = null; activeMenuTrigger = null; activeMenuHome = null; activeMenuNextSibling = null;
  };
  const setupSelects = (root = fieldsElement) => {
    // Filter-condition selects are dynamic and do not have a name. Include
    // them explicitly so Column and Operator receive the same searchable,
    // single-value dropdown used by KPI and Source Dataset in every preview host.
    root.querySelectorAll('select[name], select[data-preview-kpi-aggregation], select[data-report-chart-filter-select], .report-chart-filter-condition select').forEach((select) => {
      if (select.classList.contains('report-chart-preview-select-native')) return;
      const shell = document.createElement('div'); shell.className = 'report-chart-preview-select';
      const trigger = document.createElement('button'); trigger.type = 'button'; trigger.className = 'report-chart-preview-select-trigger'; trigger.setAttribute('aria-haspopup', 'listbox'); trigger.setAttribute('aria-expanded', 'false');
      trigger.disabled = select.disabled;
      const triggerText = document.createElement('span'); triggerText.className = 'report-chart-preview-select-value'; trigger.append(triggerText);
      const menu = document.createElement('div'); menu.className = 'report-chart-preview-select-menu'; menu.hidden = true;
      const search = document.createElement('input'); search.type = 'search'; search.placeholder = 'Search values…'; search.setAttribute('aria-label', `Search ${select.getAttribute('aria-label') || 'values'}`);
      const menuOptions = document.createElement('div'); menuOptions.className = 'report-chart-preview-select-options';
      const syncTrigger = () => {
        const selected = Array.from(select.selectedOptions).map((option) => option.textContent?.trim()).filter(Boolean);
        const configured = select.dataset.previewDisplay || '';
        triggerText.textContent = select.multiple
          ? (selected.length ? `${selected.length} selected` : (configured ? `${configured.split(select.name === 'legend' || select.name === 'dataset_ids' ? ',' : /\s*×\s*|\s+\bx\b\s+/i).filter(Boolean).length} selected` : 'Select fields…'))
          : (selected[0] || configured || 'Select a value…');
      };
      const renderOptions = () => {
        const query = search.value.trim().toLocaleLowerCase();
        menuOptions.replaceChildren(...Array.from(select.options).filter((option) => !option.disabled && (!query || option.textContent.toLocaleLowerCase().includes(query))).map((option) => {
          if (select.multiple) {
            const item = document.createElement('label'); item.className = 'report-chart-preview-select-option is-multiple';
            const input = document.createElement('input'); input.type = 'checkbox'; input.checked = option.selected;
            const text = document.createElement('span'); text.textContent = option.textContent;
            input.addEventListener('change', () => { option.selected = input.checked; let order = orderedSelectedValues(select); order = input.checked ? [...order.filter((value) => value !== option.value), option.value] : order.filter((value) => value !== option.value); select.dataset.previewSelectionOrder = JSON.stringify(order); select.dispatchEvent(new Event('change', {bubbles: true})); select.dispatchEvent(new Event('input', {bubbles: true})); syncTrigger(); });
            item.append(input, text); return item;
          }
          const item = document.createElement('button'); item.type = 'button'; item.className = 'report-chart-preview-select-option'; item.textContent = option.textContent; item.setAttribute('aria-selected', String(option.selected));
          item.addEventListener('click', () => { select.value = option.value; select.dispatchEvent(new Event('change', {bubbles: true})); select.dispatchEvent(new Event('input', {bubbles: true})); syncTrigger(); closeMenu(); });
          return item;
        }));
        if (!menuOptions.childElementCount) { const empty = document.createElement('p'); empty.className = 'report-chart-preview-select-empty'; empty.textContent = 'No matching values'; menuOptions.append(empty); }
      };
      if (select.multiple) {
        const actions = document.createElement('div'); actions.className = 'report-chart-preview-select-actions';
        const toggleAll = document.createElement('button'); toggleAll.type = 'button'; toggleAll.textContent = 'Select all / none';
        toggleAll.addEventListener('click', () => { const selectable = Array.from(select.options).filter((option) => !option.disabled); const selectAll = selectable.some((option) => !option.selected); selectable.forEach((option) => { option.selected = selectAll; }); select.dataset.previewSelectionOrder = JSON.stringify(selectAll ? selectable.map((option) => option.value) : []); select.dispatchEvent(new Event('change', {bubbles: true})); select.dispatchEvent(new Event('input', {bubbles: true})); syncTrigger(); renderOptions(); });
        actions.append(toggleAll); menu.append(search, actions, menuOptions);
      } else menu.append(search, menuOptions);
      search.addEventListener('input', renderOptions);
      const toggleMenu = () => {
        if (activeMenu === menu) { closeMenu(); return; }
        closeMenu(); renderOptions();
        // Some hosts use a backdrop that creates a new fixed-positioning
        // context. Each caller can therefore choose the visible dialog layer
        // that owns its popup; the template editor deliberately uses body.
        activeMenuHome = menu.parentNode;
        activeMenuNextSibling = menu.nextSibling;
        (options.menuContainer || document.body).append(menu);
        menu.hidden = false; activeMenu = menu; activeMenuTrigger = trigger; trigger.setAttribute('aria-expanded', 'true');
        const bounds = trigger.getBoundingClientRect(); menu.style.left = `${Math.max(8, Math.min(bounds.left, window.innerWidth - 380))}px`; menu.style.top = `${Math.min(bounds.bottom + 4, window.innerHeight - 310)}px`; search.focus();
      };
      trigger.addEventListener('click', toggleMenu);
      trigger.addEventListener('keydown', (event) => { if (['Enter', ' ', 'ArrowDown'].includes(event.key)) { event.preventDefault(); toggleMenu(); } });
      shell.addEventListener('mouseenter', () => { if (closeTimer) window.clearTimeout(closeTimer); });
      shell.addEventListener('mouseleave', () => { if (closeTimer) window.clearTimeout(closeTimer); closeTimer = window.setTimeout(() => { if (activeMenu === menu) closeMenu(); }, 550); });
      menu.addEventListener('mouseenter', () => { if (closeTimer) window.clearTimeout(closeTimer); });
      menu.addEventListener('mouseleave', () => { if (closeTimer) window.clearTimeout(closeTimer); closeTimer = window.setTimeout(() => { if (activeMenu === menu) closeMenu(); }, 550); });
      select.classList.add('report-chart-preview-select-native'); select.after(shell); shell.append(trigger, menu); select.addEventListener('input', syncTrigger); select.addEventListener('change', syncTrigger); select.addEventListener('preview-selection-change', syncTrigger); syncTrigger();
    });
  };
  document.addEventListener('click', (event) => {
    if (activeMenu && !activeMenu.contains(event.target) && !activeMenuTrigger?.closest('.report-chart-preview-select')?.contains(event.target)) closeMenu();
  });
  fieldsElement.replaceChildren(...fields.map(([key, label]) => {
    const field = document.createElement('label'); field.dataset.previewField = key; field.textContent = label;
    if (options.textFields?.[key] || key === 'axis_x_range' || key === 'axis_y_range') {
      const control = document.createElement('input');
      control.type = 'text'; control.name = key; control.value = definition[key] || ''; control.setAttribute('aria-label', label);
      field.append(control); return field;
    }
    if (key === 'filters') {
      const hidden = document.createElement('input'); hidden.type = 'hidden'; hidden.name = 'filters';
      const builder = document.createElement('div'); builder.className = 'report-chart-filter-builder';
      const conditions = document.createElement('div'); conditions.className = 'report-chart-filter-conditions';
      const parsedField = document.createElement('input'); parsedField.type = 'text'; parsedField.className = 'report-chart-preview-parsed'; parsedField.readOnly = true; parsedField.placeholder = 'No filters applied'; parsedField.setAttribute('aria-label', 'Applied filters');
      const sync = () => { hidden.value = Array.from(conditions.children).map((row) => { const [column, operator] = row.querySelectorAll('select'); const value = row.querySelector('[data-report-chart-filter-value]'); const rawValue = value?.value.trim(); const parserValue = ['IN', 'NOT IN'].includes(operator?.value) && rawValue && !/^\(.*\)$/.test(rawValue) ? `(${rawValue})` : rawValue; return column?.value && operator?.value && parserValue ? `${column.value} ${operator.value} ${parserValue}` : ''; }).filter(Boolean).join('; '); parsedField.value = hidden.value; hidden.dispatchEvent(new Event('input')); };
      const addCondition = (condition = {}) => {
        const row = document.createElement('div'); row.className = 'report-chart-filter-condition';
        const column = document.createElement('select'); column.add(new Option('Column…', '')); column.dataset.reportChartFilterSelect = ''; column.setAttribute('aria-label', 'Filter column');
        const filterColumns = Array.from(new Set([condition.column || '', ...columnsFor(definition.cdr_source)].filter(Boolean)));
        const selectedColumn = matchingPreviewValue(condition.column, filterColumns);
        filterColumns.forEach((value) => column.add(new Option(value, value, false, value === selectedColumn)));
        const operator = document.createElement('select'); operator.dataset.reportChartFilterSelect = ''; operator.setAttribute('aria-label', 'Filter operator'); ['=', '!=', 'CONTAINS', 'NOT CONTAINS', 'IN', 'NOT IN', '>=', '<=', '>', '<'].forEach((value) => operator.add(new Option(value, value, false, value === condition.operator)));
        const value = document.createElement('input'); value.type = 'text'; value.dataset.reportChartFilterValue = ''; value.placeholder = 'Value';
        // Preserve both the attribute and live property. Some browsers reset
        // the live value while the nearby custom select controls are mounted.
        const filterValue = String(condition.value ?? '');
        value.defaultValue = filterValue; value.value = filterValue; value.setAttribute('value', filterValue);
        const remove = document.createElement('button'); remove.type = 'button'; remove.textContent = '−'; remove.title = 'Remove condition'; remove.addEventListener('click', () => { row.remove(); sync(); });
        [column, operator, value].forEach((input) => { input.addEventListener('input', sync); input.addEventListener('change', sync); }); row.append(column, operator, value, remove); conditions.append(row); setupSelects(row);
        value.value = filterValue;
      };
      const parsed = String(definition.filters || '').split(';').map((item) => item.trim()).filter(Boolean).map((item) => { const match = item.match(/^(.+?)\s+(NOT\s+CONTAINS|NOT\s+IN|CONTAINS|IN|>=|<=|!=|=|>|<)\s+(.+)$/i); return match ? {column: match[1].trim(), operator: match[2].toUpperCase(), value: match[3].trim()} : {}; });
      (parsed.length ? parsed : [{}]).forEach(addCondition);
      const add = document.createElement('button'); add.type = 'button'; add.className = 'report-chart-filter-add'; add.textContent = '+ Add condition'; add.addEventListener('click', () => addCondition());
      builder.append(conditions, add); field.append(hidden, builder, parsedField);
      // The initial definition is authoritative. Do not derive it from the
      // just-created controls before their custom select widgets have settled.
      hidden.value = String(definition.filters || ''); parsedField.value = hidden.value;
      return field;
    }
    if (key === 'label_format' || key === 'legend_format') {
      const control = document.createElement('input');
      control.type = 'hidden'; control.name = key; control.value = String(definition[key] || '');
      const opener = document.createElement('button'); opener.type = 'button'; opener.className = 'report-chart-label-format-trigger';
      const assistance = document.createElement('fieldset'); assistance.className = 'report-chart-label-format-assistance'; assistance.hidden = true;
      const assistanceId = `preview-${key.replace('_', '-')}-assistance`;
      assistance.id = assistanceId;
      opener.setAttribute('aria-controls', assistanceId);
      opener.setAttribute('aria-expanded', 'false');
      const legend = document.createElement('legend'); legend.textContent = key === 'legend_format' ? 'Legend format' : 'Label format';
      const color = document.createElement('input'); color.type = 'color'; color.value = '#FFFFFF'; color.setAttribute('aria-label', 'Label format color');
      const colorValue = document.createElement('output');
      const colorRow = document.createElement('span'); colorRow.className = 'catalogue-label-format-colour-row'; colorRow.append(color, colorValue);
      const colorLabel = document.createElement('label'); colorLabel.textContent = 'Color'; colorLabel.append(colorRow);
      const fontChoice = document.createElement('select'); ['Arial', 'Helvetica', 'Verdana', 'Tahoma', 'Georgia', 'Times New Roman', 'Courier New'].forEach((value) => fontChoice.add(new Option(value)));
      const fontLabel = document.createElement('label'); fontLabel.textContent = 'Font'; fontLabel.append(fontChoice);
      const sizeChoice = document.createElement('select'); ['Small', 'Medium', 'Large'].forEach((value) => sizeChoice.add(new Option(value)));
      const sizeLabel = document.createElement('label'); sizeLabel.textContent = 'Size'; sizeLabel.append(sizeChoice);
      const styles = document.createElement('div'); styles.className = 'catalogue-label-format-styles'; styles.setAttribute('role', 'group'); styles.setAttribute('aria-label', 'Text styles');
      const styleControls = {};
      ['Bold', 'Italic', 'Underline'].forEach((style) => {
        const choice = document.createElement('input'); choice.type = 'checkbox';
        const styleLabel = document.createElement('label'); const text = document.createElement('span'); text.textContent = style;
        styleLabel.append(choice, text); styles.append(styleLabel); styleControls[style] = choice;
      });
      const automatic = document.createElement('button'); automatic.type = 'button'; automatic.className = 'report-chart-label-format-automatic'; automatic.dataset.previewLabelFormatAutomatic = ''; if (key === 'legend_format') { delete automatic.dataset.previewLabelFormatAutomatic; automatic.dataset.previewLegendFormatAutomatic = ''; } automatic.textContent = 'Use automatic format';
      const parseTokens = () => {
        try { const parsed = JSON.parse(control.value || '[]'); return Array.isArray(parsed) ? parsed : []; } catch (_error) { return []; }
      };
      const hydrate = () => {
        const tokens = parseTokens(); const configured = tokens.length > 0;
        color.value = tokens.find((value) => /^#[0-9a-f]{6}$/i.test(value)) || '#FFFFFF';
        colorValue.textContent = color.value.toUpperCase();
        fontChoice.value = tokens.find((value) => Array.from(fontChoice.options).some((option) => option.value === value)) || 'Arial';
        sizeChoice.value = tokens.find((value) => ['Small', 'Medium', 'Large'].includes(value)) || 'Medium';
        Object.entries(styleControls).forEach(([style, choice]) => { choice.checked = tokens.includes(style); });
        opener.textContent = configured ? [color.value.toUpperCase(), fontChoice.value, sizeChoice.value, ...Object.entries(styleControls).filter(([, choice]) => choice.checked).map(([style]) => style)].join(' · ') : 'Automatic format';
      };
      const applyFormat = () => {
        control.value = JSON.stringify([color.value.toUpperCase(), fontChoice.value, sizeChoice.value, ...Object.entries(styleControls).filter(([, choice]) => choice.checked).map(([style]) => style)]);
        hydrate(); control.dispatchEvent(new Event('input'));
      };
      [color, fontChoice, sizeChoice, ...Object.values(styleControls)].forEach((choice) => choice.addEventListener('input', applyFormat));
      automatic.addEventListener('click', () => { control.value = ''; hydrate(); control.dispatchEvent(new Event('input')); });
      const toggleAssistance = () => {
        assistance.hidden = !assistance.hidden;
        opener.setAttribute('aria-expanded', String(!assistance.hidden));
        if (!assistance.hidden) color.focus();
      };
      opener.addEventListener('click', toggleAssistance);
      if (options.formatPanelToggleOnFieldClick) {
        field.classList.add('report-chart-label-format-field-toggle');
        field.title = 'Click the field heading to expand or collapse the format controls.';
        field.addEventListener('click', (event) => {
          if (event.target === field) toggleAssistance();
        });
      }
      assistance.append(legend, colorLabel, fontLabel, sizeLabel, styles, automatic);
      field.append(control, opener, assistance); hydrate(); return field;
    }
    const control = document.createElement('select');
    if (key === 'chart_type') (options.chartTypes || []).forEach((value) => control.add(new Option(value, value, false, normalisePreviewValue(value) === normalisePreviewValue(definition[key]))));
    else if (key === 'cdr_source') (options.cdrSources || ['CDR-Data', 'CDR-Voice', 'CDR-Speech', 'CDR-All']).forEach((value) => control.add(new Option(value, value, false, sourceKey(value) === sourceKey(definition[key]))));
    else if (key === 'dataset_ids') {
      control.multiple = true;
      const selected = new Set(Array.isArray(definition[key]) ? definition[key].map(String) : String(definition[key] || '').split(',').map((value) => value.trim()).filter(Boolean));
      (options.datasetsBySource?.[sourceKey(definition.cdr_source)] || []).forEach((dataset) => control.add(new Option(dataset.label, String(dataset.value), false, selected.has(String(dataset.value)))));
    }
    else if (key === 'legend_position') (options.legendPositions || ['', 'Top', 'Bottom', 'Left', 'Right']).forEach((value) => control.add(new Option(value || 'No legend position', value, false, normalisePreviewValue(value) === normalisePreviewValue(definition[key]))));
    else if (key === 'label_position') (options.labelPositions || ['', 'None', 'Top', 'Up', 'Middle', 'Down']).forEach((value) => control.add(new Option(value || 'Automatic', value, false, normalisePreviewValue(value) === normalisePreviewValue(definition[key]))));
    else if (key === 'exclude_null_empty' || key === 'exclude_zero') {
      const enabled = definition[key] === true || ['yes', 'true', '1'].includes(String(definition[key] || '').trim().toLocaleLowerCase());
      const keepLabel = key === 'exclude_null_empty' ? 'Keep null/empty values' : 'Keep zero values';
      control.add(new Option(keepLabel, '', false, !enabled));
      control.add(new Option('Yes', 'Yes', false, enabled));
    }
    else {
      const available = columnsFor(definition.cdr_source);
      const definitionValue = key === 'kpi' ? kpiDefinition.field : definition[key];
      const configuredValues = multiFields.has(key)
        ? Array.from(valuesFor(definitionValue, key))
        : [String(definitionValue || '').trim()].filter(Boolean);
      const selected = new Set(configuredValues.map((value) => matchingPreviewValue(value, available)));
      if (multiFields.has(key)) control.multiple = true; else control.add(new Option('Choose a field…', ''));
      Array.from(new Set([...selected, ...available])).filter(Boolean).forEach((value) => control.add(new Option(value, value, false, selected.has(value))));
    }
    // Explicit assignment is needed after dynamic menu reconstruction: a
    // browser can otherwise retain the blank placeholder selected even when
    // the option was initially marked selected by the constructor.
    if (control.multiple) {
      const requested = key === 'dataset_ids'
        ? new Set(Array.isArray(definition[key]) ? definition[key].map(String) : String(definition[key] || '').split(',').map((value) => value.trim()).filter(Boolean))
        : valuesFor(definition[key], key);
      Array.from(control.options || []).forEach((option) => {
        option.selected = Array.from(requested).some((value) => normalisePreviewValue(value) === normalisePreviewValue(option.value));
      });
    } else {
      const definitionValue = key === 'kpi' ? kpiDefinition.field : definition[key];
      const requested = key === 'cdr_source' ? sourceKey(definitionValue) : normalisePreviewValue(definitionValue);
      const matching = Array.from(control.options || []).find((option) => (
        key === 'cdr_source' ? sourceKey(option.value) === requested : normalisePreviewValue(option.value) === requested
      ));
      if (matching) control.value = matching.value;
    }
    if (control.multiple) {
      const requestedOrder = key === 'dataset_ids'
        ? (Array.isArray(definition[key]) ? definition[key].map(String) : String(definition[key] || '').split(',').map((value) => value.trim()).filter(Boolean))
        : Array.from(valuesFor(definition[key], key));
      control.dataset.previewSelectionOrder = JSON.stringify(requestedOrder.map((value) => matchingPreviewValue(value, Array.from(control.options || []).map((option) => option.value))));
    }
    const definitionValue = key === 'kpi' ? kpiDefinition.field : definition[key];
    control.name = key; control.dataset.previewDisplay = String(definitionValue || ''); control.setAttribute('aria-label', label); field.append(control);
    if (key === 'kpi') {
      const operationLabel = document.createElement('span'); operationLabel.className = 'report-chart-preview-subfield-label'; operationLabel.textContent = 'KPI operation';
      const operation = document.createElement('select'); operation.dataset.previewKpiAggregation = ''; operation.setAttribute('aria-label', 'KPI operation');
      [
        ['', 'Chart default'], ['SUM', 'SUM'], ['COUNT', 'COUNT'], ['COUNTD', 'COUNTD'],
        ['AVERAGE', 'AVERAGE / MEAN'], ['MAX', 'MAX'], ['MIN', 'MIN'], ['MEDIAN', 'MEDIAN'],
      ].forEach(([value, text]) => operation.add(new Option(text, value, false, value === kpiDefinition.operation)));
      operation.value = kpiDefinition.operation;
      field.append(operationLabel, operation);
    }
    if (key === 'rows_split' || key === 'columns_split') {
      const parsed = document.createElement('input'); parsed.type = 'text'; parsed.className = 'report-chart-preview-parsed'; parsed.readOnly = !options.editableSplitInputs; parsed.dataset.previewGroupingText = ''; parsed.placeholder = `No ${label.toLowerCase()} selected`; parsed.setAttribute('aria-label', `Selected ${label.toLowerCase()}`);
      const syncParsed = () => { parsed.value = orderedSelectedValues(control).join(' × '); };
      control.addEventListener('input', syncParsed); control.addEventListener('change', syncParsed); syncParsed(); field.append(parsed);
      if (options.editableSplitInputs) parsed.addEventListener('input', () => {
        const requested = Array.from(valuesFor(parsed.value, key));
        const available = Array.from(control.options).map((option) => option.value);
        const selected = requested.map((value) => matchingPreviewValue(value, available));
        Array.from(control.options).forEach((option) => { option.selected = selected.includes(option.value); });
        control.dataset.previewSelectionOrder = JSON.stringify(selected);
        control.dataset.previewDisplay = parsed.value.trim();
        // Updating the native select must not emit its input event: that event
        // also normalizes the editable expression from selected options and
        // would erase text the user has just entered but has not completed.
        control.dispatchEvent(new Event('preview-selection-change'));
        options.onChange?.(currentDefinition());
      });
    }
    return field;
  }));
  const syncConditionalVisualControls = () => {
    const applicability = {
      axis_x_range: true,
      axis_y_range: true,
      label_position: true,
    };
    Object.entries(applicability).forEach(([name, enabled]) => {
      const control = fieldsElement.querySelector(`[name="${name}"]`);
      if (!control) return;
      if (!enabled) {
        control.value = '';
        control.dataset.previewDisplay = '';
      }
      control.disabled = !enabled;
      const field = control.closest('[data-preview-field]');
      field?.classList.toggle('is-inapplicable', !enabled);
      if (field) field.title = enabled ? '' : 'Not available for this chart type.';
      const trigger = control.nextElementSibling?.querySelector('.report-chart-preview-select-trigger');
      if (trigger) trigger.disabled = !enabled;
    });
  };
  syncConditionalVisualControls();
  setupSelects();
  syncConditionalVisualControls();
  fieldsElement.querySelector('[name="cdr_source"]')?.addEventListener('change', () => options.onSourceChange?.(currentDefinition()));
  fieldsElement.querySelectorAll('[name]').forEach((control) => control.addEventListener('input', () => {
    if (control.name === 'chart_type') syncConditionalVisualControls();
    options.onChange?.(currentDefinition());
  }));
  fieldsElement.querySelectorAll('select[name]').forEach((control) => control.addEventListener('change', () => {
    if (control.name === 'chart_type') syncConditionalVisualControls();
    options.onChange?.(currentDefinition());
  }));
  const kpiAggregation = fieldsElement.querySelector('[data-preview-kpi-aggregation]');
  kpiAggregation?.addEventListener('input', () => options.onChange?.(currentDefinition()));
  kpiAggregation?.addEventListener('change', () => options.onChange?.(currentDefinition()));
  return {definition: currentDefinition, close: closeMenu};
}

// Server-transfer dialogs are wider, and their counts and percentages never break across lines.
function setLoadingTransferCopy(text) {
  loadingOverlay?.querySelector('.loading-panel')?.classList.add('loading-panel-wide');
  if (loadingCopy) loadingCopy.textContent = String(text).replace(/(\d+) of (\d+)/g, '$1\u00a0of\u00a0$2').replace(/ — /g, '\u00a0—\u00a0');
}

function resetLoadingActions() {
  if (loadingCancel instanceof HTMLButtonElement) { loadingCancel.hidden = true; loadingCancel.onclick = null; loadingCancel.disabled = false; }
  if (loadingHide instanceof HTMLButtonElement) { loadingHide.hidden = true; loadingHide.onclick = null; }
}

function hideLoadingOverlay() {
  if (!loadingOverlay) return;
  loadingOverlay.hidden = true;
  loadingOverlay.querySelector('.loading-panel')?.classList.remove('loading-panel-wide');
  resetLoadingActions();
  document.body.classList.remove('loading-active');
}

function showLoadingOverlay(label, copy) {
  if (!loadingOverlay) return;
  loadingTitle.textContent = label || 'Processing request';
  loadingCopy.textContent = copy || 'Please wait while the workspace processes the selected dataset or updates the analysis.';
  loadingOverlay.querySelector('.loading-panel')?.classList.remove('loading-panel-wide');
  resetLoadingActions();
  if (loadingProgressBar instanceof HTMLElement) {
    loadingProgressBar.style.width = '45%';
    loadingProgressBar.style.animation = '';
  }
  loadingOverlay.hidden = false;
  document.body.classList.add('loading-active');
}

function setLoadingProgress(progress) {
  if (!(loadingProgressBar instanceof HTMLElement)) return;
  const numericProgress = Number(progress);
  if (!Number.isFinite(numericProgress) || numericProgress <= 0) {
    loadingProgressBar.style.width = '45%';
    loadingProgressBar.style.animation = '';
    return;
  }
  loadingProgressBar.style.width = `${Math.min(100, Math.max(0, numericProgress))}%`;
  loadingProgressBar.style.animation = 'none';
}

hideLoadingOverlay();
window.addEventListener('pageshow', hideLoadingOverlay);

function resolveDownloadFilename(response, fallbackName) {
  const disposition = response.headers.get('content-disposition') || '';
  const utf8Match = disposition.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
  if (utf8Match) {
    try {
      return decodeURIComponent(utf8Match[1]);
    } catch (_error) {
      return utf8Match[1];
    }
  }
  const match = disposition.match(/filename=\"?([^\";]+)\"?/i);
  return match ? match[1] : fallbackName;
}

async function submitDownloadForm(form) {
  showLoadingOverlay(form.dataset.loadingLabel, form.dataset.loadingCopy);
  try {
    const method = String(form.method || 'post').toUpperCase();
    const formData = new FormData(form);
    const requestUrl = method === 'GET'
      ? `${form.action}${form.action.includes('?') ? '&' : '?'}${new URLSearchParams(formData).toString()}`
      : form.action;
    const response = await fetch(requestUrl, method === 'GET' ? {
      method,
      credentials: 'same-origin',
    } : {
      method,
      body: formData,
      credentials: 'same-origin',
    });
    if (!response.ok) {
      hideLoadingOverlay();
      // The server explains the failure; the status alone does not tell what went wrong.
      const payload = await response.json().catch(() => ({}));
      const reason = typeof payload.detail === 'string' && payload.detail ? payload.detail : `The server answered with status ${response.status}.`;
      showInfoDialog(reason, {tone: 'error', title: 'The document could not be generated'});
      return;
    }
    const blob = await response.blob();
    const fallbackName = form.action.includes('/import-export/export')
      ? 'drivetest-analyzer-export.zip'
      : (form.action.includes('/powerpoint') ? 'report.pptx' : 'report.docx');
    const filename = resolveDownloadFilename(response, fallbackName);
    const blobUrl = window.URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = blobUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => window.URL.revokeObjectURL(blobUrl), 1000);
  } catch (_error) {
    alert('Download failed. Please try again.');
  } finally {
    hideLoadingOverlay();
  }
}

if (window.location.pathname === '/datasets-analysis') {
  const params = new URLSearchParams(window.location.search);
  if (params.get('dataset_id')) {
    persistActiveDatasetState(params);
  }
}

if (window.location.pathname === '/workspace') {
  const params = new URLSearchParams(window.location.search);
  if (params.get('dataset_id')) {
    persistActiveDatasetState(params);
  } else {
    const activeDataset = restoreActiveDatasetState();
    if (activeDataset?.dataset_id) {
      params.set('dataset_id', activeDataset.dataset_id);
      if (activeDataset.input_kind) {
        params.set('input_kind', activeDataset.input_kind);
      }
      replaceLocation(`/workspace?${params.toString()}`);
    }
  }
}

// Every single <select> of the application opens the application's own list below the field instead of the browser's
// (which macOS opens over the field). The select stays the field, with its look, value, events and disabled state, so
// the modules need nothing: its list is built from its options each time it opens. Phones keep their own pickers, and
// a select (or an element around it) with data-native-select keeps the browser's list; with data-menu-fit, its list is
// as wide as its longest option.
function setupNativeSelectMenus() {
  if (document.documentElement.dataset.nativeSelectMenus === '1') return;
  document.documentElement.dataset.nativeSelectMenus = '1';
  if (!window.matchMedia?.('(pointer: fine)').matches) return;
  const SEARCH_FROM = 12;
  let current = null;
  // A select of a disabled fieldset (a configuration the role cannot change) does not open either.
  const handled = (select) => select instanceof HTMLSelectElement && !select.multiple && select.size <= 1 && !select.matches(':disabled')
    && !select.closest('[data-native-select]');
  const optionText = (option) => (option.label || option.textContent || option.value || '').trim();

  const close = ({focus = true} = {}) => {
    if (!current) return;
    const {select, menu} = current;
    current = null;
    menu.remove();
    select.removeAttribute('aria-expanded');
    if (focus && select.isConnected) select.focus({preventScroll: true});
  };

  const choose = (option) => {
    if (!current || !option || option.disabled) return;
    const {select} = current;
    close();
    if (option.selected) return;
    option.selected = true;
    select.dispatchEvent(new Event('input', {bubbles: true}));
    select.dispatchEvent(new Event('change', {bubbles: true}));
  };

  const visibleItems = () => (current ? current.items.filter((item) => !item.hidden && item.getAttribute('aria-disabled') !== 'true') : []);
  const activate = (item, {scroll = true} = {}) => {
    if (!current || !item) return;
    current.items.forEach((entry) => entry.classList.toggle('is-active', entry === item));
    current.active = item;
    current.menu.setAttribute('aria-activedescendant', item.id);
    if (scroll) item.scrollIntoView({block: 'nearest'});
  };
  const move = (step) => {
    const items = visibleItems();
    if (!items.length) return;
    const index = items.indexOf(current.active);
    activate(items[Math.max(0, Math.min(items.length - 1, index < 0 ? 0 : index + step))]);
  };

  const place = () => {
    if (!current) return;
    const {select, menu} = current;
    const rect = select.getBoundingClientRect();
    if (!select.isConnected || rect.bottom < 0 || rect.top > window.innerHeight) { close({focus: false}); return; }
    const gap = 6, margin = 8;
    const below = window.innerHeight - rect.bottom - gap - margin;
    const above = rect.top - gap - margin;
    const upwards = below < 180 && above > below;
    menu.style.minWidth = `${Math.round(rect.width)}px`;
    menu.style.maxHeight = `${Math.max(120, Math.min(480, upwards ? above : below))}px`;
    menu.style.top = upwards ? '' : `${Math.round(rect.bottom + gap)}px`;
    menu.style.bottom = upwards ? `${Math.round(window.innerHeight - rect.top + gap)}px` : '';
    const width = menu.getBoundingClientRect().width;
    menu.style.left = `${Math.round(Math.max(margin, Math.min(rect.left, window.innerWidth - width - margin)))}px`;
  };

  const open = (select) => {
    close({focus: false});
    const menu = document.createElement('div');
    menu.className = 'native-select-menu';
    if (select.closest('[data-menu-fit]')) menu.classList.add('is-fit');
    menu.setAttribute('role', 'listbox');
    menu.tabIndex = -1;
    const label = select.getAttribute('aria-label') || select.labels?.[0]?.textContent?.trim() || '';
    if (label) menu.setAttribute('aria-label', label);
    const items = [];
    const groups = [];
    const addOption = (option, group = null) => {
      if (option.hidden) return;
      const item = document.createElement('div');
      item.className = 'native-select-option';
      item.id = `native-select-option-${items.length}-${Math.random().toString(36).slice(2, 8)}`;
      item.setAttribute('role', 'option');
      item.setAttribute('aria-selected', String(option.selected));
      if (option.disabled || group?.disabled) item.setAttribute('aria-disabled', 'true');
      item.textContent = optionText(option) || ' ';
      // A tag beside the value (data-tag, coloured by data-tag-class), and its own explanation on hover (title).
      if (option.dataset.tag) {
        const tag = document.createElement('span');
        tag.className = `native-select-option-tag ${option.dataset.tagClass || ''}`.trim();
        tag.textContent = option.dataset.tag;
        item.append(tag);
      }
      item.title = option.title || optionText(option);
      item.nativeOption = option;
      item.groupLabel = group ? groups.at(-1) : null;
      items.push(item);
      menu.appendChild(item);
    };
    const options = [...select.options].filter((option) => !option.hidden);
    let search = null;
    if (options.length >= SEARCH_FROM) {
      search = document.createElement('input');
      search.type = 'search';
      search.className = 'native-select-search';
      search.placeholder = 'Filter values…';
      search.setAttribute('aria-label', 'Filter values');
      window.markSearchNotCredential(search);
      menu.appendChild(search);
    }
    for (const child of select.children) {
      if (child instanceof HTMLOptGroupElement) {
        if (child.hidden) continue;
        const heading = document.createElement('div');
        heading.className = 'native-select-group';
        // A group with data-divider-before starts below a line (such as the operators after the Focus ones).
        if (child.dataset.dividerBefore === 'true') heading.classList.add('is-divided');
        heading.textContent = child.label;
        groups.push(heading);
        menu.appendChild(heading);
        [...child.children].forEach((option) => option instanceof HTMLOptionElement && addOption(option, child));
      } else if (child instanceof HTMLOptionElement) {
        addOption(child);
      }
    }
    // Inside an open modal dialog the list opens in it (the rest of the page is inert under it).
    const host = [...document.querySelectorAll('dialog[open]')].reverse().find((dialog) => dialog.contains(select)) || document.body;
    host.appendChild(menu);
    current = {select, menu, items, active: null, search, typed: '', typedAt: 0};
    select.setAttribute('aria-expanded', 'true');
    place();
    activate(items.find((item) => item.nativeOption.selected) || visibleItems()[0], {scroll: false});
    current.active?.scrollIntoView({block: 'nearest'});
    if (search) {
      search.addEventListener('input', () => {
        const query = search.value.trim().toLocaleLowerCase();
        items.forEach((item) => { item.hidden = Boolean(query) && !item.textContent.toLocaleLowerCase().includes(query); });
        groups.forEach((heading) => { heading.hidden = !items.some((item) => item.groupLabel === heading && !item.hidden); });
        if (current?.active?.hidden || !current?.active) activate(visibleItems()[0]);
      });
      search.focus({preventScroll: true});
    } else {
      menu.focus({preventScroll: true});
    }
    menu.addEventListener('mousedown', (event) => { if (event.target !== search) event.preventDefault(); });
    menu.addEventListener('mousemove', (event) => {
      const item = event.target.closest?.('.native-select-option');
      if (item && item !== current?.active && item.getAttribute('aria-disabled') !== 'true') activate(item, {scroll: false});
    });
    menu.addEventListener('click', (event) => {
      const item = event.target.closest?.('.native-select-option');
      if (item) choose(item.nativeOption);
    });
    menu.addEventListener('keydown', (event) => {
      if (!current) return;
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); move(event.key === 'ArrowDown' ? 1 : -1); return; }
      if (event.key === 'Home' || event.key === 'End') {
        if (event.target === search) return;
        event.preventDefault();
        const visible = visibleItems();
        activate(event.key === 'Home' ? visible[0] : visible.at(-1));
        return;
      }
      if (event.key === 'Enter') { event.preventDefault(); choose(current.active?.nativeOption); return; }
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); return; }
      if (event.key === 'Tab') { event.preventDefault(); close(); return; }
      if (!search && event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
        // Typing jumps to the first value that starts with what was typed.
        const now = Date.now();
        current.typed = (now - current.typedAt < 800 ? current.typed : '') + event.key.toLocaleLowerCase();
        current.typedAt = now;
        const match = visibleItems().find((item) => item.textContent.trim().toLocaleLowerCase().startsWith(current.typed));
        if (match) activate(match);
      }
    });
  };

  document.addEventListener('mousedown', (event) => {
    const select = event.target instanceof Element ? event.target.closest('select') : null;
    if (current && !current.menu.contains(event.target) && select !== current.select) close({focus: false});
    if (event.button !== 0 || !handled(select)) return;
    event.preventDefault();
    if (current?.select === select) { close(); return; }
    select.focus({preventScroll: true});
    open(select);
  }, true);
  document.addEventListener('keydown', (event) => {
    const select = event.target;
    if (!handled(select) || current?.select === select) return;
    const opens = [' ', 'Enter', 'ArrowDown', 'ArrowUp', 'F4'].includes(event.key) && !event.ctrlKey && !event.metaKey;
    if (!opens) return;
    event.preventDefault();
    open(select);
  }, true);
  window.addEventListener('scroll', (event) => {
    if (current && !current.menu.contains(event.target)) place();
  }, true);
  window.addEventListener('resize', () => close({focus: false}));
  window.addEventListener('blur', () => close({focus: false}));
}

// The lists of the application's own dropdowns are as wide as their values (each on one line): one that would leave
// the screen on the right opens towards the left, whichever component shows it. One that would then leave it on the
// left (a field of the left column of a phone screen, with a list wider than the field) moves back inside the screen.
function setupDropdownAlignment() {
  const lists = '.multiselect-menu, .searchable-select-menu, .workspace-user-picker-menu';
  const margin = 8;
  const align = (menu) => {
    menu.classList.remove('aligns-right');
    menu.style.removeProperty('translate');
    if (menu.hidden || !menu.isConnected) return;
    let bounds = menu.getBoundingClientRect();
    if (!bounds.width) return;
    if (bounds.right > window.innerWidth - margin) {
      menu.classList.add('aligns-right');
      bounds = menu.getBoundingClientRect();
    }
    if (bounds.left < margin) menu.style.translate = `${Math.ceil(margin - bounds.left)}px 0`;
  };
  new MutationObserver((records) => {
    for (const {target} of records) {
      if (!(target instanceof Element)) continue;
      if (target.matches(lists)) align(target);
      else if (target.matches('details[open]')) target.querySelectorAll(':scope > .workspace-user-picker-menu').forEach(align);
    }
  }).observe(document.documentElement, {attributes: true, attributeFilter: ['hidden', 'open'], subtree: true});
}

// The tabs of the modules stay at the top of the screen while a page scrolls (sticky, app.css): --module-tabs-offset,
// the height they cover, keeps the bars and panels that stick to the top of the page below them. The application bar
// stays above them too (has-sticky-header) while both take no more than half of the screen, both where they stand at
// the top of the page so that neither moves when the page scrolls; otherwise only the tabs stay, and tabs that would take
// more than a third of a small screen do not stay either. On small screens the bar of the menu stands in for the tabs
// (app.css).
function moduleTabsOffset() {
  return parseFloat(document.documentElement.style.getPropertyValue('--module-tabs-offset')) || 0;
}
function setupStickyModuleTabs() {
  const tabs = document.querySelector('main > .module-tabs');
  if (!tabs) return;
  const menuBar = document.querySelector('main > .mobile-menu-bar');
  const header = document.querySelector('.shell > .topbar');
  const root = document.documentElement;
  let frame = 0;
  const shown = () => (menuBar && getComputedStyle(menuBar).display !== 'none' ? menuBar : tabs);
  const measure = () => {
    const bar = shown();
    const height = Math.ceil(bar.getBoundingClientRect().height);
    // Where the bar and the tabs stand at the top of the page, from the shell and main, which do not stick.
    const pageTop = (element, child) => element.getBoundingClientRect().top + window.scrollY
      + parseFloat(getComputedStyle(element).paddingTop) + parseFloat(getComputedStyle(child).marginTop);
    const headerTop = header ? Math.max(0, pageTop(header.parentElement, header)) : 0;
    const barTop = header ? Math.max(0, pageTop(bar.parentElement, bar)) : 0;
    const third = window.innerHeight / 3;
    // (Half: a bar of two lines above two rows of tabs stays in sight on a laptop too.)
    const withHeader = header !== null && barTop + height <= window.innerHeight / 2;
    const tall = !withHeader && height > third;
    const top = withHeader ? barTop : 0;
    root.classList.toggle('has-sticky-header', withHeader);
    root.style.setProperty('--sticky-header-top', `${headerTop}px`);
    root.style.setProperty('--module-tabs-top', `${top}px`);
    bar.classList.toggle('is-tall', tall);
    root.style.setProperty('--module-tabs-offset', `${tall ? 0 : top + height}px`);
  };
  const sync = () => {
    frame = 0;
    const bar = shown();
    const top = parseFloat(root.style.getPropertyValue('--module-tabs-top')) || 0;
    bar.classList.toggle('is-stuck', !bar.classList.contains('is-tall') && window.scrollY > 0 && bar.getBoundingClientRect().top <= top + 0.5);
  };
  window.addEventListener('scroll', () => { if (!frame) frame = window.requestAnimationFrame(sync); }, {passive: true});
  window.addEventListener('resize', () => { measure(); sync(); });
  if (typeof ResizeObserver === 'function') [tabs, menuBar, header].filter(Boolean).forEach((bar) => new ResizeObserver(() => { measure(); sync(); }).observe(bar));
  measure();
  sync();
}

// Small screens: the bar at the top of the page shows the module open and opens the menu, the tree of Modules & Sections
// on the whole screen (base.html). The menu closes with its button, Escape, a link or About, and when the screen grows.
const MOBILE_MENU_SCREENS = '(max-width: 640px), (orientation: landscape) and (max-width: 1024px) and (max-height: 600px)';
function setupMobileMenu() {
  const bar = document.querySelector('[data-mobile-menu-bar]');
  const menu = document.querySelector('[data-mobile-menu]');
  if (!bar || !menu || menu.dataset.ready === '1') return;
  menu.dataset.ready = '1';
  const toggle = bar.querySelector('[data-mobile-menu-toggle]');
  const close = menu.querySelector('[data-mobile-menu-close]');
  if (!(toggle instanceof HTMLButtonElement) || !(close instanceof HTMLButtonElement)) return;

  // The colours of the module open: those of its tab, or of the theme of Modules & Sections in the other pages.
  const drawer = document.getElementById('page-panel-navigator');
  menu.dataset.theme = drawer?.dataset.theme || 'utility';
  const activeTab = document.querySelector('.module-tabs .module-tab.active');
  const accent = (activeTab && getComputedStyle(activeTab).getPropertyValue('--tab-accent').trim())
    || (drawer && getComputedStyle(drawer).getPropertyValue('--panel-nav-border').trim());
  if (accent) [bar, menu].forEach((element) => element.style.setProperty('--mobile-menu-accent', accent));
  const active = menu.querySelector('.module-navigator-category a.is-active');
  if (active) {
    const label = document.createElement('span');
    label.textContent = active.textContent.trim();
    const icon = active.querySelector('svg')?.cloneNode(true);
    bar.querySelector('[data-mobile-menu-current]')?.replaceChildren(...(icon ? [icon] : []), label);
  }

  // With the bar at the bottom, the menu ends above it and its Menu button, which shows × while it is open, closes it.
  const bottomNav = document.querySelector('[data-mobile-bottom-nav]');
  const menuButton = () => bottomNav?.querySelector('.mobile-bottom-nav-menu') || null;
  const setOpen = (open) => {
    menu.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
    const button = menuButton();
    if (button) {
      button.setAttribute('aria-expanded', String(open));
      button.querySelector('path')?.setAttribute('d', open ? 'M6 6l12 12M18 6 6 18' : 'M4 7h16M4 12h16M4 17h16');
      button.querySelector('span').textContent = open ? 'Close' : 'Menu';
    }
    document.documentElement.classList.toggle('has-mobile-menu-open', open);
    if (open) close.focus();
  };
  const opener = () => (menuButton()?.getClientRects().length ? menuButton() : toggle);

  // The bar at the bottom (base.html draws it: every main module the user can open, then Config or Help and the menu
  // last). Builders and Config open a small list of their pages above it, one at a time: a tap outside, Escape or the
  // button closes it; Menu opens and closes the menu.
  if (bottomNav) {
    // A module (or a page of Builders or Config) opened from the bar opens where it was left: the mark is read by the page
    // (base.html, window.pageReopened). The page being shown goes back to its top instead.
    const openFromBar = (event, link) => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const url = new URL(link.href, window.location.href);
      if (url.pathname === window.location.pathname) {
        event.preventDefault();
        closeSheets();
        if (window.location.hash) window.history.replaceState(window.history.state, '', `${window.location.pathname}${window.location.search}`);
        window.scrollTo({top: 0, behavior: 'smooth'});
        return;
      }
      try {
        window.sessionStorage.setItem('drivetest-analyzer:reopen', JSON.stringify({path: url.pathname, at: Date.now()}));
      } catch (_error) {
        // Optional: the module opens at its top.
      }
      // The module shows at once that it opens, while its page comes (a slow network, a heavy page): app.css.
      link.classList.add('is-opening');
      link.setAttribute('aria-busy', 'true');
      document.documentElement.classList.add('is-navigating');
    };
    // (A page shown again from the history of the browser opens nothing.)
    window.addEventListener('pageshow', () => {
      document.documentElement.classList.remove('is-navigating');
      bottomNav.querySelectorAll('.is-opening').forEach((item) => {
        item.classList.remove('is-opening');
        item.removeAttribute('aria-busy');
      });
    });
    bottomNav.addEventListener('click', (event) => {
      const link = event.target instanceof Element ? event.target.closest('a[href]') : null;
      if (link) openFromBar(event, link);
    });
    const sheets = [];
    const closeSheets = (except = null) => sheets.forEach(({sheet, button}) => {
      if (sheet === except || sheet.hidden) return;
      sheet.hidden = true;
      button.setAttribute('aria-expanded', 'false');
    });
    const withSheet = (button, pages) => {
      if (!button || !pages.length) return;
      button.setAttribute('aria-haspopup', 'true');
      button.setAttribute('aria-expanded', 'false');
      const sheet = document.createElement('nav');
      sheet.className = 'mobile-bottom-nav-sheet';
      sheet.hidden = true;
      sheet.setAttribute('aria-label', button.title);
      const accentColour = button.style.getPropertyValue('--tab-accent');
      if (accentColour) sheet.style.setProperty('--tab-accent', accentColour);
      sheet.append(...pages.map((page) => {
        const link = document.createElement('a');
        // The page itself (without #top): another page opens where it was left, the one shown goes to its top.
        link.href = new URL(page.getAttribute('href'), window.location.href).pathname;
        link.addEventListener('click', (event) => openFromBar(event, link));
        if (page.classList.contains('is-active')) link.classList.add('is-active');
        const icon = page.querySelector('svg')?.cloneNode(true);
        icon?.removeAttribute('class');
        const name = document.createElement('span');
        name.textContent = (page.querySelector('span') || page).textContent.trim();
        link.append(...(icon ? [icon] : []), name);
        return link;
      }));
      document.body.append(sheet);
      sheets.push({sheet, button});
      button.addEventListener('click', (event) => {
        event.stopPropagation();
        const open = sheet.hidden;
        closeSheets(sheet);
        if (open && !menu.hidden) setOpen(false);
        sheet.hidden = !open;
        button.setAttribute('aria-expanded', String(open));
      });
    };
    document.addEventListener('click', (event) => {
      sheets.forEach(({sheet}) => { if (!sheet.hidden && !sheet.contains(event.target)) closeSheets(); });
    });
    document.addEventListener('keydown', (event) => {
      const open = sheets.find(({sheet}) => !sheet.hidden);
      if (event.key === 'Escape' && open) { closeSheets(); open.button.focus(); }
    });
    // Builders: its builders (those of the menu of its tab).
    withSheet(bottomNav.querySelector('[data-bottom-nav-builders]'),
      [...document.querySelectorAll('[data-module-builders-options] .module-config-group > a[href]')]);
    // Config: the configuration pages of the user, as Administrative Modules lists them in the menu (Application Config
    // and Workspace Config, Administrator Config and Super Admin), each with the icon and the colour of its module.
    const administration = menu.querySelector('nav[aria-label="Administrative modules"]');
    withSheet(bottomNav.querySelector('[data-bottom-nav-config]'), administration
      ? [...administration.querySelectorAll(':scope > a[href], :scope > details > summary > a[href]')].filter((page) => page.getAttribute('href') !== '/app-logs')
      : []);
    menuButton()?.addEventListener('click', (event) => {
      event.stopPropagation();
      closeSheets();
      setOpen(menu.hidden);
      if (menu.hidden) menuButton().focus();
    });
    // A label longer than its button (AI Assistant, Workspace) takes a smaller letter until it fits, instead of being cut.
    const fitLabels = () => bottomNav.querySelectorAll(':scope :is(a, button) > span').forEach((label) => {
      label.style.removeProperty('font-size');
      if (!label.getClientRects().length) return;
      let size = parseFloat(getComputedStyle(label).fontSize);
      while (label.scrollWidth > label.clientWidth + 0.5 && size > 8.5) {
        size = Math.max(8.5, Math.min(size - 0.2, Math.floor(size * label.clientWidth / label.scrollWidth * 10) / 10));
        label.style.fontSize = `${size}px`;
      }
    });
    fitLabels();
    window.addEventListener('resize', fitLabels);
    // When the modules do not fit in one row (base.html), every page shows one row that scrolls sideways with Menu fixed
    // at its end; a swipe up on the bar, or a tap on its handle, shows every module in rows, and a swipe down (or a tap)
    // returns to one row.
    const root = document.documentElement;
    const items = bottomNav.querySelector('[data-bottom-nav-items]');
    const handle = bottomNav.querySelector('[data-bottom-nav-handle]');
    if (items && handle) {
      const expanded = () => root.classList.contains('has-bottom-nav-expanded');
      // The side where more modules wait fades (app.css).
      const edges = () => {
        const row = !expanded();
        items.classList.toggle('has-more-before', row && items.scrollLeft > 2);
        items.classList.toggle('has-more-after', row && items.scrollLeft + items.clientWidth < items.scrollWidth - 2);
      };
      // In one row, the module open is in sight.
      const showOpen = () => {
        const open = items.querySelector('.is-active');
        if (!open || expanded()) return;
        items.scrollLeft = Math.max(0, open.offsetLeft - items.offsetLeft - (items.clientWidth - open.offsetWidth) / 2);
      };
      const setExpanded = (value) => {
        root.classList.toggle('has-bottom-nav-expanded', value);
        handle.setAttribute('aria-expanded', String(value));
        handle.setAttribute('aria-label', value ? 'Show the modules in one row' : 'Show every module');
        showOpen();
        edges();
      };
      setExpanded(false);
      items.addEventListener('scroll', edges, {passive: true});
      window.addEventListener('resize', edges);
      handle.addEventListener('click', (event) => {
        event.stopPropagation();
        closeSheets();
        setExpanded(!expanded());
      });
      // A vertical swipe anywhere on the bar: up shows every module, down one row, as soon as the finger has moved enough,
      // and the page does not scroll (iOS ignores touch-action, app.css); one that starts sideways scrolls the row, and the
      // tap that ends a swipe opens nothing.
      let gesture = null;
      let swipedAt = 0;
      bottomNav.addEventListener('touchstart', (event) => {
        const touch = event.touches.length === 1 ? event.touches[0] : null;
        gesture = touch ? {x: touch.clientX, y: touch.clientY, axis: '', done: false} : null;
      }, {passive: true});
      bottomNav.addEventListener('touchmove', (event) => {
        const touch = event.touches.length === 1 ? event.touches[0] : null;
        if (!gesture || !touch) return;
        const dx = touch.clientX - gesture.x;
        const dy = touch.clientY - gesture.y;
        if (!gesture.axis && Math.max(Math.abs(dx), Math.abs(dy)) > 6) gesture.axis = Math.abs(dy) > Math.abs(dx) ? 'y' : 'x';
        if (gesture.axis !== 'y') return;
        if (event.cancelable) event.preventDefault();
        if (gesture.done || Math.abs(dy) < 22) return;
        gesture.done = true;
        swipedAt = Date.now();
        if ((dy < 0) !== expanded()) {
          closeSheets();
          setExpanded(dy < 0);
        }
      }, {passive: false});
      const endGesture = () => {
        if (gesture?.axis === 'y') swipedAt = Date.now();
        gesture = null;
      };
      bottomNav.addEventListener('touchend', endGesture, {passive: true});
      bottomNav.addEventListener('touchcancel', endGesture, {passive: true});
      bottomNav.addEventListener('click', (event) => {
        if (Date.now() - swipedAt < 450) {
          event.preventDefault();
          event.stopPropagation();
        }
      }, true);
    }
  }
  toggle.addEventListener('click', () => setOpen(true));
  close.addEventListener('click', () => {
    setOpen(false);
    opener().focus();
  });
  menu.querySelectorAll('a[href], [data-about-open]').forEach((item) => item.addEventListener('click', () => setOpen(false)));
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !menu.hidden) {
      setOpen(false);
      opener().focus();
    }
  });
  const smallScreen = window.matchMedia(MOBILE_MENU_SCREENS);
  smallScreen.addEventListener('change', () => {
    if (!smallScreen.matches && !menu.hidden) setOpen(false);
  });
}

setupStickyModuleTabs();
setupDropdownAlignment();
setupPersistentControls();
setupPersistentPanelState();
setupWorkspaceUserPickers();
setupCustomMultiSelects();
setupNativeSelectMenus();
setupMainCitiesTransfer();
setupPagePanelNavigator();
setupMobileMenu();
setupEdgeNavigatorReveal();
setupSearchableSingleSelects();

function maybeSyncPersistedGlobalDatasetsAnalysisSelectors() {
  if (window.location.pathname !== '/datasets-analysis' || hasPendingLocationRestore) return;
  const aggregationSelect = document.querySelector('[data-global-aggregation-select]');
  const cdfSelect = document.querySelector('[data-global-cdf-grouping-select]');
  if (!aggregationSelect && !cdfSelect) return;

  const params = new URLSearchParams(window.location.search);
  let shouldReplace = false;

  const persistedAggregation = aggregationSelect ? getPersistedControlValue(aggregationSelect) : null;
  if (
    aggregationSelect &&
    persistedAggregation &&
    persistedAggregation !== 'all' &&
    String(params.get('aggregation') || '').trim().toLowerCase() === 'all'
  ) {
    params.set('aggregation', persistedAggregation);
    shouldReplace = true;
  }

  const persistedCdfGrouping = cdfSelect ? getPersistedControlValue(cdfSelect) : null;
  if (
    cdfSelect &&
    persistedCdfGrouping &&
    persistedCdfGrouping !== 'all' &&
    String(params.get('cdf_grouping') || '').trim().toLowerCase() === 'all'
  ) {
    params.set('cdf_grouping', persistedCdfGrouping);
    shouldReplace = true;
  }

  if (!shouldReplace) return;
  if (!params.get('load')) {
    params.set('load', '1');
  }
  replaceLocation(`/datasets-analysis?${params.toString()}`);
}

maybeSyncPersistedGlobalDatasetsAnalysisSelectors();

function importWarningDetails(payload) {
  const kind = String(payload.kind || '');
  const collisions = Array.isArray(payload.workspace_collisions) ? payload.workspace_collisions : [];
  if (kind === 'bundle') {
    const collisionCopy = collisions.length
      ? ` Existing workspaces that will be replaced: ${collisions.join(', ')}.` : '';
    return {
      title: 'Import selected content?',
      message: `Every package in this export selection will be imported in order.${collisionCopy}${payload.requires_destination_workspaces ? ' Next, choose the destination workspaces for its workspace elements.' : ''}`,
    };
  }
  if (kind === 'config') {
    return payload.includes_slides_templates
      ? {
        title: 'Overwrite configuration and templates?',
        message: 'This will overwrite the configuration files and PPT Templates included in the package. The local workspace registry and existing workspaces will be preserved.',
      }
      : {
        title: 'Overwrite configuration?',
        message: 'This will overwrite the configuration files included in the package. The local workspace registry and existing workspaces will be preserved.',
      };
  }
  if (kind === 'users-access') {
    return {
      title: 'Import Users & Access?',
      message: 'Users, Modules Profiles and Workspace Groups with the same names will be updated and the missing ones added; the others are kept. Workspaces are matched by name. Your own account keeps its role, status and password.',
    };
  }
  if (kind === 'ticket-center') {
    return {
      title: 'Import Ticket Center?',
      message: 'The tickets, comments and screenshots this server does not have are added, and a ticket changed later in the package takes its newer content. Nothing is deleted.',
    };
  }
  if (kind === 'ppt-templates') {
    return {
      title: 'Overwrite PPT Templates?',
      message: 'Choose the destination workspaces next. Templates with matching names will be overwritten only in those workspaces. Importing templates does not rebuild CDR tables.',
    };
  }
  if (kind === 'designs') {
    return {
      title: 'Import PPT Designs?',
      message: 'Choose the destination workspaces next. The original workspace is preselected when it exists. PPT definitions and saved filters will be replaced in those workspaces; generated caches are not imported.',
    };
  }
  if (kind === 'mappings-reference-data') {
    return {
      title: 'Overwrite Mappings & Reference Data?',
      message: 'Choose the destination workspaces next. Their complete Operator and Vendor aliases, order and theme colors, Campaign Maps, Map Areas and Spectrum Holdings will be replaced. Stored CDR values will not be modified or rematerialized.',
    };
  }
  if (kind === 'main-cities') {
    return {
      title: 'Overwrite Main Cities?',
      message: 'Choose the destination workspaces next. Their configured Main Cities selection will be replaced by the package.',
    };
  }
  if (kind === 'scoring-configuration') {
    return {
      title: 'Overwrite Scoring & GAP Analysis Methodologies?',
      message: 'Choose the destination workspaces next. The package data will replace their Scoring & GAP Analysis Methodologies, including its available KPI methodology profiles and GAP KPI priorities.',
    };
  }
  if (kind === 'scoring-export-panels') {
    return {
      title: 'Overwrite Scoring Export Panels?',
      message: 'Choose the destination workspaces next. Their Scoring Export Panels (the panels the Scoring PowerPoint and Word include and the operators of each one) will be replaced by the package.',
    };
  }
  if (kind === 'scoring-excluded-calls') {
    return {
      title: 'Import Scoring Excluded Calls?',
      message: 'Choose the destination workspaces next. The lists of calls of the package are added to their Scoring Excluded Calls, replacing the lists of the same name, and their calls are left out of every scoring.',
    };
  }
  if (kind === 'app-events') {
    return {
      title: 'Import App Events?',
      message: 'Choose the destination workspaces next. The events they do not have (the same user, action, details and time) are added among theirs by date; none is replaced or deleted.',
    };
  }
  if (kind === 'auto-calculated-fields') {
    return {
      title: 'Import Auto-calculated Fields?',
      message: 'Choose the destination workspaces next. Their complete Auto-calculated Fields collection will be replaced by the package, and applicable CDR tables will be materialized in the background.',
    };
  }
  if (kind === 'workspace') {
    const name = collisions[0];
    return name
      ? {
        title: 'Overwrite workspace?',
        message: `Workspace "${name}" already exists and will be permanently replaced by the imported workspace.`,
      }
      : {
        title: 'Import workspace?',
        message: 'A new workspace will be created from this package.',
      };
  }
  const collisionCopy = collisions.length
    ? ` The following existing workspaces will be permanently replaced: ${collisions.join(', ')}.`
    : ' New workspaces will be created from the package.';
  return {
    title: 'Overwrite full environment?',
    message: `This will overwrite the configuration files and PPT Templates included in the package.${collisionCopy} The local workspace registry will be rebuilt from the imported workspaces.`,
  };
}

function importPackageContents(payload) {
  const labels = {
    config: 'Application Config', workspace: 'Full Workspace', 'full-environment': 'Full Environment',
    designs: 'PPT Designs', 'ppt-templates': 'PPT Templates',
    'mappings-reference-data': 'Mappings & Reference Data', 'main-cities': 'Main Cities',
    'scoring-configuration': 'Scoring & GAP Analysis Methodologies',
    'auto-calculated-fields': 'Auto-calculated Fields',
    'query-builder-queries': 'Query Builder Queries', 'network-insights-favourites': 'Network Insights Favourites',
    'assistant-glossary': 'AI Assistant Glossary',
    'bundle-report-template-favourites': 'Report Definitions', 'scoring-favourite-scorings': 'Scoring & GAP Favourite Scorings',
    'scoring-report-templates': 'Scoring & GAP Report Templates', 'scoring-export-panels': 'Scoring Export Panels',
    'scoring-excluded-calls': 'Scoring Excluded Calls',
    'reporting-jobs': 'Report Schedules',
    'nq-call-tracking': 'NQ Call Tracking', 'nq-calls-configuration': 'NQ Calls Configuration', 'app-events': 'App Events',
  };
  const targets = Array.isArray(payload.targets) && payload.targets.length ? payload.targets : [payload.kind];
  const workspaceTargets = new Set([
    'designs', 'ppt-templates', 'main-cities', 'mappings-reference-data',
    'scoring-configuration', 'auto-calculated-fields',
  ]);
  const workspaceContents = targets.length && targets.every((item) => workspaceTargets.has(String(item)));
  return [
    workspaceContents ? 'Workspace contents:' : 'Package includes:',
    ...targets.map((item) => `• ${labels[String(item)] || String(item).replaceAll('-', ' ')}`),
  ].join('\n');
}

// (`options.signal` closes it from outside, as if cancelled.)
function selectAutoCalculatedFieldWorkspaces(workspaces, kind = 'auto-calculated-fields', selectedIds = [], options = {}) {
  if (!Array.isArray(workspaces) || !workspaces.length) {
    showInfoDialog('There are no destination workspaces available.', {title: 'Auto-calculated Fields', tone: 'error'});
    return Promise.resolve(null);
  }
  const overlay = document.createElement('div'); overlay.className = 'confirm-overlay incoming-transfer-confirm';
  const panel = document.createElement('section'); panel.className = 'confirm-panel auto-calculated-field-workspace-dialog';
  panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-modal', 'true');
  const title = document.createElement('h3'); title.textContent = kind === 'request-source' ? 'Select workspaces to send' : 'Select destination workspaces';
  const copy = document.createElement('p'); copy.textContent = kind === 'ppt-templates'
    ? 'Templates will be imported into every selected workspace. The original workspace is preselected when it exists. Matching template names will be overwritten.'
    : kind === 'designs'
      ? 'PPT definitions and their saved filters will replace the PPT Design list in every selected workspace. The original workspace is preselected when present; generated caches are not imported.'
      : kind === 'mappings-reference-data'
        ? 'The complete Operator/Vendor mapping and color configuration will replace aliases, order and theme colors in every selected workspace. Stored CDR values will remain unchanged.'
      : kind === 'bundle'
        ? 'Workspace elements in the selection will be imported into every selected workspace. Full Workspace packages keep their own workspace identity.'
      : kind === 'request-source'
        // The workspaces of this server another server asked for.
        ? 'The requesting server receives every selected workspace. The workspaces named in the request are preselected when this server has them.'
      : kind === 'request-destination'
        // The workspaces of this server the elements requested from another server go into.
        ? 'The workspace elements requested are imported into every selected workspace; the active workspace is preselected. The preview of the received package shows what would change before anything is imported.'
        : 'The original workspace is preselected when present. The complete Auto-calculated Fields collection in every selected workspace will be replaced.';
  const toolbar = document.createElement('div'); toolbar.className = 'full-environment-workspace-toolbar';
  const selectAll = document.createElement('button'); selectAll.type = 'button'; selectAll.className = 'ghost-link'; selectAll.textContent = 'Select all';
  const selectNone = document.createElement('button'); selectNone.type = 'button'; selectNone.className = 'ghost-link'; selectNone.textContent = 'Select none'; toolbar.append(selectAll, selectNone);
  const list = document.createElement('div'); list.className = 'full-environment-workspace-list';
  workspaces.forEach((workspace) => {
    const label = document.createElement('label'); label.className = 'full-environment-workspace-choice';
    const input = document.createElement('input'); input.type = 'checkbox'; input.value = workspace.id; input.checked = selectedIds.includes(workspace.id);
    const name = document.createElement('span'); name.textContent = workspace.name; label.append(input, name); list.append(label);
  });
  const error = document.createElement('p'); error.className = 'full-environment-workspace-error'; error.textContent = 'Select at least one workspace.'; error.hidden = true;
  const actions = document.createElement('div'); actions.className = 'confirm-actions';
  const cancel = document.createElement('button'); cancel.type = 'button'; cancel.className = 'ghost-link confirm-cancel'; cancel.textContent = 'Cancel';
  const accept = document.createElement('button'); accept.type = 'button'; accept.textContent = 'Use selected workspaces'; actions.append(cancel, accept);
  panel.append(title, copy, toolbar, list, error, actions); overlay.append(panel); document.body.append(overlay);
  document.body.classList.add('loading-active');
  return new Promise((resolve) => {
    const close = (value) => {
      options.signal?.removeEventListener('abort', dismiss);
      overlay.remove();
      document.body.classList.remove('loading-active');
      resolve(value);
    };
    const dismiss = () => close(null);
    options.signal?.addEventListener('abort', dismiss, {once: true});
    if (options.signal?.aborted) dismiss();
    selectAll.addEventListener('click', () => { list.querySelectorAll('input').forEach((input) => { input.checked = true; }); error.hidden = true; });
    selectNone.addEventListener('click', () => { list.querySelectorAll('input').forEach((input) => { input.checked = false; }); });
    cancel.addEventListener('click', () => close(null));
    accept.addEventListener('click', () => {
      const selected = [...list.querySelectorAll('input:checked')].map((input) => input.value);
      if (!selected.length) { error.hidden = false; return; }
      close(selected);
    });
    overlay.addEventListener('click', (event) => { if (event.target === overlay) close(null); });
    accept.focus();
  });
}

function formatImportUploadBytes(bytes) {
  const numeric = Number(bytes);
  if (!Number.isFinite(numeric) || numeric < 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = numeric;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value >= 10 || unit === 0 ? value.toFixed(0) : value.toFixed(1)} ${units[unit]}`;
}

function uploadImportPackage(file) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open('POST', '/admin/import-export/inspect/upload', true);
    request.withCredentials = true;
    request.setRequestHeader('Accept', 'application/json');
    request.setRequestHeader('Content-Type', file.type || 'application/zip');
    // The file name only names the package in the App Events.
    request.setRequestHeader('X-Import-File-Name', encodeURIComponent(file.name || ''));
    request.upload.addEventListener('progress', (event) => {
      if (!event.lengthComputable) return;
      const progress = event.total ? (event.loaded / event.total) * 100 : 0;
      setLoadingProgress(progress);
      if (loadingCopy) {
        loadingCopy.textContent = `Uploading ${formatImportUploadBytes(event.loaded)} of ${formatImportUploadBytes(event.total)} — ${Math.round(progress)}%.`;
      }
    });
    request.addEventListener('load', () => {
      let payload = {};
      try { payload = JSON.parse(request.responseText || '{}'); } catch (_error) { /* Handled below. */ }
      if (request.status < 200 || request.status >= 300) {
        reject(new Error(payload.detail || 'The selected file is not a valid export package.'));
        return;
      }
      resolve({payload, uploadId: request.getResponseHeader('X-Import-Upload-Id')});
    });
    request.addEventListener('error', () => reject(new Error('The import package upload was interrupted.')));
    request.addEventListener('abort', () => reject(new Error('The import package upload was cancelled.')));
    request.send(file);
  });
}

document.querySelectorAll('[data-import-package-form]').forEach((form) => {
  const confirmed = form.querySelector('[data-import-package-confirmed]');
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (!(form instanceof HTMLFormElement) || !(confirmed instanceof HTMLInputElement)) return;
    if (!form.reportValidity()) return;
    const packageInput = form.querySelector('input[type="file"][name="package"]');
    const packageFile = packageInput instanceof HTMLInputElement ? packageInput.files?.[0] : null;
    if (!packageFile) return;
    confirmed.value = '0';
    showLoadingOverlay(
      'Uploading import package',
      'Uploading the selected ZIP package or Scoring & GAP Analysis Methodologies JSON for inspection. Large workspace packages can take several minutes; the import warning will appear as soon as the upload is ready.',
    );
    try {
      // Let the browser paint the progress dialog before starting a potentially large upload.
      await new Promise((resolve) => window.requestAnimationFrame(resolve));
      const {payload, uploadId} = await uploadImportPackage(packageFile);
      if (!uploadId) throw new Error('The uploaded package could not be retained for import.');
      setLoadingProgress(100);
      if (loadingCopy) loadingCopy.textContent = 'Upload complete. Inspecting the package…';
      const warning = importWarningDetails(payload);
      hideLoadingOverlay();
      const destinationWorkspaceIds = payload.requires_destination_workspaces
        ? await selectAutoCalculatedFieldWorkspaces(payload.destination_workspaces, payload.kind, payload.selected_workspace_ids || [])
        : [];
      if (payload.requires_destination_workspaces && !destinationWorkspaceIds) {
        await fetch(`/admin/import-export/import/uploads/${encodeURIComponent(uploadId)}`, {
          method: 'DELETE', credentials: 'same-origin',
        }).catch(() => {});
        return;
      }
      // What the import would do in each package, before importing anything: the checked packages are imported.
      showLoadingOverlay('Preparing the preview', 'Comparing the package with the data of this server; nothing is imported yet.');
      const previewData = new FormData();
      previewData.set('upload_id', uploadId);
      destinationWorkspaceIds.forEach((workspaceId) => previewData.append('workspace_ids', workspaceId));
      const previewResponse = await fetch('/admin/import-export/import/preview', {
        method: 'POST', body: previewData, credentials: 'same-origin', headers: {Accept: 'application/json'},
      });
      const preview = await previewResponse.json().catch(() => ({}));
      hideLoadingOverlay();
      if (!previewResponse.ok) throw new Error(preview.detail || 'The preview of the package could not be prepared.');
      const chosenPackages = await showImportPreview(preview, {
        title: warning.title, intro: warning.message, confirmLabel: 'Import selected', cancelLabel: 'Cancel',
      });
      if (!chosenPackages) {
        await fetch(`/admin/import-export/import/uploads/${encodeURIComponent(uploadId)}`, {
          method: 'DELETE', credentials: 'same-origin',
        }).catch(() => {});
        return;
      }
      confirmed.value = '1';
      showLoadingOverlay('Importing package', 'Please wait while DriveTest Analyzer imports the selected package.');
      const importData = new FormData();
      importData.set('upload_id', uploadId);
      importData.set('confirmed_import', 'true');
      destinationWorkspaceIds.forEach((workspaceId) => importData.append('workspace_ids', workspaceId));
      chosenPackages.forEach((index) => importData.append('packages', String(index)));
      const importResponse = await fetch('/admin/import-export/import/jobs', {
        method: 'POST',
        body: importData,
        credentials: 'same-origin',
        headers: {Accept: 'application/json'},
      });
      const importPayload = await importResponse.json().catch(() => ({}));
      if (!importResponse.ok || !importPayload.status_url) {
        throw new Error(importPayload.detail || 'The import could not be started.');
      }
      const isBackgroundFieldImport = payload.kind === 'auto-calculated-fields';
      if (isBackgroundFieldImport) {
        hideLoadingOverlay();
        showInfoDialog(
          'The fields are being imported and materialized in the selected workspaces in the background. You can continue working; a notification will appear when the process finishes.',
          {title: 'Auto-calculated Fields import started'},
        );
      }
      const pollImport = async () => {
        const statusResponse = await fetch(importPayload.status_url, {credentials: 'same-origin', headers: {Accept: 'application/json'}});
        const status = await statusResponse.json().catch(() => ({}));
        if (!statusResponse.ok) throw new Error(status.detail || 'The import status could not be read.');
        if (status.status === 'ready') {
          if (isBackgroundFieldImport) {
            showImportSummary(status.notice || 'Auto-calculated Fields imported successfully.', status.notice_details, {title: 'Import complete'});
          } else if ((status.notice_details?.sections || []).length || (status.notice_details?.packages || []).length > 1) {
            // The summary first; the page then opens again with its headline.
            hideLoadingOverlay();
            const headline = status.notice_details.headline || 'Package imported successfully.';
            showImportSummary(status.notice, status.notice_details, {
              title: 'Import complete',
              onClose: () => window.location.assign(`/admin?${new URLSearchParams({import_export_notice: headline})}`),
            });
          } else {
            window.location.assign(`/admin?${new URLSearchParams({import_export_notice: status.notice || 'Package imported successfully.'})}`);
          }
          return;
        }
        if (status.status === 'failed') throw new Error(status.error || 'The package could not be imported.');
        if (!isBackgroundFieldImport && loadingCopy) loadingCopy.textContent = 'Importing directly from the uploaded package on disk. Large workspaces can take several minutes; no second upload is required.';
        window.setTimeout(() => { pollImport().catch(handleImportError); }, 1200);
      };
      const handleImportError = (error) => {
        hideLoadingOverlay();
        showInfoDialog(error instanceof Error ? error.message : 'The package could not be imported.', {title: 'Import Package Error'});
      };
      pollImport().catch(handleImportError);
    } catch (error) {
      hideLoadingOverlay();
      showInfoDialog(error instanceof Error ? error.message : 'The selected file could not be inspected.', {
        title: 'Import Package Error',
      });
    }
  });
});

function selectFullEnvironmentWorkspaces() {
  const overlay = document.querySelector('[data-full-environment-workspace-overlay]');
  if (!(overlay instanceof HTMLElement)) return Promise.resolve([]);
  const checkboxes = [...overlay.querySelectorAll('.full-environment-workspace-choice input[type="checkbox"]')];
  const accept = overlay.querySelector('[data-full-environment-accept]');
  const cancel = overlay.querySelector('[data-full-environment-cancel]');
  const selectAll = overlay.querySelector('[data-full-environment-select-all]');
  const selectNone = overlay.querySelector('[data-full-environment-select-none]');
  const generatedOutputs = overlay.querySelector('[data-full-environment-generated-outputs]');
  const error = overlay.querySelector('[data-full-environment-workspace-error]');
  overlay.hidden = false;
  document.body.classList.add('loading-active');
  if (error instanceof HTMLElement) error.hidden = true;
  if (generatedOutputs instanceof HTMLInputElement) generatedOutputs.checked = true;
  return new Promise((resolve) => {
    const close = (selection) => {
      overlay.hidden = true;
      document.body.classList.remove('loading-active');
      accept?.removeEventListener('click', submit);
      cancel?.removeEventListener('click', dismiss);
      selectAll?.removeEventListener('click', checkAll);
      selectNone?.removeEventListener('click', clearAll);
      overlay.removeEventListener('click', backdrop);
      window.removeEventListener('keydown', keyboard);
      resolve(selection);
    };
    const submit = () => {
      const selected = checkboxes.filter((checkbox) => checkbox.checked).map((checkbox) => checkbox.value);
      if (selected.length === 0) {
        if (error instanceof HTMLElement) error.hidden = false;
        return;
      }
      close({
        workspaceIds: selected,
        includeGeneratedOutputs: generatedOutputs instanceof HTMLInputElement ? generatedOutputs.checked : true,
      });
    };
    const dismiss = () => close(null);
    const checkAll = () => { checkboxes.forEach((checkbox) => { checkbox.checked = true; }); if (error instanceof HTMLElement) error.hidden = true; };
    const clearAll = () => { checkboxes.forEach((checkbox) => { checkbox.checked = false; }); };
    const backdrop = (event) => { if (event.target === overlay) dismiss(); };
    const keyboard = (event) => { if (event.key === 'Escape') dismiss(); };
    accept?.addEventListener('click', submit);
    cancel?.addEventListener('click', dismiss);
    selectAll?.addEventListener('click', checkAll);
    selectNone?.addEventListener('click', clearAll);
    overlay.addEventListener('click', backdrop);
    window.addEventListener('keydown', keyboard);
    if (accept instanceof HTMLElement) accept.focus();
  });
}

// Asks for the other server of a transfer: the destination the selected content is sent to ('send'), or the source
// it is requested from ('request'), which creates the package for this server to download.
function selectTransferDestination(mode = 'send') {
  const overlay = document.querySelector('[data-server-transfer-overlay]');
  if (!(overlay instanceof HTMLElement)) return Promise.resolve(null);
  const url = overlay.querySelector('[data-server-transfer-url]');
  const port = overlay.querySelector('[data-server-transfer-port]');
  const error = overlay.querySelector('[data-server-transfer-error]');
  const accept = overlay.querySelector('[data-server-transfer-connect]');
  const cancel = overlay.querySelector('[data-server-transfer-cancel]');
  const title = overlay.querySelector('[data-server-transfer-title]');
  const copy = overlay.querySelector('[data-server-transfer-copy]');
  const requesting = mode === 'request';
  if (title instanceof HTMLElement) title.textContent = requesting ? 'Source server' : 'Destination server';
  if (copy instanceof HTMLElement) {
    copy.textContent = requesting
      ? 'A super-admin of the source server will be asked to accept this request; that server then creates the package and this server downloads it, so the source server needs no access to this one. Use HTTPS, or HTTP only on a trusted private network.'
      : 'The destination super-admin will be asked to accept this transfer before the export package is created and sent. Use HTTPS, or HTTP only on a trusted private network.';
  }
  const destinationStorageKey = 'drivetest-analyzer:transfer-destination';
  try {
    const saved = JSON.parse(window.localStorage.getItem(destinationStorageKey) || 'null');
    if (url instanceof HTMLInputElement && saved?.destinationUrl) url.value = saved.destinationUrl;
    if (port instanceof HTMLInputElement && saved?.destinationPort) port.value = saved.destinationPort;
  } catch (_error) { /* Keep the defaults when browser storage is unavailable. */ }
  overlay.hidden = false;
  document.body.classList.add('loading-active');
  if (error instanceof HTMLElement) error.hidden = true;
  return new Promise((resolve) => {
    const close = (value) => {
      overlay.hidden = true;
      document.body.classList.remove('loading-active');
      accept?.removeEventListener('click', submit);
      cancel?.removeEventListener('click', dismiss);
      overlay.removeEventListener('click', backdrop);
      window.removeEventListener('keydown', keyboard);
      url?.removeEventListener('keydown', submitWithEnter);
      port?.removeEventListener('keydown', submitWithEnter);
      resolve(value);
    };
    const submit = () => {
      const destinationUrl = url instanceof HTMLInputElement ? url.value.trim() : '';
      const destinationPort = port instanceof HTMLInputElement ? port.value.trim() : '';
      if (!destinationUrl) {
        if (error instanceof HTMLElement) {
          error.textContent = `Enter the ${requesting ? 'source' : 'destination'} server URL or IP address.`;
          error.hidden = false;
        }
        url?.focus();
        return;
      }
      if (destinationPort && (Number(destinationPort) < 1 || Number(destinationPort) > 65535)) {
        if (error instanceof HTMLElement) {
          error.textContent = 'The port must be between 1 and 65535.';
          error.hidden = false;
        }
        port?.focus();
        return;
      }
      try { window.localStorage.setItem(destinationStorageKey, JSON.stringify({destinationUrl, destinationPort})); } catch (_error) { /* Ignore storage failures. */ }
      close({destinationUrl, destinationPort});
    };
    const submitWithEnter = (event) => {
      if (event.key !== 'Enter') return;
      event.preventDefault();
      submit();
    };
    const dismiss = () => close(null);
    const backdrop = (event) => { if (event.target === overlay) dismiss(); };
    const keyboard = (event) => { if (event.key === 'Escape') dismiss(); };
    accept?.addEventListener('click', submit);
    cancel?.addEventListener('click', dismiss);
    overlay.addEventListener('click', backdrop);
    window.addEventListener('keydown', keyboard);
    url?.addEventListener('keydown', submitWithEnter);
    port?.addEventListener('keydown', submitWithEnter);
    url?.focus();
  });
}

// A workspace not opened since an update keeps the database of an earlier
// version. Before exporting or transferring it, ask whether to convert it to
// the current version (its database is updated in place) or to leave it out.
async function resolveOutdatedExportWorkspaces(formData, operation) {
  const targets = formData.getAll('export_target').map((value) => String(value));
  const workspaceIds = [
    ...(targets.includes('full-environment') ? formData.getAll('workspace_ids').map((value) => String(value)) : []),
    ...targets.filter((target) => target.startsWith('workspace:')).map((target) => target.slice('workspace:'.length)),
  ];
  if (!workspaceIds.length) return true;
  const query = new URLSearchParams(workspaceIds.map((workspaceId) => ['workspace_id', workspaceId]));
  showLoadingOverlay('Checking workspaces', 'Checking whether the selected workspaces come from an earlier version.');
  let outdated = [];
  try {
    const response = await fetch(`/admin/import-export/workspaces/outdated?${query}`, {credentials: 'same-origin', headers: {Accept: 'application/json'}, cache: 'no-store'});
    const payload = await response.json().catch(() => ({}));
    outdated = response.ok && Array.isArray(payload.outdated) ? payload.outdated : [];
  } catch (_error) {
    // Without an answer the server still converts them before reading them.
    outdated = [];
  } finally {
    hideLoadingOverlay();
  }
  if (!outdated.length) return true;
  const escapeHtml = (value) => String(value ?? '').replace(/[&<>'"]/g, (character) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;'}[character]));
  const names = outdated.map((workspace) => workspace.name);
  const choice = await showConfirmDialog(
    `These workspaces come from an earlier version: ${names.join(', ')}. Convert them to the current version or exclude them from this ${operation.toLowerCase()}?`,
    {
      title: 'Workspaces from an earlier version',
      confirmLabel: 'Convert and include',
      secondaryLabel: 'Exclude them',
      cancelLabel: 'Cancel',
      copyHtml: `<p>These workspaces have not been opened since the application was updated, so their database still has the layout of an earlier version:</p>`
        + `<ul class="incoming-transfer-contents">${names.map((name) => `<li>${escapeHtml(name)}</li>`).join('')}</ul>`
        + `<p><strong>Convert and include</strong> updates their database to the current version before the ${operation.toLowerCase()} (large workspaces can take several minutes), as opening them would. <strong>Exclude them</strong> leaves them out of this ${operation.toLowerCase()}.</p>`,
    },
  );
  if (choice === 'confirm') return true;
  if (choice !== 'secondary') return false;
  const excluded = new Set(outdated.map((workspace) => String(workspace.id)));
  const remainingWorkspaceIds = formData.getAll('workspace_ids').map((value) => String(value)).filter((workspaceId) => !excluded.has(workspaceId));
  formData.delete('workspace_ids');
  remainingWorkspaceIds.forEach((workspaceId) => formData.append('workspace_ids', workspaceId));
  const remainingTargets = targets.filter((target) => !(target.startsWith('workspace:') && excluded.has(target.slice('workspace:'.length))));
  formData.delete('export_target');
  remainingTargets.forEach((target) => formData.append('export_target', target));
  const emptyEnvironment = remainingTargets.includes('full-environment') && !remainingWorkspaceIds.length;
  if (!remainingTargets.length || emptyEnvironment) {
    showInfoDialog(`Nothing is left to ${operation.toLowerCase()} once those workspaces are excluded.`, {title: `${operation} cancelled`, tone: 'info'});
    return false;
  }
  return true;
}

// The dialogs of a transfer that every open page shows (an incoming transfer or a transfer request to accept or reject,
// the preview of a received transfer, the window with the result of a transfer) close at once in the other tabs of the
// browser when one tab handles them, and those tabs do not show them again; other browsers close them by the state the
// server keeps (a decision taken, a result seen), which their polls check. Each dialog is named by its kind and id:
// offer:<id>, request:<id>, preview:<id>, result:<id> (a received transfer) and job-result:<id> (a transfer of this user).
const transferDialogs = (() => {
  const CHANNEL = 'drivetest-analyzer:transfer-dialogs';
  // The dialogs open on this page, with when they opened (a poll sent before that says nothing about them).
  const open = new Map();
  // The dialogs another tab handled, or the server says were handled: this page does not show them again.
  const handledElsewhere = new Set();
  let channel = null;
  try { channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel(CHANNEL) : null; } catch (_error) { channel = null; }
  const receive = (message) => {
    const key = String(message?.key || '');
    if (!key) return;
    // A tab that took a decision on and closed before saving it: the dialog can be shown again.
    if (message.type === 'released') {
      handledElsewhere.delete(key);
      return;
    }
    handledElsewhere.add(key);
    open.get(key)?.controller.abort();
  };
  channel?.addEventListener('message', (event) => receive(event.data));
  // Without BroadcastChannel, a value written and removed at once tells the other tabs through their storage event.
  window.addEventListener('storage', (event) => {
    if (event.key !== CHANNEL || !event.newValue) return;
    try { receive(JSON.parse(event.newValue)); } catch (_error) { /* Not a message of this page. */ }
  });
  const send = (type, key) => {
    if (channel) {
      try {
        channel.postMessage({type, key});
        return;
      } catch (_error) { /* Sent through the storage event below. */ }
    }
    try {
      window.localStorage.setItem(CHANNEL, JSON.stringify({type, key, at: Date.now()}));
      window.localStorage.removeItem(CHANNEL);
    } catch (_error) { /* The other tabs close it at their next poll. */ }
  };
  return {
    // The signal that closes the dialog `key` when another tab or the server says it was handled.
    open(key) {
      const controller = new AbortController();
      open.set(key, {controller, at: performance.now()});
      if (handledElsewhere.has(key)) controller.abort();
      return controller.signal;
    },
    // The dialog was closed on this page.
    close(key, signal) {
      if (open.get(key)?.controller.signal === signal) open.delete(key);
    },
    handledElsewhere: (key) => handledElsewhere.has(key),
    // Handled on this page: the other tabs close it and do not show it again.
    handled: (key) => send('handled', key),
    // A decision taken on this page that could not be saved: the other tabs may show the dialog again.
    released: (key) => send('released', key),
    // The server says the dialog was handled (in another browser): it closes on this page.
    dismiss(key) {
      handledElsewhere.add(key);
      open.get(key)?.controller.abort();
    },
    // The open dialogs of a kind (`offer:`…) opened before `before` (a performance.now() time).
    openKeys: (prefix, before = Infinity) => [...open].filter(([key, entry]) => key.startsWith(prefix) && entry.at < before).map(([key]) => key),
  };
})();

// Shows the window with the result of a finished transfer (`show` opens it with the options given) until the user closes
// it in any tab or browser: closing it records it on the server (`seenUrl`, in App Events) and closes it at once in the
// other tabs of the browser; the other browsers close it when `statusUrl` says it was seen.
function showTransferResult(key, {statusUrl, seenUrl, title}, show) {
  if (transferDialogs.handledElsewhere(key)) return;
  const signal = transferDialogs.open(key);
  let watch = 0;
  const check = async () => {
    window.clearTimeout(watch);
    if (signal.aborted) return;
    if (!document.hidden) {
      try {
        const response = await fetch(statusUrl, {credentials: 'same-origin', headers: {Accept: 'application/json'}, cache: 'no-store'});
        const status = response.ok ? await response.json().catch(() => ({})) : {};
        if (status.result_seen) {
          transferDialogs.dismiss(key);
          return;
        }
      } catch (_error) { /* Checked again below. */ }
    }
    if (!signal.aborted) watch = window.setTimeout(check, 5000);
  };
  const stop = () => {
    window.clearTimeout(watch);
    window.removeEventListener('focus', check);
    document.removeEventListener('visibilitychange', check);
    transferDialogs.close(key, signal);
  };
  signal.addEventListener('abort', stop, {once: true});
  show({
    signal,
    onClose: () => {
      stop();
      transferDialogs.handled(key);
      void fetch(seenUrl, {
        method: 'POST', credentials: 'same-origin',
        headers: {Accept: 'application/json', 'Content-Type': 'application/json'}, body: JSON.stringify({title}),
      }).catch(() => {});
    },
  });
  if (signal.aborted) return;
  window.addEventListener('focus', check);
  document.addEventListener('visibilitychange', check);
  watch = window.setTimeout(check, 5000);
}

const ACTIVE_SERVER_TRANSFER_KEY = 'drivetest-analyzer:active-transfer';

function readActiveServerTransfer() {
  try { return JSON.parse(window.localStorage.getItem(ACTIVE_SERVER_TRANSFER_KEY) || 'null'); } catch (_error) { return null; }
}

function storeActiveServerTransfer(state) {
  try {
    if (state) window.localStorage.setItem(ACTIVE_SERVER_TRANSFER_KEY, JSON.stringify(state));
    else window.localStorage.removeItem(ACTIVE_SERVER_TRANSFER_KEY);
  } catch (_error) { /* Ignore storage failures. */ }
}

// Follows an outgoing server transfer, which runs on the server as a background
// task. Its dialog can be hidden to keep using the application; it comes back
// once when the destination starts importing the package (and can be hidden
// again), and the result is shown when the transfer ends.
function followServerTransfer(initialState) {
  let state = {...initialState};
  if (!state.cancel_url && state.job_id) state.cancel_url = `/admin/import-export/transfers/jobs/${encodeURIComponent(state.job_id)}/cancel`;
  let dialogShown = false;
  // A transfer request asks the other server for its content and downloads the package it creates.
  const dialogTitle = () => (state.direction === 'request' ? 'Transfer request' : 'Server transfer');
  const progressCopy = (transfer) => {
    const progress = transfer.progress ? ` — ${transfer.progress}%` : '';
    if (transfer.direction === 'request') {
      const requestCopies = {
        queued: 'Preparing the connection to the source server.',
        connecting: 'Connecting to the source server and registering the transfer request.',
        awaiting_acceptance: 'Waiting for a super-admin on the source server to accept the request.',
        remote_exporting: `The source server accepted the request and is creating the package${transfer.remote_phase ? `: ${transfer.remote_phase}` : ''}${progress}.`,
        downloading: `Downloading the package from the source server${transfer.phase ? ` (${transfer.phase})` : ''}${progress}.`,
        cancelling: 'Cancelling the transfer request.',
      };
      return requestCopies[transfer.status] || 'The transfer request is in progress.';
    }
    const copies = {
      queued: 'Preparing the connection to the destination server.',
      connecting: 'Connecting to the destination server and creating the transfer request.',
      awaiting_acceptance: 'Waiting for a super-admin on the destination server to accept the transfer.',
      exporting: `The destination accepted the transfer. Creating the selected export package${transfer.phase ? `: ${transfer.phase}` : ''}${progress}.`,
      transferring: `Sending the package to the destination server${progress}.`,
      remote_importing: `The destination server is importing the package${transfer.remote_phase ? `: ${transfer.remote_phase}` : ''}${progress}.`,
      cancelling: 'Cancelling the server transfer.',
    };
    return copies[transfer.status] || 'The server transfer is in progress.';
  };
  const closeDialog = () => {
    if (dialogShown) hideLoadingOverlay();
    dialogShown = false;
  };
  const finish = () => {
    const stored = readActiveServerTransfer();
    if (!stored || stored.job_id === state.job_id) storeActiveServerTransfer(null);
    closeDialog();
  };
  const showDialog = (status) => {
    const inProgress = state.direction === 'request' ? 'The transfer request is in progress.' : 'The server transfer is in progress.';
    showLoadingOverlay(dialogTitle(), inProgress);
    setLoadingTransferCopy(inProgress);
    dialogShown = true;
    if (loadingHide instanceof HTMLButtonElement) {
      loadingHide.hidden = false;
      loadingHide.onclick = () => {
        state = {...state, hidden_status: status};
        storeActiveServerTransfer(state);
        closeDialog();
      };
    }
    if (loadingCancel instanceof HTMLButtonElement) {
      loadingCancel.hidden = !state.cancel_url;
      loadingCancel.onclick = async () => {
        loadingCancel.disabled = true;
        loadingCancel.textContent = 'Cancelling…';
        await fetch(state.cancel_url, {method: 'POST', credentials: 'same-origin', headers: {Accept: 'application/json'}}).catch(() => {});
        loadingCancel.textContent = 'Cancel operation';
      };
    }
  };
  // The dialog is shown unless it was hidden; a dialog hidden before the remote
  // import comes back once that import starts.
  const dialogWanted = (status) => !state.hidden_status
    || (state.hidden_status !== 'remote_importing' && status === 'remote_importing');
  const poll = async () => {
    // Another operation may have closed or taken over the shared dialog.
    if (dialogShown && (loadingOverlay?.hidden || loadingTitle?.textContent !== dialogTitle())) dialogShown = false;
    const stored = readActiveServerTransfer();
    if (stored?.job_id && stored.job_id !== state.job_id) { closeDialog(); return; }
    if (stored?.job_id === state.job_id) state = {...state, ...stored};
    let response;
    try {
      response = await fetch(state.status_url, {credentials: 'same-origin', headers: {Accept: 'application/json'}, cache: 'no-store'});
    } catch (_error) {
      // A brief network interruption must not abandon a long transfer.
      window.setTimeout(() => { void poll(); }, 5000);
      return;
    }
    const responseType = response.headers.get('content-type') || '';
    if (response.redirected || !responseType.includes('application/json')) {
      closeDialog();
      showInfoDialog('Your session expired. Log in again to follow the server transfer; it continues on the server meanwhile.', {title: 'Server Transfer', tone: 'error'});
      return;
    }
    const transfer = await response.json().catch(() => ({}));
    if (transfer.direction && transfer.direction !== state.direction) {
      state = {...state, direction: transfer.direction};
      storeActiveServerTransfer(state);
    }
    if (!response.ok) {
      finish();
      showInfoDialog(transfer.detail || 'The transfer status could not be read.', {title: 'Server Transfer Error', tone: 'error'});
      return;
    }
    // The result is shown until it is closed in any tab or browser (not again once closed).
    const showResult = (title, open) => {
      if (transfer.result_seen) return;
      showTransferResult(`job-result:${state.job_id}`, {
        statusUrl: state.status_url, seenUrl: `/admin/import-export/transfers/jobs/${encodeURIComponent(state.job_id)}/result-seen`, title,
      }, (options) => open({title, ...options}));
    };
    if (transfer.status === 'ready') {
      finish();
      if (transfer.direction === 'request') {
        // The package arrived: its preview opens to choose what to import, as for any received transfer.
        window.dispatchEvent(new CustomEvent('drivetest-analyzer:review-incoming-transfer', {detail: {offerId: transfer.offer_id || ''}}));
        return;
      }
      showResult('Server Transfer Complete', (options) => showImportSummary(
        transfer.notice || 'The destination server received and imported the package successfully.', transfer.notice_details, {...options, tone: 'info'},
      ));
      return;
    }
    if (transfer.status === 'failed') {
      finish();
      showResult('Server Transfer Error', (options) => showInfoDialog(
        transfer.error || 'The destination server could not complete the transfer.', {...options, tone: 'error'},
      ));
      return;
    }
    if (transfer.status === 'cancelled') {
      finish();
      if (transfer.error) showResult('Server Transfer Cancelled', (options) => showInfoDialog(transfer.error, {...options, tone: 'info'}));
      return;
    }
    if (dialogWanted(transfer.status)) {
      if (state.hidden_status) {
        delete state.hidden_status;
        storeActiveServerTransfer(state);
      }
      // Another operation's dialog is not replaced; the transfer dialog waits for it.
      if (!dialogShown && loadingOverlay?.hidden) showDialog(transfer.status);
    } else if (dialogShown) {
      // Hidden from another tab.
      closeDialog();
    }
    if (dialogShown) {
      setLoadingProgress(transfer.progress);
      // Input or Output files not sent that the destination does not hold: those folders will be empty there.
      const warnings = Array.isArray(transfer.warnings) ? transfer.warnings : [];
      setLoadingTransferCopy([progressCopy(transfer), ...warnings.map((warning) => `⚠ ${warning}`)].join(' '));
      if (loadingHide instanceof HTMLButtonElement) {
        loadingHide.onclick = () => {
          state = {...state, hidden_status: transfer.status};
          storeActiveServerTransfer(state);
          closeDialog();
        };
      }
      if (loadingCancel instanceof HTMLButtonElement && transfer.status === 'cancelling') loadingCancel.disabled = true;
    }
    window.setTimeout(() => { void poll(); }, 1500);
  };
  storeActiveServerTransfer(state);
  void poll();
}

document.querySelectorAll('[data-export-package-form]').forEach((form) => {
  const transferButton = form.querySelector('[data-server-transfer]');
  const selectedExportTargets = (formData) => formData.getAll('export_target').map((value) => String(value));
  const confirmGeneratedOutputs = async (formData, operation) => {
    const targets = selectedExportTargets(formData);
    if (targets.includes('full-environment')) return true;
    if (!targets.some((target) => target.startsWith('workspace:'))) {
      formData.set('include_generated_outputs', 'true');
      formData.set('include_input_files', 'true');
      return true;
    }
    // The workspace database is always included; its Output and Input folders are optional.
    const accepted = await showConfirmDialog(
      `Choose the folders to include in this Workspace ${operation}.`,
      {
        title: `${operation} Workspace`,
        confirmLabel: operation,
        copyHtml: `<p>The workspace database and its definitions are always included. Choose the folders to include in this Workspace ${operation}:</p>`
          + '<label class="confirm-option"><input type="checkbox" checked data-export-include-outputs><span>Output folder: generated designs and reports</span></label>'
          + '<label class="confirm-option"><input type="checkbox" checked data-export-include-input><span>Input folder: original CDR files, needed to reprocess datasets</span></label>',
      },
    );
    if (!accepted) return false;
    const included = (selector) => !(confirmCopy?.querySelector(selector) instanceof HTMLInputElement) || confirmCopy.querySelector(selector).checked;
    formData.set('include_generated_outputs', String(included('[data-export-include-outputs]')));
    formData.set('include_input_files', String(included('[data-export-include-input]')));
    return true;
  };
  transferButton?.addEventListener('click', async () => {
    if (!(form instanceof HTMLFormElement)) return;
    const formData = new FormData(form);
    if (selectedExportTargets(formData).includes('full-environment')) {
      const selection = await selectFullEnvironmentWorkspaces();
      if (selection === null) return;
      selection.workspaceIds.forEach((workspaceId) => formData.append('workspace_ids', workspaceId));
      formData.set('include_generated_outputs', String(selection.includeGeneratedOutputs));
    }
    if (!await confirmGeneratedOutputs(formData, 'Transfer')) return;
    if (!await resolveOutdatedExportWorkspaces(formData, 'Transfer')) return;
    const destination = await selectTransferDestination();
    if (!destination) return;
    formData.set('destination_url', destination.destinationUrl);
    if (destination.destinationPort) formData.set('destination_port', destination.destinationPort);
    showLoadingOverlay('Contacting destination server', 'Checking whether the destination server accepts the selected export.');
    try {
      const response = await fetch('/admin/import-export/transfers/jobs', {
        method: 'POST',
        body: formData,
        credentials: 'same-origin',
        headers: {Accept: 'application/json'},
      });
      const responseType = response.headers.get('content-type') || '';
      if (response.redirected || !responseType.includes('application/json')) {
        throw new Error('Your session expired or the server restarted. Reload the page, log in again and retry the transfer.');
      }
      const payload = await response.json().catch(() => ({}));
      if (!response.ok || !payload.status_url) throw new Error(payload.detail || 'The transfer could not be started.');
      hideLoadingOverlay();
      followServerTransfer({job_id: payload.job_id, status_url: payload.status_url, cancel_url: payload.cancel_url || ''});
    } catch (error) {
      hideLoadingOverlay();
      showInfoDialog(error instanceof Error ? error.message : 'The server transfer could not be completed.', {
        title: 'Server Transfer Error',
        tone: 'error',
      });
    }
  });
  // Request the selected content from another server: that server creates the package once a super-admin there
  // accepts, and this server downloads it and reviews it as a received transfer (every connection goes from here).
  const requestButton = form.querySelector('[data-server-transfer-request]');
  requestButton?.addEventListener('click', async () => {
    if (!(form instanceof HTMLFormElement)) return;
    const targets = selectedExportTargets(new FormData(form));
    if (!targets.length) {
      showInfoDialog('Choose the content to request first.', {title: 'Request from other server', tone: 'error'});
      return;
    }
    const source = await selectTransferDestination('request');
    if (!source) return;
    const requestData = new FormData();
    targets.forEach((target) => requestData.append('export_target', target));
    requestData.set('source_url', source.destinationUrl);
    if (source.destinationPort) requestData.set('source_port', source.destinationPort);
    // Workspace elements are received into the workspaces chosen here; the active workspace is preselected.
    const applicationTargets = new Set(['config', 'config-with-templates', 'users-access', 'ticket-center', 'full-environment']);
    if (targets.some((target) => !applicationTargets.has(target) && !target.startsWith('workspace:'))) {
      let workspaces = [];
      try {
        const response = await fetch('/admin/import-export/transfers/offers', {credentials: 'same-origin', headers: {Accept: 'application/json'}, cache: 'no-store'});
        const payload = await response.json().catch(() => ({}));
        workspaces = response.ok && Array.isArray(payload.destination_workspaces) ? payload.destination_workspaces : [];
      } catch (_error) {
        workspaces = [];
      }
      const activeWorkspaceId = form.querySelector('[data-export-target-select]')?.dataset.activeWorkspaceId || '';
      const selection = await selectAutoCalculatedFieldWorkspaces(workspaces, 'request-destination', activeWorkspaceId ? [activeWorkspaceId] : []);
      if (!selection) return;
      selection.forEach((workspaceId) => requestData.append('workspace_ids', workspaceId));
    }
    showLoadingOverlay('Contacting source server', 'Registering the transfer request on the source server.');
    try {
      const response = await fetch('/admin/import-export/transfers/requests', {
        method: 'POST',
        body: requestData,
        credentials: 'same-origin',
        headers: {Accept: 'application/json'},
      });
      const responseType = response.headers.get('content-type') || '';
      if (response.redirected || !responseType.includes('application/json')) {
        throw new Error('Your session expired or the server restarted. Reload the page, log in again and retry the request.');
      }
      const payload = await response.json().catch(() => ({}));
      if (!response.ok || !payload.status_url) throw new Error(payload.detail || 'The transfer request could not be started.');
      hideLoadingOverlay();
      followServerTransfer({job_id: payload.job_id, status_url: payload.status_url, cancel_url: payload.cancel_url || '', direction: 'request'});
    } catch (error) {
      hideLoadingOverlay();
      showInfoDialog(error instanceof Error ? error.message : 'The transfer request could not be started.', {
        title: 'Transfer Request Error',
        tone: 'error',
      });
    }
  });
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    event.stopImmediatePropagation();
    if (!(form instanceof HTMLFormElement)) return;
    const formData = new FormData(form);
    if (selectedExportTargets(formData).includes('full-environment')) {
      const selection = await selectFullEnvironmentWorkspaces();
      if (selection === null) return;
      selection.workspaceIds.forEach((workspaceId) => formData.append('workspace_ids', workspaceId));
      formData.set('include_generated_outputs', String(selection.includeGeneratedOutputs));
    }
    if (!await confirmGeneratedOutputs(formData, 'Export')) return;
    if (!await resolveOutdatedExportWorkspaces(formData, 'Export')) return;
    showLoadingOverlay(form.dataset.loadingLabel, form.dataset.loadingCopy);
    try {
      const response = await fetch(form.action, {
        method: 'POST',
        body: formData,
        credentials: 'same-origin',
        headers: {Accept: 'application/json'},
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok || !payload.job_id || !payload.status_url) {
        throw new Error(payload.detail || 'The export package could not be started.');
      }
      const pollExport = async () => {
        const statusResponse = await fetch(payload.status_url, {credentials: 'same-origin', headers: {Accept: 'application/json'}});
        const status = await statusResponse.json().catch(() => ({}));
        if (!statusResponse.ok) throw new Error(status.detail || 'The export status could not be read.');
        if (status.status === 'ready' && status.download_url) {
          hideLoadingOverlay();
          const link = document.createElement('a');
          link.href = status.download_url;
          link.download = status.filename || 'drivetest-analyzer-export.zip';
          document.body.appendChild(link);
          link.click();
          link.remove();
          showInfoDialog('The package is ready. Your browser download has started and can be resumed if necessary.', {
            title: 'Export Package Ready',
            tone: 'info',
          });
          return;
        }
        if (status.status === 'failed') throw new Error(status.error || 'The export package could not be created.');
        setLoadingProgress(status.progress);
        // What the package is being made of now (such as the database of a workspace), and how far it got.
        const phase = status.phase ? `: ${status.phase}` : '';
        if (loadingCopy) loadingCopy.textContent = status.progress > 0
          ? `Preparing the export package on the server${phase} — approximately ${status.progress}% of source data archived.`
          : `Preparing the export package on the server${phase}. Large workspaces can take several minutes; you may keep this page open.`;
        window.setTimeout(() => { pollExport().catch(handleExportError); }, 1200);
      };
      const handleExportError = (error) => {
        hideLoadingOverlay();
        showInfoDialog(error instanceof Error ? error.message : 'The export package could not be created.', {
          title: 'Export Package Error',
          tone: 'error',
        });
      };
      pollExport().catch(handleExportError);
    } catch (error) {
      hideLoadingOverlay();
      showInfoDialog(error instanceof Error ? error.message : 'The export package could not be started.', {
        title: 'Export Package Error',
        tone: 'error',
      });
    }
  });
});

(() => {
  // Do not depend exclusively on a server-rendered marker: a stale outer page
  // in front of an updated Docker backend could otherwise receive offers but
  // never start the notification poll. The rendered role keeps other users
  // from making an endpoint request they are not authorised to perform.
  if (document.body.dataset.authenticatedRole !== 'super-admin') return;
  let reviewingOffer = false;
  let pollingOffers = false;
  // The dialog of an offer or a request answered on this page whose decision is not saved yet (a workspace choice).
  let takingDecision = '';
  let incomingOfferTimer = 0;
  let pendingOfferReminder = null;
  const showPendingOfferReminder = (text) => {
    if (!pendingOfferReminder) {
      pendingOfferReminder = document.createElement('button');
      pendingOfferReminder.type = 'button';
      pendingOfferReminder.className = 'incoming-transfer-reminder';
      pendingOfferReminder.addEventListener('click', () => { void pollIncomingTransferOffers(); });
      document.body.append(pendingOfferReminder);
    }
    pendingOfferReminder.textContent = text;
    pendingOfferReminder.hidden = false;
  };
  const hidePendingOfferReminder = () => { if (pendingOfferReminder) pendingOfferReminder.hidden = true; };
  // A transfer offer shows within seconds; hidden tabs ask rarely.
  const nextIncomingOfferPollDelay = () => document.hidden ? 30000 : 5000;
  const scheduleIncomingOfferPoll = (delay = nextIncomingOfferPollDelay()) => {
    window.clearTimeout(incomingOfferTimer);
    incomingOfferTimer = window.setTimeout(() => {
      pollIncomingTransferOffers().finally(() => scheduleIncomingOfferPoll());
    }, delay);
  };
  const INCOMING_TRANSFER_KEY = 'drivetest-analyzer:incoming-transfer';
  const readIncomingTransfer = () => {
    try { return JSON.parse(window.localStorage.getItem(INCOMING_TRANSFER_KEY) || 'null'); } catch (_error) { return null; }
  };
  const storeIncomingTransfer = (state) => {
    try {
      if (state) window.localStorage.setItem(INCOMING_TRANSFER_KEY, JSON.stringify(state));
      else window.localStorage.removeItem(INCOMING_TRANSFER_KEY);
    } catch (_error) { /* Ignore storage failures. */ }
  };
  let followingIncomingOfferId = '';
  // Follows an accepted incoming transfer, which runs on this server as a
  // background task. While the package is awaited or received its dialog can be
  // hidden; once the package has arrived, a blocking dialog keeps the
  // application out of use until the received data has replaced the current data.
  const followIncomingTransfer = (offerId, options = {}) => {
    if (!offerId || followingIncomingOfferId === offerId) return;
    followingIncomingOfferId = offerId;
    const stored = readIncomingTransfer();
    const resumed = stored?.offer_id === offerId ? stored : null;
    let state = {
      offer_id: offerId,
      block: options.block ?? resumed?.block ?? true,
      hidden: resumed ? Boolean(resumed.hidden) : Boolean(options.hidden),
      title: options.title || resumed?.title || 'Incoming server transfer',
    };
    storeIncomingTransfer(state);
    let dialogShown = false;
    let blocking = false;
    let rejectedRequests = 0;
    let reviewing = false;
    const closeDialog = () => {
      if (dialogShown) hideLoadingOverlay();
      dialogShown = false;
      blocking = false;
    };
    const finish = () => {
      if (readIncomingTransfer()?.offer_id === offerId) storeIncomingTransfer(null);
      closeDialog();
      followingIncomingOfferId = '';
    };
    const hideDialog = () => {
      state = {...state, hidden: true};
      storeIncomingTransfer(state);
      closeDialog();
    };
    const poll = async () => {
      // Another operation may have closed or taken over the shared dialog.
      if (dialogShown && (loadingOverlay?.hidden || loadingTitle?.textContent !== state.title)) {
        dialogShown = false;
        blocking = false;
      }
      const latest = readIncomingTransfer();
      if (latest?.offer_id === offerId) state = {...state, hidden: Boolean(latest.hidden)};
      let response;
      try {
        response = await fetch(`/admin/import-export/transfers/offers/${encodeURIComponent(offerId)}`, {
          credentials: 'same-origin', headers: {Accept: 'application/json'}, cache: 'no-store',
        });
      } catch (_error) {
        window.setTimeout(() => { void poll(); }, 5000);
        return;
      }
      const responseType = response.headers.get('content-type') || '';
      if (response.status === 401 || response.status === 403 || response.redirected || !responseType.includes('application/json')) {
        // A configuration swap during an import can reject a few requests.
        rejectedRequests += 1;
        if (rejectedRequests < 40) {
          window.setTimeout(() => { void poll(); }, 1500);
          return;
        }
        finish();
        showInfoDialog('Reload the page and log in again to see the result of the incoming transfer.', {title: 'Incoming server transfer', tone: 'info'});
        return;
      }
      rejectedRequests = 0;
      const offer = await response.json().catch(() => ({}));
      if (!response.ok) {
        finish();
        showInfoDialog(offer.detail || 'The transfer status could not be read.', {title: 'Incoming Transfer Error', tone: 'error'});
        return;
      }
      // The result is shown until it is closed in any tab or browser (not again once closed).
      const showResult = (title, open) => {
        if (offer.result_seen) return;
        showTransferResult(`result:${offerId}`, {
          statusUrl: `/admin/import-export/transfers/offers/${encodeURIComponent(offerId)}`,
          seenUrl: `/admin/import-export/transfers/offers/${encodeURIComponent(offerId)}/result-seen`, title,
        }, (options) => open({title, ...options}));
      };
      if (offer.status === 'ready') {
        finish();
        showResult('Incoming Transfer Complete', (options) => showImportSummary(
          offer.notice || 'The incoming transfer was imported successfully.', offer.notice_details, {...options, tone: 'info'},
        ));
        return;
      }
      if (['failed', 'rejected', 'expired', 'cancelled'].includes(offer.status)) {
        finish();
        showResult('Incoming Transfer Error', (options) => showInfoDialog(
          offer.error || 'The incoming transfer could not be completed.', {...options, tone: 'error'},
        ));
        return;
      }
      const previewKey = `preview:${offerId}`;
      if (offer.status === 'review' && offer.preview && !reviewing && transferDialogs.handledElsewhere(previewKey)) {
        // Decided in another tab: the transfer goes on as it was decided there.
        closeDialog();
        window.setTimeout(() => { void poll(); }, 1200);
        return;
      }
      if (offer.status === 'review' && offer.preview && !reviewing) {
        // The package arrived: nothing is imported until the packages to import are chosen in its preview.
        reviewing = true;
        closeDialog();
        const signal = transferDialogs.open(previewKey);
        const chosen = await showImportPreview(offer.preview, {
          // (The packages are listed below, so the title does not repeat them.)
          eyebrow: 'Incoming transfer preview', title: 'Incoming server transfer',
          intro: `${offer.source || 'The source server'} sent this package. Choose what to import, or reject the transfer.`,
          confirmLabel: 'Import selected', cancelLabel: 'Reject transfer', reject: true, signal,
        });
        transferDialogs.close(previewKey, signal);
        if (signal.aborted) {
          // Decided in another tab or browser: the transfer goes on as it was decided there.
          reviewing = false;
          window.setTimeout(() => { void poll(); }, 300);
          return;
        }
        transferDialogs.handled(previewKey);
        const decision = await fetch(`/admin/import-export/transfers/offers/${encodeURIComponent(offerId)}/preview/${chosen ? 'import' : 'reject'}`, {
          method: 'POST', credentials: 'same-origin',
          headers: {Accept: 'application/json', 'Content-Type': 'application/json'},
          body: JSON.stringify({packages: chosen || []}),
        }).catch(() => null);
        const result = decision ? await decision.json().catch(() => ({})) : {};
        // (Another page may have answered first: the transfer then goes on as it was decided there.)
        if (decision && !decision.ok && decision.status !== 409) showInfoDialog(result.detail || 'The decision could not be saved.', {title: 'Incoming server transfer', tone: 'error'});
        if (!decision || (!decision.ok && decision.status !== 409)) transferDialogs.released(previewKey);
        reviewing = false;
        window.setTimeout(() => { void poll(); }, 300);
        return;
      }
      const importing = offer.status === 'received' || offer.status === 'importing';
      if (importing && state.block) {
        if (!blocking) {
          showLoadingOverlay(state.title, 'Importing the received package.');
          dialogShown = true;
          blocking = true;
        }
      } else if (!state.hidden) {
        // Another operation's dialog is not replaced; the transfer dialog waits for it.
        if (!dialogShown && loadingOverlay?.hidden) {
          showLoadingOverlay(state.title, 'Waiting for the source server to start sending the package.');
          dialogShown = true;
          if (loadingHide instanceof HTMLButtonElement) {
            loadingHide.hidden = false;
            loadingHide.onclick = hideDialog;
          }
        }
      } else if (dialogShown && !blocking) {
        // Hidden from another tab.
        closeDialog();
      }
      if (dialogShown) {
        setLoadingProgress(offer.progress);
        if (loadingCopy) {
          const progress = offer.progress ? ` — ${offer.progress}%` : '';
          const sourcePhases = {
            'source creating package': 'The source server is creating the package',
            'source sending package': 'The source server is sending the package',
          };
          const copies = {
            accepted: sourcePhases[offer.phase] || 'Waiting for the source server to start sending the package',
            receiving: 'Receiving the package from the source server',
            received: 'Package received. Starting the import',
            review: 'Package received. Preparing the preview of what it would import',
            importing: `Importing the received package${offer.phase ? `: ${offer.phase}` : ''}`,
            cancelling: 'Cancelling the incoming transfer',
          };
          setLoadingTransferCopy(`${copies[offer.status] || 'Incoming transfer in progress'}${progress}.`);
        }
      }
      window.setTimeout(() => { void poll(); }, 1200);
    };
    void poll();
  };
  // The request of another server for content of this one: a super-admin accepts it, choosing the workspaces to send
  // when it names Full Workspaces or a Full Environment and the folders of a Full Workspace, or rejects it. On
  // acceptance this server creates the package and the requesting server downloads it; nothing changes here.
  const reviewTransferRequest = async (transferRequest, payload, escapeHtml, describeTransferItem) => {
    const targets = Array.isArray(transferRequest.targets) ? transferRequest.targets.map(String) : [];
    const applicationTargets = ['config', 'config-with-templates', 'users-access', 'ticket-center', 'full-environment', 'workspace'];
    const targetLabels = [...new Set(targets.map((target) => (target === 'workspace' ? 'Full Workspace' : describeTransferItem(target))))];
    const elementTargets = targets.filter((target) => !applicationTargets.includes(target));
    const workspaceNames = Array.isArray(transferRequest.workspaces) ? transferRequest.workspaces : [];
    const requester = transferRequest.requester || 'Another server';
    const requesterAddress = transferRequest.requester_address ? ` (${transferRequest.requester_address})` : '';
    const needsWorkspaces = Boolean(transferRequest.requires_source_workspaces);
    const fullWorkspace = targets.includes('workspace');
    const activeName = payload.active_workspace?.name || '';
    const listHtml = (labels) => `<ul class="incoming-transfer-contents">${labels.map((label) => `<li>${escapeHtml(label)}</li>`).join('')}</ul>`;
    const dialogKey = `request:${transferRequest.id}`;
    const signal = transferDialogs.open(dialogKey);
    confirmOverlay?.classList.add('incoming-transfer-confirm', 'incoming-transfer-offer');
    let accepted = false;
    try {
      const copyHtml = [
        `<p><strong>${escapeHtml(requester)}</strong>${escapeHtml(requesterAddress)} asks this server to send it:</p>`,
        listHtml(targetLabels),
        workspaceNames.length ? `<p>Workspaces named in the request: <strong>${workspaceNames.map(escapeHtml).join(', ')}</strong></p>` : '',
        elementTargets.length ? `<p>${activeName
          ? `The workspace elements are taken from the active workspace, <strong>${escapeHtml(activeName)}</strong>.`
          : 'Open the workspace to take the workspace elements from before accepting.'}</p>` : '',
        needsWorkspaces ? '<p>Next, choose the workspaces of this server to send.</p>' : '',
        fullWorkspace
          ? '<label class="confirm-option"><input type="checkbox" checked data-export-include-outputs><span>Output folder: generated designs and reports</span></label>'
            + '<label class="confirm-option"><input type="checkbox" checked data-export-include-input><span>Input folder: original CDR files, needed to reprocess datasets</span></label>'
          : '',
        '<p class="incoming-transfer-effect">On acceptance this server creates the package and the requesting server downloads it and reviews it before importing anything; nothing changes on this server.</p>',
      ].join('');
      accepted = await showConfirmDialog(
        `${requester}${requesterAddress} asks this server to send ${targetLabels.join(', ')}.`,
        {title: 'Transfer request', confirmLabel: 'Accept request', cancelLabel: 'Reject', copyHtml, signal},
      );
    } finally {
      confirmOverlay?.classList.remove('incoming-transfer-confirm', 'incoming-transfer-offer');
    }
    // Accepted or rejected in another tab or browser.
    if (signal.aborted) {
      transferDialogs.close(dialogKey, signal);
      hidePendingOfferReminder();
      return;
    }
    // Answered here: the other tabs close it while the decision is completed and saved.
    transferDialogs.handled(dialogKey);
    takingDecision = dialogKey;
    let saved = false;
    try {
      const included = (selector) => !(confirmCopy?.querySelector(selector) instanceof HTMLInputElement) || confirmCopy.querySelector(selector).checked;
      const decisionBody = {
        workspace_ids: [],
        include_generated_outputs: included('[data-export-include-outputs]'),
        include_input_files: included('[data-export-include-input]'),
      };
      if (accepted && needsWorkspaces) {
        const matchingIds = (payload.destination_workspaces || []).filter((workspace) =>
          workspaceNames.some((name) => String(name).toLowerCase() === workspace.name.toLowerCase())
        ).map((workspace) => workspace.id);
        const selection = await selectAutoCalculatedFieldWorkspaces(payload.destination_workspaces, 'request-source', matchingIds, {signal});
        // (The request is no longer pending: cancelled by the other server, or answered in another browser.)
        if (signal.aborted) return;
        if (!selection) accepted = false;
        else decisionBody.workspace_ids = selection;
      }
      const decision = await fetch(`/admin/import-export/transfers/requests/${encodeURIComponent(transferRequest.id)}/${accepted ? 'accept' : 'reject'}`, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {Accept: 'application/json', 'Content-Type': 'application/json'},
        body: JSON.stringify(decisionBody),
      });
      if (!decision.ok) {
        const error = await decision.json().catch(() => ({}));
        showInfoDialog(error.detail || 'The decision on the transfer request could not be saved.', {title: 'Transfer Request Error', tone: 'error'});
        return;
      }
      saved = true;
      hidePendingOfferReminder();
      if (accepted) {
        showInfoDialog(
          `The request was accepted. The package is created in the background and ${requester} downloads it; the Server card of the background tasks follows it.`,
          {title: 'Transfer request accepted', tone: 'info'},
        );
      }
    } finally {
      transferDialogs.close(dialogKey, signal);
      takingDecision = '';
      if (!saved && !signal.aborted) transferDialogs.released(dialogKey);
    }
  };
  // The dialogs open on this page that the server no longer has waiting (answered in another browser, or cancelled by
  // the other server) close: an offer or a request no longer pending, a preview no longer waiting for its confirmation.
  // Only the dialogs opened before the poll was sent (`sentAt`) are judged by its answer.
  const dismissHandledTransferDialogs = (payload, sentAt) => {
    const waiting = (list) => new Set((Array.isArray(list) ? list : []).map((item) => String(item?.id || '')));
    [['offer:', waiting(payload.offers)], ['request:', waiting(payload.requests)], ['preview:', waiting(payload.reviews)]].forEach(([prefix, ids]) => {
      transferDialogs.openKeys(prefix, sentAt).forEach((key) => {
        if (!ids.has(key.slice(prefix.length))) transferDialogs.dismiss(key);
      });
    });
  };
  // While a dialog of an offer or a request is open on this page, the poll only checks whether it is still waiting.
  let checkingOpenDecision = false;
  const checkOpenDecision = async () => {
    if (checkingOpenDecision) return;
    checkingOpenDecision = true;
    try {
      const sentAt = performance.now();
      const response = await fetch('/admin/import-export/transfers/offers', {credentials: 'same-origin', headers: {Accept: 'application/json'}, cache: 'no-store'});
      if (response.ok) dismissHandledTransferDialogs(await response.json(), sentAt);
    } catch (_error) {
      // Checked again by the next poll.
    } finally {
      checkingOpenDecision = false;
    }
  };
  const pollIncomingTransferOffers = async (preferredOfferId = '') => {
    if (reviewingOffer) {
      await checkOpenDecision();
      return;
    }
    if (pollingOffers) return;
    pollingOffers = true;
    try {
      const sentAt = performance.now();
      const response = await fetch('/admin/import-export/transfers/offers', {
        credentials: 'same-origin',
        headers: {Accept: 'application/json'},
        cache: 'no-store',
      });
      if (response.status === 401 || response.status === 403) {
        // A configuration swap during an import can reject one request. Keep
        // polling so a valid super-admin page recovers without being reloaded.
        return;
      }
      if (!response.ok) return;
      const payload = await response.json().catch(() => ({}));
      dismissHandledTransferDialogs(payload, sentAt);
      // The access requests and tickets the super-admin has not been told about ride on this poll.
      window.dispatchEvent(new CustomEvent('drivetest-analyzer:admin-notices', {detail: payload.admin_notices || null}));
      // A running import keeps every open page out of use, not only the page that accepted it.
      const activeImport = (Array.isArray(payload.active_imports) ? payload.active_imports : [])
        .find((item) => item?.id && item.kind !== 'auto-calculated-fields');
      if (activeImport) followIncomingTransfer(String(activeImport.id), {block: true});
      // A received transfer waits for a super-admin to confirm its preview, on whichever page is open.
      const review = (Array.isArray(payload.reviews) ? payload.reviews : []).find((item) => item?.id);
      if (review && !activeImport) followIncomingTransfer(String(review.id), {block: false});
      // (Those answered in another tab are not shown again.)
      const offers = (Array.isArray(payload.offers) ? payload.offers : [])
        .filter((candidate) => !transferDialogs.handledElsewhere(`offer:${candidate?.id}`));
      const offer = offers.find((candidate) => String(candidate?.id || '') === String(preferredOfferId)) || offers[0] || null;
      // The requests of other servers for content of this one wait for a super-admin too (after the offers).
      const requests = (Array.isArray(payload.requests) ? payload.requests : [])
        .filter((candidate) => !transferDialogs.handledElsewhere(`request:${candidate?.id}`));
      const transferRequest = offer ? null
        : requests.find((candidate) => String(candidate?.id || '') === String(preferredOfferId)) || requests[0] || null;
      if (!offer && !transferRequest) { hidePendingOfferReminder(); return; }
      // Keep a visible, durable reminder even if a browser blocks or delays
      // the confirmation dialog while this tab is in the background.
      showPendingOfferReminder(offer
        ? `Incoming transfer pending from ${offer.source || 'another server'} — review now`
        : `Transfer request pending from ${transferRequest.requester || 'another server'} — review now`);
      reviewingOffer = true;
      // The poll goes on while the dialog is open, to close it when it is answered in another browser.
      scheduleIncomingOfferPoll();
      const transferContentLabels = {
        config: 'Application Config',
        'config-with-templates': 'Application Config and PPT Templates',
        'users-access': 'Users & Access',
        users_access: 'Users & Access',
        'ticket-center': 'Ticket Center',
        ticket_center: 'Ticket Center',
        app_database: 'Application database',
        workspace: 'Full Workspace',
        'full-environment': 'Full Environment',
        designs: 'PPT Designs',
        'ppt-templates': 'PPT Templates',
        'mappings-reference-data': 'Mappings & Reference Data',
        'main-cities': 'Main Cities',
        'scoring-configuration': 'Scoring & GAP Analysis Methodologies',
        'auto-calculated-fields': 'Auto-calculated Fields',
        workspace_database: 'Workspace database',
        input: 'Input CDR files',
        output: 'Generated outputs',
        report_templates: 'PPT Templates',
        main_cities: 'Main Cities',
        mappings_reference_data: 'Mappings & Reference Data',
        scoring_configuration: 'Scoring & GAP Analysis Methodologies',
        auto_calculated_fields: 'Auto-calculated Fields',
        'query-builder-queries': 'Query Builder Queries',
        query_builder_queries: 'Query Builder Queries',
        'network-insights-favourites': 'Network Insights Favourites',
        network_insights_favourites: 'Network Insights Favourites',
        'assistant-glossary': 'AI Assistant Glossary',
        assistant_glossary: 'AI Assistant Glossary',
        'bundle-report-template-favourites': 'Report Definitions',
        bundle_report_template_favourites: 'Report Definitions',
        'scoring-favourite-scorings': 'Scoring & GAP Favourite Scorings',
        scoring_favourite_scorings: 'Scoring & GAP Favourite Scorings',
        'scoring-report-templates': 'Scoring & GAP Report Templates',
        scoring_report_templates: 'Scoring & GAP Report Templates',
        'scoring-export-panels': 'Scoring Export Panels',
        scoring_export_panels: 'Scoring Export Panels',
        'scoring-excluded-calls': 'Scoring Excluded Calls',
        scoring_excluded_calls: 'Scoring Excluded Calls',
        'reporting-jobs': 'Report Schedules',
        reporting_jobs: 'Report Schedules',
        'nq-call-tracking': 'NQ Call Tracking',
        nq_call_tracking: 'NQ Call Tracking',
        'nq-calls-configuration': 'NQ Calls Configuration',
        nq_calls_configuration: 'NQ Calls Configuration',
        'app-events': 'App Events',
        app_events: 'App Events',
      };
      const escapeHtml = (value) => String(value ?? '').replace(/[&<>'"]/g, (character) => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[character]));
      // (An element without a label here is named from its key, each word with its capital.)
      const describeTransferItem = (item) => transferContentLabels[String(item)]
        || String(item).replaceAll('-', ' ').replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase());
      if (transferRequest) {
        await reviewTransferRequest(transferRequest, payload, escapeHtml, describeTransferItem);
        return;
      }
      const targetLabels = [...new Set((Array.isArray(offer.targets) && offer.targets.length ? offer.targets : [offer.kind]).map(describeTransferItem))];
      // Workspace parts already listed as their own target are not repeated.
      const componentLabels = [...new Set((Array.isArray(offer.workspace_components) ? offer.workspace_components : []).map(describeTransferItem))]
        .filter((label) => !targetLabels.includes(label));
      const listHtml = (labels) => `<ul class="incoming-transfer-contents">${labels.map((label) => `<li>${escapeHtml(label)}</li>`).join('')}</ul>`;
      const workspaceNames = Array.isArray(offer.workspaces) ? offer.workspaces : [];
      const sourceAddress = offer.source_address ? ` (${offer.source_address})` : '';
      const dialogKey = `offer:${offer.id}`;
      const signal = transferDialogs.open(dialogKey);
      confirmOverlay?.classList.add('incoming-transfer-confirm', 'incoming-transfer-offer');
      let accepted = false;
      try {
        const importEffect = offer.kind === 'auto-calculated-fields'
          ? 'Next, choose the destination workspaces. After reception, matching field names will be updated and their applicable CDR tables will be materialized in the background.'
          : offer.kind === 'ppt-templates'
            ? 'Next, choose the destination workspaces. The original workspace will be preselected when present. Matching templates will be overwritten; CDR tables will not be rebuilt.'
            : offer.kind === 'designs'
              ? 'Next, choose the destination workspaces. The original workspace will be preselected when present. PPT definitions and saved filters will be restored; generated caches are not transferred.'
            : offer.kind === 'mappings-reference-data'
              ? 'Next, choose the destination workspaces. Their complete Operator/Vendor aliases, order and theme colors will be replaced without modifying stored CDR values.'
          : 'After the complete package is received, it will be imported automatically and may overwrite matching configuration or workspaces.';
        // Input or Output files not sent that this server does not hold: those folders will be empty.
        const folderWarnings = Array.isArray(offer.unsent_folder_warnings) ? offer.unsent_folder_warnings : [];
        const copyHtml = [
          `<p><strong>${escapeHtml(offer.source)}</strong>${escapeHtml(sourceAddress)} wants to transfer to this server:</p>`,
          workspaceNames.length ? `<p>Workspaces: <strong>${workspaceNames.map(escapeHtml).join(', ')}</strong></p>` : '',
          listHtml(targetLabels),
          componentLabels.length ? `<p>Including from each workspace:</p>${listHtml(componentLabels)}` : '',
          ...folderWarnings.map((warning) => `<p class="incoming-transfer-warning">⚠ ${escapeHtml(warning)}</p>`),
          `<p class="incoming-transfer-effect">${escapeHtml(importEffect)}</p>`,
        ].join('');
        accepted = await showConfirmDialog(
          `${offer.source}${sourceAddress} wants to transfer ${targetLabels.join(', ')} to this server.`,
          {title: 'Incoming server transfer', confirmLabel: 'Accept transfer', cancelLabel: 'Reject', copyHtml, signal},
        );
      } finally {
        confirmOverlay?.classList.remove('incoming-transfer-confirm', 'incoming-transfer-offer');
      }
      // Accepted or rejected in another tab or browser.
      if (signal.aborted) {
        transferDialogs.close(dialogKey, signal);
        hidePendingOfferReminder();
        return;
      }
      // Answered here: the other tabs close it while the decision is completed and saved.
      transferDialogs.handled(dialogKey);
      takingDecision = dialogKey;
      let saved = false;
      try {
        let destinationWorkspaceIds = [];
        if (accepted && (offer.requires_destination_workspaces || ['auto-calculated-fields', 'ppt-templates', 'designs', 'mappings-reference-data'].includes(offer.kind))) {
          const matchingIds = (payload.destination_workspaces || []).filter((workspace) =>
            (offer.workspaces || []).some((name) => String(name).toLowerCase() === workspace.name.toLowerCase())
          ).map((workspace) => workspace.id);
          const selection = await selectAutoCalculatedFieldWorkspaces(payload.destination_workspaces, offer.kind, matchingIds, {signal});
          // (The offer is no longer pending: cancelled by the other server, or answered in another browser.)
          if (signal.aborted) return;
          if (!selection) accepted = false;
          else destinationWorkspaceIds = selection;
        }
        const action = accepted ? 'accept' : 'reject';
        const decision = await fetch(`/admin/import-export/transfers/offers/${encodeURIComponent(offer.id)}/${action}`, {
          method: 'POST',
          credentials: 'same-origin',
          headers: {Accept: 'application/json', 'Content-Type': 'application/json'},
          body: JSON.stringify({workspace_ids: destinationWorkspaceIds}),
        });
        if (!decision.ok) {
          const error = await decision.json().catch(() => ({}));
          showInfoDialog(error.detail || 'The transfer decision could not be saved.', {title: 'Incoming Transfer Error'});
        } else if (accepted) {
          saved = true;
          hidePendingOfferReminder();
          if (offer.kind === 'auto-calculated-fields') {
            hideLoadingOverlay();
            showInfoDialog(
              'The transfer was accepted. Reception, import and materialization will continue in the background for the selected workspaces.',
              {title: 'Auto-calculated Fields transfer accepted'},
            );
            followIncomingTransfer(String(offer.id), {block: false, hidden: true});
          } else {
            followIncomingTransfer(String(offer.id), {block: true});
          }
        } else {
          saved = true;
          hidePendingOfferReminder();
        }
      } finally {
        transferDialogs.close(dialogKey, signal);
        takingDecision = '';
        if (!saved && !signal.aborted) transferDialogs.released(dialogKey);
      }
    } catch (_error) {
      // A transient polling failure should not interrupt the Admin page.
    } finally {
      reviewingOffer = false;
      pollingOffers = false;
    }
  };
  window.addEventListener('drivetest-analyzer:review-incoming-transfer', (event) => {
    // The Server card is a durable fallback for browsers which delayed
    // the automatic prompt while the page was in the background.
    const offerId = String(event?.detail?.offerId || '');
    if (reviewingOffer || pollingOffers) {
      scheduleIncomingOfferPoll(0);
      return;
    }
    void pollIncomingTransferOffers(offerId);
  });
  document.querySelectorAll('[data-recovered-transfer-import]').forEach((button) => {
    button.addEventListener('click', async () => {
      const offerId = button.dataset.recoveredTransferImport;
      if (!offerId) return;
      button.disabled = true;
      showLoadingOverlay('Importing recovered transfer', 'Preparing the recovered package for import.');
      try {
        const response = await fetch(`/admin/import-export/transfers/recoveries/${encodeURIComponent(offerId)}/import`, {
          method: 'POST', credentials: 'same-origin', headers: {Accept: 'application/json'},
        });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(payload.detail || 'The recovered transfer could not be imported.');
        hideLoadingOverlay();
        followIncomingTransfer(String(offerId), {block: true, title: 'Importing recovered transfer'});
      } catch (error) {
        hideLoadingOverlay();
        button.disabled = false;
        showInfoDialog(error instanceof Error ? error.message : 'The recovered transfer could not be imported.', {title: 'Recovered Transfer Error', tone: 'error'});
      }
    });
  });
  document.querySelectorAll('[data-recovered-transfer-delete]').forEach((button) => {
    button.addEventListener('click', async () => {
      const offerId = button.dataset.recoveredTransferDelete;
      if (!offerId) return;
      const confirmed = await showConfirmDialog('Delete this recovered transfer package permanently? It will no longer be available to import.', {
        title: 'Delete recovered package', confirmLabel: 'Delete package', tone: 'danger',
      });
      if (!confirmed) return;
      button.disabled = true;
      try {
        const response = await fetch(`/admin/import-export/transfers/recoveries/${encodeURIComponent(offerId)}/delete`, {
          method: 'POST', credentials: 'same-origin', headers: {Accept: 'application/json'},
        });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(payload.detail || 'The recovered transfer package could not be deleted.');
        document.querySelector(`[data-recovered-transfer-row="${CSS.escape(offerId)}"]`)?.remove();
      } catch (error) {
        button.disabled = false;
        showInfoDialog(error instanceof Error ? error.message : 'The recovered transfer package could not be deleted.', {title: 'Recovered Transfer Error', tone: 'error'});
      }
    });
  });
  window.addEventListener('focus', () => scheduleIncomingOfferPoll(0));
  window.addEventListener('online', () => scheduleIncomingOfferPoll(0));
  document.addEventListener('visibilitychange', () => { if (!document.hidden) scheduleIncomingOfferPoll(0); });
  window.addEventListener('pagehide', () => {
    window.clearTimeout(incomingOfferTimer);
    // Closed before the decision taken here was saved: the other tabs may show its dialog again.
    if (takingDecision) transferDialogs.released(takingDecision);
  });
  const resumedIncomingTransfer = readIncomingTransfer();
  if (resumedIncomingTransfer?.offer_id) followIncomingTransfer(String(resumedIncomingTransfer.offer_id));
  scheduleIncomingOfferPoll(0);
})();

// Super-admins are told of the access requests waiting for activation and of the new tickets of Ticket Center they have
// not been told about, after signing in and while signed in: the poll of incoming transfer offers reports their ids, and
// the page shows them in a dialog like that of an incoming transfer. Each item is told once: closing the dialog, or
// opening Access Requests or Ticket Center from it, records them as seen on the server. The dialog is updated in place, and waits
// while another dialog or a running operation is shown.
(() => {
  if (document.body.dataset.authenticatedRole !== 'super-admin') return;
  if ('embeddedTemplateEditor' in document.body.dataset || 'embeddedDatasetPreview' in document.body.dataset) return;
  const escapeHtml = (value) => String(value ?? '').replace(/[&<>'"]/g, (character) => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[character]));
  const counted = (count, noun) => `${count} ${noun}${count === 1 ? '' : 's'}`;
  let dialog = null;
  let notices = null;
  let shownIds = '';
  // A poll answered before the choice was recorded does not open the dialog again.
  let acknowledgedIds = '';
  let loading = false;
  const otherDialogOpen = () => [...document.querySelectorAll('.confirm-overlay:not([hidden])')].some((overlay) => overlay !== dialog?.overlay)
    || [...document.querySelectorAll('dialog[open]')].some((element) => element.matches(':modal'))
    || Boolean(loadingOverlay && !loadingOverlay.hidden);
  const close = () => {
    if (dialog) window.removeEventListener('keydown', dialog.onKeydown);
    dialog?.overlay.remove();
    dialog = null;
    notices = null;
    shownIds = '';
    if (!document.querySelector('.confirm-overlay:not([hidden])')) document.body.classList.remove('loading-active');
  };
  const choose = async (choice) => {
    const told = notices;
    acknowledgedIds = shownIds;
    close();
    try {
      await fetch('/api/admin-notices/seen', {
        method: 'POST', credentials: 'same-origin',
        headers: {Accept: 'application/json', 'Content-Type': 'application/json'},
        body: JSON.stringify({
          choice,
          access_requests: (told?.access_requests || []).map((item) => item.key),
          tickets: (told?.tickets || []).map((ticket) => ticket.key),
        }),
      });
    } catch (_error) { /* Told again by the next poll. */ }
    if (choice === 'access-requests') window.location.href = told?.access_requests_url || '/super-admin#users';
    else if (choice === 'ticket-center') window.location.href = told?.ticket_center_url || '/tickets';
  };
  const render = () => {
    const requests = notices.access_requests || [];
    const tickets = notices.tickets || [];
    if (!dialog) {
      const overlay = document.createElement('div');
      overlay.className = 'confirm-overlay incoming-transfer-confirm incoming-transfer-offer admin-notices-overlay';
      overlay.innerHTML = '<section class="confirm-panel" role="dialog" aria-modal="true" aria-labelledby="admin-notices-title">'
        + '<div class="confirm-icon" aria-hidden="true">!</div><p class="eyebrow">Administrator notice</p>'
        + '<h3 id="admin-notices-title"></h3><div class="admin-notices-copy"></div><div class="confirm-actions">'
        + '<button type="button" class="ghost-link confirm-cancel" data-admin-notices-choice="close">Close</button>'
        + '<button type="button" class="warning-button" data-admin-notices-choice="ticket-center"></button>'
        + '<button type="button" class="danger-button" data-admin-notices-choice="access-requests">Open Access Requests</button>'
        + '</div></section>';
      overlay.addEventListener('click', (event) => {
        const button = event.target.closest('[data-admin-notices-choice]');
        if (button) void choose(button.dataset.adminNoticesChoice);
        else if (event.target === overlay) void choose('close');
      });
      // Escape closes it, unless another dialog is open over it.
      const onKeydown = (event) => { if (event.key === 'Escape' && !otherDialogOpen()) void choose('close'); };
      window.addEventListener('keydown', onKeydown);
      document.body.append(overlay);
      document.body.classList.add('loading-active');
      dialog = {overlay, onKeydown, title: overlay.querySelector('h3'), copy: overlay.querySelector('.admin-notices-copy')};
    }
    const listHtml = (items) => `<ul class="incoming-transfer-contents">${items.join('')}</ul>`;
    dialog.title.textContent = requests.length && tickets.length ? 'New access requests and tickets'
      : requests.length ? 'New access requests' : 'New tickets';
    dialog.copy.innerHTML = [
      requests.length ? `<p><strong>${escapeHtml(counted(requests.length, 'access request'))} pending activation</strong></p>${listHtml(requests.map((item) => (
        `<li><strong>${escapeHtml(item.name)}</strong> · ${escapeHtml(item.username)} · ${escapeHtml(item.requested_at)}</li>`)))}` : '',
      tickets.length ? `<p><strong>${escapeHtml(counted(tickets.length, 'new ticket'))}</strong></p>${listHtml(tickets.map((ticket) => (
        `<li><strong>#${escapeHtml(ticket.id)} ${escapeHtml(ticket.title)}</strong> · ${escapeHtml(ticket.type || 'Bug')} · ${escapeHtml(ticket.priority)} · ${escapeHtml(ticket.reported_by)}</li>`)))}` : '',
      `<p class="incoming-transfer-effect">${requests.length ? 'Activate the users in Admin → Users. ' : ''}You will not be told about these again.</p>`,
    ].join('');
    // The first button opens what is listed first; Open Ticket Center (by its title in Interface Settings) is the second
    // one when both are listed.
    const access = dialog.overlay.querySelector('[data-admin-notices-choice="access-requests"]');
    const ticketsButton = dialog.overlay.querySelector('[data-admin-notices-choice="ticket-center"]');
    ticketsButton.textContent = `Open ${notices.ticket_center_title || 'Ticket Center'}`;
    access.hidden = !requests.length;
    ticketsButton.hidden = !tickets.length;
    ticketsButton.className = requests.length ? 'warning-button' : 'danger-button';
    (requests.length ? access : ticketsButton).focus();
  };
  const refresh = async (ids) => {
    const key = JSON.stringify([ids?.access_requests || [], ids?.tickets || []]);
    const empty = !(ids?.access_requests?.length || ids?.tickets?.length);
    // Told in another tab, or no longer pending: the open dialog closes without recording anything.
    if (empty) { if (dialog) close(); return; }
    if (loading || key === shownIds || key === acknowledgedIds || (!dialog && otherDialogOpen())) return;
    loading = true;
    try {
      const response = await fetch('/api/admin-notices', {credentials: 'same-origin', headers: {Accept: 'application/json'}, cache: 'no-store'});
      if (!response.ok) return;
      const latest = await response.json();
      if (!latest?.access_requests?.length && !latest?.tickets?.length) { if (dialog) close(); return; }
      if (!dialog && otherDialogOpen()) return;
      notices = latest;
      shownIds = key;
      render();
    } catch (_error) {
      // Asked again by the next poll.
    } finally {
      loading = false;
    }
  };
  window.addEventListener('drivetest-analyzer:admin-notices', (event) => { void refresh(event.detail); });
})();

// The transfer itself is server-side, so a page reload resumes following it:
// its dialog comes back unless it was hidden, and its result is always shown.
(() => {
  if (!document.querySelector('[data-server-transfer-listener]')) return;
  const saved = readActiveServerTransfer();
  if (saved?.status_url) followServerTransfer(saved);
})();

document.querySelectorAll('form[data-loading-label]').forEach((form) => {
  form.addEventListener('submit', (event) => {
    if (form.dataset.downloadForm === '1') {
      event.preventDefault();
      submitDownloadForm(form);
      return;
    }
    if (window.location.pathname === '/datasets-analysis' && form.id === 'datasets-analysis-dataset-form') {
      event.preventDefault();
      const params = buildDatasetsAnalysisParamsFromForm(form);
      if (!navigateToPersistedDatasetAnalysis(
        params.get('dataset_id'),
        params.get('input_kind'),
        form.dataset.loadingLabel,
      )) {
        showLoadingOverlay(form.dataset.loadingLabel, form.dataset.loadingCopy);
        replaceLocation(buildDatasetAnalysisUrl(params));
      }
      return;
    }
    if (window.location.pathname === '/datasets-analysis' && form.id === 'datasets-analysis-filters-form') {
      event.preventDefault();
      const globalCdfSelect = document.querySelector('[data-global-cdf-grouping-select]');
      const globalAggregationSelect = document.querySelector('[data-global-aggregation-select]');
      syncDatasetsAnalysisHiddenControl('cdf_grouping', globalCdfSelect?.value || 'all');
      syncDatasetsAnalysisHiddenControl('aggregation', globalAggregationSelect?.value || 'all');
      const params = buildDatasetsAnalysisParamsFromForm(form);
      params.set('load', '1');
      params.delete('cdf_overrides');
      persistActiveDatasetState(params);
      showLoadingOverlay(form.dataset.loadingLabel);
      window.location.search = params.toString();
      return;
    }
    showLoadingOverlay(form.dataset.loadingLabel, form.dataset.loadingCopy);
  });
});

function showConfirmDialog(message, options = {}) {
  if (!confirmOverlay || !confirmTitle || !confirmCopy || !confirmAccept || !confirmCancel) {
    const accepted = window.confirm(message || 'Are you sure?');
    if (options.secondaryLabel || options.tertiaryLabel) {
      if (accepted) return Promise.resolve('confirm');
      if (options.secondaryLabel && window.confirm(`${options.secondaryLabel} instead?`)) return Promise.resolve('secondary');
      return Promise.resolve(options.tertiaryLabel && window.confirm(`${options.tertiaryLabel} instead?`) ? 'tertiary' : null);
    }
    return Promise.resolve(options.optionLabel ? {accepted, optionChecked: Boolean(options.optionChecked)} : accepted);
  }

  confirmTitle.textContent = options.title || 'Confirm action';
  if (options.copyHtml) confirmCopy.innerHTML = options.copyHtml;
  else confirmCopy.textContent = message || options.copy || 'Are you sure you want to continue?';
  confirmAccept.textContent = options.confirmLabel || 'Confirm';
  confirmCancel.textContent = options.cancelLabel || 'Cancel';
  confirmCancel.hidden = options.hideCancel === true;
  const hasSecondary = Boolean(options.secondaryLabel && confirmSecondary);
  const hasTertiary = Boolean(options.tertiaryLabel && confirmTertiary);
  const hasAlternatives = hasSecondary || hasTertiary;
  confirmOverlay.classList.toggle('confirm-wide-actions', hasAlternatives && options.wideActions === true);
  confirmOverlay.classList.toggle('confirm-four-actions', hasTertiary);
  // A variant styles the buttons for one kind of choice, such as 'document-format' (PowerPoint or Word).
  const variantClass = options.variant ? `confirm-variant-${options.variant}` : '';
  if (variantClass) confirmOverlay.classList.add(variantClass);
  if (confirmSecondary) {
    confirmSecondary.textContent = options.secondaryLabel || 'Alternative';
    confirmSecondary.hidden = !hasSecondary;
  }
  if (confirmTertiary) {
    confirmTertiary.textContent = options.tertiaryLabel || 'Alternative';
    confirmTertiary.hidden = !hasTertiary;
  }
  const hasOption = Boolean(options.optionLabel && confirmOption && confirmOptionInput && confirmOptionLabel);
  if (hasOption) {
    confirmOptionLabel.textContent = options.optionLabel;
    confirmOptionLabel.title = options.optionTitle || '';
    confirmOptionInput.checked = Boolean(options.optionChecked);
    confirmOption.hidden = false;
  }
  // Over an open modal dialog (in the top layer, the rest of the page inert) the panel opens inside it.
  const modal = [...document.querySelectorAll('dialog[open]')].reverse().find((dialog) => dialog.matches(':modal'));
  const home = {parent: confirmOverlay.parentNode, next: confirmOverlay.nextSibling};
  if (modal) modal.append(confirmOverlay);
  confirmOverlay.hidden = false;
  document.body.classList.add('loading-active');

  return new Promise((resolve) => {
    const close = (accepted) => {
      confirmOverlay.hidden = true;
      if (modal) home.parent.insertBefore(confirmOverlay, home.next);
      document.body.classList.remove('loading-active');
      confirmAccept.removeEventListener('click', handleAccept);
      confirmCancel.removeEventListener('click', handleCancel);
      confirmSecondary?.removeEventListener('click', handleSecondary);
      confirmTertiary?.removeEventListener('click', handleTertiary);
      confirmOverlay.removeEventListener('click', handleBackdrop);
      window.removeEventListener('keydown', handleKeydown);
      confirmCancel.hidden = false;
      confirmCancel.textContent = 'Cancel';
      confirmOverlay.classList.remove('confirm-wide-actions');
      confirmOverlay.classList.remove('confirm-four-actions');
      if (variantClass) confirmOverlay.classList.remove(variantClass);
      if (confirmSecondary) {
        confirmSecondary.hidden = true;
        confirmSecondary.textContent = 'Alternative';
      }
      if (confirmTertiary) {
        confirmTertiary.hidden = true;
        confirmTertiary.textContent = 'Alternative';
      }
      const optionChecked = hasOption && Boolean(confirmOptionInput?.checked);
      if (confirmOption) confirmOption.hidden = true;
      if (confirmOptionInput) confirmOptionInput.checked = false;
      if (confirmOptionLabel) confirmOptionLabel.title = '';
      options.signal?.removeEventListener('abort', handleCancel);
      resolve(hasAlternatives ? accepted : (hasOption ? {accepted, optionChecked} : accepted));
    };

    const handleAccept = () => close(hasAlternatives ? 'confirm' : true);
    const handleSecondary = () => close('secondary');
    const handleTertiary = () => close('tertiary');
    // (`options.signal` closes it from outside, as if cancelled: answered in another tab.)
    const handleCancel = () => close(hasAlternatives ? null : false);
    const handleBackdrop = (event) => {
      if (event.target === confirmOverlay) {
        close(hasAlternatives ? null : false);
      }
    };
    const handleKeydown = (event) => {
      if (event.key === 'Escape') {
        // Only the panel closes, not the dialog it opened over.
        event.preventDefault();
        close(hasAlternatives ? null : false);
      }
    };

    confirmAccept.addEventListener('click', handleAccept);
    confirmCancel.addEventListener('click', handleCancel);
    confirmSecondary?.addEventListener('click', handleSecondary);
    confirmTertiary?.addEventListener('click', handleTertiary);
    confirmOverlay.addEventListener('click', handleBackdrop);
    window.addEventListener('keydown', handleKeydown);
    options.signal?.addEventListener('abort', handleCancel, {once: true});
    if (options.signal?.aborted) handleCancel();
    else confirmAccept.focus();
  });
}

// A text asked in the application's dialog instead of the browser's prompt: the text, or null when it is cancelled.
// Enter accepts it and Escape cancels it.
async function showTextInputDialog(message, options = {}) {
  if (!confirmOverlay || !confirmCopy) {
    const text = window.prompt(message, options.value || '');
    if (options.secondaryLabel) return text === null ? null : {choice: 'confirm', value: text};
    return text === null ? null : text;
  }
  // An edit, not a warning: a pencil and the eyebrow of the request instead of the confirmation ones, given back after.
  const panel = confirmOverlay.querySelector('.confirm-panel');
  const icon = panel?.querySelector('.confirm-icon');
  const eyebrow = panel?.querySelector('.eyebrow');
  const shown = {icon: icon?.textContent, eyebrow: eyebrow?.textContent};
  if (icon) icon.textContent = '✎';
  if (eyebrow) eyebrow.textContent = options.eyebrow || 'Edit';
  const pending = showConfirmDialog(message, {
    ...options,
    variant: 'text-input',
    copyHtml: '<label class="confirm-text-field"><span class="confirm-text-label"></span>'
      + '<input type="text" class="confirm-text-input" autocomplete="off" spellcheck="false"></label>',
  });
  const label = confirmCopy.querySelector('.confirm-text-label');
  const input = confirmCopy.querySelector('.confirm-text-input');
  label.textContent = message;
  input.value = options.value || '';
  if (options.placeholder) input.placeholder = options.placeholder;
  if (options.maxLength) input.maxLength = options.maxLength;
  if (options.reference instanceof Node) {
    // What the text is about (for example the filters of a Saved Scoring being named), shown above the field.
    const reference = document.createElement('div');
    reference.className = 'confirm-text-reference';
    reference.append(options.reference);
    label.parentElement.before(reference);
  }
  if (options.note) {
    const note = document.createElement('small');
    note.className = 'confirm-text-note';
    note.textContent = options.note;
    input.after(note);
  }
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      confirmAccept.click();
    }
  });
  input.focus();
  input.select();
  const accepted = await pending;
  if (icon) icon.textContent = shown.icon;
  if (eyebrow) eyebrow.textContent = shown.eyebrow;
  // With another button (secondaryLabel): the button chosen ('confirm' or 'secondary') and the text.
  if (options.secondaryLabel) return accepted ? {choice: accepted, value: input.value} : null;
  return accepted ? input.value : null;
}

document.querySelectorAll('form[action="/workspace/calculated-dimensions/import"]').forEach((form) => {
  form.addEventListener('submit', async (event) => {
    if (form.dataset.confirmed === '1') {
      delete form.dataset.confirmed;
      return;
    }
    event.preventDefault();
    const fileInput = form.querySelector('input[name="dimensions_file"]');
    const file = fileInput instanceof HTMLInputElement ? fileInput.files?.[0] : null;
    if (!file) return;

    let imported;
    try {
      imported = JSON.parse(await file.text());
      if (!Array.isArray(imported)) throw new Error('The selected JSON must contain an array of auto-calculated fields.');
    } catch (error) {
      showInfoDialog(error instanceof Error ? error.message : 'The selected JSON could not be read.', {
        title: 'Auto-calculated Fields import', tone: 'error',
      });
      return;
    }

    const panel = form.closest('[data-acf-panel]');
    let current = [];
    try { current = JSON.parse(panel?.dataset.fields || '[]'); } catch (_error) { current = []; }
    const currentNames = new Set(current.map((item) => String(item?.name || '').trim().toLocaleLowerCase()).filter(Boolean));
    const overwritten = [...new Set(imported
      .map((item) => String(item?.name || '').trim())
      .filter((name) => name && currentNames.has(name.toLocaleLowerCase())))];
    const fieldCount = imported.length;
    const message = overwritten.length
      ? `This file contains ${fieldCount} auto-calculated field${fieldCount === 1 ? '' : 's'}. ${overwritten.length} already exist${overwritten.length === 1 ? 's' : ''} in this workspace and will be overwritten: ${overwritten.join(', ')}. Applicable CDR tables will then be updated in the background. Continue?`
      : `This will import ${fieldCount} auto-calculated field${fieldCount === 1 ? '' : 's'} into this workspace. Applicable CDR tables will then be updated in the background. Continue?`;
    const escapeHtml = (value) => String(value).replace(/[&<>'"]/g, (character) => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', "'":'&#39;', '"':'&quot;'}[character]));
    const copyHtml = overwritten.length
      ? `This file contains ${fieldCount} auto-calculated field${fieldCount === 1 ? '' : 's'}.<br><strong>${overwritten.length} existing field${overwritten.length === 1 ? '' : 's'} will be overwritten:</strong><br>${overwritten.map((name) => `<strong>• ${escapeHtml(name)}</strong>`).join('<br>')}<br><br>Applicable CDR tables will then be updated in the background. Continue?`
      : null;
    const accepted = await showConfirmDialog(message, {
      title: overwritten.length ? 'Overwrite Auto-calculated Fields?' : 'Import Auto-calculated Fields',
      confirmLabel: overwritten.length ? 'Overwrite and Import' : 'Import',
      tone: overwritten.length ? 'warning' : 'info',
      copyHtml,
    });
    if (!accepted) return;
    form.dataset.confirmed = '1';
    const submit = form.querySelector('button[type="submit"]');
    if (submit instanceof HTMLButtonElement) submit.disabled = true;
    HTMLFormElement.prototype.submit.call(form);
  });
});

function showCatalogueInsertChoice(slide) {
  if (!catalogueInsertOverlay || !catalogueInsertTitle || !catalogueInsertCopy || !catalogueInsertChart || !catalogueInsertSlide || !catalogueInsertCancel) {
    const response = window.prompt(`Slide ${slide}: type chart to add a chart, or slide to add a new slide.`, 'chart');
    return Promise.resolve(response?.trim().toLocaleLowerCase() === 'slide' ? 'slide' : response?.trim().toLocaleLowerCase() === 'chart' ? 'chart' : null);
  }
  catalogueInsertTitle.textContent = `Add after slide ${slide}`;
  catalogueInsertCopy.textContent = 'Add another chart to this slide, or insert a new blank slide after it. A new slide renumbers the following slides.';
  catalogueInsertOverlay.hidden = false;
  document.body.classList.add('loading-active');
  return new Promise((resolve) => {
    const close = (choice) => {
      catalogueInsertOverlay.hidden = true;
      document.body.classList.remove('loading-active');
      catalogueInsertChart.removeEventListener('click', addChart);
      catalogueInsertSlide.removeEventListener('click', addSlide);
      catalogueInsertCancel.removeEventListener('click', cancel);
      catalogueInsertOverlay.removeEventListener('click', backdrop);
      window.removeEventListener('keydown', keyboard);
      resolve(choice);
    };
    const addChart = () => close('chart');
    const addSlide = () => close('slide');
    const cancel = () => close(null);
    const backdrop = (event) => { if (event.target === catalogueInsertOverlay) cancel(); };
    const keyboard = (event) => { if (event.key === 'Escape') cancel(); };
    catalogueInsertChart.addEventListener('click', addChart);
    catalogueInsertSlide.addEventListener('click', addSlide);
    catalogueInsertCancel.addEventListener('click', cancel);
    catalogueInsertOverlay.addEventListener('click', backdrop);
    window.addEventListener('keydown', keyboard);
    catalogueInsertChart.focus();
  });
}

// The summary of an import or transfer: what it imported, and for each element the items it renamed (before and after).
// The counts of an import message that say what it added (``2 new``, ``1 new comment``) and what it updated (``3 updated``,
// ``updated``, ``updated in 1``), highlighted each in its colour; the other text stays as it is.
const IMPORT_COUNTS = /(\b[1-9]\d* new(?: (?:comments?|screenshots?))?\b)|(\b[1-9]\d* updated\b|\bupdated in [1-9]\d*\b|(?<=: |\()updated\b)|(\b[1-9]\d* removed\b)/g;

function importCountsNodes(text) {
  const nodes = [];
  let last = 0;
  for (const match of String(text || '').matchAll(IMPORT_COUNTS)) {
    if (match.index > last) nodes.push(document.createTextNode(text.slice(last, match.index)));
    const mark = document.createElement('mark');
    mark.className = match[1] ? 'import-count-new' : match[3] ? 'import-count-removed' : 'import-count-updated';
    mark.textContent = match[0];
    nodes.push(mark);
    last = match.index + match[0].length;
  }
  if (last < String(text || '').length) nodes.push(document.createTextNode(String(text).slice(last)));
  return nodes;
}

function importSummaryContent(details) {
  const content = document.createElement('div');
  content.className = 'import-summary';
  const element = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const packages = details.packages || [];
  if (packages.length) {
    const section = element('section', 'import-summary-section');
    const heading = element('h4');
    heading.append(element('span', '', 'Imported'), element('span', 'import-summary-count', packages.length === 1 ? '1 package' : `${packages.length} packages`));
    const list = element('ul', 'import-summary-packages');
    packages.forEach((line) => {
      const item = element('li');
      item.append(...importCountsNodes(line));
      list.append(item);
    });
    section.append(heading, list);
    content.append(section);
  }
  (details.sections || []).forEach((entry) => {
    const items = entry.items || [];
    const changes = items.filter((item) => item.from !== undefined);
    // The updated items of an element, each with what changed in it.
    const updated = items.filter((item) => Array.isArray(item.changes));
    const notes = items.filter((item) => item.from === undefined && !Array.isArray(item.changes));
    // The sections of the items a preview would add or remove (only listed) take the colour of the new or removed
    // counts, those of the updated items the colour of the updated counts.
    const listed = entry.kind === 'new' || entry.kind === 'removed';
    const section = element('section', listed ? `import-summary-section import-summary-${entry.kind}`
      : updated.length || entry.kind === 'updated' ? 'import-summary-section import-summary-updated' : 'import-summary-section');
    const heading = element('h4');
    const renamed = changes.filter((item) => !item.note).length;
    const another = changes.length - renamed;
    const count = [renamed ? `${renamed} renamed` : '', another ? `${another} imported with another name` : '',
      updated.length ? `${updated.length} ${listed ? entry.kind : 'updated'}` : ''].filter(Boolean).join(' · ');
    heading.append(element('span', '', entry.title || 'Notes'), element('span', 'import-summary-count', count));
    section.append(heading);
    if (listed && updated.length) {
      const list = element('ul', 'import-summary-chips');
      updated.forEach((item) => list.append(element('li', 'import-summary-item', item.name || '')));
      section.append(list);
    } else if (updated.length) {
      const table = element('table', 'import-summary-table');
      const head = element('tr');
      head.append(element('th', '', 'Item'), element('th', '', 'What changed'));
      table.append(element('thead'));
      table.tHead.append(head);
      const body = element('tbody');
      updated.forEach((item) => {
        const row = element('tr');
        const what = element('td', 'import-summary-changes');
        // What the item is, when its name may not say it (what a Report includes).
        if (item.about) what.append(element('div', 'import-summary-about', item.about));
        item.changes.forEach((change) => what.append(element('div', '', change)));
        // The items told in detail (the follow-up of a Non-Qualified Call) unfold each value before and after.
        if (Array.isArray(item.details) && item.details.length) {
          const more = element('details', 'import-summary-details');
          more.append(element('summary', '', 'Details'));
          item.details.forEach((detail) => {
            const entry = element('div', 'import-summary-detail');
            entry.append(element('strong', '', detail.label || ''));
            // A new or removed entry of a list (a comment) has one value: the one it adds, or the one it removes.
            const side = / · new$/.test(detail.label || '') ? 'after' : / · removed$/.test(detail.label || '') ? 'before' : '';
            const values = element('div', `import-summary-detail-values${side ? ' is-single' : ''}`);
            if (side) values.append(element('div', `import-summary-detail-${side}${detail[side] ? '' : ' is-empty'}`, detail[side] || '(empty)'));
            else values.append(element('div', `import-summary-detail-before${detail.before ? '' : ' is-empty'}`, detail.before || '(empty)'),
              element('span', 'import-summary-arrow', '→'),
              element('div', `import-summary-detail-after${detail.after ? '' : ' is-empty'}`, detail.after || '(empty)'));
            entry.append(values);
            more.append(entry);
          });
          what.append(more);
        }
        row.append(element('td', 'import-summary-item', item.name || ''), what);
        body.append(row);
      });
      table.append(body);
      section.append(table);
    }
    if (changes.length) {
      const withKind = changes.some((item) => item.label);
      const table = element('table', 'import-summary-table');
      const head = element('tr');
      if (withKind) head.append(element('th', '', 'Kind'));
      head.append(element('th', '', 'Before'), element('th', 'import-summary-arrow', ''), element('th', '', 'After'));
      table.append(element('thead'));
      table.tHead.append(head);
      const body = element('tbody');
      changes.forEach((item) => {
        const row = element('tr');
        if (withKind) row.append(element('td', 'import-summary-kind', item.label ? item.label.charAt(0).toUpperCase() + item.label.slice(1) : ''));
        const after = element('td', '', item.to);
        if (item.note) after.append(element('small', '', `Imported with another name: ${item.note}`));
        row.append(element('td', '', item.from), element('td', 'import-summary-arrow', '→'), after);
        body.append(row);
      });
      table.append(body);
      section.append(table);
    }
    notes.forEach((item) => section.append(element('p', 'import-summary-note', item.text)));
    content.append(section);
  });
  return content;
}

// What importing a package would do, before importing it (an Import ZIP, or a received transfer): a box for each of its
// packages, checked when its import would change something, with what its import would do and, unfolded, the items it
// would add, remove (an Application Config replaces the whole application database) and update with what would change.
// Resolves to the positions of the packages checked, or to null when cancelled (or rejected).
function showImportPreview(preview, options = {}) {
  const packages = Array.isArray(preview?.packages) ? preview.packages : [];
  const element = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const overlay = element('div', 'confirm-overlay import-preview-overlay');
  const panel = element('section', 'confirm-panel import-preview-panel');
  panel.setAttribute('role', 'dialog');
  panel.setAttribute('aria-modal', 'true');
  panel.append(element('p', 'eyebrow', options.eyebrow || 'Preview'), element('h3', '', options.title || 'Import preview'));
  if (options.intro) panel.append(element('p', 'import-preview-intro', options.intro));
  panel.append(element('p', 'import-preview-note', packages.length > 1
    ? 'Nothing has been imported yet. The packages that would change something are checked; the checked ones are imported.'
    : 'Nothing has been imported yet.'));
  if (preview?.error) panel.append(element('p', 'import-preview-error', `The preview could not be prepared: ${preview.error}`));
  const list = element('div', 'import-preview-list');
  const boxes = packages.map((item) => {
    const card = element('div', `import-preview-package${item.error ? ' has-error' : ''}`);
    const head = element('label', 'import-preview-package-head');
    const box = element('input');
    box.type = 'checkbox';
    box.checked = item.changed !== false;
    box.value = String(item.index);
    const text = element('span', 'import-preview-package-text');
    const message = element('span', 'import-preview-package-message');
    message.append(...importCountsNodes(item.message || ''));
    text.append(element('strong', '', item.label || item.kind || 'Package'));
    if (item.about) text.append(element('span', 'import-preview-package-about', item.about));
    text.append(message);
    if (item.error) text.append(element('span', 'import-preview-package-error', item.error));
    head.append(box, text);
    card.append(head);
    const sections = Array.isArray(item.sections) ? item.sections : [];
    if (sections.length) {
      const details = element('details', 'import-preview-details');
      const changed = sections.reduce((total, section) => total + (section.items || []).length, 0);
      details.append(element('summary', '', `What would change (${changed})`), importSummaryContent({sections}));
      card.append(details);
    }
    list.append(card);
    return box;
  });
  const toolbar = element('div', 'import-preview-toolbar');
  const selectAll = element('button', 'ghost-link', 'Select all');
  const selectNone = element('button', 'ghost-link', 'Select none');
  const invert = element('button', 'ghost-link', 'Invert selection');
  selectAll.type = 'button';
  selectNone.type = 'button';
  invert.type = 'button';
  if (boxes.length > 1) toolbar.append(selectAll, selectNone, invert);
  const actions = element('div', 'confirm-actions');
  const cancel = element('button', `ghost-link confirm-cancel${options.reject ? ' import-preview-reject' : ''}`, options.cancelLabel || 'Cancel');
  const accept = element('button', '', '');
  cancel.type = 'button';
  accept.type = 'button';
  actions.append(cancel, accept);
  panel.append(toolbar, list, actions);
  overlay.append(panel);
  document.body.append(overlay);
  document.body.classList.add('loading-active');
  const sync = () => {
    const checked = boxes.filter((box) => box.checked).length;
    accept.textContent = boxes.length > 1 ? `${options.confirmLabel || 'Import selected'} (${checked} of ${boxes.length})` : (options.confirmLabel || 'Import');
    accept.disabled = boxes.length > 0 && !checked;
  };
  sync();
  return new Promise((resolve) => {
    const close = (value) => {
      options.signal?.removeEventListener('abort', dismiss);
      overlay.remove();
      document.body.classList.remove('loading-active');
      resolve(value);
    };
    // Closed from outside (decided in another tab), as if cancelled.
    const dismiss = () => close(null);
    options.signal?.addEventListener('abort', dismiss, {once: true});
    if (options.signal?.aborted) dismiss();
    boxes.forEach((box) => box.addEventListener('change', sync));
    selectAll.addEventListener('click', () => { boxes.forEach((box) => { box.checked = true; }); sync(); });
    selectNone.addEventListener('click', () => { boxes.forEach((box) => { box.checked = false; }); sync(); });
    invert.addEventListener('click', () => { boxes.forEach((box) => { box.checked = !box.checked; }); sync(); });
    cancel.addEventListener('click', () => close(null));
    accept.addEventListener('click', () => close(boxes.filter((box) => box.checked).map((box) => Number(box.value))));
    accept.focus();
  });
}

function showImportSummary(notice, details, options = {}) {
  if (!details || !((details.sections || []).length || (details.packages || []).length > 1)) {
    showInfoDialog(notice, options);
  } else {
    showInfoDialog(details.headline || notice, {...options, wide: true, content: importSummaryContent(details)});
  }
  // The message of one package says itself what it added and updated.
  if (infoCopy) infoCopy.replaceChildren(...importCountsNodes(infoCopy.textContent));
}

function showInfoDialog(message, options = {}) {
  if (!infoOverlay || !infoTitle || !infoCopy || !infoClose) {
    window.alert(message || 'Update complete');
    options.onClose?.();
    return;
  }
  const tone = ['info', 'warning', 'error'].includes(options.tone) ? options.tone : 'info';
  const toneLabels = {info: 'Information', warning: 'Warning', error: 'Error'};
  const toneIcons = {info: 'i', warning: '!', error: '×'};
  infoOverlay.dataset.tone = tone;
  if (infoEyebrow) infoEyebrow.textContent = toneLabels[tone];
  if (infoIcon) infoIcon.textContent = toneIcons[tone];
  infoTitle.textContent = options.title || toneLabels[tone];
  infoCopy.textContent = message || '';
  // Content laid out below the message (the summary of an import), in a wider dialog.
  if (infoContent) {
    infoContent.replaceChildren(...(options.content ? [options.content] : []));
    infoContent.hidden = !options.content;
  }
  infoOverlay.classList.toggle('info-wide', Boolean(options.wide));
  infoOverlay.hidden = false;
  document.body.classList.add('loading-active');
  // (Which message the shared dialog shows, to tell whether this one is still shown.)
  const shown = (showInfoDialog.shown = (showInfoDialog.shown || 0) + 1);
  let dismissed = false;
  const close = () => {
    infoOverlay.hidden = true;
    delete infoOverlay.dataset.tone;
    infoOverlay.classList.remove('info-wide');
    if (infoContent) { infoContent.replaceChildren(); infoContent.hidden = true; }
    document.body.classList.remove('loading-active');
    stopListening();
    if (!dismissed) options.onClose?.();
  };
  const stopListening = () => {
    infoClose.removeEventListener('click', close);
    infoOverlay.removeEventListener('click', handleBackdrop);
    window.removeEventListener('keydown', handleKeydown);
    options.signal?.removeEventListener('abort', dismiss);
  };
  // `options.signal` closes it from outside (closed in another tab), without `onClose`; a message shown over it since
  // stays open.
  const dismiss = () => {
    dismissed = true;
    if (shown === showInfoDialog.shown) close();
    else stopListening();
  };
  const handleBackdrop = (event) => { if (event.target === infoOverlay) close(); };
  const handleKeydown = (event) => { if (event.key === 'Escape') close(); };
  infoClose.addEventListener('click', close);
  infoOverlay.addEventListener('click', handleBackdrop);
  window.addEventListener('keydown', handleKeydown);
  options.signal?.addEventListener('abort', dismiss, {once: true});
  if (options.signal?.aborted) dismiss();
  else infoClose.focus();
}

(() => {
  const openButton = document.querySelector('[data-change-password-open]');
  const overlay = document.getElementById('change-password-overlay');
  const form = document.querySelector('[data-change-password-form]');
  const cancel = document.querySelector('[data-change-password-cancel]');
  const error = document.querySelector('[data-change-password-error]');
  if (!openButton || !overlay || !form || !cancel) return;
  const close = () => { overlay.hidden = true; form.reset(); if (error) error.hidden = true; };
  const open = () => { overlay.hidden = false; form.querySelector('input')?.focus(); };
  openButton.addEventListener('click', open);
  openButton.addEventListener('keydown', (event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); open(); } });
  cancel.addEventListener('click', close);
  overlay.addEventListener('click', (event) => { if (event.target === overlay) close(); });
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (error) error.hidden = true;
    const submit = form.querySelector('button[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      const response = await fetch('/account/change-password', {method: 'POST', body: new FormData(form), headers: {'Accept': 'application/json'}});
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || 'The password could not be changed.');
      close();
      showInfoDialog('Your password has been changed successfully.', {title: 'Password changed', tone: 'info'});
    } catch (requestError) {
      if (error) { error.textContent = requestError.message; error.hidden = false; }
    } finally {
      if (submit) submit.disabled = false;
    }
  });
})();

// The email address of the user, changed from the account badge as its password: where the tool sends the updates of its
// tickets and the links to choose a new password.
(() => {
  const openButton = document.querySelector('[data-account-email-open]');
  const overlay = document.getElementById('email-overlay');
  const form = document.querySelector('[data-account-email-form]');
  const cancel = document.querySelector('[data-account-email-cancel]');
  const error = document.querySelector('[data-account-email-error]');
  if (!openButton || !overlay || !form || !cancel) return;
  const close = () => { overlay.hidden = true; form.reset(); if (error) error.hidden = true; };
  const open = async () => {
    overlay.hidden = false;
    try {
      const response = await fetch('/account/email', {headers: {'Accept': 'application/json'}, cache: 'no-store'});
      const payload = await response.json();
      if (response.ok) {
        form.email.value = payload.email || '';
        if (form.nq_email_frequency) form.nq_email_frequency.value = payload.nq_email_frequency || 'daily';
        if (form.nq_email_own_changes) form.nq_email_own_changes.checked = Boolean(payload.nq_email_own_changes);
        if (form.ticket_email_frequency) form.ticket_email_frequency.value = payload.ticket_email_frequency || 'immediate';
      }
    } catch (_error) { /* The field stays empty: the user can still type the address. */ }
    form.email.focus();
  };
  openButton.addEventListener('click', open);
  cancel.addEventListener('click', close);
  overlay.addEventListener('click', (event) => { if (event.target === overlay) close(); });
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (error) error.hidden = true;
    const submit = form.querySelector('button[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      const response = await fetch('/account/email', {method: 'POST', body: new FormData(form), headers: {'Accept': 'application/json'}});
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || 'The email preferences could not be saved.');
      close();
      showInfoDialog(payload.email ? `The tool sends your emails to ${payload.email}. Ticket emails: ${payload.ticket_email_frequency_label}. NQ call emails: ${payload.nq_email_frequency_label}.`
        : 'The tool sends you no emails.', {title: 'Email preferences saved', tone: 'info'});
    } catch (requestError) {
      if (error) { error.textContent = requestError.message; error.hidden = false; }
    } finally {
      if (submit) submit.disabled = false;
    }
  });
})();

// The personal API keys of the user for the LLM writers of the generated comments of PPT Designer that Super Admin
// sets to each user's key (Kiro CLI, Claude): one field per writer, each saved, replaced or removed.
(() => {
  const openButton = document.querySelector('[data-api-keys-open]');
  const overlay = document.getElementById('api-keys-overlay');
  const form = document.querySelector('[data-api-keys-form]');
  if (!openButton || !overlay || !form) return;
  const fields = form.querySelector('[data-api-keys-fields]');
  const error = form.querySelector('[data-api-keys-error]');
  const close = () => { overlay.hidden = true; form.reset(); if (error) error.hidden = true; };
  const open = async () => {
    overlay.hidden = false;
    fields.replaceChildren();
    try {
      const {providers} = await (await fetch('/account/api-keys', {headers: {'Accept': 'application/json'}})).json();
      providers.forEach((provider) => {
        const label = document.createElement('label');
        label.textContent = `${provider.label} API key`;
        const input = document.createElement('input');
        input.type = 'password'; input.name = provider.id; input.autocomplete = 'new-password';
        input.placeholder = provider.saved ? 'Saved: paste a new key to replace it' : (provider.id === 'claude' ? 'sk-ant-…' : 'ksk_…');
        label.append(input);
        fields.append(label);
        if (provider.saved) {
          const remove = document.createElement('label');
          remove.className = 'checkbox-row';
          const box = document.createElement('input');
          box.type = 'checkbox'; box.name = 'remove'; box.value = provider.id;
          remove.append(box, ` Remove my ${provider.label} key`);
          fields.append(remove);
        }
      });
      fields.querySelector('input')?.focus();
    } catch (_error) {
      if (error) { error.textContent = 'Your API keys could not be read.'; error.hidden = false; }
    }
  };
  openButton.addEventListener('click', open);
  form.querySelector('[data-api-keys-cancel]').addEventListener('click', close);
  overlay.addEventListener('click', (event) => { if (event.target === overlay) close(); });
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (error) error.hidden = true;
    try {
      const response = await fetch('/account/api-keys', {method: 'POST', body: new FormData(form), headers: {'Accept': 'application/json'}});
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || 'The API keys could not be saved.');
      close();
      showInfoDialog('Your API keys have been saved.', {title: 'API keys', tone: 'info'});
    } catch (requestError) {
      if (error) { error.textContent = requestError.message; error.hidden = false; }
    }
  });
})();

function clearCatalogueImportQuery() {
  const url = new URL(window.location.href);
  url.searchParams.delete('catalogue_notice');
  url.searchParams.delete('catalogue_error');
  history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
}

const catalogueImportError = document.querySelector('[data-catalogue-import-error]');
if (catalogueImportError?.textContent.trim()) {
  requestAnimationFrame(() => {
    showInfoDialog(catalogueImportError.textContent.trim(), {
      title: 'PPT Templates Import Failed',
      onClose: clearCatalogueImportQuery,
    });
  });
}

const catalogueImportNotice = document.querySelector('[data-catalogue-import-notice]');
if (catalogueImportNotice?.textContent.trim()) {
  requestAnimationFrame(() => {
    showInfoDialog(catalogueImportNotice.textContent.trim(), {
      title: 'PPT Templates Imported',
      onClose: clearCatalogueImportQuery,
    });
  });
}

function bindConfirmForm(form) {
  if (form.dataset.confirmBound === '1') return;
  form.dataset.confirmBound = '1';
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const accepted = await showConfirmDialog(form.dataset.confirm, {
      title: form.dataset.confirmTitle || 'Confirm action',
      confirmLabel: form.dataset.confirmLabel || 'Confirm',
    });
    if (accepted) {
      const parentDialog = form.closest('dialog');
      if (parentDialog?.open) {
        parentDialog.close();
      }
      if (form.dataset.confirmLoadingLabel) {
        showLoadingOverlay(form.dataset.confirmLoadingLabel, form.dataset.confirmLoadingCopy);
      }
      if (form.action.includes('/ppt-designer/templates/')) {
        preserveAdminScrollPosition();
      }
      if (isChartMappingForm(form)) await submitChartMappingForm(form);
      else if (!submitFormInPlace(form)) form.submit();
    }
  });
}

document.querySelectorAll('form[data-confirm]').forEach(bindConfirmForm);

// Reset Application (Admin, super-admins): the dialog submits only after the confirmation phrase is typed exactly.
(() => {
  const dialog = document.querySelector('[data-app-reset-dialog]');
  const openButton = document.querySelector('[data-app-reset-open]');
  if (!(dialog instanceof HTMLDialogElement) || !openButton) return;
  const form = dialog.querySelector('[data-app-reset-form]');
  const input = dialog.querySelector('[data-app-reset-input]');
  const submit = dialog.querySelector('[data-app-reset-submit]');
  // The button stays left of the hero's shield icon, which grows with the hero's height.
  const hero = openButton.closest('.module-hero-admin');
  if (hero) {
    const fitIcon = () => {
      const icon = getComputedStyle(hero, '::before');
      // The icon keeps its 172:217 viewBox inside the ::before box, 1.5rem from the hero's right edge.
      const width = Math.min(parseFloat(icon.width) || 0, (parseFloat(icon.height) || 0) * 172 / 217);
      const space = width + 24 + 12 - (parseFloat(getComputedStyle(hero).paddingRight) || 0);
      hero.style.setProperty('--app-reset-icon-space', `${Math.max(0, space)}px`);
    };
    fitIcon();
    new ResizeObserver(fitIcon).observe(hero);
  }
  const matches = () => input.value.trim() === input.dataset.expected;
  const sync = () => { submit.disabled = !matches(); dialog.classList.toggle('app-reset-armed', matches()); };
  openButton.addEventListener('click', () => {
    input.value = '';
    sync();
    dialog.showModal();
    input.focus();
  });
  input.addEventListener('input', sync);
  dialog.querySelector('[data-app-reset-cancel]')?.addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', (event) => { if (event.target === dialog) dialog.close(); });
  form.addEventListener('submit', (event) => {
    if (!matches()) {
      event.preventDefault();
      return;
    }
    dialog.close();
    showLoadingOverlay('Resetting the application', 'Deleting every database, workspace and the config and data folders, then starting as a new deployment…');
  });
})();

function isChartMappingForm(form) {
  try {
    return /^\/(?:admin|workspace-config)\/(?:operator|vendor)-mappings\/(?:save|delete|move|assign)$/.test(new URL(form.action, window.location.href).pathname);
  } catch (_error) {
    return false;
  }
}

// Colour inputs report lowercase values and text may differ only in line endings
// or surrounding spaces, none of which is an edit.
function chartMappingFieldChanged(field) {
  if (field instanceof HTMLSelectElement) {
    const initial = Array.from(field.options).find((option) => option.defaultSelected) || field.options[0];
    return field.value !== (initial?.value ?? '');
  }
  const normalise = (value) => (field.type === 'color' ? String(value).toLowerCase() : String(value).replace(/\r\n/g, '\n').trim());
  return normalise(field.value) !== normalise(field.defaultValue);
}

// Unsaved edits of the other rows (and of the new-group form) survive the refresh
// of a mapping table after one row is saved, moved or deleted.
function unsavedChartMappingEdits(body, submittedForm = null) {
  const edits = {rows: {}, create: null, assignments: {}, comments: {}};
  body.querySelectorAll('[data-mapping-assignment-label]').forEach((field) => {
    if (field.form !== submittedForm && chartMappingFieldChanged(field)) edits.assignments[field.dataset.value] = field.value;
  });
  body.querySelectorAll('[data-mapping-name-comment]').forEach((field) => {
    if (field.form !== submittedForm && chartMappingFieldChanged(field)) edits.comments[field.dataset.value] = field.value;
  });
  body.querySelectorAll('input[name="original_canonical"]').forEach((original) => {
    const row = original.closest('tr');
    const formId = original.getAttribute('form');
    if (!row || (submittedForm?.id && formId === submittedForm.id)) return;
    const fields = {};
    row.querySelectorAll(`[form="${CSS.escape(formId || '')}"]:is([name="color"], [name="canonical_value"], [name="aliases"], [name="role"], [name="nr_modes"])`).forEach((field) => {
      if (chartMappingFieldChanged(field)) fields[field.name] = field.value;
    });
    if (Object.keys(fields).length) edits.rows[original.value] = fields;
  });
  const createForm = body.querySelector('form[class$="-mapping-create"]');
  if (createForm && createForm !== submittedForm) {
    const fields = {};
    createForm.querySelectorAll('[name="color"], [name="canonical_value"], [name="aliases"], [name="role"], [name="nr_modes"]').forEach((field) => {
      if (chartMappingFieldChanged(field)) fields[field.name] = field.value;
    });
    if (Object.keys(fields).length) edits.create = fields;
  }
  return edits;
}

function restoreChartMappingEdits(body, edits) {
  body.querySelectorAll('[data-mapping-assignment-label]').forEach((field) => {
    if (Object.hasOwn(edits.assignments || {}, field.dataset.value) && !field.readOnly) setMappingLabelChoice(field, edits.assignments[field.dataset.value]);
  });
  body.querySelectorAll('[data-mapping-name-comment]').forEach((field) => {
    if (Object.hasOwn(edits.comments || {}, field.dataset.value)) field.value = edits.comments[field.dataset.value];
  });
  body.querySelectorAll('input[name="original_canonical"]').forEach((original) => {
    const fields = edits.rows[original.value];
    const formId = original.getAttribute('form');
    if (!fields || !formId) return;
    Object.entries(fields).forEach(([name, value]) => {
      const field = body.querySelector(`[form="${CSS.escape(formId)}"][name="${name}"]`);
      if (field) field.value = value;
    });
  });
  const createForm = body.querySelector('form[class$="-mapping-create"]');
  if (createForm && edits.create) {
    Object.entries(edits.create).forEach(([name, value]) => {
      const field = createForm.querySelector(`[name="${name}"]`);
      if (field) field.value = value;
    });
  }
}

async function submitChartMappingForm(form) {
  if (!(form instanceof HTMLFormElement) || form.dataset.mappingSubmitting === '1') return;
  const panel = form.closest('[data-panel-state-key^="admin:"]');
  const panelKey = panel?.dataset.panelStateKey;
  if (!panelKey || !['admin:operator-mappings', 'admin:vendor-mappings'].includes(panelKey)) return;
  form.dataset.mappingSubmitting = '1';
  if (!(await confirmChartMappingEffects([form]))) {
    form.dataset.mappingSubmitting = '0';
    return;
  }
  const scrollTop = window.scrollY;
  const scrollLeft = window.scrollX;
  const submitters = panel.querySelectorAll('button[type="submit"]');
  submitters.forEach((button) => { button.disabled = true; });
  try {
    const response = await fetch(form.action, {
      method: 'POST', body: new FormData(form), credentials: 'same-origin',
      headers: {'X-Requested-With': 'XMLHttpRequest'},
    });
    if (!response.ok) throw new Error(`The mapping could not be updated (status ${response.status}).`);
    const freshDocument = new DOMParser().parseFromString(await response.text(), 'text/html');
    const selector = `[data-panel-state-key="${panelKey}"] .collapsible-panel-body`;
    const currentBody = document.querySelector(selector);
    const freshBody = freshDocument.querySelector(selector);
    if (!(currentBody instanceof HTMLElement) || !(freshBody instanceof HTMLElement)) {
      throw new Error('The updated mapping table could not be loaded.');
    }
    // A rejected save keeps what was typed in its own row as well.
    const rejected = Boolean(freshBody.querySelector('.alert-error'));
    const unsavedEdits = unsavedChartMappingEdits(currentBody, rejected ? null : form);
    currentBody.replaceWith(freshBody);
    restoreChartMappingEdits(freshBody, unsavedEdits);
    renderMappingNameChips(freshBody);
    setupPersistentPanelState(freshBody);
    addColourHexFields(freshBody);
    refreshChartMappingUnsavedState(panel);
    bindChartMappingForms(freshBody);
    freshBody.querySelectorAll('form[data-confirm]').forEach(bindConfirmForm);
    document.dispatchEvent(new CustomEvent('mapping-assignments-changed'));
    window.requestAnimationFrame(() => window.scrollTo({
      top: scrollTop, left: scrollLeft, behavior: 'auto',
    }));
  } catch (error) {
    submitters.forEach((button) => { button.disabled = false; });
    showInfoDialog(error instanceof Error ? error.message : 'The mapping could not be updated.', {
      title: 'Mapping Update Failed', tone: 'error',
    });
  } finally {
    form.dataset.mappingSubmitting = '0';
  }
}

function bindChartMappingForms(root = document) {
  root.querySelectorAll('form').forEach((form) => {
    if (!isChartMappingForm(form) || form.dataset.confirm || form.dataset.mappingBound === '1') return;
    form.dataset.mappingBound = '1';
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      submitChartMappingForm(form);
    });
  });
}

bindChartMappingForms();

// Every colour picker shows its value in hexadecimal beside it: copy it from there,
// or paste or type a #RRGGBB value to change the colour. Compact pickers (data-no-hex-field) leave it out.
function addColourHexFields(root = document) {
  root.querySelectorAll('input[type="color"]:not([data-hex-field-ready]):not([data-no-hex-field])').forEach((picker) => {
    picker.dataset.hexFieldReady = '1';
    const wrapper = document.createElement('span');
    wrapper.className = 'color-hex-field';
    picker.replaceWith(wrapper);
    const hex = document.createElement('input');
    hex.type = 'text';
    hex.className = 'color-hex-input';
    hex.maxLength = 7;
    hex.spellcheck = false;
    hex.autocomplete = 'off';
    hex.pattern = '#?[0-9A-Fa-f]{6}';
    hex.setAttribute('aria-label', `${picker.getAttribute('aria-label') || 'Colour'} (hexadecimal)`);
    // The initial value also survives a form reset, which restores every field to it.
    hex.defaultValue = picker.value.toUpperCase();
    hex.value = hex.defaultValue;
    wrapper.append(picker, hex);
    picker.form?.addEventListener('reset', () => window.setTimeout(() => { hex.value = picker.value.toUpperCase(); }));
    picker.addEventListener('input', () => { hex.value = picker.value.toUpperCase(); hex.classList.remove('is-invalid'); });
    hex.addEventListener('input', () => {
      const text = hex.value.trim();
      const value = text.startsWith('#') ? text : `#${text}`;
      const valid = /^#[0-9A-Fa-f]{6}$/.test(value);
      hex.classList.toggle('is-invalid', !valid);
      if (!valid) return;
      picker.value = value.toLowerCase();
      picker.dispatchEvent(new Event('input', {bubbles: true}));
      picker.dispatchEvent(new Event('change', {bubbles: true}));
    });
    hex.addEventListener('blur', () => { hex.value = picker.value.toUpperCase(); hex.classList.remove('is-invalid'); });
  });
}
addColourHexFields();

// Main module tabs: they show their full names while they fit on one row
// (with a slightly smaller title when they almost fit); only when even the
// most compact size wraps do they switch to their short names, again with the
// smaller sizes if needed. When nothing fits, they keep the short names at the
// default size and wrap onto a second row.
const MODULE_TAB_FIT_CLASSES = ['is-compact-1', 'is-compact-2', 'is-short-names'];
const MODULE_TAB_FIT_LEVELS = [
  [], ['is-compact-1'], ['is-compact-2'],
  ['is-short-names'], ['is-short-names', 'is-compact-1'], ['is-short-names', 'is-compact-2'],
];
function fitModuleTabs() {
  const row = document.querySelector('.module-tabs-primary');
  if (!row) return;
  const onOneRow = () => {
    const tabs = Array.from(row.children).filter((item) => item.matches('.module-tab') && item.offsetParent);
    return !tabs.length || tabs.every((tab) => Math.abs(tab.offsetTop - tabs[0].offsetTop) < 4);
  };
  for (const level of MODULE_TAB_FIT_LEVELS) {
    row.classList.remove(...MODULE_TAB_FIT_CLASSES);
    if (level.length) row.classList.add(...level);
    if (onOneRow()) return;
  }
  row.classList.remove(...MODULE_TAB_FIT_CLASSES);
  row.classList.add('is-short-names');
}
(() => {
  const container = document.querySelector('.module-tabs');
  if (!container) return;
  let lastWidth = -1;
  const refit = () => {
    const width = container.clientWidth;
    if (width === lastWidth) return;
    lastWidth = width;
    fitModuleTabs();
  };
  refit();
  window.addEventListener('load', () => { lastWidth = -1; refit(); });
  document.fonts?.ready?.then(() => { lastWidth = -1; refit(); });
  if ('ResizeObserver' in window) new ResizeObserver(() => window.requestAnimationFrame(refit)).observe(container);
  else window.addEventListener('resize', refit);
})();

// Rows whose colour, label, role, NR Modes or source labels differ from the saved values are
// marked, counted, and saved together with Save Labels.
const CHART_MAPPING_PANEL_SELECTOR = '[data-panel-state-key="admin:operator-mappings"], [data-panel-state-key="admin:vendor-mappings"]';

function chartMappingRows(panel) {
  return Array.from(panel.querySelectorAll('input[name="original_canonical"]')).map((original) => {
    const formId = original.getAttribute('form') || '';
    const fields = Array.from(panel.querySelectorAll(`[form="${CSS.escape(formId)}"]:is([name="color"], [name="canonical_value"], [name="aliases"], [name="role"], [name="nr_modes"])`));
    return {
      original: original.value, form: document.getElementById(formId), row: original.closest('tr'),
      unsaved: fields.some(chartMappingFieldChanged),
    };
  });
}

function refreshChartMappingUnsavedState(panel) {
  if (!(panel instanceof HTMLElement)) return;
  const rows = chartMappingRows(panel);
  rows.forEach(({row, unsaved}) => {
    row?.classList.toggle('mapping-row-unsaved', unsaved);
  });
  const count = rows.filter((item) => item.unsaved).length;
  const label = panel.querySelector('[data-mapping-unsaved-count]');
  if (label) label.textContent = count ? `${count} ${count === 1 ? 'label has' : 'labels have'} unsaved changes` : 'No unsaved changes';
  panel.querySelector('[data-mapping-save-all-bar]')?.classList.toggle('has-unsaved', count > 0);
  const saveAll = panel.querySelector('[data-mapping-save-all]');
  if (saveAll instanceof HTMLButtonElement) {
    saveAll.disabled = !count;
    saveAll.textContent = count ? `Save Labels (${count})` : 'Save Labels';
  }
}

async function saveAllChartMappings(panel) {
  const panelKey = panel.dataset.panelStateKey;
  const body = panel.querySelector('.collapsible-panel-body');
  const pending = chartMappingRows(panel).filter((item) => item.unsaved && item.form instanceof HTMLFormElement);
  if (!body || !pending.length) return;
  if (!(await confirmChartMappingEffects(pending.map((item) => item.form)))) return;
  const scrollTop = window.scrollY;
  const scrollLeft = window.scrollX;
  const edits = unsavedChartMappingEdits(body);
  const failures = [];
  let lastDocument = null;
  panel.querySelectorAll('button').forEach((button) => { button.disabled = true; });
  for (const {original, form} of pending) {
    try {
      const response = await fetch(form.action, {
        method: 'POST', body: new FormData(form), credentials: 'same-origin',
        headers: {'X-Requested-With': 'XMLHttpRequest'},
      });
      if (!response.ok) throw new Error(`status ${response.status}`);
      lastDocument = new DOMParser().parseFromString(await response.text(), 'text/html');
      const error = lastDocument.querySelector(`[data-panel-state-key="${panelKey}"] .alert-error`)?.textContent.trim();
      if (error) failures.push(`${original}: ${error}`);
      else delete edits.rows[original];
    } catch (error) {
      failures.push(`${original}: ${error instanceof Error ? error.message : 'not saved'}`);
    }
  }
  const freshBody = lastDocument?.querySelector(`[data-panel-state-key="${panelKey}"] .collapsible-panel-body`);
  if (freshBody instanceof HTMLElement) {
    body.replaceWith(freshBody);
    // Groups that could not be saved keep what was typed in them.
    restoreChartMappingEdits(freshBody, edits);
    renderMappingNameChips(freshBody);
    setupPersistentPanelState(freshBody);
    addColourHexFields(freshBody);
    const saved = pending.length - failures.length;
    freshBody.querySelectorAll('.alert').forEach((alert) => alert.remove());
    if (saved) {
      const notice = document.createElement('div');
      notice.className = 'alert alert-success';
      notice.textContent = `${saved} ${saved === 1 ? 'label' : 'labels'} saved.`;
      freshBody.querySelector('.lede')?.after(notice);
    }
    bindChartMappingForms(freshBody);
    freshBody.querySelectorAll('form[data-confirm]').forEach(bindConfirmForm);
    document.dispatchEvent(new CustomEvent('mapping-assignments-changed'));
  } else {
    panel.querySelectorAll('button').forEach((button) => { button.disabled = false; });
  }
  refreshChartMappingUnsavedState(panel);
  window.requestAnimationFrame(() => window.scrollTo({top: scrollTop, left: scrollLeft, behavior: 'auto'}));
  if (failures.length) {
    showInfoDialog(`These labels were not saved:\n${failures.join('\n')}`, {title: 'Some mappings were not saved', tone: 'error'});
  }
}

document.addEventListener('input', (event) => {
  const panel = event.target instanceof Element ? event.target.closest(CHART_MAPPING_PANEL_SELECTOR) : null;
  if (panel) refreshChartMappingUnsavedState(panel);
});
document.addEventListener('change', (event) => {
  const panel = event.target instanceof Element ? event.target.closest(CHART_MAPPING_PANEL_SELECTOR) : null;
  if (panel && event.target.matches('.mapping-role-select')) keepOneOperatorIncluded(event.target);
  if (panel) refreshChartMappingUnsavedState(panel);
});

// At least one Operator label is not excluded (saving refuses it too): a Role that would exclude every label goes back
// to the one it had, and a new label is not added as excluded when every label is.
const OPERATOR_ROLE_LAST_INCLUDED = 'At least one Operator label must not be excluded: every analysis, filter and report would be left without operators.';
const operatorRolePrevious = new WeakMap();

function everyOperatorExcluded(roles) {
  return roles.length > 0 && roles.every((role) => role === 'exclude');
}

function operatorLabelRoles(panel) {
  return Array.from(panel.querySelectorAll('.mapping-labels-view tbody .mapping-role-select')).map((select) => select.value);
}

function keepOneOperatorIncluded(select) {
  const panel = select.closest('[data-panel-state-key="admin:operator-mappings"]');
  if (!panel || select.closest('form.operator-mapping-create')) return true;
  const previous = operatorRolePrevious.has(select) ? operatorRolePrevious.get(select)
    : (Array.from(select.options).find((option) => option.defaultSelected)?.value ?? 'include');
  if (select.value === 'exclude' && everyOperatorExcluded(operatorLabelRoles(panel))) {
    select.value = previous === 'exclude' ? 'include' : previous;
    showInfoDialog(OPERATOR_ROLE_LAST_INCLUDED, {title: 'One operator must stay included', tone: 'error'});
    return false;
  }
  operatorRolePrevious.set(select, select.value);
  return true;
}

document.addEventListener('submit', (event) => {
  const form = event.target instanceof HTMLFormElement ? event.target : null;
  const panel = form?.matches('form.operator-mapping-create') ? inPlaceOf(form).closest('[data-panel-state-key="admin:operator-mappings"]') : null;
  if (!panel || form.querySelector('.mapping-role-select')?.value !== 'exclude') return;
  if (!everyOperatorExcluded([...operatorLabelRoles(panel), 'exclude'])) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  showInfoDialog(OPERATOR_ROLE_LAST_INCLUDED, {title: 'One operator must stay included', tone: 'error'});
}, true);

// The names of the CDRs show, read only, the Role of the label chosen for them (Include for a new label), also while
// a label or a Role is changed and not saved yet.
function refreshMappingRoleBadge(select) {
  const badge = select.closest('tr')?.querySelector('[data-mapping-role-badge]');
  if (!badge) return;
  const role = !select.value ? null : select.value === '__new__' ? '' : (select.selectedOptions[0]?.dataset.role || '');
  badge.hidden = role === null;
  badge.className = `mapping-role-badge${role === null ? '' : ` is-${role || 'include'}`}`;
  badge.textContent = role === null ? '' : ({focus: 'Focus', exclude: 'Exclude'}[role] || 'Include');
}

// Likewise the NR Modes of their label (none shown for both): its tests of the CDRs of the other NR Mode are out of scope.
function refreshMappingNrModesBadge(select) {
  const badge = select.closest('tr')?.querySelector('[data-mapping-nr-modes-badge]');
  if (!badge) return;
  const modes = !select.value || select.value === '__new__' ? '' : (select.selectedOptions[0]?.dataset.nrModes || '');
  badge.hidden = !modes;
  badge.className = `mapping-role-badge mapping-nr-modes-badge${modes ? ` is-${modes.toLowerCase()}` : ''}`;
  badge.textContent = modes ? `${modes} only` : '';
}

// The NR Modes of a label: the note under them names the NR Mode out of scope, and the names of the CDRs of the label
// show them, before they are saved.
document.addEventListener('change', (event) => {
  const target = event.target instanceof HTMLSelectElement && event.target.matches('.mapping-nr-modes-select') ? event.target : null;
  const panel = target?.closest('[data-panel-state-key="admin:operator-mappings"]');
  const label = target?.closest('tr')?.querySelector('input[name="original_canonical"]')?.value;
  if (!panel || !label) return;
  const modes = ['NSA', 'SA'].includes(target.value) ? target.value : '';
  const note = target.parentElement?.querySelector('[data-mapping-nr-modes-note]');
  if (note) {
    note.hidden = !modes;
    note.textContent = modes ? `${modes === 'NSA' ? 'SA' : 'NSA'} out of scope in every module` : '';
  }
  panel.querySelectorAll('[data-mapping-assignment-label]').forEach((select) => {
    Array.from(select.options).filter((option) => option.value === label).forEach((option) => { option.dataset.nrModes = modes; });
    refreshMappingNrModesBadge(select);
  });
});

document.addEventListener('change', (event) => {
  const target = event.target instanceof HTMLSelectElement ? event.target : null;
  if (!target) return;
  if (target.matches('[data-mapping-assignment-label]')) {
    refreshMappingRoleBadge(target);
    refreshMappingNrModesBadge(target);
    return;
  }
  const panel = target.matches('.mapping-role-select') ? target.closest('[data-panel-state-key="admin:operator-mappings"]') : null;
  const label = target.closest('tr')?.querySelector('input[name="original_canonical"]')?.value;
  if (!panel || !label) return;
  panel.querySelectorAll('[data-mapping-assignment-label]').forEach((select) => {
    // Include is posted as "include" (an empty choice would reach the server as no choice) and read as no Role.
    Array.from(select.options).filter((option) => option.value === label).forEach((option) => {
      option.dataset.role = target.value === 'include' ? '' : target.value;
    });
    refreshMappingRoleBadge(select);
  });
});
document.addEventListener('click', (event) => {
  const button = event.target instanceof Element ? event.target.closest('[data-mapping-save-all]') : null;
  const panel = button?.closest(CHART_MAPPING_PANEL_SELECTOR);
  if (panel instanceof HTMLElement) saveAllChartMappings(panel);
});
document.querySelectorAll(CHART_MAPPING_PANEL_SELECTOR).forEach(refreshChartMappingUnsavedState);

// What a save of the Operator or Vendor Maps changes, as assignments of source values to labels:
// the Values detected in the CDRs table, or one group (its canonical label and source labels).
function chartMappingFormChanges(form) {
  let path = '';
  try { path = new URL(form.action, window.location.href).pathname; } catch (_error) { return null; }
  const match = path.match(/\/(operator|vendor)-mappings\/(save|assign)$/);
  if (!match) return null;
  const [, kind, action] = match;
  if (action === 'assign') {
    const assignments = Array.from(form.querySelectorAll('[data-mapping-assignment-label]'))
      .filter((field) => field.value.trim() && chartMappingFieldChanged(field))
      .map((field) => ({value: field.dataset.value, label: field.value.trim()}));
    return assignments.length ? {kind, payload: {assignments}} : null;
  }
  const field = (name) => form.elements.namedItem(name);
  const split = (text) => String(text || '').split(/[\n,;]+/).map((value) => value.trim()).filter(Boolean);
  const original = String(field('original_canonical')?.value || '').trim();
  const canonical = String(field('canonical_value')?.value || '').trim();
  if (!canonical) return null;
  const aliases = field('aliases');
  const sources = [canonical, ...split(aliases?.value)];
  const kept = new Set(sources.map((value) => value.toLocaleLowerCase()));
  const previous = original ? [original, ...split(aliases?.defaultValue)] : [];
  const assignments = [
    ...sources.map((value) => ({value, label: canonical})),
    ...previous.filter((value) => !kept.has(value.toLocaleLowerCase())).map((value) => ({value, label: null})),
  ];
  return {kind, payload: {assignments, rename: original && original !== canonical ? {from: original, to: canonical} : null}};
}

// Merging values of the CDRs under one label, taking a value out of a label that saved filters use,
// or a new label with "_" are confirmed before saving.
async function confirmChartMappingEffects(forms) {
  const effects = {merges: [], moved: [], underscores: []};
  for (const form of forms) {
    const change = form instanceof HTMLFormElement ? chartMappingFormChanges(form) : null;
    if (!change) continue;
    try {
      const response = await fetch(`/api/workspace-config/${change.kind}-mappings/preview`, {
        method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(change.payload),
      });
      if (!response.ok) continue;
      const payload = await response.json();
      Object.keys(effects).forEach((key) => effects[key].push(...(payload[key] || [])));
    } catch (_error) {
      // The server still validates the save; only the confirmation is skipped.
    }
  }
  const items = [];
  effects.merges.forEach(({label, values, campaigns}) => items.push(
    `<strong>${escapeChartText(label)}</strong> merges ${values.length} names of the CDRs (${values.map(escapeChartText).join(', ')})${campaigns?.length ? ` in ${campaigns.map(escapeChartText).join(', ')}` : ''}: every filter, table, chart and report adds them up as one.`,
  ));
  effects.moved.filter((item) => item.filters).forEach(({value, from, to, filters}) => items.push(
    `<strong>${escapeChartText(value)}</strong> leaves ${escapeChartText(from)}${to ? ` for ${escapeChartText(to)}` : ''}: ${filters} saved ${filters === 1 ? 'filter uses' : 'filters use'} ${escapeChartText(from)} and will no longer include it.`,
  ));
  effects.underscores.forEach((label) => items.push(
    `<strong>${escapeChartText(label)}</strong> contains <code>_</code>, which also separates Operator and Vendor in values such as VF_Ericsson; a label such as ${escapeChartText(label.replace(/_/g, '-'))} avoids ambiguous values.`,
  ));
  if (!items.length) return true;
  return showConfirmDialog('', {
    title: 'Confirm the mapping changes', confirmLabel: 'Save', cancelLabel: 'Cancel',
    copyHtml: `<ul>${items.map((item) => `<li>${item}</li>`).join('')}</ul>`,
  });
}

// Use own names: every unassigned value of the table keeps its own name as its label.
document.addEventListener('click', (event) => {
  const button = event.target instanceof Element ? event.target.closest('[data-mapping-keep-names]') : null;
  const form = button?.closest('form');
  if (!form) return;
  form.querySelectorAll('[data-mapping-assignment-label]').forEach((field) => {
    if (!field.value.trim() && !field.readOnly && !field.hasAttribute('data-locked')) setMappingLabelChoice(field, field.dataset.value || '');
  });
});

// The label of a name of the CDRs is chosen in a list; a label that is not in it yet is added to the
// list of every name (before "+ New label…") so other names can choose it too.
function setMappingLabelChoice(field, value) {
  const label = String(value || '').trim();
  if (!(field instanceof HTMLSelectElement)) {
    field.value = label;
    return;
  }
  if (label && !Array.from(field.options).some((option) => option.value.toLocaleLowerCase() === label.toLocaleLowerCase())) {
    (field.form || document).querySelectorAll('select[data-mapping-assignment-label]:not([data-locked])').forEach((select) => {
      const option = new Option(label, label);
      select.insertBefore(option, Array.from(select.options).find((item) => item.value === '__new__') || null);
    });
  }
  const match = Array.from(field.options).find((option) => option.value.toLocaleLowerCase() === label.toLocaleLowerCase());
  field.value = match ? match.value : '';
  field.dataset.previousValue = field.value;
}

document.addEventListener('focusin', (event) => {
  const select = event.target instanceof HTMLSelectElement && event.target.matches('[data-mapping-assignment-label]') ? event.target : null;
  if (select && select.value !== '__new__') select.dataset.previousValue = select.value;
});
document.addEventListener('change', (event) => {
  const select = event.target instanceof HTMLSelectElement && event.target.matches('[data-mapping-assignment-label]') ? event.target : null;
  if (!select) return;
  if (select.value !== '__new__') {
    select.dataset.previousValue = select.value;
    return;
  }
  // + New label…: type it in place of the list.
  const input = document.createElement('input');
  input.type = 'text';
  input.className = 'table-input mapping-new-label-input';
  input.placeholder = 'New label, then Enter';
  input.setAttribute('aria-label', `New label of ${select.dataset.value}`);
  input.value = select.dataset.value || '';
  select.hidden = true;
  select.after(input);
  input.focus();
  input.select();
  let done = false;
  const finish = (accept) => {
    if (done) return;
    done = true;
    if (accept && input.value.trim()) setMappingLabelChoice(select, input.value);
    else select.value = select.dataset.previousValue || '';
    input.remove();
    select.hidden = false;
    select.dispatchEvent(new Event('input', {bubbles: true}));
  };
  input.addEventListener('keydown', (keyEvent) => {
    if (keyEvent.key === 'Enter') { keyEvent.preventDefault(); finish(true); }
    if (keyEvent.key === 'Escape') { keyEvent.preventDefault(); finish(false); }
  });
  input.addEventListener('blur', () => finish(true));
});

// The possible names of each Operator or Vendor label are chips: highlighted when the current CDRs
// have them (with in how many), grey for names of other campaigns. The hidden list of names of the
// row keeps them, so saving, unsaved changes and confirmations work as for any other field.
const splitMappingNames = (text) => String(text || '').split(/[\n,;]+/).map((value) => value.trim()).filter(Boolean);

function mappingFoundNames(panel) {
  try {
    const found = JSON.parse(panel?.querySelector('[data-mapping-found-names]')?.textContent || '{}');
    return new Map(Object.entries(found).map(([name, cdrs]) => [name.toLocaleLowerCase(), {name, cdrs}]));
  } catch (_error) {
    return new Map();
  }
}

// The campaigns (with the NR Mode of their CDR) of each Operator name of the CDRs, or null for the Vendors.
function mappingFoundCampaigns(panel) {
  const source = panel?.querySelector('[data-mapping-found-campaigns]');
  if (!source) return null;
  try {
    const found = JSON.parse(source.textContent || '{}');
    return new Map(Object.entries(found).map(([name, campaigns]) => [name.toLocaleLowerCase(), new Set(campaigns)]));
  } catch (_error) {
    return null;
  }
}

function renderMappingNameChipsOfRow(row) {
  const source = row.querySelector('[data-mapping-names-source]');
  const host = row.querySelector('[data-mapping-name-chips]');
  const panel = row.closest(CHART_MAPPING_PANEL_SELECTOR);
  if (!source || !host || !panel) return;
  const found = mappingFoundNames(panel);
  const label = String(row.querySelector('[name="canonical_value"]')?.value || '').trim();
  const names = splitMappingNames(source.value);
  const chips = names.map((name) => ({name, locked: false}));
  // The label is also a name of itself: shown, fixed, when the CDRs have it.
  if (label && found.has(label.toLocaleLowerCase()) && !names.some((name) => name.toLocaleLowerCase() === label.toLocaleLowerCase())) {
    chips.unshift({name: found.get(label.toLocaleLowerCase()).name, locked: true});
  }
  // The names in most CDRs first, then alphabetically.
  const cdrCount = (name) => found.get(name.toLocaleLowerCase())?.cdrs.length || 0;
  chips.sort((first, second) => cdrCount(second.name) - cdrCount(first.name)
    || first.name.localeCompare(second.name, undefined, {sensitivity: 'base', numeric: true}));
  const nodes = chips.map(({name, locked}) => {
    const match = found.get(name.toLocaleLowerCase());
    const chip = document.createElement('span');
    chip.className = `mapping-name-chip${match ? ' is-found' : ''}`;
    const tip = match
      ? {title: `${name} · ${match.cdrs.length} ${match.cdrs.length === 1 ? 'CDR' : 'CDRs'}`, lines: [...match.cdrs]}
      : {title: name, lines: ['Not in the current CDRs: a possible name of other campaigns.']};
    if (locked) tip.note = 'It is the label itself: rename the label to change it.';
    chip.dataset.mappingTip = JSON.stringify(tip);
    chip.append(document.createTextNode(name));
    if (match) {
      const count = document.createElement('span');
      count.className = 'mapping-name-chip-count';
      count.textContent = String(match.cdrs.length);
      chip.append(count);
    }
    if (locked) {
      chip.classList.add('is-locked');
    } else {
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'mapping-name-chip-remove';
      remove.textContent = '×';
      remove.title = `Remove ${name} from this label`;
      remove.setAttribute('aria-label', remove.title);
      remove.addEventListener('click', () => {
        source.value = splitMappingNames(source.value).filter((value) => value.toLocaleLowerCase() !== name.toLocaleLowerCase()).join('\n');
        source.dispatchEvent(new Event('input', {bubbles: true}));
        renderMappingNameChipsOfRow(row);
      });
      chip.append(remove);
    }
    return chip;
  });
  const add = document.createElement('span');
  add.className = 'mapping-name-add';
  const input = document.createElement('input');
  input.type = 'text';
  input.className = 'mapping-name-add-input';
  input.placeholder = 'Add a name';
  input.setAttribute('aria-label', `Add a possible name of ${label}`);
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'icon-action mapping-name-add-button';
  button.textContent = '+';
  button.title = 'Add this name to the label';
  button.setAttribute('aria-label', button.title);
  const submit = () => addMappingName(row, input.value);
  button.addEventListener('click', submit);
  input.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    submit();
  });
  add.append(input, button);
  host.replaceChildren(...nodes, add);
  // A label that stands for several names of the current CDRs adds them up (Operator names only where they
  // coincide in a campaign and NR Mode).
  const badge = row.querySelector('[data-mapping-merge-badge]');
  let mergedNames = chips.map(({name}) => name).filter((name) => found.has(name.toLocaleLowerCase()));
  let shared = [];
  const campaigns = mappingFoundCampaigns(panel);
  if (campaigns) {
    const campaignsOf = (name) => campaigns.get(name.toLocaleLowerCase()) || new Set();
    const counts = new Map();
    mergedNames.forEach((name) => campaignsOf(name).forEach((campaign) => counts.set(campaign, (counts.get(campaign) || 0) + 1)));
    shared = [...counts.keys()].filter((campaign) => counts.get(campaign) > 1)
      .sort((first, second) => first.localeCompare(second, undefined, {sensitivity: 'base', numeric: true}));
    mergedNames = mergedNames.filter((name) => shared.some((campaign) => campaignsOf(name).has(campaign)));
  }
  const merged = mergedNames.length;
  if (badge) {
    badge.hidden = merged < 2;
    badge.textContent = `Merges ${merged}`;
    badge.dataset.mappingTip = JSON.stringify({
      title: `${label} merges ${merged} names of the CDRs`,
      lines: mergedNames,
      note: shared.length
        ? `They coincide in ${shared.join(', ')}, where every filter, table, chart and report adds them up as one.`
        : 'Every filter, table, chart and report adds them up as one.',
    });
  }
}

function renderMappingNameChips(root = document) {
  root.querySelectorAll('[data-mapping-name-chips]').forEach((host) => {
    const row = host.closest('tr');
    if (row) renderMappingNameChipsOfRow(row);
  });
}

// A new name joins the row's names (saved with the row); a name of another label moves to this one now.
function addMappingName(row, value) {
  const name = String(value || '').trim();
  const source = row.querySelector('[data-mapping-names-source]');
  const panel = row.closest(CHART_MAPPING_PANEL_SELECTOR);
  const original = String(row.querySelector('[name="original_canonical"]')?.value || '').trim();
  if (!name || !source || !panel || !original) return;
  if (name.toLocaleLowerCase() === original.toLocaleLowerCase()
    || splitMappingNames(source.value).some((item) => item.toLocaleLowerCase() === name.toLocaleLowerCase())) {
    renderMappingNameChipsOfRow(row);
    return;
  }
  let owner = '';
  let ownLabel = false;
  panel.querySelectorAll('input[name="original_canonical"]').forEach((field) => {
    const otherRow = field.closest('tr');
    if (!otherRow || otherRow === row) return;
    const label = field.value.trim();
    if (label.toLocaleLowerCase() === name.toLocaleLowerCase()) ownLabel = true;
    const names = splitMappingNames(otherRow.querySelector('[data-mapping-names-source]')?.defaultValue);
    if (names.some((item) => item.toLocaleLowerCase() === name.toLocaleLowerCase())) owner = label;
  });
  if (ownLabel) {
    showInfoDialog(`${name} is itself a label: rename or delete that label first.`, {title: 'Name not added', tone: 'error'});
    return;
  }
  if (!owner) {
    source.value = [...splitMappingNames(source.value), name].join('\n');
    source.dispatchEvent(new Event('input', {bubbles: true}));
    renderMappingNameChipsOfRow(row);
    return;
  }
  // The name leaves its label: saved at once, with the same confirmations as any assignment.
  const kind = panel.dataset.panelStateKey === 'admin:vendor-mappings' ? 'vendor' : 'operator';
  const form = document.createElement('form');
  form.method = 'post';
  form.action = `/workspace-config/${kind}-mappings/assign`;
  form.hidden = true;
  const sourceField = document.createElement('input');
  sourceField.type = 'hidden';
  sourceField.name = 'source';
  sourceField.value = name;
  const labelField = document.createElement('input');
  labelField.type = 'text';
  labelField.name = 'label';
  labelField.dataset.mappingAssignmentLabel = '';
  labelField.dataset.value = name;
  labelField.value = original;
  form.append(sourceField, labelField);
  panel.querySelector('.collapsible-panel-body')?.append(form);
  submitChartMappingForm(form).finally(() => form.remove());
}

document.addEventListener('input', (event) => {
  const field = event.target instanceof HTMLInputElement && event.target.name === 'canonical_value' ? event.target : null;
  const row = field?.closest('tr');
  if (row?.querySelector('[data-mapping-name-chips]')) renderMappingNameChipsOfRow(row);
});
renderMappingNameChips();

// The chip of each map subpanel tells whether it collapses or expands (also after a table refresh).
document.addEventListener('toggle', (event) => {
  const subpanel = event.target instanceof HTMLDetailsElement && event.target.matches('.mapping-subpanel') ? event.target : null;
  const chip = subpanel?.querySelector(':scope > summary .mapping-subpanel-chip');
  if (chip) chip.textContent = subpanel.open ? 'Collapse' : 'Expand';
}, true);

// Details of the Operator and Vendor Maps ([data-mapping-tip]: its CDRs, the names a label merges):
// shown quickly on hover, and pinned as a floating panel on click until closed (×, Esc or a click outside).
(() => {
  let panel = null;
  let pinned = false;
  let timer = 0;
  const read = (element) => {
    try {
      return JSON.parse(element.dataset.mappingTip || '{}');
    } catch (_error) {
      return {title: element.dataset.mappingTip || ''};
    }
  };
  const hide = () => {
    window.clearTimeout(timer);
    panel?.remove();
    panel = null;
    pinned = false;
  };
  const place = (element) => {
    const anchor = element.getBoundingClientRect();
    const box = panel.getBoundingClientRect();
    const margin = 8;
    let top = anchor.bottom + margin;
    if (top + box.height > window.innerHeight - margin) top = Math.max(margin, anchor.top - box.height - margin);
    const left = Math.min(Math.max(margin, anchor.left), window.innerWidth - box.width - margin);
    panel.style.top = `${top}px`;
    panel.style.left = `${Math.max(margin, left)}px`;
  };
  const show = (element, pin) => {
    hide();
    const {title = '', lines = [], note = ''} = read(element);
    panel = document.createElement('div');
    panel.className = `mapping-tip${pin ? ' is-pinned' : ''}`;
    panel.setAttribute('role', pin ? 'dialog' : 'tooltip');
    const head = document.createElement('div');
    head.className = 'mapping-tip-head';
    const heading = document.createElement('strong');
    heading.textContent = title;
    head.append(heading);
    if (pin) {
      const close = document.createElement('button');
      close.type = 'button';
      close.className = 'mapping-tip-close';
      close.textContent = '×';
      close.setAttribute('aria-label', 'Close');
      close.addEventListener('click', hide);
      head.append(close);
    }
    panel.append(head);
    if (lines.length) {
      const list = document.createElement('ul');
      lines.forEach((line) => {
        const item = document.createElement('li');
        item.textContent = line;
        list.append(item);
      });
      panel.append(list);
    }
    if (note) {
      const text = document.createElement('p');
      text.textContent = note;
      panel.append(text);
    }
    document.body.append(panel);
    place(element);
    pinned = pin;
  };
  document.addEventListener('mouseover', (event) => {
    const element = event.target instanceof Element ? event.target.closest('[data-mapping-tip]') : null;
    if (!element || pinned || event.target.closest('button')) return;
    window.clearTimeout(timer);
    timer = window.setTimeout(() => show(element, false), 120);
  });
  document.addEventListener('mouseout', (event) => {
    const element = event.target instanceof Element ? event.target.closest('[data-mapping-tip]') : null;
    if (!element || pinned || (event.relatedTarget instanceof Node && element.contains(event.relatedTarget))) return;
    window.clearTimeout(timer);
    panel?.remove();
    panel = null;
  });
  document.addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target : null;
    const element = target?.closest('[data-mapping-tip]');
    if (element && !target.closest('button, input, select, textarea')) {
      show(element, true);
      return;
    }
    if (pinned && !target?.closest('.mapping-tip')) hide();
  });
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && panel) hide(); });
  window.addEventListener('scroll', () => { if (panel && !pinned) hide(); }, true);
})();

// The panel of the page whose heading gives the anchor (#section-<heading>, see module_labels.section_anchor).
function sectionPanel(anchor) {
  const slug = (text) => String(text || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
  const wanted = anchor.replace(/^section-/, '');
  return [...document.querySelectorAll('main .panel')].find((panel) => !panel.parentElement?.closest('.panel')
    && slug(panel.querySelector('h1, h2, h3')?.textContent) === wanted) || null;
}

// A link to a map table (#operator-assignments, #vendor-assignments or #campaign-maps), to a panel of a page (the
// sections of the Config menu and of the module tabs) or to another element opens its panels and shows it at the
// top of the page. Parts added once their data arrives (the analysis of a CDR…) are waited for.
let stopWaitingForSection = null;
function openMappingHashTarget() {
  stopWaitingForSection?.();
  const id = decodeURIComponent(window.location.hash.slice(1));
  if (!id) return;
  const find = () => document.getElementById(id) || (id.startsWith('section-') ? sectionPanel(id) : null);
  const open = (target) => {
    for (let element = target; element; element = element.parentElement) {
      if (element.tagName === 'DETAILS') element.open = true;
      // A hidden tab panel (the dataset tabs of Workspace) is opened by its page: marked for its script, and told.
      if (element.getAttribute('role') === 'tabpanel' && element.hidden) {
        element.dataset.openedByLink = '';
        element.dispatchEvent(new CustomEvent('tabpanel-open', {bubbles: true}));
      }
    }
    window.requestAnimationFrame(() => window.requestAnimationFrame(() => showSectionAtTop(target)));
    keepSectionInView(target, find);
    // Shown once: a reload then returns to where the page was being read instead of this section.
    window.history.replaceState(window.history.state, '', `${window.location.pathname}${window.location.search}`);
  };
  const target = find();
  if (target) {
    open(target);
    return;
  }
  if (typeof MutationObserver !== 'function') return;
  const observer = new MutationObserver(() => {
    const found = find();
    if (!found) return;
    stop();
    open(found);
  });
  const events = ['wheel', 'touchstart', 'keydown', 'pointerdown'];
  const stop = () => {
    observer.disconnect();
    events.forEach((name) => window.removeEventListener(name, stop, true));
    if (stopWaitingForSection === stop) stopWaitingForSection = null;
  };
  stopWaitingForSection = stop;
  events.forEach((name) => window.addEventListener(name, stop, {capture: true, passive: true}));
  observer.observe(document.body, {childList: true, subtree: true});
  window.setTimeout(stop, 15000);
}

// The chosen panel at the top of the page; a panel near the end gets room below it to get there.
function showSectionAtTop(target) {
  if (target.hidden || !target.getClientRects().length) return;
  let room = document.querySelector('[data-section-scroll-room]');
  if (!room) {
    room = document.createElement('div');
    room.dataset.sectionScrollRoom = '';
    room.setAttribute('aria-hidden', 'true');
    document.body.append(room);
  }
  const current = room.offsetHeight;
  // A page with a sticky bar above its sections keeps them clear of it (the --section-top-offset of the section), and of
  // the tabs of the modules.
  const offset = (parseFloat(getComputedStyle(target).getPropertyValue('--section-top-offset')) || 0) + moduleTabsOffset();
  const top = target.getBoundingClientRect().top + window.scrollY - offset;
  const needed = Math.max(0, Math.ceil(top + window.innerHeight - (document.documentElement.scrollHeight - current)));
  if (Math.abs(needed - current) > 1) room.style.height = `${needed}px`;
  if (Math.abs(target.getBoundingClientRect().top - offset) > 2) window.scrollTo({top, behavior: 'auto'});
}

// Pages that fill or show their panels once their data arrives (Non-Qualified Calls, Scoring…) grow above the
// section opened from a menu: it is kept at the top while the page settles, until the user scrolls or for a minute. A page
// whose panels can take longer (Non-Qualified Calls in a large workspace) says while it is still reading them
// (window.pageSectionBusy): its section is kept until they are all drawn, for five minutes at most; browsers without
// scroll anchoring (Safari) would otherwise move it as the panels above it fill.
let stopKeepingSection = null;
const SECTION_KEPT_MS = 60000;
const SECTION_KEPT_BUSY_MS = 300000;
const SECTION_SETTLE_MS = 3000;
// Whether a section chosen in a menu is being kept at the top (pages then leave their own scroll position alone).
function sectionKeptInView() {
  return Boolean(stopKeepingSection);
}
function keepSectionInView(target, find = null) {
  // Only the last section chosen is followed.
  stopKeepingSection?.();
  if (typeof ResizeObserver !== 'function') return;
  let frame = 0;
  const observer = new ResizeObserver(() => {
    window.cancelAnimationFrame(frame);
    frame = window.requestAnimationFrame(() => {
      // A panel drawn again with fresh data (the Datasets table…) is found again.
      if (!target.isConnected) target = find?.() || target;
      if (target.isConnected) showSectionAtTop(target);
    });
  });
  const events = ['wheel', 'touchstart', 'keydown', 'pointerdown'];
  let timer = 0;
  const stop = () => {
    observer.disconnect();
    window.cancelAnimationFrame(frame);
    window.clearTimeout(timer);
    events.forEach((name) => window.removeEventListener(name, stop, true));
    if (stopKeepingSection === stop) stopKeepingSection = null;
  };
  stopKeepingSection = stop;
  events.forEach((name) => window.addEventListener(name, stop, {capture: true, passive: true}));
  observer.observe(document.body);
  // The panels above the section can change height while others below change the other way, leaving the page as
  // tall as before.
  for (let element = target; element && element !== document.body; element = element.parentElement) {
    for (let sibling = element.previousElementSibling; sibling; sibling = sibling.previousElementSibling) observer.observe(sibling);
  }
  // After a minute, kept while the page still reads its panels and a moment after the last one is drawn.
  const started = Date.now();
  let idleSince = 0;
  const check = () => {
    const busy = typeof window.pageSectionBusy === 'function' && Boolean(window.pageSectionBusy());
    idleSince = busy ? 0 : idleSince || Date.now();
    if (Date.now() - started < SECTION_KEPT_BUSY_MS && (busy || Date.now() - idleSince < SECTION_SETTLE_MS)) {
      timer = window.setTimeout(check, 1000);
      return;
    }
    stop();
  };
  timer = window.setTimeout(check, SECTION_KEPT_MS);
}
window.addEventListener('hashchange', openMappingHashTarget);
// The section of the address is opened once the deferred scripts of the page have run: they read it to prepare the
// page (Non-Qualified Calls shows the view of the panel) before it is removed from the address.
if (window.location.hash) {
  const openAddressSection = () => window.requestAnimationFrame(openMappingHashTarget);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', openAddressSection, {once: true});
  else openAddressSection();
}
// A section of the page being shown opens there again when it is chosen again: the address does not change, so the
// browser announces no new section.
document.addEventListener('click', (event) => {
  const link = event.target instanceof Element
    ? event.target.closest('.module-sections-menu a[href*="#"], .module-config-options a[href*="#"], .module-builders-options a[href*="#"], [data-section-bar] a[href*="#"], .section-bar-menu a[href*="#"]')
    : null;
  if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const url = new URL(link.href, window.location.href);
  if (url.pathname !== window.location.pathname || url.search !== window.location.search || !url.hash
      || url.hash !== window.location.hash) return;
  window.setTimeout(() => window.dispatchEvent(new HashChangeEvent('hashchange')));
});

// The floating bar of the sections of the page, as in Non-Qualified Calls: it stays at the top of the window, goes to
// a section when one is chosen, marks the one being read and, first, goes back to the top of the page. A page with its
// own bar ([data-section-bar]) keeps it; the others get one with every entry of the sections menu of their tab (or of
// their Config or Builders page), when it has two or more: an entry with parts opens them in a list below it.
(() => {
  const main = document.querySelector('main');
  if (!main || document.body.matches('[data-embedded-template-editor], [data-embedded-dataset-preview]')) return;
  const here = window.location.pathname;
  const hashOf = (link) => {
    const url = new URL(link.href, window.location.href);
    return url.pathname === here && url.hash.length > 1 && url.hash !== '#top' ? url.hash : '';
  };
  const targetOf = (hash) => {
    const id = decodeURIComponent(hash.slice(1));
    return document.getElementById(id) || (id.startsWith('section-') ? sectionPanel(id) : null);
  };
  const isSeparator = (element) => element.matches('[role="separator"]');
  // The entries of the menu of the page, each with its parts (null for a line between them).
  const menuEntries = () => {
    const tab = document.querySelector('.module-tab.active[data-module-sections]');
    const menu = tab ? document.querySelector(`[data-module-sections-for="${CSS.escape(tab.dataset.moduleSections)}"]`) : null;
    if (menu) {
      const entries = [];
      [...menu.children].forEach((child) => {
        if (child.matches('a')) entries.push({link: child, parts: []});
        else if (child.matches('.module-config-group')) {
          const parts = [...child.querySelectorAll(':scope > .module-config-sections > *')].map((part) => (isSeparator(part) ? null : part));
          entries.push({link: child.querySelector(':scope > a'), parts});
        }
      });
      return {entries, menu, name: tab.querySelector('span')?.textContent.trim() || ''};
    }
    // The Config and Builders pages: the sections of the page being shown, the nested ones as parts of the one above.
    const page = [...document.querySelectorAll('.module-config-options .module-config-group, .module-builders-options .module-config-group')]
      .find((group) => { const link = group.querySelector(':scope > a'); return link && new URL(link.href, window.location.href).pathname === here; });
    const entries = [];
    page?.querySelectorAll('.module-config-sections > a').forEach((link) => {
      if (link.classList.contains('is-nested') && entries.length) entries.at(-1).parts.push(link);
      else entries.push({link, parts: []});
    });
    return {entries, menu: page?.closest('[data-module-config-options], [data-module-builders-options]') || null,
            name: page?.querySelector(':scope > a span')?.textContent.trim() || ''};
  };
  const linkTo = (source, hash) => {
    const link = document.createElement('a');
    link.href = hash;
    const icon = source.querySelector(':scope > svg');
    if (icon) link.append(icon.cloneNode(true));
    const label = document.createElement('span');
    label.textContent = source.querySelector(':scope > span')?.textContent.trim() || source.textContent.trim();
    link.append(label);
    return link;
  };
  // Each entry of the bar: its link, its section and, for an entry with parts, the list that opens below it.
  const items = [];
  const groups = [];
  let bar = document.querySelector('[data-section-bar]');
  // (A page with its own bar shows and hides its entries itself; the entries of the others follow their panels.)
  const ownBar = Boolean(bar);
  if (!bar) {
    const {entries, menu, name} = menuEntries();
    const first = [...main.querySelectorAll('.panel')].find((panel) => !panel.parentElement?.closest('.panel'));
    const usable = entries.filter(({link}) => link && hashOf(link));
    if (usable.length < 2 || !first) return;
    bar = document.createElement('nav');
    bar.className = 'section-bar';
    bar.dataset.sectionBar = '';
    bar.setAttribute('aria-label', `${name || 'Page'} sections`);
    const accent = menu ? getComputedStyle(menu).getPropertyValue('--menu-accent').trim() : '';
    if (accent) bar.style.setProperty('--section-bar-accent', accent);
    usable.forEach(({link: source, parts}) => {
      const link = linkTo(source, hashOf(source));
      const item = {link, hash: hashOf(source), parent: null};
      items.push(item);
      const partLinks = parts.filter((part) => !part || hashOf(part));
      if (!partLinks.some(Boolean)) {
        bar.append(link);
        return;
      }
      const label = link.textContent.trim();
      const wrap = document.createElement('span');
      wrap.className = 'section-bar-group';
      const toggle = document.createElement('button');
      toggle.type = 'button';
      toggle.className = 'section-bar-more';
      toggle.setAttribute('aria-haspopup', 'true');
      toggle.setAttribute('aria-expanded', 'false');
      toggle.setAttribute('aria-label', `${label}: its parts`);
      toggle.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';
      wrap.append(link, toggle);
      bar.append(wrap);
      const list = document.createElement('nav');
      list.className = 'section-bar-menu';
      list.setAttribute('popover', 'manual');
      list.setAttribute('aria-label', `${label} parts`);
      if (accent) list.style.setProperty('--section-bar-accent', accent);
      partLinks.forEach((part) => {
        if (!part) {
          const line = document.createElement('div');
          line.setAttribute('role', 'separator');
          list.append(line);
          return;
        }
        const partLink = linkTo(part, hashOf(part));
        list.append(partLink);
        items.push({link: partLink, hash: hashOf(part), parent: item});
      });
      document.body.append(list);
      groups.push({wrap, toggle, list, item});
    });
    // Below the introduction of the page (its hero panel), or above its first panel.
    if (/hero/.test(first.className)) first.after(bar);
    else first.before(bar);
  } else {
    bar.querySelectorAll('a[href*="#"]').forEach((link) => items.push({link, hash: new URL(link.href, window.location.href).hash, parent: null}));
  }
  document.body.classList.add('has-section-bar');
  // The first entry of every bar goes back to the top of the page, marked while no section has reached the bar.
  const toTop = document.createElement('a');
  toTop.href = '#top';
  toTop.className = 'section-bar-top';
  toTop.title = 'Top of the page';
  toTop.setAttribute('aria-label', 'Top of the page');
  toTop.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4h14M12 20V9m-5 5 5-5 5 5"/></svg>';
  toTop.addEventListener('click', (event) => {
    event.preventDefault();
    stopWaitingForSection?.();
    stopKeepingSection?.();
    if (window.location.hash) window.history.replaceState(window.history.state, '', `${window.location.pathname}${window.location.search}`);
    window.scrollTo({top: 0, behavior: 'smooth'});
  });
  bar.prepend(toTop);

  // The colour theme of a themed module (Scoring & GAP Analysis, Network Insights, CDR Analysis, PPT Designer) is chosen
  // at the start of the bar (always in sight, however many sections follow): a copy of the module's own Theme selector,
  // kept in step with it both ways, that changes the theme exactly as that selector does. The selector of the page
  // stays, hidden, as the one the module reads; a page without the bar keeps it in sight.
  const themeSelect = document.querySelector('select[data-section-bar-theme], select[data-scoring-theme-select], select#ni-theme');
  if (themeSelect instanceof HTMLSelectElement && !bar.querySelector('.section-bar-theme')) {
    const field = document.createElement('label');
    field.className = 'section-bar-theme';
    field.title = 'The colour theme of the page and of its exports';
    field.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3a9 9 0 1 0 0 18c1.1 0 1.6-.8 1.6-1.6 0-.5-.2-.8-.4-1.1-.3-.3-.4-.6-.4-1.1 0-.9.7-1.6 1.6-1.6H16a5 5 0 0 0 5-5C21 6.4 17 3 12 3Z"/><circle cx="7.5" cy="11" r="1"/><circle cx="10.5" cy="7.5" r="1"/><circle cx="15" cy="7.5" r="1"/></svg>';
    const copy = document.createElement('select');
    copy.setAttribute('aria-label', 'Colour theme');
    [...themeSelect.options].forEach((option) => copy.append(new Option(option.textContent, option.value, false, option.selected)));
    const sync = () => { if (copy.value !== themeSelect.value) copy.value = themeSelect.value; };
    copy.addEventListener('change', () => {
      if (themeSelect.value === copy.value) return;
      themeSelect.value = copy.value;
      themeSelect.dispatchEvent(new Event('input', {bubbles: true}));
      themeSelect.dispatchEvent(new Event('change', {bubbles: true}));
    });
    themeSelect.addEventListener('change', sync);
    // A module may set its selector without a change event (a theme loaded with its results): the copy reads it again
    // before it opens.
    field.addEventListener('pointerenter', sync);
    copy.addEventListener('focus', sync);
    field.append(copy);
    toTop.after(field);
    (themeSelect.closest('label') || themeSelect).classList.add('section-bar-theme-source');
  }

  // The list of parts opens below its entry on hover, focus or a click on its arrow, and closes on leaving it.
  let closeTimer = 0;
  const place = (group) => {
    const box = group.wrap.getBoundingClientRect();
    // Below the entry or, with the bar at the bottom of a phone, above it; a list longer than the room left scrolls.
    const below = window.innerHeight - box.bottom - 18;
    const above = box.top - 18;
    const up = above > below;
    group.list.style.maxHeight = `${Math.max(120, Math.round(up ? above : below))}px`;
    group.list.style.top = `${Math.round(up ? Math.max(8, box.top - 12 - group.list.offsetHeight) : box.bottom + 6)}px`;
    group.list.style.left = `${Math.round(Math.max(8, Math.min(box.left, window.innerWidth - group.list.offsetWidth - 8)))}px`;
  };
  const close = (group) => {
    if (group.list.matches(':popover-open')) group.list.hidePopover();
    group.toggle.setAttribute('aria-expanded', 'false');
  };
  const open = (group) => {
    window.clearTimeout(closeTimer);
    groups.forEach((other) => { if (other !== group) close(other); });
    if (!group.list.matches(':popover-open')) group.list.showPopover();
    group.toggle.setAttribute('aria-expanded', 'true');
    place(group);
  };
  const closeSoon = (group) => {
    window.clearTimeout(closeTimer);
    closeTimer = window.setTimeout(() => close(group), 220);
  };
  groups.forEach((group) => {
    group.wrap.addEventListener('pointerenter', (event) => { if (event.pointerType === 'mouse') open(group); });
    group.wrap.addEventListener('pointerleave', (event) => { if (event.pointerType === 'mouse') closeSoon(group); });
    group.list.addEventListener('pointerenter', () => window.clearTimeout(closeTimer));
    group.list.addEventListener('pointerleave', (event) => { if (event.pointerType === 'mouse') closeSoon(group); });
    group.wrap.addEventListener('focusin', () => open(group));
    group.toggle.addEventListener('click', () => (group.list.matches(':popover-open') ? close(group) : open(group)));
    group.list.addEventListener('click', (event) => { if (event.target.closest('a')) close(group); });
    group.list.addEventListener('keydown', (event) => { if (event.key === 'Escape') { close(group); group.toggle.focus(); } });
  });
  document.addEventListener('pointerdown', (event) => {
    groups.forEach((group) => { if (!group.wrap.contains(event.target) && !group.list.contains(event.target)) close(group); });
  });
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape') groups.forEach(close); });

  // The sections, found again when the page changes (panels drawn once their data arrives…).
  const targets = new Map();
  const target = (hash) => {
    let element = targets.get(hash);
    if (element === undefined || (element && !element.isConnected)) {
      element = targetOf(hash);
      targets.set(hash, element);
    }
    return element;
  };
  // On a phone, where the bar stands above the bar of the modules, it fits the screen without scrolling (app.css hides
  // its entries and its arrow back to the top, which the button back to the top replaces beside it): after the colour
  // theme (as its icon), the section being read between the previous and the next one. A tap on it opens above the bar
  // the list of every section and part. Each of them goes where its entry of the bar goes, through that entry.
  if (!getComputedStyle(bar).getPropertyValue('--section-bar-accent').trim()) {
    const moduleAccent = getComputedStyle(document.querySelector('.module-tab.active') || bar).getPropertyValue('--tab-accent').trim();
    if (moduleAccent) bar.style.setProperty('--section-bar-accent', moduleAccent);
  }
  const labelOf = (item) => item.link.textContent.replace(/\s+/g, ' ').trim();
  const stepButton = (direction) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'section-bar-step';
    button.title = direction < 0 ? 'Previous section' : 'Next section';
    button.setAttribute('aria-label', button.title);
    button.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${direction < 0 ? 'm15 6-6 6 6 6' : 'm9 6 6 6-6 6'}"/></svg>`;
    return button;
  };
  const previous = stepButton(-1);
  const next = stepButton(1);
  const current = document.createElement('button');
  current.type = 'button';
  current.className = 'section-bar-current';
  current.title = 'Every section of the page';
  current.setAttribute('aria-haspopup', 'true');
  current.setAttribute('aria-expanded', 'false');
  const currentIcon = document.createElement('span');
  currentIcon.className = 'section-bar-current-icon';
  const currentLabel = document.createElement('span');
  currentLabel.className = 'section-bar-current-label';
  current.append(currentIcon, currentLabel);
  current.insertAdjacentHTML('beforeend', '<svg class="section-bar-current-chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 15 6-6 6 6"/></svg>');
  (bar.querySelector(':scope > .section-bar-theme') || toTop).after(previous, current, next);
  const sheet = document.createElement('nav');
  sheet.className = 'section-bar-sheet';
  sheet.hidden = true;
  sheet.setAttribute('aria-label', bar.getAttribute('aria-label') || 'Sections');
  const sheetAccent = getComputedStyle(bar).getPropertyValue('--section-bar-accent').trim();
  if (sheetAccent) sheet.style.setProperty('--section-bar-accent', sheetAccent);
  document.body.append(sheet);
  // A panel hidden as a tab (Ticket Center shows one of its views at a time) is still a section of the page: its entry
  // opens it. Another hidden panel (the Charts Panel of PPT Designer without PPTs…) is not.
  const isTab = (element) => Boolean(element?.matches('[role="tabpanel"]'));
  const hiddenSection = (item) => {
    const element = target(item.hash);
    return Boolean(element?.hidden) && !isTab(element);
  };
  // The sections that can be reached now (in sight on the page, or a view of its tabs), in their order: those the
  // arrows step through.
  const reachable = () => items.filter((item) => {
    if (item.link.hidden) return false;
    const element = target(item.hash);
    return Boolean(element && (isTab(element) || (!element.hidden && element.getClientRects().length)));
  });
  let shownItem = null;
  let shownLabel = null;
  const showCurrent = (active) => {
    const label = active ? labelOf(active) : 'Sections';
    if (active !== shownItem || label !== shownLabel) {
      shownItem = active;
      shownLabel = label;
      const icon = active?.link.querySelector('svg')?.cloneNode(true);
      icon?.removeAttribute('class');
      if (icon) currentIcon.replaceChildren(icon);
      else currentIcon.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16"/></svg>';
      currentLabel.textContent = label;
    }
    const list = reachable();
    previous.disabled = !active;
    next.disabled = Boolean(list.length) && list.indexOf(active) === list.length - 1;
  };
  const step = (direction) => {
    const list = reachable();
    const to = list[(shownItem ? list.indexOf(shownItem) : -1) + direction];
    if (to) to.link.click();
    else if (direction < 0) toTop.click();
  };
  const closeSheet = () => {
    if (sheet.hidden) return;
    sheet.hidden = true;
    current.setAttribute('aria-expanded', 'false');
  };
  const openSheet = () => {
    sheet.replaceChildren(...items.filter((item) => !item.link.hidden && !item.link.closest('[hidden]') && !hiddenSection(item)).map((item) => {
      const link = document.createElement('a');
      link.href = item.hash;
      if (item.parent) link.classList.add('is-part');
      if (item === shownItem) { link.classList.add('is-active'); link.setAttribute('aria-current', 'location'); }
      const icon = item.link.querySelector('svg')?.cloneNode(true);
      icon?.removeAttribute('class');
      const name = document.createElement('span');
      name.textContent = labelOf(item);
      link.append(...(icon ? [icon] : []), name);
      link.addEventListener('click', (event) => {
        event.preventDefault();
        closeSheet();
        item.link.click();
      });
      return link;
    }));
    sheet.hidden = false;
    current.setAttribute('aria-expanded', 'true');
    sheet.querySelector('.is-active')?.scrollIntoView({block: 'nearest'});
  };
  current.addEventListener('click', () => (sheet.hidden ? openSheet() : closeSheet()));
  previous.addEventListener('click', () => { closeSheet(); step(-1); });
  next.addEventListener('click', () => { closeSheet(); step(1); });
  document.addEventListener('click', (event) => {
    if (!sheet.hidden && !sheet.contains(event.target) && !current.contains(event.target)) closeSheet();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !sheet.hidden) { closeSheet(); current.focus(); }
  });

  // A bar wider than the window gets smaller labels, then loses its icons, before scrolling sideways.
  let fitted = 0;
  const fit = () => {
    if (fitted === window.innerWidth) return;
    fitted = window.innerWidth;
    bar.classList.remove('is-compact', 'is-dense');
    ['is-compact', 'is-dense'].forEach((size) => { if (bar.scrollWidth > bar.clientWidth + 1) bar.classList.add(size); });
  };
  let frame = 0;
  const update = () => {
    frame = 0;
    fit();
    const offset = (parseFloat(getComputedStyle(document.body).getPropertyValue('--section-top-offset')) || 0) + moduleTabsOffset() + 24;
    const atEnd = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 2;
    // The section being read: the last one whose top has reached the bar (the last one in sight at the end of the page).
    let active = null;
    // An entry whose panel is hidden (the Charts Panel of PPT Designer without PPTs…) is hidden with it.
    if (!ownBar) items.forEach((item) => {
      const hide = hiddenSection(item);
      const entry = item.parent ? null : item.link.closest('.section-bar-group') || item.link;
      if (entry && entry.hidden !== hide) entry.hidden = hide;
    });
    items.forEach((item) => {
      const element = target(item.hash);
      if (!element || element.hidden || !element.getClientRects().length) return;
      const top = element.getBoundingClientRect().top;
      if (top <= offset || (atEnd && top < window.innerHeight)) active = item;
    });
    showCurrent(active);
    toTop.classList.toggle('is-active', !active);
    if (active) toTop.removeAttribute('aria-current');
    else toTop.setAttribute('aria-current', 'location');
    items.forEach((item) => {
      const current = item === active || item === active?.parent;
      item.link.classList.toggle('is-active', current);
      if (current) item.link.setAttribute('aria-current', 'location');
      else item.link.removeAttribute('aria-current');
    });
    // On a narrow window the bar scrolls sideways: the marked section stays in sight.
    const marked = active ? (active.parent || active).link.closest('.section-bar-group') || (active.parent || active).link : toTop;
    if (marked && bar.contains(marked) && bar.scrollWidth > bar.clientWidth) {
      const left = marked.offsetLeft - (bar.clientWidth - marked.offsetWidth) / 2;
      if (Math.abs(bar.scrollLeft - left) > 4) bar.scrollLeft = left;
    }
    groups.forEach((group) => { if (group.list.matches(':popover-open')) place(group); });
  };
  const schedule = () => { if (!frame) frame = window.requestAnimationFrame(update); };
  window.addEventListener('scroll', schedule, {passive: true});
  window.addEventListener('resize', schedule);
  main.addEventListener('toggle', schedule, true);
  let settle = 0;
  new MutationObserver(() => {
    window.clearTimeout(settle);
    settle = window.setTimeout(() => { targets.clear(); schedule(); }, 250);
  }).observe(main, {childList: true, subtree: true, attributes: true, attributeFilter: ['hidden']});
  update();
})();

// The sections of each main module open below its tab on hover or focus; the tab itself still opens the module,
// at its top when it is the page being shown.
(() => {
  const menus = new Map([...document.querySelectorAll('[data-module-sections-for]')].map((menu) => [menu.dataset.moduleSectionsFor, menu]));
  let hideTimer = 0;
  const hideAll = (except = null) => menus.forEach((menu) => { if (menu !== except && menu.matches(':popover-open')) menu.hidePopover(); });
  const show = (tab, menu) => {
    window.clearTimeout(hideTimer);
    hideAll(menu);
    if (!menu.matches(':popover-open')) menu.showPopover();
    const bounds = tab.getBoundingClientRect();
    const width = menu.getBoundingClientRect().width;
    // Explicit opposite edges keep the menu content-sized in browsers (Safari on iOS) whose popover defaults would
    // otherwise stretch it to the bottom of the screen.
    menu.style.right = 'auto';
    menu.style.bottom = 'auto';
    menu.style.left = `${Math.max(8, Math.min(bounds.left, window.innerWidth - width - 8))}px`;
    menu.style.top = `${bounds.bottom + 4}px`;
    menu.style.maxHeight = `${Math.max(160, window.innerHeight - bounds.bottom - 12)}px`;
  };
  const scheduleHide = (menu) => {
    window.clearTimeout(hideTimer);
    hideTimer = window.setTimeout(() => {
      if (menu.matches(':popover-open') && !menu.matches(':hover') && !menu.contains(document.activeElement)) menu.hidePopover();
    }, 200);
  };
  document.querySelectorAll('[data-module-sections]').forEach((tab) => {
    const menu = menus.get(tab.dataset.moduleSections);
    if (!menu) return;
    tab.addEventListener('mouseenter', () => show(tab, menu));
    tab.addEventListener('mouseleave', () => scheduleHide(menu));
    tab.addEventListener('focus', () => show(tab, menu));
    tab.addEventListener('blur', () => scheduleHide(menu));
    menu.addEventListener('mouseenter', () => window.clearTimeout(hideTimer));
    menu.addEventListener('mouseleave', () => scheduleHide(menu));
    menu.addEventListener('focusout', () => scheduleHide(menu));
    menu.addEventListener('click', (event) => { if (event.target.closest('a, button')) menu.hidePopover(); });
    tab.addEventListener('click', (event) => {
      if (tab.pathname !== window.location.pathname || event.metaKey || event.ctrlKey || event.shiftKey) return;
      event.preventDefault();
      hideAll();
      if (window.location.hash) window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`);
      window.scrollTo({top: 0, behavior: 'smooth'});
    });
  });
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape') hideAll(); });
  window.addEventListener('scroll', () => hideAll(), {passive: true});
})();

// About: the credits of the application, opened from the Help menu.
(() => {
  const overlay = document.querySelector('[data-about-overlay]');
  if (!overlay) return;
  const close = () => { overlay.hidden = true; };
  document.querySelectorAll('[data-about-open]').forEach((button) => button.addEventListener('click', (event) => {
    // (The title of the header is a link to the Changelog where there is no About.)
    event.preventDefault();
    overlay.hidden = false;
    overlay.querySelector('[data-about-close]')?.focus();
  }));
  overlay.querySelector('[data-about-close]')?.addEventListener('click', close);
  overlay.addEventListener('click', (event) => { if (event.target === overlay) close(); });
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && !overlay.hidden) close(); });
})();

// Back to the top of the page (the button below and the logo of the header), without the section in the address.
function backToTopOfPage() {
  if (window.location.hash) window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`);
  window.scrollTo({top: 0, behavior: 'smooth'});
}
document.querySelectorAll('[data-scroll-top]').forEach((logo) => logo.addEventListener('click', backToTopOfPage));

// Back to the top of the page: shown once a page that scrolls is scrolled down, in the colour of its module
// (the selected tab, or the theme of the page sections navigator in the other pages).
(() => {
  const button = document.querySelector('[data-back-to-top]');
  if (!button) return;
  const activeTab = document.querySelector('.module-tabs .module-tab.active');
  const accent = (activeTab && getComputedStyle(activeTab).getPropertyValue('--tab-accent').trim())
    || getComputedStyle(document.getElementById('page-panel-navigator') || document.body).getPropertyValue('--panel-nav-border').trim();
  if (accent) button.style.setProperty('--back-to-top', accent);
  button.hidden = false;
  const sync = () => {
    const scrollable = document.documentElement.scrollHeight > window.innerHeight + 40;
    button.classList.toggle('is-visible', scrollable && window.scrollY > Math.min(400, window.innerHeight / 2));
    button.tabIndex = button.classList.contains('is-visible') ? 0 : -1;
    button.setAttribute('aria-hidden', String(!button.classList.contains('is-visible')));
  };
  button.addEventListener('click', backToTopOfPage);
  window.addEventListener('scroll', sync, {passive: true});
  window.addEventListener('resize', sync);
  sync();
})();

// Where each page was left, kept as it is left, for the module opened again from the bar at the bottom of a phone
// (window.pageReopened, base.html): the page goes back there, following it while its panels fill, until it is reached
// and stays or the user scrolls. Scoring & GAP Analysis, Non-Qualified Calls, Network Insights and PPT Designer keep and
// apply their own.
(() => {
  if (['/scoring', '/non-qualified-calls', '/network-insights', '/ppt-designer'].includes(window.location.pathname)) return;
  const key = `drivetest-analyzer:page-scroll:${document.body.dataset.authenticatedUser || 'anonymous'}:${window.location.pathname}`;
  let top = 0;
  let stopped = true;
  // (Left while it is still going back there, the page keeps the position it goes back to.)
  window.addEventListener('pagehide', () => {
    try { window.sessionStorage.setItem(key, String(stopped ? Math.round(window.scrollY) : top)); } catch (_error) { /* Optional. */ }
  });
  if (window.pageReopened !== true) return;
  try { top = Number(window.sessionStorage.getItem(key)) || 0; } catch (_error) { /* Optional: the page opens at its top. */ }
  if (top <= 0) return;
  if ('scrollRestoration' in window.history) window.history.scrollRestoration = 'manual';
  stopped = false;
  const stop = () => { stopped = true; };
  ['wheel', 'touchstart', 'keydown', 'pointerdown'].forEach((type) => window.addEventListener(type, stop, {once: true, passive: true}));
  const deadline = window.performance.now() + 10000;
  let reachedAt = 0;
  const follow = () => {
    if (stopped) return;
    window.scrollTo({top, left: 0, behavior: 'auto'});
    const now = window.performance.now();
    const reached = Math.abs(window.scrollY - top) < 2;
    if (!reached) reachedAt = 0;
    else if (!reachedAt) reachedAt = now;
    // Kept a moment after it is reached: panels drawn above it would move it again.
    if (now > deadline || (reachedAt && now - reachedAt > 1200)) {
      stopped = true;
      return;
    }
    window.setTimeout(follow, 100);
  };
  follow();
})();

// The red card of every page: the Operators, Vendors and Campaigns of the CDRs that no map assigns,
// shown until they are assigned. Editors open the assignment table from it; other roles are asked
// to tell an administrator.
(() => {
  const card = document.querySelector('[data-unassigned-values-card]');
  if (!card) return;
  const TARGETS = {
    operator: {title: 'Operators', href: '/workspace-config#operator-assignments', action: 'Assign Operators'},
    vendor: {title: 'Vendors', href: '/workspace-config#vendor-assignments', action: 'Assign Vendors'},
    campaign: {title: 'Campaigns', href: '/workspace-config#campaign-maps', action: 'Assign Campaigns'},
  };
  const MAX_LISTED = 6;
  const COLLAPSED_KEY = 'drivetest-analyzer:unassigned-values-card-collapsed';
  const canEdit = card.dataset.canEdit === '1';
  const element = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  // On a short screen (a laptop, see the Laptop screens of app.css) and on a phone it starts minimized, so as not to cover
  // the page, until it is opened.
  const SHORT_SCREEN = '(max-width: 640px), (min-width: 641px) and (max-height: 860px)';
  const collapsed = () => {
    try {
      const kept = window.sessionStorage.getItem(COLLAPSED_KEY);
      if (kept !== null) return kept === '1';
    } catch (_error) { /* Remembered for this page only. */ }
    return window.matchMedia(SHORT_SCREEN).matches;
  };
  const render = (unassigned) => {
    const kinds = Object.keys(TARGETS).filter((kind) => Array.isArray(unassigned?.[kind]) && unassigned[kind].length);
    card.hidden = !kinds.length;
    if (!kinds.length) {
      card.replaceChildren();
      return;
    }
    const total = kinds.reduce((sum, kind) => sum + unassigned[kind].length, 0);
    const header = element('div', 'unassigned-values-card-header');
    header.append(element('span', 'unassigned-values-card-icon', '!'),
      element('strong', 'unassigned-values-card-title', `${total} unassigned ${total === 1 ? 'value' : 'values'} in the CDRs`));
    const toggle = element('button', 'unassigned-values-card-toggle');
    toggle.type = 'button';
    const body = element('div', 'unassigned-values-card-body');
    const applyCollapsed = (value) => {
      card.classList.toggle('is-collapsed', value);
      body.hidden = value;
      toggle.textContent = value ? '+' : '−';
      toggle.title = value ? 'Show the unassigned values' : 'Minimize';
      toggle.setAttribute('aria-label', toggle.title);
      toggle.setAttribute('aria-expanded', String(!value));
    };
    toggle.addEventListener('click', () => {
      const value = !card.classList.contains('is-collapsed');
      try { window.sessionStorage.setItem(COLLAPSED_KEY, value ? '1' : '0'); } catch (_error) { /* Remembered for this page only. */ }
      applyCollapsed(value);
    });
    header.append(toggle);
    body.append(element('p', 'unassigned-values-card-copy',
      'The processed CDRs have values that no Operator, Vendor or Campaign Map assigns: they are shown with their own name and never grouped with other values.'));
    const list = element('ul', 'unassigned-values-card-list');
    kinds.forEach((kind) => {
      const values = unassigned[kind];
      const item = element('li');
      const listed = values.slice(0, MAX_LISTED).join(', ') + (values.length > MAX_LISTED ? ` and ${values.length - MAX_LISTED} more` : '');
      item.append(element('strong', '', `${TARGETS[kind].title} (${values.length}): `), element('span', 'unassigned-values-card-values', listed));
      item.title = values.join('\n');
      if (canEdit) {
        const link = element('a', 'unassigned-values-card-action', TARGETS[kind].action);
        link.href = TARGETS[kind].href;
        item.append(link);
      }
      list.append(item);
    });
    body.append(list);
    if (!canEdit) {
      body.append(element('p', 'unassigned-values-card-copy unassigned-values-card-ask',
        'Inform an administrator so they can assign them in Workspace Config.'));
    }
    card.replaceChildren(header, body);
    applyCollapsed(collapsed());
  };
  try {
    render(JSON.parse(document.getElementById('unassigned-mapping-values')?.textContent || '{}'));
  } catch (_error) {
    render({});
  }
  let refreshing = false;
  const refresh = async () => {
    if (refreshing || document.hidden) return;
    refreshing = true;
    try {
      const response = await fetch('/api/mapping-assignments/unassigned', {credentials: 'same-origin', priority: 'low'});
      if (response.ok) render((await response.json()).unassigned || {});
    } catch (_error) {
      // The card keeps its values until the next check.
    } finally {
      refreshing = false;
    }
  };
  document.addEventListener('mapping-assignments-changed', refresh);
  document.addEventListener('visibilitychange', refresh);
  window.setInterval(refresh, 60000);

  // With task cards on screen, the card takes the middle of their row, between those of other workspaces and of the open
  // workspace and as wide as them, or stands above the cards of the system when they hold that middle; alone, it stands
  // at the bottom centre. The button back to the top rises above a card that would cover it (app.css). Task cards in the
  // panel of the status bar (ticket #246) do not stand at the bottom of the page.
  const root = document.documentElement;
  const panels = document.getElementById('background-task-panels');
  const docks = [...document.querySelectorAll('[data-background-task-dock]')].filter((dock) => !dock.closest('[data-status-panel]'));
  const systemDock = docks.find((dock) => dock.dataset.backgroundTaskDock === 'system');
  const backToTop = document.querySelector('[data-back-to-top]');
  const shown = (element) => Boolean(element && element.children.length && element.getBoundingClientRect().width);
  const lift = (name, tops) => {
    const gap = 0.65 * parseFloat(getComputedStyle(root).fontSize);
    if (tops.length) root.style.setProperty(name, `${Math.ceil(window.innerHeight - Math.min(...tops) + gap)}px`);
    else root.style.removeProperty(name);
  };
  const placeCard = () => {
    const inRow = !card.hidden && docks.some(shown);
    panels?.toggleAttribute('data-with-unassigned-card', inRow);
    card.toggleAttribute('data-in-task-row', inRow);
    lift('--unassigned-values-card-bottom', inRow && shown(systemDock) ? [systemDock.getBoundingClientRect().top] : []);
    if (!backToTop) return;
    const button = backToTop.getBoundingClientRect();
    lift('--back-to-top-bottom', [...docks.filter(shown), ...(card.hidden ? [] : [card])].map((element) => element.getBoundingClientRect())
      .filter((bounds) => bounds.width && bounds.left < button.right && bounds.right > button.left).map((bounds) => bounds.top));
  };
  if (typeof ResizeObserver === 'function') [card, ...docks].forEach((element) => new ResizeObserver(placeCard).observe(element));
  const changes = new MutationObserver(placeCard);
  changes.observe(card, {attributes: true, attributeFilter: ['hidden', 'class'], childList: true});
  docks.forEach((dock) => changes.observe(dock, {childList: true}));
  window.addEventListener('resize', placeCard);
  placeCard();
})();
// Leaving through a link of the application asks with the application's own dialog.
// Reloading, closing the tab or going back can only show the browser's dialog.
let leavingWithUnsavedMappings = false;
document.addEventListener('click', async (event) => {
  const link = event.target instanceof Element ? event.target.closest('a[href]') : null;
  if (!link || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  if (link.target && link.target !== '_self') return;
  if (link.hasAttribute('download')) return;
  const destination = new URL(link.href, window.location.href);
  if (destination.origin !== window.location.origin || (destination.pathname === window.location.pathname && destination.hash)) return;
  const unsaved = document.querySelectorAll('.mapping-row-unsaved').length;
  if (!unsaved) return;
  event.preventDefault();
  const leave = await showConfirmDialog(
    `${unsaved} Operator or Vendor Map ${unsaved === 1 ? 'label has' : 'labels have'} unsaved changes. Leave this page without saving them?`,
    {title: 'Unsaved mapping changes', confirmLabel: 'Leave without saving', cancelLabel: 'Stay on this page'},
  );
  if (!leave) return;
  leavingWithUnsavedMappings = true;
  window.location.assign(destination.href);
}, true);
window.addEventListener('beforeunload', (event) => {
  if (leavingWithUnsavedMappings || !document.querySelector('.mapping-row-unsaved')) return;
  event.preventDefault();
  event.returnValue = '';
});

function sizeAdminDatasetNameColumn(panel = document) {
  const table = panel.querySelector?.('.admin-datasets-table');
  const nameColumn = table?.querySelector('[data-admin-dataset-name-column]');
  const inputs = table?.querySelectorAll('[data-admin-dataset-name-input]');
  if (!table || !nameColumn || !inputs?.length) return;

  const probe = document.createElement('span');
  const sample = inputs[0];
  const styles = window.getComputedStyle(sample);
  probe.style.cssText = `position:absolute;visibility:hidden;white-space:pre;font:${styles.font};letter-spacing:${styles.letterSpacing};`;
  document.body.appendChild(probe);
  const longest = Math.max(...Array.from(inputs, (input) => {
    probe.textContent = input.value;
    return probe.getBoundingClientRect().width;
  }));
  probe.remove();
  nameColumn.style.width = `${Math.ceil(longest + 82)}px`;
}

function bindAdminDatasetRenameForm(form) {
  if (form.dataset.renameBound === '1') return;
  form.dataset.renameBound = '1';
  const input = form.querySelector('[data-admin-dataset-name-input]');
  const save = form.querySelector('[data-admin-dataset-rename-save]');
  if (!(input instanceof HTMLInputElement) || !(save instanceof HTMLButtonElement)) return;
  let savedName = input.value;

  input.addEventListener('focus', () => { save.hidden = false; });
  input.addEventListener('blur', () => {
    window.setTimeout(() => {
      if (document.activeElement === input) return;
      input.value = savedName;
      save.hidden = true;
    }, 120);
  });
  // Keep focus on the field while the button is pressed so blur does not hide
  // the confirmation control before its form submission is dispatched.
  save.addEventListener('mousedown', (event) => event.preventDefault());
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    showLoadingOverlay(
      form.dataset.loadingLabel || 'Renaming dataset',
      form.dataset.loadingCopy || 'Please wait while the dataset file, path and materialised references are updated.',
    );
    try {
      const response = await fetch(form.action, {
        method: 'POST', body: new FormData(form), credentials: 'same-origin',
        headers: {Accept: 'application/json'},
      });
      const content = await response.text();
      if (!response.ok) {
        let message = `The dataset could not be renamed (status ${response.status}).`;
        try { message = JSON.parse(content).detail || message; } catch (_error) { /* Use fallback message. */ }
        throw new Error(message);
      }
      const payload = JSON.parse(content);
      savedName = String(payload.file_name || input.value);
      input.value = savedName;
      input.setAttribute('size', String(savedName.length));
      save.hidden = true;
      const row = form.closest('tr');
      const pathCell = row?.querySelector('td[data-label="Path"]');
      if (pathCell) pathCell.textContent = String(payload.stored_path || '');
      row?.querySelectorAll('[data-dataset-name]').forEach((control) => {
        control.dataset.datasetName = savedName;
      });
      window.requestAnimationFrame(() => sizeAdminDatasetNameColumn(form.closest('[data-panel-state-key="admin:datasets"]')));
    } catch (error) {
      showInfoDialog(error instanceof Error ? error.message : 'The dataset could not be renamed.', {
        title: 'Dataset Rename Failed', tone: 'error',
      });
    } finally {
      hideLoadingOverlay();
    }
  });
}

document.querySelectorAll('[data-admin-dataset-rename-form]').forEach(bindAdminDatasetRenameForm);

function remapAdminDatasetControls(idMapping) {
  if (!idMapping || typeof idMapping !== 'object') return;
  const controls = document.querySelectorAll([
    '[data-admin-vendor-mapping-choice]',
    '[data-admin-vendor-clearing-choice]',
    '[data-admin-reprocess-dataset-choice]',
    '[data-admin-vendor-mapping-dialog] option[value]',
  ].join(', '));
  controls.forEach((control) => {
    const replacement = idMapping[String(control.value)];
    if (replacement !== undefined) control.value = String(replacement);
  });
}

function refreshAdminIndividualDatasetOptions(freshDocument) {
  const currentSelect = document.querySelector('[data-database-table-select]');
  const freshSelect = freshDocument.querySelector('[data-database-table-select]');
  if (!(currentSelect instanceof HTMLSelectElement) || !(freshSelect instanceof HTMLSelectElement)) return;
  const currentGroup = Array.from(currentSelect.querySelectorAll('optgroup'))
    .find((group) => group.label === 'Individual Datasets');
  const freshGroup = Array.from(freshSelect.querySelectorAll('optgroup'))
    .find((group) => group.label === 'Individual Datasets');
  if (!currentGroup || !freshGroup) return;
  const selectedValue = currentSelect.value;
  currentGroup.replaceWith(freshGroup);
  if (Array.from(currentSelect.options).some((option) => option.value === selectedValue)) {
    currentSelect.value = selectedValue;
  }
}

document.addEventListener('submit', async (event) => {
  const form = event.target instanceof HTMLFormElement
    ? event.target.closest('[data-admin-dataset-move-form]')
    : null;
  if (!(form instanceof HTMLFormElement)) return;
  event.preventDefault();
  if (form.dataset.moveSubmitting === '1') return;
  form.dataset.moveSubmitting = '1';
  const scrollTop = window.scrollY;
  const scrollLeft = window.scrollX;
  showLoadingOverlay(form.dataset.loadingLabel, form.dataset.loadingCopy);
  try {
    const response = await fetch(form.action, {
      method: 'POST',
      body: new FormData(form),
      credentials: 'same-origin',
      headers: {Accept: 'application/json', 'X-Requested-With': 'XMLHttpRequest'},
    });
    const content = await response.text();
    let payload = {};
    try { payload = content ? JSON.parse(content) : {}; } catch (_error) { /* Use the request fallback below. */ }
    if (!response.ok) {
      throw new Error(payload.detail || `The dataset order could not be updated (status ${response.status}).`);
    }

    const pageResponse = await fetch('/admin', {
      credentials: 'same-origin',
      cache: 'no-store',
      headers: {'X-Requested-With': 'XMLHttpRequest'},
    });
    if (!pageResponse.ok) throw new Error('The updated Dataset Management table could not be loaded.');
    const freshDocument = new DOMParser().parseFromString(await pageResponse.text(), 'text/html');
    const currentTable = document.querySelector('.admin-datasets-table');
    const freshTable = freshDocument.querySelector('.admin-datasets-table');
    if (!(currentTable instanceof HTMLTableElement) || !(freshTable instanceof HTMLTableElement)) {
      throw new Error('The updated Dataset Management table could not be found.');
    }

    const existingPager = currentTable.closest('.table-wrap')?.nextElementSibling;
    if (existingPager?.classList.contains('mobile-card-pagination')) existingPager.remove();
    currentTable.replaceWith(freshTable);
    remapAdminDatasetControls(payload.id_mapping);
    refreshAdminIndividualDatasetOptions(freshDocument);
    freshTable.querySelectorAll('[data-admin-dataset-rename-form]').forEach(bindAdminDatasetRenameForm);
    freshTable.querySelectorAll('form[data-confirm]').forEach(bindConfirmForm);
    window.requestAnimationFrame(() => {
      sizeAdminDatasetNameColumn(freshTable.closest('[data-panel-state-key="admin:datasets"]'));
      window.scrollTo({top: scrollTop, left: scrollLeft, behavior: 'auto'});
    });
  } catch (error) {
    showInfoDialog(error instanceof Error ? error.message : 'The dataset order could not be updated.', {
      title: 'Dataset Reordering Failed', tone: 'error',
    });
  } finally {
    form.dataset.moveSubmitting = '0';
    hideLoadingOverlay();
  }
});

function setupAdminDatasetChangeDraft() {
  const table = document.querySelector('.admin-datasets-table');
  const body = table?.querySelector('[data-admin-dataset-draft-body]');
  const apply = document.querySelector('[data-admin-dataset-apply-changes]');
  const draftStatus = document.querySelector('[data-admin-dataset-draft-status]');
  if (!(table instanceof HTMLTableElement) || !(body instanceof HTMLTableSectionElement) || !(apply instanceof HTMLButtonElement)) return;

  const originalOrder = Array.from(body.querySelectorAll('tr[data-admin-dataset-id]'), (row) => String(row.dataset.adminDatasetId));
  const reorderingBlocked = table.dataset.adminDatasetReorderingBlocked === '1';
  let submitting = false;
  const rows = () => Array.from(body.querySelectorAll('tr[data-admin-dataset-id]'));
  const draft = () => {
    const order = rows().map((row) => String(row.dataset.adminDatasetId));
    const names = {};
    body.querySelectorAll('[data-admin-dataset-name-input]').forEach((input) => {
      if (!(input instanceof HTMLInputElement)) return;
      const row = input.closest('tr[data-admin-dataset-id]');
      const original = String(input.dataset.adminDatasetOriginalName || '');
      if (row?.dataset.adminDatasetId && input.value !== original) names[row.dataset.adminDatasetId] = input.value;
    });
    return {order, names};
  };
  const sync = () => {
    const current = draft();
    const orderChanged = current.order.some((id, index) => id !== originalOrder[index]);
    const renamedCount = Object.keys(current.names).length;
    const changed = orderChanged || renamedCount > 0;
    apply.disabled = submitting || !changed;
    if (draftStatus instanceof HTMLElement) {
      const details = [];
      if (renamedCount > 0) details.push(`${renamedCount} name change${renamedCount === 1 ? '' : 's'}`);
      if (orderChanged) details.push('row order changed');
      draftStatus.textContent = submitting ? 'Changes are being queued…' : (details.join(' · ') || 'No changes pending');
    }
    rows().forEach((row, index, collection) => {
      row.querySelectorAll('[data-admin-dataset-move]').forEach((button) => {
        if (!(button instanceof HTMLButtonElement)) return;
        button.disabled = reorderingBlocked
          || (button.dataset.adminDatasetMove === 'up' && index === 0)
          || (button.dataset.adminDatasetMove === 'down' && index === collection.length - 1);
      });
    });
    sizeAdminDatasetNameColumn(table.closest('[data-panel-state-key="admin:datasets"]'));
  };
  body.addEventListener('click', (event) => {
    const button = event.target instanceof Element ? event.target.closest('[data-admin-dataset-move]') : null;
    if (!(button instanceof HTMLButtonElement) || button.disabled || submitting) return;
    const row = button.closest('tr[data-admin-dataset-id]');
    if (!row) return;
    if (button.dataset.adminDatasetMove === 'up' && row.previousElementSibling) body.insertBefore(row, row.previousElementSibling);
    if (button.dataset.adminDatasetMove === 'down' && row.nextElementSibling) body.insertBefore(row.nextElementSibling, row);
    sync();
  });
  body.addEventListener('input', (event) => {
    if (event.target instanceof HTMLInputElement && event.target.matches('[data-admin-dataset-name-input]')) sync();
  });
  apply.addEventListener('click', async () => {
    const changes = draft();
    if (apply.disabled || submitting) return;
    submitting = true;
    sync();
    try {
      const response = await fetch('/admin/datasets/apply-changes', {
        method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/json', Accept: 'application/json'},
        body: JSON.stringify(changes),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.detail || 'The dataset changes could not be queued.');
      apply.textContent = 'Changes queued';
      if (draftStatus instanceof HTMLElement) draftStatus.textContent = 'Changes are running in the background';
      showInfoDialog('Dataset changes are being applied in the background. You can follow progress or stop the task from the floating task panel.', {
        title: 'Dataset changes queued', tone: 'success',
      });
    } catch (error) {
      submitting = false;
      sync();
      showInfoDialog(error instanceof Error ? error.message : 'The dataset changes could not be queued.', {
        title: 'Dataset changes failed', tone: 'error',
      });
    }
  });
  sync();
}

setupAdminDatasetChangeDraft();

document.querySelectorAll('[data-file-picker-input]').forEach((filePickerInput) => {
  const filePickerText = filePickerInput.closest('.file-picker-shell')?.querySelector('[data-file-picker-text]');
  if (!(filePickerInput instanceof HTMLInputElement) || !(filePickerText instanceof HTMLElement)) return;
  filePickerInput.addEventListener('change', () => {
    const files = Array.from(filePickerInput.files || []);
    if (files.length === 0) {
      filePickerText.textContent = 'No files selected';
      return;
    }
    if (files.length === 1) {
      filePickerText.textContent = files[0].name;
      return;
    }
    filePickerText.textContent = `${files.length} files selected`;
  });
});

if (inputKindSelect && datasetSelect) {
  const persistControlValue = (control, value) => {
    try {
      window.localStorage.setItem(buildPersistenceKey(control), JSON.stringify(value));
    } catch (_error) {
      // Ignore storage failures.
    }
  };

  const syncDatasetOptions = () => {
    const selectedKind = String(inputKindSelect.value || '');
    const options = Array.from(datasetSelect.options);
    let firstVisibleValue = '';

    options.forEach((option) => {
      const optionKind = String(option.dataset.datasetKind || 'generic');
      const visible = !selectedKind || optionKind === selectedKind;
      option.hidden = !visible;
      option.disabled = !visible;
      if (visible && !firstVisibleValue) {
        firstVisibleValue = option.value;
      }
    });

    const selectedOption = datasetSelect.selectedOptions[0];
    if (!selectedOption || selectedOption.hidden || selectedOption.disabled) {
      datasetSelect.value = firstVisibleValue;
    }
  };

  inputKindSelect.addEventListener('change', syncDatasetOptions);
  syncDatasetOptions();

  const persistActiveDatasetContext = () => {
    const params = new URLSearchParams(window.location.search);
    const currentDatasetId = params.get('dataset_id') || datasetSelect.value;
    if (!currentDatasetId) return;

    const matchingOption = Array.from(datasetSelect.options).find((option) => String(option.value) === String(currentDatasetId));
    if (!matchingOption) return;

    persistControlValue(datasetSelect, String(currentDatasetId));
    const datasetKind = String(matchingOption.dataset.datasetKind || '');
    if (datasetKind) {
      persistControlValue(inputKindSelect, datasetKind);
    }
    const datasetParams = new URLSearchParams();
    datasetParams.set('dataset_id', String(currentDatasetId));
    if (datasetKind) {
      datasetParams.set('input_kind', datasetKind);
    }
    persistActiveDatasetState(datasetParams);
  };

  const maybeRestoreLastDataset = () => {
    if (window.location.pathname !== '/datasets-analysis' || hasPendingLocationRestore) return;
    const params = new URLSearchParams(window.location.search);
    if (params.has('dataset_id')) {
      persistActiveDatasetContext();
      return;
    }
    const persistedDatasetId = window.localStorage.getItem(buildPersistenceKey(datasetSelect));
    if (!persistedDatasetId) return;

    let restoredValue;
    try {
      restoredValue = JSON.parse(persistedDatasetId);
    } catch (_error) {
      return;
    }
    if (!restoredValue) return;

    const matchingOption = Array.from(datasetSelect.options).find((option) => String(option.value) === String(restoredValue));
    if (!matchingOption) return;

    params.set('dataset_id', String(restoredValue));
    const matchingKind = String(matchingOption.dataset.datasetKind || '');
    if (matchingKind) {
      params.set('input_kind', matchingKind);
    } else if (inputKindSelect.value) {
      params.set('input_kind', String(inputKindSelect.value));
    }
    replaceLocation(`/datasets-analysis?${params.toString()}`);
  };

  persistActiveDatasetContext();
  maybeRestoreLastDataset();
}

if (logTypeFilter) {
  const syncLogRows = () => {
    const selectedType = String(logTypeFilter.value || 'Error');
    document.querySelectorAll('[data-log-row]').forEach((row) => {
      const rowType = String(row.getAttribute('data-log-type') || 'Info');
      row.hidden = selectedType !== 'all' && rowType !== selectedType;
    });
  };

  logTypeFilter.addEventListener('change', syncLogRows);
  syncLogRows();
}

const appLogsPanel = document.querySelector('[data-app-logs-panel]');
if (appLogsPanel) {
  const appLogFiltersStorageKey = 'drivetest-analyzer:/app-logs:filters';
  const userFilter = appLogsPanel.querySelector('[data-app-log-user-filter]');
  const executorFilter = appLogsPanel.querySelector('[data-app-log-executor-filter]');
  const dateFilter = appLogsPanel.querySelector('[data-app-log-date-filter]');
  const typeFilter = appLogsPanel.querySelector('[data-app-log-type-filter]');
  const actionFilter = appLogsPanel.querySelector('[data-app-log-action-filter]');
  const clearFilters = appLogsPanel.querySelector('[data-app-log-clear-filters]');
  const noResults = appLogsPanel.querySelector('[data-app-log-no-results]');
  const body = appLogsPanel.querySelector('[data-app-log-body]');
  const count = appLogsPanel.querySelector('[data-app-log-count]');
  const refreshButton = appLogsPanel.querySelector('[data-app-log-refresh]');
  const executionLogOutput = document.querySelector('[data-execution-log-output]');
  const executionLogCount = document.querySelector('[data-execution-log-count]');
  const pager = appLogsPanel.querySelector('[data-app-log-pager]');
  // The server filters the events and sends a page of them with the values of each filter; a refresh that sends the
  // signature of the events shown gets them again only when an event changed.
  let appLogsSignature = appLogsPanel.dataset.appLogSignature || '';
  let appLogsPage = 1;
  let appLogsPages = Number(appLogsPanel.dataset.appLogPages || 1);
  let appLogsRequest = 0;
  let pageRequestInProgress = false;
  let refreshInProgress = false;
  let executionStreamConnected = false;
  const restorePagePosition = (position) => {
    window.requestAnimationFrame(() => window.scrollTo(window.scrollX, position));
  };
  // The Execution Log follows its latest lines: scrolling up stops it, and Go to the end (or scrolling back down to the
  // end) follows them again.
  const executionLogEnd = document.querySelector('[data-execution-log-end]');
  let executionLogFollowing = true;
  const followExecutionLog = () => {
    executionLogOutput.scrollTop = executionLogOutput.scrollHeight;
    executionLogFollowing = true;
    if (executionLogEnd) executionLogEnd.hidden = true;
  };
  if (executionLogOutput) {
    executionLogOutput.addEventListener('scroll', () => {
      executionLogFollowing = executionLogOutput.scrollTop + executionLogOutput.clientHeight >= executionLogOutput.scrollHeight - 4;
      if (executionLogEnd) executionLogEnd.hidden = executionLogFollowing;
    }, {passive: true});
    executionLogEnd?.addEventListener('click', followExecutionLog);
    window.requestAnimationFrame(followExecutionLog);
  }
  const renderExecutionLogs = (entries) => {
    if (!executionLogOutput) return;
    const executionLogs = Array.isArray(entries) ? entries : [];
    const nextOutput = executionLogs.length
      ? executionLogs.join('\n')
      : 'No server log entries captured yet. Restart the application once to begin capturing its execution log.';
    if (executionLogOutput.textContent === nextOutput) return;
    const pagePosition = window.scrollY;
    const scrollPosition = executionLogOutput.scrollTop;
    executionLogOutput.textContent = nextOutput;
    executionLogOutput.scrollTop = executionLogFollowing ? executionLogOutput.scrollHeight : scrollPosition;
    if (executionLogCount) executionLogCount.textContent = `${executionLogs.length} entries`;
    restorePagePosition(pagePosition);
  };
  // Every filter chooses several values (a multi-select list); none chosen shows every event.
  const appLogFilters = {user: userFilter, executor: executorFilter, date: dateFilter, type: typeFilter, action: actionFilter};
  const chosenValues = (control) => (control ? Array.from(control.selectedOptions).map((option) => option.value) : []);
  // A filter in Exclude mode shows every event except those of its ticked values.
  const excludingFilter = (control) => control?.dataset.multiselectExcluding === 'true';
  const restoreSelectValues = (control, saved) => {
    if (!control || saved === undefined || saved === null) return;
    // Filters saved before held one value ('all' for every value): it applies as a one-value selection.
    const values = new Set((Array.isArray(saved) ? saved : [saved]).map(String).filter((value) => value && value !== 'all'));
    Array.from(control.options).forEach((option) => { option.selected = values.has(option.value); });
  };
  try {
    const savedFilters = JSON.parse(window.localStorage.getItem(appLogFiltersStorageKey) || '{}');
    const excludedFilters = new Set(Array.isArray(savedFilters.excluded) ? savedFilters.excluded : []);
    Object.entries(appLogFilters).forEach(([name, control]) => {
      restoreSelectValues(control, savedFilters[name]);
      if (control && excludedFilters.has(name)) control.dataset.multiselectExcluding = 'true';
    });
  } catch (_error) {
    // The log view remains fully usable when browser storage is unavailable.
  }
  // Date offers Last Day first (the newest date of the events, whatever day it is): it stands alone, so the days are
  // unticked and disabled while it is chosen, in Include and in Exclude.
  const lastDayValue = '@last-day';
  const dateOptions = (dates) => {
    const lastDay = new Option('Last Day', lastDayValue);
    lastDay.dataset.standaloneChoice = 'true';
    return [lastDay, ...dates.map((date, index) => {
      const option = new Option(date, date);
      option.dataset.disabledReason = 'Last Day is chosen: untick it to choose days';
      if (!index) option.dataset.dividerBefore = 'true';
      return option;
    })];
  };
  const syncLastDay = () => {
    if (!dateFilter) return;
    const lastDay = Array.from(dateFilter.options).some((option) => option.value === lastDayValue && option.selected);
    let changed = false;
    Array.from(dateFilter.options).filter((option) => option.value !== lastDayValue).forEach((option) => {
      if (option.disabled !== lastDay) { option.disabled = lastDay; changed = true; }
      if (lastDay && option.selected) { option.selected = false; changed = true; }
    });
    if (changed) dateFilter.dispatchEvent(new Event('multiselect:options-updated'));
  };
  syncLastDay();
  // The checkbox menus show the restored values (a change event that does not bubble).
  Object.values(appLogFilters).filter(Boolean).forEach((control) => control.dispatchEvent(new Event('change')));
  const persistAppLogFilters = () => {
    try {
      window.localStorage.setItem(appLogFiltersStorageKey, JSON.stringify({
        ...Object.fromEntries(Object.entries(appLogFilters).map(([name, control]) => [name, chosenValues(control)])),
        excluded: Object.keys(appLogFilters).filter((name) => excludingFilter(appLogFilters[name])),
      }));
    } catch (_error) {
      // Persistence is a convenience and must not block filtering.
    }
  };
  // A list keeps its chosen values that remain, and its menu is rebuilt only when its values change. A list open
  // while the table refreshes keeps its menu as it is (open, scrolled and checked): its new values wait until it closes.
  const pendingFilterOptions = new Map();
  const filterListOpen = (control) => {
    const shell = control.nextElementSibling;
    const menu = shell?.classList.contains('multiselect-shell') ? shell.querySelector('.multiselect-menu') : null;
    return Boolean(menu && !menu.hidden);
  };
  const setFilterOptions = (control, options) => {
    if (!control) return;
    if (filterListOpen(control)) {
      pendingFilterOptions.set(control, options);
      return;
    }
    pendingFilterOptions.delete(control);
    const signature = (items) => JSON.stringify(items.map((option) => [option.value, option.textContent, {...option.dataset}]));
    if (signature(Array.from(control.options)) === signature(options)) return;
    const chosen = new Set(chosenValues(control));
    options.forEach((option) => { option.selected = chosen.has(option.value); });
    control.replaceChildren(...options);
    control.dispatchEvent(new Event('multiselect:options-updated'));
    if (control === dateFilter) syncLastDay();
  };
  const replaceSelectOptions = (control, values) => setFilterOptions(control, values.map((value) => new Option(value, value)));
  // An open list is as tall as most of the window (its search and Select All / None stay at its top): below its
  // button, or above it when the window has more room there, and always inside the window.
  appLogsPanel.querySelector('.app-logs-filters')?.addEventListener('click', (event) => {
    const trigger = event.target.closest('.multiselect-trigger');
    const menu = trigger?.parentElement?.querySelector('.multiselect-menu');
    if (!menu || menu.hidden) return;
    const rect = trigger.getBoundingClientRect();
    const below = window.innerHeight - rect.bottom - 16;
    const above = rect.top - 16;
    const upwards = below < 360 && above > below;
    menu.classList.toggle('opens-upwards', upwards);
    menu.style.maxHeight = `${Math.max(160, Math.min(window.innerHeight * 0.7, upwards ? above : below))}px`;
    const search = menu.querySelector(':scope > .multiselect-search');
    if (search) menu.style.setProperty('--app-log-list-search-height', `${search.offsetHeight + 4}px`);
    const mode = menu.querySelector(':scope > .multiselect-mode');
    if (mode) menu.style.setProperty('--app-log-list-mode-height', `${mode.offsetHeight + 4}px`);
    // As wide as its values need (each name and its tag on one line), inside the window.
    menu.classList.remove('aligns-right');
    if (menu.getBoundingClientRect().right > window.innerWidth - 8) menu.classList.add('aligns-right');
  });
  // A list closes with a click (outside it or on its button): once every handler has run, it takes its waiting values.
  document.addEventListener('click', () => window.setTimeout(() => {
    pendingFilterOptions.forEach((options, control) => { if (!filterListOpen(control)) setFilterOptions(control, options); });
  }, 0));
  // The users of the User and Executed by filters by name: System (the application's user) first, tagged application,
  // then the default users tagged, then the others, with a line between the groups; names of no account as they are.
  let userChoices = [];
  try { userChoices = JSON.parse(appLogsPanel.querySelector('[data-app-log-user-choices]')?.textContent || '[]'); } catch (_) { userChoices = []; }
  const userChoice = new Map(userChoices.map((entry, index) => [String(entry.username).toLocaleLowerCase(), {...entry, order: index}]));
  const replaceUserOptions = (control, values) => {
    if (!control) return;
    const group = (entry) => (entry.is_system ? 0 : (entry.is_default ? 1 : 2));
    const rank = (entry) => group(entry) * (userChoices.length + 1) + (entry.is_default ? entry.order : 0);
    const entries = values.map((value) => ({
      name: value, is_default: false, ...(value === 'system' ? {name: 'System', is_system: true} : {}), ...userChoice.get(value), value,
    }))
      .sort((left, right) => rank(left) - rank(right) || String(left.name).localeCompare(String(right.name)));
    setFilterOptions(control, entries.map((entry, index) => {
      const tag = entry.is_default ? 'default user' : (entry.is_system ? 'application' : '');
      const option = new Option(tag ? `${entry.name} · ${tag}` : entry.name, entry.value);
      // The same attributes as the server renders, in the same order.
      option.dataset.name = entry.name;
      if (index && group(entries[index - 1]) !== group(entry)) option.dataset.dividerBefore = 'true';
      if (entry.is_default) Object.assign(option.dataset, {defaultUser: 'true', tag});
      if (entry.is_system) Object.assign(option.dataset, {systemUser: 'true', tag, tagClass: 'user-choice-tag-system', optionClass: 'is-system-user'});
      return option;
    }));
  };
  // Each filter offers the values of the events that the other filters leave (its facet, from the server); Date offers
  // every date.
  // The places of Executed by (as the server lists them): the server, other servers, public pages and the modules.
  const placeGroups = ['server', 'remote', 'public', 'module'];
  const replacePlaceOptions = (control, choices) => setFilterOptions(control, choices.map((entry) => {
    const option = new Option(`${entry.name} · ${entry.tag}`, entry.value);
    // The same attributes as the server renders, in the same order.
    option.dataset.name = entry.name;
    if (entry.divider) option.dataset.dividerBefore = 'true';
    Object.assign(option.dataset, {tag: entry.tag, tagClass: `user-choice-tag-origin user-choice-tag-origin-${placeGroups[entry.group] || 'module'}`});
    return option;
  }));
  const applyFacets = (facets, executorChoices = []) => {
    replaceUserOptions(userFilter, facets.user || []);
    replacePlaceOptions(executorFilter, executorChoices);
    setFilterOptions(dateFilter, dateOptions(facets.date || []));
    replaceSelectOptions(typeFilter, facets.type || []);
    replaceSelectOptions(actionFilter, facets.action || []);
  };
  const syncPager = () => {
    if (!pager) return;
    pager.hidden = appLogsPages <= 1;
    pager.querySelector('[data-app-log-page-label]').textContent = `Page ${appLogsPage} of ${appLogsPages}`;
    pager.querySelectorAll('[data-app-log-page="first"], [data-app-log-page="previous"]').forEach((button) => { button.disabled = appLogsPage <= 1; });
    pager.querySelectorAll('[data-app-log-page="next"], [data-app-log-page="last"]').forEach((button) => { button.disabled = appLogsPage >= appLogsPages; });
  };
  const createAppLogRow = (log) => {
    const row = document.createElement('tr');
    row.dataset.appLogRow = '';
    row.dataset.appLogUser = String(log.username || '').toLocaleLowerCase();
    row.dataset.appLogExecutor = String(log.executed_by || '');
    row.dataset.appLogDate = String(log.date || '');
    row.dataset.appLogType = String(log.log_type || 'Info');
    row.dataset.appLogAction = String(log.action || '');
    const idCell = document.createElement('td'); idCell.textContent = String(log.id ?? ''); row.append(idCell);
    const dateCell = document.createElement('td');
    dateCell.className = 'app-log-date';
    // The date, with its time as a badge below, like the names of Triggered by and Executed by.
    const [datePart, timePart] = String(log.created_at || '').split(' ');
    const when = Object.assign(document.createElement('span'), {className: 'app-log-when', textContent: datePart || '—'});
    if (timePart) when.append(' ', Object.assign(document.createElement('span'), {className: 'user-choice-tag app-log-badge user-choice-tag-time', textContent: timePart}));
    dateCell.append(when);
    row.append(dateCell);
    // Triggered by: System in red, tagged application; a person by first and last name (the username when it has none),
    // the username as a badge below. Executed by: where it ran, with what it was below.
    const labelled = (className, name, tag, tagClass) => {
      const element = Object.assign(document.createElement('span'), {className, textContent: `${name} `});
      element.append(Object.assign(document.createElement('span'), {className: `user-choice-tag app-log-badge ${tagClass}`, textContent: tag}));
      return element;
    };
    const userCell = document.createElement('td');
    if (log.username === 'system') userCell.append(labelled('app-log-system-user', 'System', 'application', 'user-choice-tag-system'));
    else if (log.username) userCell.append(labelled('app-log-person', log.user_name || log.username, log.username, 'user-choice-tag-username'));
    row.append(userCell);
    const placeCell = document.createElement('td');
    const placeGroup = placeGroups[log.executor_group] || 'module';
    placeCell.append(labelled(`app-log-place app-log-place-${placeGroup}`, log.executor_name || '', log.executor_tag || '',
      `user-choice-tag-origin user-choice-tag-origin-${placeGroup}`));
    row.append(placeCell);
    const typeCell = document.createElement('td');
    const badge = document.createElement('span');
    badge.className = `log-type-badge log-type-${String(log.log_type || 'Info').toLocaleLowerCase()}`;
    badge.textContent = String(log.log_type || 'Info');
    typeCell.append(badge);
    row.append(typeCell);
    // The action wraps only at its underscores.
    const actionCell = document.createElement('td');
    String(log.action || '').split('_').forEach((part, index, parts) => {
      actionCell.append(index < parts.length - 1 ? `${part}_` : part);
      if (index < parts.length - 1) actionCell.append(document.createElement('wbr'));
    });
    row.append(actionCell);
    const detailsCell = document.createElement('td');
    // One readable sentence, with the raw details folded away for troubleshooting.
    const description = String(log.description ?? log.summary ?? '');
    const summary = document.createElement('p'); summary.className = 'app-log-summary'; summary.textContent = description; detailsCell.append(summary);
    const raw = String(log.details_text || '');
    if (raw && raw !== description) {
      const details = document.createElement('details'); details.className = 'app-log-raw';
      details.append(Object.assign(document.createElement('summary'), {textContent: 'Raw details'}), Object.assign(document.createElement('code'), {textContent: raw}));
      detailsCell.append(details);
    }
    row.append(detailsCell);
    return row;
  };
  const renderAppLogs = (payload, {resetMobilePage = false} = {}) => {
    const logs = Array.isArray(payload.logs) ? payload.logs : [];
    const pagePosition = window.scrollY;
    appLogsSignature = String(payload.signature || '');
    appLogsPage = Number(payload.page || 1);
    appLogsPages = Number(payload.pages || 1);
    body.replaceChildren(...logs.map(createAppLogRow), ...(noResults ? [noResults] : []));
    if (noResults) noResults.hidden = logs.length > 0 || !payload.total;
    if (count) count.textContent = payload.filtered ? `${payload.matching} of ${payload.total} entries` : `${payload.total} entries`;
    applyFacets(payload.facets || {}, payload.executor_choices || []);
    syncPager();
    // New filters or another page start at their first card on a compact phone; a refresh keeps the card shown.
    body.dispatchEvent(new CustomEvent('mobile-card-pagination:refresh', {bubbles: true, detail: {reset: resetMobilePage}}));
    restorePagePosition(pagePosition);
  };
  // Asks for a page of the events matching the filters; a refresh (refresh: true) sends the signature it knows and
  // only gets the events again when they changed. A newer request makes the answers of earlier ones obsolete.
  const loadAppLogs = async ({page = appLogsPage, refresh = false, manual = false, resetMobilePage = false} = {}) => {
    // (The silent refresh every 5 seconds waits while a page or filters asked for are on their way: it asked for the page
    // shown, and as the newest request it threw their answer away, so the pager seemed not to move.)
    if (!body || (refresh && (refreshInProgress || (!manual && (document.hidden || pageRequestInProgress))))) return;
    const request = ++appLogsRequest;
    if (!refresh) pageRequestInProgress = true;
    const query = new URLSearchParams({page: String(page)});
    Object.entries(appLogFilters).forEach(([name, control]) => {
      const values = chosenValues(control);
      values.forEach((value) => query.append(name, value));
      if (values.length && excludingFilter(control)) query.append('exclude', name);
    });
    if (refresh && !manual && appLogsSignature) query.set('known', appLogsSignature);
    if (refresh) refreshInProgress = true;
    // Background polling must be visually silent: only a manual refresh disables its button.
    if (manual && refreshButton) refreshButton.disabled = true;
    try {
      const response = await fetch(`/api/app-logs?${query}`, {headers: {'Accept': 'application/json'}, cache: 'no-store'});
      if (!response.ok) throw new Error('Unable to refresh App Logs.');
      const payload = await response.json();
      if (!executionStreamConnected) renderExecutionLogs(payload.execution_logs);
      if (request !== appLogsRequest || payload.unchanged) return;
      renderAppLogs(payload, {resetMobilePage});
    } catch (_error) {
      // Keep the last events shown if a request fails.
    } finally {
      if (refresh) refreshInProgress = false;
      if (!refresh && request === appLogsRequest) pageRequestInProgress = false;
      if (manual && refreshButton) refreshButton.disabled = false;
    }
  };
  dateFilter?.addEventListener('change', syncLastDay);
  [userFilter, executorFilter, dateFilter, typeFilter, actionFilter].filter(Boolean).forEach((filter) => filter.addEventListener('change', () => {
    persistAppLogFilters();
    loadAppLogs({page: 1, resetMobilePage: true});
  }));
  clearFilters?.addEventListener('click', () => {
    Object.values(appLogFilters).filter(Boolean).forEach((control) => {
      Array.from(control.options).forEach((option) => { option.selected = false; });
      delete control.dataset.multiselectExcluding;
      control.dispatchEvent(new Event('multiselect:options-updated'));
    });
    syncLastDay();
    try { window.localStorage.removeItem(appLogFiltersStorageKey); } catch (_error) { /* Ignore unavailable browser storage. */ }
    loadAppLogs({page: 1, resetMobilePage: true});
  });
  pager?.addEventListener('click', (event) => {
    const button = event.target.closest('[data-app-log-page]');
    if (!button || button.disabled) return;
    const target = {first: 1, previous: appLogsPage - 1, next: appLogsPage + 1, last: appLogsPages}[button.dataset.appLogPage];
    loadAppLogs({page: target, resetMobilePage: true});
  });
  refreshButton?.addEventListener('click', () => loadAppLogs({refresh: true, manual: true}));
  if (executionLogOutput && 'EventSource' in window) {
    const executionLogStream = new EventSource('/api/app-logs/execution-stream');
    executionLogStream.addEventListener('open', () => { executionStreamConnected = true; });
    executionLogStream.addEventListener('message', (event) => {
      try {
        renderExecutionLogs(JSON.parse(event.data).execution_logs);
      } catch (_error) {
        // The existing snapshot remains available until the next valid event.
      }
    });
    // The server says when the App Events changed: the list is asked for only then (ticket #244).
    executionLogStream.addEventListener('app-events', () => loadAppLogs({refresh: true}));
    executionLogStream.addEventListener('error', () => { executionStreamConnected = false; });
    window.addEventListener('pagehide', () => executionLogStream.close(), {once: true});
  }
  // Without the stream (a browser or network that cannot keep it open), the page asks every 5 s as before.
  window.setInterval(() => { if (!executionStreamConnected) loadAppLogs({refresh: true}); }, 5000);
  // The page shows the first page of every event: the filters saved in the browser ask for theirs.
  if (Object.values(appLogFilters).some((control) => chosenValues(control).length)) loadAppLogs({page: 1, resetMobilePage: true});
  else {
    syncPager();
    body?.dispatchEvent(new CustomEvent('mobile-card-pagination:refresh', {bubbles: true, detail: {reset: true}}));
  }
}

function bindChartAggregationSelect(select) {
  select.addEventListener('change', () => {
    const metric = String(select.dataset.metric || '').trim();
    if (!metric) return;
    const selectedAggregation = String(select.value || 'all').trim();
    const globalAggregation = String(select.dataset.globalAggregation || 'all').trim();
    const overrides = parseAggregationOverrides(select.dataset.currentOverrides || '');
    if (!selectedAggregation || selectedAggregation === 'all' || selectedAggregation === globalAggregation) {
      overrides.delete(metric);
    } else {
      overrides.set(metric, selectedAggregation);
    }

    const params = new URLSearchParams(window.location.search);
    const serialized = formatAggregationOverrides(overrides);
    if (serialized) {
      params.set('aggregation_overrides', serialized);
    } else {
      params.delete('aggregation_overrides');
    }
    params.set('load', '1');
    persistActiveDatasetState(params);
    showLoadingOverlay(`Updating ${metric} comparison`);
    window.location.search = params.toString();
  });
}
document.querySelectorAll('[data-chart-aggregation-select]').forEach(bindChartAggregationSelect);

document.querySelectorAll('[data-summary-control]').forEach((node) => {
  ['click', 'mousedown', 'mouseup', 'keydown'].forEach((eventName) => {
    node.addEventListener(eventName, (event) => {
      event.stopPropagation();
    });
  });
});

document.querySelectorAll('[data-global-aggregation-select]').forEach((select) => {
  select.addEventListener('change', () => {
    const form = select.form || document.getElementById('datasets-analysis-filters-form');
    if (!form) return;
    syncDatasetsAnalysisHiddenControl('aggregation', select.value || 'all');
    const params = buildDatasetsAnalysisParamsFromForm(form);
    params.set('aggregation', String(select.value || 'all'));
    params.set('load', '1');
    params.delete('aggregation_overrides');
    showLoadingOverlay('Updating all chart aggregations');
    window.location.search = params.toString();
  });
});

document.querySelectorAll('[data-global-cdf-grouping-select]').forEach((select) => {
  select.addEventListener('change', () => {
    const form = select.form || document.getElementById('datasets-analysis-filters-form');
    if (!form) return;
    syncDatasetsAnalysisHiddenControl('cdf_grouping', select.value || 'all');
    const params = buildDatasetsAnalysisParamsFromForm(form);
    params.set('cdf_grouping', String(select.value || 'all'));
    params.set('load', '1');
    params.delete('cdf_overrides');
    showLoadingOverlay('Updating all CDF comparisons');
    window.location.search = params.toString();
  });
});

function bindChartCdfGroupingSelect(select) {
  select.addEventListener('change', () => {
    const metric = String(select.dataset.metric || '').trim();
    if (!metric) return;
    const selectedGrouping = String(select.value || 'all').trim();
    const globalGrouping = String(select.dataset.globalCdfGrouping || 'all').trim();
    const overrides = parseAggregationOverrides(select.dataset.currentOverrides || '');
    if (!selectedGrouping || selectedGrouping === 'all' || selectedGrouping === globalGrouping) {
      overrides.delete(metric);
    } else {
      overrides.set(metric, selectedGrouping);
    }
    const params = new URLSearchParams(window.location.search);
    const serialized = formatAggregationOverrides(overrides);
    if (serialized) {
      params.set('cdf_overrides', serialized);
    } else {
      params.delete('cdf_overrides');
    }
    params.set('load', '1');
    persistActiveDatasetState(params);
    showLoadingOverlay(`Updating ${metric} CDF comparison`);
    window.location.search = params.toString();
  });
}
document.querySelectorAll('[data-chart-cdf-grouping-select]').forEach(bindChartCdfGroupingSelect);

// CDR Analysis shows its first metrics at once; the pending metrics and the Processed Metrics
// table arrive in small batches and are drawn as soon as each batch is ready.
(function loadPendingDatasetsAnalysisParts() {
  const pendingPanels = Array.from(document.querySelectorAll('[data-pending-panel]'));
  const pendingTable = document.querySelector('[data-pending-table]');
  if (!pendingPanels.length && !pendingTable) return;
  const batchSize = 3;
  const metrics = pendingPanels.map((panel) => panel.dataset.pendingPanel);
  const selectorFor = (attribute, metric) => `[${attribute}="${CSS.escape(metric)}"]`;
  const fetchParts = async (extra) => {
    const params = new URLSearchParams(window.location.search);
    extra.forEach(([key, value]) => params.append(key, value));
    const response = await fetch(`/datasets-analysis/metrics?${params.toString()}`, {credentials: 'same-origin'});
    if (!response.ok) throw new Error(`The metrics request returned ${response.status}.`);
    const holder = document.createElement('template');
    holder.innerHTML = await response.text();
    return holder.content;
  };
  const activate = (node) => {
    node.querySelectorAll('[data-chart]').forEach((container) => { drawChart(container); setupChartInteractions(container); });
    setupCdfRangeControls(node);
    node.querySelectorAll('[data-chart-aggregation-select]').forEach(bindChartAggregationSelect);
    node.querySelectorAll('[data-chart-cdf-grouping-select]').forEach(bindChartCdfGroupingSelect);
  };
  const replaceWith = (target, template) => {
    if (!target || !template) return null;
    const fragment = template.content.cloneNode(true);
    const element = fragment.firstElementChild;
    target.replaceWith(fragment);
    return element;
  };
  const markFailed = (metric, message) => {
    [document.querySelector(selectorFor('data-pending-panel', metric)), document.querySelector(selectorFor('data-pending-kpi', metric))].forEach((node) => {
      if (!node) return;
      node.classList.add('metric-failed');
      node.querySelectorAll('.metric-pending-note, .metric-pending-pill').forEach((note) => { note.textContent = message; });
    });
  };
  (async () => {
    for (let index = 0; index < metrics.length; index += batchSize) {
      const batch = metrics.slice(index, index + batchSize);
      try {
        const content = await fetchParts(batch.map((metric) => ['part', metric]));
        batch.forEach((metric) => {
          replaceWith(document.querySelector(selectorFor('data-pending-kpi', metric)), content.querySelector(selectorFor('data-loaded-kpi', metric)));
          const panel = replaceWith(document.querySelector(selectorFor('data-pending-panel', metric)), content.querySelector(selectorFor('data-loaded-panel', metric)));
          if (panel) activate(panel);
          const failed = content.querySelector(selectorFor('data-failed-metric', metric));
          if (failed) markFailed(metric, failed.content.textContent.trim());
        });
      } catch (error) {
        batch.forEach((metric) => markFailed(metric, 'Not loaded. Reload the page to try again.'));
      }
    }
    if (pendingTable) {
      try {
        const content = await fetchParts([['table', '1']]);
        replaceWith(pendingTable, content.querySelector('[data-loaded-table]'));
      } catch (error) {
        pendingTable.querySelector('.empty-state-inline').textContent = 'The processed metrics were not loaded. Reload the page to try again.';
      }
    }
  })();
})();

const queueNode = document.querySelector('[data-queue-status-url]');
if (queueNode) {
  const url = queueNode.dataset.queueStatusUrl || '';
  const delay = Number(queueNode.dataset.queuePollMs || '0');
  let refreshWorkspaceAfterCompletion = false;
  const selectedDatasetField = document.querySelector('input[name="dataset_id"], select[name="dataset_id"]');
  const waitingPanel = document.querySelector('.queue-waiting-copy');
  // Each dataset card (Final CDRs, Daily CDRs, mappings…) is sorted on its own.
  const sortableQueueTables = Array.from(queueNode.querySelectorAll('[data-queue-sortable-table]'));
  // The CDR tables open sorted by Campaign, then NR Mode and CDR Type; the other cards by ID.
  const queueSortStates = new Map(sortableQueueTables.map((table) => [table, table.closest('.dataset-card-cdr')
    ? {key: 'campaign', direction: 'desc'} : {key: 'id', direction: 'desc'}]));
  const queueSortValue = (row, key) => row.querySelector(`[data-queue-sort-cell="${key}"]`)?.dataset.queueSortValue || '';
  const formatQueueCount = (value) => Math.max(0, Number(value) || 0).toLocaleString('en-US', {maximumFractionDigits: 0});
  // The CDR tables are grouped by their Campaign (2026-Q2, its NSA and SA CDRs together; 2025-Q2-Flex, with
  // the name after its quarter, is a campaign of its own), the newest quarter first and the CDRs without a
  // campaign last; each group keeps the order of the sorted column.
  const campaignQuarter = (row) => {
    const match = (row.querySelector('[data-dataset-campaign-input]')?.value || '').trim().match(/^(\d{4})-Q([1-4])(-.+)?$/i);
    return match ? `${match[1]}-Q${match[2]}${match[3] || ''}` : '';
  };
  // The size of the source files of some dataset rows: MB without decimals, or GB from 1 GB.
  const formatDatasetsSize = (rows) => {
    const megabytes = rows.reduce((total, row) => total + (Number(row.querySelector('[data-queue-sort-cell="size"]')?.dataset.queueSortValue) || 0), 0) / (1024 * 1024);
    return megabytes >= 1024
      ? `${(megabytes / 1024).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2})} GB`
      : `${Math.round(megabytes).toLocaleString('en-US')} MB`;
  };
  // The badges beside the icon of a CDR card count the campaigns of its CDRs and its CDRs, and add up their size.
  const syncCampaignCount = (body) => {
    const card = body.closest('[data-dataset-card]');
    const rows = [...body.querySelectorAll('tr[data-dataset-id]')];
    const campaigns = card?.querySelector('[data-campaign-count]');
    if (campaigns) {
      const count = new Set(rows.map(campaignQuarter).filter(Boolean)).size;
      campaigns.textContent = `${count} campaign${count === 1 ? '' : 's'}`;
    }
    const cdrs = card?.querySelector('[data-cdr-count]');
    if (cdrs) cdrs.textContent = `${rows.length} CDR${rows.length === 1 ? '' : 's'}`;
    const size = card?.querySelector('[data-cdr-size]');
    if (size) size.textContent = formatDatasetsSize(rows);
    // The badges of the Datasets panel count the campaigns and CDRs of the three CDR cards together.
    const allRows = [...queueNode.querySelectorAll('.dataset-card-cdr tr[data-dataset-id]')];
    const panelCampaigns = queueNode.querySelector('[data-datasets-campaign-count]');
    if (panelCampaigns) {
      const count = new Set(allRows.map(campaignQuarter).filter(Boolean)).size;
      panelCampaigns.textContent = `${count} campaign${count === 1 ? '' : 's'}`;
    }
    const panelCdrs = queueNode.querySelector('[data-datasets-cdr-count]');
    if (panelCdrs) panelCdrs.textContent = `${allRows.length} CDR${allRows.length === 1 ? '' : 's'}`;
  };
  // The group headers of a CDR table: campaigns (level 1) and, in the Weekly and Daily tables, the weeks or days of
  // each campaign (level 2). A header covers the rows up to the next header of its level or above.
  const groupLevel = (row) => Number(row?.dataset?.groupLevel || 0);
  const groupRowsOf = (header) => {
    const rows = [];
    const level = groupLevel(header);
    for (let row = header.nextElementSibling; row && !(groupLevel(row) && groupLevel(row) <= level); row = row.nextElementSibling) {
      if (row.hasAttribute('data-dataset-id')) rows.push(row);
    }
    return rows;
  };
  const syncCampaignGroupVisibility = (body) => {
    syncCampaignCount(body);
    body.querySelectorAll('[data-group-level]').forEach((header) => {
      const visibleRows = groupRowsOf(header).filter((row) => !row.hidden);
      const visible = visibleRows.length;
      const sizeBytes = visibleRows.reduce((total, row) => total + (Number(row.querySelector('[data-queue-sort-cell="size"]')?.dataset.queueSortValue) || 0), 0);
      header.hidden = visible === 0;
      const count = header.querySelector('[data-campaign-group-count]');
      if (count) count.textContent = `${visible} CDR${visible === 1 ? '' : 's'}`;
      // The size of the source files of the group's CDRs, as the Size column.
      const size = header.querySelector('[data-campaign-group-size]');
      if (size) size.textContent = `${(sizeBytes / (1024 * 1024)).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2})} MB`;
    });
  };
  // The Weekly CDRs are grouped within their campaign by the ISO week (2026-W37) and the Daily CDRs by the day
  // (2026-09-09) of their last call; a CDR still without calls read goes under No week or No day, last.
  const DAY_PATTERN = /^\d{4}-\d{2}-\d{2}$/;
  const SHORT_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const utcDay = (text) => new Date(`${text}T00:00:00Z`);
  const shortDay = (day) => `${String(day.getUTCDate()).padStart(2, '0')} ${SHORT_MONTHS[day.getUTCMonth()]}`;
  const isoWeek = (day) => {
    const thursday = new Date(day);
    thursday.setUTCDate(day.getUTCDate() + 3 - ((day.getUTCDay() + 6) % 7));
    const firstThursday = new Date(Date.UTC(thursday.getUTCFullYear(), 0, 4));
    const week = 1 + Math.round(((thursday - firstThursday) / 86400000 - 3 + ((firstThursday.getUTCDay() + 6) % 7)) / 7);
    return `${thursday.getUTCFullYear()}-W${String(week).padStart(2, '0')}`;
  };
  const periodKindOf = (body) => {
    const card = body.closest('[data-dataset-card]')?.dataset.datasetCard || '';
    return /weekly/.test(card) ? 'week' : /daily/.test(card) ? 'day' : '';
  };
  const periodOf = (row, kind) => {
    const last = row.dataset.cdrLastDate || '';
    if (!DAY_PATTERN.test(last)) return {key: '', label: kind === 'week' ? 'No week' : 'No day', detail: ''};
    const day = utcDay(last);
    if (kind === 'day') return {key: last, label: last, detail: WEEKDAYS[day.getUTCDay()]};
    const monday = new Date(day);
    monday.setUTCDate(day.getUTCDate() - ((day.getUTCDay() + 6) % 7));
    const sunday = new Date(monday);
    sunday.setUTCDate(monday.getUTCDate() + 6);
    return {key: isoWeek(day), label: isoWeek(day), detail: `${shortDay(monday)} – ${shortDay(sunday)}`};
  };
  // The campaigns of the Final CDRs (and their Flex CDRs), which have no weeks or days, show the days of their calls:
  // from the first call of their CDRs to the last one (the year too when the range spans two years).
  const campaignDateRange = (rows) => {
    const firsts = rows.map((row) => row.dataset.cdrFirstDate || row.dataset.cdrLastDate || '').filter((day) => DAY_PATTERN.test(day));
    const lasts = rows.map((row) => row.dataset.cdrLastDate || '').filter((day) => DAY_PATTERN.test(day));
    if (!firsts.length || !lasts.length) return '';
    const first = utcDay(firsts.sort()[0]);
    const last = utcDay(lasts.sort().at(-1));
    const withYear = first.getUTCFullYear() !== last.getUTCFullYear();
    const format = (day) => (withYear ? `${shortDay(day)} ${day.getUTCFullYear()}` : shortDay(day));
    return `${format(first)} – ${format(last)}`;
  };
  // Each group folds: the latest campaign of each table (Final, Weekly, Daily and their Flex CDRs) opens unfolded,
  // the older ones and the CDRs without a campaign folded, and within it only its latest week or day unfolded; a group
  // the user folds or unfolds stays so in this tab (sessionStorage, per table), also after a sort, a filter or a reload.
  const campaignFoldStorageKey = (body) => `queue-campaign-folds:${body.closest('[data-dataset-card]')?.dataset.datasetCard || ''}`;
  const readCampaignFolds = (body) => {
    try {
      return new Map(Object.entries(JSON.parse(window.sessionStorage.getItem(campaignFoldStorageKey(body)) || '{}')));
    } catch (error) {
      return new Map();
    }
  };
  const writeCampaignFolds = (body, folds) => {
    try {
      window.sessionStorage.setItem(campaignFoldStorageKey(body), JSON.stringify(Object.fromEntries(folds)));
    } catch (error) {
      // Without storage the folds last until the page is reloaded.
    }
  };
  const campaignFoldStates = new WeakMap();
  const campaignFolds = (body) => {
    if (!campaignFoldStates.has(body)) campaignFoldStates.set(body, readCampaignFolds(body));
    return campaignFoldStates.get(body);
  };
  // A row is folded when its campaign or its week or day is; a week or day header when its campaign is.
  const applyGroupFolds = (body) => {
    let campaignCollapsed = false;
    let periodCollapsed = false;
    [...body.rows].forEach((row) => {
      const level = groupLevel(row);
      if (level) {
        const collapsed = row.classList.contains('is-collapsed');
        row.querySelector('[data-campaign-group-toggle]')?.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
        if (level === 1) {
          campaignCollapsed = collapsed;
          periodCollapsed = false;
        } else {
          row.toggleAttribute('data-campaign-collapsed', campaignCollapsed);
          periodCollapsed = collapsed;
        }
      } else if (row.hasAttribute('data-dataset-id')) {
        row.toggleAttribute('data-campaign-collapsed', campaignCollapsed || periodCollapsed);
      }
    });
  };
  const sortGroupKeys = (keys) => keys.sort((left, right) => (!left ? 1 : !right ? -1 : right.localeCompare(left)));
  const buildGroupHeader = (body, {level, foldKey, label, empty, detail, title, columns, folds, collapsed}) => {
    const header = document.createElement('tr');
    header.className = level === 1 ? 'queue-campaign-group-row' : 'queue-campaign-group-row queue-period-group-row';
    header.dataset.groupLevel = String(level);
    header.setAttribute(level === 1 ? 'data-campaign-group-row' : 'data-period-group-row', foldKey);
    header.setAttribute('data-mobile-card-section-header', '');
    const cell = document.createElement('td');
    cell.colSpan = columns;
    const labelNode = document.createElement('span');
    labelNode.className = `queue-campaign-group-label${empty ? ' is-empty' : ''}`;
    labelNode.textContent = label;
    const parts = [labelNode];
    if (detail) {
      const detailNode = document.createElement('span');
      detailNode.className = 'queue-period-group-detail';
      detailNode.textContent = detail;
      parts.push(detailNode);
    }
    const count = document.createElement('span');
    count.className = 'queue-campaign-group-count';
    count.dataset.campaignGroupCount = '';
    const size = document.createElement('span');
    size.className = 'queue-campaign-group-size';
    size.dataset.campaignGroupSize = '';
    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'queue-campaign-group-toggle';
    toggle.dataset.campaignGroupToggle = '';
    toggle.title = title;
    const chevron = document.createElement('span');
    chevron.className = 'queue-campaign-group-chevron';
    chevron.setAttribute('aria-hidden', 'true');
    toggle.append(chevron, ...parts, count, size);
    cell.append(toggle);
    header.append(cell);
    header.classList.toggle('is-collapsed', folds.has(foldKey) ? Boolean(folds.get(foldKey)) : collapsed);
    header.addEventListener('click', (event) => {
      if (event.target.closest('a, input, select, textarea')) return;
      const nowCollapsed = !header.classList.contains('is-collapsed');
      header.classList.toggle('is-collapsed', nowCollapsed);
      folds.set(foldKey, nowCollapsed);
      writeCampaignFolds(body, folds);
      applyGroupFolds(body);
    });
    return header;
  };
  const groupQueueRowsByCampaign = (body, rows) => {
    body.querySelectorAll('[data-group-level]').forEach((header) => header.remove());
    const folds = campaignFolds(body);
    const periodKind = periodKindOf(body);
    const groups = new Map();
    rows.forEach((row) => {
      const key = campaignQuarter(row);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(row);
    });
    const columns = body.closest('table')?.tHead?.rows[0]?.cells.length || 1;
    const keys = sortGroupKeys([...groups.keys()]);
    const latest = keys.find(Boolean) ?? keys[0];
    keys.forEach((key) => {
      body.append(buildGroupHeader(body, {
        level: 1, foldKey: key, label: key || 'No campaign', empty: !key, columns, folds, collapsed: key !== latest,
        detail: periodKind ? '' : campaignDateRange(groups.get(key)),
        title: 'Fold or unfold the CDRs of this campaign',
      }));
      if (!periodKind) {
        body.append(...groups.get(key));
        return;
      }
      const periods = new Map();
      groups.get(key).forEach((row) => {
        const period = periodOf(row, periodKind);
        if (!periods.has(period.key)) periods.set(period.key, {period, rows: []});
        periods.get(period.key).rows.push(row);
      });
      const periodKeys = sortGroupKeys([...periods.keys()]);
      const latestPeriod = periodKeys.find(Boolean) ?? periodKeys[0];
      periodKeys.forEach((periodKey) => {
        const {period, rows: periodRows} = periods.get(periodKey);
        body.append(buildGroupHeader(body, {
          level: 2, foldKey: `${key}|${periodKey}`, label: period.label, empty: !periodKey, detail: period.detail,
          columns, folds, collapsed: periodKey !== latestPeriod,
          title: `Fold or unfold the CDRs of this ${periodKind}`,
        }), ...periodRows);
      });
    });
    applyGroupFolds(body);
    syncCampaignGroupVisibility(body);
    body.dispatchEvent(new CustomEvent('queue-groups-rebuilt', {bubbles: true}));
  };
  const applyQueueSort = (sortableQueueTable = sortableQueueTables[0]) => {
    const body = sortableQueueTable?.tBodies?.[0];
    if (!body) return;
    const queueSortState = queueSortStates.get(sortableQueueTable);
    const queueSortButtons = Array.from(sortableQueueTable.querySelectorAll('[data-queue-sort-key]'));
    const button = queueSortButtons.find((candidate) => candidate.dataset.queueSortKey === queueSortState.key);
    const type = button?.dataset.queueSortType || 'text';
    const direction = queueSortState.direction === 'desc' ? -1 : 1;
    const rows = Array.from(body.querySelectorAll('tr[data-dataset-id]'));
    rows.sort((left, right) => {
      const leftValue = left.querySelector(`[data-queue-sort-cell="${queueSortState.key}"]`)?.dataset.queueSortValue || '';
      const rightValue = right.querySelector(`[data-queue-sort-cell="${queueSortState.key}"]`)?.dataset.queueSortValue || '';
      let compared;
      if (type === 'number') {
        compared = (Number(leftValue) || 0) - (Number(rightValue) || 0);
      } else {
        compared = leftValue.localeCompare(rightValue, undefined, {numeric: true, sensitivity: 'base'});
      }
      // CDRs of one campaign follow their NR Mode and then their CDR Type, whatever the direction.
      if (compared === 0 && queueSortState.key === 'campaign') {
        const tie = ['nr-mode', 'kind'].reduce((result, key) => result
          || queueSortValue(left, key).localeCompare(queueSortValue(right, key), undefined, {sensitivity: 'base'}), 0);
        if (tie) return tie;
      }
      if (compared === 0) compared = Number(left.dataset.datasetId || 0) - Number(right.dataset.datasetId || 0);
      return compared * direction;
    });
    const combinedBoundary = body.querySelector('[data-combined-dataset-structure-row], [data-combined-dataset-row]');
    rows.forEach((row) => body.insertBefore(row, combinedBoundary));
    if (sortableQueueTable.closest('.dataset-card-cdr')) groupQueueRowsByCampaign(body, rows);
    queueSortButtons.forEach((candidate) => {
      const active = candidate.dataset.queueSortKey === queueSortState.key;
      const heading = candidate.closest('th');
      // A heading with two fields (Rows and Columns, Uploaded and Updated) is sorted when either one is.
      const headingActive = Boolean(heading && [...heading.querySelectorAll('[data-queue-sort-key]')]
        .some((button) => button.dataset.queueSortKey === queueSortState.key));
      if (heading) heading.setAttribute('aria-sort', headingActive ? (queueSortState.direction === 'desc' ? 'descending' : 'ascending') : 'none');
      const indicator = candidate.querySelector('[data-queue-sort-indicator]');
      if (indicator) indicator.textContent = active ? (queueSortState.direction === 'desc' ? '↓' : '↑') : '↕';
    });
    sortableQueueTable.dispatchEvent(new CustomEvent('mobile-card-pagination:refresh', {bubbles: true}));
  };
  sortableQueueTables.forEach((table) => {
    const state = queueSortStates.get(table);
    table.querySelectorAll('[data-queue-sort-key]').forEach((button) => button.addEventListener('click', () => {
      const key = button.dataset.queueSortKey || 'id';
      state.direction = state.key === key && state.direction === 'asc' ? 'desc' : 'asc';
      state.key = key;
      applyQueueSort(table);
    }));
    applyQueueSort(table);
  });
  // The Dataset Type filters: one per tab of Workspace (several types each; none: every type), or one for the page.
  const queueTypeFilters = Array.from(document.querySelectorAll('[data-queue-type-filter]'));
  const typeFilterOf = (node) => node.closest('[data-workspace-tab-panel]')?.querySelector('[data-queue-type-filter]') || queueTypeFilters[0];
  const chosenTypes = (node) => Array.from(typeFilterOf(node)?.selectedOptions || []).map((option) => option.value).filter(Boolean);
  // A type of a CDR stage (data@cdr-weekly) keeps the CDRs of that type in the card of that stage, without its Flex card
  // (data@cdr-weekly-flex), and the combined table of that type; "Other Datasets" keeps the rows of the Other Datasets card, whatever their type.
  const rowMatches = (row, value) => {
    if (value === '__other__') return Boolean(row.closest('[data-dataset-card="other"]'));
    const [kind, card] = value.split('@');
    if (row.dataset.datasetKind !== kind) return false;
    return !card || row.hasAttribute('data-combined-dataset-row') || row.closest('[data-dataset-card^="cdr-"]')?.dataset.datasetCard === card;
  };
  const applyQueueTypeFilter = () => {
    const combinedRows = Array.from(document.querySelectorAll('[data-combined-dataset-row]'));
    document.querySelectorAll('[data-dataset-row]').forEach((row) => {
      const chosen = chosenTypes(row);
      row.hidden = chosen.length > 0 && !chosen.some((value) => rowMatches(row, value));
    });
    const hideCombinedStructure = !combinedRows.some((row) => !row.hidden);
    document.querySelectorAll('[data-combined-dataset-structure-row]').forEach((row) => {
      row.hidden = hideCombinedStructure;
    });
    // A type filter leaves only the cards that hold datasets of the types chosen.
    queueNode.querySelectorAll('[data-dataset-card]').forEach((card) => {
      card.hidden = (chosenTypes(card).length > 0 && !card.querySelector('[data-dataset-row]:not([hidden])'))
        || (card.hasAttribute('data-dataset-card-optional') && !card.querySelector('[data-dataset-row]'));
      // (Each table on its own: a CDR card with only Flex CDRs, in its Flex card, says it has none of its own.)
      card.querySelectorAll('[data-dataset-card-empty]').forEach((row) => { row.hidden = Boolean(row.closest('tbody')?.querySelector('[data-dataset-row]')); });
    });
    queueNode.querySelectorAll('.dataset-card-cdr .queue-table > tbody').forEach(syncCampaignGroupVisibility);
    queueNode.querySelectorAll('.queue-table').forEach((table) => table.dispatchEvent(new CustomEvent('mobile-card-pagination:refresh', {bubbles: true, detail: {reset: true}})));
  };
  queueTypeFilters.forEach((filter) => filter.addEventListener('change', applyQueueTypeFilter));
  applyQueueTypeFilter();
  // A CDR that changes Campaign or moves to another stage takes its place in the campaign groups.
  document.addEventListener('workspace-cdr-rows-changed', () => {
    sortableQueueTables.forEach((table) => applyQueueSort(table));
    applyQueueTypeFilter();
  });
  // A date and its time, the time in its own colour (see the queue_timestamp macro of workspace.html).
  const renderQueueTimestamp = (element, value) => {
    const [date, time] = String(value || '').replace('T', ' ').split(' ', 2);
    const dateNode = document.createElement('span');
    dateNode.className = 'queue-date';
    dateNode.textContent = date || '';
    const nodes = [dateNode];
    if (time) {
      const timeNode = document.createElement('span');
      timeNode.className = 'queue-time';
      timeNode.textContent = time;
      nodes.push(document.createTextNode(' '), timeNode);
    }
    element.replaceChildren(...nodes);
  };
  const formatQueueElapsed = (value) => {
    const total = Math.max(0, Math.floor(Number(value) || 0));
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const seconds = total % 60;
    if (hours) return `${hours}h ${String(minutes).padStart(2, '0')}m ${String(seconds).padStart(2, '0')}s`;
    if (minutes) return `${minutes}m ${String(seconds).padStart(2, '0')}s`;
    return `${seconds}s`;
  };

  const syncQueueNrModeCell = (cell, dataset) => {
    if (!(cell instanceof HTMLElement)) return;
    const mode = String(dataset.nr_mode || '');
    cell.dataset.queueSortValue = mode;
    let select = cell.querySelector('[data-dataset-nr-mode-select]');
    if (!mode) {
      if (select || cell.textContent.trim() !== '—') cell.textContent = '—';
      return;
    }
    if (!(select instanceof HTMLSelectElement)) {
      select = document.createElement('select');
      select.className = 'queue-nr-mode-select';
      select.dataset.datasetNrModeSelect = '';
      select.dataset.datasetId = String(dataset.id);
      select.dataset.updateUrl = `/workspace/datasets/${dataset.id}/nr-mode`;
      select.setAttribute('aria-label', `NR Mode for ${dataset.file_name || 'dataset'}`);
      ['NSA', 'SA'].forEach((value) => select.add(new Option(value, value)));
      cell.replaceChildren(select);
    }
    // Never overwrite a choice the user is editing or saving.
    if (document.activeElement !== select && !select.disabled) select.value = mode;
  };

  // A Final, Weekly or Daily CDR lives in the card of its stage (in its Flex card when its campaign is a Flex one).
  const syncQueueCdrStageCell = (row, dataset) => {
    if (dataset.flex_campaign !== undefined) row.dataset.flexCampaign = dataset.flex_campaign ? 'true' : 'false';
    const cell = row.querySelector('[data-queue-cdr-stage]');
    const select = cell?.querySelector('[data-dataset-cdr-stage-select]');
    if (!(select instanceof HTMLSelectElement) || !dataset.cdr_stage) return;
    cell.dataset.queueSortValue = cdrStageLabel(dataset.cdr_stage) || 'Final';
    if (document.activeElement !== select && !select.disabled) select.value = dataset.cdr_stage;
    moveQueueRowToStage(row, dataset.cdr_stage);
  };
  const syncQueueCombinedCell = (row, dataset) => syncCombinedInclusion(row, dataset.combined_included, dataset.combined_reason, dataset.in_combined);
  const syncQueueCampaignCell = (row, dataset) => syncCampaignInput(row.querySelector('[data-dataset-campaign-input]'), dataset.campaign);

  const updateQueueRow = (dataset) => {
    const row = document.querySelector(`[data-dataset-row][data-dataset-id="${dataset.id}"]`);
    if (!row) return;
    const kind = row.querySelector('[data-queue-kind]');
    const rows = row.querySelector('[data-queue-rows]');
    const columns = row.querySelector('[data-queue-columns]');
    const size = row.querySelector('[data-queue-size]');
    const statusPill = row.querySelector('[data-queue-status-pill]');
    const progressBar = row.querySelector('[data-queue-progress-bar]');
    const progressLabel = row.querySelector('[data-queue-progress-label]');
    const progressPercent = row.querySelector('[data-queue-progress-percent]');
    const progressStep = row.querySelector('[data-queue-progress-step]');
    const progressSeparator = row.querySelector('[data-queue-progress-separator]');
    const elapsed = row.querySelector('[data-queue-elapsed]');
    const uploaded = row.querySelector('[data-queue-uploaded]');
    const updated = row.querySelector('[data-queue-updated]');
    const actions = row.querySelector('.queue-actions');
    let errorNode = row.querySelector('[data-queue-error]');
    const previousStatus = row.dataset.queueStatus
      || (statusPill?.classList.contains('queue-status-ready') ? 'ready' : '');

    // The CDR Type of the CDR cards is a selector in the colour of its type.
    const kindSelect = kind?.querySelector('[data-dataset-cdr-type-select]');
    if (kindSelect instanceof HTMLSelectElement) {
      if (document.activeElement !== kindSelect && !kindSelect.disabled && dataset.dataset_kind) kindSelect.value = dataset.dataset_kind;
    } else if (kind) kind.textContent = dataset.input_kind_label || 'Other';
    if (kind) kind.dataset.queueSortValue = dataset.input_kind_label || 'Other';
    syncQueueCampaignCell(row, dataset);
    syncQueueNrModeCell(row.querySelector('[data-queue-nr-mode]'), dataset);
    syncQueueCdrStageCell(row, dataset);
    syncQueueCombinedCell(row, dataset);
    if (rows) { rows.textContent = formatQueueCount(dataset.row_count); rows.dataset.queueSortValue = String(dataset.row_count || 0); }
    if (columns) { columns.textContent = formatQueueCount(dataset.column_count); columns.dataset.queueSortValue = String(dataset.column_count || 0); }
    if (size) { size.textContent = dataset.size_mb_label || '0.00 MB'; size.dataset.queueSortValue = String(dataset.size_bytes || 0); }
    if (statusPill) {
      statusPill.textContent = dataset.status_label || dataset.status || 'Queued';
      // (A dataset read whose work goes on, such as TMA Logs writing its fields in the CDRs, looks in progress.)
      statusPill.className = `queue-status-pill queue-status-${dataset.status_class || dataset.status}`;
      statusPill.title = dataset.tma_writing || '';
    }
    row.dataset.queueStatus = dataset.status || '';
    const statusCell = row.querySelector('[data-queue-sort-cell="status"]');
    const progressCell = row.querySelector('[data-queue-sort-cell="progress"]');
    if (statusCell) statusCell.dataset.queueSortValue = dataset.status_label || dataset.status || 'Queued';
    if (progressCell) progressCell.dataset.queueSortValue = String(dataset.progress || 0);
    if (previousStatus && previousStatus !== 'ready' && dataset.status === 'ready') {
      refreshWorkspaceAfterCompletion = true;
      document.dispatchEvent(new CustomEvent('mapping-assignments-changed'));
    }
    if (progressBar) {
      progressBar.style.width = `${dataset.progress || 0}%`;
      progressBar.className = `progress-bar status-${dataset.status}`;
    }
    if (progressPercent) progressPercent.textContent = `${dataset.progress || 0}%`;
    else if (progressLabel) progressLabel.textContent = `${dataset.progress || 0}%`;
    if (progressStep) {
      progressStep.textContent = dataset.status === 'processing' ? String(dataset.processing_step || '') : '';
      progressStep.hidden = !progressStep.textContent;
    }
    if (elapsed) {
      elapsed.textContent = dataset.elapsed_seconds === null || dataset.elapsed_seconds === undefined
        ? '' : formatQueueElapsed(dataset.elapsed_seconds);
      elapsed.hidden = !elapsed.textContent;
      if (progressSeparator) progressSeparator.hidden = elapsed.hidden;
    }
    if (uploaded) {
      renderQueueTimestamp(uploaded, dataset.uploaded_at_local || dataset.uploaded_at);
      uploaded.dataset.queueSortValue = dataset.uploaded_at || '';
    }
    if (updated) {
      renderQueueTimestamp(updated, dataset.updated_at_local || dataset.updated_at || dataset.uploaded_at_local || dataset.uploaded_at);
      updated.dataset.queueSortValue = dataset.updated_at || dataset.uploaded_at || '';
    }
    // A profile can be in the small persistence window between status updates.
    // Keep the known row kind until the API supplies a replacement so ready CDR
    // actions do not disappear while another upload is being processed.
    const datasetKind = dataset.dataset_kind || row.dataset.datasetKind || 'generic';
    row.dataset.datasetKind = datasetKind;
    if (dataset.last_error && (dataset.status === 'failed' || dataset.status === 'stopped')) {
      // The error goes under the name of the dataset, where it has the width of the table, not in its Status.
      const fileNameNode = row.querySelector('[data-queue-file-name]');
      if (!errorNode && fileNameNode) {
        errorNode = document.createElement('p');
        errorNode.className = 'dataset-error';
        errorNode.tabIndex = 0;
        errorNode.setAttribute('data-queue-error', '');
        (row.querySelector('[data-queue-kind]') || fileNameNode).after(errorNode);
      }
      if (errorNode) {
        errorNode.textContent = dataset.last_error;
        errorNode.title = dataset.last_error;
      }
    } else if (errorNode) {
      errorNode.remove();
    }
    if (actions) {
      const openParams = new URLSearchParams();
      openParams.set('dataset_id', String(dataset.id));
      if (datasetKind && datasetKind !== 'generic') {
        openParams.set('input_kind', String(datasetKind));
      }
      const openHref = `/datasets-analysis?${openParams.toString()}`;
      const isCdr = ['data', 'voice', 'speech'].includes(datasetKind);
      // Reference datasets (inventories, polygons and other datasets) have no analysis or mappings to apply.
      const compact = Boolean(actions.closest('.queue-table-compact'));
      const polygonPreview = ['regions', 'clusters', 'vendors'].includes(datasetKind);
      const canMapMappings = Boolean(dataset.can_map_mappings);
      const canClearMappings = Boolean(dataset.can_clear_mappings);
      const fileName = String(dataset.file_name || 'dataset')
        .replace(/&/g, '&amp;').replace(/'/g, '&#39;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
      const isReady = dataset.status === 'ready';
      const canReprocess = Boolean(dataset.can_reprocess);
      const canStop = ['queued', 'processing'].includes(dataset.status);
      const actionState = JSON.stringify([
        dataset.id, dataset.status, datasetKind, canMapMappings, canClearMappings,
        canReprocess, String(dataset.file_name || ''), Boolean(dataset.source_exists),
      ]);
      if (actions.dataset.actionState === actionState) return;
      if (!actions.dataset.actionState) {
        const currentActionsMatch =
          Boolean(actions.querySelector('a.action-link-preview')) === isReady
          && Boolean(actions.querySelector('a.action-link-primary')) === (isReady && isCdr)
          && Boolean(actions.querySelector('[data-mapping-map-open]')) === canMapMappings
          && Boolean(actions.querySelector('[data-mapping-clear-open]')) === canClearMappings
          && Boolean(actions.querySelector('.action-link-stop')) === canStop
          && Boolean(actions.querySelector('.action-link-reprocess:not(:disabled)')) === canReprocess;
        if (currentActionsMatch) {
          actions.dataset.actionState = actionState;
          return;
        }
      }
      actions.dataset.actionState = actionState;
      actions.innerHTML = `
        ${isReady
          ? `<a class="ghost-link action-link-preview" href="/workspace/preview/${dataset.id}" target="_blank" rel="noopener" data-preview-open-link data-loading-label="${polygonPreview ? 'Drawing the polygons' : 'Generating dataset preview'}" title="${polygonPreview ? 'Show the polygons on a map' : 'Preview dataset'}" aria-label="${polygonPreview ? 'Show the polygons on a map' : 'Preview dataset'}">Preview</a>`
          : '<button type="button" class="ghost-link action-link-preview" disabled title="Preview is only available for ready datasets" aria-label="Preview unavailable">Preview</button>'}
        ${compact ? '' : `${isReady && isCdr
          ? `<a class="ghost-link action-link-primary" href="${openHref}" data-datasets-analysis-open-link data-dataset-id="${dataset.id}" title="Show analysis" aria-label="Show analysis"${datasetKind ? ` data-input-kind="${String(datasetKind)}"` : ''}>Show Analysis</a>`
          : '<button type="button" class="ghost-link action-link-primary" disabled title="Analysis is only available for ready CDR datasets" aria-label="Analysis unavailable">Show Analysis</button>'}
        ${canMapMappings
          ? `<button type="button" class="ghost-link action-link-map-vendors" data-mapping-map-open data-dataset-id="${dataset.id}" data-dataset-name="${fileName}" title="Map Vendor, Region & Cluster">Map</button>`
          : '<button type="button" class="ghost-link action-link-map-vendors" disabled title="Map Vendor, Region & Cluster is not available for this dataset">Map</button>'}
        ${canClearMappings
          ? `<button type="button" class="action-link-clear-vendors" data-mapping-clear-open data-dataset-id="${dataset.id}" title="Clear Vendor, Region & Cluster Mapping">Clear</button>`
          : '<button type="button" class="action-link-clear-vendors" disabled title="No Vendor, Region & Cluster Mapping is available">Clear</button>'}`}
        ${canStop
          ? `<form method="post" action="/datasets-analysis/stop/${dataset.id}" data-confirm="Stop processing for '${fileName}'?" data-confirm-title="Stop processing" data-confirm-label="Stop processing"><button type="submit" class="warning-button icon-action action-link-stop" aria-label="Stop processing" title="Stop processing">Stop Processing</button></form>`
          : `<form method="post" action="/datasets-analysis/retry/${dataset.id}" data-confirm="Reprocess dataset '${fileName}' from its source file?" data-confirm-title="Reprocess dataset" data-confirm-label="Reprocess dataset" data-loading-label="Reprocessing dataset"><button type="submit" class="warning-button icon-action action-link-reprocess" aria-label="Reprocess dataset" title="Reprocess dataset"${canReprocess ? '' : ' disabled'}>Reprocess Dataset</button></form>`}
        <form method="post" action="/datasets-analysis/delete/${dataset.id}" data-confirm="Delete dataset '${fileName}'?" data-confirm-title="Delete dataset" data-confirm-label="Delete dataset">
          <button type="submit" class="danger-button icon-action" aria-label="Delete dataset" title="Delete dataset"${canStop ? ' disabled' : ''}>Delete Dataset</button>
        </form>
      `;
      applyQueueTypeFilter();
      actions.querySelectorAll('form[data-confirm]').forEach((form) => {
        form.addEventListener('submit', async (event) => {
          event.preventDefault();
          const accepted = await showConfirmDialog(form.dataset.confirm, {
            title: form.dataset.confirmTitle || 'Confirm action',
            confirmLabel: form.dataset.confirmLabel || 'Confirm',
          });
          if (accepted) {
            if (!form.isConnected) {
              showInfoDialog('The dataset state changed. Review its current actions and try again.', {title: 'Dataset updated'});
              return;
            }
            form.submit();
          }
        });
      });
    }
  };

  const updateCombinedQueueRow = (combined) => {
    const row = document.querySelector(`[data-combined-dataset-row][data-dataset-kind="${combined.kind}"]`);
    if (!(row instanceof HTMLTableRowElement)) return;
    const rows = row.querySelector('[data-combined-dataset-rows]');
    const columns = row.querySelector('[data-combined-dataset-columns]');
    const status = row.querySelector('[data-combined-dataset-status]');
    const bar = row.querySelector('[data-combined-dataset-progress-bar]');
    const percent = row.querySelector('[data-combined-dataset-progress-percent]');
    const updated = row.querySelector('[data-combined-dataset-updated]');
    const warning = Boolean(combined.has_missing_rows || combined.is_recalculating || combined.needs_recalculation);
    const statusLabel = combined.is_recalculating ? (combined.recreation_label || 'Recalculating') : combined.has_missing_rows
      ? 'Missing Rows' : combined.needs_recalculation ? 'Recalc Needed' : 'Ready';
    const progressValue = Number.isFinite(Number(combined.recreation_progress))
      ? Math.max(0, Math.min(100, Number(combined.recreation_progress))) : 100;
    if (rows instanceof HTMLElement) rows.textContent = formatQueueCount(combined.row_count);
    if (columns instanceof HTMLElement) columns.textContent = formatQueueCount(combined.column_count);
    if (updated instanceof HTMLElement) {
      if (combined.updated_at_label && combined.updated_at_label !== '—') renderQueueTimestamp(updated, combined.updated_at_label);
      else updated.textContent = '—';
    }
    row.classList.toggle('combined-dataset-ready', !warning);
    row.classList.toggle('combined-dataset-warning', warning);
    if (status instanceof HTMLElement) {
      status.className = `queue-status-pill queue-status-${warning ? 'warning' : 'ready'}`;
      status.textContent = combined.is_recalculating && combined.recreation_status === 'queued'
        ? 'Queued' : statusLabel;
    }
    if (bar instanceof HTMLElement) {
      bar.className = `progress-bar status-${combined.is_recalculating ? 'processing' : 'ready'}`;
      bar.style.width = `${progressValue}%`;
    }
    if (percent instanceof HTMLElement) percent.textContent = `${progressValue}%`;
    syncCombinedDatasetStopButton(row, {
      active: combined.is_recalculating,
      stopUrl: combined.recreation_stop_url,
      stopTaskId: combined.recreation_stop_task_id,
      combinedName: combined.name,
    });
  };

  const pollQueue = async ({scheduleNext = true, suppressReload = false} = {}) => {
    try {
      const response = await fetch(url, {cache: 'no-store', headers: {'Accept': 'application/json'}});
      if (!response.ok) return;
      const payload = await response.json();
      const datasets = Array.isArray(payload.datasets) ? payload.datasets : [];
      datasets.forEach(updateQueueRow);
      // The actions of each tab of datasets (or of the whole page) follow the datasets they act on.
      document.querySelectorAll('.queue-bulk-actions').forEach((actions) => {
        const panel = actions.closest('[data-workspace-tab-panel]');
        const ids = panel ? new Set([...panel.querySelectorAll('[data-dataset-row][data-dataset-id]')].map((row) => String(row.dataset.datasetId))) : null;
        const own = ids ? datasets.filter((dataset) => ids.has(String(dataset.id))) : datasets;
        const toggle = (selector, disabled) => { const button = actions.querySelector(selector); if (button instanceof HTMLButtonElement) button.disabled = disabled; };
        toggle('[data-mapping-map-all-open]', !own.some((dataset) => dataset.can_map_mappings));
        toggle('[data-mapping-clear-all-open]', !own.some((dataset) => dataset.can_clear_mappings));
        toggle('[data-reprocess-all-open]', !own.some((dataset) => dataset.can_reprocess));
        toggle('.queue-stop-all', !own.some((dataset) => ['queued', 'processing'].includes(dataset.status)));
        toggle('.queue-remove-all', own.length === 0 || own.some((dataset) => dataset.status === 'processing'));
      });
      document.dispatchEvent(new CustomEvent('workspace-dataset-status-updated', {detail: {datasets}}));
      const combinedTables = Array.isArray(payload.combined_tables) ? payload.combined_tables : [];
      combinedTables.forEach(updateCombinedQueueRow);
      sortableQueueTables.forEach((table) => applyQueueSort(table));
      applyQueueTypeFilter();
      if (refreshWorkspaceAfterCompletion) {
        if (!suppressReload) {
          // A complete reload obtains the final server-rendered action set,
          // including Map/Clear Vendors, after background processing finishes.
          window.location.reload();
          return;
        }
      }
      const selectedDatasetId = selectedDatasetField ? selectedDatasetField.value : '';
      if (waitingPanel && selectedDatasetId) {
        const selected = datasets.find((dataset) => String(dataset.id) === String(selectedDatasetId));
        if (selected) {
          waitingPanel.innerHTML = `The dataset queue is updating live. Current state: <strong>${selected.status_label}</strong>.`;
          if (selected.status === 'ready') {
            window.location.reload();
          }
        }
      }
    } catch (_error) {
      // Ignore transient polling errors and keep the current UI state.
    } finally {
      if (scheduleNext && delay > 0) {
        window.setTimeout(pollQueue, delay);
      }
    }
  };

  window.addEventListener('workspace-dataset-table-refresh-requested', () => {
    void pollQueue({scheduleNext: false, suppressReload: true});
  });

  // The queue asks for its state when the processing tasks of the CDRs change, as the server sends them to every page
  // (ticket #244); while CDRs process it also asks every data-queue-poll-ms, now 30 s, for the combined tables, which
  // are not tasks.
  let datasetTasksSignature = null;
  window.addEventListener('drivetest-analyzer:background-tasks', (event) => {
    if (!url) return;
    const signature = activeWorkspaceTaskSignature(event.detail?.groups, ['dataset:', 'dataset-management:']);
    if (datasetTasksSignature !== null && signature !== datasetTasksSignature) void pollQueue({scheduleNext: false});
    datasetTasksSignature = signature;
  });

  if (url && delay > 0) {
    window.setTimeout(pollQueue, delay);
  }
}

(() => {
  if (!document.body.dataset.authenticatedUser) return;
  const root = document.getElementById('background-task-panels');
  if (!(root instanceof HTMLElement)) return;
  const activeDock = root.querySelector('[data-background-task-dock="active"]');
  const otherDock = root.querySelector('[data-background-task-dock="other"]');
  const systemDock = root.querySelector('[data-background-task-dock="system"]');
  if (!(activeDock instanceof HTMLElement) || !(otherDock instanceof HTMLElement)
      || !(systemDock instanceof HTMLElement)) return;
  let polling = false;
  let pollingStopped = false;
  let pollingInterval = null;
  let renderedSignature = '';
  let serverGroups = [];
  let previousServerTasks = new Map();
  const completedServerTasks = new Map();
  const locallyStoppedTaskIds = new Set();
  const transientTasks = new Map();
  const minimizedPanels = new Map();
  const panelScrollPositions = new Map();
  const completedTaskRetentionMs = 5000;
  let completedTaskExpiryTimer = null;
  const formatTaskDuration = (seconds) => {
    if (!Number.isFinite(seconds) || seconds < 0) return '';
    if (seconds < 60) return `${seconds < 10 ? seconds.toFixed(1) : Math.round(seconds)}s`;
    const minutes = Math.floor(seconds / 60);
    return `${minutes}m ${Math.round(seconds % 60)}s`;
  };
  const taskIsQueued = (task) => String(task?.status || '').toLowerCase() === 'queued'
    || String(task?.detail || '').toLowerCase() === 'queued';
  const taskCanStop = (task) => {
    const status = String(task?.status || '').toLowerCase();
    return (typeof task?.cancel === 'function' || Boolean(task?.stop_url && task?.stop_task_id))
      && !['complete', 'completed', 'cancelled', 'stopped', 'ready'].includes(status);
  };
  const requestTaskStop = async (task) => {
    if (typeof task?.cancel === 'function') {
      await task.cancel();
      return;
    }
    const body = new URLSearchParams({task_id: String(task.stop_task_id)});
    const response = await fetch(String(task.stop_url), {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json'}, body,
    });
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(String(payload.detail || 'The background job could not be stopped.'));
    }
    locallyStoppedTaskIds.add(String(task.id));
  };
  const formatQueuedAge = (queuedAt) => {
    const timestamp = Number(queuedAt);
    if (!Number.isFinite(timestamp) || timestamp <= 0) return '';
    return `Queued ${Math.max(0, Math.floor((Date.now() / 1000 - timestamp) / 60))}m ago`;
  };

  window.addEventListener('drivetest-analyzer:background-task', (event) => {
    const task = event.detail;
    if (!task || !task.id) return;
    if (['complete', 'completed', 'cancelled'].includes(String(task.status || '').toLowerCase())) {
      const previous = transientTasks.get(String(task.id));
      if (previous && String(task.status || '').toLowerCase() !== 'cancelled') {
        const completedAt = Date.now();
        const startedAt = Number(previous.started_at) * 1000 || completedAt;
        completedServerTasks.set(String(task.id), {
          group: {
            workspace_id: previous.workspace_id || '__client__',
            workspace_name: previous.workspace_name || 'Active workspace',
            is_active: Boolean(previous.is_active), tasks: [],
          },
          task: {...previous, status: 'completed', detail: 'Completed', progress: 100, completed_at: completedAt / 1000,
            duration_seconds: Math.max(0, (completedAt - startedAt) / 1000)},
          position: 0, expiresAt: completedAt + completedTaskRetentionMs,
        });
      }
      transientTasks.delete(String(task.id));
    } else {
      const previous = transientTasks.get(String(task.id));
      const queued = taskIsQueued(task);
      const queuedAt = task.queued_at || previous?.queued_at || Date.now() / 1000;
      const startedAt = queued ? null : (task.started_at || previous?.started_at || Date.now() / 1000);
      transientTasks.set(String(task.id), {
        ...task,
        queued_at: queuedAt,
        started_at: startedAt,
        duration_seconds: !queued && task.duration_seconds !== null && task.duration_seconds !== undefined
          && Number.isFinite(Number(task.duration_seconds))
          ? Number(task.duration_seconds)
          : (!queued && startedAt ? Math.max(0, Date.now() / 1000 - Number(startedAt)) : null),
      });
    }
    render(mergedGroups());
  });

  const mergedGroups = () => {
    const groups = serverGroups.map(group => ({...group, tasks: [...(group.tasks || [])]}));
    const completedByWorkspace = new Map();
    completedServerTasks.forEach((completed) => {
      const completedGroup = completed.group;
      let group = groups.find(candidate => String(candidate.workspace_id) === String(completedGroup.workspace_id));
      if (!group) {
        group = {...completedGroup, tasks: []};
        groups.push(group);
      }
      const workspaceId = String(completedGroup.workspace_id);
      const entries = completedByWorkspace.get(workspaceId) || [];
      entries.push({group, ...completed});
      completedByWorkspace.set(workspaceId, entries);
    });
    completedByWorkspace.forEach((entries) => {
      entries.sort((left, right) => left.position - right.position).forEach((entry, offset) => {
        entry.group.tasks.splice(Math.min(entry.position + offset, entry.group.tasks.length), 0, entry.task);
      });
    });
    transientTasks.forEach((task) => {
      const workspaceId = String(task.workspace_id || '__client__');
      let group = groups.find(candidate => String(candidate.workspace_id) === workspaceId);
      if (!group) {
        group = {
          workspace_id: workspaceId,
          workspace_name: String(task.workspace_name || 'Active workspace'),
          is_active: Boolean(task.is_active),
          tasks: [],
        };
        groups.push(group);
      }
      if (task.design_name && String(task.id).startsWith('prepare-')) {
        group.tasks = (group.tasks || []).filter(candidate => (
          !String(candidate.id || '').startsWith('design-prefetch:')
          ||
          !candidate.design_name
          || String(candidate.design_name) !== String(task.design_name)
          || String(candidate.id) === String(task.id)
        ));
      }
      if (!(group.tasks || []).some(candidate => String(candidate.id) === String(task.id))) group.tasks.push(task);
    });
    return groups;
  };

  const retainCompletedServerTasks = (groups) => {
    const now = Date.now();
    const nextTasks = new Map();
    (Array.isArray(groups) ? groups : []).forEach((group) => {
      (Array.isArray(group.tasks) ? group.tasks : []).forEach((task, position) => {
        if (!task?.id) return;
        const previous = previousServerTasks.get(String(task.id));
        const queued = taskIsQueued(task);
        const observedAt = queued ? null : (Number(task.started_at) * 1000 || previous?.observedAt || now);
        if (!queued && !Number(task.started_at)) task.started_at = observedAt / 1000;
        if (queued) {
          task.duration_seconds = null;
        } else if ((task.duration_seconds === null || task.duration_seconds === undefined)
            || !Number.isFinite(Number(task.duration_seconds))) {
          task.duration_seconds = Math.max(0, (now - observedAt) / 1000);
        }
        nextTasks.set(String(task.id), {
          group: {...group, tasks: []}, task: {...task}, position,
          observedAt,
        });
      });
    });
    previousServerTasks.forEach((previous, taskId) => {
      if (nextTasks.has(taskId)) return;
      // A task last seen paused, stopped or failed (the warm-up of the PPT Designs) did not complete: it just goes.
      if (locallyStoppedTaskIds.delete(taskId) || ['paused', 'stopped', 'failed'].includes(String(previous.task.status || '').toLowerCase())) {
        completedServerTasks.delete(taskId);
        return;
      }
      const completedAt = Number(previous.task.completed_at) * 1000 || now;
      const expiresAt = Number.isFinite(completedAt) && completedAt > 0
        ? Math.max(now, completedAt) + completedTaskRetentionMs
        : now + completedTaskRetentionMs;
      const durationSeconds = Number(previous.task.duration_seconds);
      const observedAt = Number(previous.observedAt);
      if (expiresAt <= now) return;
      completedServerTasks.set(taskId, {
        group: previous.group,
        task: {
          ...previous.task, status: 'completed', detail: 'Completed', progress: 100, completed_at: completedAt / 1000,
          duration_seconds: Number.isFinite(durationSeconds)
            ? durationSeconds
            : (Number.isFinite(observedAt) ? Math.max(0, (completedAt - observedAt) / 1000) : 0),
        },
        position: previous.position,
        expiresAt,
      });
    });
    completedServerTasks.forEach((completed, taskId) => {
      if (completed.expiresAt <= now || nextTasks.has(taskId)) completedServerTasks.delete(taskId);
    });
    previousServerTasks = nextTasks;
    if (completedTaskExpiryTimer !== null) window.clearTimeout(completedTaskExpiryTimer);
    const expiries = [...completedServerTasks.values()].map((task) => task.expiresAt);
    if (expiries.length) {
      completedTaskExpiryTimer = window.setTimeout(() => {
        completedTaskExpiryTimer = null;
        const expiredAt = Date.now();
        completedServerTasks.forEach((task, taskId) => {
          if (task.expiresAt <= expiredAt) completedServerTasks.delete(taskId);
        });
        render(mergedGroups());
      }, Math.max(0, Math.min(...expiries) - now + 10));
    } else {
      completedTaskExpiryTimer = null;
    }
  };

  const PHONE_SCREEN = '(max-width: 640px)';
  // A panel moved from its place keeps the top it was left at: when it grows (expanded with +, more tasks) or the window
  // gets shorter, it is brought back up so it never ends below the screen (moved while minimized at the bottom of a
  // phone, + opened it out of sight).
  const keepMovedPanelsInView = () => {
    root.querySelectorAll('.background-task-panel.is-detached').forEach((panel) => {
      const height = panel.getBoundingClientRect().height;
      if (!height) return;
      const top = Math.max(8, Math.min(parseFloat(panel.style.top) || 0, window.innerHeight - height - 8));
      if (`${top}px` !== panel.style.top) panel.style.top = `${top}px`;
    });
  };
  window.addEventListener('resize', keepMovedPanelsInView);

  const createTaskPanel = (group) => {
    const panel = document.createElement('section');
    const panelKind = group.dock === 'export' ? 'export' : (group.workspace_id === '__server__' ? 'system' : (group.is_active ? 'active' : 'other'));
    panel.className = `background-task-panel background-task-panel-${panelKind}`;
    panel.setAttribute('aria-label', `Background tasks for ${group.workspace_name || 'workspace'}`);

    const panelStateKey = String(group.workspace_id);
    panel.dataset.backgroundTaskPanelKey = panelStateKey;
    const minimizedKey = `drivetest-analyzer:background-task-panel:${group.workspace_id}:minimized`;
    const minimize = document.createElement('button');
    minimize.type = 'button';
    minimize.className = 'background-task-minimize-button';
    minimize.setAttribute('aria-label', 'Minimize background tasks');
    const setMinimized = (value) => {
      panel.classList.toggle('is-minimized', value);
      window.requestAnimationFrame(keepMovedPanelsInView);
      minimize.textContent = value ? '+' : '−';
      minimize.title = value ? 'Expand background tasks' : 'Minimize background tasks';
      minimize.setAttribute('aria-label', minimize.title);
      minimizedPanels.set(panelStateKey, value);
      try { localStorage.setItem(minimizedKey, String(value)); } catch (_error) { /* Ignore unavailable local storage. */ }
    };
    minimize.addEventListener('click', () => setMinimized(!panel.classList.contains('is-minimized')));
    let minimized = minimizedPanels.get(panelStateKey) === true;
    if (!minimizedPanels.has(panelStateKey)) {
      try { minimized = localStorage.getItem(minimizedKey) === 'true'; } catch (_error) { /* Ignore unavailable local storage. */ }
    }
    setMinimized(minimized);
    panel.append(minimize);

    const positionKey = `drivetest-analyzer:background-task-panel:${group.workspace_id}:position`;
    const pin = document.createElement('button');
    pin.type = 'button';
    pin.className = 'background-task-pin-button';
    pin.title = 'Panel is in its default position';
    pin.setAttribute('aria-label', pin.title);
    pin.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="2.4"/><path d="M8.5 4H4v4.5M15.5 4H20v4.5M20 15.5V20h-4.5M4 15.5V20h4.5"/></svg>';
    const restorePosition = () => {
      panel.classList.remove('is-detached');
      panel.style.left = '';
      panel.style.top = '';
      pin.disabled = true;
      pin.title = 'Panel is in its default position';
      pin.setAttribute('aria-label', pin.title);
      try { localStorage.removeItem(positionKey); } catch (_error) { /* Ignore unavailable local storage. */ }
    };
    const applyPosition = (position) => {
      if (!position || !Number.isFinite(position.left) || !Number.isFinite(position.top)) return restorePosition();
      // On a phone the panel stays in its place at the bottom: there is no room to move it, and a touch on its header
      // moved it without meaning to (the position kept for a larger screen waits for one).
      if (window.matchMedia(PHONE_SCREEN).matches) {
        panel.classList.remove('is-detached');
        panel.style.left = '';
        panel.style.top = '';
        return;
      }
      panel.classList.add('is-detached');
      const edgeGutter = 3.25 * parseFloat(window.getComputedStyle(document.documentElement).fontSize);
      const panelWidth = panel.getBoundingClientRect().width;
      const left = Math.max(edgeGutter, Math.min(position.left, window.innerWidth - panelWidth - edgeGutter));
      panel.style.left = `${left}px`;
      panel.style.top = `${position.top}px`;
      pin.disabled = false;
      pin.title = 'Return panel to its default position';
      pin.setAttribute('aria-label', pin.title);
    };
    try { applyPosition(JSON.parse(localStorage.getItem(positionKey) || 'null')); } catch (_error) { restorePosition(); }
    pin.addEventListener('click', restorePosition);
    panel.append(pin);

    let dragging = null;
    const stopDragging = () => {
      if (!dragging) return;
      panel.classList.remove('is-dragging');
      dragging = null;
    };
    panel.addEventListener('pointerdown', (event) => {
      if (
        event.button !== 0
        || window.matchMedia(PHONE_SCREEN).matches
        || !event.target.closest('.background-task-panel-header')
        || event.target.closest('button, a, input, select, textarea, label')
      ) return;
      const bounds = panel.getBoundingClientRect();
      dragging = {offsetX: event.clientX - bounds.left, offsetY: event.clientY - bounds.top};
      panel.classList.add('is-dragging');
      panel.setPointerCapture?.(event.pointerId);
    });
    panel.addEventListener('pointermove', (event) => {
      if (!dragging) return;
      const bounds = panel.getBoundingClientRect();
      const edgeGutter = 3.25 * parseFloat(window.getComputedStyle(document.documentElement).fontSize);
      const left = Math.max(edgeGutter, Math.min(event.clientX - dragging.offsetX, window.innerWidth - bounds.width - edgeGutter));
      const top = Math.max(8, Math.min(event.clientY - dragging.offsetY, window.innerHeight - bounds.height - 8));
      applyPosition({left, top});
      try { localStorage.setItem(positionKey, JSON.stringify({left, top})); } catch (_error) { /* Ignore unavailable local storage. */ }
    });
    panel.addEventListener('pointerup', stopDragging);
    panel.addEventListener('pointercancel', stopDragging);

    const panelHeader = document.createElement('header');
    panelHeader.className = 'background-task-panel-header';
    const heading = document.createElement('h3');
    heading.className = 'background-task-workspace';
    heading.textContent = group.workspace_id === '__server__'
      ? 'Server'
      : group.is_active
      ? `Active workspace · ${group.workspace_name}`
      : String(group.workspace_name || 'Workspace');
    panelHeader.append(heading);
    const tasks = (Array.isArray(group.tasks) ? group.tasks : [])
      .map((task, index) => ({task, index}))
      .sort((left, right) => {
        if (left.task.queue_phase != null && right.task.queue_phase != null) {
          const phaseDifference = Number(left.task.queue_phase) - Number(right.task.queue_phase);
          if (phaseDifference) return phaseDifference;
          const mappingRankDifference = Number(left.task.queue_mapping_rank ?? 1) - Number(right.task.queue_mapping_rank ?? 1);
          if (mappingRankDifference) return mappingRankDifference;
        }
        if (Number.isInteger(Number(left.task.dataset_id)) && Number.isInteger(Number(right.task.dataset_id))
            && left.task.dataset_id != null && right.task.dataset_id != null) {
          const leftBatch = left.task.queue_batch_priority === true;
          const rightBatch = right.task.queue_batch_priority === true;
          if (leftBatch !== rightBatch) return leftBatch ? -1 : 1;
          if (leftBatch) return Number(right.task.dataset_id) - Number(left.task.dataset_id);
        }
        const leftTime = Number(left.task.queued_at ?? left.task.started_at ?? left.task.completed_at);
        const rightTime = Number(right.task.queued_at ?? right.task.started_at ?? right.task.completed_at);
        if (Number.isFinite(leftTime) && Number.isFinite(rightTime) && leftTime !== rightTime) return leftTime - rightTime;
        if (Number.isFinite(leftTime) !== Number.isFinite(rightTime)) return Number.isFinite(leftTime) ? -1 : 1;
        return left.index - right.index;
      })
      .map(({task}) => task)
      // (What runs first, then what waits in its order: what does not fit in the card is the end of the queue.)
      .sort((left, right) => Number(taskIsQueued(left)) - Number(taskIsQueued(right)));
    const taskCount = document.createElement('span');
    taskCount.className = 'background-task-count';
    taskCount.textContent = `${tasks.length} task${tasks.length === 1 ? '' : 's'}`;
    taskCount.setAttribute('aria-label', `${tasks.length} total background task${tasks.length === 1 ? '' : 's'}`);
    panelHeader.append(taskCount);

    const stoppableTasks = tasks
      .filter(taskCanStop)
      .sort((left, right) => Number(taskIsQueued(right)) - Number(taskIsQueued(left)));
    if (stoppableTasks.length) {
      const stopAll = document.createElement('button');
      stopAll.type = 'button';
      stopAll.className = 'background-task-stop-all-button';
      stopAll.textContent = 'Stop all';
      stopAll.title = `Stop all ${stoppableTasks.length} interruptible background task${stoppableTasks.length === 1 ? '' : 's'}`;
      stopAll.setAttribute('aria-label', stopAll.title);
      stopAll.addEventListener('click', async () => {
        const accepted = await showConfirmDialog(
          `Stop all ${stoppableTasks.length} interruptible background task${stoppableTasks.length === 1 ? '' : 's'} in “${String(group.workspace_name || 'Server tasks')}”?`,
          {title: 'Interrupt all background tasks', confirmLabel: 'Stop all'},
        );
        if (!accepted) return;
        stopAll.disabled = true;
        const outcomes = [];
        // These requests can update the same Workspace database. Process them
        // one at a time so SQLite write coordination cannot leave part of the
        // batch running. Queued work goes first to prevent it from starting
        // while an earlier processing task is being interrupted.
        for (const task of stoppableTasks) {
          try {
            await requestTaskStop(task);
            outcomes.push({status: 'fulfilled', task});
          } catch (error) {
            outcomes.push({status: 'rejected', task, reason: error});
          }
        }
        await poll();
        const failures = outcomes.filter((outcome) => outcome.status === 'rejected');
        if (failures.length) {
          const stoppedCount = outcomes.length - failures.length;
          showInfoDialog(
            `${stoppedCount} task${stoppedCount === 1 ? '' : 's'} stopped; ${failures.length} could not be stopped.`,
            {title: 'Some tasks are still running', tone: 'error'},
          );
          stopAll.disabled = false;
        } else {
          showInfoDialog(
            outcomes.length === 1
              ? 'The background task has been stopped.'
              : `All ${outcomes.length} background tasks have been stopped.`,
            {title: 'Background tasks stopped', tone: 'info'},
          );
        }
      });
      panelHeader.append(stopAll);
    }
    panel.append(panelHeader);

    const list = document.createElement('div');
    list.className = 'background-task-list';
    tasks.forEach((task) => {
      const designName = String(task.design_name || '');
      const item = document.createElement('div');
      item.className = 'background-task-item';

      const taskHead = document.createElement('div');
      taskHead.className = 'background-task-head';
      const label = document.createElement('span');
      label.className = 'background-task-label';
      label.textContent = `${task.workspace_label ? `${task.workspace_label} · ` : ''}${designName
        ? `PPT Design “${designName}”: ${String(task.label || 'Background task')}`
        : String(task.label || 'Background task')}`;
      // (One line in the panel: the whole name over it.)
      label.title = label.textContent;
      taskHead.append(label);
      if (task.review_transfer_offer_id) {
        const review = document.createElement('button');
        review.type = 'button';
        review.className = 'ghost-link background-task-review-transfer-button';
        review.textContent = 'Review transfer';
        review.title = 'Review and accept or reject the incoming server transfer';
        review.addEventListener('click', () => {
          window.dispatchEvent(new CustomEvent('drivetest-analyzer:review-incoming-transfer', {
            detail: {offerId: String(task.review_transfer_offer_id)},
          }));
        });
        taskHead.append(review);
      }
      if (taskCanStop(task)) {
        const stop = document.createElement('button');
        stop.type = 'button';
        stop.className = 'background-task-stop-button';
        stop.textContent = '■';
        stop.title = 'Interrupt task';
        stop.setAttribute('aria-label', 'Interrupt task');
        stop.addEventListener('click', async () => {
          const accepted = await showConfirmDialog(
            `Stop “${String(task.label || 'this background job')}”?`,
            {title: 'Interrupt background task', confirmLabel: 'Interrupt'},
          );
          if (!accepted) return;
          stop.disabled = true;
          try {
            await requestTaskStop(task);
            await poll();
          } catch (error) {
            stop.disabled = false;
            showInfoDialog(error instanceof Error ? error.message : 'The background task could not be interrupted.', {title: 'Interrupt task', tone: 'error'});
          }
        });
        taskHead.append(stop);
      }
      item.append(taskHead);

      const detail = document.createElement('span');
      detail.className = 'background-task-detail';
      const numericProgress = Number(task.progress);
      const queued = taskIsQueued(task);
      const hasProgress = !queued && task.progress !== null && task.progress !== undefined && Number.isFinite(numericProgress);
      const duration = Number(task.duration_seconds);
      const queuedLabel = queued ? formatQueuedAge(task.queued_at) : '';
      const taskDetail = queued
        ? `${String(task.detail || 'Queued')} · ${queuedLabel || 'Queued'}`
        : String(task.detail || 'Processing');
      detail.textContent = `${taskDetail}${hasProgress ? ` · ${Math.round(Math.max(0, Math.min(100, numericProgress)))}%` : ''}${!queuedLabel && formatTaskDuration(duration) ? ` · ${formatTaskDuration(duration)}` : ''}`;
      item.append(detail);

      const progress = document.createElement('div');
      progress.className = 'background-task-progress';
      progress.setAttribute('role', 'progressbar');
      progress.setAttribute('aria-label', String(task.label || 'Background task'));
      const bar = document.createElement('div');
      bar.className = 'background-task-progress-bar';
      if (queued) {
        progress.setAttribute('aria-valuemin', '0');
        progress.setAttribute('aria-valuemax', '100');
        progress.setAttribute('aria-valuenow', '0');
        progress.setAttribute('aria-valuetext', 'Queued');
        bar.style.width = '0%';
        bar.style.minWidth = '0';
      } else if (!hasProgress) {
        progress.classList.add('is-indeterminate');
        progress.setAttribute('aria-valuetext', 'In progress');
      } else {
        const boundedProgress = Math.max(0, Math.min(100, numericProgress));
        progress.setAttribute('aria-valuemin', '0');
        progress.setAttribute('aria-valuemax', '100');
        progress.setAttribute('aria-valuenow', String(Math.round(boundedProgress)));
        bar.style.width = `${boundedProgress}%`;
      }
      progress.append(bar);
      item.append(progress);
      list.append(item);
    });
    panel.append(list);
    const more = document.createElement('p');
    more.className = 'background-task-more';
    more.hidden = true;
    panel.append(more);
    list.dataset.restoreScrollTop = String(panelScrollPositions.get(panelStateKey) || 0);
    list.addEventListener('scroll', () => {
      if (list.dataset.restoringScroll === 'true') return;
      panelScrollPositions.set(panelStateKey, list.scrollTop);
      tellMore(list);
    }, {passive: true});
    return panel;
  };

  // A card shows three rows of tasks and scrolls: under them, how many are further down.
  const tellMore = (list) => {
    const more = list.parentElement?.querySelector('.background-task-more');
    const view = list.getBoundingClientRect();
    if (!more || !view.height) return;
    const scrolls = list.scrollHeight > list.clientHeight + 4;
    const below = [...list.children].filter((item) => { const box = item.getBoundingClientRect(); return box.top + box.height / 2 > view.bottom; }).length;
    more.hidden = !scrolls;
    more.textContent = below ? `▾ ${below} more: scroll to see ${below === 1 ? 'it' : 'them'}` : '▴ Scroll up to see the first ones';
  };
  const listSizes = typeof ResizeObserver === 'function' ? new ResizeObserver((entries) => entries.forEach((entry) => tellMore(entry.target))) : null;

  // The tasks of the other workspaces share one card, each under the name of its workspace.
  const withOtherWorkspacesTogether = (groups) => {
    const isOther = (group) => !group.is_active && !group.dock && !['__server__', '__client__'].includes(String(group.workspace_id));
    const others = groups.filter(isOther);
    if (!others.length) return groups;
    return [...groups.filter((group) => !isOther(group)), {
      workspace_id: '__others__', workspace_name: 'Other workspaces', is_active: false,
      tasks: others.flatMap((group) => group.tasks.map((task) => ({...task, workspace_label: String(group.workspace_name || 'Workspace')}))),
    }];
  };

  const render = (groups) => {
    const normalized = withOtherWorkspacesTogether(Array.isArray(groups) ? groups.filter((group) => Array.isArray(group.tasks) && group.tasks.length) : []);
    const visiblePanelKeys = new Set(normalized.map(group => String(group.workspace_id)));
    minimizedPanels.forEach((_value, key) => {
      if (!visiblePanelKeys.has(key)) minimizedPanels.delete(key);
    });
    panelScrollPositions.forEach((_value, key) => { if (!visiblePanelKeys.has(key)) panelScrollPositions.delete(key); });
    const queuedAgeSignature = normalized.flatMap(group => group.tasks || []).filter(taskIsQueued).map((task) => {
      const queuedAt = Number(task.queued_at);
      return `${task.id}:${Number.isFinite(queuedAt) ? Math.max(0, Math.floor((Date.now() / 1000 - queuedAt) / 60)) : ''}`;
    });
    const signature = JSON.stringify([normalized, queuedAgeSignature]);
    if (signature === renderedSignature) return;
    renderedSignature = signature;
    const existingPanels = new Map();
    root.querySelectorAll('[data-background-task-panel-key]').forEach((panel) => {
      const panelKey = panel.dataset.backgroundTaskPanelKey;
      const list = panel.querySelector('.background-task-list');
      if (panelKey && list) panelScrollPositions.set(panelKey, list.scrollTop);
      if (panelKey) existingPanels.set(panelKey, panel);
    });
    const activeGroups = normalized.filter((group) => String(group.workspace_id) !== '__server__' && group.dock !== 'export' && (Boolean(group.is_active) || group.dock === 'right'));
    const systemGroups = normalized.filter((group) => String(group.workspace_id) === '__server__');
    const exportGroups = normalized.filter((group) => group.dock === 'export');
    const otherGroups = normalized.filter((group) => !group.is_active && group.dock !== 'right' && group.dock !== 'export' && String(group.workspace_id) !== '__server__');
    const refreshPanel = (group) => {
      const panelKey = String(group.workspace_id);
      const replacement = createTaskPanel(group);
      const panel = existingPanels.get(panelKey);
      if (!(panel instanceof HTMLElement)) return replacement;
      const list = panel.querySelector('.background-task-list');
      const replacementList = replacement.querySelector('.background-task-list');
      const header = panel.querySelector('.background-task-panel-header');
      const replacementHeader = replacement.querySelector('.background-task-panel-header');
      if (list instanceof HTMLElement && replacementList instanceof HTMLElement) {
        const preservedScrollTop = panelScrollPositions.get(panelKey) ?? list.scrollTop;
        list.dataset.restoreScrollTop = String(preservedScrollTop);
        list.dataset.restoringScroll = 'true';
        list.replaceChildren(...replacementList.childNodes);
      }
      if (header instanceof HTMLElement && replacementHeader instanceof HTMLElement) {
        header.replaceWith(replacementHeader);
      }
      const preservedClasses = ['is-minimized', 'is-detached', 'is-dragging']
        .filter((className) => panel.classList.contains(className));
      panel.className = [replacement.className, ...preservedClasses].join(' ');
      panel.setAttribute('aria-label', replacement.getAttribute('aria-label') || 'Background tasks');
      return panel;
    };
    activeDock.replaceChildren(...activeGroups.map(refreshPanel), ...exportGroups.map(refreshPanel));
    otherDock.replaceChildren(...otherGroups.map(refreshPanel));
    systemDock.replaceChildren(...systemGroups.map(refreshPanel));
    keepMovedPanelsInView();
    // The server always second, whichever the first one; alone, or in twos and threes, the cards take the whole row.
    const cards = [...activeDock.children, ...otherDock.children];
    cards.splice(1, 0, ...systemDock.children);
    cards.forEach((card, index) => { card.style.order = String(index); });
    root.dataset.cards = String(cards.length);
    root.querySelectorAll('.background-task-list').forEach((list) => { listSizes?.observe(list); tellMore(list); });
    root.querySelectorAll('[data-restore-scroll-top]').forEach((list) => {
      const restoredScrollTop = Number(list.dataset.restoreScrollTop) || 0;
      list.dataset.restoringScroll = 'true';
      list.scrollTop = restoredScrollTop;
      const panelKey = list.closest('[data-background-task-panel-key]')?.dataset.backgroundTaskPanelKey;
      delete list.dataset.restoreScrollTop;
      window.requestAnimationFrame(() => {
        list.scrollTop = restoredScrollTop;
        if (panelKey) panelScrollPositions.set(panelKey, list.scrollTop);
        delete list.dataset.restoringScroll;
      });
    });
    root.classList.toggle('has-both-sides', activeGroups.length > 0 && otherGroups.length > 0);
    root.classList.toggle('has-three-docks', activeGroups.length > 0 && otherGroups.length > 0 && systemGroups.length > 0);
    root.hidden = normalized.length === 0;
    // The status bar of the header counts them (ticket #246, status_bar.js).
    const finished = new Set(['complete', 'completed', 'cancelled', 'stopped', 'ready', 'failed', 'error']);
    const tasks = normalized.flatMap((group) => group.tasks || []);
    const queued = tasks.filter(taskIsQueued).length;
    const running = tasks.filter((task) => !taskIsQueued(task) && !finished.has(String(task.status || '').toLowerCase())).length;
    document.dispatchEvent(new CustomEvent('dta:background-tasks', {detail: {running, queued, shown: tasks.length}}));
  };

  const poll = async () => {
    if (polling || pollingStopped) return;
    polling = true;
    try {
      const response = await fetch('/api/background-tasks', {
        credentials: 'same-origin', cache: 'no-store', headers: {Accept: 'application/json'}, priority: 'low',
      });
      if (response.status === 401) {
        pollingStopped = true;
        if (pollingInterval !== null) window.clearInterval(pollingInterval);
        return;
      }
      if (!response.ok) return;
      showPayload(await response.json());
    } catch (_error) {
      // A transient polling failure must not interfere with the current page.
    } finally {
      polling = false;
    }
  };

  function showPayload(payload) {
    if (payload.authenticated === false) {
      pollingStopped = true;
      if (pollingInterval !== null) window.clearInterval(pollingInterval);
      closeStream();
      return;
    }
    serverGroups = Array.isArray(payload.groups) ? payload.groups : [];
    retainCompletedServerTasks(serverGroups);
    render(mergedGroups());
    // The panels that follow a kind of task (Auto-calculated Fields, the CDR queue) ask for their state only when its
    // tasks change, instead of every few seconds (ticket #244).
    window.dispatchEvent(new CustomEvent('drivetest-analyzer:background-tasks', {detail: {groups: serverGroups}}));
  }

  // While the page is shown, the server sends the tasks through one stream (Server-Sent Events) each time they change
  // (ticket #244). Without it (a browser or network that cannot keep it open), every 2 s while tasks run, less often
  // while nothing runs or the tab is hidden, so idle pages barely load the server.
  let stream = null;
  let streamFailures = 0;
  function closeStream() {
    if (stream) stream.close();
    stream = null;
  }
  const openStream = () => {
    if (stream || pollingStopped || document.hidden || typeof window.EventSource !== 'function' || streamFailures >= 3) return;
    stream = new window.EventSource('/api/background-tasks/stream');
    stream.onmessage = (event) => {
      streamFailures = 0;
      try { showPayload(JSON.parse(event.data)); } catch (_error) { /* A broken message waits for the next one. */ }
    };
    stream.onerror = () => {
      // (The browser opens it again by itself; refused, or failing again and again, the page asks instead.)
      streamFailures += 1;
      if (!stream || stream.readyState === window.EventSource.CLOSED || streamFailures >= 3) {
        closeStream();
        schedulePoll();
      }
    };
  };
  let pollingTimer = null;
  const nextPollDelay = () => (document.hidden ? 30000 : (serverGroups.length || transientTasks.size ? 2000 : 8000));
  function schedulePoll() {
    window.clearTimeout(pollingTimer);
    if (pollingStopped || stream) return;
    pollingTimer = window.setTimeout(() => { poll().finally(schedulePoll); }, nextPollDelay());
  }
  const pollNow = () => { poll().finally(() => { openStream(); schedulePoll(); }); };
  pollNow();
  window.addEventListener('drivetest-analyzer:refresh-background-tasks', pollNow);
  window.addEventListener('focus', pollNow);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      // (A hidden page keeps no stream open: it asks every 30 s.)
      closeStream();
      schedulePoll();
    } else {
      pollNow();
    }
  });
})();

/* Searchable timezone picker for application configuration. */
document.querySelectorAll('[data-configuration-timezone-picker]').forEach((picker) => {
  const input = picker.querySelector('[data-configuration-timezone-input]');
  const toggle = picker.querySelector('[data-configuration-timezone-toggle]');
  const menu = picker.querySelector('[data-configuration-timezone-menu]');
  const options = Array.from(menu?.querySelectorAll('[data-timezone]') || []);
  if (!input || !toggle || !menu) return;

  const setOpen = (open) => {
    menu.hidden = !open;
    input.setAttribute('aria-expanded', String(open));
    toggle.setAttribute('aria-expanded', String(open));
  };
  const filterOptions = () => {
    const term = input.value.trim().toLocaleLowerCase();
    options.forEach((option) => {
      option.hidden = Boolean(term) && !String(option.dataset.timezone || '').toLocaleLowerCase().includes(term);
    });
  };
  const selectTimezone = (timezone) => {
    input.value = timezone;
    filterOptions();
    setOpen(false);
    input.focus();
  };

  input.addEventListener('focus', () => { filterOptions(); setOpen(true); });
  input.addEventListener('input', () => { filterOptions(); setOpen(true); });
  toggle.addEventListener('click', () => {
    const opening = menu.hidden;
    filterOptions();
    setOpen(opening);
    if (opening) input.focus();
  });
  options.forEach((option) => option.addEventListener('mousedown', (event) => {
    event.preventDefault();
    selectTimezone(String(option.dataset.timezone || ''));
  }));
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') setOpen(false);
    if (event.key === 'ArrowDown' && menu.hidden) {
      event.preventDefault();
      filterOptions();
      setOpen(true);
    }
  });
  document.addEventListener('click', (event) => {
    if (!picker.contains(event.target)) setOpen(false);
  });
});

/* Reusable Excel-style value filters for compact job tables. A cell filters by its data-filter-value, or by each value
   of the JSON list in its data-filter-values (the row matches when one of them is accepted), else by its text; a cell
   with a data-filter-date (its day, YYYY-MM-DD) filters by that day, listed by year and month as in Excel. With
   rowSelector only the rows it matches (not empty or editor rows) are filtered, menuClass styles the menus, head
   holds the filters when the header is drawn apart from the table (its <thead> by default), and with persistKey the
   filters are kept in this browser under that key, by the name of their column, and come back with the page. The
   controller it returns tells whether a row matches, how many columns filter and clears every filter (clear). */
window.enableExcelColumnFilters = (table, {onChange, excludeLastColumn = true, rowSelector = '', menuClass = '', head = null, persistKey = ''} = {}) => {
  if (!table || table._excelColumnFilters) return table?._excelColumnFilters || null;
  const headers = Array.from((head || table.tHead)?.rows[0]?.cells || []);
  const labels = headers.map((header) => header.textContent.trim());
  const selectedByColumn = new Map();
  const saveFilters = () => {
    if (!persistKey) return;
    try {
      if (selectedByColumn.size) window.localStorage.setItem(persistKey, JSON.stringify(Object.fromEntries([...selectedByColumn].map(([index, accepted]) => [labels[index], [...accepted]]))));
      else window.localStorage.removeItem(persistKey);
    } catch (_error) { /* Storage is optional. */ }
  };
  let openMenu = null;
  const valueFor = (row, index) => String(row.cells[index]?.dataset.filterValue ?? row.cells[index]?.textContent ?? '').trim();
  const valuesFor = (row, index) => {
    // (A date filters by its day, whatever its time.)
    if (row.cells[index]?.dataset.filterDate) return [row.cells[index].dataset.filterDate];
    const list = row.cells[index]?.dataset.filterValues;
    if (list === undefined) return [valueFor(row, index)];
    try {
      const values = JSON.parse(list).map((value) => String(value ?? '').trim());
      return values.length ? values : [''];
    } catch (_error) { return [valueFor(row, index)]; }
  };
  const rows = () => Array.from(table.tBodies[0]?.rows || []).filter((row) => !rowSelector || row.matches(rowSelector));
  const matches = (row) => [...selectedByColumn].every(([index, accepted]) => valuesFor(row, index).some((value) => accepted.has(value)));
  const apply = () => {
    if (onChange) { onChange(); return; }
    rows().forEach((row) => { row.hidden = !matches(row); });
  };
  const closeMenu = () => {
    if (!openMenu) return;
    openMenu.trigger.setAttribute('aria-expanded', 'false');
    openMenu.menu.remove(); openMenu = null;
  };
  // The days of a date column are listed as Excel lists them: each year holds its months and each month its days; checking a
  // year or a month checks every day in it, and it shows partly checked when only some of them are.
  const syncDateGroups = (options) => options.querySelectorAll('input[data-filter-group]').forEach((group) => {
    const days = [...group.closest('.excel-column-filter-node').querySelectorAll('input:not([data-filter-group])')];
    const checked = days.filter((day) => day.checked).length;
    group.checked = checked === days.length;
    group.indeterminate = checked > 0 && checked < days.length;
  });
  const expandDateGroup = (node, open) => {
    const toggle = node.querySelector(':scope > .excel-column-filter-branch > .excel-column-filter-toggle');
    toggle.setAttribute('aria-expanded', String(open)); toggle.textContent = open ? '▾' : '▸';
    node.querySelector(':scope > .excel-column-filter-children').hidden = !open;
  };
  const dateTree = (days, selected) => {
    const branch = (text, level) => {
      const node = document.createElement('div'); node.className = 'excel-column-filter-node'; node.dataset.level = level;
      const head = document.createElement('div'); head.className = 'excel-column-filter-branch';
      const toggle = document.createElement('button'); toggle.type = 'button'; toggle.className = 'excel-column-filter-toggle'; toggle.setAttribute('aria-label', `Show ${text}`);
      const option = document.createElement('label'); const checkbox = document.createElement('input'); checkbox.type = 'checkbox'; checkbox.dataset.filterGroup = level;
      const caption = document.createElement('span'); caption.textContent = text; option.append(checkbox, caption);
      const children = document.createElement('div'); children.className = 'excel-column-filter-children';
      head.append(toggle, option); node.append(head, children); expandDateGroup(node, false);
      return {node, children};
    };
    const years = new Map();
    days.forEach((key) => {
      const [year, month] = key.split('-');
      if (!years.has(year)) years.set(year, new Map());
      if (!years.get(year).has(month)) years.get(year).set(month, []);
      years.get(year).get(month).push(key);
    });
    const tree = document.createDocumentFragment();
    for (const [year, months] of years) {
      const yearBranch = branch(year, 'year');
      for (const [month, keys] of months) {
        const name = new Date(Number(year), Number(month) - 1, 1).toLocaleDateString(undefined, {month: 'long'});
        const monthName = name.charAt(0).toLocaleUpperCase() + name.slice(1);
        const monthBranch = branch(monthName, 'month');
        keys.forEach((key) => {
          const date = new Date(Number(year), Number(month) - 1, Number(key.slice(8)));
          const option = document.createElement('label'); option.className = 'excel-column-filter-day';
          option.dataset.search = `${year} ${monthName} ${date.getDate()} ${date.toLocaleDateString(undefined, {dateStyle: 'medium'})} ${key}`.toLocaleLowerCase();
          const checkbox = document.createElement('input'); checkbox.type = 'checkbox'; checkbox.value = key; checkbox.checked = selected.has(key);
          const text = document.createElement('span'); text.textContent = String(date.getDate()); option.append(checkbox, text);
          monthBranch.children.append(option);
        });
        yearBranch.children.append(monthBranch.node);
      }
      tree.append(yearBranch.node);
    }
    // (A single year opens on its months.)
    if (years.size === 1) expandDateGroup(tree.firstElementChild, true);
    return tree;
  };
  const controller = {matches, apply, activeCount: () => selectedByColumn.size, clear: () => {
    closeMenu(); selectedByColumn.clear();
    headers.forEach((header) => header.classList.remove('has-excel-column-filter')); saveFilters();
  }};
  table._excelColumnFilters = controller;
  table.classList.add('excel-filter-table');
  head?.closest('table')?.classList.add('excel-filter-table');
  headers.forEach((header, index) => {
    if (excludeLastColumn && index === headers.length - 1) return;
    const label = header.textContent.trim();
    const trigger = document.createElement('button');
    trigger.type = 'button'; trigger.className = 'excel-column-filter-trigger';
    trigger.setAttribute('aria-label', `Filter ${label}`);
    trigger.setAttribute('aria-haspopup', 'dialog'); trigger.setAttribute('aria-expanded', 'false');
    const caption = document.createElement('span'); caption.className = 'excel-column-filter-caption'; caption.textContent = label;
    const icon = document.createElement('span'); icon.className = 'excel-column-filter-icon'; icon.textContent = '▾'; icon.setAttribute('aria-hidden', 'true');
    trigger.append(caption, icon); header.replaceChildren(trigger);
    trigger.addEventListener('click', (event) => {
      event.stopPropagation();
      if (openMenu?.trigger === trigger) { closeMenu(); return; }
      closeMenu();
      const values = [...new Set(rows().flatMap((row) => valuesFor(row, index)))].sort((left, right) => left.localeCompare(right, undefined, {numeric: true, sensitivity: 'base'}));
      const selected = new Set(selectedByColumn.get(index) || values);
      const menu = document.createElement('section'); menu.className = `excel-column-filter-menu ${menuClass}`.trim(); menu.setAttribute('role', 'dialog'); menu.setAttribute('aria-label', `Filter ${label}`);
      const search = document.createElement('input'); search.type = 'search'; search.placeholder = 'Search values'; search.autocomplete = 'off'; search.setAttribute('aria-label', `Search ${label} values`);
      const count = document.createElement('p'); count.className = 'excel-column-filter-count'; count.setAttribute('role', 'status');
      const toolbar = document.createElement('div'); toolbar.className = 'excel-column-filter-toolbar';
      const selectAll = document.createElement('button'); selectAll.type = 'button'; selectAll.textContent = 'Select all';
      const clear = document.createElement('button'); clear.type = 'button'; clear.textContent = 'Clear'; toolbar.append(selectAll, clear);
      const options = document.createElement('div'); options.className = 'excel-column-filter-options';
      const dates = new Set(rows().map((row) => row.cells[index]?.dataset.filterDate).filter(Boolean));
      // (In a date column, the values without a date follow the years, lined up with them, and the blank ones last.)
      const extras = dates.size ? document.createElement('div') : options;
      if (dates.size) { extras.className = 'excel-column-filter-extras'; options.append(dateTree([...dates].sort(), selected)); }
      const others = values.filter((value) => !dates.has(value));
      (dates.size ? [...others.filter(Boolean), ...others.filter((value) => !value)] : others).forEach((value) => {
        const option = document.createElement('label'); const checkbox = document.createElement('input'); checkbox.type = 'checkbox'; checkbox.value = value; checkbox.checked = selected.has(value);
        const text = document.createElement('span'); text.textContent = value || '(Blank)'; option.classList.toggle('is-blank', dates.size > 0 && !value); option.append(checkbox, text); extras.append(option);
      });
      if (extras !== options && extras.childElementCount) options.append(extras);
      const footer = document.createElement('div'); footer.className = 'excel-column-filter-footer';
      const cancel = document.createElement('button'); cancel.type = 'button'; cancel.textContent = 'Cancel';
      const confirm = document.createElement('button'); confirm.type = 'button'; confirm.textContent = 'Apply'; footer.append(cancel, confirm);
      menu.append(search, count, toolbar, options, footer); document.body.append(menu);
      // With a search, only the values found are taken, as in Excel. The rows they leave, under the filters of the other
      // columns, are counted while typing and checking.
      const searchedOut = (input) => Boolean(input.closest('label')?.hidden || input.closest('.excel-column-filter-node[hidden], .excel-column-filter-extras[hidden]'));
      const chosen = () => new Set([...options.querySelectorAll('input:checked:not([data-filter-group])')].filter((input) => !searchedOut(input)).map((input) => input.value));
      const candidates = rows().filter((row) => [...selectedByColumn].every(([column, accepted]) => column === index || valuesFor(row, column).some((value) => accepted.has(value))));
      const countRows = () => {
        const accepted = chosen();
        const shown = candidates.filter((row) => valuesFor(row, index).some((value) => accepted.has(value))).length;
        count.textContent = `${shown} of ${candidates.length} row${candidates.length === 1 ? '' : 's'}`;
      };
      // The menu is fixed to the viewport: place it under its column again on every scroll.
      const place = () => {
        const bounds = trigger.getBoundingClientRect(), width = Math.min(300, window.innerWidth - 20);
        if (!trigger.isConnected || bounds.bottom < 0 || bounds.top > window.innerHeight) { closeMenu(); return; }
        menu.style.width = `${width}px`; menu.style.left = `${Math.max(10, Math.min(bounds.left, window.innerWidth - width - 10))}px`;
        const below = bounds.bottom + 5, height = menu.offsetHeight;
        menu.style.top = `${below + height <= window.innerHeight - 10 ? below : Math.max(10, bounds.top - height - 5)}px`;
      };
      openMenu = {menu, trigger, place}; place(); trigger.setAttribute('aria-expanded', 'true');
      search.addEventListener('input', () => {
        const term = search.value.trim().toLocaleLowerCase();
        options.querySelectorAll(':scope > label, .excel-column-filter-extras > label').forEach((option) => { option.hidden = Boolean(term) && !option.textContent.toLocaleLowerCase().includes(term); });
        options.querySelectorAll('.excel-column-filter-extras').forEach((extras) => { extras.hidden = !extras.querySelector('label:not([hidden])'); });
        // (Days match by their date in any form; the years and months with a day found open on it.)
        options.querySelectorAll('.excel-column-filter-day').forEach((option) => { option.hidden = Boolean(term) && !option.dataset.search.includes(term); });
        options.querySelectorAll('.excel-column-filter-node').forEach((node) => {
          node.hidden = !node.querySelector('.excel-column-filter-day:not([hidden])');
          if (term && !node.hidden) expandDateGroup(node, true);
        });
        countRows();
      });
      syncDateGroups(options);
      countRows();
      options.addEventListener('click', (optionEvent) => {
        const toggle = optionEvent.target.closest('.excel-column-filter-toggle');
        if (toggle) expandDateGroup(toggle.closest('.excel-column-filter-node'), toggle.getAttribute('aria-expanded') !== 'true');
      });
      options.addEventListener('change', (optionEvent) => {
        const group = optionEvent.target.dataset.filterGroup ? optionEvent.target : null;
        if (group) group.closest('.excel-column-filter-node').querySelectorAll('input').forEach((input) => { input.checked = group.checked; });
        syncDateGroups(options);
        countRows();
      });
      selectAll.addEventListener('click', () => { options.querySelectorAll('input').forEach((input) => { input.checked = true; }); syncDateGroups(options); countRows(); });
      clear.addEventListener('click', () => { options.querySelectorAll('input').forEach((input) => { input.checked = false; }); syncDateGroups(options); countRows(); });
      cancel.addEventListener('click', closeMenu);
      confirm.addEventListener('click', () => {
        const accepted = chosen();
        if (accepted.size === values.length) selectedByColumn.delete(index); else selectedByColumn.set(index, accepted);
        header.classList.toggle('has-excel-column-filter', selectedByColumn.has(index)); saveFilters(); apply(); closeMenu();
      });
      menu.addEventListener('click', (menuEvent) => menuEvent.stopPropagation()); requestAnimationFrame(() => search.focus());
    });
  });
  // (The filters kept for this table come back, on the columns that still have their name.)
  if (persistKey) {
    try {
      const kept = JSON.parse(window.localStorage.getItem(persistKey) || '{}');
      headers.forEach((header, index) => {
        const values = kept?.[labels[index]];
        if ((excludeLastColumn && index === headers.length - 1) || !Array.isArray(values)) return;
        selectedByColumn.set(index, new Set(values.map((value) => String(value ?? ''))));
        header.classList.add('has-excel-column-filter');
      });
    } catch (_error) { /* Storage is optional. */ }
  }
  document.addEventListener('click', closeMenu);
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape') closeMenu(); });
  document.addEventListener('scroll', (event) => { if (openMenu && !openMenu.menu.contains(event.target)) openMenu.place?.(); }, {capture: true, passive: true});
  return controller;
};

for (const [triggerSelector, optionsSelector] of [
  ['[data-module-config-trigger]', '[data-module-config-options]'],
  ['[data-module-builders-trigger]', '[data-module-builders-options]'],
  ['[data-user-menu-trigger]', '[data-user-menu-options]'],
]) {
  const trigger = document.querySelector(triggerSelector);
  const options = document.querySelector(optionsSelector);
  if (!trigger || !options) continue;
  const positionOptions = () => {
    if (!options.matches(':popover-open')) return;
    const triggerBounds = trigger.getBoundingClientRect();
    const menuBounds = options.getBoundingClientRect();
    const left = Math.max(8, Math.min(triggerBounds.right - menuBounds.width, window.innerWidth - menuBounds.width - 8));
    const below = triggerBounds.bottom + 5;
    const top = below + menuBounds.height <= window.innerHeight - 8
      ? below : Math.max(8, triggerBounds.top - menuBounds.height - 5);
    // Explicit opposite edges keep the menu content-sized in browsers whose
    // popover defaults would otherwise stretch it to the full viewport.
    options.style.right = 'auto';
    options.style.bottom = 'auto';
    options.style.left = `${left}px`;
    options.style.top = `${top}px`;
    // The sections of the Config pages open on the side with room for them.
    options.classList.toggle('opens-left', left + menuBounds.width + 16 * 16 > window.innerWidth);
  };
  // Choosing a page or section closes the menu, also when it stays in the page being shown.
  options.addEventListener('click', (event) => {
    if (event.target.closest('a, button') && options.matches(':popover-open')) options.hidePopover();
  });
  options.addEventListener('toggle', () => {
    const open = options.matches(':popover-open');
    trigger.setAttribute('aria-expanded', String(open));
    if (open) positionOptions();
  });
  // The menu also opens on hover and closes shortly after the pointer leaves it; a click on the
  // trigger of a menu opened on hover keeps it open.
  let hideTimer = 0;
  let openedOnHover = false;
  const scheduleHide = () => {
    window.clearTimeout(hideTimer);
    hideTimer = window.setTimeout(() => {
      if (openedOnHover && options.matches(':popover-open') && !trigger.matches(':hover') && !options.matches(':hover')) {
        options.hidePopover();
      }
    }, 250);
  };
  trigger.addEventListener('mouseenter', () => {
    window.clearTimeout(hideTimer);
    if (options.matches(':popover-open')) return;
    openedOnHover = true;
    options.showPopover();
  });
  trigger.addEventListener('click', (event) => {
    if (openedOnHover && options.matches(':popover-open')) { event.preventDefault(); openedOnHover = false; }
  });
  options.addEventListener('toggle', () => { if (!options.matches(':popover-open')) openedOnHover = false; });
  trigger.addEventListener('mouseleave', scheduleHide);
  options.addEventListener('mouseenter', () => window.clearTimeout(hideTimer));
  options.addEventListener('mouseleave', scheduleHide);
  window.addEventListener('resize', positionOptions);
  window.addEventListener('scroll', positionOptions, true);
}

// Whether the combined CDR tables include a CDR, and why (Final CDR, replaced by a Final CDR…).
function syncCombinedInclusion(row, included, reason, choice) {
  const cell = row?.querySelector('[data-queue-combined]');
  if (!(cell instanceof HTMLElement) || included === undefined) return;
  // The CDRs in the combined tables have a light green background, the others a light grey one.
  row.classList.toggle('queue-row-in-combined', Boolean(included));
  row.classList.toggle('queue-row-not-combined', !included);
  cell.dataset.queueSortValue = included ? '1' : '0';
  const state = cell.querySelector('[data-combined-state]');
  if (state) {
    state.textContent = included ? 'Yes' : 'No';
    state.className = `queue-combined-state ${included ? 'is-included' : 'is-excluded'}`;
    state.title = reason || '';
  }
  const note = cell.querySelector('[data-combined-reason]');
  if (note) note.textContent = reason || '';
  const select = cell.querySelector('[data-dataset-combined-select]');
  // A select locked for the role still shows the choice an admin made.
  if (select instanceof HTMLSelectElement && choice && document.activeElement !== select && (!select.disabled || 'roleLocked' in select.dataset)) select.value = choice;
}

// The label of a CDR Stage: Final, Weekly or Daily.
function cdrStageLabel(stage) {
  return {final: 'Final', weekly: 'Weekly', daily: 'Daily'}[stage] || '';
}

// A CDR marked Final, Weekly or Daily moves to the card of its stage, and a CDR of a Flex campaign to the Flex card inside
// it; the Weekly, Daily and Flex cards show only with CDRs.
function moveQueueRowToStage(row, stage) {
  const flex = row instanceof HTMLTableRowElement && row.dataset.flexCampaign === 'true' ? '-flex' : '';
  const target = document.querySelector(`[data-dataset-card-body="cdr-${cdrStageLabel(stage) ? stage : 'final'}${flex}"]`);
  if (!(row instanceof HTMLTableRowElement) || !target || row.parentElement === target) return;
  target.append(row);
  document.querySelectorAll('[data-dataset-card]').forEach((card) => {
    card.querySelectorAll('[data-dataset-card-empty]').forEach((empty) => { empty.hidden = Boolean(empty.closest('tbody')?.querySelector('[data-dataset-row]')); });
    const count = card.querySelector('.dataset-card-count');
    if (count) count.textContent = String(card.querySelectorAll('[data-dataset-row][data-dataset-id]').length);
    if (card.hasAttribute('data-dataset-card-optional')) card.hidden = !card.querySelector('[data-dataset-row]');
  });
  // The cards that hold it open (a Flex card and the Weekly or Daily card around it).
  for (let details = target.closest('details'); details; details = details.parentElement?.closest('details')) {
    if (stage !== 'final' || details.matches('.dataset-subcard-flex')) details.setAttribute('open', '');
  }
  document.dispatchEvent(new CustomEvent('workspace-cdr-rows-changed'));
}

// Every campaign of the CDR tables in its own colour: the campaigns in order take the colours in turn, so
// consecutive campaigns (2026-Q2 and 2026-Q3) never share one; no blue (SA) or teal (Final).
const CAMPAIGN_COLORS = ['#c2410c', '#be185d', '#4d7c0f', '#7c3aed', '#b45309', '#b91c1c', '#a16207', '#9d4edd', '#65730f', '#c026d3'];
function paintCampaignInputs() {
  const inputs = [...document.querySelectorAll('[data-dataset-campaign-input]')];
  const campaigns = [...new Set(inputs.map((input) => input.value.trim().toUpperCase()).filter(Boolean))].sort();
  inputs.forEach((input) => {
    const index = campaigns.indexOf(input.value.trim().toUpperCase());
    if (index < 0) {
      input.style.removeProperty('--campaign-color');
      delete input.dataset.campaignColored;
      return;
    }
    input.style.setProperty('--campaign-color', CAMPAIGN_COLORS[index % CAMPAIGN_COLORS.length]);
    input.dataset.campaignColored = '';
  });
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', paintCampaignInputs);
else paintCampaignInputs();

// The Campaign of a CDR (2026-Q2), never overwritten while the user is editing or saving it.
function syncCampaignInput(input, campaign) {
  if (!(input instanceof HTMLInputElement) || campaign === undefined || campaign === null) return;
  const cell = input.closest('[data-queue-campaign]');
  if (cell instanceof HTMLElement) cell.dataset.queueSortValue = String(campaign);
  if (document.activeElement === input || input.disabled) return;
  input.value = String(campaign);
  input.dataset.savedValue = input.value;
  paintCampaignInputs();
}

function applyCombinedInclusion(combined) {
  Object.entries(combined || {}).forEach(([datasetId, item]) => {
    const row = document.querySelector(`[data-dataset-row][data-dataset-id="${datasetId}"]`);
    syncCombinedInclusion(row, item.included, item.reason, item.in_combined);
  });
  // The combined tables follow in the background: show that update in the CDR Tables Updates card now.
  window.dispatchEvent(new CustomEvent('auto-calculated-field-job-status'));
}

// The CDR Stage (Final, Weekly or Daily) and the combined-table choice of a CDR, saved at once.
document.addEventListener('change', async (event) => {
  const select = event.target instanceof HTMLSelectElement
    ? event.target.closest('[data-dataset-cdr-stage-select], [data-dataset-combined-select]') : null;
  if (!(select instanceof HTMLSelectElement) || !select.dataset.updateUrl) return;
  const isStage = select.matches('[data-dataset-cdr-stage-select]');
  const previous = select.dataset.savedValue || [...select.options].find((option) => option.defaultSelected)?.value || '';
  select.disabled = true;
  try {
    const response = await fetch(select.dataset.updateUrl, {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify(isStage ? {cdr_stage: select.value} : {in_combined: select.value}),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || 'The CDR could not be updated.');
    select.dataset.savedValue = select.value;
    applyCombinedInclusion(payload.combined);
    if (isStage) {
      const row = select.closest('[data-dataset-row]');
      const cell = select.closest('[data-queue-cdr-stage]');
      if (cell instanceof HTMLElement) cell.dataset.queueSortValue = cdrStageLabel(select.value) || 'Final';
      moveQueueRowToStage(row, select.value);
    }
  } catch (error) {
    if (previous) select.value = previous;
    showInfoDialog(error instanceof Error ? error.message : 'The CDR could not be updated.', {
      title: isStage ? 'CDR Stage update failed' : 'Combined tables update failed', tone: 'error',
    });
  } finally {
    select.disabled = false;
  }
});

// The Operator of Vendor polygons without an Operator attribute; the CDRs take it when they are mapped again.
document.addEventListener('change', async (event) => {
  const select = event.target instanceof HTMLSelectElement ? event.target.closest('[data-dataset-dataset-operator-select]') : null;
  if (!(select instanceof HTMLSelectElement) || !select.dataset.updateUrl) return;
  const previous = select.dataset.savedValue ?? [...select.options].find((option) => option.defaultSelected)?.value ?? '';
  select.disabled = true;
  try {
    const response = await fetch(select.dataset.updateUrl, {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify({dataset_operator: select.value}),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || 'The Operator could not be updated.');
    select.dataset.savedValue = select.value;
  } catch (error) {
    select.value = previous;
    showInfoDialog(error instanceof Error ? error.message : 'The Operator could not be updated.', {title: 'Operator update failed', tone: 'error'});
  } finally {
    select.disabled = false;
  }
});

// The Operators a Multivendor Mapping applies to; the CDRs take them when they are mapped again.
document.addEventListener('change', async (event) => {
  const box = event.target instanceof HTMLInputElement ? event.target : null;
  const group = box?.closest('[data-dataset-mapping-operators]');
  if (!(group instanceof HTMLElement) || !group.dataset.updateUrl) return;
  const boxes = [...group.querySelectorAll('input[type="checkbox"]')];
  boxes.forEach((item) => { item.disabled = true; });
  try {
    const response = await fetch(group.dataset.updateUrl, {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify({operators: boxes.filter((item) => item.checked).map((item) => item.value)}),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || 'The Operators could not be updated.');
  } catch (error) {
    box.checked = !box.checked;
    showInfoDialog(error instanceof Error ? error.message : 'The Operators could not be updated.', {title: 'Operators update failed', tone: 'error'});
  } finally {
    boxes.forEach((item) => { item.disabled = false; });
  }
});

// The arrow drawn at the right of a Campaign opens its suggestions, the campaigns of the other CDRs.
document.addEventListener('mousedown', (event) => {
  const input = event.target instanceof HTMLInputElement ? event.target.closest('[data-dataset-campaign-input]') : null;
  if (!(input instanceof HTMLInputElement) || input.readOnly || input.disabled) return;
  if (event.clientX < input.getBoundingClientRect().right - 22) return;
  event.preventDefault();
  input.focus();
  try { input.showPicker?.(); } catch (_error) { /* Browsers without showPicker show the suggestions while typing. */ }
});

// The CDR Type of a CDR (Data, Voice or Speech): a change reprocesses the CDR from its source file as that type.
document.addEventListener('change', async (event) => {
  const select = event.target instanceof HTMLSelectElement ? event.target.closest('[data-dataset-cdr-type-select]') : null;
  if (!(select instanceof HTMLSelectElement) || !select.dataset.updateUrl) return;
  const previous = select.dataset.savedValue || [...select.options].find((option) => option.defaultSelected)?.value || '';
  const label = select.selectedOptions[0]?.textContent || select.value;
  const accepted = await showConfirmDialog(
    `Change this CDR to ${label}? It is reprocessed from its source file and moves to the combined ${label} table.`,
    {title: 'Change CDR Type', confirmLabel: 'Change and reprocess', tone: 'warning'},
  );
  if (!accepted) {
    select.value = previous;
    return;
  }
  select.disabled = true;
  try {
    const response = await fetch(select.dataset.updateUrl, {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify({cdr_type: select.value}),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || 'The CDR Type could not be updated.');
    select.dataset.savedValue = select.value;
    // The page follows the reprocessing, as after Reprocess Dataset.
    window.location.reload();
  } catch (error) {
    select.value = previous;
    showInfoDialog(error instanceof Error ? error.message : 'The CDR Type could not be updated.', {title: 'CDR Type update failed', tone: 'error'});
  } finally {
    select.disabled = false;
  }
});

// A CDR that looks local, or any CDR that is not Flex: Mark as Flex labels its campaign with Flex in Campaign Maps (a CDR
// whose rows have no Campaign values takes the Flex campaign itself), Not local hides the suggestion.
document.addEventListener('click', async (event) => {
  const button = event.target instanceof Element ? event.target.closest('[data-flex-action]') : null;
  const box = button?.closest('[data-flex-suggestion]');
  if (!(button instanceof HTMLButtonElement) || !(box instanceof HTMLElement) || !box.dataset.updateUrl) return;
  const action = button.dataset.flexAction;
  const label = box.dataset.flexLabel || '';
  if (action === 'mark') {
    const accepted = await showConfirmDialog(
      `Make the campaign of this CDR the Flex campaign ${label}? Its Campaign values take this label in Campaign Maps (a CDR without them takes it as its campaign). A Flex campaign is left out of Latest campaign, Previous campaign and the other automatic choices, and is used only where it is checked by hand.`,
      {title: 'Mark as Flex', confirmLabel: 'Mark as Flex'},
    );
    if (!accepted) return;
  }
  const buttons = [...box.querySelectorAll('[data-flex-action]')];
  buttons.forEach((item) => { item.disabled = true; });
  try {
    const response = await fetch(box.dataset.updateUrl, {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify({action, label}),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || 'The Flex campaign could not be updated.');
    // The CDR moves to the Flex CDRs card and the combined tables follow.
    window.location.reload();
  } catch (error) {
    showInfoDialog(error instanceof Error ? error.message : 'The Flex campaign could not be updated.', {title: 'Flex campaign update failed', tone: 'error'});
    buttons.forEach((item) => { item.disabled = false; });
  }
});

// The Campaign of a CDR, such as 2026-Q2 (blank: no campaign).
document.addEventListener('change', async (event) => {
  const input = event.target instanceof HTMLInputElement ? event.target.closest('[data-dataset-campaign-input]') : null;
  if (!(input instanceof HTMLInputElement) || !input.dataset.updateUrl || input.readOnly) return;
  const previous = input.dataset.savedValue ?? input.defaultValue;
  input.disabled = true;
  try {
    const response = await fetch(input.dataset.updateUrl, {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify({campaign: input.value}),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || 'The Campaign could not be updated.');
    input.value = String(payload.campaign ?? '');
    input.dataset.savedValue = input.value;
    const cell = input.closest('[data-queue-campaign]');
    if (cell instanceof HTMLElement) cell.dataset.queueSortValue = input.value;
    paintCampaignInputs();
    document.dispatchEvent(new CustomEvent('workspace-cdr-rows-changed'));
    const options = document.getElementById('cdr-campaign-options');
    if (options && input.value && ![...options.querySelectorAll('option')].some((option) => option.value === input.value)) {
      options.append(new Option(input.value, input.value));
    }
  } catch (error) {
    input.value = previous;
    paintCampaignInputs();
    showInfoDialog(error instanceof Error ? error.message : 'The Campaign could not be updated.', {title: 'Campaign update failed', tone: 'error'});
  } finally {
    input.disabled = false;
  }
});

// The snapshot date of an inventory: the date of the network it describes (blank: its file name or upload date).
document.addEventListener('change', async (event) => {
  const input = event.target instanceof HTMLInputElement ? event.target.closest('[data-dataset-snapshot-date]') : null;
  if (!(input instanceof HTMLInputElement) || !input.dataset.updateUrl) return;
  const previous = input.dataset.savedValue ?? input.defaultValue;
  input.disabled = true;
  try {
    const response = await fetch(input.dataset.updateUrl, {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify({snapshot_date: input.value}),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || 'The snapshot date could not be updated.');
    input.value = payload.snapshot_date_effective || input.value;
    input.dataset.savedValue = input.value;
  } catch (error) {
    input.value = previous;
    showInfoDialog(error instanceof Error ? error.message : 'The snapshot date could not be updated.', {title: 'Snapshot date update failed', tone: 'error'});
  } finally {
    input.disabled = false;
  }
});

document.addEventListener('change', async (event) => {
  const select = event.target instanceof HTMLSelectElement ? event.target.closest('[data-dataset-nr-mode-select]') : null;
  if (!(select instanceof HTMLSelectElement) || !select.dataset.updateUrl) return;
  const cell = select.closest('[data-queue-nr-mode]');
  const previous = cell instanceof HTMLElement ? cell.dataset.queueSortValue || '' : '';
  select.disabled = true;
  try {
    const response = await fetch(select.dataset.updateUrl, {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify({nr_mode: select.value}),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || 'The NR Mode could not be updated.');
    if (cell instanceof HTMLElement) cell.dataset.queueSortValue = String(payload.nr_mode || select.value);
    // A Final CDR replaces the Weekly and Daily CDRs of its NR Mode only.
    applyCombinedInclusion(payload.combined);
  } catch (error) {
    if (previous) select.value = previous;
    showInfoDialog(error instanceof Error ? error.message : 'The NR Mode could not be updated.', {
      title: 'NR Mode update failed', tone: 'error',
    });
  } finally {
    select.disabled = false;
  }
});

// Lists of users (select[data-user-select]): the native list keeps its value and its change events, but opens a menu
// of the users by name with the default users tagged like the pickers of Admin, and a line before the others; the
// application's user (System) shows in red, tagged application.
(() => {
  let current = null;
  const menu = document.createElement('div');
  menu.className = 'user-select-menu';
  menu.setAttribute('role', 'listbox');
  menu.hidden = true;
  const close = () => {
    if (!current) return;
    menu.hidden = true;
    current.select.setAttribute('aria-expanded', 'false');
    window.removeEventListener('scroll', place, true);
    window.removeEventListener('resize', place);
    current = null;
  };
  // Below the list, or above it when there is more room there; as wide as its longest name.
  function place() {
    if (!current) return;
    const rect = current.select.getBoundingClientRect();
    const below = window.innerHeight - rect.bottom - 16;
    const above = rect.top - 16;
    const upwards = below < 240 && above > below;
    Object.assign(menu.style, {minWidth: `${rect.width}px`, maxWidth: `${window.innerWidth - 16}px`, maxHeight: `${Math.max(160, Math.min(420, upwards ? above : below))}px`});
    menu.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - menu.offsetWidth - 8))}px`;
    menu.style.top = `${upwards ? rect.top - 4 - menu.offsetHeight : rect.bottom + 4}px`;
  }
  const build = (select) => {
    menu.replaceChildren(...[...select.children].flatMap((child) => {
      if (child.tagName === 'HR') return [Object.assign(document.createElement('div'), {className: 'user-select-divider', role: 'separator'})];
      if (child.tagName !== 'OPTION' || child.hidden) return [];
      const item = document.createElement('button');
      item.type = 'button';
      item.className = 'user-select-option';
      item.setAttribute('role', 'option');
      item.setAttribute('aria-selected', String(child.value === select.value));
      item.dataset.value = child.value;
      if (child.dataset.systemUser === 'true') item.classList.add('is-system-user');
      item.append(Object.assign(document.createElement('span'), {className: 'user-select-name', textContent: child.dataset.name || child.textContent}));
      if (child.dataset.defaultUser === 'true') item.append(Object.assign(document.createElement('span'), {className: 'user-choice-tag', textContent: 'default user'}));
      if (child.dataset.systemUser === 'true') item.append(Object.assign(document.createElement('span'), {className: 'user-choice-tag user-choice-tag-system', textContent: 'application'}));
      item.disabled = child.disabled;
      return [item];
    }));
  };
  const open = (select) => {
    if (select.disabled) return;
    close();
    current = {select};
    build(select);
    if (!menu.isConnected) document.body.append(menu);
    menu.hidden = false;
    select.setAttribute('aria-expanded', 'true');
    place();
    window.addEventListener('scroll', place, true);
    window.addEventListener('resize', place);
    (menu.querySelector('[aria-selected="true"]') || menu.querySelector('.user-select-option'))?.focus({preventScroll: true});
    menu.querySelector('[aria-selected="true"]')?.scrollIntoView({block: 'nearest'});
  };
  menu.addEventListener('click', (event) => {
    const item = event.target.closest('.user-select-option');
    if (!item || !current) return;
    const {select} = current;
    close();
    if (select.value !== item.dataset.value) {
      select.value = item.dataset.value;
      select.dispatchEvent(new Event('input', {bubbles: true}));
      select.dispatchEvent(new Event('change', {bubbles: true}));
    }
    select.focus();
  });
  menu.addEventListener('keydown', (event) => {
    const items = [...menu.querySelectorAll('.user-select-option:not(:disabled)')];
    const index = items.indexOf(document.activeElement);
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      items[Math.max(0, Math.min(items.length - 1, index + (event.key === 'ArrowDown' ? 1 : -1)))]?.focus();
    } else if (event.key === 'Escape' || event.key === 'Tab') {
      const select = current?.select;
      close();
      if (event.key === 'Escape') { event.preventDefault(); select?.focus(); }
    }
  });
  document.addEventListener('pointerdown', (event) => {
    if (current && !menu.contains(event.target) && event.target !== current.select) close();
  });
  const enhance = (select) => {
    if (select.dataset.userSelectReady) return;
    select.dataset.userSelectReady = '1';
    select.setAttribute('aria-haspopup', 'listbox');
    select.setAttribute('aria-expanded', 'false');
    select.addEventListener('mousedown', (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      select.focus();
      if (current?.select === select) close(); else open(select);
    });
    select.addEventListener('keydown', (event) => {
      if (['Enter', ' ', 'ArrowDown', 'ArrowUp'].includes(event.key) && !(event.altKey || event.metaKey)) {
        event.preventDefault();
        open(select);
      }
    });
  };
  document.querySelectorAll('select[data-user-select]').forEach(enhance);
})();

// The reports of Reporting generated in the background (their dialog hidden, or queued after another) tell on every
// page when they are ready, one dialog after another, each opening its preview in Reporting; Reporting follows them
// itself (bundle_report_template.js).
(function watchReportRuns() {
  const key = 'drivetest.bundleReportTemplate.job';
  // [{id, title}] (a single one as stored before, too).
  const stored = () => {
    try {
      const value = JSON.parse(localStorage.getItem(key) || 'null');
      return (Array.isArray(value) ? value : value ? [value] : []).filter((job) => job?.id && !job.notified);
    } catch { return []; }
  };
  if (!stored().length || document.getElementById('brt-dialog')) return;
  const escape = (value) => String(value ?? '').replace(/[&<>"']/g, (character) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[character]));
  const forget = (id) => {
    const left = stored().filter((job) => job.id !== id);
    try { if (left.length) localStorage.setItem(key, JSON.stringify(left)); else localStorage.removeItem(key); } catch {}
  };
  let leaving = false;
  let notices = Promise.resolve();
  const tell = (run, report) => {
    notices = notices.then(async () => {
      if (leaving) return;
      if (['sent', 'completed', 'partial'].includes(run.status)) {
        const open = await showConfirmDialog('', {title: 'Report Ready', copyHtml: `<p><strong>${escape(report?.title || run.task_name)}</strong> is ready.</p><p>Open its preview in Reporting to check it and download it?</p>`,
          confirmLabel: 'Open preview', cancelLabel: 'Later'});
        forget(run.id);
        // Later, History keeps it with its preview; the other reports are told in Reporting.
        if (open) { leaving = true; window.location.href = `/reporting?report_run=${encodeURIComponent(run.id)}#history`; }
        return;
      }
      forget(run.id);
      if (run.status === 'failed') {
        await new Promise((resolve) => showInfoDialog(run.error || run.message || 'The report could not be generated.',
          {title: `Report Failed: ${run.task_name}`, tone: 'error', onClose: resolve}));
      }
    }).catch(() => {});
  };
  const check = async (id) => {
    let payload;
    try {
      const response = await fetch(`/api/reporting/runs/${encodeURIComponent(id)}/report`, {headers: {Accept: 'application/json'}});
      if ([401, 403, 404].includes(response.status)) { forget(id); return; }
      if (!response.ok) { window.setTimeout(() => check(id), 10000); return; }
      payload = await response.json();
    } catch {
      window.setTimeout(() => check(id), 10000);
      return;
    }
    const {run, report} = payload;
    if (['queued', 'running', 'stopping'].includes(run.status)) { window.setTimeout(() => check(id), 4000); return; }
    tell(run, report);
  };
  stored().forEach((job, index) => window.setTimeout(() => check(job.id), 1500 + index * 300));
})();

// Creation forms (data-create-dialog="<title>"; data-create-label the text of their button, data-create-icon the picture
// of what it creates, data-create-button-in a bar of their panel that takes the button at its end): a button in their
// place opens them in a floating dialog, instead of their fields taking room all the time. The form keeps its fields, its
// submission and its own scripts (inPlaceOf answers for the place it was taken from). A creation row of a table goes in
// a table of its own, each field under the name of its column, and its button before the table.
const CREATE_DIALOG_ICONS = {
  plus: '<path d="M12 5v14M5 12h14"/>',
  user: '<circle cx="10" cy="8" r="3.6"/><path d="M3.5 20c.6-3.6 3.2-5.6 6.5-5.6 1.4 0 2.7.4 3.7 1M18.5 14v6M15.5 17h6"/>',
  profile: '<rect x="3.5" y="3.5" width="6.5" height="6.5" rx="1.5"/><rect x="14" y="3.5" width="6.5" height="6.5" rx="1.5"/><rect x="3.5" y="14" width="6.5" height="6.5" rx="1.5"/><path d="M17.25 14v6.5M14 17.25h6.5"/>',
  group: '<path d="M3.5 7.5a2 2 0 0 1 2-2h3.6l2 2h7.4a2 2 0 0 1 2 2v8.5a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/><circle cx="9.5" cy="12.6" r="1.7"/><circle cx="14.5" cy="12.6" r="1.7"/><path d="M6.8 17.2c.5-1.4 1.5-2.1 2.7-2.1s2.2.7 2.5 1.5c.3-.8 1.3-1.5 2.5-1.5s2.2.7 2.7 2.1"/>',
  workspace: '<path d="M3.5 7.5a2 2 0 0 1 2-2h3.6l2 2h7.4a2 2 0 0 1 2 2v8.5a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/><path d="M12 11v6M9 14h6"/>',
  label: '<path d="M3.5 12.2V5.5a2 2 0 0 1 2-2h6.7l8.3 8.3a2 2 0 0 1 0 2.8l-6.1 6.1a2 2 0 0 1-2.8 0z"/><circle cx="8" cy="8" r="1.4"/>',
  term: '<path d="M5 4.5h11.5a2 2 0 0 1 2 2V20H7a2 2 0 0 1-2-2z"/><path d="M5 18a2 2 0 0 1 2-2h11.5M11.75 7v6M8.75 10h6"/>',
};
function inPlaceOf(element) {
  return element?.closest?.('[data-create-dialog-overlay]')?.createDialogButton || element;
}
(() => {
  document.querySelectorAll('[data-create-dialog]').forEach((source) => {
    const title = source.dataset.createDialog;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'create-dialog-open';
    button.setAttribute('aria-haspopup', 'dialog');
    button.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${CREATE_DIALOG_ICONS[source.dataset.createIcon] || CREATE_DIALOG_ICONS.plus}</svg>`;
    button.append(document.createTextNode(source.dataset.createLabel || title));
    const buttonBar = source.dataset.createButtonIn
      ? source.closest('.panel, details, section')?.querySelector(source.dataset.createButtonIn) : null;
    const overlay = document.createElement('div');
    overlay.className = 'confirm-overlay create-dialog-overlay';
    overlay.hidden = true;
    overlay.dataset.createDialogOverlay = '';
    overlay.createDialogButton = button;
    const panel = document.createElement('section');
    panel.className = 'confirm-panel create-dialog-panel';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'true');
    panel.setAttribute('aria-label', title);
    panel.tabIndex = -1;
    // (The styles of the page its form comes from, such as those of its pickers of workspaces and users.)
    const context = source.closest('.admin-stack') ? 'admin' : source.closest('.workspace-switcher-panel') ? 'workspace' : '';
    if (context) panel.classList.add(`create-dialog-from-${context}`);
    const head = document.createElement('header');
    head.className = 'create-dialog-head';
    const heading = document.createElement('h3');
    heading.textContent = title;
    const closeButton = document.createElement('button');
    closeButton.type = 'button';
    closeButton.className = 'create-dialog-close';
    closeButton.setAttribute('aria-label', 'Close without creating');
    closeButton.textContent = '×';
    head.append(heading, closeButton);
    panel.append(head);
    if (source.matches('tr')) {
      const table = source.closest('table');
      // (The names of the columns, without the arrows of their sorting or filters.)
      const headers = [...(table?.tHead?.rows[0]?.cells || [])].map((cell) => cell.textContent.replace(/[↕↑↓▾▼▴▲]/g, '').trim());
      [...source.cells].forEach((cell, index) => { if (!cell.dataset.label && headers[index]) cell.dataset.label = headers[index]; });
      const holder = document.createElement('table');
      holder.className = `${table?.className || ''} create-dialog-table`;
      const body = document.createElement('tbody');
      holder.append(body);
      if (buttonBar) buttonBar.append(button);
      else (table?.closest('.table-wrap, .data-table-wrap') || table)?.before(button);
      body.append(source);
      panel.append(holder);
    } else {
      if (buttonBar) buttonBar.append(button);
      else source.before(button);
      panel.append(source);
    }
    // Its submit button takes the picture of what it creates, and Cancel beside it closes the dialog without creating.
    const submit = [...panel.querySelectorAll('button[type="submit"]')].pop();
    const cancelButton = document.createElement('button');
    cancelButton.type = 'button';
    cancelButton.className = 'create-dialog-cancel';
    cancelButton.textContent = 'Cancel';
    if (submit) {
      const actions = document.createElement('div');
      actions.className = 'create-dialog-actions';
      submit.before(actions);
      submit.classList.add('create-dialog-submit');
      submit.insertAdjacentHTML('afterbegin', button.querySelector('svg').outerHTML);
      actions.append(cancelButton, submit);
    }
    overlay.append(panel);
    document.body.append(overlay);
    const close = () => {
      if (overlay.hidden) return;
      overlay.hidden = true;
      button.focus();
    };
    button.addEventListener('click', () => {
      overlay.hidden = false;
      (panel.querySelector('input:not([type="hidden"]):not([type="color"]), select, textarea') || panel).focus();
    });
    closeButton.addEventListener('click', close);
    cancelButton.addEventListener('click', close);
    overlay.addEventListener('click', (event) => { if (event.target === overlay) close(); });
    overlay.addEventListener('keydown', (event) => { if (event.key === 'Escape') { event.stopPropagation(); close(); } });
  });
})();
