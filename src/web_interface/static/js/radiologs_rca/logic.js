// RadioLogs RCA → RCA Logic: browse and edit the files of a version (the draft for its editors), compare two versions
// (their code, and their results on days already processed). The editor has no library: a textarea over a highlighted copy
// of its text, with line numbers, Tab, indentation kept on Enter and Ctrl+S.
(() => {
  const page = document.querySelector('[data-rlogic]');
  if (!page) return;
  const canEdit = page.dataset.canEdit === 'true';
  const escape = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[ch]));
  const json = async (response) => {
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || data.detail || `HTTP ${response.status}`);
    return data;
  };

  // --- highlighting ---------------------------------------------------------------------------------------------------
  const KEYWORDS = new Set(('False None True and as assert async await break class continue def del elif else except finally for from global if '
    + 'import in is lambda nonlocal not or pass raise return try while with yield self').split(' '));
  const TOKEN = /(#[^\n]*)|("""[\s\S]*?(?:"""|$)|'''[\s\S]*?(?:'''|$)|[rbfuRBFU]{0,2}"(?:\\.|[^"\\\n])*"?|[rbfuRBFU]{0,2}'(?:\\.|[^'\\\n])*'?)|(\b\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\b)|(@\w+)|([A-Za-z_]\w*)/g;
  const highlight = (text, name) => {
    if (!/\.(py|json)$/i.test(name || '')) return escape(text);
    let out = '';
    let last = 0;
    text.replace(TOKEN, (match, comment, string, number, decorator, word, offset) => {
      out += escape(text.slice(last, offset));
      last = offset + match.length;
      if (comment) out += `<span class="tok-comment">${escape(match)}</span>`;
      else if (string) out += `<span class="tok-string">${escape(match)}</span>`;
      else if (number) out += `<span class="tok-number">${escape(match)}</span>`;
      else if (decorator) out += `<span class="tok-decorator">${escape(match)}</span>`;
      else if (KEYWORDS.has(word)) out += `<span class="tok-keyword">${escape(match)}</span>`;
      else if (/^(def|class)$/.test(text.slice(Math.max(0, offset - 6), offset).trim().split(/\s+/).pop() || '')) out += `<span class="tok-name">${escape(match)}</span>`;
      else out += escape(match);
      return match;
    });
    return out + escape(text.slice(last));
  };

  // --- the editor -----------------------------------------------------------------------------------------------------
  const browser = page.querySelector('[data-rlogic-browser]');
  const area = browser?.querySelector('[data-rlogic-text]');
  const painted = browser?.querySelector('[data-rlogic-highlight]');
  const gutter = browser?.querySelector('[data-rlogic-gutter]');
  const list = browser?.querySelector('[data-rlogic-file-list]');
  const sourceSelect = browser?.querySelector('[data-rlogic-source]');
  const fileName = browser?.querySelector('[data-rlogic-file-name]');
  const statusText = browser?.querySelector('[data-rlogic-status]');
  const saveButton = browser?.querySelector('[data-rlogic-save]');
  let changed = new Set(JSON.parse(browser?.dataset.changed || '[]'));
  const state = {source: sourceSelect?.value || '', file: '', saved: '', editable: false};
  const dirty = () => state.editable && area.value !== state.saved;

  const paint = () => {
    if (!area) return;
    painted.innerHTML = highlight(area.value, state.file) + '\n';
    const lines = area.value.split('\n').length;
    gutter.textContent = Array.from({length: lines}, (_value, index) => index + 1).join('\n');
    statusText.textContent = state.editable ? (dirty() ? 'Not saved' : 'Saved') : (state.file ? 'Read only' : '');
    saveButton.hidden = !state.editable;
    saveButton.disabled = !dirty();
  };

  const listFiles = async () => {
    if (!list) return;
    const names = (await json(await fetch(`/radiologs-rca/logic/files?version=${encodeURIComponent(state.source)}`))).files || [];
    const mark = (name) => state.source === 'draft' && changed.has(name);
    list.innerHTML = names.map((name) => `<li><button type="button" data-rlogic-file="${escape(name)}" class="${mark(name) ? 'is-changed' : ''}">${escape(name)}${mark(name) ? ' <span class="rlogic-dot" title="Changed in the draft">●</span>' : ''}</button></li>`).join('');
    const first = names.find((name) => name === state.file) || names.find((name) => name.endsWith('_engine.py')) || names[0];
    if (first) await openFile(first);
  };

  const save = async () => {
    if (!dirty()) return true;
    statusText.textContent = 'Saving…';
    try {
      const data = await json(await fetch('/radiologs-rca/logic/draft/file', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, credentials: 'same-origin',
        body: JSON.stringify({name: state.file, text: area.value})}));
      state.saved = area.value;
      changed = new Set(data.changed || []);
      const count = page.querySelector('[data-rlogic-changed-count]');
      if (count) count.textContent = String(changed.size);
      list.querySelectorAll('[data-rlogic-file]').forEach((button) => {
        const on = changed.has(button.dataset.rlogicFile);
        button.classList.toggle('is-changed', on);
        button.innerHTML = escape(button.dataset.rlogicFile) + (on ? ' <span class="rlogic-dot" title="Changed in the draft">●</span>' : '');
      });
      paint();
      return true;
    } catch (error) {
      statusText.textContent = `Not saved: ${error.message}`;
      return false;
    }
  };

  const openFile = async (name) => {
    if (dirty() && !(await save())) return;
    const data = await json(await fetch(`/radiologs-rca/logic/file?version=${encodeURIComponent(state.source)}&name=${encodeURIComponent(name)}`));
    state.file = name;
    state.saved = data.text;
    state.editable = canEdit && state.source === 'draft' && data.editable;
    area.value = data.text;
    area.readOnly = !state.editable;
    fileName.textContent = `${state.source === 'draft' ? 'Draft' : state.source} / ${name}`;
    list.querySelectorAll('[data-rlogic-file]').forEach((button) => button.classList.toggle('is-open', button.dataset.rlogicFile === name));
    area.scrollTop = 0;
    paint();
  };

  if (area) {
    area.addEventListener('input', paint);
    area.addEventListener('keydown', (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') { event.preventDefault(); save(); return; }
      if (!state.editable) return;
      const {selectionStart: start, selectionEnd: end, value} = area;
      if (event.key === 'Tab') {
        event.preventDefault();
        const lineStart = value.lastIndexOf('\n', start - 1) + 1;
        if (event.shiftKey) {
          const removed = value.slice(lineStart, lineStart + 4).match(/^ {1,4}/)?.[0].length || 0;
          area.setRangeText('', lineStart, lineStart + removed, 'end');
          area.selectionStart = area.selectionEnd = Math.max(lineStart, start - removed);
        } else {
          area.setRangeText('    ', start, end, 'end');
        }
        paint();
      } else if (event.key === 'Enter') {
        event.preventDefault();
        const lineStart = value.lastIndexOf('\n', start - 1) + 1;
        const line = value.slice(lineStart, start);
        const indent = (line.match(/^\s*/) || [''])[0] + (/:\s*(#.*)?$/.test(line) ? '    ' : '');
        area.setRangeText('\n' + indent, start, end, 'end');
        paint();
      }
    });
    saveButton.addEventListener('click', save);
    list.addEventListener('click', (event) => {
      const button = event.target.closest('[data-rlogic-file]');
      if (button) openFile(button.dataset.rlogicFile);
    });
    sourceSelect.addEventListener('change', async () => {
      if (dirty() && !(await save())) { sourceSelect.value = state.source; return; }
      state.source = sourceSelect.value;
      listFiles();
    });
    window.addEventListener('beforeunload', (event) => { if (dirty()) { event.preventDefault(); event.returnValue = ''; } });
    listFiles();
  }
  page.querySelectorAll('[data-rlogic-browse]').forEach((button) => button.addEventListener('click', async () => {
    if (dirty() && !(await save())) return;
    sourceSelect.value = button.dataset.rlogicBrowse;
    state.source = sourceSelect.value;
    page.querySelector('#editor').open = true;
    await listFiles();
    page.querySelector('#editor').scrollIntoView({behavior: 'smooth'});
  }));

  // --- differences ----------------------------------------------------------------------------------------------------
  const renderDiff = (files, target, title) => {
    if (!files.length) { target.innerHTML = `<p class="form-note">${escape(title)}: no difference.</p>`; return; }
    target.innerHTML = `<p class="table-help">${escape(title)}: ${files.length} file(s).</p>` + files.map((file) => `
      <details class="rlogic-diff-file" ${files.length <= 3 ? 'open' : ''}>
        <summary><strong>${escape(file.file)}</strong> <span class="rlogic-badge">${escape(file.status)}</span>
          <span class="rlogic-plus">+${file.added}</span> <span class="rlogic-minus">−${file.removed}</span></summary>
        <pre class="rlogic-diff">${file.lines.map((line) => {
          const kind = line.startsWith('@@') ? 'hunk' : line.startsWith('+') ? 'add' : line.startsWith('-') ? 'del' : 'ctx';
          return `<span class="rlogic-line-${kind}">${escape(line) || ' '}</span>`;
        }).join('\n')}</pre>
      </details>`).join('');
  };
  const oldSelect = page.querySelector('[data-rlogic-old]');
  const newSelect = page.querySelector('[data-rlogic-new]');
  const diffResult = page.querySelector('[data-rlogic-diff-result]');
  const showDiff = async () => {
    diffResult.innerHTML = '<p class="table-help">Comparing…</p>';
    try {
      const data = await json(await fetch(`/radiologs-rca/logic/diff?old=${encodeURIComponent(oldSelect.value)}&new=${encodeURIComponent(newSelect.value)}`));
      renderDiff(data.files || [], diffResult, `${oldSelect.value} → ${newSelect.value}`);
    } catch (error) { diffResult.innerHTML = `<p class="alert alert-error">${escape(error.message)}</p>`; }
  };
  page.querySelector('[data-rlogic-show-diff]')?.addEventListener('click', showDiff);
  page.querySelectorAll('[data-rlogic-diff-old]').forEach((button) => button.addEventListener('click', () => {
    oldSelect.value = button.dataset.rlogicDiffOld;
    newSelect.value = button.dataset.rlogicDiffNew;
    selectTab('code');
    page.querySelector('#compare').open = true;
    page.querySelector('#compare').scrollIntoView({behavior: 'smooth'});
    showDiff();
  }));
  const tabs = page.querySelectorAll('[data-rlogic-tab]');
  const selectTab = (name) => {
    tabs.forEach((tab) => tab.classList.toggle('is-active', tab.dataset.rlogicTab === name));
    page.querySelectorAll('[data-rlogic-pane]').forEach((pane) => { pane.hidden = pane.dataset.rlogicPane !== name; });
  };
  tabs.forEach((tab) => tab.addEventListener('click', () => selectTab(tab.dataset.rlogicTab)));

  // --- the draft: checks and changes ------------------------------------------------------------------------------------
  const checkResult = page.querySelector('[data-rlogic-check-result]');
  const renderChecks = (checks) => `<ul class="rlogic-checks">${checks.map((item) => `<li class="${item.ok ? 'is-ok' : 'is-bad'}">${item.ok ? '✓' : '✗'} ${escape(item.check)}${item.detail ? `<pre>${escape(item.detail)}</pre>` : ''}</li>`).join('')}</ul>`;
  page.querySelector('[data-rlogic-validate]')?.addEventListener('click', async (event) => {
    if (dirty() && !(await save())) return;
    event.target.disabled = true;
    checkResult.innerHTML = '<p class="table-help">Validating…</p>';
    try {
      const data = await json(await fetch('/radiologs-rca/logic/draft/validate', {method: 'POST', credentials: 'same-origin'}));
      const checks = data.checks || [];
      const bad = checks.filter((item) => !item.ok);
      checkResult.innerHTML = `<p class="${bad.length ? 'alert alert-error' : 'alert alert-success'}">${bad.length ? `${bad.length} problem(s) to fix` : 'Every check passed: run a Dry Run to see its results on real days.'}</p>` + renderChecks(bad.length ? bad.concat(checks.filter((item) => item.ok)) : checks);
    } catch (error) { checkResult.innerHTML = `<p class="alert alert-error">${escape(error.message)}</p>`; }
    event.target.disabled = false;
  });
  page.querySelector('[data-rlogic-draft-diff]')?.addEventListener('click', async () => {
    if (dirty() && !(await save())) return;
    try {
      const data = await json(await fetch('/radiologs-rca/logic/diff?old=&new=draft'));
      renderDiff(data.files || [], checkResult, 'Changes of the draft');
    } catch (error) { checkResult.innerHTML = `<p class="alert alert-error">${escape(error.message)}</p>`; }
  });
  // The version number of the new version: saved when it changes (Enter or leaving the field), shown on Publish.
  const nameInput = page.querySelector('[data-rlogic-name]');
  const nameState = page.querySelector('[data-rlogic-name-state]');
  let savedName = nameInput?.value || '';
  const saveName = async () => {
    const name = nameInput.value.trim();
    if (!name || name === savedName) return true;
    nameState.textContent = 'Saving…';
    try {
      const body = new URLSearchParams({name});
      await json(await fetch('/radiologs-rca/logic/draft/name', {method: 'POST', body, credentials: 'same-origin'}));
      savedName = name;
      page.querySelector('[data-rlogic-publish-name]').value = name;
      page.querySelector('[data-rlogic-publish-label]').textContent = name;
      page.querySelectorAll('[data-rlogic-dry-name]').forEach((node) => { node.textContent = name; });
      const option = sourceSelect?.querySelector('option[value="draft"]');
      if (option) option.textContent = `${name} (being edited)`;
      nameState.textContent = '✓';
      return true;
    } catch (error) {
      nameState.textContent = error.message;
      nameInput.value = savedName;
      return false;
    }
  };
  nameInput?.addEventListener('change', saveName);
  nameInput?.addEventListener('keydown', (event) => { if (event.key === 'Enter') { event.preventDefault(); nameInput.blur(); } });
  page.querySelector('[data-rlogic-publish]')?.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (dirty() && !(await save())) return;
    if (!(await saveName())) return;
    event.target.submit();
  });
  page.querySelector('[data-rlogic-discard]')?.addEventListener('submit', async (event) => {
    event.preventDefault();
    const ok = typeof window.showConfirmDialog === 'function'
      ? Boolean(await window.showConfirmDialog('', {title: 'Discard Draft', copyHtml: '<p>Discard the draft and every change saved in it? The published versions stay as they are.</p>', confirmLabel: 'Discard', cancelLabel: 'Cancel'}))
      : window.confirm('Discard the draft?');
    if (ok) { state.saved = area.value; event.target.submit(); }
  });

  // --- results compared -----------------------------------------------------------------------------------------------
  const days = [...page.querySelectorAll('[data-rlogic-day]')];
  page.querySelector('[data-rlogic-days-all]')?.addEventListener('change', (event) => days.forEach((box) => { box.checked = event.target.checked; }));
  const compareState = page.querySelector('[data-rlogic-compare-state]');
  const compareResult = page.querySelector('[data-rlogic-compare-result]');
  const renderResults = (result, target = compareResult) => {
    const moved = result.transitions.filter((item) => !item.same);
    const kept = result.transitions.filter((item) => item.same);
    target.innerHTML = `
      <div class="rlogic-summary">
        <div><strong>${result.calls}</strong><span>calls and sides compared</span></div>
        <div class="${result.changed ? 'is-changed' : ''}"><strong>${result.changed}</strong><span>classified differently</span></div>
        <div><strong>${result.days.length}</strong><span>days</span></div>
      </div>
      <p class="table-help">${escape(result.note)}</p>
      ${result.days.filter((day) => day.error).map((day) => `<p class="alert alert-error">${escape(day.day)}: ${escape(day.error)}</p>`).join('')}
      <h3>What Changed (${escape(result.old)} → ${escape(result.new)})</h3>
      ${moved.length ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>${escape(result.old)}</th><th>${escape(result.new)}</th><th>Calls</th></tr></thead><tbody>
        ${moved.map((item) => `<tr><td>${escape(item.old)}</td><td><strong>${escape(item.new)}</strong></td><td>${item.count}</td></tr>`).join('')}</tbody></table></div>` : '<p class="form-note">Both versions classify every call the same way.</p>'}
      <details><summary>Unchanged (${kept.reduce((sum, item) => sum + item.count, 0)} calls)</summary><div class="table-wrap"><table class="data-table"><thead><tr><th>Classification</th><th>Calls</th></tr></thead><tbody>
        ${kept.map((item) => `<tr><td>${escape(item.old)}</td><td>${item.count}</td></tr>`).join('')}</tbody></table></div></details>
      ${result.changes.length ? `<details open><summary>Calls classified differently (${result.changes.length}${result.changed > result.changes.length ? ` of ${result.changed}` : ''})</summary><div class="table-wrap"><table class="data-table"><thead><tr><th>Day</th><th>JOIN_ID</th><th>Side</th><th>Campaign</th><th>${escape(result.old)}</th><th>${escape(result.new)}</th><th>Evidence (${escape(result.new)})</th></tr></thead><tbody>
        ${result.changes.map((item) => `<tr><td>${escape(item.day)}</td><td>${escape(item.join_id)}</td><td>${escape(item.ue)}</td><td>${escape(item.campaign)}</td><td>${escape(item.old)}</td><td><strong>${escape(item.new)}</strong></td><td class="table-help">${escape(item.evidence)}</td></tr>`).join('')}</tbody></table></div></details>` : ''}`;
  };
  const poll = async () => {
    const job = await json(await fetch('/radiologs-rca/logic/compare', {credentials: 'same-origin'}));
    if (job.state === 'running') { compareState.textContent = `${job.step || 'Running'}…`; window.setTimeout(poll, 2500); return; }
    compareState.textContent = job.state === 'failed' ? `Failed: ${job.error}` : job.finished_at ? `Done (${job.finished_at.slice(11, 16)})` : '';
    if (job.state === 'done' && job.result) renderResults(job.result);
  };
  page.querySelector('[data-rlogic-compare]')?.addEventListener('click', async () => {
    const chosen = days.filter((box) => box.checked).map((box) => box.value);
    compareResult.innerHTML = '';
    try {
      await json(await fetch('/radiologs-rca/logic/compare', {method: 'POST', headers: {'Content-Type': 'application/json'}, credentials: 'same-origin',
        body: JSON.stringify({old: oldSelect.value, new: newSelect.value, days: chosen})}));
      poll();
    } catch (error) { compareState.textContent = error.message; }
  });
  if (compareState) poll().catch(() => {});

  // --- dry run of the new version -------------------------------------------------------------------------------------
  const dryState = page.querySelector('[data-rlogic-dry-state]');
  const dryResult = page.querySelector('[data-rlogic-dry-result]');
  const dryDays = page.querySelector('[data-rlogic-dry-days]');
  const dryButton = page.querySelector('[data-rlogic-dry-run]');
  const pollDry = async () => {
    const job = await json(await fetch('/radiologs-rca/logic/draft/dry-run', {credentials: 'same-origin'}));
    if (job.state === 'running') {
      dryButton.disabled = true;
      dryState.textContent = `${job.step || 'Running'}…`;
      window.setTimeout(pollDry, 2500);
      return;
    }
    dryButton.disabled = false;
    dryState.textContent = job.state === 'failed' ? `Failed: ${job.error}` : job.finished_at ? `Done (${job.finished_at.slice(11, 16)})` : '';
    if (job.state === 'done' && job.result) renderResults(job.result, dryResult);
  };
  dryButton?.addEventListener('click', async () => {
    if (dirty() && !(await save())) return;
    const days = [...dryDays.selectedOptions].map((option) => option.value);
    dryResult.innerHTML = '';
    try {
      await json(await fetch('/radiologs-rca/logic/draft/dry-run', {method: 'POST', headers: {'Content-Type': 'application/json'},
        credentials: 'same-origin', body: JSON.stringify({days})}));
      pollDry();
    } catch (error) { dryState.textContent = error.message; }
  });
  if (dryState) pollDry().catch(() => {});
})();
