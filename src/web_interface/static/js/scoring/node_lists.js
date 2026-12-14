(() => {
  const panel = document.querySelector('[data-node-library]');
  if (!panel) return;
  const get = name => panel.querySelector(`[data-nl="${name}"]`);
  const url = '/api/scoring/node-lists';
  const status = text => { get('status').textContent = text; };
  const nodes = () => {
    const rows = get('nodes').value.trim().split(/\r?\n/).map(line => line.split(/[\t;,]/).map(s => s.trim().replace(/^"|"$/g, '')));
    const index = rows[0].findIndex(x => x.toLowerCase() === 'node');
    return [...new Set(rows.slice(index < 0 ? 0 : 1).map(row => row[Math.max(index, 0)]?.toUpperCase()).filter(Boolean))];
  };
  function read() {
    return {name:get('name').value.trim(), operator:get('operator').value.trim(), source:get('source').value,
      nodes:nodes(), identified_only:get('identified').checked};
  }
  function updateSource() {
    const ran = get('source').value === 'RAN';
    get('ran-help').hidden = !ran;
    get('nodes').placeholder = ran ? '601983\n601984' : get('source').value + '-LON-01';
  }
  get('source').addEventListener('change', updateSource);
  function apply(item) {
    get('name').value = item?.name || '';
    get('operator').value = item?.operator || '';
    get('source').value = item?.source || 'RAN';
    updateSource();
    get('nodes').value = (item?.nodes || []).join('\n');
    get('identified').checked = Boolean(item?.identified_only);
    get('library').value = item?.name || '';
    status(`${nodes().length} unique nodes`);
  }
  panel.nodeList = {read, apply};
  async function request(path, options) {
    const response = await fetch(url + path, options);
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || 'Unable to load lists.');
    return data;
  }
  function show(items) {
    get('library').replaceChildren(new Option('Choose a list…', ''), ...items.map(item => new Option(item.name, item.name)));
    get('library').value = get('name').value;
    get('library').onchange = () => {
      apply(items.find(item => item.name === get('library').value));
      get('nodes').dispatchEvent(new Event('change', {bubbles:true}));
    };
  }
  request('').then(show).catch(error => status(error.message));
  get('nodes').oninput = () => status(`${nodes().length} unique nodes`);
  get('file').onchange = async () => {
    const file = get('file').files[0];
    if (!file) return;
    const body = new FormData();
    body.append('file', file);
    try {
      const result = await request('/read', {method:'POST', body});
      apply({...read(), name:file.name.replace(/\.[^.]+$/, ''), nodes:result.nodes});
      get('nodes').dispatchEvent(new Event('change', {bubbles:true}));
    } catch (error) { status(error.message); }
    get('file').value = '';
  };
  for (const action of ['save','replace','delete']) get(action).onclick = async () => {
    const item = read();
    if (action !== 'save' && (!item.name || !confirm(`${get(action).textContent} “${item.name}”?`))) return;
    try {
      show(await request('', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({...item, action})}));
      status(action === 'delete' ? 'List removed. The current copy remains available.' : 'List saved.');
    } catch (error) { status(error.message); }
  };
  for (const action of ['template','download']) get(action).onclick = () => {
    const link = document.createElement('a');
    link.download = action === 'template' ? 'node-template.txt' : (read().name || 'nodes') + '.txt';
    const example = get('source').value === 'RAN' ? '601983\n' : get('source').value + '-LON-01\n';
    link.href = URL.createObjectURL(new Blob(['Node\n', action === 'template' ? example : nodes().join('\n')]));
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  };
})();
