(() => {
  'use strict';
  function direct(select) {
    if (!select.options.length || select.disabled || select.options.length > 6) {
      delete select.dataset.nativeMultiselect;
      return;
    }
    select.dataset.nativeMultiselect = 'true';
    select.hidden = true;
    const group = document.createElement('div');
    group.className = 'e2-direct';
    group.setAttribute('role','group');
    group.setAttribute('aria-label',select.getAttribute('aria-label'));
    select.after(group);
    const buttons = new Map();
    function choice(option, label) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = label;
      button.onclick = () => {
        if (!option) select.selectedIndex = -1;
        else option.selected = !select.multiple || !option.selected;
        select.dispatchEvent(new Event('change',{bubbles:true}));
      };
      group.append(button);
      buttons.set(option,button);
    }
    if (select.multiple) choice(null,'All');
    for (const option of select.options) choice(option,option.text);
    function sync() {
      for (const [option,button] of buttons) {
        button.disabled = Boolean(option?.disabled);
        button.setAttribute('aria-pressed',String(option ? option.selected : !select.selectedOptions.length));
      }
    }
    select.addEventListener('change',sync);
    select.addEventListener('multiselect:options-updated',sync);
    sync();
  }
  function campaignPresets(select) {
    let previous = new Set(select.selectedOptions);
    select.addEventListener('change', () => {
      const current = Array.from(select.selectedOptions);
      const added = current.filter(o => !previous.has(o));
      const preset = added.find(o => o.dataset.campaignPreset === 'true');
      if (preset) {
        for (const option of current) option.selected = option === preset;
      } else if (added.length) {
        for (const option of current) if (option.dataset.campaignPreset) option.selected = false;
      }
      previous = new Set(select.selectedOptions);
    },true);
  }
  window.e2CampaignPresets = campaignPresets;
  document.querySelectorAll('.e2e-selection select[name="campaign"]').forEach(campaignPresets);
  window.e2Direct = direct;
  document.querySelectorAll('#e2e-analysis [data-e2-direct]').forEach(direct);
  setupCustomMultiSelects();

  const loading = document.getElementById('e2-loading');
  if (!loading) return;
  const url = new URL('/api/e2e-analysis/panels' + location.search,location.origin);
  url.searchParams.set('panels','true');
  fetch(url,{cache:'no-store'}).then(async response => {
    const doc = new DOMParser().parseFromString(await response.text(),'text/html');
    const panels = doc.querySelector('.e2-panels');
    if (!response.ok || !panels) throw new Error('Source unavailable');
    loading.replaceWith(panels);
    if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
  }).catch(() => {
    loading.textContent = 'Could not load the statistics. ';
    const retry = document.createElement('a');
    retry.href = location.href;
    retry.textContent = 'Retry';
    loading.append(retry);
  });
})();
