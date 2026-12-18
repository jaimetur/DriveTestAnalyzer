// Display the existing form controls by campaign family and stage. The original form remains authoritative.
(() => {
  const element = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  };
  const button = (text, action, cls = '') => {
    const node = element('button', cls, text);
    node.type = 'button';
    node.addEventListener('click', action);
    return node;
  };
  const title = value => value.charAt(0).toUpperCase() + value.slice(1);
  const groups = ['standard', 'flex'].flatMap(family => ['final', 'weekly', 'daily'].map(stage => ({
    family, stage, key: family + '-' + stage, label: title(family) + ' · ' + title(stage)
  })));
  const audit = (picker, action, selected, details) => {
    fetch('/api/cdr-sources/selection', {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({picker, action, selected, ...details})}).catch(() => {});
  };
  let catalogue;
  const metadata = () => catalogue ||= fetch('/api/cdr-sources', {cache:'no-store'}).then(response => {
    if (!response.ok) throw new Error('CDR metadata unavailable');
    return response.json();
  }).then(rows => new Map(rows.map(row => [String(row.id), row])));
  const groupSection = (group, open, onToggle) => {
    const section = element('details');
    section.dataset.family = group.family;
    section.dataset.stage = group.stage;
    section.open = open;
    const heading = element('summary', '', group.label);
    heading.append(element('small'));
    heading.addEventListener('click', () => onToggle(!section.open));
    section.append(heading);
    return section;
  };

  // Filter the campaign choices, never the CDRs resolved by the scoring engine.
  window.scoringCampaignBrowser = (select,menu,search,action,cancelClose) => {
    const filters = select.cdrFilters ||= {family:'',stage:'',nr:''};
    const toolbar = element('div','qb-source-filters scoring-campaign-tools');
    const info = element('small');
    info.setAttribute('role','status');
    menu.classList.add('scoring-campaign-menu');
    search.before(toolbar);
    toolbar.append(search);
    search.placeholder = 'Find a campaign…';
    const modes = document.querySelector('[data-nr-filter]');
    let index = null;
    const accepts = option => {
      if (!index || (!filters.family && !filters.stage && !filters.nr)) return true;
      if (option.dataset.campaignPreset === 'true') return false;
      const mode = modes?.value;
      return (index.get(option.value.trim().toLowerCase()) || []).some(row =>
        (!mode || mode === 'NSA+SA' || row.nr === mode) &&
        (!filters.nr || row.nr === filters.nr) && (!filters.family || row.family === filters.family) &&
        (!filters.stage || row.stage === filters.stage));
    };
    const sync = () => {
      const query = search.value.trim().toLowerCase();
      const options = [...select.options].filter(option => !option.disabled && option.dataset.campaignPreset !== 'true');
      const matches = options.filter(option => accepts(option) &&
        (!query || (option.textContent + (option.dataset.tag || '')).toLowerCase().includes(query)));
      const hidden = options.filter(option => option.selected && !matches.includes(option)).length;
      info.textContent = matches.length + ' of ' + options.length + ' campaigns' + (hidden ? ' · ' + hidden + ' selected outside filters' : '');
      action.disabled = !matches.length;
      action.textContent = matches.length && matches.every(option => option.selected) ? 'Clear filtered' : 'Select filtered';
      return matches;
    };
    const update = () => {
      toolbar.querySelectorAll('button').forEach(item => {
        item.setAttribute('aria-pressed',String(item.value === filters[item.dataset.key]));
        item.disabled = !index;
      });
      search.dispatchEvent(new Event('input'));
      menu.scrollTop = 0;
    };
    for (const [key, labels] of [['family',['All campaigns','Standard','Flex']],['stage',['All stages','Final','Weekly','Daily']],
      ['nr',['Both modes','SA','NSA']]]) {
      const group = element('div');
      group.setAttribute('role','group');
      group.setAttribute('aria-label',key === 'nr' ? 'NR mode' : title(key));
      if (key === 'nr') group.dataset.modeFilter = 'true';
      labels.forEach((text,i) => {
        const control = button(text,event => {
          event.preventDefault();
          event.stopPropagation();
          cancelClose();
          filters[key] = control.value;
          update();
          audit('scoring-campaign','filter',[],filters);
        });
        control.dataset.key = key;
        control.value = i ? (key === 'nr' ? text : text.toLowerCase()) : '';
        group.append(control);
      });
      toolbar.append(group);
    }
    const footer = element('div','scoring-campaign-count');
    footer.append(info,action);
    toolbar.append(footer);
    const open = () => {
      const both = modes?.value === 'NSA+SA';
      toolbar.querySelector('[data-mode-filter]').hidden = !both;
      if (!both) filters.nr = '';
      update();
    };
    // E2E already has the mapped campaign names, collapsed across NR modes.
    if (select.dataset.e2Campaign === 'true') {
      index = new Map();
      for (const group of select.querySelectorAll('optgroup')) {
        const [family, stage] = group.label.toLowerCase().split(' · ');
        for (const option of group.children) index.set(option.value.trim().toLowerCase(), [{family,stage}]);
      }
      toolbar.querySelector('[data-mode-filter]').hidden = true;
      return {accepts,sync,open};
    }
    metadata().then(data => {
      if (!menu.isConnected) return;
      index = new Map();
      for (const row of data.values()) {
        for (const name of row.campaigns || []) {
          const key = name.trim().toLowerCase();
          if (!index.has(key)) index.set(key,[]);
          index.get(key).push(row);
        }
      }
      open();
    }).catch(() => { toolbar.querySelectorAll('[role=group]').forEach(group => group.hidden = true); });
    return {accepts,sync,open};
  };

  function scoringCard(item, row) {
    const name = item.querySelector('.auto-cdr-name');
    const meta = item.querySelector('.auto-cdr-meta');
    const note = meta.querySelector('.auto-cdr-note');
    const label = row.title === row.name ? item.querySelector('.auto-cdr-campaign')?.textContent || row.name : row.title;
    const week = row.period.match(/^(W\d+) · /);
    const dates = row.period === row.name ? [] : row.period.match(/\d{4}-\d{2}-\d{2}/g) || [];
    const format = (day,year) => new Date(day + 'T00:00:00Z').toLocaleDateString('en-GB',
      {day:'numeric',month:'short',year:year ? 'numeric' : undefined,timeZone:'UTC'});
    const years = dates.length && dates[0].slice(0,4) !== dates.at(-1).slice(0,4);
    const period = dates.map(day => format(day,years)).join(' – ');
    item.title = row.name;
    name.textContent = label.replace(/^(\d{4})-Q([1-4])/, '$1 Q$2').replace(/-Flex$/i,'').replace(/-(NSA|SA)\b/gi,'')
      .replace(/^(\d{4} Q[1-4])-/,'$1 · ') + (week ? ' · ' + week[1] : '');
    meta.replaceChildren(element('small','',period || row.name));
    if (row.nr) {
      const modes = element('span','scoring-source-modes');
      const tag = element('span','qb-nr',row.nr);
      tag.dataset.nr = row.nr;
      modes.append(tag);
      item.append(modes);
    }
    if (note) item.append(note);
    item.classList.add('scoring-source-card');
  }

  // NSA vs SA: the NSA and SA CDRs of a campaign (same campaign and note) are one card with a tag per NR Mode.
  function mergeNrModeCards(members) {
    const cards = new Map();
    const merged = new Set();
    const text = (item, selector) => item.querySelector(selector)?.textContent.trim() || '';
    for (const item of members) {
      const modes = item.querySelector(':scope > .scoring-source-modes');
      if (!modes) continue;
      const key = [text(item,'.auto-cdr-name'), text(item,'.auto-cdr-note')].join('|');
      const first = cards.get(key);
      const kept = first?.querySelector(':scope > .scoring-source-modes');
      const mode = modes.firstElementChild?.dataset.nr;
      if (!first || [...kept.children].some(tag => tag.dataset.nr === mode)) {
        if (!first) cards.set(key, item);
        continue;
      }
      // (Measured on other days: the days of each NR Mode.)
      if (text(first,'.auto-cdr-meta') !== text(item,'.auto-cdr-meta')) {
        const days = first.querySelector('.auto-cdr-meta small') || first.querySelector('.auto-cdr-meta');
        days.textContent = `${kept.firstElementChild.dataset.nr}: ${text(first,'.auto-cdr-meta')} · ${mode}: ${text(item,'.auto-cdr-meta')}`;
      }
      kept.append(...modes.children);
      [...kept.children].sort((left, right) => (left.dataset.nr === 'SA') - (right.dataset.nr === 'SA')).forEach(tag => kept.append(tag));
      first.title = first.title + '\n' + item.title;
      first.dataset.sourceIds = [first.dataset.sourceIds || first.dataset.sourceId, item.dataset.sourceId].join(',');
      item.remove();
      merged.add(item);
    }
    return members.filter(item => !merged.has(item));
  }

  // Automatic selections never acquire checkboxes. Keep exclusions and per-CDR notes intact.
  const expanded = new WeakMap();
  window.groupAutomaticCdrs = async host => {
    const grid = host.querySelector('.auto-cdr-grid');
    if (!grid || !grid.querySelector('.auto-cdr')) return;
    const data = await metadata().catch(() => new Map());
    if (!grid.isConnected || grid.dataset.grouped) return;
    grid.dataset.grouped = '1';
    const state = expanded.get(host) || new Map();
    expanded.set(host, state);
    grid.querySelectorAll('.auto-cdr-group').forEach(column => {
      const list = column.querySelector('.auto-cdr-list');
      const items = [...list.querySelectorAll('.auto-cdr')];
      const byGroup = new Map();
      for (const item of items) {
        const name = item.querySelector('.auto-cdr-name').title;
        const row = data.get(item.dataset.sourceId) || [...data.values()].find(r => r.kind === column.dataset.kind && r.name === name);
        if (row && host.matches('[data-auto-cdr-groups]')) scoringCard(item,row);
        const flex = /\bflex\b/i.test(item.querySelector('.auto-cdr-campaign')?.textContent || '');
        const key = (row?.family || (flex ? 'flex' : 'standard')) + '-' + (row?.stage || item.dataset.cdrStage);
        if (!byGroup.has(key)) byGroup.set(key, []);
        byGroup.get(key).push(item);
      }
      for (const group of groups) {
        const members = byGroup.get(group.key);
        if (!members) continue;
        const key = column.dataset.kind + group.key;
        const section = groupSection(group, state.get(key) ?? (group.key === 'standard-final'), open => {
          state.set(key, open);
          audit('automatic', open ? 'expand' : 'collapse', [], {kind:column.dataset.kind, section:group.key});
        });
        section.querySelector('small').textContent = members.length;
        section.append(...(host.matches('[data-auto-cdr-groups]') ? mergeNrModeCards(members) : members));
        list.append(section);
      }
    });
  };

  function mount(model, data) {
    const select = model.matches('select');
    const single = select && !model.multiple;
    const smart = model.matches('.so-cdr-picker-body');
    const picker = model.dataset.cdrPicker;
    const original = select ? model.closest('label') : model;
    const panel = element('div', 'cdr-source-panel');
    const bar = element('div', 'qb-source-filters');
    const grid = element('div', 'query-builder-dataset-groups');
    const footer = element('div', 'qb-source-footer');
    const count = element('strong');
    count.setAttribute('role','status');
    const filters = {family:'', stage:'', nr:''};
    const controls = [];
    const sections = new Map();
    let rows = [];
    const selected = row => select ? row.input.selected : row.input.checked;
    const selectedIds = () => rows.filter(selected).map(row => Number(row.input.value));
    const visible = row => row.kind === 'other' || ((!filters.nr || row.nr === filters.nr)
      && (!filters.family || filters.family === row.family) && (!filters.stage || filters.stage === row.stage)
      && (!smart || !search.value || (row.title + ' ' + row.name).toLowerCase().includes(search.value.toLowerCase())));
    const change = (targets, check) => {
      const active = targets.filter(row => !row.input.disabled);
      if (!active.length) return;
      for (const row of active) {
        if (select) row.input.selected = check;
        else row.input.checked = check;
      }
      (select ? model : active[0].input).dispatchEvent(new Event('change', {bubbles:true}));
      refresh();
      audit(picker, check ? 'select' : 'clear', selectedIds(), filters);
    };
    function refresh() {
      const chosen = rows.filter(selected);
      count.textContent = single ? (chosen[0]?.name || 'Choose a dataset') :
        chosen.length + ' selected · ' + chosen.filter(row => !visible(row)).length + ' hidden by filters';
      for (const row of rows) {
        row.label.hidden = !visible(row);
        row.box.checked = selected(row);
        row.box.disabled = row.input.disabled;
      }
      for (const update of controls) update();
    }
    const filter = (key, value) => {
      filters[key] = value;
      bar.querySelectorAll('[data-filter]').forEach(node => node.setAttribute('aria-pressed', String(filters[node.dataset.filter] === node.value)));
      refresh();
      audit(picker, 'filter', selectedIds(), filters);
    };
    for (const [key, labels] of [['family',['All campaigns','Standard','Flex']],['stage',['All stages','Final','Weekly','Daily']]]) {
      const set = element('div');
      set.setAttribute('role','group');
      set.setAttribute('aria-label',title(key));
      labels.forEach((text, index) => {
        const choice = button(text, () => filter(key, choice.value));
        choice.value = index ? text.toLowerCase() : '';
        choice.dataset.filter = key;
        choice.setAttribute('aria-pressed', String(!index));
        set.append(choice);
      });
      bar.append(set);
    }
    const nr = element('select');
    nr.setAttribute('aria-label','NR Mode');
    nr.append(new Option('All NR modes',''),new Option('SA','SA'),new Option('NSA','NSA'));
    nr.addEventListener('change', () => filter('nr',nr.value));
    bar.append(nr);
    const search = element('input');
    if (smart) {
      search.type = 'search';
      search.placeholder = 'Filter campaigns and CDRs…';
      search.addEventListener('input',refresh);
      search.addEventListener('change', () => audit(picker, 'filter', selectedIds(), {...filters,section:'search'}));
      bar.prepend(search);
    }
    footer.append(count);
    if (!single) footer.append(button('Clear selection', () => change(rows,false)));
    const caption = model.querySelector('legend')?.textContent || (single ? 'Dataset' : select ? 'Source Datasets' : '');
    if (caption && !single) panel.append(element('strong','',caption));
    panel.append(bar,grid,footer);
    const addToggle = (head, members, section) => {
      const tally = element('small');
      const available = () => members.filter(row => visible(row) && !row.input.disabled);
      const toggle = button('Select filtered', () => change(available(), !available().every(selected)), 'query-builder-dataset-toggle');
      head.append(tally);
      if (!single && !section) head.append(toggle);
      controls.push(() => {
        const shown = members.filter(visible);
        const enabled = available();
        if (section) section.hidden = !shown.length;
        tally.textContent = shown.filter(selected).length + ' / ' + shown.length;
        toggle.disabled = !enabled.length;
        toggle.textContent = enabled.length && enabled.every(selected) ? 'Clear filtered' : 'Select filtered';
      });
    };
    function rebuild() {
      const inputs = select ? [...model.options].filter(option => !option.hidden && option.value) :
        [...model.querySelectorAll('input[name="dataset_ids"],input[name="cdr_dataset_ids"],input[data-so-cdr]')]
          .filter(input => !input.closest('label').hidden);
      rows = inputs.map(input => {
        const source = data.get(input.value);
        const name = select ? input.textContent : input.closest('label').textContent.trim();
        const label = element('label','query-builder-dataset-option');
        const box = element('input');
        box.type = single ? 'radio' : 'checkbox';
        const copy = element('span','query-builder-dataset-copy');
        const row = {kind:'other',title:name,name,...source,input,label,box};
        label.title = row.name;
        box.setAttribute('aria-label',row.name);
        box.addEventListener(single ? 'click' : 'change', () => change([row],box.checked));
        const note = select ? '' : input.closest('label').querySelector('small, em')?.textContent;
        const warning = select ? '' : input.closest('label').querySelector('em')?.textContent;
        copy.append(element('strong','',row.title),element('small','',[...new Set([row.period,note,warning].filter(Boolean))].join(' · ')));
        label.append(box,copy);
        if (row.nr) label.append(element('span','qb-nr',row.nr));
        return row;
      }).sort((a,b) => (b.last || '').localeCompare(a.last || '') || b.title.localeCompare(a.title));
      grid.replaceChildren();
      controls.length = 0;
      for (const kind of ['data','voice','speech','other']) {
        const members = rows.filter(row => row.kind === kind);
        if (!members.length) continue;
        const column = element('section','query-builder-dataset-group');
        const head = element('div','query-builder-dataset-head');
        head.append(element('strong','',kind === 'other' ? 'Other Datasets' : title(kind)));
        addToggle(head,members);
        const list = element('div','query-builder-dataset-list');
        if (kind === 'other') list.append(...members.map(row => row.label));
        else for (const group of groups) {
          const subset = members.filter(row => row.family === group.family && row.stage === group.stage);
          if (!subset.length) continue;
          const key = kind + group.key;
          const section = groupSection(group, sections.get(key) ?? (group.key === 'standard-final'), open => {
            sections.set(key,open);
            audit(picker, open ? 'expand' : 'collapse', selectedIds(), {kind,section:group.key});
          });
          addToggle(section.querySelector('summary'),subset,section);
          const rendered = new Set();
          for (const row of subset) {
            if (smart) {
              if (rendered.has(row.title)) continue;
              rendered.add(row.title);
              const campaign = subset.filter(item => item.title === row.title);
              const choose = button(row.title, () => {
                const shown = campaign.filter(visible);
                change(shown,!shown.every(selected));
              },'query-builder-dataset-toggle');
              controls.push(() => { choose.hidden = !campaign.some(visible); });
              section.append(choose, ...campaign.map(item => item.label));
            } else section.append(row.label);
          }
          list.append(section);
        }
        const empty = element('small','','No matching CDRs.');
        controls.push(() => { empty.hidden = members.some(visible); });
        list.append(empty);
        column.append(head,list);
        grid.append(column);
      }
      refresh();
    }
    rebuild();
    original.classList.add('cdr-source-model');
    original.after(panel);
    if (single) {
      const field = element('div','cdr-source-single');
      const trigger = element('button');
      trigger.type = 'button';
      trigger.title = count.textContent;
      trigger.setAttribute('aria-label', 'Dataset: ' + count.textContent);
      trigger.setAttribute('aria-expanded','false');
      trigger.append(count);
      field.append(element('span','','Dataset'),trigger);
      panel.before(field);
      field.append(panel);
      panel.id = 'cdr-analysis-options';
      panel.setAttribute('role','group');
      panel.setAttribute('aria-label','Choose a dataset');
      trigger.setAttribute('aria-controls',panel.id);
      panel.hidden = true;
      const native = typeof panel.showPopover === 'function';
      if (native) panel.popover = 'manual';
      const place = () => {
        if (panel.hidden) return;
        const rect = trigger.getBoundingClientRect();
        const width = Math.min(innerWidth - 24, Math.max(rect.width, 600));
        const below = innerHeight - rect.bottom - 20;
        const above = rect.top - 20;
        const up = below < 340 && above > below;
        const centered = Math.max(above, below) < 280;
        Object.assign(panel.style, {
          width: width + 'px',
          left: Math.max(12, Math.min(rect.left, innerWidth - width - 12)) + 'px',
          top: centered ? '12px' : up ? 'auto' : rect.bottom + 8 + 'px',
          bottom: up && !centered ? innerHeight - rect.top + 8 + 'px' : 'auto',
          maxHeight: (centered ? innerHeight - 24 : up ? above : below) + 'px'
        });
      };
      const close = () => {
        if (panel.hidden) return;
        if (native && panel.matches(':popover-open')) panel.hidePopover();
        panel.hidden = true;
        trigger.setAttribute('aria-expanded','false');
        window.removeEventListener('resize',place);
        window.removeEventListener('scroll',place,true);
      };
      trigger.addEventListener('click', () => {
        if (!panel.hidden) return close();
        panel.hidden = false;
        place();
        if (native) panel.showPopover({source:trigger});
        trigger.setAttribute('aria-expanded','true');
        window.addEventListener('resize',place);
        window.addEventListener('scroll',place,true);
      });
      panel.addEventListener('toggle', event => {
        if (event.target === panel && event.newState === 'closed') close();
      });
      document.addEventListener('pointerdown', event => {
        if (!field.contains(event.target)) close();
      });
      field.addEventListener('focusout', event => {
        if (event.relatedTarget && !field.contains(event.relatedTarget)) close();
      });
      field.addEventListener('keydown', event => {
        if (event.key === 'Escape' && !panel.hidden) {
          event.preventDefault();
          close();
          trigger.focus();
        }
      });
      const updateTitle = () => {
        trigger.title = count.textContent;
        trigger.setAttribute('aria-label','Dataset: ' + count.textContent);
      };
      model.addEventListener('change', () => {
        close();
        trigger.focus();
        queueMicrotask(updateTitle);
      });
      document.querySelector('[data-input-kind-select]')?.addEventListener('change', () => {
        close();
        rebuild();
        updateTitle();
      });
    }
    const dialog = model.closest('dialog,[data-sql-edit-overlay],[data-dataset-summary-dialog]');
    if (dialog) new MutationObserver(rebuild).observe(dialog,{attributes:true,attributeFilter:['open','hidden']});
    model.addEventListener('change',refresh);
    model.addEventListener('multiselect:options-updated',rebuild);
    model.closest('form')?.addEventListener('change',refresh);
    model.closest('form')?.addEventListener('reset', () => requestAnimationFrame(refresh));
    new MutationObserver(refresh).observe(model,{subtree:true,attributes:true,attributeFilter:['disabled']});
  }
  const init = async () => {
    const models = document.querySelectorAll('[data-cdr-picker]');
    if (!models.length) return;
    const data = await metadata().catch(() => null);
    if (!data?.size) return;
    for (const model of models) mount(model,data);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded',init);
  else init();
})();
