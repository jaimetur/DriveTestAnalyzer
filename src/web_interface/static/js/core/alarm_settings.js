// Alarm settings, in Super Admin: the requests judged as another type than theirs, chosen from those of the last two hours by a
// name a person reads. They are kept as the lines of the text written by hand, one per request: type and address.
(() => {
  const settings = document.querySelector('[data-alarm-settings]');
  const box = settings?.querySelector('[data-alarm-exceptions]');
  if (!box) return;
  const find = (name) => settings.querySelector(`[data-alarm-${name}]`);
  const text = find('overrides');
  const TYPES = [['interactive', 'What users click'], ['analytical', 'Calculation'], ['heavy', 'Heavy work']];
  const names = new Map(JSON.parse(box.dataset.exceptions || '[]').map((item) => [item.pattern, item.name]));
  let requests = null;
  const el = (tag, className = '', value = '') => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (value) node.textContent = value;
    return node;
  };
  const read = () => text.value.split('\n').map((line) => line.trim()).filter(Boolean).map((line) => {
    const [type, ...rest] = line.split(/\s+/);
    return {type, pattern: rest.join(' ')};
  });
  const write = (items) => {
    text.value = items.map((item) => `${item.type} ${item.pattern}`).join('\n');
    draw();
  };
  const chooser = (type, label, changed) => {
    const group = el('div', 'alarm-type');
    group.setAttribute('role', 'group');
    group.setAttribute('aria-label', `Type of ${label}`);
    TYPES.forEach(([key, name]) => {
      const button = el('button', `is-${key}`, name);
      button.type = 'button';
      button.setAttribute('aria-pressed', String(key === type));
      button.addEventListener('click', () => changed(key));
      group.append(button);
    });
    return group;
  };
  // Choosing the type the tool gives it already takes the exception away.
  const choose = (pattern, type, own) => {
    const items = read().filter((item) => item.pattern !== pattern);
    write(type === own ? items : [{type, pattern}, ...items]);
  };
  const row = (name, note, type, changed, remove) => {
    const line = el('li');
    const who = el('div', 'alarm-request-name');
    who.append(el('b', '', name), el('small', '', note));
    line.append(who, chooser(type, name, changed));
    if (remove) {
      const button = el('button', 'alarm-remove', '×');
      button.type = 'button';
      button.title = 'Back to the type the tool gives it';
      button.setAttribute('aria-label', `Remove ${name}`);
      button.addEventListener('click', remove);
      line.append(button);
    }
    return line;
  };
  const drawRequests = () => {
    if (!requests) return;
    const words = find('requests-search').value.trim().toLowerCase();
    const chosen = new Map(read().map((item) => [item.pattern, item.type]));
    const shown = requests.filter((item) => !words || `${item.name} ${item.route}`.toLowerCase().includes(words));
    const list = el('ul', 'alarm-exceptions');
    list.append(...shown.slice(0, 30).map((item) => row(item.name, `${item.mean_ms >= 1000 ? `${(item.mean_ms / 1000).toFixed(1)} s` : `${item.mean_ms} ms`} on average · ${item.count} in 2 hours`,
      chosen.get(item.route) || item.type, (type) => choose(item.route, type, item.type))));
    find('requests-list').replaceChildren(list);
    find('requests-note').textContent = shown.length ? `The slowest first${shown.length > 30 ? `: 30 of ${shown.length}, search for the others` : ''}.` : 'No request of the last two hours matches.';
  };
  const draw = () => {
    const items = read();
    find('exceptions-list').replaceChildren(...items.map((item, index) => row(names.get(item.pattern) || item.pattern, item.pattern, item.type,
      (type) => write(items.map((other, at) => (at === index ? {...other, type} : other))), () => write(items.filter((_other, at) => at !== index)))));
    drawRequests();
  };
  find('exceptions-add').addEventListener('click', async () => {
    const panel = find('requests');
    panel.hidden = !panel.hidden;
    if (panel.hidden || requests) return;
    try {
      const response = await fetch('/api/super-admin/alarms/requests', {cache: 'no-store'});
      if (!response.ok) throw new Error();
      requests = (await response.json()).requests;
      requests.forEach((item) => names.set(item.route, item.name));
      draw();
    } catch (_error) {
      find('requests-note').textContent = 'The requests could not be read. Close this and try again.';
    }
  });
  find('requests-search').addEventListener('input', drawRequests);
  text.addEventListener('input', draw);
  // A goal, a warning and a critical limit go up: said before saving.
  settings.querySelectorAll('.alarm-time').forEach((card) => {
    const selects = [...card.querySelectorAll('select')];
    const problem = el('p', 'alarm-problem', 'The goal must be under the warning, and the warning under the critical limit.');
    card.append(problem);
    const check = () => {
      const [goal, warning, critical] = selects.map((select) => Number(select.value));
      problem.hidden = goal < warning && warning < critical;
      selects[0].setCustomValidity(problem.hidden ? '' : problem.textContent);
    };
    selects.forEach((select) => select.addEventListener('change', check));
    check();
  });
  draw();
})();
